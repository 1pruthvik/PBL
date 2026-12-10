import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import server
from modelguard_output_defense import OrderedProbabilityQuantizer, ProbabilityVectorError


class UpstreamHandler(BaseHTTPRequestHandler):
    received = b""
    authorization = None
    redirect = False
    response_body = b'{"prediction":10.5}'

    def log_message(self, *_):
        pass

    def do_POST(self):
        type(self).received = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).authorization = self.headers.get("Authorization")
        if type(self).redirect:
            self.send_response(302)
            self.send_header("Location", "https://not-followed.invalid/predict")
            self.end_headers()
            return
        body = type(self).response_body
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class GatewayProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        self.old_parts = server.UPSTREAM_PARTS
        self.old_token = server.UPSTREAM_TOKEN
        self.old_mock = server.UPSTREAM_IS_MOCK
        self.old_probability_field = server.GATEWAY_PROBABILITY_FIELD
        self.old_quantizer = server.gateway_quantizer
        server.UPSTREAM_PARTS = urlsplit(f"http://127.0.0.1:{self.httpd.server_port}/predict")
        server.UPSTREAM_TOKEN = "test-upstream-secret"
        server.UPSTREAM_IS_MOCK = False
        UpstreamHandler.received = b""
        UpstreamHandler.authorization = None
        UpstreamHandler.redirect = False
        UpstreamHandler.response_body = b'{"prediction":10.5}'
        server.GATEWAY_PROBABILITY_FIELD = ""
        server.gateway_quantizer = OrderedProbabilityQuantizer(0.2, 8)

    def tearDown(self):
        server.UPSTREAM_PARTS = self.old_parts
        server.UPSTREAM_TOKEN = self.old_token
        server.UPSTREAM_IS_MOCK = self.old_mock
        server.GATEWAY_PROBABILITY_FIELD = self.old_probability_field
        server.gateway_quantizer = self.old_quantizer

    def test_forwards_original_json_bytes_and_returns_original_body(self):
        request = b'{ "features" : [150.0,152.0,148.0,50.0] }'
        status, headers, body, _ = server._proxy_json_request(request)
        self.assertEqual(status, 200)
        self.assertEqual(UpstreamHandler.received, request)
        self.assertEqual(UpstreamHandler.authorization, "Bearer test-upstream-secret")
        self.assertEqual(body, b'{"prediction":10.5}')
        self.assertEqual(headers["Content-Type"], "application/json")

    def test_does_not_follow_upstream_redirects(self):
        UpstreamHandler.redirect = True
        status, _, body, _ = server._proxy_json_request(b'{"features":[]}')
        self.assertEqual(status, 502)
        self.assertIn(b"redirects are disabled", body)

    def test_ordered_quantization_is_stable_label_preserving_and_bounded(self):
        server.GATEWAY_PROBABILITY_FIELD = "probabilities"
        UpstreamHandler.response_body = b'{"prediction":"yes","probabilities":[0.8,0.2]}'
        _, headers, first, _ = server._proxy_json_request(b'{"x":1}')
        self.assertEqual(json_loads(first)["probabilities"], [0.8, 0.2])
        UpstreamHandler.response_body = b'{"prediction":"yes","probabilities":[0.75,0.25]}'
        _, headers, mapped, _ = server._proxy_json_request(b'{"x":2}')
        self.assertEqual(json_loads(mapped)["probabilities"], [0.8, 0.2])
        self.assertEqual(headers["X-ModelGuard-Output-Defense"], "ordered-quantization")
        self.assertEqual(server.gateway_quantizer.stats()["mapped"], 1)

    def test_invalid_probability_vector_fails_closed_when_configured(self):
        server.GATEWAY_PROBABILITY_FIELD = "probabilities"
        UpstreamHandler.response_body = b'{"probabilities":[0.8,0.8]}'
        with self.assertRaises(ProbabilityVectorError):
            server._proxy_json_request(b'{"x":1}')

    def test_trusted_calibration_seeds_centroids_with_bounded_epsilon(self):
        q = OrderedProbabilityQuantizer(epsilon=0.11, max_centroids=4)
        count = q.seed([[0.8, 0.2], [0.75, 0.25], [0.2, 0.8]])
        self.assertEqual(count, 3)
        self.assertEqual(q.stats()["centroids"], 2)
        mapped, status = q.apply([0.77, 0.23])
        self.assertEqual(mapped, [0.8, 0.2])
        self.assertEqual(status, "quantized")

    def test_quantizer_respects_radius_and_centroid_cap(self):
        q = OrderedProbabilityQuantizer(epsilon=0.11, max_centroids=1)
        first, _ = q.apply([0.8, 0.2])
        same, status = q.apply([0.75, 0.25])
        self.assertEqual(same, first)
        self.assertEqual(status, "quantized")
        other, status = q.apply([0.2, 0.8])
        self.assertEqual(other, [0.2, 0.8])
        self.assertEqual(status, "capacity_passthrough")
        self.assertLessEqual(sum(abs(a-b) for a,b in zip([0.75,0.25],same)), 0.11)
        with self.assertRaises(ProbabilityVectorError):
            q.apply([0.2, 0.2])


def json_loads(data):
    import json
    return json.loads(data)


if __name__ == "__main__":
    unittest.main()

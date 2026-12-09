import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import server


class UpstreamHandler(BaseHTTPRequestHandler):
    received = b""
    authorization = None
    redirect = False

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
        body = b'{"prediction":10.5}'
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
        server.UPSTREAM_PARTS = urlsplit(f"http://127.0.0.1:{self.httpd.server_port}/predict")
        server.UPSTREAM_TOKEN = "test-upstream-secret"
        server.UPSTREAM_IS_MOCK = False
        UpstreamHandler.received = b""
        UpstreamHandler.authorization = None
        UpstreamHandler.redirect = False

    def tearDown(self):
        server.UPSTREAM_PARTS = self.old_parts
        server.UPSTREAM_TOKEN = self.old_token
        server.UPSTREAM_IS_MOCK = self.old_mock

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


if __name__ == "__main__":
    unittest.main()

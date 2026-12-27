import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import modelguard_models as mm
import server
from modelguard_output_defense import OrderedProbabilityQuantizer
from tests.test_onnx_and_parity import make_linear_onnx_bytes


class ProtectedApiIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp_dir.name)
        self._orig = {
            "INSTANCE_DIR": server.INSTANCE_DIR,
            "MODEL_FILE": server.MODEL_FILE,
            "ONNX_FILE": server.ONNX_FILE,
            "API_KEY": server.API_KEY,
            "active_model": server.active_model,
            "active_session": server.active_session,
            "protected_rpm": server.protected_rpm,
            "rate_limit_policy": server.state["policy"]["rate_limit"],
            "probability_field": server.GATEWAY_PROBABILITY_FIELD,
            "gateway_quantizer": server.gateway_quantizer,
        }
        server.INSTANCE_DIR = tmp_path
        server.MODEL_FILE = tmp_path / "deployed_model.json"
        server.ONNX_FILE = tmp_path / "deployed_model.onnx"
        server.API_KEY = ""
        server.active_model = server.default_model
        server.active_session = None
        server.protected_rpm = 120
        server.state["policy"]["rate_limit"] = True
        server.GATEWAY_PROBABILITY_FIELD = ""
        server.gateway_quantizer = OrderedProbabilityQuantizer(0.05, 16)
        with server.state_lock:
            server.protected_windows.clear()
            server.audit_log.clear()
            server.protected_stats.update(requests=0, blocked=0, unauthorized=0, validation_errors=0, last_request=None)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.INSTANCE_DIR = self._orig["INSTANCE_DIR"]
        server.MODEL_FILE = self._orig["MODEL_FILE"]
        server.ONNX_FILE = self._orig["ONNX_FILE"]
        server.API_KEY = self._orig["API_KEY"]
        server.active_model = self._orig["active_model"]
        server.active_session = self._orig["active_session"]
        server.protected_rpm = self._orig["protected_rpm"]
        server.state["policy"]["rate_limit"] = self._orig["rate_limit_policy"]
        server.GATEWAY_PROBABILITY_FIELD = self._orig["probability_field"]
        server.gateway_quantizer = self._orig["gateway_quantizer"]
        self.tmp_dir.cleanup()

    def _req(self, path, method="GET", body=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        req_headers = dict(headers or {})
        data = None
        if body is not None:
            if isinstance(body, bytes):
                data = body
            else:
                data = json.dumps(body).encode("utf-8")
                req_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), json.loads(exc.read().decode("utf-8"))

    def test_local_classification_api_applies_opt_in_quantizer(self):
        server.GATEWAY_PROBABILITY_FIELD = "probabilities"
        server.gateway_quantizer = OrderedProbabilityQuantizer(epsilon=0.2, max_centroids=8)
        first_status, _, first = self._req(
            "/api/predict", method="POST", body={"features": [0.5, 0.5, 0.5, 0.5]}
        )
        second_status, second_headers, second = self._req(
            "/api/predict", method="POST", body={"features": [0.501, 0.5, 0.5, 0.5]}
        )
        self.assertEqual((first_status, second_status), (200, 200))
        self.assertEqual(first["probabilities"], second["probabilities"])
        self.assertEqual(second_headers["X-ModelGuard-Output-Defense"], "ordered-quantization")
        self.assertEqual(max(range(2), key=first["probabilities"].__getitem__), max(range(2), key=second["probabilities"].__getitem__))

    def test_builtin_demo_guard_and_baseline_status_are_public_and_calibrated(self):
        code, _, health = self._req("/api/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["demo_guard_active"])
        prediction_code, _, prediction = self._req("/api/predict", method="POST", body={"features": [0.5, 0.5, 0.5, 0.5]})
        self.assertEqual(prediction_code, 200)
        self.assertEqual(prediction["monitoring_status"], "active")
        metrics = health["demo_model_metrics"]
        self.assertGreater(metrics["holdout_rows"], 0)
        self.assertIn("benign_fpr_study_pct", health)
        self.assertIn("benign_fpr_study_sessions", health)

    def test_auth_enforced_and_key_never_leaked_in_status(self):
        server.API_KEY = "unit-test-secret-key"
        status, _, body = self._req("/api/model")
        self.assertEqual(status, 200)
        self.assertTrue(body["protection"]["auth_required"])
        self.assertNotIn("unit-test-secret-key", json.dumps(body))

        # Unauthenticated predict/upload/parity/audit must return 401
        for path, method, payload in [
            ("/api/predict", "POST", {"features": [0.5, 0.5, 0.5, 0.5]}),
            ("/api/model/reset", "POST", {}),
            ("/api/parity", "POST", {"rows": [{"features": [0.5, 0.5, 0.5, 0.5], "expected_prediction": "Likely to perform well"}]}),
            ("/api/audit", "GET", None),
        ]:
            code, _, err = self._req(path, method=method, body=payload)
            self.assertEqual(code, 401, f"Expected 401 on {path}")
            self.assertIn("error", err)

        # Valid bearer token succeeds
        code, _, res = self._req(
            "/api/predict",
            method="POST",
            body={"features": [0.9, 0.9, 0.9, 0.9]},
            headers={"Authorization": "Bearer unit-test-secret-key"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["policy_action"], "pass_through")

    def test_rate_limit_returns_429_with_retry_after_and_no_fake_prediction(self):
        server.protected_rpm = 3
        for _ in range(3):
            code, headers, res = self._req("/api/predict", method="POST", body={"features": [0.5, 0.5, 0.5, 0.5]})
            self.assertEqual(code, 200)
            self.assertEqual(headers.get("X-RateLimit-Limit"), "3")

        code, headers, err = self._req("/api/predict", method="POST", body={"features": [0.5, 0.5, 0.5, 0.5]})
        self.assertEqual(code, 429)
        self.assertIn("Retry-After", headers)
        self.assertEqual(err["policy_action"], "throttled")
        self.assertNotIn("prediction", err)
        self.assertNotIn("label", err)

    def test_linear_upload_parity_audit_sanitization_and_reset(self):
        stock_model = json.loads((server.ROOT / "examples" / "stock_price_linear.json").read_text(encoding="utf-8"))
        parity_fixture = json.loads((server.ROOT / "examples" / "stock_price_linear_parity.json").read_text(encoding="utf-8"))

        code, _, up = self._req("/api/model/upload", method="POST", body=stock_model)
        self.assertEqual(code, 200)
        self.assertTrue(up["is_uploaded"])

        # Direct prediction matches original formula
        code, _, pred = self._req("/api/predict", method="POST", body={"features": [150.0, 152.0, 148.0, 50.0]})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(pred["prediction"], 150.4, places=10)

        # Parity endpoint passes on matching fixture
        code, _, parity = self._req("/api/parity", method="POST", body=parity_fixture)
        self.assertEqual(code, 200)
        self.assertTrue(parity["all_passed"])
        self.assertEqual(parity["passed_rows"], len(parity_fixture["rows"]))

        # Parity endpoint flags intentional discrepancy
        bad_fixture = {
            "rows": [{"features": [150.0, 152.0, 148.0, 50.0], "expected_prediction": 999.0}],
            "rtol": 1e-6,
            "atol": 1e-6,
        }
        code, _, bad_parity = self._req("/api/parity", method="POST", body=bad_fixture)
        self.assertEqual(code, 200)
        self.assertFalse(bad_parity["all_passed"])
        self.assertEqual(bad_parity["failed_rows"], 1)

        # Audit log omits raw feature vector by default
        code, _, audit = self._req("/api/audit")
        self.assertEqual(code, 200)
        self.assertTrue(audit["events"])
        for ev in audit["events"]:
            self.assertNotIn("features", ev)

        # Persistence check: reload from disk
        loaded_spec, _ = mm.load_deployed_model(server.MODEL_FILE, server.ONNX_FILE)
        self.assertEqual(loaded_spec["model_id"], up["model"]["model_id"])

        # Reset restores demo teacher and deletes persisted files
        code, _, rst = self._req("/api/model/reset", method="POST", body={})
        self.assertEqual(code, 200)
        self.assertEqual(rst["model"]["model_id"], server.default_model["model_id"])
        self.assertFalse(server.MODEL_FILE.exists())

    def test_raw_onnx_upload_persistence_and_restore(self):
        raw = make_linear_onnx_bytes()
        code, _, up = self._req(
            "/api/model/upload",
            method="POST",
            body=raw,
            headers={
                "Content-Type": "application/octet-stream",
                "X-Model-Name": "Uploaded Raw ONNX",
                "X-Model-Task": "regression",
                "X-Feature-Names": "open,high,low,volume",
                "X-Output-Name": "next_close",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(up["model"]["format"], "modelguard.onnx.v1")
        self.assertTrue(server.MODEL_FILE.exists())
        self.assertTrue(server.ONNX_FILE.exists())

        code, _, pred = self._req("/api/predict", method="POST", body={"features": [150.0, 152.0, 148.0, 50.0]})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(pred["prediction"], 150.4, places=4)

        # Simulate restart reload
        reloaded, sess = mm.load_deployed_model(server.MODEL_FILE, server.ONNX_FILE)
        self.assertEqual(reloaded["model_id"], up["model"]["model_id"])
        self.assertAlmostEqual(mm.evaluate_uploaded(reloaded, [150.0, 152.0, 148.0, 50.0], session=sess)["prediction"], 150.4, places=4)

        # Reset cleans up both files
        code, _, _ = self._req("/api/model/reset", method="POST", body={})
        self.assertEqual(code, 200)
        self.assertFalse(server.MODEL_FILE.exists())
        self.assertFalse(server.ONNX_FILE.exists())

    def test_isolated_research_run_reports_calibrated_metrics(self):
        code, _, res = self._req("/api/run", method="POST", body={"strategy": "low_rate", "budget": 500})
        self.assertEqual(code, 200)
        self.assertIn("run_id", res)
        self.assertIn("teacher_accuracy", res)
        self.assertIn("teacher_balanced_accuracy", res)
        self.assertIn("teacher_macro_f1", res)
        self.assertIn("majority_baseline_accuracy", res)
        self.assertIn("benign_fpr_calibrated", res)
        self.assertIn("benign_sessions", res)
        self.assertIn("substitute_accuracy", res)
        self.assertIn("fidelity", res)
        self.assertIn("benign_fpr_calibrated", res)
        self.assertIn("mean_latency_ms", res)
        self.assertLessEqual(res["benign_fpr_calibrated"], 10.0)


if __name__ == "__main__":
    unittest.main()

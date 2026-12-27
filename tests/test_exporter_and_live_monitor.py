import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import numpy as np
from sklearn.linear_model import LinearRegression, LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
import torch
import torch.nn as nn

from export_model import export_pytorch_onnx, export_sklearn_linear
import server


class ExporterAndLiveMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp_dir.name)
        self._orig = {
            "INSTANCE_DIR": server.INSTANCE_DIR,
            "MODEL_FILE": server.MODEL_FILE,
            "ONNX_FILE": server.ONNX_FILE,
            "API_KEY": server.API_KEY,
            "ACCOUNT_ADMIN_KEY": server.ACCOUNT_ADMIN_KEY,
            "active_model": server.active_model,
            "active_session": server.active_session,
            "protected_rpm": server.protected_rpm,
            "policy": dict(server.state["policy"]),
        }
        server.INSTANCE_DIR = tmp_path / "instance"
        server.MODEL_FILE = server.INSTANCE_DIR / "deployed_model.json"
        server.ONNX_FILE = server.INSTANCE_DIR / "deployed_model.onnx"
        server.API_KEY = ""
        server.ACCOUNT_ADMIN_KEY = "live-monitor-admin-key"
        server.active_model = server.default_model
        server.active_session = None
        server.protected_rpm = 500
        server.state["policy"].update(rate_limit=True, pattern_detect=True, confidence=False, block_flagged=False)
        with server.state_lock:
            server.protected_windows.clear()
            server.audit_log.clear()
            server.traffic_monitor.reset()
            server.protected_stats.update(requests=0, blocked=0, alerts=0, unauthorized=0, validation_errors=0, last_request=None)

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
        server.ACCOUNT_ADMIN_KEY = self._orig["ACCOUNT_ADMIN_KEY"]
        server.active_model = self._orig["active_model"]
        server.active_session = self._orig["active_session"]
        server.protected_rpm = self._orig["protected_rpm"]
        server.state["policy"].update(self._orig["policy"])
        self.tmp_dir.cleanup()

    def _req(self, path, method="GET", body=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        req_headers = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), json.loads(exc.read().decode("utf-8"))

    def test_sklearn_linear_pipeline_and_logistic_export_and_parity(self):
        rng = np.random.default_rng(0)
        X = rng.normal(loc=100.0, scale=15.0, size=(60, 4))
        y_reg = 0.5 * X[:, 0] + 0.3 * X[:, 1] + 0.2 * X[:, 2] + 0.01 * X[:, 3] + 1.5
        pipe = make_pipeline(StandardScaler(), LinearRegression()).fit(X, y_reg)

        out_dir = Path(self.tmp_dir.name) / "exports"
        model_path, parity_path = export_sklearn_linear(
            pipe,
            ["open", "high", "low", "volume"],
            X[:8],
            out_dir / "stock_pipe",
            name="Test Sklearn Stock Pipeline",
        )
        code, _, up = self._req("/api/model/upload", method="POST", body=json.loads(model_path.read_text()))
        self.assertEqual(code, 200)
        self.assertEqual(up["model"]["name"], "Test Sklearn Stock Pipeline")

        code, _, parity = self._req("/api/parity", method="POST", body=json.loads(parity_path.read_text()))
        self.assertEqual(code, 200)
        self.assertTrue(parity["all_passed"])
        self.assertEqual(parity["passed_rows"], 8)

        # Binary LogisticRegression export
        y_clf = (y_reg > np.median(y_reg)).astype(int)
        clf = make_pipeline(StandardScaler(), LogisticRegression()).fit(X, y_clf)
        c_path, cp_path = export_sklearn_linear(clf, ["open", "high", "low", "volume"], X[:8], out_dir / "clf_pipe")
        code, _, _ = self._req("/api/model/upload", method="POST", body=json.loads(c_path.read_text()))
        self.assertEqual(code, 200)
        code, _, c_parity = self._req("/api/parity", method="POST", body=json.loads(cp_path.read_text()))
        self.assertEqual(code, 200)
        self.assertTrue(c_parity["all_passed"])

    def test_pytorch_onnx_export_deploy_predict_and_parity(self):
        torch.manual_seed(11)
        net = nn.Sequential(nn.Linear(4, 8), nn.ReLU(), nn.Linear(8, 1))
        X_ref = np.array(
            [
                [150.0, 152.0, 148.0, 50.0],
                [120.0, 123.0, 118.0, 40.0],
                [180.0, 185.0, 177.0, 75.0],
                [95.0, 99.0, 94.0, 20.0],
            ],
            dtype=np.float32,
        )
        out_dir = Path(self.tmp_dir.name) / "pt"
        _, bundle_path, parity_path = export_pytorch_onnx(
            net,
            ["open", "high", "low", "volume"],
            X_ref,
            out_dir / "stock_mlp",
            task="regression",
            name="PyTorch Stock MLP",
        )
        code, _, up = self._req("/api/model/upload", method="POST", body=json.loads(bundle_path.read_text()))
        self.assertEqual(code, 200)
        self.assertEqual(up["model"]["format"], "modelguard.onnx.v1")

        code, _, parity = self._req("/api/parity", method="POST", body=json.loads(parity_path.read_text()))
        self.assertEqual(code, 200)
        self.assertTrue(parity["all_passed"])
        self.assertLessEqual(parity["max_abs_diff"], 1e-4)

    def test_live_predict_pattern_monitor_flags_and_optionally_throttles_without_altering_output(self):
        stock_model = json.loads((server.ROOT / "examples" / "stock_price_linear.json").read_text(encoding="utf-8"))
        code, _, _ = self._req("/api/model/upload", method="POST", body=stock_model)
        self.assertEqual(code, 200)

        # Normal varied usage stays unflagged
        for i in range(6):
            code, _, res = self._req("/api/predict", method="POST", body={"features": [100 + i * 5, 102 + i * 5, 98 + i * 5, 20 + i]})
            self.assertEqual(code, 200)
            self.assertEqual(res["policy_action"], "pass_through")

        # Repeated duplicate probing triggers alert while still passing exact prediction through when block_flagged=False
        last_res = None
        for _ in range(14):
            code, _, last_res = self._req("/api/predict", method="POST", body={"features": [150.0, 152.0, 148.0, 50.0]})
            self.assertEqual(code, 200)
            self.assertAlmostEqual(last_res["prediction"], 150.4, places=10)
        self.assertEqual(last_res["policy_action"], "pass_through_flagged")
        self.assertIn("monitor_alert", last_res)

        # Enabling block_flagged rejects subsequent flagged probing with HTTP 429 and no fake prediction
        code, _, pol = self._req(
            "/api/policy", method="POST", body={"block_flagged": True},
            headers={"Authorization": "Bearer live-monitor-admin-key"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(pol["policy"]["block_flagged"])

        code, headers, blocked = self._req("/api/predict", method="POST", body={"features": [150.0, 152.0, 148.0, 50.0]})
        self.assertEqual(code, 429)
        self.assertIn("Retry-After", headers)
        self.assertEqual(blocked["policy_action"], "blocked_by_pattern_monitor")
        self.assertNotIn("prediction", blocked)


if __name__ == "__main__":
    unittest.main()

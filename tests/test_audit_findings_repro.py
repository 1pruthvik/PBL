"""Regression tests reproducing the documented ModelGuard extraction findings.

These are intentionally written against the current HTTP boundary and detector
contracts before the remediation phases. The initial run is expected to fail;
keep each case as a regression test while implementing the corresponding layer.
"""
from __future__ import annotations

import copy
import json
import random
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch

import server
from modelguard_accounts import AccountStore
from modelguard_monitor import (
    BENIGN_FEATURE_STATS,
    ProtectedTrafficMonitor,
    _calibrate_benign_baseline,
    sample_natural_query,
    score_query_window,
)


class AuditFindingsHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.original = {
            "api_key": server.API_KEY,
            "admin_key": server.ACCOUNT_ADMIN_KEY,
            "account_store": server.ACCOUNT_STORE,
            "daily": server.ACCOUNT_DAILY_QUERY_LIMIT,
            "minute": server.ACCOUNT_MINUTE_QUERY_LIMIT,
            "rpm": server.protected_rpm,
            "policy": copy.deepcopy(server.state["policy"]),
            "upstream_parts": server.UPSTREAM_PARTS,
            "upstream_mock": server.UPSTREAM_IS_MOCK,
            "monitor_windows": dict(server.protected_windows),
            "sandbox_state": copy.deepcopy(server.sandbox.state),
        }
        server.ACCOUNT_STORE = AccountStore(Path(self.tmp.name) / "accounts.sqlite3", daily_limit=40, minute_limit=600)
        server.API_KEY = "audit-test-secret"
        server.ACCOUNT_ADMIN_KEY = "audit-admin-secret"
        server.ACCOUNT_DAILY_QUERY_LIMIT = 40
        server.ACCOUNT_MINUTE_QUERY_LIMIT = 600
        server.protected_rpm = 5000
        server.state["policy"].update(rate_limit=True, pattern_detect=True, confidence=False, block_flagged=False)
        with server.state_lock:
            server.protected_windows.clear()
            server.audit_log.clear()
            server.traffic_monitor.reset()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        server.UPSTREAM_PARTS = urlsplit(f"http://127.0.0.1:{self.port}/api/mock-upstream")
        server.UPSTREAM_IS_MOCK = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.API_KEY = self.original["api_key"]
        server.ACCOUNT_ADMIN_KEY = self.original["admin_key"]
        server.ACCOUNT_STORE = self.original["account_store"]
        server.ACCOUNT_DAILY_QUERY_LIMIT = self.original["daily"]
        server.ACCOUNT_MINUTE_QUERY_LIMIT = self.original["minute"]
        server.protected_rpm = self.original["rpm"]
        server.state["policy"].clear()
        server.state["policy"].update(self.original["policy"])
        server.sandbox.state.clear()
        server.sandbox.state.update(self.original["sandbox_state"])
        server.UPSTREAM_PARTS = self.original["upstream_parts"]
        server.UPSTREAM_IS_MOCK = self.original["upstream_mock"]
        with server.state_lock:
            server.protected_windows.clear()
            server.protected_windows.update(self.original["monitor_windows"])
            server.traffic_monitor.reset()
        self.tmp.cleanup()

    def request(self, path, *, method="GET", body=None, auth=True, cookie=None, extra_headers=None):
        headers = dict(extra_headers or {})
        payload = None
        if body is not None:
            payload = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if auth:
            headers["Authorization"] = "Bearer audit-test-secret"
        if cookie:
            headers["Cookie"] = cookie
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=payload, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, dict(response.headers), json.loads(response.read())
        except urllib.error.HTTPError as error:
            raw = error.read()
            try:
                parsed = json.loads(raw) if raw else {}
            except ValueError:
                parsed = {}
            return error.code, dict(error.headers), parsed

    def test_policy_reset_and_research_run_require_api_key(self):
        for path, body in (
            ("/api/policy", {"rate_limit": False, "pattern_detect": False, "confidence": True}),
            ("/api/reset", {}),
            ("/api/run", {"strategy": "random", "budget": 50}),
        ):
            with self.subTest(path=path):
                status, _, _ = self.request(path, method="POST", body=body, auth=False)
                self.assertEqual(status, 401, f"{path} changed or exposed protected research state anonymously")

    def test_gateway_uses_the_same_query_pattern_monitor_as_direct_predictions(self):
        features = [0.41, 0.52, 0.63, 0.74]
        final = None
        headers = {}
        for _ in range(20):
            status, headers, _ = self.request("/gateway/predict", method="POST", body={"features": features})
            self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-ModelGuard-Policy"), "pass-through-flagged")
        self.assertIn("X-ModelGuard-Monitor-Score", headers)

    def test_parity_rows_consume_shared_prediction_budget(self):
        server.protected_rpm = 1
        row = {"features": [0.5, 0.5, 0.5, 0.5], "expected_prediction": "Likely to perform well"}
        first, _, _ = self.request("/api/parity", method="POST", body={"rows": [row]})
        second, headers, result = self.request("/api/parity", method="POST", body={"rows": [row]})
        self.assertEqual(first, 200)
        self.assertEqual(second, 429)
        self.assertIn("Retry-After", headers)
        self.assertNotIn("rows", result)

    def test_accounts_from_one_local_origin_share_a_daily_budget(self):
        # Three independent sessions all make real HTTP calls from the same localhost address.
        sessions = []
        for index in range(3):
            status, headers, body = self.request(
                "/api/account/register", method="POST", auth=False,
                body={"name": f"Research User {index}", "email": f"origin{index}@example.test", "password": "long-test-password"},
            )
            self.assertEqual(status, 201)
            sessions.append(headers["Set-Cookie"].split(";", 1)[0])
        accepted = 0
        for account_index, cookie in enumerate(sessions):
            for query_index in range(server.ACCOUNT_DAILY_QUERY_LIMIT):
                value = ((query_index * 17 + account_index * 23) % 97) / 96
                status, _, _ = self.request(
                    "/api/account/predict", method="POST", auth=False, cookie=cookie,
                    body={"model_id": "student-outcome-demo", "features": [value, 1 - value, value / 2, (1 - value) / 2]},
                )
                if status == 200:
                    accepted += 1
                else:
                    self.assertEqual(status, 429)
        self.assertLessEqual(accepted, server.ACCOUNT_DAILY_QUERY_LIMIT)

    def test_numeric_monitor_finds_random_and_grid_coverage_without_flagging_repeat_users(self):
        rng = random.Random(2027)
        detected = {}
        for strategy in ("random", "grid"):
            monitor = ProtectedTrafficMonitor()
            alerts = 0
            for index in range(2000):
                if strategy == "random":
                    row = [rng.random() for _ in BENIGN_FEATURE_STATS]
                else:
                    row = [((index // (10**axis)) % 10) / 9 for axis in range(len(BENIGN_FEATURE_STATS))]
                alerts += int(monitor.observe("extractor", row)["alert"])
            detected[strategy] = alerts
        repeat_monitor = ProtectedTrafficMonitor()
        records = ([0.2, 0.3, 0.4, 0.5], [0.6, 0.5, 0.4, 0.3], [0.8, 0.2, 0.3, 0.7])
        repeat_alerts = sum(
            int(repeat_monitor.observe("honest-repeat-user", records[index % len(records)])["alert"])
            for index in range(60)
        )
        for strategy in ("random", "grid"):
            with self.subTest(strategy=strategy):
                self.assertGreater(detected[strategy], 0)
        self.assertLessEqual(repeat_alerts, 3)

    def test_benign_calibration_distribution_does_not_flag_uniform_training_like_sessions(self):
        calibration = _calibrate_benign_baseline()
        false_alarms = 0
        for session_index in range(20):
            rng = random.Random(1234 + session_index)
            session = [[rng.random() for _ in BENIGN_FEATURE_STATS] for _ in range(120)]
            peak = max(
                score_query_window(session[:50], calibration["benign_nn_baseline"], 50 / 1000),
                score_query_window(session, calibration["benign_nn_baseline"], 120 / 1000),
            )
            false_alarms += int(peak >= calibration["calibrated_threshold"])
        self.assertLessEqual(false_alarms, 1)

    def test_query_pace_alone_does_not_cross_the_calibrated_detection_threshold(self):
        calibration = server.sandbox.calibration
        center = [mean for mean, _ in BENIGN_FEATURE_STATS]
        queries = [center[:] for _ in range(285)]
        # Hold the distance signal constant to isolate the existing pace-only contribution.
        with patch("modelguard_monitor._l2", return_value=1.0):
            score = score_query_window(queries, calibration["benign_nn_baseline"], 285 / 1000)
        self.assertLess(score, calibration["calibrated_threshold"])

    def test_research_bench_stops_querying_after_block_flagged_detection(self):
        server.state["policy"].update(rate_limit=True, pattern_detect=True, block_flagged=True)
        server.sandbox.reset()
        result = server.sandbox.run_attack("random", 500)
        self.assertTrue(result["flagged"])
        self.assertLess(result["queries"], result["budget_requested"])
        self.assertTrue(result["action"].startswith("blocked"))

    def test_probability_output_mode_is_used_as_substitute_training_signal(self):
        server.sandbox.reset()
        server.state["policy"]["confidence"] = True
        result = server.sandbox.run_attack("random", 100)
        self.assertEqual(result.get("substitute_training_signal"), "probabilities")
        self.assertIn("raw_query_responses", result)
        self.assertTrue(result["raw_query_responses"])


if __name__ == "__main__":
    unittest.main()

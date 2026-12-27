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
from modelguard_detector import Detector


def new_detector(db_path=":memory:"):
    sandbox = server.sandbox
    return Detector(
        sandbox.partitions.calibration,
        lambda row: server.prob(sandbox.teacher, row),
        cfg=server.guard_config,
        db_path=db_path,
        key=server.GUARD_KEY,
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
        for index in range(40):
            features = [((index * 73 + axis * 251) % 997) / 996 for axis in range(4)]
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

    def test_honest_accounts_from_one_local_origin_are_not_stopped_by_student_pattern_checks(self):
        # Three independent sessions make ordinary formula-demo requests from one localhost address.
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
            for query_index in range(20):
                value = ((query_index * 17 + account_index * 23) % 97) / 96
                status, _, _ = self.request(
                    "/api/account/predict", method="POST", auth=False, cookie=cookie,
                    body={"model_id": "illustrative-price-formula", "features": [150 + value, 152 + value, 148 + value, 50 + value]},
                )
                self.assertEqual(status, 200)
                accepted += 1
        self.assertEqual(accepted, 60)
        self.assertLess(accepted, server.ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT)

    def test_numeric_detector_finds_random_and_grid_coverage_without_flagging_repeats(self):
        rng = random.Random(2027)
        detected = {}
        dimensions = len(server.sandbox.feature_names)
        for strategy in ("random", "grid"):
            monitor = new_detector()
            for index in range(2000):
                if strategy == "random":
                    row = [rng.random() for _ in range(dimensions)]
                else:
                    row = [((index // (10**axis)) % 10) / 9 for axis in range(dimensions)]
                result = monitor.observe("extractor", row)
                if result["alert"]:
                    detected[strategy] = result["signals"]
                    break
        repeat_monitor = new_detector()
        records = ([0.2, 0.3, 0.4, 0.5], [0.6, 0.5, 0.4, 0.3], [0.8, 0.2, 0.3, 0.7])
        repeat_result = None
        for index in range(60):
            repeat_result = repeat_monitor.observe("honest-repeat-user", records[index % len(records)])
        for strategy in ("random", "grid"):
            with self.subTest(strategy=strategy):
                self.assertIn(strategy, detected)
                self.assertTrue(detected[strategy])
        self.assertEqual(repeat_result["distinct_queries"], len(records))
        self.assertFalse(repeat_result["alert"])

    def test_held_out_honest_sessions_stay_near_the_calibrated_false_alarm_target(self):
        monitor = new_detector()
        rows = server.sandbox.partitions.honest
        sessions = max(100, server.guard_config.sessions)
        rng = random.Random(2027)
        false_alarms = 0
        for session_index in range(sessions):
            session_rows = rng.sample(rows, len(rows))
            client = f"heldout-honest-{session_index}"
            flagged = False
            for row in session_rows:
                if monitor.observe(client, row)["alert"]:
                    flagged = True
                    break
            false_alarms += int(flagged)
        observed_rate = false_alarms / sessions
        # Finite held-out sessions vary around the configured Monte Carlo target.
        self.assertLessEqual(observed_rate, server.guard_config.false_alarm_rate * 2)

    def test_repeated_inputs_do_not_consume_distinct_query_budget(self):
        monitor = new_detector()
        row = server.sandbox.partitions.honest[0]
        result = None
        for index in range(285):
            result = monitor.observe("slow-honest-repeat", row)
        self.assertEqual(result["distinct_queries"], 1)
        self.assertFalse(result["alert"])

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

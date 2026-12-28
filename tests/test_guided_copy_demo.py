from __future__ import annotations

import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import server


class GuidedCopyDemoApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def call(self, scenario):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/demo/run",
            data=json.dumps({"scenario": scenario}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    def test_all_four_request_patterns_are_isolated_and_require_no_operator_key(self):
        original_policy = dict(server.state["policy"])
        original_model = server.active_model
        for scenario in ("honest", "random", "careful", "extraction"):
            with self.subTest(scenario=scenario):
                status, result = self.call(scenario)
                self.assertEqual(status, 200)
                self.assertTrue(result["demo_only"])
                self.assertEqual(result["scenario"], scenario)
                self.assertTrue(result["guard_active"])
                self.assertIsInstance(result["protection_on"]["queries_answered"], int)
                self.assertIsInstance(result["protection_off"]["queries_answered"], int)
                self.assertIsInstance(result["protection_on"]["original_model_accuracy_pct"], (int, float))
                self.assertIsInstance(result["protection_on"]["surrogate_accuracy_pct"], (int, float))
                self.assertEqual(result["protection_on"]["surrogate_training_source"], "local model API responses only")
                for mode in ("protection_on", "protection_off"):
                    run = result[mode]
                    trace = run["query_log"]
                    self.assertEqual(len(trace), run["requests_observed"])
                    self.assertEqual(sum(item["status"] == "answered" for item in trace), run["queries_answered"])
                    self.assertEqual(run["feature_names"], ["age_scaled", "studytime_scaled", "failures_scaled", "absences_scaled"])
                    self.assertTrue(all(set(item["input"]) == set(run["feature_names"]) for item in trace))
                    model = run["surrogate_model"]
                    self.assertEqual(model["family"], "logistic regression")
                    self.assertEqual(model["training_examples"], run["queries_answered"])
                    self.assertEqual(set(model["coefficients"]), set(run["feature_names"]))
                    self.assertTrue(all(isinstance(value, (int, float)) for value in model["coefficients"].values()))
                self.assertFalse(result["protection_off"]["stopped"])
                if scenario == "honest":
                    self.assertIsNone(result["protection_on"]["copy_agreement_pct"])
                else:
                    self.assertIsInstance(result["protection_on"]["copy_agreement_pct"], (int, float))
                if scenario == "extraction":
                    self.assertEqual(result["protection_on"]["strategy"], "systematic")
                    self.assertTrue(result["protection_on"]["flagged"])
                    self.assertTrue(result["protection_on"]["stopped"])
                    self.assertEqual(result["protection_on"]["action"], "blocked by calibrated monitor")
                    self.assertEqual(len(result["protection_on"]["query_log"]), 15)
                    self.assertEqual(result["protection_on"]["query_log"][-1]["status"], "blocked_before_prediction")
                    self.assertFalse(result["protection_off"]["flagged"])
                    self.assertGreater(result["protection_off"]["queries_answered"], result["protection_on"]["queries_answered"])
                self.assertEqual(server.state["policy"], original_policy)
                self.assertIs(server.active_model, original_model)

    def test_unknown_demo_scenario_is_rejected(self):
        status, body = self.call("not-a-supported-option")
        self.assertEqual(status, 422)
        self.assertIn("error", body)


if __name__ == "__main__":
    unittest.main()

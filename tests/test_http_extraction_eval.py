import json
import unittest
import urllib.error
import urllib.request

import numpy as np
from sklearn.datasets import load_wine
from sklearn.model_selection import train_test_split

from scripts.eval_http_extraction import LocalOracle, _api_query, run_benchmark


class HttpExtractionEvaluationTests(unittest.TestCase):
    def test_benchmark_reports_http_queries_and_holdout_metrics(self):
        report = run_benchmark(
            teacher_family="logistic", substitute_family="decision_tree",
            strategy="adaptive", budget=28, seed=17,
        )
        self.assertEqual(report["schema_version"], "modelguard.http-extraction-eval.v1")
        self.assertEqual(report["protocol"]["oracle_transport"], "HTTP POST localhost only")
        self.assertEqual(report["protocol"]["queries_made"], 28)
        self.assertEqual(report["metrics"]["oracle_query_count"], 28)
        self.assertFalse(report["protocol"]["holdout_used_for_queries"])
        for name in (
            "teacher_holdout_accuracy_pct", "substitute_holdout_accuracy_pct",
            "substitute_teacher_agreement_pct", "macro_f1_pct",
            "http_latency_ms_mean", "http_latency_ms_median",
        ):
            self.assertGreaterEqual(report["metrics"][name], 0)
        self.assertEqual(len(report["dataset"]["sha256"]), 64)
        self.assertIn("sequential_monitor", report)
        self.assertIn("calibrated_threshold", report["sequential_monitor"]["threshold_calibration"])

    def test_repeated_http_queries_trigger_sequential_monitor(self):
        report = run_benchmark(
            teacher_family="logistic", substitute_family="decision_tree",
            strategy="repeated", budget=25, seed=31,
        )
        monitor = report["sequential_monitor"]
        self.assertTrue(monitor["attack_alerted"])
        self.assertIsNotNone(monitor["attack_detection_delay_queries"])
        self.assertEqual(report["protocol"]["queries_made"], 25)

    def test_probability_output_is_explicit_but_attack_records_are_not_leaked(self):
        report = run_benchmark(
            teacher_family="random_forest", substitute_family="logistic",
            strategy="natural", budget=12, seed=8, expose_scores=True,
        )
        self.assertEqual(report["protocol"]["responses"], "label plus class probabilities")
        self.assertNotIn("query_rows", report)
        self.assertNotIn("probabilities", report)

    def test_http_oracle_requires_bearer_and_validates_schema(self):
        data = load_wine()
        x_train, _, y_train, _ = train_test_split(
            data.data, data.target, test_size=0.25, random_state=4, stratify=data.target,
        )
        from scripts.eval_http_extraction import _estimator
        teacher = _estimator("logistic", 4).fit(x_train, y_train)
        oracle = LocalOracle(teacher, data.data.shape[1], [0, 1, 2])
        try:
            row = np.asarray(x_train[0], dtype=float)
            payload, _ = _api_query(oracle.url, oracle.token, row)
            self.assertIn("label", payload)
            self.assertEqual(oracle.query_count, 1)
            for headers, body, expected in (
                ({}, {"features": row.tolist()}, 401),
                ({"Authorization": f"Bearer {oracle.token}"}, {"features": [1.0]}, 422),
            ):
                request = urllib.request.Request(
                    oracle.url, data=json.dumps(body).encode(), method="POST",
                    headers={"Content-Type": "application/json", **headers},
                )
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(request, timeout=3)
                self.assertEqual(caught.exception.code, expected)
            self.assertEqual(oracle.query_count, 1)
        finally:
            oracle.stop()

    def test_non_loopback_oracle_destination_is_rejected(self):
        for target in (
            "https://example.invalid/predict",
            "http://127.0.0.1:8000@attacker.invalid/predict",
            "http://127.0.0.1:8000/other",
        ):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "loopback"):
                _api_query(target, "not-a-real-token", np.array([0.0]))

    def test_output_defense_comparison_reports_utility_and_extraction_metrics(self):
        plain = run_benchmark(
            teacher_family="logistic", substitute_family="logistic",
            strategy="random", budget=30, seed=41, expose_scores=True,
        )
        quantized = run_benchmark(
            teacher_family="logistic", substitute_family="logistic",
            strategy="random", budget=30, seed=41, defense="ordered_quantization",
            quantization_epsilon=0.05,
        )
        labels = run_benchmark(
            teacher_family="logistic", substitute_family="logistic",
            strategy="random", budget=30, seed=41, expose_scores=True, defense="label_only",
        )
        self.assertEqual(plain["protocol"]["output_defense"], "none")
        self.assertEqual(quantized["protocol"]["responses"], "label plus class probabilities")
        self.assertLessEqual(quantized["metrics"]["output_utility"]["max_l1_shift"], 0.05 + 1e-6)
        self.assertEqual(quantized["metrics"]["output_utility"]["top1_label_agreement_pct"], 100.0)
        self.assertIsNone(labels["metrics"]["output_utility"])
        self.assertEqual(labels["protocol"]["responses"], "label only")

    def test_invalid_budget_and_strategy_are_rejected(self):
        with self.assertRaises(ValueError):
            run_benchmark(budget=0)
        with self.assertRaises(ValueError):
            run_benchmark(strategy="arbitrary")
        with self.assertRaises(ValueError):
            run_benchmark(defense="unknown")


if __name__ == "__main__":
    unittest.main()

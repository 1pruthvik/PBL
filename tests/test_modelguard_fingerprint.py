import json
import unittest

import numpy as np

from modelguard_fingerprint import compare_labels, generate_challenges
from scripts.eval_http_fingerprint import run_fingerprint


class ModelFingerprintTests(unittest.TestCase):
    def test_secret_key_regenerates_same_probe_set_and_different_key_changes_it(self):
        low = [0.0, -1.0]
        high = [1.0, 2.0]
        a, commit_a = generate_challenges(b"private-key-material-01234567890", low, high, 20)
        repeat, commit_repeat = generate_challenges(b"private-key-material-01234567890", low, high, 20)
        other, commit_other = generate_challenges(b"different-private-key-9876543210", low, high, 20)
        self.assertTrue(np.array_equal(a, repeat))
        self.assertEqual(commit_a, commit_repeat)
        self.assertFalse(np.array_equal(a, other))
        self.assertNotEqual(commit_a, commit_other)
        self.assertTrue(np.all(a >= low) and np.all(a <= high))

    def test_match_comparison_reports_exact_interval_without_verdict(self):
        result = compare_labels([0, 1, 2, 0], [0, 1, 1, 0])
        self.assertEqual(result["matches"], 3)
        self.assertEqual(result["challenge_count"], 4)
        self.assertEqual(len(result["agreement_95_ci"]), 2)
        self.assertNotIn("ownership_proven", result)

    def test_end_to_end_fingerprint_uses_only_http_and_does_not_disclose_secret(self):
        secret = b"test-only-private-fingerprint-key"
        report = run_fingerprint(
            owner_family="random_forest", candidate_family="logistic",
            challenge_count=24, seed=19, key=secret,
        )
        serialized = json.dumps(report)
        self.assertNotIn(secret.decode(), serialized)
        self.assertNotIn("challenge_inputs", report)
        self.assertEqual(report["protocol"]["transport"], "authenticated localhost HTTP only")
        self.assertEqual(report["comparison"]["owner_vs_candidate"]["challenge_count"], 24)
        self.assertIn("owner_vs_unrelated_baseline", report["comparison"])
        self.assertIn("not proof", report["disclaimer"])

    def test_rejects_bad_feature_bounds(self):
        with self.assertRaises(ValueError):
            generate_challenges(b"long-enough-secret-key", [1.0], [1.0], 4)
        with self.assertRaises(ValueError):
            generate_challenges(b"short", [0.0], [1.0], 4)


if __name__ == "__main__":
    unittest.main()

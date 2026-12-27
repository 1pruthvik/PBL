import unittest

import numpy as np

from modelguard_sequential_monitor import CalibratedSequentialMonitor


class CalibratedSequentialMonitorTests(unittest.TestCase):
    def test_alert_threshold_is_derived_from_calibration_and_target_fpr(self):
        rows = np.random.default_rng(14).normal(size=(60, 3))
        _, calibration = CalibratedSequentialMonitor.calibrate(rows, session_count=20, target_fpr=0.1)
        self.assertGreaterEqual(calibration["calibrated_threshold"], 0.0)
        self.assertEqual(calibration["target_fpr"], 0.1)
        self.assertEqual(calibration["heldout_benign_sessions"], 6)
        self.assertLess(calibration["risk_tiers"]["warn"]["threshold"], calibration["risk_tiers"]["throttle"]["threshold"])
        self.assertLess(calibration["risk_tiers"]["throttle"]["threshold"], calibration["risk_tiers"]["review"]["threshold"])

    def test_repeated_sequence_triggers_calibrated_reversible_signal(self):
        rows = np.random.default_rng(4).normal(size=(40, 2))
        monitor, _ = CalibratedSequentialMonitor.calibrate(rows, session_count=20, target_fpr=0.1, seed=9)
        results = [monitor.observe([100.0, 100.0]) for _ in range(8)]
        self.assertTrue(any(r["alert"] for r in results))
        self.assertEqual(results[-1]["risk_level"], "review")
        self.assertIn("reversible", results[-1]["recommended_action"])
        self.assertGreaterEqual(monitor.detection_delay, 3)

    def test_invalid_dimensions_and_nonfinite_queries_rejected(self):
        rows = np.random.default_rng(5).normal(size=(20, 2))
        monitor, _ = CalibratedSequentialMonitor.calibrate(rows, session_count=10)
        with self.assertRaises(ValueError):
            monitor.observe([1.0])
        with self.assertRaises(ValueError):
            monitor.observe([float("nan"), 2.0])

    def test_monitor_retains_only_a_bounded_recent_window(self):
        rows = np.random.default_rng(6).normal(size=(30, 2))
        monitor, _ = CalibratedSequentialMonitor.calibrate(rows, session_count=10)
        for row in rows:
            monitor.observe(row)
        self.assertEqual(len(monitor.history), 16)

    def test_recommendation_is_research_only_and_never_a_ban_verdict(self):
        rows = np.random.default_rng(17).normal(size=(40, 2))
        monitor, _ = CalibratedSequentialMonitor.calibrate(rows, session_count=20)
        result = monitor.observe([1.0, 1.0])
        self.assertTrue(result["research_only"])
        self.assertIn(result["confidence_level"], {"none", "low", "medium", "high relative to this calibration only"})
        self.assertIn("not a probability", result["confidence_note"])
        self.assertIn("threshold", result["explanation"])
        self.assertNotIn("block", result["recommended_action"].lower())
        self.assertNotIn("ban", result["recommended_action"].lower())


if __name__ == "__main__":
    unittest.main()

import unittest

from scripts.eval_sequential_monitor_datasets import DATASETS, evaluate


class SequentialMonitorDatasetStudyTests(unittest.TestCase):
    def test_metadata_cites_separate_sources_and_licenses(self):
        self.assertGreaterEqual(len(DATASETS), 4)
        self.assertEqual(len({entry["source_url"] for entry in DATASETS.values()}), len(DATASETS))
        for entry in DATASETS.values():
            self.assertTrue(entry["source_url"].startswith("https://archive.ics.uci.edu/"))
            self.assertEqual(entry["license"], "CC BY 4.0")
            self.assertIn("creativecommons.org/licenses/by/4.0", entry["license_url"])

    def test_dataset_report_is_research_only_with_per_source_results(self):
        report = evaluate(names=["wine", "iris"], seed=12, target_fpr=0.1)
        self.assertIn("research-only", report["scope"])
        self.assertEqual([entry["name"] for entry in report["results"]], ["wine", "iris"])
        for entry in report["results"]:
            self.assertIn("source_url", entry)
            self.assertIn("license_url", entry)
            self.assertTrue(entry["example_recommendation"]["confidence_note"])
            self.assertIn("heldout_benign_fpr_95_ci", entry["calibration"])


if __name__ == "__main__":
    unittest.main()

import json
import tempfile
import unittest
from pathlib import Path

from scripts.eval_generated_dataset import clopper_pearson_95, evaluate_dataset
from scripts.generate_synthetic_eval_gemini import (
    CATEGORIES,
    generate_dataset,
    load_gemini_api_key,
    main as gen_main,
    validate_session_items,
)


class GeminiEvalToolingTests(unittest.TestCase):
    def test_validate_session_items_rejects_malformed_and_pii(self):
        with self.assertRaises(ValueError):
            validate_session_items("not-a-list", 4)
        with self.assertRaises(ValueError):
            validate_session_items(["too short"] * 3, 4)
        with self.assertRaises(ValueError):
            validate_session_items(["ok sentence", "bad\x00byte", "ok sentence", "ok sentence"], 4)
        with self.assertRaises(ValueError):
            validate_session_items(["Contact me at alice@example.com for details", "good one", "good two", "good three"], 4)
        with self.assertRaises(ValueError):
            validate_session_items(["x" * 501, "good one", "good two", "good three"], 4)

        cleaned = validate_session_items(["  Great   movie!  ", "Bad hotel.", "Okay app.", "Nice book."], 4)
        self.assertEqual(cleaned[0], "Great movie!")

    def test_dry_run_makes_no_api_calls_and_never_prints_key(self):
        rc = gen_main(["--dry-run", "--sessions-per-category", "1", "--items-per-session", "4"])
        self.assertEqual(rc, 0)

    def test_generate_dataset_with_mock_caller_omits_api_key_and_evaluates(self):
        fake_key = "SUPER_SECRET_FAKE_GEMINI_KEY_NEVER_SAVE"

        def mock_caller(*, api_key, model, prompt, temperature):
            if "repeat them verbatim" in prompt:
                return ["The movie was good."] * 14
            if "paraphrases" in prompt:
                return ["This movie is really great and worth watching."] * 14
            if "template" in prompt:
                topics = ["movie", "book", "app", "hotel", "game", "course", "trip", "meal", "park", "show", "bike", "lamp", "pen", "mug"]
                return [f"The {t} was fine." for t in topics]
            return [f"Distinct ordinary review number {i} about topic {i * 7} with varied wording." for i in range(14)]

        dataset = generate_dataset(
            model="gemini-2.5-flash",
            sessions_per_category=2,
            items_per_session=14,
            temperature=0.7,
            api_key=fake_key,
            caller=mock_caller,
        )
        serialized = json.dumps(dataset)
        self.assertNotIn(fake_key, serialized)
        self.assertEqual(set(dataset["category_counts"].keys()), set(CATEGORIES))
        self.assertEqual(dataset["total_sessions"], 8)
        self.assertEqual(len(dataset["dataset_sha256"]), 64)

        report = evaluate_dataset(dataset)
        self.assertFalse(report["monitor_config"]["enable_cross_account_signal"])
        self.assertIn("SYNTHETIC", report["disclaimer"])
        by_cat = {row["category"]: row for row in report["categories"]}
        self.assertEqual(by_cat["repeated_prompts"]["review_rate_pct"], 100.0)
        self.assertEqual(by_cat["paraphrases"]["review_rate_pct"], 100.0)
        self.assertEqual(by_cat["benign_varied"]["review_rate_pct"], 0.0)

    def test_load_gemini_api_key_from_temp_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("# comment\nGEMINI_API_KEY='test-local-key-value'\n", encoding="utf-8")
            self.assertEqual(load_gemini_api_key(env_file), "test-local-key-value")

    def test_clopper_pearson_bounds_match_expected(self):
        lo, hi = clopper_pearson_95(0, 20)
        self.assertEqual(lo, 0.0)
        self.assertGreater(hi, 0.13)
        self.assertLess(hi, 0.18)

    def test_caps_reject_oversized_generation_requests(self):
        with self.assertRaises(ValueError):
            generate_dataset(sessions_per_category=21, items_per_session=12, caller=lambda **_: [])
        with self.assertRaises(ValueError):
            generate_dataset(sessions_per_category=1, items_per_session=33, caller=lambda **_: [])


if __name__ == "__main__":
    unittest.main()

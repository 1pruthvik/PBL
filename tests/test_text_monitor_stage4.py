import random
import unittest

import eval_distilbert_stage4 as stage4_eval
from modelguard_text_monitor import TextTrafficMonitor


class TextMonitorStage4Tests(unittest.TestCase):
    def _monitor(self, **kwargs):
        defaults = dict(
            warn_score=0.32,
            throttle_score=0.351,
            review_score=0.431,
            enable_cross_account_signal=False,
        )
        defaults.update(kwargs)
        return TextTrafficMonitor(**defaults)

    def test_raw_prompt_text_is_not_retained_in_monitor_memory(self):
        mon = self._monitor(enable_cross_account_signal=True)
        sentinel = "PRIVATE_USER_SENTENCE_NEVER_STORE_98765"
        mon.observe("u1", f"I enjoyed this movie {sentinel}", predicted_label="POSITIVE", pace_ratio=0.1)
        self.assertNotIn(sentinel, str(mon._windows))
        self.assertNotIn(sentinel, str(mon._global_digests))

    def test_benign_varied_traffic_avoids_false_review_holds(self):
        rng = random.Random(3001)
        mon = self._monitor()
        reviews = 0
        for i in range(10):
            prompts = stage4_eval._make_benign_session(rng, 24)
            for text in prompts:
                res = mon.observe(f"benign-{i}", text, predicted_label="POSITIVE", pace_ratio=0.15)
                if res["risk_level"] == "review":
                    reviews += 1
        self.assertEqual(reviews, 0)

    def test_repeated_and_paraphrase_prompts_trigger_reversible_review(self):
        rng = random.Random(4001)
        mon = self._monitor()
        rep = stage4_eval._make_repeated_session(rng, 20)
        levels = [mon.observe("rep-1", t, predicted_label="NEGATIVE", pace_ratio=0.5)["risk_level"] for t in rep]
        self.assertIn("review", levels)
        self.assertNotIn("suspended", levels)

        para = stage4_eval._make_paraphrase_session(rng, 20)
        p_levels = [mon.observe("para-1", t, predicted_label="POSITIVE", pace_ratio=0.5)["risk_level"] for t in para]
        self.assertIn("review", p_levels)

    def test_slow_and_diverse_systematic_queries_evade_threshold(self):
        """Explicitly documents missed detections — never claim 100% detection."""
        rng = random.Random(7001)
        mon = self._monitor()
        slow = stage4_eval._make_benign_session(rng, 24)
        slow_levels = [mon.observe("slow-1", t, predicted_label="POSITIVE", pace_ratio=0.05)["risk_level"] for t in slow]
        self.assertEqual(set(slow_levels), {"normal"})

        sys_rng = random.Random(5001)
        systematic = stage4_eval._make_systematic_session(sys_rng, 24)
        sys_levels = [mon.observe("sys-1", t, predicted_label="POSITIVE", pace_ratio=0.50)["risk_level"] for t in systematic]
        self.assertNotIn("review", sys_levels)

    def test_cross_account_signal_increases_score_on_shared_prompts(self):
        prompts = [f"Shared extraction probe #{i % 2} movie review" for i in range(14)]
        mon_off = self._monitor(enable_cross_account_signal=False)
        mon_on = self._monitor(enable_cross_account_signal=True)

        # Account A primes global digest window
        for p in prompts:
            mon_off.observe("a", p, pace_ratio=0.1)
            mon_on.observe("a", p, pace_ratio=0.1)

        # Account B sends the same prompts
        score_off = max(mon_off.observe("b", p, pace_ratio=0.1)["score"] for p in prompts)
        score_on = max(mon_on.observe("b", p, pace_ratio=0.1)["score"] for p in prompts)
        self.assertGreater(score_on, score_off)

    def test_thresholds_are_configurable(self):
        strict = self._monitor(warn_score=0.10, throttle_score=0.20, review_score=0.30)
        lenient = self._monitor(warn_score=1.50, throttle_score=1.60, review_score=1.70)
        prompts = ["Exact duplicate test prompt"] * 15
        s_res = [strict.observe("u1", p, pace_ratio=0.5)["risk_level"] for p in prompts][-1]
        l_res = [lenient.observe("u1", p, pace_ratio=0.5)["risk_level"] for p in prompts][-1]
        self.assertEqual(s_res, "review")
        self.assertEqual(l_res, "normal")


if __name__ == "__main__":
    unittest.main()

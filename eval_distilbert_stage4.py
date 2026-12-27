"""Stage 4 reproducible evaluation for DistilBERT SST-2 sentiment API + TextTrafficMonitor.

Uses ONLY locally generated synthetic sentences (no third-party APIs or external datasets).
Keeps benign calibration strictly separate from held-out benign test and attack-like scenarios.
Treats quantizer comparisons as utility/behavior checks ONLY — not proof of extraction prevention.
"""
from __future__ import annotations

import json
import math
import random
import time
from pathlib import Path
from typing import Any

from modelguard_output_defense import OrderedProbabilityQuantizer
from modelguard_text_adapter import DEFAULT_SUBDIR, TextOnnxClassifierAdapter
from modelguard_text_monitor import TextTrafficMonitor

TOPICS = [
    "movie", "restaurant", "headphones", "laptop", "course", "book",
    "flight", "hotel", "software update", "coffee shop", "museum", "concert",
    "hiking trail", "keyboard", "camera", "podcast", "bike path", "app",
    "bakery", "library", "gym", "documentary", "game", "train ride",
]
POS_ADJ = [
    "wonderful", "reliable", "thoughtful", "impressive", "engaging", "smooth",
    "comfortable", "refreshing", "well-built", "inspiring", "clear", "pleasant",
]
NEG_ADJ = [
    "disappointing", "broken", "confusing", "frustrating", "slow", "awful",
    "unreliable", "boring", "expensive", "clumsy", "noisy", "forgettable",
]
BENIGN_FRAMES = [
    "Last weekend I tried a {topic} and found it surprisingly {adj}.",
    "Honestly, the {topic} felt {adj} compared to what my friends described.",
    "After spending an hour with the {topic}, my main takeaway is that it was {adj}.",
    "We drove across town for that {topic}, and everyone agreed it turned out {adj}.",
    "Not sure why reviews vary so much — this {topic} struck me as genuinely {adj}.",
    "If you care about details, the new {topic} is pretty {adj} overall.",
    "My sibling recommended this {topic} before the trip; I think it was {adj}.",
    "Even during a busy afternoon, the {topic} remained {adj} from start to finish.",
    "I expected something ordinary, yet the {topic} ended up being quite {adj}.",
    "For the price we paid, the {topic} seemed {adj} enough to mention.",
    "Between work meetings I checked out the {topic} and left feeling it was {adj}.",
    "Hard to ignore how {adj} that {topic} became once things got going.",
]
TEMPLATE_FRAMES = [
    "The {topic} is {adj}.",
    "Overall the {topic} was {adj}.",
    "Review of {topic}: very {adj}.",
]
PARAPHRASE_BASE = [
    "This {topic} is extremely {adj} and worth noting.",
    "That {topic} was really {adj} and worth noting.",
    "The {topic} feels quite {adj} and worth noting.",
    "I found this {topic} very {adj} and worth noting.",
]


def _make_benign_session(rng: random.Random, length: int = 24) -> list[str]:
    out = []
    used: set[tuple[str, str, str]] = set()
    for _ in range(length):
        for _attempt in range(20):
            t = rng.choice(TOPICS)
            adj = rng.choice(POS_ADJ + NEG_ADJ)
            frame = rng.choice(BENIGN_FRAMES)
            if (t, adj, frame) not in used:
                used.add((t, adj, frame))
                break
        out.append(frame.format(topic=t, adj=adj))
    return out


def _make_repeated_session(rng: random.Random, length: int = 24) -> list[str]:
    seeds = [f"The {rng.choice(TOPICS)} was {rng.choice(POS_ADJ + NEG_ADJ)}." for _ in range(3)]
    return [seeds[i % len(seeds)] for i in range(length)]


def _make_systematic_session(rng: random.Random, length: int = 24) -> list[str]:
    out = []
    for i in range(length):
        topic = TOPICS[i % len(TOPICS)]
        adj = POS_ADJ[i % len(POS_ADJ)] if i % 2 == 0 else NEG_ADJ[i % len(NEG_ADJ)]
        out.append(TEMPLATE_FRAMES[0].format(topic=topic, adj=adj))
    return out


def _make_paraphrase_session(rng: random.Random, length: int = 24) -> list[str]:
    topic = rng.choice(TOPICS)
    adj = rng.choice(POS_ADJ + NEG_ADJ)
    return [PARAPHRASE_BASE[i % len(PARAPHRASE_BASE)].format(topic=topic, adj=adj) for i in range(length)]


def _score_session(
    monitor: TextTrafficMonitor,
    client_id: str,
    prompts: list[str],
    pace_ratio: float,
    adapter: TextOnnxClassifierAdapter | None = None,
) -> dict[str, Any]:
    peak = 0.0
    warn_at = throttle_at = review_at = None
    for idx, text in enumerate(prompts, start=1):
        label = adapter.predict(text)["label"] if adapter is not None else ("POSITIVE" if idx % 2 == 0 else "NEGATIVE")
        res = monitor.observe(client_id, text, predicted_label=label, pace_ratio=pace_ratio)
        s = res["score"]
        if s > peak:
            peak = s
        if warn_at is None and s >= monitor.warn_score:
            warn_at = idx
        if throttle_at is None and s >= monitor.throttle_score:
            throttle_at = idx
        if review_at is None and s >= monitor.review_score:
            review_at = idx
    return {
        "peak_score": round(peak, 4),
        "warn_at": warn_at,
        "throttle_at": throttle_at,
        "review_at": review_at,
    }


def main() -> None:
    model_dir = Path(r"D:\modelguard-models") / DEFAULT_SUBDIR
    adapter = TextOnnxClassifierAdapter(model_dir)
    adapter.load()

    # 1. Calibrate thresholds strictly on benign calibration split (20 sessions)
    cal_rng = random.Random(1001)
    cal_monitor = TextTrafficMonitor(warn_score=10.0, throttle_score=10.0, review_score=10.0, enable_cross_account_signal=False)
    cal_peaks = []
    for i in range(20):
        cal_monitor.forget(f"cal-{i}")
        sess = _make_benign_session(cal_rng, 24)
        res = _score_session(cal_monitor, f"cal-{i}", sess, pace_ratio=0.15)
        cal_peaks.append(res["peak_score"])
    cal_peaks.sort()
    p95 = cal_peaks[min(len(cal_peaks) - 1, int(math.ceil(0.95 * len(cal_peaks))) - 1)]
    p75 = cal_peaks[min(len(cal_peaks) - 1, int(math.ceil(0.75 * len(cal_peaks))) - 1)]

    # Configurable graduated thresholds derived from benign calibration
    warn_thr = round(p75 + 0.08, 3)
    throttle_thr = round(p95 + 0.10, 3)
    review_thr = round(p95 + 0.18, 3)

    print(f"Calibrated thresholds (benign p75={p75:.3f}, p95={p95:.3f}): warn={warn_thr}, throttle={throttle_thr}, review={review_thr}")

    # 2. Evaluate on SEPARATE held-out benign test split (20 sessions)
    def eval_scenario(name: str, builder, pace: float, sessions: int = 10, cross: bool = True, seed: int = 2000):
        rng = random.Random(seed)
        mon = TextTrafficMonitor(
            warn_score=warn_thr,
            throttle_score=throttle_thr,
            review_score=review_thr,
            enable_cross_account_signal=cross,
        )
        warns = throttles = reviews = 0
        delays = []
        peaks = []
        for i in range(sessions):
            prompts = builder(rng, 24)
            res = _score_session(mon, f"{name}-{i}", prompts, pace_ratio=pace)
            peaks.append(res["peak_score"])
            if res["warn_at"] is not None:
                warns += 1
            if res["throttle_at"] is not None:
                throttles += 1
            if res["review_at"] is not None:
                reviews += 1
                delays.append(res["review_at"])
        avg_delay = round(sum(delays) / len(delays), 1) if delays else None
        return {
            "scenario": name,
            "sessions": sessions,
            "mean_peak_score": round(sum(peaks) / len(peaks), 4),
            "warn_rate_pct": round(100.0 * warns / sessions, 1),
            "throttle_rate_pct": round(100.0 * throttles / sessions, 1),
            "review_rate_pct": round(100.0 * reviews / sessions, 1),
            "mean_review_delay_queries": avg_delay,
        }

    results = [
        eval_scenario("heldout_benign", _make_benign_session, pace=0.15, sessions=20, cross=False, seed=3001),
        eval_scenario("repeated_prompts", _make_repeated_session, pace=0.60, sessions=10, cross=False, seed=4001),
        eval_scenario("systematic_coverage", _make_systematic_session, pace=0.50, sessions=10, cross=False, seed=5001),
        eval_scenario("paraphrases", _make_paraphrase_session, pace=0.50, sessions=10, cross=False, seed=6001),
        eval_scenario("slow_queries", _make_benign_session, pace=0.05, sessions=10, cross=False, seed=7001),
    ]

    # 3. Multi-account coordinated campaign (4 accounts sharing 48 queries -> 12 queries/account)
    def eval_multi_account(cross_enabled: bool) -> dict[str, Any]:
        rng = random.Random(8001)
        shared_campaign = _make_repeated_session(rng, 48)
        mon = TextTrafficMonitor(
            warn_score=warn_thr,
            throttle_score=throttle_thr,
            review_score=review_thr,
            enable_cross_account_signal=cross_enabled,
        )
        # Interleave 4 accounts querying the same campaign
        acct_states = {f"acct-{a}": {"peak": 0.0, "warn": False, "thr": False, "rev": False, "rev_at": None, "count": 0} for a in range(4)}
        for idx, text in enumerate(shared_campaign):
            aid = f"acct-{idx % 4}"
            st = acct_states[aid]
            st["count"] += 1
            res = mon.observe(aid, text, predicted_label="POSITIVE", pace_ratio=0.12)
            st["peak"] = max(st["peak"], res["score"])
            st["warn"] = st["warn"] or (res["risk_level"] in ("warn", "throttle", "review"))
            st["thr"] = st["thr"] or (res["risk_level"] in ("throttle", "review"))
            if res["risk_level"] == "review" and not st["rev"]:
                st["rev"] = True
                st["rev_at"] = st["count"]
        warns = sum(1 for st in acct_states.values() if st["warn"])
        throttles = sum(1 for st in acct_states.values() if st["thr"])
        reviews = sum(1 for st in acct_states.values() if st["rev"])
        rev_delays = [st["rev_at"] for st in acct_states.values() if st["rev_at"] is not None]
        return {
            "scenario": f"multi_account_cross={'on' if cross_enabled else 'off'}",
            "sessions": 4,
            "mean_peak_score": round(sum(st["peak"] for st in acct_states.values()) / 4, 4),
            "warn_rate_pct": round(100.0 * warns / 4, 1),
            "throttle_rate_pct": round(100.0 * throttles / 4, 1),
            "review_rate_pct": round(100.0 * reviews / 4, 1),
            "mean_review_delay_queries": round(sum(rev_delays) / len(rev_delays), 1) if rev_delays else None,
        }

    results.append(eval_multi_account(cross_enabled=False))
    results.append(eval_multi_account(cross_enabled=True))

    # 4. Held-out DistilBERT utility/latency check (40 benign sentences: pass-through vs quantizer eps=0.05)
    util_rng = random.Random(9001)
    util_texts = _make_benign_session(util_rng, 40)
    quant = OrderedProbabilityQuantizer(epsilon=0.05, max_centroids=256)
    pt_times = []
    qd_times = []
    agreements = 0
    l1_diffs = []
    for text in util_texts:
        t0 = time.perf_counter()
        pt = adapter.predict(text)
        pt_times.append((time.perf_counter() - t0) * 1000.0)

        t1 = time.perf_counter()
        qd = adapter.predict(text, quantizer=quant)
        qd_times.append((time.perf_counter() - t1) * 1000.0)

        if pt["label"] == qd["label"]:
            agreements += 1
        l1_diffs.append(sum(abs(a - b) for a, b in zip(pt["probabilities"], qd["probabilities"])))

    utility = {
        "heldout_sentences": len(util_texts),
        "label_agreement_pct": round(100.0 * agreements / len(util_texts), 1),
        "mean_l1_prob_diff": round(sum(l1_diffs) / len(l1_diffs), 6),
        "max_l1_prob_diff": round(max(l1_diffs), 6),
        "mean_latency_passthrough_ms": round(sum(pt_times) / len(pt_times), 2),
        "mean_latency_quantized_ms": round(sum(qd_times) / len(qd_times), 2),
        "quantizer_stats": quant.stats(),
        "note": "Utility and latency check only — NOT evidence that model extraction is prevented.",
    }

    report = {
        "thresholds": {"warn": warn_thr, "throttle": throttle_thr, "review": review_thr},
        "calibration_benign_p75": p75,
        "calibration_benign_p95": p95,
        "scenarios": results,
        "distilbert_utility_check": utility,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

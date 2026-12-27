"""Offline evaluator for generated synthetic evaluation datasets.

Makes ZERO Gemini API calls and ZERO network calls. Does NOT modify monitor
thresholds automatically. Cross-account matching stays OFF by default.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modelguard_text_monitor import TextTrafficMonitor


def _binom_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * (p ** i) * ((1.0 - p) ** (n - i)) for i in range(k + 1))


def clopper_pearson_95(k: int, n: int) -> tuple[float, float]:
    """Exact two-sided 95% Clopper-Pearson confidence interval using stdlib math."""
    if n <= 0:
        return (0.0, 1.0)
    alpha = 0.05

    def _bisect_lower() -> float:
        if k == 0:
            return 0.0
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2.0
            tail = 1.0 - _binom_cdf(k - 1, n, mid)
            if tail > alpha / 2.0:
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2.0

    def _bisect_upper() -> float:
        if k == n:
            return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2.0
            tail = _binom_cdf(k, n, mid)
            if tail < alpha / 2.0:
                hi = mid
            else:
                lo = mid
        return (lo + hi) / 2.0

    return (round(_bisect_lower(), 4), round(_bisect_upper(), 4))


def evaluate_dataset(
    dataset: dict[str, Any],
    *,
    warn_score: float = 0.32,
    throttle_score: float = 0.351,
    review_score: float = 0.431,
    enable_cross_account: bool = False,
) -> dict[str, Any]:
    """Evaluate a loaded synthetic dataset against TextTrafficMonitor by category."""
    sessions = dataset.get("sessions")
    if not isinstance(sessions, list) or not sessions:
        raise ValueError("Dataset must contain a non-empty 'sessions' list.")

    by_category: dict[str, list[dict[str, Any]]] = {}
    for sess in sessions:
        cat = str(sess.get("category", "unknown"))
        prompts = sess.get("prompts")
        if not isinstance(prompts, list) or not prompts:
            continue
        by_category.setdefault(cat, []).append(sess)

    # Default pace hints mirror realistic category differences without altering thresholds.
    pace_map = {
        "benign_varied": 0.15,
        "repeated_prompts": 0.60,
        "paraphrases": 0.50,
        "systematic_coverage": 0.50,
    }

    category_results: list[dict[str, Any]] = []
    for cat, cat_sessions in sorted(by_category.items()):
        mon = TextTrafficMonitor(
            warn_score=warn_score,
            throttle_score=throttle_score,
            review_score=review_score,
            enable_cross_account_signal=enable_cross_account,
        )
        pace = pace_map.get(cat, 0.25)
        warns = throttles = reviews = 0
        peaks: list[float] = []
        delays: list[int] = []

        for sess in cat_sessions:
            sid = str(sess.get("session_id", "sess"))
            peak = 0.0
            got_warn = got_thr = got_rev = False
            rev_at = None
            for idx, text in enumerate(sess["prompts"], start=1):
                res = mon.observe(sid, str(text), pace_ratio=pace)
                s = float(res["score"])
                if s > peak:
                    peak = s
                if res["risk_level"] in ("warn", "throttle", "review"):
                    got_warn = True
                if res["risk_level"] in ("throttle", "review"):
                    got_thr = True
                if res["risk_level"] == "review" and not got_rev:
                    got_rev = True
                    rev_at = idx
            peaks.append(peak)
            warns += int(got_warn)
            throttles += int(got_thr)
            reviews += int(got_rev)
            if rev_at is not None:
                delays.append(rev_at)

        n = len(cat_sessions)
        ci_low, ci_high = clopper_pearson_95(reviews, n)
        category_results.append({
            "category": cat,
            "sessions": n,
            "mean_peak_score": round(sum(peaks) / n, 4),
            "warn_count": warns,
            "warn_rate_pct": round(100.0 * warns / n, 1),
            "throttle_count": throttles,
            "throttle_rate_pct": round(100.0 * throttles / n, 1),
            "review_count": reviews,
            "review_rate_pct": round(100.0 * reviews / n, 1),
            "review_ci95_low_pct": round(100.0 * ci_low, 1),
            "review_ci95_high_pct": round(100.0 * ci_high, 1),
            "mean_review_delay_queries": round(sum(delays) / len(delays), 1) if delays else None,
        })

    return {
        "dataset_sha256": dataset.get("dataset_sha256"),
        "source_model": dataset.get("model"),
        "monitor_config": {
            "warn_score": warn_score,
            "throttle_score": throttle_score,
            "review_score": review_score,
            "enable_cross_account_signal": enable_cross_account,
        },
        "categories": category_results,
        "disclaimer": (
            "SYNTHETIC EVALUATION ONLY: These examples are Gemini-generated synthetic sentences, "
            "NOT real user traffic. Results do NOT establish real-world false-positive rates or "
            "prove model-extraction resistance. Thresholds were NOT auto-modified."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate a generated synthetic dataset offline (no API calls).")
    parser.add_argument("--dataset", required=True, help="Path to generated JSON dataset under instance/evaluation/")
    parser.add_argument("--warn-score", type=float, default=0.32)
    parser.add_argument("--throttle-score", type=float, default=0.351)
    parser.add_argument("--review-score", type=float, default=0.431)
    parser.add_argument("--cross-account", action="store_true", help="Enable experimental cross-account signal (default: OFF)")
    parser.add_argument("--out", default="", help="Optional path to save evaluation report JSON")
    args = parser.parse_args(argv)

    path = Path(args.dataset)
    if not path.is_file():
        print(f"Dataset file not found: {path}", file=sys.stderr)
        return 1

    dataset = json.loads(path.read_text(encoding="utf-8"))
    report = evaluate_dataset(
        dataset,
        warn_score=args.warn_score,
        throttle_score=args.throttle_score,
        review_score=args.review_score,
        enable_cross_account=args.cross_account,
    )
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

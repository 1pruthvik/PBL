"""Research-only empirical sequential novelty study for tabular query sequences.

This module reports risk-tiered recommendations for controlled evaluation. It
must not be connected to production serving, access denial, or account sanctions.
The calibration set defines the benign nearest-neighbor distribution and the
sequential alarm threshold. No fixed attack labels or precomputed result values
are embedded in this module. Use only owner-authorized datasets/models.
"""
from __future__ import annotations

import math
import random
from typing import Iterable

import numpy as np


def _distance(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(a - b))))


def _exact_binomial_interval(successes: int, trials: int, alpha: float = 0.05) -> tuple[float, float]:
    """Two-sided exact Clopper-Pearson interval using standard-library arithmetic."""
    if trials <= 0:
        return 0.0, 1.0

    def cdf(k: int, probability: float) -> float:
        return sum(math.comb(trials, i) * probability**i * (1 - probability)**(trials - i)
                   for i in range(k + 1))

    if successes == 0:
        lower = 0.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(64):
            mid = (lo + hi) / 2
            if 1 - cdf(successes - 1, mid) > alpha / 2:
                hi = mid
            else:
                lo = mid
        lower = (lo + hi) / 2
    if successes == trials:
        upper = 1.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(64):
            mid = (lo + hi) / 2
            if cdf(successes, mid) < alpha / 2:
                hi = mid
            else:
                lo = mid
        upper = (lo + hi) / 2
    return round(lower, 4), round(upper, 4)


class CalibratedSequentialMonitor:
    """CUSUM-style detector calibrated on held-out benign query sequences."""

    def __init__(self, center: np.ndarray, scale: np.ndarray, mean_log_distance: float,
                 threshold: float, warn_threshold: float, throttle_threshold: float, min_history: int = 2):
        self.center = np.asarray(center, dtype=float)
        self.scale = np.maximum(np.asarray(scale, dtype=float), np.finfo(float).eps)
        self.mean_log_distance = float(mean_log_distance)
        self.threshold = float(threshold)
        self.warn_threshold = float(warn_threshold)
        self.throttle_threshold = float(throttle_threshold)
        self.min_history = int(min_history)
        self.risk_level = "normal"
        self.history: list[np.ndarray] = []
        self.total_queries = 0
        self.cusum = 0.0
        self.max_score = 0.0
        self.detection_delay: int | None = None

    @classmethod
    def calibrate(cls, reference_rows: Iterable[Iterable[float]], *, session_count: int = 30,
                  session_length: int | None = None, target_fpr: float = 0.05,
                  warn_quantile: float | None = None, throttle_quantile: float | None = None,
                  seed: int = 73) -> tuple["CalibratedSequentialMonitor", dict]:
        rows = np.asarray(list(reference_rows), dtype=float)
        if rows.ndim != 2 or rows.shape[0] < 8 or rows.shape[1] < 1 or not np.isfinite(rows).all():
            raise ValueError("reference_rows must be a finite 2D matrix with at least 8 rows")
        if session_count < 4:
            raise ValueError("session_count must be at least 4 to separate calibration and check sessions")
        if not 0 < target_fpr < 1:
            raise ValueError("target_fpr must be between 0 and 1")
        review_quantile = 1.0 - target_fpr
        warn_q = review_quantile * 0.75 if warn_quantile is None else float(warn_quantile)
        throttle_q = review_quantile * 0.90 if throttle_quantile is None else float(throttle_quantile)
        if not 0 < warn_q < throttle_q < review_quantile:
            raise ValueError("risk-tier quantiles must satisfy 0 < warn < throttle < 1-target_fpr")
        center = rows.mean(axis=0)
        scale = rows.std(axis=0, ddof=1)
        scale = np.where(scale > np.finfo(float).eps, scale, 1.0)
        normalized = (rows - center) / scale
        length = min(int(session_length or max(4, min(rows.shape[0], 32))), rows.shape[0])
        if length < 2:
            raise ValueError("session_length must be at least 2")
        rng = random.Random(seed)
        session_logs: list[list[float]] = []
        for _ in range(session_count):
            indexes = rng.sample(range(len(normalized)), k=min(length, len(normalized)))
            sequence = [normalized[index] for index in indexes]
            distances = []
            for i in range(1, len(sequence)):
                prev = sequence[max(0, i - 16):i]
                distances.append(min(_distance(sequence[i], past) for past in prev))
            positive_logs = [math.log(max(d, np.finfo(float).eps)) for d in distances]
            session_logs.append(positive_logs)
        split = max(2, int(math.floor(session_count * 0.7)))
        calibration_logs = [value for logs in session_logs[:split] for value in logs]
        if not calibration_logs:
            raise ValueError("not enough benign sequence observations for calibration")
        mean_log = float(np.mean(calibration_logs))
        all_session_scores = [cls._scores(logs, mean_log) for logs in session_logs]
        calibration_scores = [max(scores, default=0.0) for scores in all_session_scores[:split]]
        check_scores = [max(scores, default=0.0) for scores in all_session_scores[split:]]
        calibration_scores.sort()
        index = min(len(calibration_scores) - 1, max(0, math.ceil((1 - target_fpr) * len(calibration_scores)) - 1))
        threshold = calibration_scores[index]
        warn_threshold = float(np.quantile(calibration_scores, warn_q, method="linear"))
        throttle_threshold = float(np.quantile(calibration_scores, throttle_q, method="linear"))
        monitor = cls(center, scale, mean_log, threshold, warn_threshold, throttle_threshold)
        false_alerts = sum(score >= threshold for score in check_scores)
        return monitor, {
            "target_fpr": float(target_fpr),
            "calibration_sessions": len(calibration_scores),
            "heldout_benign_sessions": len(check_scores),
            "heldout_benign_false_alerts": int(false_alerts),
            "heldout_benign_fpr": false_alerts / max(1, len(check_scores)),
            "heldout_benign_fpr_95_ci": _exact_binomial_interval(false_alerts, len(check_scores)),
            "calibrated_threshold": threshold,
            "risk_tiers": {
                "warn": {"calibration_quantile": warn_q, "confidence_level": "low", "threshold": warn_threshold, "action": "annotate and continue"},
                "throttle": {"calibration_quantile": throttle_q, "confidence_level": "medium", "threshold": throttle_threshold, "action": "reversible rate reduction"},
                "review": {"calibration_quantile": review_quantile, "confidence_level": "high relative to this calibration only", "threshold": threshold, "action": "reversible human-review hold"},
            },
            "mean_log_nearest_distance": mean_log,
            "session_length": length,
        }

    @staticmethod
    def _scores(log_distances: list[float], mean_log: float | None = None) -> list[float]:
        if mean_log is None:
            mean_log = float(np.mean(log_distances)) if log_distances else 0.0
        score = 0.0
        values = []
        for observed in log_distances:
            score = max(0.0, score + mean_log - observed)
            values.append(score)
        return values

    def observe(self, row: Iterable[float]) -> dict:
        value = np.asarray(list(row), dtype=float)
        if value.shape != self.center.shape or not np.isfinite(value).all():
            raise ValueError("query must match calibrated feature shape and contain only finite values")
        normalized = (value - self.center) / self.scale
        distance = None
        if self.total_queries >= self.min_history:
            distance = min(_distance(normalized, prior) for prior in self.history[-16:])
            log_distance = math.log(max(distance, np.finfo(float).eps))
            self.cusum = max(0.0, self.cusum + self.mean_log_distance - log_distance)
        self.history.append(normalized)
        self.total_queries += 1
        if len(self.history) > 16:
            del self.history[:-16]
        self.max_score = max(self.max_score, self.cusum)
        if self.cusum >= self.threshold:
            current_risk = "review"
            if self.detection_delay is None:
                self.detection_delay = self.total_queries
        elif self.cusum > self.throttle_threshold:
            current_risk = "throttle"
        elif self.cusum > self.warn_threshold:
            current_risk = "warn"
        else:
            current_risk = "normal"
        rank = {"normal": 0, "warn": 1, "throttle": 2, "review": 3}
        self.risk_level = current_risk
        actions = {
            "normal": "no additional action; continue ordinary service",
            "warn": "annotate and continue; do not restrict access",
            "throttle": "consider a reversible rate reduction; do not deny access",
            "review": "recommend a reversible human-review hold; do not treat as a finding of misuse",
        }
        thresholds = {"normal": 0.0, "warn": self.warn_threshold,
                      "throttle": self.throttle_threshold, "review": self.threshold}
        tier_names = {"normal": "below the warning threshold", "warn": "above the calibrated warning quantile",
                      "throttle": "above the calibrated throttle quantile",
                      "review": "at or above the calibrated review threshold"}
        return {
            "score": self.cusum,
            "alert": current_risk == "review",
            "risk_level": current_risk,
            "confidence_level": {"normal": "none", "warn": "low", "throttle": "medium", "review": "high relative to this calibration only"}[current_risk],
            "recommended_action": actions[current_risk],
            "explanation": f"CUSUM {self.cusum:.6g} is {tier_names[current_risk]} (tier threshold {thresholds[current_risk]:.6g}).",
            "confidence_note": "Research-only empirical calibration rank, not a probability of extraction or misuse. "
                "The held-out benign false-alert estimate and its interval are in threshold_calibration; small session counts imply high uncertainty.",
            "research_only": True,
            "query_count": self.total_queries,
            "detection_delay": self.detection_delay,
            "nearest_distance": distance,
        }

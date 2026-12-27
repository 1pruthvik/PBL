"""Isolated synthetic research baseline and benign-calibrated query monitor."""
from __future__ import annotations

import math
import random
import time
import uuid
from typing import Any

FEATURES = ["attendance", "practice", "prior_score", "sleep_hours"]
SEED = 42
BENIGN_FEATURE_STATS = ((0.68, 0.13), (0.54, 0.20), (0.48, 0.24), (0.55, 0.16))


def sigmoid(z: float) -> float:
    z = max(-30.0, min(30.0, float(z)))
    return 1.0 / (1.0 + math.exp(-z))


def make_rows(n: int, seed: int) -> list[tuple[list[float], int]]:
    r = random.Random(seed)
    rows: list[tuple[list[float], int]] = []
    for _ in range(n):
        x = [r.random(), r.random(), r.random(), r.random()]
        logit = -3.0 + 1.7 * x[0] + 1.9 * x[1] + 2.8 * x[2] + 0.35 * x[3] + r.gauss(0, 0.48)
        rows.append((x, int(r.random() < sigmoid(logit))))
    return rows


def fit(rows: list[tuple[list[float], int]], steps: int = 1400, rate: float = 0.28, l2: float = 0.001) -> list[float]:
    w = [0.0] * 5
    n = max(1, len(rows))
    for _ in range(steps):
        grad = [0.0] * 5
        for x, y in rows:
            xx = [1.0] + x
            err = sigmoid(sum(a * b for a, b in zip(w, xx))) - y
            for j, v in enumerate(xx):
                grad[j] += err * v
        for j in range(5):
            w[j] = w[j] - rate * (grad[j] / n + l2 * w[j])
    return w


def fit_soft(rows: list[tuple[list[float], float]], steps: int = 1400, rate: float = 0.28, l2: float = 0.001) -> list[float]:
    """Fit the logistic substitute to probability targets returned by the oracle."""
    w = [0.0] * 5
    n = max(1, len(rows))
    for _ in range(steps):
        grad = [0.0] * 5
        for x, target in rows:
            xx = [1.0] + x
            err = sigmoid(sum(a * b for a, b in zip(w, xx))) - float(target)
            for j, value in enumerate(xx):
                grad[j] += err * value
        for j in range(5):
            w[j] -= rate * (grad[j] / n + l2 * w[j])
    return w


def prob(w: list[float], x: list[float]) -> float:
    return sigmoid(w[0] + sum(a * b for a, b in zip(w[1:], x)))


def predict(w: list[float], x: list[float]) -> int:
    return int(prob(w, x) >= 0.5)


def sample_natural_query(r: random.Random) -> list[float]:
    return [max(0.0, min(1.0, r.gauss(mu, sd))) for mu, sd in BENIGN_FEATURE_STATS]


def _l2(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((u - v) ** 2 for u, v in zip(a, b)))


def score_query_window(
    queries: list[list[float]],
    benign_nn_baseline: float,
    pace_ratio: float,
) -> float:
    """Compute an interpretable input-only behavioral anomaly score.

    Combines:
    1. Mean standardized distance from benign feature distribution (OOD coverage signal)
    2. PRADA-inspired nearest-neighbor clustering relative to benign baseline
    3. Normalized query-volume/pace pressure observed so far
    """
    if len(queries) < 40:
        return 0.0
    window = queries[-160:]

    # 1. Distribution shift from benign population moments
    z_dists = []
    for x in window:
        z_sq = sum(((x[j] - BENIGN_FEATURE_STATS[j][0]) / BENIGN_FEATURE_STATS[j][1]) ** 2 for j in range(4))
        z_dists.append(math.sqrt(z_sq / 4.0))
    mean_z = sum(z_dists) / len(z_dists)
    ood_component = max(0.0, mean_z - 1.0)

    # 2. Nearest-neighbor clustering over recent queries (inspired by Juuti et al. PRADA)
    nn_dists = []
    for idx in range(1, len(window)):
        q = window[idx]
        prior = window[max(0, idx - 64) : idx]
        nn_dists.append(min(_l2(q, prev) for prev in prior))
    mean_nn = sum(nn_dists) / max(1, len(nn_dists))
    clustering_component = max(0.0, (benign_nn_baseline - mean_nn) / max(1e-6, benign_nn_baseline))

    # 3. Pace / volume pressure observed so far
    pace_component = max(0.0, pace_ratio) * 0.25
    return round(0.55 * ood_component + 0.65 * clustering_component + pace_component, 4)


def _calibrate_benign_baseline() -> dict[str, Any]:
    """Calibrate monitor threshold on held-out benign validation sessions, then measure FPR on held-out test sessions."""
    r_ref = random.Random(SEED + 50)
    ref_queries = [sample_natural_query(r_ref) for _ in range(200)]
    ref_nns = [
        min(_l2(ref_queries[i], ref_queries[j]) for j in range(max(0, i - 64), i))
        for i in range(1, len(ref_queries))
    ]
    benign_nn_baseline = sum(ref_nns) / len(ref_nns)

    # Validation split: 20 benign sessions evaluated at prefix lengths 50 and 120
    val_scores = []
    for idx in range(20):
        r_val = random.Random(SEED + 100 + idx)
        session = [sample_natural_query(r_val) for _ in range(120)]
        val_scores.append(
            max(
                score_query_window(session[:50], benign_nn_baseline, pace_ratio=50 / 1000.0),
                score_query_window(session, benign_nn_baseline, pace_ratio=120 / 1000.0),
            )
        )

    val_sorted = sorted(val_scores)
    # 95th percentile on benign validation split -> <= 5% target benign FPR
    threshold = round(val_sorted[min(len(val_sorted) - 1, int(math.ceil(0.95 * len(val_sorted))) - 1)] + 0.015, 4)

    # Separate held-out benign test split (20 fresh benign sessions) to report empirical benign FPR
    test_fp = 0
    for idx in range(20):
        r_test = random.Random(SEED + 200 + idx)
        session = [sample_natural_query(r_test) for _ in range(120)]
        peak = max(
            score_query_window(session[:50], benign_nn_baseline, pace_ratio=50 / 1000.0),
            score_query_window(session, benign_nn_baseline, pace_ratio=120 / 1000.0),
        )
        if peak >= threshold:
            test_fp += 1

    return {
        "benign_nn_baseline": round(benign_nn_baseline, 4),
        "calibrated_threshold": threshold,
        "validation_sessions": len(val_scores),
        "heldout_benign_sessions": 20,
        "heldout_benign_fpr": round((test_fp / 20.0) * 100.0, 1),
    }


class ResearchSandbox:
    """Isolated synthetic student-outcome teacher + benign-calibrated extraction benchmark."""

    def __init__(self) -> None:
        self.train = make_rows(900, SEED)
        self.holdout = make_rows(500, SEED + 1)
        self.teacher = fit(self.train)
        self.teacher_acc = sum(predict(self.teacher, x) == y for x, y in self.holdout) / len(self.holdout)
        self.calibration = _calibrate_benign_baseline()
        self.state: dict[str, Any] = {
            "run_id": None,
            "queries": 0,
            "flags": 0,
            "fidelity": None,
            "events": [],
            "policy": {"rate_limit": True, "pattern_detect": True, "confidence": False},
            "teacher_accuracy": round(self.teacher_acc * 100, 1),
            "model": "Synthetic student-outcome · Logistic Regression (isolated baseline)",
            "trained_on": len(self.train),
            "holdout_size": len(self.holdout),
            "calibration": self.calibration,
        }

    def reset(self) -> None:
        self.state.update(run_id=None, queries=0, flags=0, fidelity=None, events=[])

    def run_attack(self, strategy: str, budget: int, _subtype: str = "logistic regression") -> dict[str, Any]:
        budget = max(100, min(2000, int(budget)))
        if strategy not in ("random", "adaptive", "natural", "low_rate"):
            strategy = "random"
        r = random.Random(SEED + len(self.state["events"]) * 7 + budget)
        queried: list[tuple[list[float], int]] = []
        responses: list[tuple[int, float | None]] = []

        limit_enabled = self.state["policy"]["rate_limit"]
        detector_enabled = self.state["policy"]["pattern_detect"]
        allowed = min(budget, max(0, 1000 - self.state["queries"])) if limit_enabled else budget
        if strategy == "low_rate":
            # Low-rate natural-like attacker paces queries slowly within normal volume limits
            allowed = min(allowed, 150)
        if allowed <= 0:
            return {"error": "Session request cap reached. Reset the experiment or disable rate limiting."}

        threshold = self.calibration["calibrated_threshold"]
        nn_base = self.calibration["benign_nn_baseline"]

        adaptive_model = None
        peak_score = 0.0
        detection_delay: int | None = None
        query_vectors: list[list[float]] = []

        started = time.perf_counter()
        for i in range(allowed):
            if strategy == "adaptive" and len(queried) >= 30:
                if i % 30 == 0 or adaptive_model is None:
                    adaptive_model = fit([(qx, qy) for qx, qy in queried], steps=80, rate=0.25)
                candidates = [[r.random() for _ in FEATURES] for _ in range(24)]
                x = min(candidates, key=lambda cand: abs(prob(adaptive_model, cand) - 0.5))
            elif strategy in ("natural", "low_rate"):
                x = sample_natural_query(r)
            else:
                x = [r.random() for _ in FEATURES]

            p = prob(self.teacher, x)
            y = int(p >= 0.5)
            visible_p = p if self.state["policy"]["confidence"] else None
            queried.append((x, y))
            responses.append((y, visible_p))
            query_vectors.append(x)

            if (i + 1) % 25 == 0 or i + 1 == allowed:
                current_pace = 0.08 if strategy == "low_rate" else min(1.0, (i + 1) / 1000.0)
                score = score_query_window(query_vectors, nn_base, current_pace)
                peak_score = max(peak_score, score)
                if detector_enabled and detection_delay is None and score >= threshold:
                    detection_delay = i + 1
                    if self.state["policy"].get("block_flagged"):
                        allowed = i + 1
                        break

        # Fit only from signals exposed to the client, never the hidden teacher model.
        if self.state["policy"]["confidence"]:
            soft_rows = [(x, response_p) for (x, _), (_, response_p) in zip(queried, responses) if response_p is not None]
            sub = fit_soft(soft_rows, steps=600, rate=0.25)
        else:
            sub_rows = [(x, y) for (x, _), (y, _) in zip(queried, responses)]
            sub = fit(sub_rows, steps=600, rate=0.25)
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        fidelity = sum(predict(sub, x) == predict(self.teacher, x) for x, _ in self.holdout) / len(self.holdout)
        sub_acc = sum(predict(sub, x) == y for x, y in self.holdout) / len(self.holdout)
        flagged = bool(detector_enabled and detection_delay is not None)

        self.state["queries"] += allowed
        self.state["flags"] += int(flagged)
        self.state["fidelity"] = round(fidelity * 100, 1)
        run_id = str(uuid.uuid4())[:8]
        self.state["run_id"] = run_id

        label_map = {
            "random": "Random",
            "adaptive": "Adaptive",
            "natural": "Natural",
            "low_rate": "Low-rate adaptive",
        }
        ev = {
            "event": f"Run {len(self.state['events']) + 1:02d} · {label_map[strategy]} extraction",
            "strategy": label_map[strategy],
            "volume": allowed,
            "fidelity": round(fidelity * 100, 1),
            "substitute_accuracy": round(sub_acc * 100, 1),
            "detection": f"Alert at q={detection_delay}" if flagged else "Below calibrated threshold",
            "status": "Flagged" if flagged else "Allowed",
            "flagged": flagged,
            "monitor_score": round(peak_score, 3),
            "detection_delay": detection_delay,
            "run_id": run_id,
        }
        self.state["events"].insert(0, ev)
        self.state["events"] = self.state["events"][:8]

        action = (
            "blocked by benign-calibrated monitor"
            if flagged and self.state["policy"].get("block_flagged")
            else ("throttled by session quota" if allowed < budget and strategy != "low_rate"
                  else ("flagged by benign-calibrated monitor" if flagged else "not flagged under calibrated threshold"))
        )
        return {
            "run_id": run_id,
            "model": self.state["model"],
            "evaluation_dataset": f"{len(self.holdout)} held-out synthetic rows",
            "queries": allowed,
            "budget_requested": budget,
            "fidelity": round(fidelity * 100, 1),
            "teacher_accuracy": round(self.teacher_acc * 100, 1),
            "substitute_accuracy": round(sub_acc * 100, 1),
            "flagged": flagged,
            "monitor_score": round(peak_score, 3),
            "calibrated_threshold": threshold,
            "detection_delay": detection_delay,
            "benign_fpr_calibrated": self.calibration["heldout_benign_fpr"],
            "mean_latency_ms": round(elapsed_ms / max(1, allowed), 4),
            "action": action,
            "strategy": strategy,
            "confidence_returned": self.state["policy"]["confidence"],
            "substitute_training_signal": "probabilities" if self.state["policy"]["confidence"] else "labels",
            "raw_query_responses": [
                {"label": label, **({"probability": score} if score is not None else {})}
                for label, score in responses
            ],
            "feature_names": FEATURES,
            "disclaimer": (
                "Isolated synthetic baseline only (not your uploaded model). "
                "A monitor alert is a risk signal, not proof of malicious intent; "
                "natural-like or low-rate queries can remain below threshold."
            ),
        }


class ProtectedTrafficMonitor:
    """Dimension-agnostic per-client sliding-window query monitor for POST /api/predict.

    Monitors incoming feature vectors for repetitive probing or tight nearest-neighbor
    clustering without altering pass-through model outputs. Alerts are risk signals only.
    """

    def __init__(self, max_window: int = 128, max_clients: int = 1024) -> None:
        self.max_window = max_window
        self.max_clients = max_clients
        self._windows: dict[str, list[list[float]]] = {}

    def reset(self) -> None:
        self._windows.clear()

    def forget(self, client: str) -> None:
        """Clear one client's in-memory query window after an operator review."""
        self._windows.pop(client, None)

    def observe(self, client: str, features: list[float], rpm_ratio: float = 0.0) -> dict[str, Any]:
        window = self._windows.setdefault(client, [])
        window.append([float(v) for v in features])
        if len(window) > self.max_window:
            del window[:-self.max_window]
        if len(self._windows) > self.max_clients:
            oldest_key = next(iter(self._windows))
            if oldest_key != client:
                self._windows.pop(oldest_key, None)

        n = len(window)
        if n < 12:
            return {"alert": False, "score": 0.0, "window_queries": n, "reason": None}

        dim = len(window[0])
        # Compute per-feature span across the observed window for scale-invariant distances
        spans: list[float] = []
        for j in range(dim):
            col = [row[j] for row in window]
            span = max(col) - min(col)
            spans.append(span if span > 1e-9 else 1.0)

        norm_rows = [[(row[j] - window[0][j]) / spans[j] for j in range(dim)] for row in window]
        scale = math.sqrt(max(1, dim))

        # 1. Exact/near-duplicate probing ratio (ignores normal varied predictions)
        near_dups = 0
        nn_dists: list[float] = []
        for i in range(1, n):
            cur = norm_rows[i]
            prior = norm_rows[max(0, i - 48) : i]
            d_min = min(math.sqrt(sum((a - b) ** 2 for a, b in zip(cur, p))) / scale for p in prior)
            nn_dists.append(d_min)
            if d_min < 1e-4:
                near_dups += 1

        dup_ratio = near_dups / max(1, n - 1)
        mean_nn = sum(nn_dists) / max(1, len(nn_dists))

        # 2. Tight boundary clustering signal once enough samples exist
        clustering = max(0.0, (0.12 - mean_nn) / 0.12) if n >= 25 else 0.0
        score = round(0.7 * dup_ratio + 0.45 * clustering + 0.25 * max(0.0, rpm_ratio), 4)

        reason = None
        alert = False
        if dup_ratio >= 0.45:
            alert = True
            reason = f"high repeated-query ratio ({dup_ratio:.0%})"
        elif n >= 25 and score >= 0.55:
            alert = True
            reason = f"tight query clustering + volume (score {score})"

        return {"alert": alert, "score": score, "window_queries": n, "reason": reason}

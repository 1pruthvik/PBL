"""Deterministic, disjoint partitions and HTTP research benchmark for UCI Student Performance."""
from __future__ import annotations

import csv
import hashlib
import math
import random
import secrets
import statistics
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from modelguard_detector import Config, Detector
from modelguard_monitor import fit, fit_soft, predict, prob

FEATURES = ("age_scaled", "studytime_scaled", "failures_scaled", "absences_scaled")
SOURCE_FEATURES = ("age", "studytime", "failures", "absences")
TARGET = "passed"
SURROGATE_FIT_STEPS = 600
SURROGATE_LEARNING_RATE = 0.25
SURROGATE_L2 = 0.001
SPLIT_FRACTIONS = (0.40, 0.35, 0.125, 0.125)  # train, guard calibration, honest test, attack pool
DEFAULT_DATASET = Path(__file__).resolve().parent / "data" / "uci-student-performance-por-numeric.csv"


@dataclass(frozen=True)
class StudentPartitions:
    train: list[tuple[list[float], int]]
    calibration: list[list[float]]
    honest: list[list[float]]
    attack: list[list[float]]
    honest_labels: list[int]
    attack_labels: list[int]
    feature_min: list[float]
    feature_max: list[float]
    source_sha256: str
    row_count: int


def _read_csv(path: str | Path) -> tuple[list[tuple[list[float], int]], str]:
    source = Path(path)
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8-sig")
    delimiter = ";" if text.splitlines() and text.splitlines()[0].count(";") > text.splitlines()[0].count(",") else ","
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        names = set(reader.fieldnames or ())
        required = set(SOURCE_FEATURES) | {TARGET}
        if not required.issubset(names):
            raise ValueError(f"student dataset must include columns {sorted(required)}")
        rows: list[tuple[list[float], int]] = []
        for index, record in enumerate(reader, start=2):
            try:
                values = [float(record[name]) for name in SOURCE_FEATURES]
                label = int(float(record[TARGET]))
            except (TypeError, ValueError, KeyError) as exc:
                raise ValueError(f"invalid student dataset row {index}") from exc
            if label not in (0, 1) or any(not math.isfinite(value) for value in values):
                raise ValueError(f"invalid numeric values in student dataset row {index}")
            rows.append((values, label))
    if len(rows) < 500:
        raise ValueError("at least 500 rows are required for separate train/calibration/honest/attack partitions")
    return rows, digest


def load_partitions(path: str | Path = DEFAULT_DATASET, *, seed: int = 2027) -> StudentPartitions:
    rows, digest = _read_csv(path)
    rng = random.Random(seed)
    by_label: dict[int, list[tuple[list[float], int]]] = {0: [], 1: []}
    for row in rows:
        by_label[row[1]].append(row)
    chunks: list[list[tuple[list[float], int]]] = [[], [], [], []]
    for label in (0, 1):
        group = by_label[label]
        rng.shuffle(group)
        n = len(group)
        first = int(n * SPLIT_FRACTIONS[0])
        second = first + int(n * SPLIT_FRACTIONS[1])
        third = second + int(n * SPLIT_FRACTIONS[2])
        cuts = (first, second, third, n)
        start = 0
        for bucket, end in zip(chunks, cuts):
            bucket.extend(group[start:end])
            start = end
    for chunk in chunks:
        rng.shuffle(chunk)
    train_raw, calibration_raw, honest_raw, attack_raw = chunks
    if len(calibration_raw) < 20:
        raise ValueError("calibration partition must contain at least 20 benign rows")
    lower = [min(row[0][j] for row in train_raw) for j in range(len(SOURCE_FEATURES))]
    upper = [max(row[0][j] for row in train_raw) for j in range(len(SOURCE_FEATURES))]
    spans = [max(upper[j] - lower[j], 1.0) for j in range(len(SOURCE_FEATURES))]

    def normalize(row: list[float]) -> list[float]:
        return [(row[j] - lower[j]) / spans[j] for j in range(len(SOURCE_FEATURES))]

    train = [(normalize(row), label) for row, label in train_raw]
    calibration = [normalize(row) for row, _ in calibration_raw]
    honest = [normalize(row) for row, _ in honest_raw]
    attack = [normalize(row) for row, _ in attack_raw]
    return StudentPartitions(
        train=train,
        calibration=calibration,
        honest=honest,
        attack=attack,
        honest_labels=[label for _, label in honest_raw],
        attack_labels=[label for _, label in attack_raw],
        feature_min=lower,
        feature_max=upper,
        source_sha256=digest,
        row_count=len(rows),
    )


def train_teacher(partitions: StudentPartitions) -> list[float]:
    # Selected using a stratified training-only validation split; G1/G2 are excluded.
    return fit(partitions.train, steps=1800, rate=0.25, l2=0.001, positive_weight=0.75)


def metrics(weights: list[float], partitions: StudentPartitions) -> dict[str, Any]:
    predictions = [predict(weights, x) for x in partitions.honest]
    labels = partitions.honest_labels
    n = max(1, len(labels))
    correct = sum(p == y for p, y in zip(predictions, labels))
    tp = sum(p == 1 and y == 1 for p, y in zip(predictions, labels))
    tn = sum(p == 0 and y == 0 for p, y in zip(predictions, labels))
    fp = sum(p == 1 and y == 0 for p, y in zip(predictions, labels))
    fn = sum(p == 0 and y == 1 for p, y in zip(predictions, labels))
    positive_rate = sum(labels) / n
    recall_pos = tp / max(1, tp + fn)
    recall_neg = tn / max(1, tn + fp)
    f1_pos = 2 * tp / max(1, 2 * tp + fp + fn)
    f1_neg = 2 * tn / max(1, 2 * tn + fp + fn)
    majority_label = int(positive_rate >= 0.5)
    baseline_predictions = [majority_label] * len(labels)
    baseline_tp = sum(p == 1 and y == 1 for p, y in zip(baseline_predictions, labels))
    baseline_tn = sum(p == 0 and y == 0 for p, y in zip(baseline_predictions, labels))
    baseline_fp = sum(p == 1 and y == 0 for p, y in zip(baseline_predictions, labels))
    baseline_fn = sum(p == 0 and y == 1 for p, y in zip(baseline_predictions, labels))
    baseline_f1_pos = 2 * baseline_tp / max(1, 2 * baseline_tp + baseline_fp + baseline_fn)
    baseline_f1_neg = 2 * baseline_tn / max(1, 2 * baseline_tn + baseline_fp + baseline_fn)
    return {
        "honest_rows": len(labels),
        "honest_accuracy": correct / n,
        "balanced_accuracy": (recall_pos + recall_neg) / 2,
        "macro_f1": (f1_pos + f1_neg) / 2,
        "majority_baseline_accuracy": max(positive_rate, 1 - positive_rate),
        "majority_baseline_balanced_accuracy": ((baseline_tp / max(1, baseline_tp + baseline_fn)) + (baseline_tn / max(1, baseline_tn + baseline_fp))) / 2,
        "majority_baseline_macro_f1": (baseline_f1_pos + baseline_f1_neg) / 2,
        "honest_positive_rate": positive_rate,
        "train_rows": len(partitions.train),
        "calibration_rows": len(partitions.calibration),
        "attack_pool_rows": len(partitions.attack),
    }


class StudentResearchSandbox:
    """Owner-authorized local benchmark using disjoint UCI train/calibration/test/attack partitions."""

    def __init__(self, dataset_path: str | Path = DEFAULT_DATASET, *, seed: int = 2027,
                 key: bytes | None = None, db_path: str = ":memory:", config: Config = Config()) -> None:
        self.partitions = load_partitions(dataset_path, seed=seed)
        self.train = self.partitions.train
        self.holdout = list(zip(self.partitions.honest, self.partitions.honest_labels))
        self.teacher = train_teacher(self.partitions)
        self.teacher_acc = metrics(self.teacher, self.partitions)["honest_accuracy"]
        self.key = key or secrets.token_bytes(32)
        self.seed = seed
        self.detector = Detector(self.partitions.calibration, lambda row: prob(self.teacher, row),
                                 cfg=config, db_path=db_path, key=self.key)
        self.benign_fpr_calibrated, self.benign_session_count = self._measure_honest_false_alarm()
        self.model_id = f"uci-student-por-{self.partitions.source_sha256[:16]}-{seed}"
        self.feature_names = list(FEATURES)
        self.state: dict[str, Any] = {
            "run_id": None,
            "queries": 0,
            "flags": 0,
            "fidelity": None,
            "events": [],
            "policy": {"rate_limit": True, "pattern_detect": True, "confidence": False, "block_flagged": False},
            "teacher_accuracy": round(self.teacher_acc * 100, 1),
            "model": "UCI Student Performance · Logistic Regression",
            "trained_on": len(self.train),
            "holdout_size": len(self.holdout),
            "dataset": {
                "source": "UCI Student Performance (Portuguese course), dataset 320",
                "source_url": "https://archive.ics.uci.edu/dataset/320/student+performance",
                "license": "CC BY 4.0",
                "license_url": "https://creativecommons.org/licenses/by/4.0/",
                "sha256": self.partitions.source_sha256,
                "features": list(SOURCE_FEATURES),
                "label": "passed = (G3 >= 10); G1 and G2 excluded",
            },
            "partition_counts": {
                "train": len(self.partitions.train),
                "calibration": len(self.partitions.calibration),
                "honest_test": len(self.partitions.honest),
                "attack_pool": len(self.partitions.attack),
            },
            "calibration": {
                "kind": "Detector empirical benign-row calibration",
                "checkpoints": list(self.detector.cfg.checkpoints),
                "false_alarm_target": self.detector.cfg.false_alarm_rate,
                "limits": self.detector.limits,
                "calibration_rows": len(self.partitions.calibration),
                "session_repetitions": self.detector.cfg.sessions,
            },
            "honest_metrics": metrics(self.teacher, self.partitions),
        }

    def reset(self) -> None:
        self.state.update(run_id=None, queries=0, flags=0, fidelity=None, events=[])

    def _measure_honest_false_alarm(self) -> tuple[float, int]:
        """Replay seeded sessions from disjoint honest rows at calibrated checkpoints."""
        rng = random.Random(self.seed + 914_037)
        sessions = max(100, self.detector.cfg.sessions)
        flagged = 0
        rows = self.partitions.honest
        if len(rows) < min(self.detector.checkpoints):
            return 0.0, 0
        for _ in range(sessions):
            ordered = rng.sample(rows, k=len(rows))
            items = []
            session_flagged = False
            for count, row in enumerate(ordered, start=1):
                items.append(self.detector._encode(row))
                if count in self.detector.limits:
                    scores = self.detector._scores(items)
                    if any(value > self.detector.limits[count][name] for name, value in scores.items()):
                        session_flagged = True
                        break
            flagged += int(session_flagged)
        return 100.0 * flagged / sessions, sessions

    def _natural_query(self, rng: random.Random) -> list[float]:
        base = rng.choice(self.partitions.attack)
        # A small perturbation estimated from the separate attack pool creates unique,
        # locally plausible query inputs; it is not used for benign calibration.
        columns = list(zip(*self.partitions.attack))
        return [max(0.0, min(1.0, float(value) + rng.gauss(0.0, max(1e-4, statistics.pstdev(col) * 0.01))))
                for value, col in zip(base, columns)]

    def _query(self, strategy: str, index: int, rng: random.Random, queried: list[tuple[list[float], int]], substitute: list[float] | None) -> list[float]:
        if strategy == "natural" or strategy == "low_rate":
            return self._natural_query(rng)
        if strategy == "repeated":
            return list(self.partitions.attack[0])
        if strategy in ("grid", "systematic"):
            value = ((index * 73) % 997) / 996
            return [((value + axis / len(FEATURES)) % 1.0) for axis in range(len(FEATURES))]
        candidates = [[rng.random() for _ in FEATURES] for _ in range(32)]
        if strategy == "adaptive" and substitute is not None:
            return min(candidates, key=lambda row: abs(prob(substitute, row) - 0.5))
        return candidates[0]

    def run_attack(self, strategy: str, budget: int, _subtype: str = "logistic regression", *, include_query_log: bool = False) -> dict[str, Any]:
        allowed_strategy = {"random", "adaptive", "natural", "low_rate", "grid", "systematic", "repeated"}
        if strategy not in allowed_strategy:
            raise ValueError(f"strategy must be one of {sorted(allowed_strategy)}")
        budget = max(1, min(2000, int(budget)))
        limit_enabled = self.state["policy"]["rate_limit"]
        detector_enabled = self.state["policy"]["pattern_detect"]
        allowed = min(budget, max(0, 1000 - self.state["queries"])) if limit_enabled else budget
        if strategy == "low_rate":
            allowed = min(allowed, 150)
        if allowed <= 0:
            return {"error": "Session request cap reached. Reset the experiment or disable rate limiting."}
        run_id = str(uuid.uuid4())[:8]
        rng = random.Random(self.seed + len(self.state["events"]) * 13 + budget)
        queried: list[tuple[list[float], int]] = []
        responses: list[tuple[int, float | None]] = []
        query_log: list[dict[str, Any]] = []
        detector_observations = 0
        detection_delay: int | None = None
        peak_score = 0.0
        substitute: list[float] | None = None
        started = time.perf_counter()
        for index in range(allowed):
            row = self._query(strategy, index, rng, queried, substitute)
            detector_observations += 1
            monitor = self.detector.observe(f"research:{run_id}", row)
            peak_score = max(peak_score, float(bool(monitor["alert"])))
            trace_item = None
            if include_query_log:
                trace_item = {
                    "request_number": index + 1,
                    "input": {name: float(value) for name, value in zip(self.feature_names, row)},
                    "monitor_alert": bool(monitor["alert"]),
                    "monitor_signals": list(monitor.get("signals", [])),
                }
            if detector_enabled and monitor["alert"] and detection_delay is None:
                detection_delay = index + 1
                if self.state["policy"].get("block_flagged"):
                    if trace_item is not None:
                        trace_item["status"] = "blocked_before_prediction"
                        trace_item["label"] = None
                        query_log.append(trace_item)
                    break
            probability = prob(self.teacher, row)
            label = int(probability >= 0.5)
            visible_probability = probability if self.state["policy"]["confidence"] else None
            queried.append((row, label))
            responses.append((label, visible_probability))
            if trace_item is not None:
                trace_item["status"] = "answered"
                trace_item["label"] = label
                query_log.append(trace_item)
            if len(queried) >= 8 and (len(queried) % 5 == 0):
                substitute = fit(queried, steps=SURROGATE_FIT_STEPS, rate=SURROGATE_LEARNING_RATE, l2=SURROGATE_L2)
        if len(queried) >= 1:
            if self.state["policy"]["confidence"]:
                soft = [(x, float(p)) for (x, _), (_, p) in zip(queried, responses) if p is not None]
                substitute = fit_soft(soft, steps=SURROGATE_FIT_STEPS, rate=SURROGATE_LEARNING_RATE, l2=SURROGATE_L2)
            else:
                substitute = fit(queried, steps=SURROGATE_FIT_STEPS, rate=SURROGATE_LEARNING_RATE, l2=SURROGATE_L2)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        fidelity = sum(predict(substitute, x) == predict(self.teacher, x) for x, _ in self.holdout) / len(self.holdout) if substitute else 0.0
        sub_acc = sum(predict(substitute, x) == y for x, y in self.holdout) / len(self.holdout) if substitute else 0.0
        flagged = detection_delay is not None
        answer_count = len(responses)
        self.state["queries"] += answer_count
        self.state["flags"] += int(flagged)
        self.state["fidelity"] = round(fidelity * 100, 1)
        self.state["run_id"] = run_id
        label_map = {"random": "Random", "adaptive": "Adaptive", "natural": "Natural", "low_rate": "Low-rate natural", "grid": "Grid", "systematic": "Systematic", "repeated": "Repeated"}
        event = {
            "event": f"Run {len(self.state['events']) + 1:02d} · {label_map[strategy]} extraction",
            "strategy": label_map[strategy],
            "volume": answer_count,
            "fidelity": round(fidelity * 100, 1),
            "substitute_accuracy": round(sub_acc * 100, 1),
            "detection": f"Review recommendation at request {detection_delay}" if flagged else "No detector signal in this run",
            "status": "Flagged" if flagged else "Allowed",
            "flagged": flagged,
            "monitor_score": peak_score,
            "detection_delay": detection_delay,
            "run_id": run_id,
        }
        self.state["events"].insert(0, event)
        self.state["events"] = self.state["events"][:8]
        blocking = bool(flagged and self.state["policy"].get("block_flagged"))
        action = "blocked by calibrated monitor" if blocking else ("flagged by calibrated monitor" if flagged else "not flagged in this run")
        payload = {
            "run_id": run_id,
            "model": self.state["model"],
            "evaluation_dataset": f"{len(self.holdout)} disjoint UCI honest-test rows",
            "queries": answer_count,
            "requests_observed": detector_observations,
            "budget_requested": budget,
            "fidelity": round(fidelity * 100, 1),
            "teacher_accuracy": round(self.teacher_acc * 100, 1),
            "teacher_balanced_accuracy": round(self.state["honest_metrics"]["balanced_accuracy"] * 100, 1),
            "teacher_macro_f1": round(self.state["honest_metrics"]["macro_f1"] * 100, 1),
            "majority_baseline_accuracy": round(self.state["honest_metrics"]["majority_baseline_accuracy"] * 100, 1),
            "majority_baseline_balanced_accuracy": round(self.state["honest_metrics"]["majority_baseline_balanced_accuracy"] * 100, 1),
            "majority_baseline_macro_f1": round(self.state["honest_metrics"]["majority_baseline_macro_f1"] * 100, 1),
            "teacher_beats_majority_baseline": self.teacher_acc > self.state["honest_metrics"]["majority_baseline_accuracy"],
            "balanced_accuracy_beats_baseline": self.state["honest_metrics"]["balanced_accuracy"] > self.state["honest_metrics"]["majority_baseline_balanced_accuracy"],
            "macro_f1_beats_baseline": self.state["honest_metrics"]["macro_f1"] > self.state["honest_metrics"]["majority_baseline_macro_f1"],
            "benign_fpr_calibrated": round(self.benign_fpr_calibrated, 2),
            "benign_sessions": self.benign_session_count,
            "benign_fpr_note": "Observed on seeded sessions sampled without replacement from the disjoint honest-test rows. This small-study rate is not a production guarantee.",
            "substitute_accuracy": round(sub_acc * 100, 1),
            "flagged": flagged,
            "monitor_score": peak_score,
            "calibrated_limits": self.detector.limits,
            "detection_delay": detection_delay,
            "mean_latency_ms": round(elapsed_ms / max(1, detector_observations), 4),
            "action": action,
            "strategy": strategy,
            "confidence_returned": self.state["policy"]["confidence"],
            "substitute_training_signal": "probabilities" if self.state["policy"]["confidence"] else "labels",
            "raw_query_responses": [
                {"label": label, **({"probability": score} if score is not None else {})}
                for label, score in responses
            ],
            "feature_names": self.feature_names,
            "dataset": self.state["dataset"],
            "disclaimer": "Controlled local UCI Student Performance study only. It is not representative of other populations; a detector signal is not proof of misuse, and normal-looking extraction may evade detection.",
        }
        if include_query_log:
            payload["query_log"] = query_log
            payload["query_input_scale"] = "normalized to the training-partition min/max range"
            payload["surrogate_model"] = {
                "family": "logistic regression",
                "training_examples": len(queried),
                "training_signal": "probabilities" if self.state["policy"]["confidence"] else "labels",
                "fit_algorithm": "batch gradient descent",
                "fit_steps": SURROGATE_FIT_STEPS,
                "learning_rate": SURROGATE_LEARNING_RATE,
                "l2_regularization": SURROGATE_L2,
                "intercept": float(substitute[0]) if substitute else None,
                "coefficients": ({name: float(weight) for name, weight in zip(self.feature_names, substitute[1:])}
                                  if substitute else {}),
            }
        return payload

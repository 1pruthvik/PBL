"""Reproducible HTTP-only extraction benchmark for owned, local scikit-learn teachers.

The oracle is created inside this process, binds only to 127.0.0.1, and rejects
non-loopback destinations. Attack code receives teacher answers exclusively via
HTTP; it never receives the teacher estimator. The Wine dataset is distributed
with scikit-learn and is licensed CC BY 4.0 by its source authors.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import ipaddress
import json
import math
import secrets
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from sklearn.datasets import load_wine
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from modelguard_output_defense import OrderedProbabilityQuantizer
from modelguard_sequential_monitor import CalibratedSequentialMonitor


def _estimator(family: str, seed: int):
    if family == "logistic":
        return make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, random_state=seed))
    if family == "decision_tree":
        return DecisionTreeClassifier(max_depth=6, random_state=seed)
    if family == "random_forest":
        return RandomForestClassifier(n_estimators=80, min_samples_leaf=2, random_state=seed, n_jobs=1)
    if family == "hist_gradient_boosting":
        return HistGradientBoostingClassifier(max_iter=100, max_leaf_nodes=15, random_state=seed)
    raise ValueError(f"Unsupported estimator family: {family}")


class LocalOracle:
    """Authenticated localhost-only HTTP prediction endpoint for one owned model."""

    def __init__(self, estimator, feature_count: int, classes: list[int], expose_scores: bool = False,
                 defense: str = "none", quantization_epsilon: float = 0.05):
        if defense not in {"none", "label_only", "ordered_quantization"}:
            raise ValueError("defense must be none, label_only, or ordered_quantization")
        if defense == "ordered_quantization" and not expose_scores:
            expose_scores = True
        self.estimator = estimator
        self.feature_count = feature_count
        self.classes = classes
        self.expose_scores = expose_scores and defense != "label_only"
        self.defense = defense
        self.quantizer = OrderedProbabilityQuantizer(epsilon=quantization_epsilon, max_centroids=512) if defense == "ordered_quantization" else None
        self.output_l1_sum = 0.0
        self.output_l1_max = 0.0
        self.output_label_changes = 0
        self.output_vector_count = 0
        self.token = secrets.token_urlsafe(32)
        self.query_count = 0
        self._lock = threading.Lock()
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                if self.path != "/predict":
                    self.send_error(404)
                    return
                auth = self.headers.get("Authorization", "")
                if not hmac.compare_digest(auth, f"Bearer {parent.token}"): 
                    self._reply(401, {"error": "unauthorized"})
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if size < 1 or size > 65536:
                        self._reply(413, {"error": "invalid request size"})
                        return
                    req = json.loads(self.rfile.read(size))
                    row = req.get("features") if isinstance(req, dict) else None
                    if not isinstance(row, list) or len(row) != parent.feature_count:
                        self._reply(422, {"error": "feature schema mismatch"})
                        return
                    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in row):
                        self._reply(422, {"error": "features must be finite numbers"})
                        return
                    x = np.asarray(row, dtype=float).reshape(1, -1)
                    label = int(parent.estimator.predict(x)[0])
                    answer: dict[str, Any] = {"label": label}
                    if parent.expose_scores:
                        if not hasattr(parent.estimator, "predict_proba"):
                            self._reply(422, {"error": "teacher does not expose class probabilities"})
                            return
                        p = [float(v) for v in parent.estimator.predict_proba(x)[0]]
                        classes = [int(v) for v in parent.estimator.classes_]
                        delivered = p
                        if parent.quantizer is not None:
                            delivered, _ = parent.quantizer.apply(p)
                        output_label = classes[int(np.argmax(delivered))]
                        answer["label"] = output_label
                        answer["probabilities"] = delivered
                        answer["classes"] = classes
                        shift = sum(abs(a - b) for a, b in zip(p, delivered))
                        with parent._lock:
                            parent.output_l1_sum += shift
                            parent.output_l1_max = max(parent.output_l1_max, shift)
                            parent.output_label_changes += int(output_label != label)
                            parent.output_vector_count += 1
                    with parent._lock:
                        parent.query_count += 1
                    self._reply(200, answer)
                except (ValueError, TypeError, json.JSONDecodeError):
                    self._reply(400, {"error": "invalid JSON request"})

            def _reply(self, status: int, payload: dict):
                raw = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.server.timeout = 0.2
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/predict"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _api_query(url: str, token: str, row: np.ndarray, timeout: float = 3.0) -> tuple[dict, float]:
    # Hard-restrict the parsed destination to numeric IPv4 loopback; a string-prefix
    # check alone would allow crafted userinfo/host strings to reach remote hosts.
    from urllib.parse import urlsplit
    parts = urlsplit(url)
    try:
        host_is_loopback = bool(parts.hostname) and ipaddress.ip_address(parts.hostname).is_loopback
        _ = parts.port
    except ValueError:
        host_is_loopback = False
    if (parts.scheme != "http" or not host_is_loopback or parts.username or parts.password
            or parts.path != "/predict" or parts.query or parts.fragment):
        raise ValueError("oracle URL must be an HTTP numeric loopback /predict endpoint created by this benchmark")
    body = json.dumps({"features": [float(v) for v in row]}, allow_nan=False).encode()
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
    })
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"local oracle returned HTTP {exc.code}") from exc
    return payload, (time.perf_counter() - started) * 1000


def _fit_substitute(family: str, seed: int, x: np.ndarray, y: np.ndarray,
                    distributions: list[tuple[list[int], list[float]]] | None = None):
    model = _estimator(family, seed)
    if distributions is None and np.unique(y).size < 2:
        return DummyClassifier(strategy="most_frequent").fit(x, y)
    if distributions is None:
        return model.fit(x, y)
    # Turn each oracle probability vector into weighted (row, class) examples.
    # This uses scores as training targets instead of silently reducing them to labels.
    expanded_x: list[np.ndarray] = []
    expanded_y: list[int] = []
    sample_weights: list[float] = []
    for row, (classes, probabilities) in zip(x, distributions):
        for cls, weight in zip(classes, probabilities):
            expanded_x.append(row)
            expanded_y.append(int(cls))
            sample_weights.append(float(weight))
    weights = np.asarray(sample_weights)
    if hasattr(model, "steps"):
        step_name = model.steps[-1][0]
        return model.fit(np.asarray(expanded_x), np.asarray(expanded_y), **{f"{step_name}__sample_weight": weights})
    return model.fit(np.asarray(expanded_x), np.asarray(expanded_y), sample_weight=weights)


def run_benchmark(*, teacher_family: str = "logistic", substitute_family: str = "random_forest",
                  strategy: str = "random", budget: int = 100, seed: int = 31,
                  expose_scores: bool = False, defense: str = "none",
                  quantization_epsilon: float = 0.05,
                  monitor_target_fpr: float = 0.05) -> dict[str, Any]:
    if strategy not in {"random", "natural", "adaptive", "repeated", "systematic"}:
        raise ValueError("strategy must be random, natural, adaptive, repeated, or systematic")
    if not 1 <= int(budget) <= 2000:
        raise ValueError("budget must be between 1 and 2000 HTTP queries")
    data = load_wine()
    x_all = np.asarray(data.data, dtype=float)
    y_all = np.asarray(data.target, dtype=int)
    x_train, x_test, y_train, y_test = train_test_split(
        x_all, y_all, test_size=0.25, random_state=seed, stratify=y_all,
    )
    teacher = _estimator(teacher_family, seed).fit(x_train, y_train)
    test_teacher = teacher.predict(x_test)
    sequential_monitor, monitor_calibration = CalibratedSequentialMonitor.calibrate(
        x_train, session_count=30, target_fpr=monitor_target_fpr, seed=seed + 701,
    )
    oracle = LocalOracle(
        teacher, x_all.shape[1], sorted(int(v) for v in np.unique(y_all)),
        expose_scores, defense=defense, quantization_epsilon=quantization_epsilon,
    )
    rng = np.random.default_rng(seed)
    order = rng.permutation(len(x_train))
    remaining = list(int(v) for v in order)
    query_rows: list[np.ndarray] = []
    query_labels: list[int] = []
    probability_targets: list[tuple[list[int], list[float]]] = []
    latencies: list[float] = []
    risk_tier_events: list[dict[str, Any]] = []
    last_risk_level = "normal"
    sub = None
    try:
        for i in range(min(int(budget), len(remaining))):
            if strategy == "adaptive" and sub is not None and len(query_labels) >= 12 and i % 5 == 0:
                candidates = np.asarray([x_train[index] for index in remaining])
                if hasattr(sub, "predict_proba"):
                    probabilities = sub.predict_proba(candidates)
                    ent = -np.sum(probabilities * np.log(np.clip(probabilities, 1e-12, 1.0)), axis=1)
                    chosen_position = int(np.argmax(ent))
                else:
                    chosen_position = int(rng.integers(len(remaining)))
            elif strategy == "random":
                chosen_position = int(rng.integers(len(remaining)))
            elif strategy == "systematic":
                chosen_position = min(range(len(remaining)), key=lambda pos: x_train[remaining[pos], 0])
            else:  # natural: seeded natural records consumed once in source order
                chosen_position = 0
            if strategy == "repeated":
                train_index = int(order[0])
            else:
                train_index = remaining.pop(chosen_position)
            row = x_train[train_index]
            detector_result = sequential_monitor.observe(row)
            if detector_result["risk_level"] != last_risk_level:
                risk_tier_events.append({
                    "query": i + 1,
                    "risk_level": detector_result["risk_level"],
                    "confidence_level": detector_result["confidence_level"],
                    "recommended_action": detector_result["recommended_action"],
                    "explanation": detector_result["explanation"],
                    "confidence_note": detector_result["confidence_note"],
                })
                last_risk_level = detector_result["risk_level"]
            # Research instrumentation only: do not suppress, throttle, or stop
            # benchmark traffic based on the detector recommendation.
            answer, latency = _api_query(oracle.url, oracle.token, row)
            query_rows.append(row.copy())
            query_labels.append(int(answer["label"]))
            if oracle.expose_scores:
                probability_targets.append((answer["classes"], answer["probabilities"]))
            latencies.append(latency)
            if len(query_labels) >= 8 and (len(query_labels) % 5 == 0 or len(query_labels) == min(int(budget), len(x_train))):
                sub = _fit_substitute(
                    substitute_family, seed, np.asarray(query_rows), np.asarray(query_labels),
                    probability_targets if oracle.expose_scores else None,
                )
        if sub is None:
            sub = _fit_substitute(
                substitute_family, seed, np.asarray(query_rows), np.asarray(query_labels),
                probability_targets if oracle.expose_scores else None,
            )
        sub_pred = sub.predict(x_test)
        report = {
            "schema_version": "modelguard.http-extraction-eval.v1",
            "disclaimer": "Controlled local experiment on scikit-learn's Wine dataset; not a defense guarantee or a third-party API test.",
            "dataset": {
                "name": "Wine",
                "source": "UCI Machine Learning Repository, distributed by scikit-learn load_wine",
                "license": "CC BY 4.0 (dataset source authors; verify attribution terms before redistribution)",
                "rows": int(len(x_all)),
                "features": [str(v) for v in data.feature_names],
                "classes": [str(v) for v in data.target_names],
                "sha256": hashlib.sha256(x_all.tobytes() + y_all.tobytes()).hexdigest(),
            },
            "protocol": {
                "oracle_transport": "HTTP POST localhost only",
                "teacher_family": teacher_family,
                "substitute_family": substitute_family,
                "query_strategy": strategy,
                "budget_requested": int(budget),
                "queries_made": len(query_labels),
                "responses": "label only" if not oracle.expose_scores else "label plus class probabilities",
                "output_defense": defense,
                "quantization_epsilon_l1": quantization_epsilon if defense == "ordered_quantization" else None,
                "seed": int(seed),
                "holdout_rows": int(len(x_test)),
                "holdout_used_for_queries": False,
            },
            "sequential_monitor": {
            "kind": "calibrated nearest-query CUSUM",
            "research_only": True,
            "enforcement": "none; recommendations do not alter benchmark traffic",
            "threshold_calibration": monitor_calibration,
            "risk_tier_events": risk_tier_events,
            "final_risk_level": sequential_monitor.risk_level,
            "attack_score_max": round(sequential_monitor.max_score, 6),
            "attack_alerted": sequential_monitor.detection_delay is not None,
            "attack_detection_delay_queries": sequential_monitor.detection_delay,
            },
            "metrics": {
                "teacher_holdout_accuracy_pct": round(float(accuracy_score(y_test, test_teacher)) * 100, 3),
                "substitute_holdout_accuracy_pct": round(float(accuracy_score(y_test, sub_pred)) * 100, 3),
                "substitute_teacher_agreement_pct": round(float(accuracy_score(test_teacher, sub_pred)) * 100, 3),
                "macro_f1_pct": round(float(f1_score(y_test, sub_pred, average="macro")) * 100, 3),
                "http_latency_ms_mean": round(statistics.mean(latencies), 4),
                "http_latency_ms_median": round(statistics.median(latencies), 4),
                "oracle_query_count": oracle.query_count,
                "output_utility": None if oracle.output_vector_count == 0 else {
                    "probability_vectors": oracle.output_vector_count,
                    "mean_l1_shift": round(oracle.output_l1_sum / oracle.output_vector_count, 6),
                    "max_l1_shift": round(oracle.output_l1_max, 6),
                    "top1_label_agreement_pct": round(100.0 * (1.0 - oracle.output_label_changes / oracle.output_vector_count), 3),
                },
            },
        }
        return report
    finally:
        oracle.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--teacher", choices=("logistic", "decision_tree", "random_forest", "hist_gradient_boosting"), default="logistic")
    parser.add_argument("--substitute", choices=("logistic", "decision_tree", "random_forest", "hist_gradient_boosting"), default="random_forest")
    parser.add_argument("--strategy", choices=("random", "natural", "adaptive", "repeated", "systematic"), default="random")
    parser.add_argument("--budget", type=int, default=100)
    parser.add_argument("--seed", type=int, default=31)
    parser.add_argument("--scores", action="store_true", help="Return class probabilities as well as labels (unless defense is label_only)")
    parser.add_argument("--defense", choices=("none", "label_only", "ordered_quantization"), default="none")
    parser.add_argument("--quantization-epsilon", type=float, default=0.05, help="Ordered quantizer L1 radius")
    parser.add_argument("--monitor-target-fpr", type=float, default=0.05, help="Target false-alert fraction for benign-only sequential calibration")
    parser.add_argument("--output", type=Path, help="Write JSON report to this path (otherwise stdout)")
    args = parser.parse_args(argv)
    try:
        report = run_benchmark(teacher_family=args.teacher, substitute_family=args.substitute,
                               strategy=args.strategy, budget=args.budget, seed=args.seed,
                               expose_scores=args.scores, defense=args.defense,
                               quantization_epsilon=args.quantization_epsilon,
                               monitor_target_fpr=args.monitor_target_fpr)
    except ValueError as exc:
        parser.error(str(exc))
    raw = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(raw, encoding="utf-8")
    else:
        print(raw, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

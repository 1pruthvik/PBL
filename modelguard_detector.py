"""Calibrated extraction guard for numeric tabular prediction APIs (stdlib only).

Bins and thresholds are learned from benign rows. SQLite stores only keyed
client/query digests, feature-bin numbers, boundary flags, and checkpoint alerts;
raw features and raw client identifiers are never persisted.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import random
import sqlite3
import threading
from bisect import bisect_right
from dataclasses import dataclass
from itertools import combinations
from typing import Callable, Sequence

Row = Sequence[float]


@dataclass(frozen=True)
class Config:
    bins: int = 8
    checkpoints: tuple[int, ...] = (15, 30, 60, 120, 240, 480)
    sessions: int = 600
    false_alarm_rate: float = 0.05
    boundary_quantile: float = 0.10
    max_distinct: int = 500
    seed: int = 0

    def __post_init__(self) -> None:
        if self.bins < 2:
            raise ValueError("bins must be at least 2")
        if not self.checkpoints or tuple(sorted(set(self.checkpoints))) != self.checkpoints or any(n < 2 for n in self.checkpoints):
            raise ValueError("checkpoints must be strictly increasing positive query counts")
        if self.sessions < 100:
            raise ValueError("sessions must be at least 100 for tail calibration")
        if not 0 < self.false_alarm_rate < 1:
            raise ValueError("false_alarm_rate must be between 0 and 1")
        if not 0 <= self.boundary_quantile <= 1:
            raise ValueError("boundary_quantile must be between 0 and 1")
        if self.max_distinct < 1:
            raise ValueError("max_distinct must be positive")


class Detector:
    def __init__(self, benign: Sequence[Row], proba: Callable[[Row], float],
                 cfg: Config = Config(), db_path: str = ":memory:", key: bytes | None = None):
        if len(benign) < 200:
            raise ValueError("need at least 200 benign rows")
        if key is None or not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("digest key must be a separately configured secret of at least 32 bytes")
        self.cfg, self.proba, self.key = cfg, proba, key
        rng = random.Random(cfg.seed)
        rows = [[float(v) for v in r] for r in benign]
        if not rows or not rows[0]:
            raise ValueError("benign rows must have at least one feature")
        self.dim = len(rows[0])
        if any(len(r) != self.dim or any(not math.isfinite(v) for v in r) for r in rows):
            raise ValueError("benign rows must have equal dimensions and finite values")
        # Match the production counter: calibration sessions contain distinct inputs,
        # and repeated feature vectors cannot increase an observed client's count.
        rows = list(dict.fromkeys(tuple(row) for row in rows))
        if len(rows) < 20:
            raise ValueError("need at least 20 distinct benign rows")
        for row in rows:
            self._probability(row)
        rng.shuffle(rows)
        fit_count = max(1, len(rows) // 4)
        fit, calib = rows[:fit_count], rows[fit_count:]
        self.checkpoints = tuple(n for n in cfg.checkpoints if n <= len(calib))
        if not self.checkpoints:
            raise ValueError("calibration needs enough distinct rows for at least one configured checkpoint")
        cols = [sorted(r[j] for r in fit) for j in range(self.dim)]
        self.edges = [[c[len(c) * k // cfg.bins] for k in range(1, cfg.bins)] for c in cols]
        margins = sorted(abs(self._probability(r) - 0.5) for r in fit)
        self.margin = margins[int(cfg.boundary_quantile * (len(margins) - 1))]
        self.pairs = list(combinations(range(self.dim), 2)) or [(0, 0)]
        self.expected = self._hist([self._encode(r) for r in fit])
        tail = cfg.false_alarm_rate / (3 * len(self.checkpoints))
        self.limits: dict[int, dict[str, float]] = {}
        for n in self.checkpoints:
            runs = [self._scores([self._encode(r) for r in rng.sample(calib, k=n)])
                    for _ in range(cfg.sessions)]
            self.limits[n] = {k: sorted(s[k] for s in runs)[min(cfg.sessions - 1, int((1 - tail) * (cfg.sessions - 1)))]
                              for k in runs[0]}
        self._lock = threading.Lock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        with self._db:
            self._db.execute("CREATE TABLE IF NOT EXISTS seen(client TEXT, digest TEXT, bins TEXT,"
                             " near INTEGER, PRIMARY KEY(client, digest))")
            self._db.execute("CREATE TABLE IF NOT EXISTS alerts(client TEXT, signal TEXT, n INTEGER,"
                             " PRIMARY KEY(client, signal))")

    def _probability(self, row: Row) -> float:
        value = float(self.proba(row))
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError("proba callback must return a finite value from 0 to 1")
        return value

    def _client_digest(self, client: str) -> str:
        return hmac.new(self.key, b"client:" + client.encode("utf-8"), hashlib.sha256).hexdigest()

    def _encode(self, row: Row) -> tuple[list[int], bool]:
        return ([bisect_right(self.edges[j], row[j]) for j in range(self.dim)],
                abs(self._probability(row) - 0.5) <= self.margin)

    def _hist(self, items) -> list[list[float]]:
        out = [[0.0] * self.cfg.bins for _ in range(self.dim)]
        for bins, _ in items:
            for j, b in enumerate(bins):
                out[j][b] += 1.0 / len(items)
        return out

    def _scores(self, items) -> dict[str, float]:
        hist = self._hist(items)
        shift = sum(0.5 * sum(abs(a - b) for a, b in zip(h, e))
                    for h, e in zip(hist, self.expected)) / self.dim
        cells = {(i, j, b[i], b[j]) for b, _ in items for i, j in self.pairs}
        return {"shift": shift,
                "boundary": sum(near for _, near in items) / len(items),
                "coverage": len(cells) / (len(self.pairs) * self.cfg.bins ** 2)}

    def observe(self, client: str, features: Row, *, distinct_limit: int | None = None) -> dict:
        """Observe before releasing a prediction. Exact repeats cost no distinct-query budget."""
        if len(features) != self.dim:
            raise ValueError(f"expected {self.dim} features")
        row = [float(v) for v in features]
        if any(not math.isfinite(v) for v in row):
            raise ValueError("features must all be finite")
        limit = self.cfg.max_distinct if distinct_limit is None else int(distinct_limit)
        if limit < 1:
            raise ValueError("distinct_limit must be positive")
        digest = hmac.new(self.key, json.dumps(row, allow_nan=False, separators=(",", ":")).encode(), hashlib.sha256).hexdigest()
        client_digest = self._client_digest(client)
        bins, near = self._encode(row)
        with self._lock, self._db:
            n = self._db.execute("SELECT COUNT(*) FROM seen WHERE client=?", (client_digest,)).fetchone()[0]
            exists = self._db.execute("SELECT 1 FROM seen WHERE client=? AND digest=?",
                                      (client_digest, digest)).fetchone() is not None
            if exists:
                signals = [f"{s}@{at}" for s, at in self._db.execute(
                    "SELECT signal, n FROM alerts WHERE client=? ORDER BY signal", (client_digest,))]
                return {"alert": bool(signals), "signals": signals, "distinct_queries": n,
                        "scores": None, "checkpoint": None, "score_excess": 0.0}
            # Once the configured distinct budget is reached, avoid unbounded SQLite growth.
            if n >= limit:
                signals = [f"{s}@{at}" for s, at in self._db.execute(
                    "SELECT signal, n FROM alerts WHERE client=? ORDER BY signal", (client_digest,))]
                self._db.execute("INSERT OR IGNORE INTO alerts VALUES(?,?,?)", (client_digest, "budget", n))
                if "budget" not in signals:
                    signals.append("budget")
                return {"alert": True, "signals": signals, "distinct_queries": n}
            added = self._db.execute("INSERT OR IGNORE INTO seen VALUES(?,?,?,?)",
                                     (client_digest, digest, json.dumps(bins), int(near))).rowcount
            n = self._db.execute("SELECT COUNT(*) FROM seen WHERE client=?", (client_digest,)).fetchone()[0]
            scores = None
            checkpoint = None
            score_excess = 0.0
            if added and n in self.limits:
                checkpoint = n
                items = [(json.loads(b), bool(f)) for b, f in self._db.execute(
                    "SELECT bins, near FROM seen WHERE client=?", (client_digest,))]
                scores = self._scores(items)
                score_excess = max((scores[name] - self.limits[n][name] for name in scores), default=0.0)
                for name, value in scores.items():
                    if value > self.limits[n][name]:
                        self._db.execute("INSERT OR IGNORE INTO alerts VALUES(?,?,?)", (client_digest, name, n))
            signals = [f"{s}@{at}" for s, at in self._db.execute(
                "SELECT signal, n FROM alerts WHERE client=? ORDER BY signal", (client_digest,))]
        return {"alert": bool(signals), "signals": signals, "distinct_queries": n,
                "scores": scores, "checkpoint": checkpoint, "score_excess": score_excess}

    def reference(self, client: str) -> str:
        """Return the stored keyed client reference for an identity string."""
        return self._client_digest(client)

    def forget_reference(self, client_digest: str) -> None:
        if len(client_digest) != 64 or any(ch not in "0123456789abcdef" for ch in client_digest):
            raise ValueError("invalid keyed detector reference")
        with self._lock, self._db:
            self._db.execute("DELETE FROM seen WHERE client=?", (client_digest,))
            self._db.execute("DELETE FROM alerts WHERE client=?", (client_digest,))

    def forget(self, client: str) -> None:
        self.forget_reference(self._client_digest(client))

    def reset(self) -> None:
        """Clear all persisted sketches when explicitly invoked by a test or operator tool."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM seen")
            self._db.execute("DELETE FROM alerts")


class ModelGuardMonitor:
    """Model-keyed monitor registry; calibration is never shared across models."""

    def __init__(self, *, key: bytes, db_path: str, config: Config = Config(),
                 origin_distinct_limit: int = 2000):
        if origin_distinct_limit <= config.max_distinct:
            raise ValueError("origin_distinct_limit must be greater than the per-client distinct limit")
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("guard key must contain at least 32 secret bytes")
        self.key, self.db_path, self.config = key, db_path, config
        self.origin_distinct_limit = int(origin_distinct_limit)
        self._detectors: dict[str, Detector] = {}
        self._lock = threading.RLock()

    def register(self, model_id: str, benign: Sequence[Row], proba: Callable[[Row], float]) -> None:
        if not model_id or not isinstance(model_id, str):
            raise ValueError("model_id must be a non-empty string")
        with self._lock:
            if model_id in self._detectors:
                raise ValueError(f"model {model_id!r} already has its own calibrated detector")
            self._detectors[model_id] = Detector(benign, proba, self.config, self.db_path, self.key)

    def register_detector(self, model_id: str, detector: Detector) -> None:
        if not model_id or not isinstance(model_id, str) or not isinstance(detector, Detector):
            raise ValueError("a model id and calibrated Detector are required")
        with self._lock:
            if model_id in self._detectors:
                raise ValueError(f"model {model_id!r} already has its own calibrated detector")
            if detector.key != self.key:
                raise ValueError("detector digest key does not match the registry key")
            self._detectors[model_id] = detector

    def has_model(self, model_id: str) -> bool:
        with self._lock:
            return model_id in self._detectors

    @staticmethod
    def _subject(scope: str, model_id: str, kind: str, identity: str) -> str:
        return f"{scope}:model:{model_id}:{kind}:{identity}"

    def observe(self, *, scope: str, client: str, features: Row, model_id: str,
                proba: Callable[[Row], float] | None = None, origin: str | None = None) -> dict:
        with self._lock:
            detector = self._detectors.get(model_id)
            if detector is None:
                if proba is None:
                    return {"alert": False, "signals": [], "distinct_queries": 0,
                            "unmonitored": True, "reason": "no model-specific calibration is configured"}
                raise ValueError(f"model {model_id!r} has no registered calibration")
            if proba is not None and detector.proba is not proba:
                # A detector's callback belongs to the model id registered at startup.
                raise ValueError("probability callback cannot be swapped for an already calibrated model")
        subject = self._subject(scope, model_id, "client", client)
        personal = detector.observe(subject, features, distinct_limit=self.config.max_distinct)
        combined = dict(personal)
        if origin:
            origin_subject = self._subject(scope, model_id, "origin", origin)
            origin_result = detector.observe(origin_subject, features,
                                             distinct_limit=self.origin_distinct_limit)
            combined["alert"] = personal["alert"] or origin_result["alert"]
            combined["signals"] = [f"client:{s}" for s in personal["signals"]] + [
                f"origin:{s}" for s in origin_result["signals"]]
            combined["distinct_queries"] = personal["distinct_queries"]
            combined["origin_distinct_queries"] = origin_result["distinct_queries"]
            combined["score_excess"] = max(personal.get("score_excess", 0.0), origin_result.get("score_excess", 0.0))
            combined["origin_signals"] = origin_result["signals"]
        combined["unmonitored"] = False
        combined["reason"] = ", ".join(combined["signals"]) or None
        return combined

    def references(self, *, scope: str, client: str, model_id: str,
                   origin: str | None = None) -> list[dict[str, str]]:
        with self._lock:
            detector = self._detectors.get(model_id)
        if detector is None:
            return []
        references = [{"model_id": model_id, "digest": detector.reference(self._subject(scope, model_id, "client", client))}]
        if origin:
            references.append({"model_id": model_id, "digest": detector.reference(self._subject(scope, model_id, "origin", origin))})
        return references

    def forget_references(self, references: Sequence[dict[str, str]]) -> None:
        for item in references:
            with self._lock:
                detector = self._detectors.get(item.get("model_id", ""))
            if detector is not None:
                detector.forget_reference(item.get("digest", ""))

    def forget(self, *, scope: str, client: str, model_id: str | None = None,
               origin: str | None = None) -> None:
        with self._lock:
            ids = [model_id] if model_id else list(self._detectors)
        for current_id in ids:
            for item in self.references(scope=scope, client=client, model_id=current_id, origin=origin):
                self.forget_references([item])

    def status(self) -> dict:
        with self._lock:
            return {"calibrated_model_ids": sorted(self._detectors),
                    "model_count": len(self._detectors),
                    "per_client_distinct_limit": self.config.max_distinct,
                    "origin_distinct_limit": self.origin_distinct_limit}

    def reset(self) -> None:
        with self._lock:
            detectors = list(self._detectors.values())
        for detector in detectors:
            detector.reset()


class MonitorAdapter:
    """Route adapter with model-specific calibration and optional shared-origin view."""

    def __init__(self, registry: ModelGuardMonitor, fallback=None, scope: str = "api"):
        self.registry, self.fallback, self.scope = registry, fallback, scope

    def observe(self, client: str, features: list, rpm_ratio: float = 0.0, *,
                model_id: str | None = None, proba: Callable[[Row], float] | None = None,
                origin: str | None = None) -> dict:
        if not model_id:
            if self.fallback is not None:
                return self.fallback.observe(client, features, rpm_ratio=rpm_ratio)
            return {"alert": False, "score": 0.0, "window_queries": 0,
                    "reason": "no model identifier", "unmonitored": True}
        out = self.registry.observe(scope=self.scope, client=client, features=features,
                                    model_id=model_id, proba=proba, origin=origin)
        return {"alert": out["alert"], "score": out.get("score_excess", 0.0),
                "window_queries": out["distinct_queries"],
                "origin_window_queries": out.get("origin_distinct_queries"),
                "reason": out.get("reason"), "signals": out["signals"],
                "unmonitored": out.get("unmonitored", False)}

    def forget(self, client: str, *, model_id: str | None = None, origin: str | None = None) -> None:
        self.registry.forget(scope=self.scope, client=client, model_id=model_id, origin=origin)
        if self.fallback is not None:
            self.fallback.forget(client)

    def reset(self) -> None:
        self.registry.reset()
        if self.fallback is not None:
            self.fallback.reset()

"""Privacy-preserving, in-memory traffic monitor for text-classification APIs.

Design principles:
- NEVER stores raw prompt text in memory logs or persistent storage.
- Uses ONLY ephemeral keyed digests (exact-repeat ratio), character 3-gram hash
  sketch Jaccard similarity (paraphrase/template similarity), token-length /
  diversity stats, and predicted-label balance + query pace.
- Produces reversible risk signals ('normal', 'warn', 'throttle', 'review').
  Never permanently bans an account automatically.
- Thresholds are configurable and should be calibrated on representative benign
  traffic. Slow, in-distribution, or multi-account queries can evade single-
  account monitoring.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
import threading
from collections import deque
from typing import Any

_WORD_RE = re.compile(r"[a-z0-9]+")


def _normalize_text(text: str) -> str:
    return " ".join(_WORD_RE.findall(text.lower()))


def _hash_digest(key: bytes, value: str) -> bytes:
    return hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest()[:8]


def _shingle_sketch(key: bytes, norm_text: str, max_sketch: int = 32) -> frozenset[bytes]:
    """Compute a bounded, non-reversible set of keyed hashes of word/char shingles."""
    tokens = norm_text.split()
    if not tokens:
        return frozenset()
    shingles: set[str] = set()
    if len(tokens) >= 2:
        for i in range(len(tokens) - 1):
            shingles.add(f"w2:{tokens[i]} {tokens[i+1]}")
    for tok in tokens:
        shingles.add(f"w1:{tok}")
    if not shingles:
        return frozenset()
    hashed = sorted(_hash_digest(key, s) for s in shingles)
    return frozenset(hashed[:max_sketch])


def _jaccard(a: frozenset[bytes], b: frozenset[bytes]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


class TextTrafficMonitor:
    """Sliding-window text-API risk monitor without raw text retention."""

    def __init__(
        self,
        *,
        max_window: int = 64,
        max_clients: int = 1024,
        warn_score: float = 0.35,
        throttle_score: float = 0.50,
        review_score: float = 0.65,
        min_samples: int = 12,
        enable_cross_account_signal: bool = False,
        cross_account_window: int = 200,
    ) -> None:
        self.max_window = max(8, int(max_window))
        self.max_clients = max(16, int(max_clients))
        self.warn_score = float(warn_score)
        self.throttle_score = float(throttle_score)
        self.review_score = float(review_score)
        self.min_samples = max(4, int(min_samples))
        self.enable_cross_account_signal = bool(enable_cross_account_signal)

        # Ephemeral per-process HMAC key so digests cannot be correlated across restarts
        self._hmac_key = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._windows: dict[str, deque[dict[str, Any]]] = {}
        self._global_digests: deque[tuple[str, bytes]] = deque(maxlen=cross_account_window)

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()
            self._global_digests.clear()

    def forget(self, client_id: str) -> None:
        with self._lock:
            self._windows.pop(client_id, None)

    def observe(
        self,
        client_id: str,
        text: str,
        *,
        predicted_label: str | None = None,
        pace_ratio: float = 0.0,
    ) -> dict[str, Any]:
        """Observe one request using only ephemeral non-reversible signals."""
        norm = _normalize_text(text)
        exact_digest = _hash_digest(self._hmac_key, norm)
        sketch = _shingle_sketch(self._hmac_key, norm)
        tok_count = len(norm.split())

        entry = {
            "exact": exact_digest,
            "sketch": sketch,
            "tok_count": tok_count,
            "label": str(predicted_label) if predicted_label is not None else "",
        }

        with self._lock:
            win = self._windows.get(client_id)
            if win is None:
                if len(self._windows) >= self.max_clients:
                    oldest_key = next(iter(self._windows))
                    self._windows.pop(oldest_key, None)
                win = deque(maxlen=self.max_window)
                self._windows[client_id] = win
            win.append(entry)

            cross_match_accounts = 0
            if self.enable_cross_account_signal:
                self._global_digests.append((client_id, exact_digest))
                seen_other = {
                    cid for cid, d in self._global_digests
                    if cid != client_id and d == exact_digest
                }
                cross_match_accounts = len(seen_other)

            snapshot = list(win)

        n = len(snapshot)
        if n < self.min_samples:
            return {
                "score": 0.0,
                "risk_level": "normal",
                "window_queries": n,
                "reason": None,
                "signals": {
                    "exact_repeat_ratio": 0.0,
                    "mean_max_similarity": 0.0,
                    "cross_account_matches": cross_match_accounts,
                    "pace_ratio": round(max(0.0, float(pace_ratio)), 4),
                },
            }

        # 1. Exact duplicate ratio inside the client's rolling window
        seen_digests: set[bytes] = set()
        exact_dups = 0
        for row in snapshot:
            if row["exact"] in seen_digests:
                exact_dups += 1
            else:
                seen_digests.add(row["exact"])
        exact_repeat_ratio = exact_dups / max(1, n - 1)

        # 2. Max pairwise shingle Jaccard similarity against recent prior queries
        #    (catches paraphrases and systematic template sweeps without storing text)
        max_sims: list[float] = []
        for i in range(1, n):
            cur = snapshot[i]["sketch"]
            prior_slice = snapshot[max(0, i - 24) : i]
            best = max((_jaccard(cur, p["sketch"]) for p in prior_slice), default=0.0)
            max_sims.append(best)
        mean_max_sim = sum(max_sims) / max(1, len(max_sims))

        # 3. Pace / volume pressure (0..1)
        pace = max(0.0, min(1.0, float(pace_ratio)))

        # 4. Cross-account exact-prompt coordination hint (optional, non-invasive)
        cross_component = min(1.0, cross_match_accounts / 2.0) * 0.25 if self.enable_cross_account_signal else 0.0

        # 5. Template/systematic length uniformity penalty only when paired with similarity
        lengths = [r["tok_count"] for r in snapshot]
        mean_len = sum(lengths) / max(1, len(lengths))
        var_len = sum((l - mean_len) ** 2 for l in lengths) / max(1, len(lengths))
        cv_len = math.sqrt(var_len) / max(1.0, mean_len)
        uniformity_bonus = 0.08 if (cv_len < 0.15 and mean_max_sim > 0.30) else 0.0

        # Weighted risk score in [0, ~1.3]
        raw_score = (
            0.55 * exact_repeat_ratio
            + 0.45 * max(0.0, mean_max_sim - 0.18) / 0.82
            + 0.22 * pace
            + cross_component
            + uniformity_bonus
        )
        score = round(raw_score, 4)

        if score >= self.review_score:
            risk_level = "review"
            reason = f"elevated text query-pattern score ({score:.2f})"
        elif score >= self.throttle_score:
            risk_level = "throttle"
            reason = f"moderate text query-pattern score ({score:.2f}); minute quota temporarily reduced"
        elif score >= self.warn_score:
            risk_level = "warn"
            reason = f"mild text query-pattern score ({score:.2f}); activity is being monitored"
        else:
            risk_level = "normal"
            reason = None

        return {
            "score": score,
            "risk_level": risk_level,
            "window_queries": n,
            "reason": reason,
            "signals": {
                "exact_repeat_ratio": round(exact_repeat_ratio, 4),
                "mean_max_similarity": round(mean_max_sim, 4),
                "cross_account_matches": cross_match_accounts,
                "pace_ratio": round(pace, 4),
                "length_cv": round(cv_len, 4),
            },
        }

"""Secret-keyed black-box behavioral fingerprint challenges.

This provides reproducible owner-only probe inputs and transparent match
statistics. It is not a watermark, legal ownership proof, or extraction defense.
"""
from __future__ import annotations

import hashlib
import hmac
import math
from typing import Iterable

import numpy as np

from modelguard_sequential_monitor import _exact_binomial_interval


def generate_challenges(key: bytes, lower: Iterable[float], upper: Iterable[float], count: int) -> tuple[np.ndarray, str]:
    """Regenerate private feature challenges deterministically from a secret key."""
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("fingerprint key must contain at least 32 secret bytes")
    low = np.asarray(list(lower), dtype=float)
    high = np.asarray(list(upper), dtype=float)
    if low.ndim != 1 or high.shape != low.shape or low.size < 1 or not np.isfinite(low).all() or not np.isfinite(high).all():
        raise ValueError("feature bounds must be finite vectors of equal nonzero length")
    if np.any(high <= low):
        raise ValueError("every upper feature bound must exceed its lower bound")
    if not 1 <= int(count) <= 5000:
        raise ValueError("challenge count must be between 1 and 5000")
    rows = np.empty((int(count), low.size), dtype=np.float64)
    for i in range(int(count)):
        for j in range(low.size):
            digest = hmac.new(key, f"ModelGuard-FP-v1:{i}:{j}".encode(), hashlib.sha256).digest()
            unit = int.from_bytes(digest[:8], "big") / float(2**64)
            rows[i, j] = low[j] + unit * (high[j] - low[j])
    commitment = hashlib.sha256(b"ModelGuard-FP-v1:" + key + rows.tobytes()).hexdigest()
    return rows, commitment


def compare_labels(reference: Iterable[int], candidate: Iterable[int]) -> dict:
    """Return observed agreement and an exact 95% binomial interval; no verdict cutoff."""
    ref = [int(value) for value in reference]
    got = [int(value) for value in candidate]
    if not ref or len(ref) != len(got):
        raise ValueError("reference and candidate label lists must have equal nonzero length")
    matches = sum(a == b for a, b in zip(ref, got))
    low, high = _exact_binomial_interval(matches, len(ref))
    return {
        "challenge_count": len(ref),
        "matches": matches,
        "agreement_fraction": matches / len(ref),
        "agreement_95_ci": [low, high],
    }

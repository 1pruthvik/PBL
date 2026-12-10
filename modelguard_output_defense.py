"""Bounded ordered quantization for categorical probability-vector API responses.

This is a small, standard-library-only implementation inspired by the ordered
quantization component of ModelGuard-S (Tang et al., USENIX Security 2024).
It is not the full paper implementation or a universal extraction guarantee.
"""
from __future__ import annotations

import math
import threading
from typing import Iterable


class ProbabilityVectorError(ValueError):
    """Raised when an upstream response is not a valid probability vector."""


class OrderedProbabilityQuantizer:
    """Map nearby probability vectors to a stable class-conditional centroid.

    A centroid is only considered for vectors with the same argmax class, so
    the top-1 label is preserved. Any replacement is within the configured L1
    radius. If the bounded centroid store is full, outputs pass through as-is.
    """

    def __init__(self, epsilon: float = 0.05, max_centroids: int = 2048):
        if not math.isfinite(epsilon) or epsilon < 0 or epsilon > 2:
            raise ValueError("epsilon must be finite and between 0 and 2")
        if not isinstance(max_centroids, int) or max_centroids < 1 or max_centroids > 100_000:
            raise ValueError("max_centroids must be between 1 and 100000")
        self.epsilon = float(epsilon)
        self.max_centroids = max_centroids
        self._centroids: dict[tuple[int, int], list[tuple[float, ...]]] = {}
        self._size = 0
        self._lock = threading.Lock()
        self._mapped = 0
        self._added = 0
        self._capacity_passthrough = 0

    @staticmethod
    def validate(values: Iterable[object]) -> tuple[float, ...]:
        if isinstance(values, (str, bytes, bytearray)):
            raise ProbabilityVectorError("probability vector must be a numeric array")
        try:
            raw_values = tuple(values)
            if any(isinstance(v, bool) for v in raw_values):
                raise ProbabilityVectorError("probability vector must not contain booleans")
            vector = tuple(float(v) for v in raw_values)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ProbabilityVectorError("probability vector must contain finite numbers") from exc
        if len(vector) < 2 or any(not math.isfinite(v) or v < 0 or v > 1 for v in vector):
            raise ProbabilityVectorError("probability vector needs at least two finite values in [0, 1]")
        if abs(sum(vector) - 1.0) > 1e-5:
            raise ProbabilityVectorError("probability vector must sum to 1 within 1e-5")
        return vector

    @staticmethod
    def _label(vector: tuple[float, ...]) -> int:
        return max(range(len(vector)), key=vector.__getitem__)

    def apply(self, values: Iterable[object]) -> tuple[list[float], str]:
        vector = self.validate(values)
        key = (len(vector), self._label(vector))
        with self._lock:
            centroids = self._centroids.setdefault(key, [])
            for centroid in centroids:
                distance = sum(abs(a - b) for a, b in zip(vector, centroid))
                if distance <= self.epsilon:
                    self._mapped += int(centroid != vector)
                    return list(centroid), "quantized" if centroid != vector else "unchanged"
            if self._size >= self.max_centroids:
                self._capacity_passthrough += 1
                return list(vector), "capacity_passthrough"
            centroids.append(vector)
            self._size += 1
            self._added += 1
            return list(vector), "centroid_added"

    def seed(self, vectors: Iterable[Iterable[object]]) -> int:
        """Initialize from owner-supplied trusted calibration outputs.

        Every input is validated and its representative remains within epsilon
        and in the same argmax class. Refuse partial calibration on capacity.
        """
        count = 0
        for vector in vectors:
            _, status = self.apply(vector)
            if status == "capacity_passthrough":
                raise ValueError("calibration set exceeds MODELGUARD_QUANTIZER_MAX_CENTROIDS")
            count += 1
        return count

    def stats(self) -> dict[str, int | float]:
        with self._lock:
            return {
                "centroids": self._size,
                "mapped": self._mapped,
                "centroid_added": self._added,
                "capacity_passthrough": self._capacity_passthrough,
            }

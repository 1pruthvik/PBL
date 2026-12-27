"""Small pure-Python logistic model helpers used by the local evaluation."""
from __future__ import annotations

import math
from typing import Sequence

FEATURES = ["age_scaled", "studytime_scaled", "failures_scaled", "absences_scaled"]


def sigmoid(z: float) -> float:
    z = max(-30.0, min(30.0, float(z)))
    return 1.0 / (1.0 + math.exp(-z))


def fit(rows: list[tuple[list[float], int]], steps: int = 1400, rate: float = 0.28, l2: float = 0.001, positive_weight: float = 1.0) -> list[float]:
    if not rows or not rows[0][0]:
        raise ValueError("training rows must be non-empty and have features")
    dimension = len(rows[0][0])
    if any(len(x) != dimension or y not in (0, 1) for x, y in rows):
        raise ValueError("training rows must have a consistent numeric shape and binary labels")
    if not math.isfinite(positive_weight) or positive_weight <= 0:
        raise ValueError("positive_weight must be a finite positive number")
    weights = [0.0] * (dimension + 1)
    n = len(rows)
    for _ in range(steps):
        gradient = [0.0] * (dimension + 1)
        for x, target in rows:
            xx = [1.0] + x
            error = (sigmoid(sum(a * b for a, b in zip(weights, xx))) - target) * (positive_weight if target == 1 else 1.0)
            for j, value in enumerate(xx):
                gradient[j] += error * value
        for j in range(dimension + 1):
            weights[j] -= rate * (gradient[j] / n + l2 * weights[j])
    return weights


def fit_soft(rows: list[tuple[list[float], float]], steps: int = 1400, rate: float = 0.28, l2: float = 0.001) -> list[float]:
    if not rows or not rows[0][0]:
        raise ValueError("soft-target rows must be non-empty and have features")
    dimension = len(rows[0][0])
    if any(len(x) != dimension or not 0.0 <= float(target) <= 1.0 for x, target in rows):
        raise ValueError("soft-target rows must have a consistent numeric shape and targets in [0,1]")
    weights = [0.0] * (dimension + 1)
    n = len(rows)
    for _ in range(steps):
        gradient = [0.0] * (dimension + 1)
        for x, target in rows:
            xx = [1.0] + x
            error = sigmoid(sum(a * b for a, b in zip(weights, xx))) - float(target)
            for j, value in enumerate(xx):
                gradient[j] += error * value
        for j in range(dimension + 1):
            weights[j] -= rate * (gradient[j] / n + l2 * weights[j])
    return weights


def prob(weights: Sequence[float], x: Sequence[float]) -> float:
    if len(weights) != len(x) + 1:
        raise ValueError("weight and feature dimensions do not match")
    return sigmoid(weights[0] + sum(a * b for a, b in zip(weights[1:], x)))


def predict(weights: Sequence[float], x: Sequence[float]) -> int:
    return int(prob(weights, x) >= 0.5)

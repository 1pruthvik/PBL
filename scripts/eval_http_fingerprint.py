"""Compare owner-keyed black-box fingerprint responses on local models only."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
from sklearn.datasets import load_wine
from sklearn.model_selection import train_test_split

from modelguard_fingerprint import compare_labels, generate_challenges
from scripts.eval_http_extraction import LocalOracle, _api_query, _estimator


FAMILIES = ("logistic", "decision_tree", "random_forest", "hist_gradient_boosting")


def run_fingerprint(*, owner_family: str = "random_forest", candidate_family: str = "logistic",
                    challenge_count: int = 64, seed: int = 37, key: bytes | None = None) -> dict[str, Any]:
    if key is None:
        key = secrets.token_bytes(32)
        key_source = "ephemeral (save securely to reproduce; never included in report)"
    else:
        key_source = "provided secret key (not disclosed)"
    dataset = load_wine()
    x_train, x_test, y_train, _ = train_test_split(
        dataset.data, dataset.target, test_size=0.25, random_state=seed, stratify=dataset.target,
    )
    if owner_family not in FAMILIES or candidate_family not in FAMILIES:
        raise ValueError("owner_family and candidate_family must be supported estimator families")
    baseline_family = next(family for family in FAMILIES if family not in {owner_family, candidate_family})
    owner = _estimator(owner_family, seed).fit(x_train, y_train)
    candidate = _estimator(candidate_family, seed + 1).fit(x_train, y_train)
    baseline = _estimator(baseline_family, seed + 2).fit(x_train, y_train)
    lower = np.asarray(x_train, dtype=float).min(axis=0)
    upper = np.asarray(x_train, dtype=float).max(axis=0)
    probes, commitment = generate_challenges(key, lower, upper, challenge_count)
    oracles = [
        LocalOracle(model, x_train.shape[1], sorted(int(v) for v in np.unique(y_train)))
        for model in (owner, candidate, baseline)
    ]
    try:
        outputs: list[list[int]] = [[], [], []]
        latency: list[list[float]] = [[], [], []]
        for row in probes:
            for index, oracle in enumerate(oracles):
                answer, duration = _api_query(oracle.url, oracle.token, row)
                outputs[index].append(int(answer["label"]))
                latency[index].append(duration)
        return {
            "schema_version": "modelguard.blackbox-fingerprint.v1",
            "disclaimer": "Behavioral agreement is corroborative research evidence only, not proof of legal ownership or model copying.",
            "dataset": {
                "name": "Wine",
                "source": "UCI Machine Learning Repository via scikit-learn load_wine",
                "license": "CC BY 4.0; preserve dataset attribution and verify source terms before redistribution",
                "feature_count": int(x_train.shape[1]),
                "dataset_digest": hashlib.sha256(np.asarray(dataset.data).tobytes() + np.asarray(dataset.target).tobytes()).hexdigest(),
            },
            "protocol": {
                "transport": "authenticated localhost HTTP only",
                "owner_family": owner_family,
                "candidate_family": candidate_family,
                "unrelated_baseline_family": baseline_family,
                "challenge_count": int(challenge_count),
                "challenge_commitment_sha256": commitment,
                "key_source": key_source,
                "secret_key_in_report": False,
                "challenge_inputs_in_report": False,
                "seed": int(seed),
            },
            "comparison": {
                "owner_vs_candidate": compare_labels(outputs[0], outputs[1]),
                "owner_vs_unrelated_baseline": compare_labels(outputs[0], outputs[2]),
            },
            "http_latency_ms_mean": [round(statistics.mean(items), 4) for items in latency],
        }
    finally:
        for oracle in oracles:
            oracle.stop()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", choices=FAMILIES, default="random_forest")
    parser.add_argument("--candidate", choices=FAMILIES, default="logistic")
    parser.add_argument("--challenges", type=int, default=64)
    parser.add_argument("--seed", type=int, default=37)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    secret = os.environ.get("MODELGUARD_FINGERPRINT_KEY")
    report = run_fingerprint(
        owner_family=args.owner,
        candidate_family=args.candidate,
        challenge_count=args.challenges,
        seed=args.seed,
        key=secret.encode() if secret else None,
    )
    raw = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(raw, encoding="utf-8")
    else:
        print(raw, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

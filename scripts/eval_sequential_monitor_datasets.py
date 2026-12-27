"""Research-only held-out benign calibration across public tabular datasets."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.datasets import load_breast_cancer, load_digits, load_iris, load_wine

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from modelguard_sequential_monitor import CalibratedSequentialMonitor


DATASETS = {
    "wine": {
        "loader": load_wine,
        "source": "UCI Machine Learning Repository: Wine",
        "source_url": "https://archive.ics.uci.edu/dataset/109/wine",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
    },
    "iris": {
        "loader": load_iris,
        "source": "UCI Machine Learning Repository: Iris",
        "source_url": "https://archive.ics.uci.edu/dataset/53/iris",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
    },
    "breast_cancer_wisconsin_diagnostic": {
        "loader": load_breast_cancer,
        "source": "UCI Machine Learning Repository: Breast Cancer Wisconsin (Diagnostic)",
        "source_url": "https://archive.ics.uci.edu/dataset/17/breast+cancer+wisconsin+diagnostic",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
    },
    "optical_digits": {
        "loader": load_digits,
        "source": "UCI Machine Learning Repository: Optical Recognition of Handwritten Digits (scikit-learn bundled 8x8 subset)",
        "source_url": "https://archive.ics.uci.edu/dataset/80/optical+recognition+of+handwritten+digits",
        "license": "CC BY 4.0",
        "license_url": "https://creativecommons.org/licenses/by/4.0/",
    },
}


def evaluate(*, names: list[str] | None = None, seed: int = 83, target_fpr: float = 0.05) -> dict[str, Any]:
    selected = names or list(DATASETS)
    unknown = sorted(set(selected) - set(DATASETS))
    if unknown:
        raise ValueError(f"unknown datasets: {', '.join(unknown)}")
    results = []
    for index, name in enumerate(selected):
        metadata = DATASETS[name]
        bunch = metadata["loader"]()
        rows = np.asarray(bunch.data, dtype=float)
        monitor, calibration = CalibratedSequentialMonitor.calibrate(
            rows, session_count=40, target_fpr=target_fpr, seed=seed + index,
        )
        # Probe one bundled source row to illustrate recommendation semantics;
        # this is not an independent held-out prediction and is never enforced.
        observation = monitor.observe(rows[-1])
        results.append({
            "name": name,
            "source": metadata["source"],
            "source_url": metadata["source_url"],
            "license": metadata["license"],
            "license_url": metadata["license_url"],
            "rows": int(rows.shape[0]),
            "features": int(rows.shape[1]),
            "calibration": calibration,
            "example_recommendation": {
                "risk_level": observation["risk_level"],
                "confidence_level": observation["confidence_level"],
                "recommended_action": observation["recommended_action"],
                "confidence_note": observation["confidence_note"],
            },
        })
    return {
        "schema_version": "modelguard.sequential-monitor-dataset-study.v1",
        "scope": "research-only, descriptive calibration study; no production enforcement",
        "disclaimer": "Results are limited to these bundled public benchmark datasets and synthetic session resampling. They do not establish production error rates or generalization.",
        "seed": int(seed),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets", nargs="+", choices=tuple(DATASETS), default=list(DATASETS))
    parser.add_argument("--seed", type=int, default=83)
    parser.add_argument("--target-fpr", type=float, default=0.05)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        report = evaluate(names=args.datasets, seed=args.seed, target_fpr=args.target_fpr)
    except ValueError as error:
        parser.error(str(error))
    encoded = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    else:
        print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

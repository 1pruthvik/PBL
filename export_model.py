"""Trusted local exporter for ModelGuard.

Run this in your own trusted Python environment to convert an owned model into
a safe ModelGuard artifact (modelguard.linear.v1 JSON or .onnx + modelguard.onnx.v1 bundle)
alongside a real *_parity.json reference file generated from the original model.

Never run this on untrusted pickle/joblib files from unknown sources.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
from pathlib import Path
from typing import Any


def _to_2d_rows(X_ref: Any, n_features: int) -> list[list[float]]:
    rows = X_ref.tolist() if hasattr(X_ref, "tolist") else list(X_ref)
    if not rows:
        raise ValueError("X_reference must contain at least 1 row")
    cleaned: list[list[float]] = []
    for row in rows:
        vec = [float(v) for v in row]
        if len(vec) != n_features:
            raise ValueError(f"Each reference row must have {n_features} features")
        cleaned.append(vec)
    return cleaned


def export_sklearn_linear(
    estimator: Any,
    feature_names: list[str],
    X_reference: Any,
    out_prefix: str | Path,
    name: str = "Exported scikit-learn linear model",
    output_name: str = "prediction",
) -> tuple[Path, Path]:
    """Export a scikit-learn Linear/Ridge/Lasso/binary LogisticRegression (or StandardScaler Pipeline)."""
    n_features = len(feature_names)
    rows = _to_2d_rows(X_reference, n_features)

    means = [0.0] * n_features
    scales = [1.0] * n_features
    core = estimator

    steps = getattr(estimator, "named_steps", None)
    if steps is not None:
        step_list = list(steps.values())
        if len(step_list) == 2 and hasattr(step_list[0], "mean_") and hasattr(step_list[0], "scale_"):
            means = [float(v) for v in step_list[0].mean_]
            scales = [float(v) for v in step_list[0].scale_]
            core = step_list[1]
        elif len(step_list) == 1:
            core = step_list[0]
        else:
            raise ValueError("Pipeline must be [StandardScaler, Linear/Logistic] or use export_sklearn_onnx for multi-step pipelines")

    if not hasattr(core, "coef_") or not hasattr(core, "intercept_"):
        raise ValueError("Estimator must expose coef_ and intercept_ (use export_sklearn_onnx for trees/ensembles/MLPs)")

    coef = core.coef_
    coef_arr = coef[0] if getattr(coef, "ndim", 1) == 2 else coef
    if getattr(coef, "ndim", 1) == 2 and len(coef) > 1:
        raise ValueError("Multi-class LogisticRegression is not supported by modelguard.linear.v1; export to ONNX instead.")

    classes = getattr(core, "classes_", None)
    is_binary_clf = classes is not None
    if is_binary_clf and len(classes) != 2:
        raise ValueError("Only binary classification is supported by modelguard.linear.v1; export multi-class to ONNX.")

    intercept_val = core.intercept_[0] if hasattr(core.intercept_, "__len__") else core.intercept_
    spec = {
        "format": "modelguard.linear.v1",
        "name": name,
        "task": "binary_classification" if is_binary_clf else "regression",
        "output_name": output_name,
        "feature_names": list(feature_names),
        "coefficients": [float(v) for v in coef_arr],
        "intercept": float(intercept_val),
        "feature_means": means,
        "feature_scales": scales,
        "example_input": rows[0],
    }

    preds = estimator.predict(rows)
    probs = estimator.predict_proba(rows)[:, 1] if is_binary_clf and hasattr(estimator, "predict_proba") else None
    parity_rows = []
    for idx, vec in enumerate(rows):
        entry: dict[str, Any] = {"features": vec, "expected_prediction": int(preds[idx]) if is_binary_clf else float(preds[idx])}
        if probs is not None:
            entry["expected_score"] = float(probs[idx])
        parity_rows.append(entry)

    prefix = Path(out_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    model_path = prefix.with_suffix(".json")
    parity_path = prefix.with_name(prefix.stem + "_parity.json")
    model_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    parity_path.write_text(json.dumps({"rtol": 1e-6, "atol": 1e-6, "rows": parity_rows}, indent=2) + "\n", encoding="utf-8")
    return model_path, parity_path


def export_pytorch_onnx(
    module: Any,
    feature_names: list[str],
    X_reference: Any,
    out_prefix: str | Path,
    task: str = "regression",
    class_names: list[str | int] | None = None,
    name: str = "Exported PyTorch ONNX model",
    output_name: str = "prediction",
) -> tuple[Path, Path, Path]:
    """Export a PyTorch nn.Module to .onnx, a modelguard.onnx.v1 JSON bundle, and *_parity.json."""
    import torch

    n_features = len(feature_names)
    rows = _to_2d_rows(X_reference, n_features)
    module.eval()
    sample = torch.tensor([rows[0]], dtype=torch.float32)

    buf = io.BytesIO()
    export_kwargs = dict(
        input_names=["features"],
        output_names=[output_name],
        dynamic_axes={"features": {0: "batch"}, output_name: {0: "batch"}},
        opset_version=17,
    )
    try:
        torch.onnx.export(module, sample, buf, dynamo=False, **export_kwargs)
    except TypeError:
        torch.onnx.export(module, sample, buf, **export_kwargs)
    raw_onnx = buf.getvalue()

    with torch.no_grad():
        x_tensor = torch.tensor(rows, dtype=torch.float32)
        out_tensor = module(x_tensor).detach().cpu().numpy()

    parity_rows = []
    for idx, vec in enumerate(rows):
        row_out = out_tensor[idx]
        if task == "regression":
            val = float(row_out.reshape(-1)[0]) if row_out.size == 1 else [float(v) for v in row_out.reshape(-1)]
            parity_rows.append({"features": vec, "expected_prediction": val})
        else:
            flat = [float(v) for v in row_out.reshape(-1)]
            if len(flat) == 1:
                thresh = 0.5 if 0.0 <= flat[0] <= 1.0 else 0.0
                pred_idx = int(flat[0] >= thresh)
            else:
                pred_idx = int(max(range(len(flat)), key=lambda i: flat[i]))
            pred = class_names[pred_idx] if class_names and pred_idx < len(class_names) else pred_idx
            parity_rows.append({"features": vec, "expected_prediction": pred})

    return _write_onnx_artifacts(raw_onnx, feature_names, rows[0], task, class_names, name, output_name, out_prefix, parity_rows)


def export_sklearn_onnx(
    estimator: Any,
    feature_names: list[str],
    X_reference: Any,
    out_prefix: str | Path,
    task: str = "regression",
    class_names: list[str | int] | None = None,
    name: str = "Exported scikit-learn ONNX model",
    output_name: str = "prediction",
) -> tuple[Path, Path, Path]:
    """Export any skl2onnx-supported scikit-learn estimator (trees, ensembles, MLP, SVM) to ONNX + parity."""
    try:
        from skl2onnx import to_onnx
        import numpy as np
    except ImportError as exc:
        raise RuntimeError("skl2onnx is required for export_sklearn_onnx (pip install skl2onnx).") from exc

    n_features = len(feature_names)
    rows = _to_2d_rows(X_reference, n_features)
    arr = np.array(rows, dtype=np.float32)

    options = {type(estimator): {"zipmap": False}} if task != "regression" else None
    onnx_model = to_onnx(estimator, arr[:1], options=options, target_opset=17)
    raw_onnx = onnx_model.SerializeToString()

    preds = estimator.predict(rows)
    parity_rows = []
    for idx, vec in enumerate(rows):
        if task == "regression":
            val = float(preds[idx])
        else:
            raw_pred = preds[idx].item() if hasattr(preds[idx], "item") else preds[idx]
            val = class_names[raw_pred] if class_names and isinstance(raw_pred, int) and raw_pred < len(class_names) else raw_pred
        parity_rows.append({"features": vec, "expected_prediction": val})

    return _write_onnx_artifacts(raw_onnx, feature_names, rows[0], task, class_names, name, output_name, out_prefix, parity_rows)


def _write_onnx_artifacts(
    raw_onnx: bytes,
    feature_names: list[str],
    example_input: list[float],
    task: str,
    class_names: list[str | int] | None,
    name: str,
    output_name: str,
    out_prefix: str | Path,
    parity_rows: list[dict[str, Any]],
) -> tuple[Path, Path, Path]:
    prefix = Path(out_prefix)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    onnx_path = prefix.with_suffix(".onnx")
    bundle_path = prefix.with_name(prefix.stem + ".onnx.bundle.json")
    parity_path = prefix.with_name(prefix.stem + "_parity.json")

    onnx_path.write_bytes(raw_onnx)
    bundle: dict[str, Any] = {
        "format": "modelguard.onnx.v1",
        "name": name,
        "task": task,
        "output_name": output_name,
        "feature_names": list(feature_names),
        "example_input": example_input,
        "onnx_base64": base64.b64encode(raw_onnx).decode("ascii"),
    }
    if class_names is not None:
        bundle["class_names"] = list(class_names)
    bundle_path.write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
    parity_path.write_text(json.dumps({"rtol": 1e-5, "atol": 1e-5, "rows": parity_rows}, indent=2) + "\n", encoding="utf-8")
    return onnx_path, bundle_path, parity_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Export an owned model into safe ModelGuard artifacts + parity fixture.")
    parser.add_argument("--demo-pytorch-stock", action="store_true", help="Generate an illustrative PyTorch ONNX stock-price smoke test model under instance/demo_stock_mlp")
    args = parser.parse_args()
    if args.demo_pytorch_stock:
        import torch
        import torch.nn as nn

        torch.manual_seed(7)
        net = nn.Sequential(nn.Linear(4, 8), nn.ReLU(), nn.Linear(8, 1))
        sample_rows = [
            [150.0, 152.0, 148.0, 50.0],
            [100.0, 104.0, 98.0, 25.0],
            [200.0, 205.0, 195.0, 100.0],
            [75.0, 77.0, 74.0, 15.0],
        ]
        onnx_p, bundle_p, parity_p = export_pytorch_onnx(
            net,
            ["open_price", "high_price", "low_price", "volume_millions"],
            sample_rows,
            Path("instance") / "demo_stock_mlp",
            task="regression",
            name="Demo PyTorch Stock Regressor (illustrative)",
            output_name="next_close_price",
        )
        print(f"Created illustrative ONNX bundle:\n  ONNX: {onnx_p}\n  Bundle JSON: {bundle_p}\n  Parity JSON: {parity_p}")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

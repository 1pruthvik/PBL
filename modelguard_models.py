"""Safe model intake, validation, CPU-only ONNX execution, persistence, and parity verification."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable

try:
    import numpy as np
    import onnx
    from onnx import TensorProto
    import onnxruntime as ort

    ONNX_AVAILABLE = True
    ONNX_VERSION = getattr(onnx, "__version__", "unknown")
    ORT_VERSION = getattr(ort, "__version__", "unknown")
except Exception:  # pragma: no cover - exercised when optional deps are absent
    np = None
    onnx = None
    TensorProto = None
    ort = None
    ONNX_AVAILABLE = False
    ONNX_VERSION = None
    ORT_VERSION = None


ALLOWED_ONNX_DOMAINS = {"", "ai.onnx", "ai.onnx.ml"}
DISALLOWED_ONNX_OPS = {"Loop", "Scan"}
MAX_ONNX_INITIALIZER_ELEMENTS = 25_000_000
PICKLE_PREFIXES = (b"\x80\x02", b"\x80\x03", b"\x80\x04", b"\x80\x05")
ZIP_PREFIX = b"PK\x03\x04"


def sigmoid(z: float) -> float:
    z = max(-30.0, min(30.0, float(z)))
    return 1.0 / (1.0 + math.exp(-z))


def _check_non_bool_finite(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("numeric values must be finite numbers")
    return float(value)


def _validate_feature_names(names: Any, max_features: int) -> list[str]:
    if (
        not isinstance(names, list)
        or not names
        or len(names) > max_features
        or any(not isinstance(n, str) or not n.strip() or len(n) > 64 for n in names)
        or len({n.strip() for n in names}) != len(names)
    ):
        raise ValueError(f"feature_names must contain 1-{max_features} unique, non-empty names")
    return [n.strip() for n in names]


def build_output_schema(spec: dict[str, Any]) -> dict[str, Any]:
    task = spec["task"]
    if spec["format"] in ("modelguard.linear.v1", "modelguard.local.teacher.v1"):
        if task == "binary_classification":
            return {
                "task": task,
                "primary_field": "prediction",
                "fields": ["prediction", "score"],
                "classes": [0, 1],
                "has_confidence": True,
            }
        return {
            "task": task,
            "primary_field": "prediction",
            "fields": ["prediction"],
            "has_confidence": False,
        }

    # ONNX schema summary
    outputs = spec.get("onnx_outputs", [])
    has_prob = spec.get("has_probabilities", False)
    fields = ["prediction"] + (["probabilities", "score"] if has_prob else [])
    schema: dict[str, Any] = {
        "task": task,
        "primary_field": "prediction",
        "fields": fields,
        "onnx_outputs": outputs,
        "has_confidence": has_prob,
    }
    if spec.get("class_names"):
        schema["classes"] = spec["class_names"]
    return schema


def validate_linear_model(spec: dict[str, Any], max_features: int = 128) -> dict[str, Any]:
    task = spec.get("task")
    if task not in ("regression", "binary_classification"):
        raise ValueError("task must be regression or binary_classification")
    names = _validate_feature_names(spec.get("feature_names"), max_features)
    weights = spec.get("coefficients")
    if not isinstance(weights, list) or len(weights) != len(names):
        raise ValueError("coefficients must have one number per feature")
    intercept = spec.get("intercept", 0.0)
    means = spec.get("feature_means", [0.0] * len(names))
    scales = spec.get("feature_scales", [1.0] * len(names))
    vectors = [weights, means, scales]
    if any(not isinstance(vec, list) or len(vec) != len(names) for vec in vectors):
        raise ValueError("coefficients, feature_means, and feature_scales must match feature count")
    values = [intercept] + [v for vec in vectors for v in vec]
    if any(
        isinstance(v, bool)
        or not isinstance(v, (int, float))
        or not math.isfinite(v)
        or abs(v) > 1e12
        for v in values
    ):
        raise ValueError("model numeric values must be finite and within +/-1e12")
    if any(v <= 0 for v in scales):
        raise ValueError("feature_scales must be positive")
    name = spec.get("name", "Uploaded linear model")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError("name must be a non-empty string up to 120 characters")
    output = spec.get("output_name", "prediction")
    if not isinstance(output, str) or not output.strip() or len(output) > 64:
        raise ValueError("output_name must be a non-empty string up to 64 characters")
    example = spec.get("example_input", means)
    if (
        not isinstance(example, list)
        or len(example) != len(names)
        or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in example)
    ):
        raise ValueError("example_input must contain one finite number per feature")
    clean: dict[str, Any] = {
        "format": "modelguard.linear.v1",
        "name": name.strip(),
        "task": task,
        "output_name": output.strip(),
        "feature_names": names,
        "coefficients": [float(v) for v in weights],
        "intercept": float(intercept),
        "feature_means": [float(v) for v in means],
        "feature_scales": [float(v) for v in scales],
        "example_input": [float(v) for v in example],
    }
    clean["model_id"] = hashlib.sha256(
        json.dumps(clean, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:12]
    clean["output_schema"] = build_output_schema(clean)
    return clean


def _inspect_onnx_graph(graph: Any, element_budget: list[int]) -> None:
    for init in graph.initializer:
        if init.data_location == TensorProto.EXTERNAL or len(init.external_data) > 0:
            raise ValueError("ONNX models with external tensor data references are rejected")
        elems = 1
        for dim in init.dims:
            if dim < 0:
                raise ValueError("ONNX initializer dimensions must be non-negative")
            elems *= max(1, int(dim))
        element_budget[0] += elems
        if element_budget[0] > MAX_ONNX_INITIALIZER_ELEMENTS:
            raise ValueError("ONNX initializer tensor count exceeds local memory safety limit")

    for node in graph.node:
        domain = node.domain or ""
        if domain not in ALLOWED_ONNX_DOMAINS:
            raise ValueError(f"Unsupported ONNX operator domain '{domain}'. Custom operator domains are rejected.")
        if node.op_type in DISALLOWED_ONNX_OPS:
            raise ValueError(f"ONNX operator '{node.op_type}' is rejected to prevent unbounded execution.")
        for attr in node.attribute:
            if attr.HasField("t"):
                if attr.t.data_location == TensorProto.EXTERNAL or len(attr.t.external_data) > 0:
                    raise ValueError("ONNX tensor attributes with external data references are rejected")
            for t in attr.tensors:
                if t.data_location == TensorProto.EXTERNAL or len(t.external_data) > 0:
                    raise ValueError("ONNX tensor attributes with external data references are rejected")
            if attr.HasField("g"):
                _inspect_onnx_graph(attr.g, element_budget)
            for sub in attr.graphs:
                _inspect_onnx_graph(sub, element_budget)


def _create_cpu_onnx_session(raw_bytes: bytes) -> Any:
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    opts.enable_mem_pattern = True
    opts.log_severity_level = 3
    return ort.InferenceSession(raw_bytes, sess_options=opts, providers=["CPUExecutionProvider"])


def _check_raw_artifact_safety(raw_bytes: bytes, max_model_bytes: int) -> None:
    if not raw_bytes:
        raise ValueError("Model payload is empty")
    if len(raw_bytes) > max_model_bytes:
        raise ValueError(f"Model artifact exceeds the {max_model_bytes:,} byte limit")
    if any(raw_bytes.startswith(prefix) for prefix in PICKLE_PREFIXES):
        raise ValueError("Pickle/joblib binary artifacts are rejected because deserialization can execute code.")
    if raw_bytes.startswith(ZIP_PREFIX):
        raise ValueError("ZIP/skops/joblib archives are rejected; export to ONNX or modelguard.linear.v1 JSON.")


def validate_onnx_model(
    spec: dict[str, Any],
    max_model_bytes: int = 5_000_000,
    max_features: int = 128,
    raw_bytes_override: bytes | None = None,
) -> tuple[dict[str, Any], Any]:
    if not ONNX_AVAILABLE:
        raise ValueError("ONNX Runtime is not installed in this Python environment.")

    if raw_bytes_override is not None:
        raw_bytes = raw_bytes_override
    else:
        b64 = spec.get("onnx_base64")
        if not isinstance(b64, str) or not b64.strip():
            raise ValueError("modelguard.onnx.v1 requires a non-empty base64-encoded onnx_base64 field")
        try:
            raw_bytes = base64.b64decode(b64.strip(), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("onnx_base64 is not valid base64 data") from exc

    _check_raw_artifact_safety(raw_bytes, max_model_bytes)

    try:
        proto = onnx.load_from_string(raw_bytes)
    except Exception as exc:
        raise ValueError(f"Invalid ONNX protobuf artifact: {exc}") from exc

    for opset in proto.opset_import:
        if (opset.domain or "") not in ALLOWED_ONNX_DOMAINS:
            raise ValueError(f"Unsupported ONNX opset domain '{opset.domain}'. Only standard ONNX/ML domains are allowed.")

    try:
        onnx.checker.check_model(proto)
    except Exception as exc:
        raise ValueError(f"ONNX graph validation failed: {exc}") from exc

    _inspect_onnx_graph(proto.graph, [0])

    try:
        session = _create_cpu_onnx_session(raw_bytes)
    except Exception as exc:
        raise ValueError(f"ONNX Runtime failed to initialize CPU session: {exc}") from exc

    inputs = session.get_inputs()
    outputs = session.get_outputs()
    if len(inputs) != 1:
        raise ValueError(f"ONNX model must declare exactly 1 input tensor; found {len(inputs)}")
    if not outputs:
        raise ValueError("ONNX model must declare at least 1 output")

    inp = inputs[0]
    if inp.type not in ("tensor(float)", "tensor(double)"):
        raise ValueError(f"ONNX input type '{inp.type}' is unsupported; expected tensor(float) or tensor(double)")
    if not isinstance(inp.shape, list) or len(inp.shape) != 2:
        raise ValueError(f"ONNX input tensor must be 2D [batch, features]; got shape {inp.shape}")
    batch_dim, feat_dim = inp.shape[0], inp.shape[1]
    if isinstance(batch_dim, int) and batch_dim not in (1,):
        raise ValueError(f"ONNX batch dimension must be dynamic or 1; got {batch_dim}")
    if not isinstance(feat_dim, int) or feat_dim < 1 or feat_dim > max_features:
        raise ValueError(f"ONNX feature dimension must be a static integer in 1..{max_features}; got {feat_dim}")

    task = spec.get("task", "regression")
    if task not in ("regression", "binary_classification", "multiclass_classification"):
        raise ValueError("task must be regression, binary_classification, or multiclass_classification")

    raw_names = spec.get("feature_names")
    if raw_names is None or raw_names == []:
        names = [f"feature_{i}" for i in range(feat_dim)]
    else:
        names = _validate_feature_names(raw_names, max_features)
        if len(names) != feat_dim:
            raise ValueError(f"feature_names count ({len(names)}) does not match ONNX input feature dimension ({feat_dim})")

    name = spec.get("name", "Uploaded ONNX model")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError("name must be a non-empty string up to 120 characters")
    output_name = spec.get("output_name", outputs[0].name or "prediction")
    if not isinstance(output_name, str) or not output_name.strip() or len(output_name) > 64:
        raise ValueError("output_name must be a non-empty string up to 64 characters")

    class_names = spec.get("class_names")
    if class_names is not None:
        if (
            not isinstance(class_names, list)
            or len(class_names) < 2
            or any(not isinstance(c, (str, int)) or isinstance(c, bool) or str(c).strip() == "" for c in class_names)
        ):
            raise ValueError("class_names must be a list of at least 2 strings or integers")

    example = spec.get("example_input")
    if example is None or example == []:
        example = [0.0] * feat_dim
    elif (
        not isinstance(example, list)
        or len(example) != feat_dim
        or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in example)
    ):
        raise ValueError(f"example_input must contain {feat_dim} finite numbers")
    example_floats = [float(v) for v in example]

    clean: dict[str, Any] = {
        "format": "modelguard.onnx.v1",
        "name": name.strip(),
        "task": task,
        "output_name": output_name.strip(),
        "feature_names": names,
        "input_name": inp.name,
        "input_dtype": inp.type,
        "input_shape": [None if not isinstance(d, int) else d for d in inp.shape],
        "onnx_outputs": [{"name": o.name, "type": o.type} for o in outputs],
        "example_input": example_floats,
        "model_id": hashlib.sha256(raw_bytes).hexdigest()[:12],
        "onnx_bytes_size": len(raw_bytes),
    }
    if class_names is not None:
        clean["class_names"] = list(class_names)

    # Smoke-test inference on example_input to verify outputs are finite and interpretable.
    smoke = evaluate_onnx(clean, example_floats, session=session)
    clean["has_probabilities"] = "probabilities" in smoke or "score" in smoke
    clean["output_schema"] = build_output_schema(clean)
    return clean, session


def validate_model(
    spec: Any,
    max_model_bytes: int = 5_000_000,
    max_features: int = 128,
) -> tuple[dict[str, Any], Any | None]:
    if not isinstance(spec, dict):
        raise ValueError(
            "Unsupported model artifact. Expected modelguard.linear.v1 or modelguard.onnx.v1 JSON, or a validated .onnx model."
        )
    fmt = spec.get("format")
    if fmt == "modelguard.linear.v1":
        return validate_linear_model(spec, max_features=max_features), None
    if fmt == "modelguard.onnx.v1":
        return validate_onnx_model(spec, max_model_bytes=max_model_bytes, max_features=max_features)
    raise ValueError(
        "Unsupported model format. Supported: modelguard.linear.v1 JSON and modelguard.onnx.v1 / .onnx. "
        "Pickle, joblib, cloudpickle, skops, and raw PyTorch checkpoints are intentionally rejected."
    )


def _to_python_scalar(val: Any) -> Any:
    if np is not None and isinstance(val, np.generic):
        val = val.item()
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError("Model inference produced a non-finite floating-point value")
        return float(val)
    return val


def _extract_onnx_probabilities(raw_prob_output: Any) -> tuple[Any, list[float]]:
    # ZipMap from skl2onnx: list of dicts [{label: prob, ...}]
    if isinstance(raw_prob_output, list) and raw_prob_output and isinstance(raw_prob_output[0], dict):
        mapping = {str(k): _to_python_scalar(v) for k, v in raw_prob_output[0].items()}
        probs_list = list(mapping.values())
        return mapping, probs_list
    arr = np.asarray(raw_prob_output)
    flat = [_to_python_scalar(v) for v in arr.reshape(-1).tolist()]
    return flat, flat


def evaluate_onnx(spec: dict[str, Any], values: list[Any], session: Any) -> dict[str, Any]:
    if session is None:
        raise ValueError("Active ONNX Runtime session is not initialized")
    if not isinstance(values, list) or len(values) != len(spec["feature_names"]):
        raise ValueError(
            f"features must contain exactly {len(spec['feature_names'])} values in the model's declared feature order"
        )
    cleaned = [_check_non_bool_finite(v) for v in values]
    dtype = np.float64 if spec.get("input_dtype") == "tensor(double)" else np.float32
    tensor = np.array([cleaned], dtype=dtype)
    outputs = session.run(None, {spec["input_name"]: tensor})
    task = spec["task"]

    if task == "regression":
        arr = np.asarray(outputs[0])
        flat = [_to_python_scalar(v) for v in arr.reshape(-1).tolist()]
        if not flat:
            raise ValueError("ONNX regression model returned an empty output tensor")
        return {"prediction": flat[0] if len(flat) == 1 else flat}

    # Classification (binary_classification or multiclass_classification)
    if len(outputs) >= 2:
        label_arr = np.asarray(outputs[0]).reshape(-1).tolist()
        pred_raw = _to_python_scalar(label_arr[0]) if label_arr else None
        probs_repr, probs_list = _extract_onnx_probabilities(outputs[1])
        class_names = spec.get("class_names")
        if class_names and isinstance(pred_raw, int) and 0 <= pred_raw < len(class_names):
            pred = class_names[pred_raw]
        else:
            pred = pred_raw
        result: dict[str, Any] = {"prediction": pred, "probabilities": probs_repr}
        if probs_list:
            if task == "binary_classification" and len(probs_list) == 2:
                result["score"] = float(probs_list[1])
            else:
                result["score"] = float(max(probs_list))
        return result

    # Single-output classification graph (e.g., logits/probabilities or label-only)
    out0 = outputs[0]
    arr0 = np.asarray(out0)
    if np.issubdtype(arr0.dtype, np.floating):
        flat = [_to_python_scalar(v) for v in arr0.reshape(-1).tolist()]
        if len(flat) == 1:
            val = flat[0]
            threshold = 0.5 if 0.0 <= val <= 1.0 else 0.0
            idx = int(val >= threshold)
            class_names = spec.get("class_names")
            pred = class_names[idx] if class_names and idx < len(class_names) else idx
            out_dict: dict[str, Any] = {"prediction": pred}
            if 0.0 <= val <= 1.0:
                out_dict["score"] = float(val)
            else:
                out_dict["raw_logit"] = float(val)
            return out_dict
        idx = int(max(range(len(flat)), key=lambda i: flat[i]))
        class_names = spec.get("class_names")
        pred = class_names[idx] if class_names and idx < len(class_names) else idx
        return {"prediction": pred, "raw_scores": flat}

    label_list = arr0.reshape(-1).tolist()
    pred_raw = _to_python_scalar(label_list[0])
    class_names = spec.get("class_names")
    if class_names and isinstance(pred_raw, int) and 0 <= pred_raw < len(class_names):
        pred_raw = class_names[pred_raw]
    return {"prediction": pred_raw}


def evaluate_uploaded(
    spec: dict[str, Any],
    values: list[Any],
    session: Any | None = None,
) -> dict[str, Any]:
    if not isinstance(values, list) or len(values) != len(spec["feature_names"]):
        raise ValueError(
            f"features must contain exactly {len(spec['feature_names'])} values in the model's declared feature order"
        )
    cleaned = [_check_non_bool_finite(v) for v in values]

    if spec.get("format") == "modelguard.onnx.v1":
        return evaluate_onnx(spec, cleaned, session=session)

    scaled = [(v - m) / s for v, m, s in zip(cleaned, spec["feature_means"], spec["feature_scales"])]
    raw = spec["intercept"] + sum(w * x for w, x in zip(spec["coefficients"], scaled))
    if spec["task"] == "binary_classification":
        score = sigmoid(raw)
        return {"prediction": int(score >= 0.5), "score": score}
    return {"prediction": raw}


def model_summary(spec: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "format": spec["format"],
        "name": spec["name"],
        "task": spec["task"],
        "output_name": spec["output_name"],
        "feature_names": spec["feature_names"],
        "model_id": spec["model_id"],
        "input_defaults": spec.get("example_input", spec.get("feature_means", [0.0] * len(spec["feature_names"]))),
        "output_schema": spec.get("output_schema") or build_output_schema(spec),
    }
    if spec.get("format") == "modelguard.onnx.v1":
        summary["input_dtype"] = spec.get("input_dtype")
        summary["input_shape"] = spec.get("input_shape")
        summary["onnx_bytes_size"] = spec.get("onnx_bytes_size")
        if spec.get("class_names"):
            summary["class_names"] = spec["class_names"]
    return summary


def save_deployed_model(
    spec: dict[str, Any],
    instance_dir: Path,
    model_file: Path,
    onnx_file: Path,
    raw_onnx_bytes: bytes | None = None,
) -> None:
    instance_dir.mkdir(parents=True, exist_ok=True)
    to_store = dict(spec)
    if spec.get("format") == "modelguard.onnx.v1":
        if raw_onnx_bytes is None:
            b64 = spec.get("onnx_base64")
            if isinstance(b64, str):
                raw_onnx_bytes = base64.b64decode(b64)
            else:
                raise ValueError("Missing ONNX payload bytes for persistence")
        to_store.pop("onnx_base64", None)
        to_store["onnx_file"] = onnx_file.name
        tmp_onnx = onnx_file.with_suffix(".onnx.tmp")
        tmp_onnx.write_bytes(raw_onnx_bytes)
        os.replace(tmp_onnx, onnx_file)
    elif onnx_file.exists():
        onnx_file.unlink()

    tmp_json = model_file.with_suffix(".tmp")
    tmp_json.write_text(json.dumps(to_store, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_json, model_file)


def load_deployed_model(
    model_file: Path,
    onnx_file: Path,
    max_model_bytes: int = 5_000_000,
    max_features: int = 128,
) -> tuple[dict[str, Any], Any | None]:
    spec = json.loads(model_file.read_text(encoding="utf-8"))
    if spec.get("format") == "modelguard.onnx.v1":
        if not onnx_file.exists():
            raise ValueError("Persisted ONNX binary artifact is missing")
        raw_bytes = onnx_file.read_bytes()
        return validate_onnx_model(
            spec,
            max_model_bytes=max_model_bytes,
            max_features=max_features,
            raw_bytes_override=raw_bytes,
        )
    return validate_linear_model(spec, max_features=max_features), None


def delete_deployed_model(model_file: Path, onnx_file: Path) -> None:
    if model_file.exists():
        model_file.unlink()
    if onnx_file.exists():
        onnx_file.unlink()


def _compare_numeric(actual: float, expected: float, rtol: float, atol: float) -> tuple[bool, float]:
    diff = abs(actual - expected)
    limit = atol + rtol * abs(expected)
    return diff <= limit, diff


def run_parity_check(
    spec: dict[str, Any],
    rows: list[dict[str, Any]],
    predict_fn: Callable[[list[Any]], dict[str, Any]],
    rtol: float = 1e-5,
    atol: float = 1e-5,
) -> dict[str, Any]:
    if not isinstance(rows, list) or not rows or len(rows) > 200:
        raise ValueError("rows must be a non-empty list of 1 to 200 parity test cases")
    if isinstance(rtol, bool) or not isinstance(rtol, (int, float)) or not math.isfinite(rtol) or rtol < 0:
        raise ValueError("rtol must be a non-negative finite number")
    if isinstance(atol, bool) or not isinstance(atol, (int, float)) or not math.isfinite(atol) or atol < 0:
        raise ValueError("atol must be a non-negative finite number")

    started = time.perf_counter()
    passed_rows = 0
    numeric_diffs: list[float] = []
    details: list[dict[str, Any]] = []

    for idx, row in enumerate(rows):
        if not isinstance(row, dict) or "features" not in row or "expected_prediction" not in row:
            raise ValueError(f"Row {idx} must include 'features' and 'expected_prediction'")
        actual_out = predict_fn(row["features"])
        actual_pred = actual_out.get("prediction", actual_out.get("label"))
        expected_pred = row["expected_prediction"]

        row_ok = True
        reasons: list[str] = []
        row_diff: float | None = None

        if isinstance(expected_pred, (int, float)) and not isinstance(expected_pred, bool) and spec["task"] == "regression":
            if not isinstance(actual_pred, (int, float)) or isinstance(actual_pred, bool):
                row_ok = False
                reasons.append("non-numeric prediction returned for regression")
            else:
                ok_num, row_diff = _compare_numeric(float(actual_pred), float(expected_pred), float(rtol), float(atol))
                numeric_diffs.append(row_diff)
                if not ok_num:
                    row_ok = False
                    reasons.append(f"abs diff {row_diff:.6g} exceeds tolerance")
        elif isinstance(expected_pred, list) and isinstance(actual_pred, list):
            if len(expected_pred) != len(actual_pred):
                row_ok = False
                reasons.append("prediction vector length mismatch")
            else:
                max_vec_diff = 0.0
                for a, e in zip(actual_pred, expected_pred):
                    ok_v, d_v = _compare_numeric(float(a), float(e), float(rtol), float(atol))
                    max_vec_diff = max(max_vec_diff, d_v)
                    if not ok_v:
                        row_ok = False
                row_diff = max_vec_diff
                numeric_diffs.append(max_vec_diff)
                if not row_ok:
                    reasons.append(f"vector diff {max_vec_diff:.6g} exceeds tolerance")
        else:
            if actual_pred != expected_pred:
                row_ok = False
                reasons.append(f"expected label {expected_pred!r}, got {actual_pred!r}")

        if "expected_score" in row and row["expected_score"] is not None:
            exp_score = _check_non_bool_finite(row["expected_score"])
            act_score = actual_out.get("score")
            if act_score is None:
                row_ok = False
                reasons.append("expected_score provided but active model did not return score")
            else:
                ok_s, d_s = _compare_numeric(float(act_score), exp_score, float(rtol), float(atol))
                numeric_diffs.append(d_s)
                row_diff = d_s if row_diff is None else max(row_diff, d_s)
                if not ok_s:
                    row_ok = False
                    reasons.append(f"score diff {d_s:.6g} exceeds tolerance")

        if row_ok:
            passed_rows += 1

        if len(details) < 50 or not row_ok:
            entry = {
                "row_index": idx,
                "expected_prediction": expected_pred,
                "actual_prediction": actual_pred,
                "abs_diff": round(row_diff, 10) if row_diff is not None else None,
                "passed": row_ok,
            }
            if "expected_score" in row and row["expected_score"] is not None:
                entry["expected_score"] = row["expected_score"]
                entry["actual_score"] = actual_out.get("score")
            if reasons:
                entry["reason"] = "; ".join(reasons)
            if len(details) < 50:
                details.append(entry)

    latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
    total = len(rows)
    return {
        "parity_run_id": str(uuid.uuid4())[:8],
        "model_id": spec["model_id"],
        "model_name": spec["name"],
        "format": spec["format"],
        "task": spec["task"],
        "total_rows": total,
        "passed_rows": passed_rows,
        "failed_rows": total - passed_rows,
        "pass_rate": round((passed_rows / total) * 100.0, 2),
        "max_abs_diff": round(max(numeric_diffs), 10) if numeric_diffs else 0.0,
        "mean_abs_diff": round(sum(numeric_diffs) / len(numeric_diffs), 10) if numeric_diffs else 0.0,
        "rtol": float(rtol),
        "atol": float(atol),
        "latency_ms": latency_ms,
        "all_passed": passed_rows == total,
        "rows": details,
    }

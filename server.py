"""Local-only ModelGuard lab: protected pass-through model API + isolated extraction research bench."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from modelguard_models import (
    ONNX_AVAILABLE,
    ONNX_VERSION,
    ORT_VERSION,
    delete_deployed_model,
    evaluate_uploaded,
    load_deployed_model,
    model_summary,
    run_parity_check,
    save_deployed_model,
    validate_model as _validate_model_with_session,
    validate_onnx_model,
)
from modelguard_monitor import FEATURES, ProtectedTrafficMonitor, ResearchSandbox, prob

ROOT = Path(__file__).resolve().parent
INSTANCE_DIR = ROOT / "instance"
MODEL_FILE = INSTANCE_DIR / "deployed_model.json"
ONNX_FILE = INSTANCE_DIR / "deployed_model.onnx"


def _parse_int_env(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer between {low} and {high}") from exc
    if not (low <= value <= high):
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be a boolean (true/false/1/0)")


MODEL_MAX_BYTES = _parse_int_env("MODELGUARD_MAX_MODEL_BYTES", 5_000_000, 10_000, 20_000_000)
LINEAR_MAX_BYTES = min(1_000_000, MODEL_MAX_BYTES)
MAX_FEATURES = _parse_int_env("MODELGUARD_MAX_FEATURES", 128, 1, 1024)
protected_rpm = _parse_int_env("MODELGUARD_RPM", 120, 1, 6000)
LOG_FEATURES = _parse_bool_env("MODELGUARD_LOG_FEATURES", False)
API_KEY = os.environ.get("MODELGUARD_API_KEY", "")


def validate_model(spec: object) -> dict:
    """Validate a supported model spec and return its canonical dictionary."""
    clean, _ = _validate_model_with_session(
        spec,
        max_model_bytes=MODEL_MAX_BYTES,
        max_features=MAX_FEATURES,
    )
    return clean


sandbox = ResearchSandbox()
teacher = sandbox.teacher
holdout = sandbox.holdout
train = sandbox.train
teacher_acc = sandbox.teacher_acc
state = sandbox.state
state["policy"]["block_flagged"] = False
traffic_monitor = ProtectedTrafficMonitor()

default_model = {
    "format": "modelguard.local.teacher.v1",
    "name": "Synthetic student-outcome · Logistic Regression",
    "task": "binary_classification",
    "output_name": "prediction",
    "feature_names": FEATURES,
    "coefficients": teacher[1:],
    "intercept": teacher[0],
    "feature_means": [0.0] * len(FEATURES),
    "feature_scales": [1.0] * len(FEATURES),
    "example_input": [0.5] * len(FEATURES),
    "model_id": "local-teacher",
    "output_schema": {
        "task": "binary_classification",
        "primary_field": "label",
        "fields": ["label", "confidence (policy-controlled)"],
        "classes": ["May need support", "Likely to perform well"],
        "has_confidence": True,
    },
}

active_model = default_model
active_session = None
startup_warning: str | None = None
if MODEL_FILE.exists():
    try:
        active_model, active_session = load_deployed_model(
            MODEL_FILE,
            ONNX_FILE,
            max_model_bytes=MODEL_MAX_BYTES,
            max_features=MAX_FEATURES,
        )
    except Exception as exc:
        active_model = default_model
        active_session = None
        startup_warning = f"Persisted model could not be reloaded ({exc}); reverted to demo teacher."

state_lock = threading.Lock()
protected_stats = {"requests": 0, "blocked": 0, "alerts": 0, "unauthorized": 0, "validation_errors": 0, "last_request": None}
protected_windows: dict[str, dict[str, float | int]] = {}
audit_log: list[dict] = []
MAX_AUDIT_EVENTS = 50


def reset() -> None:
    with state_lock:
        sandbox.reset()


def run_attack(strategy: str, budget: int, subtype: str = "logistic regression") -> dict:
    with state_lock:
        return sandbox.run_attack(strategy, budget, subtype)


def _client_ref(client: str) -> str:
    return hashlib.sha256(client.encode("utf-8")).hexdigest()[:10]


def _record_audit(
    request_id: str,
    client: str,
    status_code: int,
    policy_action: str,
    latency_ms: float | None = None,
    model_id: str | None = None,
    features: list | None = None,
    detail: str | None = None,
) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "request_id": request_id,
        "client_ref": _client_ref(client),
        "model_id": model_id or active_model["model_id"],
        "status_code": status_code,
        "policy_action": policy_action,
        "latency_ms": latency_ms,
    }
    if detail:
        entry["detail"] = detail[:180]
    if LOG_FEATURES and features is not None:
        entry["features"] = features
    audit_log.insert(0, entry)
    del audit_log[MAX_AUDIT_EVENTS:]


def rate_check(client: str) -> tuple[bool, int, int]:
    now = time.monotonic()
    with state_lock:
        entry = protected_windows.get(client)
        if not entry or now - float(entry["started"]) >= 60.0:
            entry = {"started": now, "count": 0}
            protected_windows[client] = entry
        reset_after = max(1, int(math_ceil(60.0 - (now - float(entry["started"])))))
        if state["policy"]["rate_limit"] and int(entry["count"]) >= protected_rpm:
            protected_stats["blocked"] += 1
            return False, 0, reset_after
        entry["count"] = int(entry["count"]) + 1
        protected_stats["requests"] += 1
        remaining = max(0, protected_rpm - int(entry["count"])) if state["policy"]["rate_limit"] else protected_rpm
        if len(protected_windows) > 2048:
            for key, value in list(protected_windows.items()):
                if now - float(value["started"]) >= 60.0:
                    protected_windows.pop(key, None)
        return True, remaining, reset_after


def math_ceil(val: float) -> int:
    i = int(val)
    return i + 1 if val > i else i


def _infer_with_active(x: object, model: dict, session: object) -> dict:
    if model is default_model:
        if (
            not isinstance(x, list)
            or len(x) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1 for v in x)
        ):
            raise ValueError("features must be four numeric values between 0 and 1")
        p = prob(teacher, [float(v) for v in x])
        out: dict = {
            "label": "Likely to perform well" if p >= 0.5 else "May need support",
            "model": "student-outcome-logistic-regression",
        }
        if state["policy"]["confidence"]:
            out["confidence"] = round(p if p >= 0.5 else 1.0 - p, 4)
        return out
    prediction = evaluate_uploaded(model, x, session=session)
    return {
        **prediction,
        "model": model["name"],
        "model_id": model["model_id"],
        "output_name": model["output_name"],
    }


def _mime_for(path: Path) -> str:
    return {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".md": "text/markdown; charset=utf-8",
    }.get(path.suffix.lower(), "application/octet-stream")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, code: int, obj: object, mime: str = "application/json", extra_headers: dict[str, str] | None = None) -> None:
        b = obj if isinstance(obj, bytes) else (json.dumps(obj).encode() if mime == "application/json" else str(obj).encode())
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def _is_authorized(self) -> bool:
        if not API_KEY:
            return True
        supplied = self.headers.get("Authorization", "")
        token = supplied[7:] if supplied.startswith("Bearer ") else ""
        return bool(token) and hmac.compare_digest(token, API_KEY)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/state":
            with state_lock:
                payload = {
                    **state,
                    "teacher_accuracy": round(teacher_acc * 100, 1),
                    "feature_names": FEATURES,
                    "trained_on": len(train),
                    "holdout_size": len(holdout),
                    "api": "local-only",
                }
            self.send(200, payload)
            return

        if path == "/api/model":
            with state_lock:
                payload = {
                    "model": model_summary(active_model),
                    "is_uploaded": active_model is not default_model,
                    "onnx_available": ONNX_AVAILABLE,
                    "onnx_version": ONNX_VERSION,
                    "onnxruntime_version": ORT_VERSION,
                    "max_model_bytes": MODEL_MAX_BYTES,
                    "max_features": MAX_FEATURES,
                    "persistence": {
                        "persisted": MODEL_FILE.exists(),
                        "startup_warning": startup_warning,
                    },
                    "protection": {
                        "rate_limit_enabled": state["policy"]["rate_limit"],
                        "pattern_detect_enabled": state["policy"]["pattern_detect"],
                        "block_flagged": state["policy"].get("block_flagged", False),
                        "requests_per_minute": protected_rpm,
                        "pass_through": True,
                        "auth_required": bool(API_KEY),
                        "log_features": LOG_FEATURES,
                        "stats": dict(protected_stats),
                    },
                }
            self.send(200, payload)
            return

        if path == "/api/audit":
            if not self._is_authorized():
                self.send(401, {"error": "valid ModelGuard bearer key required"})
                return
            with state_lock:
                events = list(audit_log)
            self.send(200, {"events": events, "log_features": LOG_FEATURES})
            return

        if path == "/api/health":
            self.send(
                200,
                {
                    "ok": True,
                    "scope": "local-owned-model",
                    "onnx_available": ONNX_AVAILABLE,
                    "onnxruntime_version": ORT_VERSION,
                },
            )
            return

        target = (ROOT / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
        if ROOT not in target.parents and target != ROOT:
            self.send(403, {"error": "forbidden"})
            return
        if not target.exists() or not target.is_file():
            self.send(404, {"error": "not found"})
            return
        self.send(200, target.read_bytes(), _mime_for(target))

    def do_POST(self) -> None:
        global active_model, active_session
        path = urlparse(self.path).path
        client = self.client_address[0] if self.client_address else "local-client"

        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self.send(400, {"error": "invalid Content-Length header"})
            return
        if length < 0:
            self.send(400, {"error": "invalid Content-Length header"})
            return
        if length > MODEL_MAX_BYTES:
            self.send(413, {"error": f"Request payload exceeds the {MODEL_MAX_BYTES:,} byte limit"})
            return

        raw_body = self.rfile.read(length) if length else b""
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()

        if path in ("/api/model/upload", "/api/model/reset", "/api/predict", "/api/parity"):
            if not self._is_authorized():
                with state_lock:
                    protected_stats["unauthorized"] += 1
                    _record_audit(str(uuid.uuid4())[:12], client, 401, "unauthorized", detail="missing or invalid bearer key")
                self.send(401, {"error": "valid ModelGuard bearer key required"})
                return

        if path == "/api/model/upload" and content_type == "application/octet-stream":
            try:
                raw_names = self.headers.get("X-Feature-Names", "").strip()
                feature_names = [n.strip() for n in raw_names.split(",") if n.strip()] if raw_names else None
                spec_in = {
                    "format": "modelguard.onnx.v1",
                    "name": self.headers.get("X-Model-Name", "Uploaded ONNX model"),
                    "task": self.headers.get("X-Model-Task", "regression"),
                    "output_name": self.headers.get("X-Output-Name", "prediction"),
                    "feature_names": feature_names,
                }
                uploaded, session = validate_onnx_model(
                    spec_in,
                    max_model_bytes=MODEL_MAX_BYTES,
                    max_features=MAX_FEATURES,
                    raw_bytes_override=raw_body,
                )
                with state_lock:
                    save_deployed_model(uploaded, INSTANCE_DIR, MODEL_FILE, ONNX_FILE, raw_onnx_bytes=raw_body)
                    active_model = uploaded
                    active_session = session
                    traffic_monitor.reset()
                    _record_audit(str(uuid.uuid4())[:12], client, 200, "model_uploaded", model_id=uploaded["model_id"])
                self.send(200, {"ok": True, "model": model_summary(uploaded), "is_uploaded": True})
            except (ValueError, OSError) as exc:
                self.send(422, {"error": str(exc)})
            return

        try:
            data = json.loads(raw_body or b"{}")
        except Exception:
            self.send(400, {"error": "invalid JSON"})
            return

        if path == "/api/model/reset":
            try:
                with state_lock:
                    delete_deployed_model(MODEL_FILE, ONNX_FILE)
                    active_model = default_model
                    active_session = None
                    traffic_monitor.reset()
                    _record_audit(str(uuid.uuid4())[:12], client, 200, "model_restored", model_id=default_model["model_id"])
                self.send(200, {"ok": True, "model": model_summary(default_model)})
            except OSError as exc:
                self.send(500, {"error": str(exc)})
            return

        if path == "/api/model/upload":
            if isinstance(data, dict) and data.get("format") == "modelguard.linear.v1" and length > LINEAR_MAX_BYTES:
                self.send(413, {"error": f"Linear JSON model exceeds the {LINEAR_MAX_BYTES:,} byte limit"})
                return
            try:
                uploaded, session = _validate_model_with_session(
                    data,
                    max_model_bytes=MODEL_MAX_BYTES,
                    max_features=MAX_FEATURES,
                )
                with state_lock:
                    raw_onnx_arg = (
                        base64.b64decode(data["onnx_base64"].strip())
                        if uploaded.get("format") == "modelguard.onnx.v1" and isinstance(data, dict)
                        else None
                    )
                    save_deployed_model(uploaded, INSTANCE_DIR, MODEL_FILE, ONNX_FILE, raw_onnx_bytes=raw_onnx_arg)
                    active_model = uploaded
                    active_session = session
                    traffic_monitor.reset()
                    _record_audit(str(uuid.uuid4())[:12], client, 200, "model_uploaded", model_id=uploaded["model_id"])
                self.send(200, {"ok": True, "model": model_summary(uploaded), "is_uploaded": True})
            except (ValueError, OSError) as exc:
                self.send(422, {"error": str(exc)})
            return

        if path == "/api/run":
            out = run_attack(
                data.get("strategy", "random"),
                data.get("budget", 500),
                data.get("substitute", "logistic regression"),
            )
            self.send(429 if "error" in out else 200, out)
            return

        if path == "/api/policy":
            with state_lock:
                for k in ("rate_limit", "pattern_detect", "confidence", "block_flagged"):
                    if k in data:
                        state["policy"][k] = bool(data[k])
                policy_copy = dict(state["policy"])
            self.send(200, {"policy": policy_copy})
            return

        if path == "/api/reset":
            reset()
            self.send(200, {"ok": True})
            return

        if path == "/api/parity":
            request_id = str(uuid.uuid4())[:12]
            rows = data.get("rows")
            rtol = data.get("rtol", 1e-5)
            atol = data.get("atol", 1e-5)
            try:
                with state_lock:
                    model_ref = active_model
                    session_ref = active_session
                report = run_parity_check(
                    model_ref,
                    rows,
                    lambda feats: _infer_with_active(feats, model_ref, session_ref),
                    rtol=rtol,
                    atol=atol,
                )
                with state_lock:
                    _record_audit(
                        request_id,
                        client,
                        200,
                        "parity_checked",
                        latency_ms=report["latency_ms"],
                        model_id=model_ref["model_id"],
                        detail=f"passed {report['passed_rows']}/{report['total_rows']}",
                    )
                self.send(200, report)
            except ValueError as exc:
                self.send(422, {"error": str(exc), "request_id": request_id})
            return

        if path == "/api/predict":
            request_id = str(uuid.uuid4())[:12]
            allowed, remaining, reset_after = rate_check(client)
            rate_headers = {
                "X-RateLimit-Limit": str(protected_rpm),
                "X-RateLimit-Remaining": str(remaining),
            }
            if not allowed:
                rate_headers["Retry-After"] = str(reset_after)
                with state_lock:
                    _record_audit(request_id, client, 429, "throttled", detail="rate limit exceeded")
                self.send(
                    429,
                    {
                        "error": "Protected model API rate limit reached. The model output has not been altered.",
                        "request_id": request_id,
                        "policy_action": "throttled",
                        "retry_after_seconds": reset_after,
                    },
                    extra_headers=rate_headers,
                )
                return

            started = time.perf_counter()
            x = data.get("features")
            try:
                with state_lock:
                    model_ref = active_model
                    session_ref = active_session
                out = _infer_with_active(x, model_ref, session_ref)
            except ValueError as exc:
                with state_lock:
                    protected_stats["validation_errors"] += 1
                    _record_audit(request_id, client, 422, "validation_rejected", model_id=model_ref["model_id"], detail=str(exc))
                self.send(422, {"error": str(exc), "request_id": request_id, "policy_action": "validation_rejected"}, extra_headers=rate_headers)
                return

            mon_result = {"alert": False}
            with state_lock:
                if state["policy"]["pattern_detect"] and isinstance(x, list):
                    rpm_ratio = (protected_rpm - remaining) / max(1, protected_rpm)
                    mon_result = traffic_monitor.observe(client, [float(v) for v in x], rpm_ratio=rpm_ratio)
                    if mon_result["alert"]:
                        protected_stats["alerts"] += 1
                        if state["policy"].get("block_flagged"):
                            protected_stats["blocked"] += 1
                            _record_audit(
                                request_id,
                                client,
                                429,
                                "blocked_by_pattern_monitor",
                                model_id=model_ref["model_id"],
                                detail=mon_result.get("reason"),
                            )
                            block_headers = {**rate_headers, "Retry-After": str(reset_after)}
                            self.send(
                                429,
                                {
                                    "error": f"Blocked by query-pattern protection ({mon_result['reason']}). Output not returned.",
                                    "request_id": request_id,
                                    "policy_action": "blocked_by_pattern_monitor",
                                    "monitor_score": mon_result["score"],
                                    "retry_after_seconds": reset_after,
                                },
                                extra_headers=block_headers,
                            )
                            return

            action_label = "pass_through_flagged" if mon_result["alert"] else "pass_through"
            latency = round((time.perf_counter() - started) * 1000.0, 3)
            with state_lock:
                protected_stats["last_request"] = {
                    "request_id": request_id,
                    "latency_ms": latency,
                    "policy_action": action_label,
                    "model_id": model_ref["model_id"],
                }
                _record_audit(
                    request_id,
                    client,
                    200,
                    action_label,
                    latency_ms=latency,
                    model_id=model_ref["model_id"],
                    features=x if isinstance(x, list) else None,
                    detail=mon_result.get("reason") if mon_result["alert"] else None,
                )
            out.update({"request_id": request_id, "policy_action": action_label, "latency_ms": latency})
            if mon_result["alert"]:
                out["monitor_alert"] = {"score": mon_result["score"], "reason": mon_result["reason"]}
            self.send(200, out, extra_headers=rate_headers)
            return

        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    host = os.environ.get("MODELGUARD_HOST") or os.environ.get("MODELguard_HOST") or "127.0.0.1"
    port = _parse_int_env("PORT", 8000, 1, 65535)
    print(
        f"ModelGuard local lab ready on http://{host}:{port}; synthetic logistic model trained. "
        f"ONNX Runtime: {'available' if ONNX_AVAILABLE else 'unavailable'}. Health: /api/health",
        flush=True,
    )
    ThreadingHTTPServer((host, port), Handler).serve_forever()

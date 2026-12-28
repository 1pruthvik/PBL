"""Local-only ModelGuard lab: protected pass-through model API + isolated extraction research bench."""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import ipaddress
import json
import math
import os
import secrets
import threading
import time
import uuid
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, urlsplit

from modelguard_accounts import AccountStore
from modelguard_detector import Config as GuardConfig, ModelGuardMonitor, MonitorAdapter
from modelguard_guard_store import GuardReviewStore
from modelguard_student_data import DEFAULT_DATASET, StudentResearchSandbox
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
from modelguard_monitor import FEATURES, fit, prob
from modelguard_model_registry import MODEL_REGISTRY
from modelguard_output_defense import OrderedProbabilityQuantizer, ProbabilityVectorError
from modelguard_text_monitor import TextTrafficMonitor
from modelguard_text_adapter import TextOnnxClassifierAdapter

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


def _parse_float_env(name: str, default: float, low: float, high: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number between {low} and {high}") from exc
    if not math.isfinite(value) or not (low <= value <= high):
        raise ValueError(f"{name} must be finite and between {low} and {high}")
    return value


IS_PRODUCTION = (
    os.environ.get("MODELGUARD_ENV", "").strip().lower() == "production"
    or _parse_bool_env("MODELGUARD_PRODUCTION", False)
)
TRUST_PROXY = _parse_bool_env("MODELGUARD_TRUST_PROXY", False)
TRUSTED_PROXY_NETWORKS = tuple(
    ipaddress.ip_network(value.strip(), strict=False)
    for value in os.environ.get("MODELGUARD_TRUSTED_PROXIES", "").split(",")
    if value.strip()
)
MODEL_MAX_BYTES = _parse_int_env("MODELGUARD_MAX_MODEL_BYTES", 5_000_000, 10_000, 20_000_000)
LINEAR_MAX_BYTES = min(1_000_000, MODEL_MAX_BYTES)
MAX_FEATURES = _parse_int_env("MODELGUARD_MAX_FEATURES", 128, 1, 1024)
protected_rpm = _parse_int_env("MODELGUARD_RPM", 120, 1, 6000)
LOG_FEATURES = _parse_bool_env("MODELGUARD_LOG_FEATURES", False)
API_KEY = os.environ.get("MODELGUARD_API_KEY", "")
ACCOUNT_ADMIN_KEY = os.environ.get("MODELGUARD_ADMIN_KEY", "")
ACCOUNT_DAILY_QUERY_LIMIT = _parse_int_env("MODELGUARD_ACCOUNT_DAILY_QUERIES", 40, 1, 10000)
ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT = _parse_int_env("MODELGUARD_ORIGIN_DAILY_QUERIES", max(200, ACCOUNT_DAILY_QUERY_LIMIT), ACCOUNT_DAILY_QUERY_LIMIT, 1_000_000)
ACCOUNT_MODEL_DAILY_QUERY_LIMIT = _parse_int_env("MODELGUARD_MODEL_DAILY_QUERIES", 10000, 1, 10_000_000)
ACCOUNT_MINUTE_QUERY_LIMIT = _parse_int_env("MODELGUARD_ACCOUNT_MINUTE_QUERIES", 12, 1, 600)
ACCOUNT_COOKIE_SECURE = _parse_bool_env("MODELGUARD_COOKIE_SECURE", IS_PRODUCTION)
DB_PATH_RAW = os.environ.get("MODELGUARD_DB_PATH", "").strip()
ACCOUNT_DB_PATH = Path(DB_PATH_RAW).expanduser() if DB_PATH_RAW else (INSTANCE_DIR / "accounts.sqlite3")
_default_model_store = r"D:\modelguard-models" if os.name == "nt" else "/var/data/modelguard-models"
MODEL_STORE_PATH = Path(os.environ.get("MODELGUARD_MODEL_STORE", "").strip() or _default_model_store).expanduser()
if IS_PRODUCTION:
    if not ACCOUNT_COOKIE_SECURE:
        raise ValueError("MODELGUARD_COOKIE_SECURE must be true in production (MODELGUARD_ENV=production)")
    if not API_KEY:
        raise ValueError("MODELGUARD_API_KEY must be set in production (MODELGUARD_ENV=production)")
    if not ACCOUNT_ADMIN_KEY:
        raise ValueError("MODELGUARD_ADMIN_KEY must be set in production (MODELGUARD_ENV=production)")
    if LOG_FEATURES:
        raise ValueError("MODELGUARD_LOG_FEATURES must be false in production")
GUARD_KEY_RAW = os.environ.get("MODELGUARD_GUARD_KEY", "").strip()
if IS_PRODUCTION and len(GUARD_KEY_RAW.encode("utf-8")) < 32:
    raise ValueError("MODELGUARD_GUARD_KEY must be set to a separate secret of at least 32 bytes in production")
GUARD_KEY = GUARD_KEY_RAW.encode("utf-8") if len(GUARD_KEY_RAW.encode("utf-8")) >= 32 else secrets.token_bytes(32)
GUARD_DB_RAW = os.environ.get("MODELGUARD_GUARD_DB", "").strip()
GUARD_DB_PATH = GUARD_DB_RAW or ":memory:"
GUARD_ORIGIN_DISTINCT_LIMIT = _parse_int_env("MODELGUARD_GUARD_ORIGIN_MAX_DISTINCT", 2000, 501, 100000)
GUARD_HOLD_SECONDS = _parse_int_env("MODELGUARD_GUARD_HOLD_SECONDS", 900, 60, 86400)
GUARD_BENIGN_FILE = os.environ.get("MODELGUARD_BENIGN_FILE", "").strip()
STUDENT_DATA_FILE = os.environ.get("MODELGUARD_STUDENT_DATA", "").strip() or str(DEFAULT_DATASET)
RISK_WARN_SCORE = _parse_float_env("MODELGUARD_RISK_WARN_SCORE", 0.35, 0.0, 2.0)
RISK_THROTTLE_SCORE = _parse_float_env("MODELGUARD_RISK_THROTTLE_SCORE", 0.50, 0.0, 2.0)
RISK_REVIEW_SCORE = _parse_float_env("MODELGUARD_RISK_REVIEW_SCORE", 0.65, 0.0, 2.0)
RISK_THROTTLE_MINUTE_LIMIT = _parse_int_env("MODELGUARD_RISK_THROTTLE_MINUTE_LIMIT", 4, 1, 600)
TEXT_WARN_SCORE = _parse_float_env("MODELGUARD_TEXT_WARN_SCORE", 0.32, 0.0, 2.0)
TEXT_THROTTLE_SCORE = _parse_float_env("MODELGUARD_TEXT_THROTTLE_SCORE", 0.351, 0.0, 2.0)
TEXT_REVIEW_SCORE = _parse_float_env("MODELGUARD_TEXT_REVIEW_SCORE", 0.431, 0.0, 2.0)
TEXT_CROSS_ACCOUNT = _parse_bool_env("MODELGUARD_TEXT_CROSS_ACCOUNT", False)
SERVER_PORT = _parse_int_env("PORT", 8000, 1, 65535)
GATEWAY_MAX_REQUEST_BYTES = _parse_int_env("MODELGUARD_MAX_REQUEST_BYTES", 5_000_000, 10_000, 20_000_000)
GATEWAY_MAX_RESPONSE_BYTES = _parse_int_env("MODELGUARD_MAX_RESPONSE_BYTES", 20_000_000, 10_000, 50_000_000)
UPSTREAM_RAW = os.environ.get("MODELGUARD_UPSTREAM_URL", "").strip()
UPSTREAM_IS_MOCK = not bool(UPSTREAM_RAW)
UPSTREAM_URL = UPSTREAM_RAW or f"http://127.0.0.1:{SERVER_PORT}/api/mock-upstream"
UPSTREAM_PARTS = urlsplit(UPSTREAM_URL)
if UPSTREAM_PARTS.scheme not in ("http", "https") or not UPSTREAM_PARTS.hostname or UPSTREAM_PARTS.username or UPSTREAM_PARTS.password or UPSTREAM_PARTS.fragment:
    raise ValueError("MODELGUARD_UPSTREAM_URL must be an HTTP(S) URL without credentials or fragment")
try:
    _ = UPSTREAM_PARTS.port
except ValueError as exc:
    raise ValueError("MODELGUARD_UPSTREAM_URL has an invalid port") from exc
ALLOWED_UPSTREAM_HOSTS = {
    host.strip().lower()
    for host in os.environ.get("MODELGUARD_UPSTREAM_HOSTS", "127.0.0.1,localhost,::1").split(",")
    if host.strip()
}
if UPSTREAM_PARTS.hostname.lower() not in ALLOWED_UPSTREAM_HOSTS:
    raise ValueError("Configured upstream host is not in MODELGUARD_UPSTREAM_HOSTS; explicitly allow only owner-authorized hosts")
try:
    UPSTREAM_IS_LOOPBACK = ipaddress.ip_address(UPSTREAM_PARTS.hostname).is_loopback
except ValueError:
    UPSTREAM_IS_LOOPBACK = UPSTREAM_PARTS.hostname.lower() == "localhost"
if UPSTREAM_PARTS.scheme == "http" and not UPSTREAM_IS_LOOPBACK:
    raise ValueError("Non-loopback upstream APIs must use HTTPS")
UPSTREAM_TIMEOUT = float(os.environ.get("MODELGUARD_UPSTREAM_TIMEOUT", "10"))
if not 1 <= UPSTREAM_TIMEOUT <= 120:
    raise ValueError("MODELGUARD_UPSTREAM_TIMEOUT must be from 1 to 120 seconds")
UPSTREAM_TOKEN = os.environ.get("MODELGUARD_UPSTREAM_TOKEN", "")
MOCK_UPSTREAM_SECRET = secrets.token_urlsafe(32)
GATEWAY_PROBABILITY_FIELD = os.environ.get("MODELGUARD_PROBABILITY_FIELD", "").strip()
try:
    GATEWAY_QUANTIZATION_EPSILON = float(os.environ.get("MODELGUARD_QUANTIZATION_EPSILON", "0.05"))
except ValueError as exc:
    raise ValueError("MODELGUARD_QUANTIZATION_EPSILON must be a number from 0 to 2") from exc
if not 0 <= GATEWAY_QUANTIZATION_EPSILON <= 2 or not math.isfinite(GATEWAY_QUANTIZATION_EPSILON):
    raise ValueError("MODELGUARD_QUANTIZATION_EPSILON must be finite and from 0 to 2")
GATEWAY_QUANTIZER_MAX_CENTROIDS = _parse_int_env("MODELGUARD_QUANTIZER_MAX_CENTROIDS", 2048, 1, 100_000)
gateway_quantizer = OrderedProbabilityQuantizer(GATEWAY_QUANTIZATION_EPSILON, GATEWAY_QUANTIZER_MAX_CENTROIDS)
GATEWAY_CALIBRATION_SEED_COUNT = 0
_calibration_path_raw = os.environ.get("MODELGUARD_CALIBRATION_FILE", "").strip()
if _calibration_path_raw:
    if not GATEWAY_PROBABILITY_FIELD:
        raise ValueError("MODELGUARD_CALIBRATION_FILE requires MODELGUARD_PROBABILITY_FIELD")
    _calibration_path = Path(_calibration_path_raw).expanduser()
    if not _calibration_path.is_file() or _calibration_path.stat().st_size > 20_000_000:
        raise ValueError("MODELGUARD_CALIBRATION_FILE must be a readable JSON file no larger than 20 MB")
    try:
        _calibration_vectors = json.loads(_calibration_path.read_bytes())
    except (OSError, ValueError) as exc:
        raise ValueError("MODELGUARD_CALIBRATION_FILE must contain valid JSON") from exc
    if not isinstance(_calibration_vectors, list) or len(_calibration_vectors) > 100_000:
        raise ValueError("MODELGUARD_CALIBRATION_FILE must be a JSON array of at most 100000 probability vectors")
    try:
        GATEWAY_CALIBRATION_SEED_COUNT = gateway_quantizer.seed(_calibration_vectors)
    except ValueError as exc:
        raise ValueError(f"Invalid gateway calibration vectors: {exc}") from exc


def validate_model(spec: object) -> dict:
    """Validate a supported model spec and return its canonical dictionary."""
    clean, _ = _validate_model_with_session(
        spec,
        max_model_bytes=MODEL_MAX_BYTES,
        max_features=MAX_FEATURES,
    )
    return clean


if GUARD_DB_PATH != ":memory:":
    Path(GUARD_DB_PATH).expanduser().parent.mkdir(parents=True, exist_ok=True)
sandbox = StudentResearchSandbox(STUDENT_DATA_FILE, key=GUARD_KEY, db_path=GUARD_DB_PATH)
teacher = sandbox.teacher
holdout = sandbox.holdout
train = sandbox.train
teacher_acc = sandbox.teacher_acc
state = sandbox.state
state["policy"]["block_flagged"] = bool(GUARD_BENIGN_FILE or IS_PRODUCTION)
traffic_monitor = None

default_model = {
    "format": "modelguard.local.teacher.v1",
    "name": "UCI Student Performance · Logistic Regression (G3 pass label)",
    "task": "binary_classification",
    "output_name": "prediction",
    "feature_names": FEATURES,
    "coefficients": teacher[1:],
    "intercept": teacher[0],
    "feature_means": [0.0] * len(FEATURES),
    "feature_scales": [1.0] * len(FEATURES),
    "example_input": [0.5] * len(FEATURES),
    "model_id": sandbox.model_id,
    "output_schema": {
        "task": "binary_classification",
        "primary_field": "label",
        "fields": ["label", "confidence (policy-controlled)"],
        "classes": ["At risk of not passing", "Likely to pass (G3 >= 10)"],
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

ACCOUNT_STORE = AccountStore(
    ACCOUNT_DB_PATH,
    daily_limit=ACCOUNT_DAILY_QUERY_LIMIT,
    minute_limit=ACCOUNT_MINUTE_QUERY_LIMIT,
)
TEXT_MODEL_ID = "distilbert-sst2-sentiment"
TEXT_ADAPTERS: dict[str, TextOnnxClassifierAdapter] = {
    mid: TextOnnxClassifierAdapter.from_spec(MODEL_STORE_PATH, spec)
    for mid, spec in MODEL_REGISTRY.items()
}
TEXT_ADAPTER = TEXT_ADAPTERS[TEXT_MODEL_ID]
TEXT_QUANTIZER = (
    OrderedProbabilityQuantizer(GATEWAY_QUANTIZATION_EPSILON, GATEWAY_QUANTIZER_MAX_CENTROIDS)
    if GATEWAY_PROBABILITY_FIELD
    else None
)
try:
    _existing_model_ids = {m["id"] for m in ACCOUNT_STORE.list_models(include_disabled=True)}
    for _mid, _spec in MODEL_REGISTRY.items():
        if TEXT_ADAPTERS[_mid].is_available and _mid not in _existing_model_ids:
            ACCOUNT_STORE.register_model(
                model_id=_mid,
                name=_spec.name,
                task=_spec.task,
                description=_spec.description,
                feature_names=["text"],
                examples=[_spec.example_text],
                revision=_spec.revision,
                license_name=_spec.license,
                storage_ref=f"env://MODELGUARD_MODEL_STORE/{_spec.subdir}",
                is_public_demo=True,
                actor_label="system_startup",
            )
except Exception:
    pass
traffic_monitor = None
account_traffic_monitor = None
account_monitor_lock = threading.Lock()
text_traffic_monitor = TextTrafficMonitor(
    warn_score=TEXT_WARN_SCORE,
    throttle_score=TEXT_THROTTLE_SCORE,
    review_score=TEXT_REVIEW_SCORE,
    enable_cross_account_signal=TEXT_CROSS_ACCOUNT,
)
account_auth_windows: dict[str, list[float]] = {}
account_auth_lock = threading.Lock()
account_demo_formula, account_demo_formula_session = _validate_model_with_session(
    json.loads((ROOT / "examples" / "stock_price_linear.json").read_text(encoding="utf-8")),
    max_model_bytes=LINEAR_MAX_BYTES,
    max_features=MAX_FEATURES,
)


def student_account_input_schema() -> list[dict[str, object]]:
    labels = (
        ("Age", "years"),
        ("Weekly study time", "hours category"),
        ("Past class failures", "classes"),
        ("Absences", "days"),
    )
    partitions = sandbox.partitions
    schema = []
    for index, (name, (label, unit)) in enumerate(zip(FEATURES, labels)):
        minimum = int(math.ceil(partitions.feature_min[index]))
        maximum = int(math.floor(partitions.feature_max[index]))
        span = max(partitions.feature_max[index] - partitions.feature_min[index], 1.0)
        raw_training_values = sorted(
            row[index] * span + partitions.feature_min[index]
            for row, _target in partitions.train
        )
        example = int(round(raw_training_values[len(raw_training_values) // 2]))
        example = min(maximum, max(minimum, example))
        schema.append({
            "name": name.removesuffix("_scaled"),
            "label": label,
            "unit": unit,
            "minimum": minimum,
            "maximum": maximum,
            "step": 1,
            "example": example,
        })
    return schema


GUARD_REVIEW_DB_RAW = os.environ.get("MODELGUARD_GUARD_REVIEW_DB", "").strip()
GUARD_REVIEW_DB = GUARD_REVIEW_DB_RAW or GUARD_DB_PATH
if GUARD_REVIEW_DB != ":memory:":
    Path(GUARD_REVIEW_DB).expanduser().parent.mkdir(parents=True, exist_ok=True)
guard_review_store = GuardReviewStore(GUARD_REVIEW_DB, GUARD_KEY)
guard_config = GuardConfig()
guard_registry = ModelGuardMonitor(
    key=GUARD_KEY,
    db_path=GUARD_DB_PATH,
    config=guard_config,
    origin_distinct_limit=GUARD_ORIGIN_DISTINCT_LIMIT,
)
guard_calibrations: dict[str, list[list[float]]] = {}
if GUARD_BENIGN_FILE:
    _calibration_path = Path(GUARD_BENIGN_FILE).expanduser()
    if not _calibration_path.is_file() or _calibration_path.stat().st_size > 20_000_000:
        raise ValueError("MODELGUARD_BENIGN_FILE must be a readable JSON file no larger than 20 MB")
    try:
        _calibration_document = json.loads(_calibration_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("MODELGUARD_BENIGN_FILE must contain valid JSON") from exc
    if isinstance(_calibration_document, list):
        guard_calibrations[default_model["model_id"]] = _calibration_document
    elif isinstance(_calibration_document, dict):
        for _model_id, _entry in _calibration_document.items():
            _rows = _entry.get("rows") if isinstance(_entry, dict) else _entry
            if not isinstance(_rows, list):
                raise ValueError(f"calibration entry for {_model_id!r} must be a row array")
            guard_calibrations[str(_model_id)] = _rows
    else:
        raise ValueError("MODELGUARD_BENIGN_FILE must be rows or a model-id-to-rows mapping")
else:
    guard_calibrations[default_model["model_id"]] = sandbox.partitions.calibration


def _model_probability(spec: dict, session: object, row: list[float]) -> float:
    if spec["model_id"] == default_model["model_id"]:
        return prob(teacher, row)
    if spec.get("task") not in ("binary_classification", "multiclass_classification"):
        raise ValueError("the extraction guard requires a model-specific classification probability")
    result = evaluate_uploaded(spec, list(row), session=session)
    score = result.get("score")
    if score is None:
        vector = result.get("probabilities")
        if isinstance(vector, dict):
            vector = list(vector.values())
        if isinstance(vector, list) and vector:
            score = max(float(value) for value in vector)
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)) or not 0 <= float(score) <= 1:
        raise ValueError("model does not expose a finite class probability for guard calibration")
    return float(score)


def ensure_model_guard(spec: dict, session: object | None = None) -> bool:
    model_id = str(spec.get("model_id", ""))
    if guard_registry.has_model(model_id):
        return True
    rows = guard_calibrations.get(model_id)
    if rows is None:
        return False
    if model_id == default_model["model_id"] and rows == sandbox.partitions.calibration:
        guard_registry.register_detector(model_id, sandbox.detector)
    else:
        guard_registry.register(model_id, rows, lambda row, model=spec, active_session=session: _model_probability(model, active_session, list(row)))
    return True


if not ensure_model_guard(default_model):
    raise ValueError("built-in model has no dedicated benign calibration")
if active_model is not default_model:
    if not ensure_model_guard(active_model) and IS_PRODUCTION:
        raise ValueError("active production model has no model-specific guard calibration")
traffic_monitor = MonitorAdapter(guard_registry, scope="api")
account_traffic_monitor = MonitorAdapter(guard_registry, scope="account")
if IS_PRODUCTION and not ensure_model_guard(active_model):
    raise ValueError("production cannot start without calibration matching the active model")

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


COPY_DEMO_SCENARIOS = {
    "honest": {"budget": 6, "strategy": "natural"},
    "random": {"budget": 500, "strategy": "random"},
    "careful": {"budget": 500, "strategy": "low_rate"},
    "extraction": {"budget": 500, "strategy": "systematic"},
}


def _run_isolated_demo_once(scenario: str, protected: bool) -> dict:
    """Run only inside a fresh research sandbox; never mutate live policy or model state."""
    if scenario not in COPY_DEMO_SCENARIOS:
        raise ValueError("Choose a supported local request-pattern example.")
    local = StudentResearchSandbox(
        STUDENT_DATA_FILE,
        seed=2027,
        key=secrets.token_bytes(32),
        db_path=":memory:",
        config=GuardConfig(),
    )
    local.state["policy"].update(
        rate_limit=True,
        pattern_detect=protected,
        confidence=False,
        block_flagged=protected,
    )
    settings = COPY_DEMO_SCENARIOS[scenario]
    budget = settings["budget"]
    result = local.run_attack(settings["strategy"], budget, include_query_log=True)
    if "error" in result:
        raise ValueError(result["error"])
    stopped = result.get("action") == "blocked by calibrated monitor"
    return {
        "queries_answered": int(result["queries"]),
        "strategy": settings["strategy"],
        "questions_requested": int(result["budget_requested"]),
        "requests_observed": int(result["requests_observed"]),
        "stopped": stopped,
        "flagged": bool(result["flagged"]),
        "copy_agreement_pct": None if scenario == "honest" else result["fidelity"],
        "original_model_accuracy_pct": result["teacher_accuracy"],
        "surrogate_accuracy_pct": result["substitute_accuracy"],
        "surrogate_training_source": "local model API responses only",
        "query_input_scale": result["query_input_scale"],
        "feature_names": result["feature_names"],
        "query_log": result["query_log"],
        "surrogate_model": result["surrogate_model"],
        "detection_delay": result["detection_delay"],
        "action": result["action"],
    }


def run_isolated_copy_demo(scenario: str) -> dict:
    if scenario not in COPY_DEMO_SCENARIOS:
        raise ValueError("Choose an honest, random, careful, or extraction-style request pattern.")
    return {
        "scenario": scenario,
        "demo_only": True,
        "protection_on": _run_isolated_demo_once(scenario, True),
        "protection_off": _run_isolated_demo_once(scenario, False),
        "model_metrics": {
            "accuracy_pct": round(sandbox.state["honest_metrics"]["honest_accuracy"] * 100, 1),
            "majority_baseline_accuracy_pct": round(sandbox.state["honest_metrics"]["majority_baseline_accuracy"] * 100, 1),
            "balanced_accuracy_pct": round(sandbox.state["honest_metrics"]["balanced_accuracy"] * 100, 1),
            "macro_f1_pct": round(sandbox.state["honest_metrics"]["macro_f1"] * 100, 1),
            "holdout_rows": sandbox.state["honest_metrics"]["honest_rows"],
        },
        "guard_active": guard_registry.has_model(default_model["model_id"]),
        "disclaimer": "A seeded local study using one small, imbalanced UCI dataset. It does not prove copying prevention or predict behavior on other models.",
    }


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


def _proxy_json_request(raw_body: bytes, internal_mock: bool = False) -> tuple[int, dict[str, str], bytes, float]:
    """Forward raw JSON bytes to an explicitly allow-listed owner API; never follow redirects."""
    parts = UPSTREAM_PARTS
    port = parts.port or (443 if parts.scheme == "https" else 80)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    headers = {"Content-Type": "application/json", "Accept": "application/json", "Accept-Encoding": "identity", "Content-Length": str(len(raw_body))}
    if UPSTREAM_TOKEN:
        headers["Authorization"] = f"Bearer {UPSTREAM_TOKEN}"
    if internal_mock:
        headers["X-ModelGuard-Internal"] = MOCK_UPSTREAM_SECRET
    connection = (
        http.client.HTTPSConnection(parts.hostname, port, timeout=UPSTREAM_TIMEOUT)
        if parts.scheme == "https"
        else http.client.HTTPConnection(parts.hostname, port, timeout=UPSTREAM_TIMEOUT)
    )
    started = time.perf_counter()
    try:
        connection.request("POST", target, body=raw_body, headers=headers)
        response = connection.getresponse()
        if response.status in (301, 302, 303, 307, 308):
            response.read(4096)
            error = json.dumps({"error": "Upstream redirects are disabled by ModelGuard"}).encode()
            return 502, {"Content-Type": "application/json"}, error, (time.perf_counter() - started) * 1000
        if response.length is not None and response.length > GATEWAY_MAX_RESPONSE_BYTES:
            response.read(4096)
            error = json.dumps({"error": "Upstream response exceeds configured gateway response limit"}).encode()
            return 502, {"Content-Type": "application/json"}, error, (time.perf_counter() - started) * 1000
        body = response.read(GATEWAY_MAX_RESPONSE_BYTES + 1)
        if len(body) > GATEWAY_MAX_RESPONSE_BYTES:
            error = json.dumps({"error": "Upstream response exceeds configured gateway response limit"}).encode()
            return 502, {"Content-Type": "application/json"}, error, (time.perf_counter() - started) * 1000
        result_headers = {"Content-Type": response.getheader("Content-Type", "application/json")}
        defense_status = "pass-through"
        if 200 <= response.status < 300 and GATEWAY_PROBABILITY_FIELD:
            encoding = (response.getheader("Content-Encoding", "identity") or "identity").lower()
            if encoding not in ("", "identity"):
                raise ProbabilityVectorError("configured probability defense does not accept content-encoded upstream JSON")
            if "json" not in result_headers["Content-Type"].lower():
                response.read(4096)
                raise ProbabilityVectorError("configured probability defense requires a JSON upstream response")
            try:
                document = json.loads(body)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ProbabilityVectorError("configured probability defense received invalid JSON") from exc
            if not isinstance(document, dict) or GATEWAY_PROBABILITY_FIELD not in document:
                raise ProbabilityVectorError("configured probability field is missing from upstream JSON")
            mapped, defense_status = gateway_quantizer.apply(document[GATEWAY_PROBABILITY_FIELD])
            document[GATEWAY_PROBABILITY_FIELD] = mapped
            body = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            result_headers["X-ModelGuard-Output-Defense"] = "ordered-quantization"
            result_headers["_quantizer_status"] = defense_status
        retry_after = response.getheader("Retry-After")
        if retry_after and retry_after.isdigit():
            result_headers["Retry-After"] = retry_after
        return response.status, result_headers, body, (time.perf_counter() - started) * 1000
    finally:
        connection.close()


def math_ceil(val: float) -> int:
    i = int(val)
    return i + 1 if val > i else i


def _infer_with_active(x: object, model: dict, session: object) -> dict:
    if model is default_model:
        if (
            not isinstance(x, list)
            or len(x) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in x)
        ):
            raise ValueError("features must be four finite numeric values in declared order")
        p = prob(teacher, [float(v) for v in x])
        out: dict = {
            "label": "Likely to pass" if p >= 0.5 else "At risk of not passing",
            "model": "student-outcome-logistic-regression",
        }
        if state["policy"]["confidence"]:
            out["confidence"] = round(p if p >= 0.5 else 1.0 - p, 4)
        if GATEWAY_PROBABILITY_FIELD == "probabilities":
            out["probabilities"] = [1.0 - p, p]
        return out
    prediction = evaluate_uploaded(model, x, session=session)
    return {
        **prediction,
        "model": model["name"],
        "model_id": model["model_id"],
        "output_name": model["output_name"],
    }


PUBLIC_STATIC_FILES = frozenset({
    "index.html",
    "account.html",
    "protection.html",
    "surrogate.html",
    "models.html",
    "help.html",
    "static-assets/gltf-assets/RobotExpressive.glb",
    "static-assets/gltf-assets/RobotExpressive-README.md",
    "static-assets/gltf-assets/ATTRIBUTION.md",
    "styles.css",
    "site-nav.js",
    "home.js",
    "copy-test.js",
    "surrogate-visualizer.js",
    "static-assets/fonts/atkinson-hyperlegible-next-400.woff2",
    "static-assets/fonts/atkinson-hyperlegible-next-700.woff2",
    "static-assets/fonts/OFL.txt",
    "app.js",
    "accounts.js",
    "protection-scene.js",
    "vendor/protection-scene.bundle.js",
    "docs/project-understanding.png",
    "docs/project-understanding.svg",
    "docs/research_notes.md",
    "docs/http-extraction-evaluation.md",
    "docs/model-fingerprinting.md",
    "examples/stock_price_linear.json",
    "examples/stock_price_linear_parity.json",
})


def _mime_for(path: Path) -> str:
    return {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
        ".glb": "model/gltf-binary",
        ".md": "text/markdown; charset=utf-8",
        ".woff2": "font/woff2",
        ".txt": "text/plain; charset=utf-8",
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

    def _client_ip(self) -> str:
        peer = self.client_address[0] if self.client_address else "local-client"
        if not TRUST_PROXY or not TRUSTED_PROXY_NETWORKS:
            return peer
        try:
            peer_ip = ipaddress.ip_address(peer)
            if not any(peer_ip in network for network in TRUSTED_PROXY_NETWORKS):
                return peer
            forwarded = self.headers.get("X-Forwarded-For", "")
            chain = [ipaddress.ip_address(part.strip()) for part in forwarded.split(",") if part.strip()]
            # Walk from the socket peer toward the client; the first untrusted hop is
            # the client identity. Ignore malformed chains rather than trusting them.
            hop = peer_ip
            for candidate in reversed(chain):
                if not any(hop in network for network in TRUSTED_PROXY_NETWORKS):
                    break
                hop = candidate
            return str(hop)
        except ValueError:
            return peer

    def _is_authorized(self) -> bool:
        if not API_KEY:
            return True
        supplied = self.headers.get("Authorization", "")
        token = supplied[7:] if supplied.startswith("Bearer ") else ""
        return bool(token) and hmac.compare_digest(token, API_KEY)

    def _account_token(self) -> str | None:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            morsel = cookie.get("mg_session")
            return morsel.value if morsel else None
        except Exception:
            return None

    def _account_user(self) -> dict | None:
        return ACCOUNT_STORE.get_session(self._account_token())

    def _account_origin_ok(self) -> bool:
        if self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
            return False
        origin = self.headers.get("Origin")
        if not origin:
            return True
        try:
            parts = urlsplit(origin)
            host = self.headers.get("Host", "").lower()
            return parts.netloc.lower() == host and parts.scheme in ("http", "https")
        except ValueError:
            return False

    def _account_auth_rate_limited(self, client: str) -> bool:
        now = time.monotonic()
        with account_auth_lock:
            attempts = [t for t in account_auth_windows.get(client, []) if now - t < 60]
            if len(attempts) >= 10:
                account_auth_windows[client] = attempts
                return True
            attempts.append(now)
            account_auth_windows[client] = attempts
            if len(account_auth_windows) > 2048:
                for key in list(account_auth_windows)[:512]:
                    account_auth_windows.pop(key, None)
            return False

    def _session_cookie(self, token: str, max_age: int = 43_200) -> str:
        cookie = f"mg_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"
        if ACCOUNT_COOKIE_SECURE:
            cookie += "; Secure"
        return cookie

    def _operator_actor(self, *, allow_model_owner: bool = False) -> tuple[str | None, str, str] | None:
        """Return (actor_id, actor_label, actor_role) if authorized, else send error and return None."""
        supplied = self.headers.get("Authorization", "")
        token = supplied[7:] if supplied.startswith("Bearer ") else ""
        if token and ACCOUNT_ADMIN_KEY and hmac.compare_digest(token, ACCOUNT_ADMIN_KEY):
            return (None, "admin_key_operator", "admin")

        user = self._account_user()
        if user:
            if not self._account_origin_ok():
                self.send(403, {"error": "cross-site operator request rejected"})
                return None
            allowed_roles = ("admin", "model_owner") if allow_model_owner else ("admin",)
            if user["status"] == "active" and user.get("role") in allowed_roles:
                return (user["id"], f"{user['email']} ({user['role']})", user["role"])
            self.send(403, {"error": "operator role required"})
            return None

        if not ACCOUNT_ADMIN_KEY:
            self.send(503, {"error": "operator review is disabled; set MODELGUARD_ADMIN_KEY or sign in as an admin"})
            return None
        self.send(401, {"error": "valid operator key or admin session required"})
        return None

    def _admin_authorized(self) -> bool:
        return self._operator_actor(allow_model_owner=False) is not None

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/account/models":
            user = self._account_user()
            models = ACCOUNT_STORE.list_models(account_id=user["id"] if user else None)
            enriched = []
            for m in models:
                spec = MODEL_REGISTRY.get(m["id"])
                if spec is not None:
                    meta = spec.public_metadata(available=TEXT_ADAPTERS[m["id"]].is_available)
                    enriched.append({**m, **meta})
                elif m["id"] == "student-outcome-demo":
                    honest_metrics = sandbox.state["honest_metrics"]
                    enriched.append({
                        **m,
                        "name": "Student pass example",
                        "description": "An example estimate using UCI student records. It is not an assessment of a real student.",
                        "feature_names": [field["name"] for field in student_account_input_schema()],
                        "examples": [field["example"] for field in student_account_input_schema()],
                        "input_schema": student_account_input_schema(),
                        "runtime": "builtin_demo",
                        "available": True,
                        "privacy_note": "Numeric demo inputs are not stored in SQLite.",
                        "limitation_note": "In this small holdout, the model was less accurate than always guessing pass.",
                        "quality_metrics": {
                            "accuracy_pct": round(honest_metrics["honest_accuracy"] * 100, 1),
                            "baseline_accuracy_pct": round(honest_metrics["majority_baseline_accuracy"] * 100, 1),
                            "holdout_rows": honest_metrics["honest_rows"],
                        },
                    })
                else:
                    enriched.append({
                        **m,
                        "runtime": "builtin_demo",
                        "available": True,
                        "privacy_note": "Numeric demo inputs are not stored in SQLite.",
                        "limitation_note": "Illustrative example only; not real-world validated.",
                    })
            self.send(200, {
                "models": enriched,
                "limits": {
                    "daily_limit": ACCOUNT_DAILY_QUERY_LIMIT,
                    "origin_daily_limit": ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT,
                    "model_daily_limit": ACCOUNT_MODEL_DAILY_QUERY_LIMIT,
                    "minute_limit": ACCOUNT_MINUTE_QUERY_LIMIT,
                    "throttle_minute_limit": RISK_THROTTLE_MINUTE_LIMIT,
                },
                "note": "Catalog backed by local SQLite. Owner-uploaded private models are not exposed in this demo portal.",
            })
            return

        if path == "/api/account/me":
            user = self._account_user()
            if not user:
                self.send(200, {"user": None})
            else:
                self.send(200, {"user": ACCOUNT_STORE.profile(user["id"])})
            return

        if path == "/api/account/events":
            user = self._account_user()
            if not user:
                self.send(401, {"error": "Sign in to view account activity."})
                return
            self.send(200, {"events": ACCOUNT_STORE.events(user["id"])})
            return

        if path == "/api/account/appeals":
            user = self._account_user()
            if not user:
                self.send(401, {"error": "Sign in to view your review requests."})
                return
            self.send(200, {"appeals": ACCOUNT_STORE.list_appeals(account_id=user["id"])})
            return

        if path == "/api/admin/accounts":
            if not self._operator_actor():
                return
            self.send(200, {"accounts": ACCOUNT_STORE.admin_accounts()})
            return

        if path == "/api/admin/audit":
            if not self._operator_actor():
                return
            self.send(200, {"events": ACCOUNT_STORE.operator_audit()})
            return

        if path == "/api/admin/appeals":
            if not self._operator_actor():
                return
            self.send(200, {"appeals": ACCOUNT_STORE.list_appeals()})
            return

        if path == "/api/admin/guard/reviews":
            if not self._operator_actor():
                return
            self.send(200, {"holds": guard_review_store.list_holds(),
                            "detector": guard_registry.status()})
            return

        if path == "/api/admin/guard/audit":
            if not self._operator_actor():
                return
            self.send(200, {"events": guard_review_store.audit_entries()})
            return

        if path == "/api/admin/models":
            if not self._operator_actor(allow_model_owner=True):
                return
            self.send(200, {"models": ACCOUNT_STORE.list_models(include_disabled=True)})
            return

        if path == "/api/state":
            if not self._is_authorized():
                self.send(401, {"error": "valid ModelGuard bearer key required"})
                return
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
                        "pass_through": not bool(GATEWAY_PROBABILITY_FIELD),
                        "output_defense": "ordered probability quantization (ModelGuard-S-inspired)" if GATEWAY_PROBABILITY_FIELD else "pass-through only",
                        "output_defense_enabled": bool(GATEWAY_PROBABILITY_FIELD),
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

        if path == "/api/gateway/status":
            self.send(
                200,
                {
                    "enabled": True,
                    "upstream_mode": "local mock model API" if UPSTREAM_IS_MOCK else "owner-configured allow-listed API",
                    "pass_through": not bool(GATEWAY_PROBABILITY_FIELD),
                    "output_defense_enabled": bool(GATEWAY_PROBABILITY_FIELD),
                    "auth_required": bool(API_KEY),
                    "rate_limit_rpm": protected_rpm,
                    "request_limit_bytes": GATEWAY_MAX_REQUEST_BYTES,
                    "response_limit_bytes": GATEWAY_MAX_RESPONSE_BYTES,
                    "streaming": False,
                    "output_defense": "ordered probability quantization (ModelGuard-S-inspired)" if GATEWAY_PROBABILITY_FIELD else "pass-through only",
                    "probability_field_configured": bool(GATEWAY_PROBABILITY_FIELD),
                    "quantization_epsilon_l1": GATEWAY_QUANTIZATION_EPSILON if GATEWAY_PROBABILITY_FIELD else None,
                    "quantizer_max_centroids": GATEWAY_QUANTIZER_MAX_CENTROIDS if GATEWAY_PROBABILITY_FIELD else None,
                    "calibration_seed_vectors": GATEWAY_CALIBRATION_SEED_COUNT if GATEWAY_PROBABILITY_FIELD else 0,
                },
            )
            return

        if path == "/api/health":
            self.send(
                200,
                {
                    "ok": True,
                    "scope": "local-owned-model",
                    "onnx_available": ONNX_AVAILABLE,
                    "onnxruntime_version": ORT_VERSION,
                    "text_model_available": TEXT_ADAPTER.is_available,
                    "text_models_available": {mid: ad.is_available for mid, ad in TEXT_ADAPTERS.items()},
                    "demo_guard_active": guard_registry.has_model(active_model["model_id"]),
                    "copy_demo_guard_active": guard_registry.has_model(default_model["model_id"]),
                    "demo_model_metrics": {
                        "accuracy_pct": round(sandbox.state["honest_metrics"]["honest_accuracy"] * 100, 1),
                        "majority_baseline_accuracy_pct": round(sandbox.state["honest_metrics"]["majority_baseline_accuracy"] * 100, 1),
                        "balanced_accuracy_pct": round(sandbox.state["honest_metrics"]["balanced_accuracy"] * 100, 1),
                        "majority_baseline_balanced_accuracy_pct": round(sandbox.state["honest_metrics"]["majority_baseline_balanced_accuracy"] * 100, 1),
                        "macro_f1_pct": round(sandbox.state["honest_metrics"]["macro_f1"] * 100, 1),
                        "majority_baseline_macro_f1_pct": round(sandbox.state["honest_metrics"]["majority_baseline_macro_f1"] * 100, 1),
                        "holdout_rows": sandbox.state["honest_metrics"]["honest_rows"],
                    },
                    "benign_fpr_study_pct": round(sandbox.benign_fpr_calibrated, 2),
                    "benign_fpr_study_sessions": sandbox.benign_session_count,
                },
            )
            return

        rel = "index.html" if path == "/" else path.lstrip("/")
        if rel not in PUBLIC_STATIC_FILES:
            self.send(404, {"error": "not found"})
            return
        target = (ROOT / rel).resolve()
        if ROOT not in target.parents or not target.exists() or not target.is_file():
            self.send(404, {"error": "not found"})
            return
        self.send(200, target.read_bytes(), _mime_for(target))

    def do_POST(self) -> None:
        global active_model, active_session
        path = urlparse(self.path).path
        client = self._client_ip()
        if path.startswith("/api/account/") and not self._account_origin_ok():
            self.send(403, {"error": "cross-site account request rejected"})
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self.send(400, {"error": "invalid Content-Length header"})
            return
        if length < 0:
            self.send(400, {"error": "invalid Content-Length header"})
            return
        body_limit = (
            65_536
            if (path.startswith("/api/account/") or path.startswith("/api/admin/"))
            else (GATEWAY_MAX_REQUEST_BYTES if path == "/gateway/predict" else MODEL_MAX_BYTES)
        )
        if length > body_limit:
            self.send(413, {"error": f"Request payload exceeds the {body_limit:,} byte limit"})
            return

        raw_body = self.rfile.read(length) if length else b""
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()

        if path in ("/api/model/upload", "/api/model/reset", "/api/predict", "/api/parity", "/gateway/predict", "/api/run", "/api/reset"):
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
                if not ensure_model_guard(uploaded, session) and IS_PRODUCTION:
                    raise ValueError("upload requires a dedicated benign calibration entry for this model id")
                with state_lock:
                    save_deployed_model(uploaded, INSTANCE_DIR, MODEL_FILE, ONNX_FILE, raw_onnx_bytes=raw_body)
                    active_model = uploaded
                    active_session = session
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

        if path in ("/api/account/register", "/api/account/login", "/api/account/logout", "/api/account/predict", "/api/account/appeal", "/api/admin/account-status", "/api/admin/account-role", "/api/admin/model-access", "/api/admin/appeals/resolve", "/api/admin/guard/reviews") and not isinstance(data, dict):
            self.send(422, {"error": "request body must be a JSON object"})
            return

        if path in ("/api/account/register", "/api/account/login"):
            if self._account_auth_rate_limited(client):
                self.send(429, {"error": "Too many sign-in attempts. Wait a minute and try again."})
                return
            try:
                if path.endswith("register"):
                    user, token = ACCOUNT_STORE.register(data.get("name"), data.get("email"), data.get("password"))
                    event_status = 201
                else:
                    user, token = ACCOUNT_STORE.login(data.get("email"), data.get("password"))
                    event_status = 200
                self.send(event_status, {"user": ACCOUNT_STORE.profile(user["id"])}, extra_headers={"Set-Cookie": self._session_cookie(token)})
            except ValueError as exc:
                self.send(400, {"error": str(exc)})
            return

        if path == "/api/account/logout":
            ACCOUNT_STORE.logout(self._account_token())
            self.send(200, {"ok": True}, extra_headers={"Set-Cookie": self._session_cookie("", 0)})
            return

        if path == "/api/account/appeal":
            user = self._account_user()
            if not user:
                self.send(401, {"error": "Sign in to submit a review request."})
                return
            try:
                appeal = ACCOUNT_STORE.create_appeal(user["id"], data.get("message"))
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
                return
            self.send(201, {"appeal": appeal})
            return

        if path == "/api/account/predict":
            user = self._account_user()
            if not user:
                self.send(401, {"error": "Sign in before using a model."})
                return
            if user["status"] != "active":
                message = "This account is waiting for a person to review recent activity." if user["status"] == "review" else "This account is temporarily suspended. Contact the project operator."
                self.send(403, {"error": message, "account_status": user["status"], "review_reason": user.get("review_reason")})
                return
            model_id = data.get("model_id")
            if not isinstance(model_id, str) or model_id not in ("student-outcome-demo", "illustrative-price-formula", *TEXT_ADAPTERS.keys()):
                self.send(422, {"error": "Choose a model from the demo catalog."})
                return
            if not ACCOUNT_STORE.can_access_model(user["id"], model_id):
                self.send(403, {"error": "Your account does not have access to this model."})
                return

            if model_id in TEXT_ADAPTERS:
                adapter = TEXT_ADAPTERS[model_id]
                spec = MODEL_REGISTRY[model_id]
                if not adapter.is_available:
                    self.send(503, {"error": f"Model weights for '{model_id}' are not installed in MODELGUARD_MODEL_STORE."})
                    return
                text_in = data.get("text")
                if not isinstance(text_in, str) or not text_in.strip():
                    self.send(422, {"error": "Enter a non-empty text string."})
                    return
                if len(text_in.strip()) > adapter.max_chars:
                    self.send(422, {"error": f"text exceeds the {adapter.max_chars}-character limit."})
                    return
                effective_minute = min(ACCOUNT_MINUTE_QUERY_LIMIT, RISK_THROTTLE_MINUTE_LIMIT) if user.get("risk_level") == "throttle" else ACCOUNT_MINUTE_QUERY_LIMIT
                allowed, reason, remaining = ACCOUNT_STORE.consume_query(user["id"], model_id, effective_minute_limit=effective_minute, origin_id=client, origin_daily_limit=ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT, model_daily_limit=ACCOUNT_MODEL_DAILY_QUERY_LIMIT)
                if not allowed:
                    code = 429 if reason in ("daily_limit", "minute_limit", "origin_daily_limit", "model_daily_limit") else 403
                    detail = "Your rolling 24-hour demo limit is reached." if reason in ("daily_limit", "origin_daily_limit", "model_daily_limit") else ("Please slow down and retry shortly." if reason == "minute_limit" else "Account access is not active.")
                    self.send(code, {"error": detail, "reason": reason, "queries_remaining": remaining})
                    return
                use_quantizer = TEXT_QUANTIZER if (TEXT_QUANTIZER is not None and spec.post_processing == "softmax") else None
                pace_ratio = min(1.0, (ACCOUNT_DAILY_QUERY_LIMIT - remaining) / max(1, ACCOUNT_DAILY_QUERY_LIMIT))
                # Make the risk decision before invoking text inference. The monitor
                # stores only ephemeral keyed digests/sketches; it does not need logits.
                mon = text_traffic_monitor.observe(
                    user["id"], text_in, predicted_label=None, pace_ratio=pace_ratio,
                )
                risk_level = mon["risk_level"]
                risk_reason = mon["reason"]
                if risk_level == "review":
                    ACCOUNT_STORE.record_risk_signal(user["id"], "review", mon["score"], risk_reason or "Elevated text query pattern")
                    text_traffic_monitor.forget(user["id"])
                    self.send(403, {
                        "error": "Repeated or highly similar text queries triggered a temporary review hold. This can be a false alarm; you can submit a review request below or ask an operator to restore access.",
                        "account_status": "review",
                        "review_reason": risk_reason,
                        "monitor_score": mon["score"],
                    })
                    return
                if risk_level in ("warn", "throttle"):
                    ACCOUNT_STORE.record_risk_signal(user["id"], risk_level, mon["score"], risk_reason or "Text query pattern alert")
                try:
                    result = adapter.predict(text_in, quantizer=use_quantizer)
                except ValueError as exc:
                    self.send(422, {"error": str(exc)})
                    return
                except Exception:
                    self.send(502, {"error": "Text model inference failed on the backend."})
                    return
                extra = {"X-ModelGuard-Output-Defense": "ordered-quantization"} if use_quantizer is not None else None
                self.send(200, {
                    "model_id": model_id,
                    "model_name": spec.name,
                    "prediction": result,
                    "queries_remaining": remaining,
                    "daily_limit": ACCOUNT_DAILY_QUERY_LIMIT,
                    "risk_level": risk_level,
                    "risk_note": risk_reason,
                    "monitoring_note": "Privacy-preserving text monitor active (ephemeral digests/shingles only; raw input text is not stored). Alerts are risk signals, not proof of extraction.",
                }, extra_headers=extra)
                return

            model_ref = default_model if model_id == "student-outcome-demo" else account_demo_formula
            session_ref = None if model_id == "student-outcome-demo" else account_demo_formula_session
            if model_id == "student-outcome-demo" and "input_values" in data:
                input_values = data.get("input_values")
                schema = student_account_input_schema()
                expected_names = {field["name"] for field in schema}
                if not isinstance(input_values, dict) or set(input_values) != expected_names:
                    self.send(422, {"error": "Enter all four student details shown in the form."})
                    return
                features_in = []
                for field in schema:
                    raw = input_values[field["name"]]
                    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
                        self.send(422, {"error": f"Enter a valid number for {field['label']}.", "field": field["name"]})
                        return
                    value = float(raw)
                    if not value.is_integer():
                        self.send(422, {"error": f"Enter a whole number for {field['label']}.", "field": field["name"]})
                        return
                    if value < field["minimum"] or value > field["maximum"]:
                        self.send(422, {"error": f"Enter {field['label'].lower()} from {field['minimum']} to {field['maximum']} {field['unit']}.", "field": field["name"]})
                        return
                    span = max(field["maximum"] - field["minimum"], 1)
                    features_in.append((value - field["minimum"]) / span)
            else:
                features_in = data.get("features")
                if not isinstance(features_in, list) or len(features_in) > MAX_FEATURES or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in features_in):
                    self.send(422, {"error": "Enter a list of finite numeric feature values."})
                    return
            if not ensure_model_guard(model_ref, session_ref) and IS_PRODUCTION:
                self.send(503, {"error": "This model has no model-specific benign guard calibration; prediction is unavailable in production."})
                return
            effective_minute = min(ACCOUNT_MINUTE_QUERY_LIMIT, RISK_THROTTLE_MINUTE_LIMIT) if user.get("risk_level") == "throttle" else ACCOUNT_MINUTE_QUERY_LIMIT
            allowed, reason, remaining = ACCOUNT_STORE.consume_query(user["id"], model_id, effective_minute_limit=effective_minute, origin_id=client, origin_daily_limit=ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT, model_daily_limit=ACCOUNT_MODEL_DAILY_QUERY_LIMIT)
            if not allowed:
                code = 429 if reason in ("daily_limit", "minute_limit", "origin_daily_limit", "model_daily_limit") else 403
                detail = "Your rolling 24-hour demo limit is reached." if reason in ("daily_limit", "origin_daily_limit", "model_daily_limit") else ("Please slow down and retry shortly." if reason == "minute_limit" else "Account access is not active.")
                self.send(code, {"error": detail, "reason": reason, "queries_remaining": remaining})
                return
            with account_monitor_lock:
                monitor = account_traffic_monitor.observe(
                    user["id"], [float(v) for v in features_in],
                    model_id=model_ref["model_id"], origin=client,
                )
                score = float(monitor.get("score") or 0.0)
                if monitor["alert"] or score >= RISK_REVIEW_SCORE:
                    risk_level = "review"
                    risk_reason = monitor.get("reason") or f"elevated query-pattern score ({score})"
                    ACCOUNT_STORE.record_risk_signal(user["id"], "review", score, risk_reason)
                    account_traffic_monitor.forget(user["id"])
                elif score >= RISK_THROTTLE_SCORE:
                    risk_level = "throttle"
                    risk_reason = f"moderate query-pattern score ({score}); minute quota temporarily reduced"
                    ACCOUNT_STORE.record_risk_signal(user["id"], "throttle", score, risk_reason)
                elif score >= RISK_WARN_SCORE:
                    risk_level = "warn"
                    risk_reason = f"mild query-pattern score ({score}); activity is being monitored"
                    ACCOUNT_STORE.record_risk_signal(user["id"], "warn", score, risk_reason)
                else:
                    risk_level = "normal"
                    risk_reason = None
            if risk_level == "review":
                self.send(403, {"error": "Repeated or tightly clustered queries triggered a temporary review hold. This can be a false alarm; you can submit a review request below or ask an operator to restore access.", "account_status": "review", "review_reason": risk_reason, "monitor_score": score})
                return
            try:
                result = _infer_with_active(features_in, model_ref, session_ref)
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
                return
            self.send(200, {"model_id": model_id, "model_name": model_ref["name"], "prediction": result,
                            "queries_remaining": remaining, "daily_limit": ACCOUNT_DAILY_QUERY_LIMIT,
                            "risk_level": risk_level, "risk_note": risk_reason,
                            "monitoring_status": "active" if not monitor.get("unmonitored", False) else "off",
                            "monitoring_note": "Usage patterns are checked only when a model-specific calibration is active; alerts are not proof of misuse."})
            return

        if path == "/api/admin/guard/reviews":
            actor = self._operator_actor()
            if not actor:
                return
            _, actor_label, _ = actor
            client_ref = str(data.get("client_ref", ""))
            action = str(data.get("action", ""))
            note = str(data.get("note", ""))
            try:
                hold, monitor_refs = guard_review_store.operator_action(client_ref, action, actor_label, note)
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
                return
            if hold is None:
                self.send(404, {"error": "guard hold not found"})
                return
            if monitor_refs:
                guard_registry.forget_references(monitor_refs)
            request_id = str(uuid.uuid4())[:12]
            _record_audit(request_id, client_ref, 200,
                          "guard_hold_reviewed" if action == "review" else "guard_client_unblocked",
                          model_id=hold["model_id"], detail=note or action)
            self.send(200, {"ok": True, "hold": hold, "actor": actor_label,
                            "detector_history_cleared": bool(monitor_refs)})
            return

        if path == "/api/admin/account-status":
            actor = self._operator_actor()
            if not actor:
                return
            actor_id, actor_label, _ = actor
            account_id = str(data.get("account_id", ""))
            status = str(data.get("status", ""))
            note = str(data.get("note", ""))
            try:
                updated = ACCOUNT_STORE.set_status(account_id, status, note, actor_id=actor_id, actor_label=actor_label)
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
                return
            if not updated:
                self.send(404, {"error": "account not found"})
                return
            if status == "active":
                with account_monitor_lock:
                    account_traffic_monitor.forget(account_id)
                text_traffic_monitor.forget(account_id)
            self.send(200, {"ok": True, "account_id": account_id, "status": status, "actor": actor_label})
            return

        if path == "/api/admin/account-role":
            actor = self._operator_actor()
            if not actor:
                return
            actor_id, actor_label, _ = actor
            account_id = str(data.get("account_id", ""))
            role = str(data.get("role", ""))
            reason = str(data.get("reason", ""))
            try:
                updated = ACCOUNT_STORE.set_role(account_id, role, actor_id=actor_id, actor_label=actor_label, reason=reason)
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
                return
            if not updated:
                self.send(404, {"error": "account not found"})
                return
            self.send(200, {"ok": True, "account_id": account_id, "role": role, "actor": actor_label})
            return

        if path == "/api/admin/model-access":
            actor = self._operator_actor(allow_model_owner=True)
            if not actor:
                return
            actor_id, actor_label, _ = actor
            account_id = str(data.get("account_id", ""))
            model_id = str(data.get("model_id", ""))
            allowed_flag = data.get("allowed")
            if not isinstance(allowed_flag, bool):
                self.send(422, {"error": "allowed must be a boolean"})
                return
            reason = str(data.get("reason", ""))
            updated = ACCOUNT_STORE.set_model_access(
                account_id, model_id, allowed_flag,
                actor_id=actor_id, actor_label=actor_label, reason=reason,
            )
            if not updated:
                self.send(404, {"error": "account or model not found"})
                return
            self.send(200, {"ok": True, "account_id": account_id, "model_id": model_id, "allowed": allowed_flag, "actor": actor_label})
            return

        if path == "/api/admin/appeals/resolve":
            actor = self._operator_actor()
            if not actor:
                return
            actor_id, actor_label, _ = actor
            appeal_id = str(data.get("appeal_id", ""))
            decision = str(data.get("decision", ""))
            resolution_note = str(data.get("resolution_note", ""))
            new_status = data.get("new_account_status")
            if new_status == "":
                new_status = None
            try:
                resolved = ACCOUNT_STORE.resolve_appeal(
                    appeal_id,
                    decision,
                    resolution_note=resolution_note,
                    actor_id=actor_id,
                    actor_label=actor_label,
                    new_account_status=new_status,
                )
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
                return
            if not resolved:
                self.send(404, {"error": "appeal not found"})
                return
            if new_status == "active":
                with account_monitor_lock:
                    account_traffic_monitor.forget(resolved["account_id"])
            self.send(200, {"ok": True, "appeal": resolved, "actor": actor_label})
            return

        if path == "/api/mock-upstream":
            supplied = self.headers.get("X-ModelGuard-Internal", "")
            if not UPSTREAM_IS_MOCK or not hmac.compare_digest(supplied, MOCK_UPSTREAM_SECRET):
                self.send(403, {"error": "not a public model endpoint"})
                return
            features = data.get("features") if isinstance(data, dict) else None
            try:
                with state_lock:
                    model_ref, session_ref = active_model, active_session
                response = _infer_with_active(features, model_ref, session_ref)
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
                return
            self.send(200, response)
            return

        if path == "/gateway/predict":
            if not isinstance(data, dict):
                self.send(422, {"error": "gateway request body must be a JSON object"})
                return
            request_id = str(uuid.uuid4())[:12]
            allowed, remaining, reset_after = rate_check(client)
            rate_headers = {"X-RateLimit-Limit": str(protected_rpm), "X-RateLimit-Remaining": str(remaining)}
            if not allowed:
                rate_headers["Retry-After"] = str(reset_after)
                with state_lock:
                    _record_audit(request_id, client, 429, "gateway_throttled", detail="request limit exceeded")
                self.send(429, {"error": "ModelGuard request limit reached; no upstream request was sent", "request_id": request_id, "policy_action": "throttled"}, extra_headers={**rate_headers, "X-ModelGuard-Request-ID": request_id, "X-ModelGuard-Policy": "throttled"})
                return
            monitor_result = {"alert": False, "score": 0.0, "reason": None}
            query_features = data.get("features")
            monitored_schema = (
                isinstance(query_features, list)
                and len(query_features) == len(active_model.get("feature_names", []))
                and bool(query_features)
                and all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)) for value in query_features)
            )
            if "features" in data and not monitored_schema:
                self.send(422, {"error": "Gateway feature payload does not match the monitored numeric model schema; use the model's declared feature vector or a route-specific adapter."})
                return
            if state["policy"]["pattern_detect"] and monitored_schema and UPSTREAM_IS_MOCK:
                with state_lock:
                    monitor_result = traffic_monitor.observe(
                        client,
                        [float(value) for value in query_features],
                        rpm_ratio=(protected_rpm - remaining) / max(1, protected_rpm),
                        model_id=active_model["model_id"],
                    )
                    if monitor_result["alert"]:
                        protected_stats["alerts"] += 1
                if monitor_result["alert"] and state["policy"].get("block_flagged"):
                    with state_lock:
                        protected_stats["blocked"] += 1
                        _record_audit(request_id, client, 429, "gateway_blocked_by_pattern_monitor", detail=monitor_result.get("reason"))
                    self.send(429, {"error": "Gateway request blocked by query-pattern protection; no upstream request was sent", "request_id": request_id, "policy_action": "blocked_by_pattern_monitor"}, extra_headers={**rate_headers, "Retry-After": str(reset_after), "X-ModelGuard-Request-ID": request_id, "X-ModelGuard-Policy": "blocked-by-pattern-monitor"})
                    return
            started = time.perf_counter()
            try:
                status, response_headers, response_body, upstream_ms = _proxy_json_request(raw_body, internal_mock=UPSTREAM_IS_MOCK)
            except ProbabilityVectorError as exc:
                with state_lock:
                    protected_stats["alerts"] += 1
                    _record_audit(request_id, client, 502, "output_defense_schema_error", detail=str(exc))
                self.send(502, {"error": "Upstream response did not satisfy the configured probability-vector defense contract", "request_id": request_id, "policy_action": "defense_schema_error"}, extra_headers={"X-ModelGuard-Request-ID": request_id, "X-ModelGuard-Policy": "defense-schema-error"})
                return
            except (OSError, http.client.HTTPException, TimeoutError) as exc:
                with state_lock:
                    protected_stats["alerts"] += 1
                    _record_audit(request_id, client, 502, "upstream_unavailable", detail=type(exc).__name__)
                self.send(502, {"error": "Configured model upstream is unavailable", "request_id": request_id, "policy_action": "upstream_error"}, extra_headers={"X-ModelGuard-Request-ID": request_id})
                return
            latency = round((time.perf_counter() - started) * 1000.0, 3)
            with state_lock:
                protected_stats["last_request"] = {"request_id": request_id, "latency_ms": latency, "upstream_latency_ms": round(upstream_ms, 3), "status_code": status, "policy_action": "pass_through", "model_id": active_model["model_id"]}
                _record_audit(request_id, client, status, "gateway_output_defended" if response_headers.get("_quantizer_status") else ("gateway_pass_through" if 200 <= status < 300 else "upstream_status"), latency_ms=latency, detail=f"upstream_ms={upstream_ms:.3f}; output_defense={response_headers.get('_quantizer_status', 'disabled')}")
            policy_name = (
                "pass-through-flagged" if monitor_result["alert"]
                else ("output-quantization" if response_headers.get("X-ModelGuard-Output-Defense") else "pass-through")
            )
            headers = {**rate_headers, "X-ModelGuard-Request-ID": request_id, "X-ModelGuard-Policy": policy_name}
            if not monitored_schema:
                headers["X-ModelGuard-Monitoring"] = "not-monitored-schema"
            else:
                headers["X-ModelGuard-Monitoring"] = "numeric-feature-vector"
            if monitor_result["alert"]:
                headers["X-ModelGuard-Monitor-Score"] = str(monitor_result["score"])
            if response_headers.get("Retry-After"):
                headers["Retry-After"] = response_headers["Retry-After"]
            if response_headers.get("X-ModelGuard-Output-Defense"):
                headers["X-ModelGuard-Output-Defense"] = response_headers["X-ModelGuard-Output-Defense"]
            self.send(status, response_body, mime=response_headers.get("Content-Type", "application/json"), extra_headers=headers)
            return

        if path == "/api/model/reset":
            try:
                with state_lock:
                    delete_deployed_model(MODEL_FILE, ONNX_FILE)
                    active_model = default_model
                    active_session = None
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
                if not ensure_model_guard(uploaded, session) and IS_PRODUCTION:
                    raise ValueError("upload requires a dedicated benign calibration entry for this model id")
                with state_lock:
                    raw_onnx_arg = (
                        base64.b64decode(data["onnx_base64"].strip())
                        if uploaded.get("format") == "modelguard.onnx.v1" and isinstance(data, dict)
                        else None
                    )
                    save_deployed_model(uploaded, INSTANCE_DIR, MODEL_FILE, ONNX_FILE, raw_onnx_bytes=raw_onnx_arg)
                    active_model = uploaded
                    active_session = session
                    _record_audit(str(uuid.uuid4())[:12], client, 200, "model_uploaded", model_id=uploaded["model_id"])
                self.send(200, {"ok": True, "model": model_summary(uploaded), "is_uploaded": True})
            except (ValueError, OSError) as exc:
                self.send(422, {"error": str(exc)})
            return

        if path == "/api/demo/run":
            allowed, remaining, retry_after = rate_check(f"copy-demo:{client}")
            if not allowed:
                self.send(429, {"error": "The demo is busy. Wait a moment and try again."}, extra_headers={"Retry-After": str(retry_after)})
                return
            try:
                result = run_isolated_copy_demo(data.get("scenario", ""))
                if not result["guard_active"]:
                    result["protection_on"] = None
                self.send(200, result)
            except ValueError as exc:
                self.send(422, {"error": str(exc)})
            except Exception:
                self.send(500, {"error": "The isolated copy test could not finish. Please try again."})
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
            if not self._operator_actor():
                return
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
            with state_lock:
                model_ref = active_model
                session_ref = active_session
            parity_rate_headers: dict[str, str] = {}
            parity_monitor: dict = {"alert": False, "score": 0.0, "reason": None}
            if isinstance(rows, list) and 0 < len(rows) <= 200:
                for row in rows:
                    allowed, remaining, reset_after = rate_check(client)
                    parity_rate_headers = {
                        "X-RateLimit-Limit": str(protected_rpm),
                        "X-RateLimit-Remaining": str(remaining),
                    }
                    if not allowed:
                        parity_rate_headers["Retry-After"] = str(reset_after)
                        with state_lock:
                            _record_audit(request_id, client, 429, "parity_throttled", detail="prediction budget exceeded")
                        self.send(429, {"error": "Parity prediction budget reached; no further model outputs were produced", "request_id": request_id, "policy_action": "throttled"}, extra_headers=parity_rate_headers)
                        return
                    features = row.get("features") if isinstance(row, dict) else None
                    if state["policy"]["pattern_detect"] and isinstance(features, list) and features and all(
                        isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
                        for value in features
                    ):
                        with state_lock:
                            parity_monitor = traffic_monitor.observe(
                                client,
                                [float(value) for value in features],
                                rpm_ratio=(protected_rpm - remaining) / max(1, protected_rpm),
                                model_id=model_ref["model_id"],
                            )
                            if parity_monitor["alert"]:
                                protected_stats["alerts"] += 1
                        if parity_monitor["alert"] and state["policy"].get("block_flagged"):
                            with state_lock:
                                protected_stats["blocked"] += 1
                                _record_audit(request_id, client, 429, "parity_blocked_by_pattern_monitor", detail=parity_monitor.get("reason"))
                            self.send(429, {"error": "Parity rows blocked by query-pattern protection; no model outputs were produced", "request_id": request_id, "policy_action": "blocked_by_pattern_monitor"}, extra_headers={**parity_rate_headers, "Retry-After": str(reset_after)})
                            return
            try:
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
                report["monitor_alert"] = bool(parity_monitor.get("alert"))
                report["monitor_score"] = parity_monitor.get("score", 0.0)
                if parity_monitor.get("reason"):
                    report["monitor_reason"] = parity_monitor["reason"]
                self.send(200, report, extra_headers=parity_rate_headers)
            except ValueError as exc:
                self.send(422, {"error": str(exc), "request_id": request_id})
            return

        if path == "/api/predict":
            request_id = str(uuid.uuid4())[:12]
            hold, expired_refs = guard_review_store.active_hold(client)
            if expired_refs:
                guard_registry.forget_references(expired_refs)
                with state_lock:
                    _record_audit(request_id, client, 200, "guard_hold_expired", detail="detector history cleared after hold expiry")
            if hold is not None:
                self.send(403, {"error": "This API client is on a temporary reversible review hold.",
                                "policy_action": "review_hold", "client_ref": hold["client_ref"],
                                "expires_at": hold["expires"]})
                return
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
            with state_lock:
                model_ref = active_model
                session_ref = active_session
            mon_result = {"alert": False, "score": 0.0, "reason": None, "unmonitored": True}
            if IS_PRODUCTION and not ensure_model_guard(model_ref, session_ref):
                self.send(503, {"error": "This model has no model-specific guard calibration."})
                return
            monitored_schema = (
                isinstance(x, list)
                and len(x) == len(model_ref.get("feature_names", []))
                and bool(x)
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) for v in x)
            )
            if state["policy"]["pattern_detect"] and monitored_schema:
                with state_lock:
                    rpm_ratio = (protected_rpm - remaining) / max(1, protected_rpm)
                    mon_result = traffic_monitor.observe(
                        client, [float(v) for v in x], rpm_ratio=rpm_ratio,
                        model_id=model_ref["model_id"],
                    )
                    if mon_result["alert"]:
                        protected_stats["alerts"] += 1
                        if state["policy"].get("block_flagged"):
                            protected_stats["blocked"] += 1
                            monitor_refs = guard_registry.references(
                                scope="api", client=client, model_id=model_ref["model_id"])
                            hold = guard_review_store.create_hold(
                                client, model_ref["model_id"], mon_result.get("reason") or "calibrated extraction signal",
                                expires_seconds=GUARD_HOLD_SECONDS, monitor_refs=monitor_refs)
                            _record_audit(request_id, client, 429, "blocked_by_pattern_monitor", model_id=model_ref["model_id"], detail=mon_result.get("reason"))
                            self.send(429, {"error": "A calibrated query-pattern signal triggered a temporary reversible review hold. It is not a finding of misuse.", "request_id": request_id, "policy_action": "review_hold", "client_ref": hold["client_ref"], "expires_at": hold["expires"], "monitor_signals": mon_result.get("signals", []), "retry_after_seconds": reset_after}, extra_headers={**rate_headers, "Retry-After": str(reset_after)})
                            return
            try:
                out = _infer_with_active(x, model_ref, session_ref)
            except ValueError as exc:
                with state_lock:
                    protected_stats["validation_errors"] += 1
                    _record_audit(request_id, client, 422, "validation_rejected", model_id=model_ref["model_id"], detail=str(exc))
                self.send(422, {"error": str(exc), "request_id": request_id, "policy_action": "validation_rejected"}, extra_headers=rate_headers)
                return
            output_defense_status = None
            if GATEWAY_PROBABILITY_FIELD and GATEWAY_PROBABILITY_FIELD in out:
                try:
                    out[GATEWAY_PROBABILITY_FIELD], output_defense_status = gateway_quantizer.apply(out[GATEWAY_PROBABILITY_FIELD])
                except ProbabilityVectorError as exc:
                    with state_lock:
                        protected_stats["alerts"] += 1
                        _record_audit(request_id, client, 502, "output_defense_schema_error", model_id=model_ref["model_id"], detail=str(exc))
                    self.send(502, {"error": "Model output did not satisfy the configured probability-vector defense contract", "request_id": request_id, "policy_action": "defense_schema_error"}, extra_headers=rate_headers)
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
                    detail=mon_result.get("reason") if mon_result["alert"] else (f"output_defense={output_defense_status}" if output_defense_status else None),
                )
            out.update({"request_id": request_id, "policy_action": action_label, "latency_ms": latency,
                        "monitoring_status": "active" if not mon_result.get("unmonitored", False) else "off"})
            if mon_result["alert"]:
                out["monitor_alert"] = {"score": mon_result["score"], "reason": mon_result["reason"]}
            if output_defense_status:
                rate_headers["X-ModelGuard-Output-Defense"] = "ordered-quantization"
            self.send(200, out, extra_headers=rate_headers)
            return

        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    default_host = "0.0.0.0" if (IS_PRODUCTION or os.environ.get("RENDER")) else "127.0.0.1"
    host = os.environ.get("MODELGUARD_HOST", "").strip() or default_host
    port = _parse_int_env("PORT", 8000, 1, 65535)
    mode = "production" if IS_PRODUCTION else "local-dev"
    print(
        f"ModelGuard ({mode}) ready on http://{host}:{port}. "
        f"ONNX Runtime: {'available' if ONNX_AVAILABLE else 'unavailable'}. "
        f"Text model: {'available' if TEXT_ADAPTER.is_available else 'unavailable'}. Health: /api/health",
        flush=True,
    )
    ThreadingHTTPServer((host, port), Handler).serve_forever()

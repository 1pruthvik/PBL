# ModelGuard Architecture Decision Records

**Last Updated:** 2026-12-09  
**Context:** Continuation of ModelGuard (*Detection and Prevention of Unauthorized AI Model Extraction and Replication*) to support real user-owned model intake, pass-through protection, original-vs-protected parity verification, honest extraction research, and accessible 3D explanation.

For prior Phase 1 baseline choices (`ADR-001` through `ADR-006`, covering synthetic tabular starting data, Python local backend, attack baselines, and static shell separation), note that the repository subsequently implemented a zero-dependency Python `ThreadingHTTPServer` in [`server.py`](../server.py) and `modelguard.linear.v1` JSON handoff. The records below update and extend those decisions based on verified research in [`research_notes.md`](research_notes.md).

---

## ADR-007 — Dual Safe Model Interchange: Constrained JSON (`modelguard.linear.v1`) + Constrained ONNX Runtime (`modelguard.onnx.v1` / `.onnx`)

- **Status:** Accepted (Implemented)
- **Context:** Currently [`server.py`](../server.py) supports only `modelguard.linear.v1` JSON (linear regression and binary logistic regression). Common ML models such as tree ensembles (`RandomForest`, `GradientBoosting`, `XGBoost`), multi-class classifiers, and neural networks cannot be expressed as a single linear dot product. Meanwhile, accepting `.pkl`, `.joblib`, `.pt`, or `.skops` files creates arbitrary code execution or Python-environment coupling risks.
- **Options Considered:**
  1. **Keep `modelguard.linear.v1` JSON only:** Zero dependencies and minimal attack surface, but excludes trees, ensembles, multi-class models, and neural networks.
  2. **Add Constrained ONNX Runtime (`onnx` + `onnxruntime` CPU-only) alongside `modelguard.linear.v1`:** Official scikit-learn docs classify ONNX as the most secure serving format without Python object reconstruction. Supports linear, tree/ensemble (`ai.onnx.ml`), multi-class, and neural models exported via `skl2onnx` or PyTorch ONNX export. Mitigates parser/DoS/path-leak risks via strict size cap, `load_external_data=False` + rejecting external tensor data, `onnx.checker.check_model`, domain/opset allowlist (`""`, `"ai.onnx"`, `"ai.onnx.ml"`), `CPUExecutionProvider` only, explicit tensor shape/dtype/finite validation, and companion metadata (`feature_names`, `task`, `output_name`, `class_names`).
  3. **Use `skops`, `safetensors`, or `pickle`/`joblib`:** `pickle`/`joblib` allow RCE; `skops` reconstructs Python objects and requires manual per-type trust auditing in a matching Python/sklearn version; `safetensors` stores weights without graph semantics.
- **Decision:** Adopt **Option 2** — preserve `modelguard.linear.v1` JSON AND add **constrained ONNX Runtime (`CPUExecutionProvider`)** for `.onnx` models paired with explicit metadata (either uploaded as a bounded JSON+base64/metadata bundle `modelguard.onnx.v1` or multipart/paired metadata with `.onnx`). Explicitly reject `.pkl`, `.pickle`, `.joblib`, `.cloudpickle`, `.pt`, `.pth`, `.skops`, and ONNX graphs with external data or custom operators.
- **Consequences & Parity Requirement:**
  - `onnx` and `onnxruntime` become explicit Python dependencies for ONNX intake; if unavailable, the server should still function cleanly for `modelguard.linear.v1` and clearly report ONNX runtime availability in `/api/model`.
  - Floating-point conversion (`float64` -> `float32`) in ONNX exports can cause small numerical differences; therefore every supported format must include an original-vs-protected parity test endpoint/workflow with stated tolerances (`rtol`/`atol` for regression/probabilities and exact label match for classification).

---

## ADR-008 — Local API Protection: Thread-Safe Per-Client Rate Limiting, Optional Bearer Auth, and Sanitized Telemetry

- **Status:** Accepted (Implemented, updating `ADR-002` to reflect `server.py`)
- **Context:** [`server.py`](../server.py) uses Python's `ThreadingHTTPServer`, which handles concurrent requests across threads, yet currently mutates `protected_windows` and `protected_stats` without synchronization, does not emit `Retry-After` on `429`, binds `0.0.0.0` by default (`MODELguard_HOST` casing typo), and lacks structured audit telemetry and input-dimension checks for multi-format models.
- **Options Considered:**
  1. **Harden the existing stdlib HTTP server:** Add `threading.Lock` around rate-limit state and stats, support `127.0.0.1` default host binding (`MODELGUARD_HOST` env var, keeping local sandbox usability), constant-time `hmac.compare_digest` bearer auth via `MODELGUARD_API_KEY`, configurable `MODELGUARD_RPM` and upload size limits with validation, `Retry-After` header on HTTP `429`, and sanitized in-memory audit events (no raw sensitive feature values logged by default).
  2. **Rewrite backend in FastAPI + Redis + OAuth2/JWT:** Adds substantial dependencies and external services for a single-user local lab without changing the threat model of local experiments.
- **Decision:** Adopt **Option 1** — keep the lightweight local Python server (`server.py`, or modularized Python modules under the repo) and harden concurrency, config validation, auth hygiene, HTTP `401`/`413`/`422`/`429` error contracts, and sanitized audit logging.
- **Consequences:** Clearly document that this is a local development protection wrapper — not production-hardened (no TLS, IdP, key rotation, or distributed rate-limit store across workers). Never return or embed `MODELGUARD_API_KEY` in frontend code or public status endpoints.

---

## ADR-009 — Benign-Calibrated Query Monitoring Isolated from Protected Pass-Through Inference

- **Status:** Accepted (Implemented, updating `ADR-004` and `ADR-005`)
- **Context:** The current extraction simulator (`POST /api/run`) uses a hardcoded strategy lookup (`{"random": 0.24, "adaptive": 0.66, "natural": 0.39}`) rather than measuring actual query statistics calibrated against benign traffic. Meanwhile, the user's protected prediction API (`POST /api/predict`) must remain pass-through (never perturbing or falsifying successful predictions).
- **Options Considered:**
  1. **Keep hardcoded strategy-name scoring:** Misleading for research because detection depends on knowing the attack strategy name rather than query behavior.
  2. **Benign-calibrated statistical baseline (windowed rate + PRADA-inspired nearest-neighbor inter-query distance / dispersion):** Clean-room tabular implementation inspired by Juuti et al. (2019), calibrated on held-out benign traffic sessions to set thresholds for a target false-positive rate (e.g., <= 5% benign FPR), reporting benign FPR, attack recall, and detection delay separately, while isolating extraction runs from the user's deployed model.
  3. **Output perturbation (`reverse_sigmoid`, `gaussian_noise`, Prediction Poisoning):** Alters model predictions, breaking pass-through fidelity.
- **Decision:** Adopt **Option 2** for monitoring evaluation and optional non-intrusive telemetry; keep **pass-through** inference on `/api/predict` (HTTP `401`/`422`/`429` on rejection, never fabricated predictions). Keep extraction experiments isolated to the dedicated research model unless the owner explicitly runs an authorized local test.
- **Consequences:** Explicitly document that adaptive low-rate and natural-distribution attackers can evade distance/rate monitors, and that a monitor alert is a risk signal rather than proof of malicious intent.

---

## ADR-010 — Accessible Native Research-Bench UI & Reduced-Motion Three.js Walkthrough

- **Status:** Accepted (Implemented, updating `ADR-006` and `docs/uiux-research.md`)
- **Context:** The repository has a distinctive editorial research-bench UI (`index.html`, `styles.css`, `app.js`) and a bundled Three.js protection walkthrough (`protection.html`, `protection-scene.js`, `vendor/protection-scene.bundle.js`).
- **Options Considered:**
  1. **Enhance existing native HTML/CSS/JS + Three.js bundle:** Add parity comparison UI (original vs protected outputs + tolerances + run ID), explicit model metadata (format, feature order, output schema, auth/rate-limit state), `prefers-reduced-motion` support + animation toggle in Three.js, WebGL unavailable fallback, non-3D textual walkthrough parity, keyboard navigation, and visible `:focus-visible` states.
  2. **Migrate UI to React/Next.js + component framework:** High rewrite cost, adds Node runtime coupling, and risks losing the cohesive research-bench design.
- **Decision:** Adopt **Option 1** — keep the native static frontend + local Three.js bundle, ensuring every displayed metric, request-path step, and parity result reflects real implemented behavior.
- **Consequences:** After editing `protection-scene.js`, rebuild `vendor/protection-scene.bundle.js` via `npm run build:3d` and verify accessibility (keyboard navigation, reduced motion, contrast, and no-WebGL fallback).

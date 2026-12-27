# ModelGuard prototype: implementation notes

## What is implemented

- **Protected Model Intake & Pass-Through API ([`modelguard_models.py`](../modelguard_models.py), [`server.py`](../server.py)):**
  - Supports data-only `modelguard.linear.v1` JSON (linear regression and binary logistic regression) and constrained `modelguard.onnx.v1` / `.onnx` artifacts running on `onnxruntime` `CPUExecutionProvider`.
  - Validates upload size (`MODELGUARD_MAX_MODEL_BYTES`), rejects pickle/ZIP magic bytes, runs `onnx.checker.check_model`, forbids `TensorProto.EXTERNAL` data, restricts domains to `""` / `"ai.onnx"` / `"ai.onnx.ml"`, forbids `Loop`/`Scan`, caps initializer element count, and smoke-tests finite outputs.
  - Persists active artifacts atomically under ignored [`instance/`](../.gitignore) and restores cleanly to the built-in synthetic teacher on reset.
  - Enforces thread-safe (`threading.Lock`) per-client RPM rate limits with `Retry-After` on `429`, optional `MODELGUARD_API_KEY` bearer authentication via `hmac.compare_digest`, input feature count/finiteness validation (`422`), sanitized `/api/audit` ring buffer (omitting raw features unless `MODELGUARD_LOG_FEATURES=true`), and `POST /api/parity` original-vs-protected verification.
- **Owner API Gateway (`POST /gateway/predict`, [`server.py`](../server.py)):** forwards exact JSON request bytes to the configured allow-listed owner inference endpoint, relays response status/body/content type unchanged on non-redirect responses, and adds request/rate headers plus sanitized audit metadata. Default upstream is the internal loopback mock. Optional server-side upstream bearer token is never passed to the client. Redirects are refused; non-loopback upstreams require HTTPS and an exact host allowlist.
  - Current contract is bounded synchronous JSON only. It does not support SSE/streaming, binary formats, provider-specific protocols, TLS termination, or distributed rate limiting.
- **Isolated Synthetic Extraction Benchmark ([`modelguard_monitor.py`](../modelguard_monitor.py)):**
  - Keeps the extraction research study isolated on the local 4-feature synthetic logistic regression teacher and fixed 500-row held-out evaluation split.
  - Replaces hardcoded strategy lookups with a clean-room benign-calibrated tabular monitor combining standardized benign-distribution shift, PRADA-inspired nearest-neighbor clustering, and observed query volume, calibrated on 20 held-out benign validation sessions and measured on 20 separate held-out benign test sessions (`5.0%` empirical benign FPR at `calibrated_threshold=0.0711`).
  - Evaluates `random`, `adaptive`, `natural`, and `low_rate` strategies, reporting teacher accuracy, substitute accuracy, substitute–teacher agreement, detection delay, benign FPR, and per-query latency separately.
- **Accessible Dashboard & 3D Walkthrough ([`index.html`](../index.html), [`app.js`](../app.js), [`protection.html`](../protection.html), [`protection-scene.js`](../protection-scene.js)):**
  - Displays format, feature order, model fingerprint, output schema, live policy status, prediction test form, parity comparison table, and sanitized audit log.
  - Protection walkthrough reflects the actual 5-step gate, honors `prefers-reduced-motion`, includes a Pause/Resume 3D Motion toggle, provides a WebGL-unavailable fallback, and preserves keyboard navigation and `:focus-visible` outlines.

## Phase 2 — HTTP-only extraction evaluation

[`scripts/eval_http_extraction.py`](../scripts/eval_http_extraction.py) provides a separate controlled benchmark using an authenticated, ephemeral localhost-only HTTP oracle trained on the scikit-learn Wine dataset. It supports four teacher/substitute estimator families, random/natural/adaptive query selection, labels-only versus class-probability outputs, optional ordered probability quantization with measured output-shift utility, disjoint holdout scoring, latency, and a data digest. The attack-side function communicates only over HTTP and the report excludes query rows. This does not replace or validate the older `/api/run` synthetic simulator; it measures extraction utility and cost, not defense effectiveness. See [`http-extraction-evaluation.md`](http-extraction-evaluation.md).

## Inspiration and reuse boundaries

The literature review references [Steal-ML](https://github.com/ftramer/Steal-ML), [PRADA](https://github.com/SSGAalto/prada-protecting-against-dnn-model-stealing-attacks) (Apache-2.0), [Knockoff Nets](https://github.com/tribhuvanesh/knockoffnets), and [ART](https://github.com/Trusted-AI/adversarial-robustness-toolbox) (MIT). ModelGuard does not vendor or copy code from those repositories; its tabular nearest-neighbor/distribution monitor is a clean-room adaptation scoped to tabular feature vectors.

## Important limits

- **Not production-hardened:** No TLS termination, external IdP, key rotation, or distributed rate-limit store across workers.
- **Extraction is not prevented:** Rate limits, bearer auth, and statistical monitors raise attacker cost and emit risk signals, but low-rate or natural-distribution query streams (as shown by `low_rate` in our benchmark) can remain below threshold while still training a substitute.
- **Monitor alerts are risk signals, not proof of intent:** A single threshold on synthetic data cannot establish universal real-world detection performance.
- **ONNX scope limits:** Models with multiple inputs, non-2D feature tensors, dynamic feature dimensions, string/image inputs, external weights, or custom operators are rejected.

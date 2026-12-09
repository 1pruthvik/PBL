# ModelGuard prototype: implementation notes

## What is implemented

- Locally trained binary logistic-regression teacher using a deterministic, generated four-feature dataset. No downloaded or real student records.
- A local prediction endpoint for the built-in synthetic teacher plus Model Intake for safe `modelguard.linear.v1` JSON artifacts. The handoff supports numeric linear regression and binary logistic regression with optional standardization; it never loads executable pickle/joblib files. Uploaded coefficients are persisted under ignored local `instance/` storage and can be restored to the demo model.
- Successful uploaded-model inference is pass-through: input values are validated and passed to the same declared linear/logistic function; prediction numbers are not perturbed. A per-client process-local request cap throttles over-limit requests instead of returning altered predictions. Optional bearer-key enforcement is enabled by `MODELGUARD_API_KEY` for upload, reset and inference routes.
- The stock-price JSON is a hand-written illustrative model for testing integration, not a trained forecasting model and not financial advice. Arbitrary PyTorch, tree, XGBoost, ONNX, custom preprocessing and multi-class artifacts remain unsupported by file intake.
- A JSON pass-through gateway (`POST /gateway/predict`) forwards exact request bytes to an explicitly allow-listed owner API and relays response bytes unchanged. The default upstream is a loopback-only mock backed by the current demo/uploaded model; non-loopback upstreams require explicit hostname allowlisting and HTTPS.
- The gateway uses a server-side upstream bearer token, optional client bearer auth, a per-client rate cap and latency/status telemetry. It supports synchronous JSON only—not streaming, binary payloads, provider-specific protocols or production-scale distributed policy state.
- A separate logistic-regression substitute fit from the teacher's API labels, evaluated against the same fixed held-out set used for teacher evaluation. This is a demonstration; future research should separate evaluation populations more carefully and add multiple seeds.
- The website runs attacks against only the local teacher and displays the run ID, query count, teacher accuracy, substitute accuracy and teacher agreement returned by the API.
- Toggleable confidence exposure, a simple session query cap and a simple query-strategy monitor. The monitor is deliberately a baseline and does not establish malicious intent or prevent all extraction.
- In-memory run/session state; restarting the server resets it. Results are not a durable experiment database.

## Inspiration and reuse boundaries

The existing literature review references public research implementations: [Steal-ML](https://github.com/ftramer/Steal-ML), [PRADA](https://github.com/SSGAalto/prada-protecting-against-dnn-model-stealing-attacks), [Knockoff Nets](https://github.com/tribhuvanesh/knockoffnets) and the [Adversarial Robustness Toolbox](https://github.com/Trusted-AI/adversarial-robustness-toolbox). This prototype does not vendor, import, or claim to reproduce their code. The code uses their research problem framing to motivate a locally controlled extraction loop and a query-monitoring/response-policy interface. The first implementation is intentionally a small, transparent tabular baseline; image-specific methods and defenses are not silently represented as implemented.

Before adopting code from any external project, verify its current license, supported input modality, dependencies, tests and threat-model fit; attribute and retain license notices as required. No external repository was cloned into this project.

## Important limits

- Generated data is fictional and is not evidence about student achievement.
- A single deterministic synthetic dataset, model family and random seed cannot support broad claims about real systems.
- The current detector is a simple heuristic—not PRADA, an Isolation Forest, a calibrated risk model, or a measured low-FPR production detector.
- Uploaded-model storage is local and durable, but the request limiter is process-local and not a secure multi-tenant/distributed limiter. Bearer-key auth is optional and operator-configured; the project has no identity provider, TLS configuration, key rotation, abuse-resistant audit store or internet deployment hardening.
- Confidence suppression, rate limits and monitoring can raise extraction costs, but do not make model extraction impossible.
- No watermark, deceptive output defense, probability calibration study, robust benign workload, benchmark comparison or production security review is implemented.

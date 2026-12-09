# AI Model Extraction: Detection and Prevention

A student research project about what can be learned from prediction queries to a machine-learning model, and how an API owner can detect or limit unauthorized replication.

## Run the local ModelGuard website and model

The website is connected to a locally trained logistic-regression teacher and a separately fitted substitute. The included server uses only Python's standard library and a reproducible synthetic student-outcome dataset; no student records or remote model APIs are used. The attack simulator queries this owned teacher, trains a substitute from returned labels, and evaluates teacher agreement on a held-out synthetic set. Each run has a run ID. The separate Protection Center page uses Three.js to visualize the gateway, policy checks, local model, and a guided walkthrough that triggers a real local experiment. This is a research prototype, not a production security system or a real student-risk tool.

From the repository root, run:

```bash
python server.py
```

Then open `http://localhost:8000`. The protection center is available at `/protection.html`. The service binds to all interfaces for the development preview; use it only in this sandbox or a trusted lab. It is not hardened for public internet deployment.

The Three.js scene source is `protection-scene.js`; the bundled browser module is `vendor/protection-scene.bundle.js`. Rebuild it after changes with `npm install && npm run build:3d`.

**Bring your own supported model:** use Model Intake to upload a safe JSON linear/logistic model. It is persisted locally (ignored by Git) and served at `/api/predict`. The protection wrapper validates inputs and rate-limits requests but returns successful predictions unchanged. See [`docs/model-handoff.md`](docs/model-handoff.md) for the schema, sklearn export guidance and parity-check requirements; [`examples/stock_price_linear.json`](examples/stock_price_linear.json) is an illustrative smoke-test model only, not a real market predictor.

Available local endpoints include `GET /api/model`, `POST /api/model/upload`, `POST /api/model/reset`, `POST /api/predict`, `GET /api/health`, and the extraction-study endpoints. Upload a `modelguard.linear.v1` JSON artifact in the Model Intake panel. The model is validated as data only, stored in the ignored local `instance/` folder, and survives a server restart. The format supports linear regression and binary logistic regression, with feature names, coefficients, intercept, and optional standardization vectors. Export coefficients from your own training pipeline; do not upload pickle/joblib files (they can execute code). Models outside this format, including arbitrary neural-network files, are not supported by this prototype.

`POST /api/predict` accepts the uploaded model's feature array in the declared order. For successful requests the inference values are passed through unchanged; the protection layer adds a per-client request cap (configurable with `MODELGUARD_RPM`, default 120 requests/minute), input validation, request IDs and basic latency telemetry. If the cap is exceeded, requests are throttled rather than returning fabricated predictions. Set `MODELGUARD_API_KEY` in the server environment to require a bearer key for upload, reset and inference; paste it into the Model Intake key field for browser use. Without the environment variable, local API calls are unauthenticated for easier classroom demos. The demo has no production identity provider or multi-instance limiter and does not guarantee prevention of model extraction. Keep it private to a trusted lab; do not expose it to the public internet.

## API gateway mode for large owner-hosted models

Large production models should remain in their existing inference runtime; ModelGuard should sit in front of the model owner's API, not upload multi-gigabyte weights into this demo process. `POST /gateway/predict` forwards the original JSON request bytes to an explicitly configured upstream and returns the upstream response body unchanged on success. ModelGuard adds access control, per-client request throttling, request IDs and sanitized latency/status telemetry. It never edits a successful prediction. The built-in upstream is a loopback-only mock that calls the active local demo model.

Configuration:
- `MODELGUARD_UPSTREAM_URL`: owner's authorized JSON prediction endpoint. If unset, the internal loopback demo is used.
- `MODELGUARD_UPSTREAM_HOSTS`: comma-separated exact hostname allowlist; defaults to loopback names. Remote owner endpoints must use HTTPS and be deliberately allowlisted.
- `MODELGUARD_UPSTREAM_TOKEN`: optional server-side bearer secret sent to the upstream; never exposed to the browser or logs.
- `MODELGUARD_UPSTREAM_TIMEOUT`, `MODELGUARD_MAX_REQUEST_BYTES`, `MODELGUARD_MAX_RESPONSE_BYTES`: limits for the blocking JSON proxy. Streaming/SSE and binary multipart APIs are not supported yet.

The upstream must be an API the operator owns or is explicitly authorized to use. This gateway is not a way to wrap or query arbitrary third-party services. Configure `MODELGUARD_API_KEY` for client authentication and use TLS at the deployment edge. The built-in gateway is synchronous and single-process; validate throughput and concurrency under the owner's own infrastructure before deployment.

**Ethics:** all extraction experiments must target this project's own local model or an explicitly authorized environment. Do not use third-party prediction APIs or real student records. Synthetic results must not be presented as evidence about actual students.

## Start here

- **[Project overview image](docs/project-understanding.png)** — the project in one picture.
- **[Project brief and literature review](docs/literature-review.md)** — beginner explanation, white-box vs black-box, teacher/substitute models, 10 core papers, defense comparison, research gaps, proposed methodology, metrics, dataset and architecture.
- Editable vector source for the image: [`docs/project-understanding.svg`](docs/project-understanding.svg).

## One-sentence explanation

A caller can use a model's prediction API as a teacher: collect input–output examples and train a substitute model to imitate its behaviour, without seeing its source code, weights or original training data. This project measures that risk using a model and local API we own, then evaluates query monitoring and API protections.

## Safe project boundary

All attack simulations must use a student-developed model and a locally hosted API, or an explicitly authorized test environment. Begin with generated data; do not use real student records or query third-party services.

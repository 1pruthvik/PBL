# AI Model Extraction: Detection and Prevention

A student research prototype studying what can be learned from prediction queries to a machine-learning model, and how an API owner can wrap an owned model with access, rate, schema, and monitoring controls while preserving original prediction behavior.

## Run the local ModelGuard website and server

From the repository root, run:

```bash
python server.py
```

By default, the local server binds `127.0.0.1:8000` (open `http://localhost:8000`; the 3D request-path walkthrough is at `/protection.html`).

Optional environment variables (validated on startup):
- `MODELGUARD_HOST`: bind host (default `127.0.0.1`)
- `PORT`: TCP port `1..65535` (default `8000`)
- `MODELGUARD_API_KEY`: optional bearer key required on model upload/reset, protected prediction, gateway, parity, audit, and the extraction research state/run/reset endpoints (never embedded in browser code or returned by status endpoints)
- `MODELGUARD_ADMIN_KEY`: separate operator bearer key for account review and policy changes (`/api/admin/*`, `POST /api/policy`); active admin-role sessions are also accepted. Keep it server-side only.
- `MODELGUARD_ACCOUNT_DAILY_QUERIES`, `MODELGUARD_ACCOUNT_MINUTE_QUERIES`: per-account demo limits (defaults 40 per rolling 24 hours and 12 per minute); `MODELGUARD_ORIGIN_DAILY_QUERIES` configures a separate, larger shared-origin cap (default 200/day) and `MODELGUARD_MODEL_DAILY_QUERIES` a global per-model cap (default 10,000/day). Only a hashed source reference is persisted.
- `MODELGUARD_TRUST_PROXY=true` only enables proxy identity resolution when the direct socket peer matches a CIDR in `MODELGUARD_TRUSTED_PROXIES`; leave unset/false if the application is not behind a controlled proxy.
- `MODELGUARD_COOKIE_SECURE`: set `true` when served through HTTPS to mark account session cookies Secure (default `false` for local HTTP demo only)
- `MODELGUARD_RPM`: per-client requests-per-minute cap `1..6000` (default `120`)
- `MODELGUARD_MAX_MODEL_BYTES`: max upload size in bytes `10000..20000000` (default `5000000`)
- `MODELGUARD_MAX_FEATURES`: max feature count `1..1024` (default `128`)
- `MODELGUARD_LOG_FEATURES`: `"true"`/`"false"` — omit raw feature vectors in `/api/audit` by default (`false`)
- `MODELGUARD_UPSTREAM_URL`: owner-controlled JSON inference endpoint (default: loopback mock)
- `MODELGUARD_UPSTREAM_HOSTS`: exact upstream hostname allowlist (default: loopback hosts only)
- `MODELGUARD_UPSTREAM_TOKEN`: optional server-side bearer credential for the upstream
- `MODELGUARD_UPSTREAM_TIMEOUT`, `MODELGUARD_MAX_REQUEST_BYTES`, `MODELGUARD_MAX_RESPONSE_BYTES`: validated synchronous JSON gateway limits
- Optional classification response policy: `MODELGUARD_PROBABILITY_FIELD` enables ordered, bounded L1 quantization on a named top-level probability array; configure `MODELGUARD_QUANTIZATION_EPSILON` (`0..2`) and `MODELGUARD_QUANTIZER_MAX_CENTROIDS` (bounded memory). Optionally seed it from trusted owner-generated probability vectors using `MODELGUARD_CALIBRATION_FILE`. Disabled by default; requires a correctly identified class-probability vector. This is ModelGuard-S-inspired, not the full paper implementation or a guarantee against extraction.

The Three.js scene source is [`protection-scene.js`](protection-scene.js); the bundled browser module is [`vendor/protection-scene.bundle.js`](vendor/protection-scene.bundle.js). Rebuild after 3D edits with:

```bash
npm ci && npm run build:3d
```

## Supported model formats & pass-through parity

ModelGuard supports two safe, data/graph-declarative formats and rejects executable Python deserialization formats:
- **`modelguard.linear.v1` JSON:** linear regression and binary logistic regression with optional `feature_means` and `feature_scales`.
- **Constrained ONNX (`modelguard.onnx.v1` JSON or raw `.onnx`):** validated with `onnx.checker.check_model`, restricted to standard `""` / `"ai.onnx"` / `"ai.onnx.ml"` domains (no `Loop`/`Scan`, no external tensor data, no custom ops), and executed via `onnxruntime` `CPUExecutionProvider`.
- **Rejected:** `.pkl`, `.pickle`, `.joblib`, `.cloudpickle`, `.pt`, `.pth`, `.skops`, and standalone `.safetensors`.

By default, `POST /api/predict` performs **pass-through inference**. If `MODELGUARD_PROBABILITY_FIELD` is explicitly configured, valid probability arrays on that endpoint are also quantized. Use `POST /api/parity` (or the UI **Original vs Protected Parity Check** panel) with reference test rows from your training environment to measure exact label matches and numeric `max_abs_diff` / `mean_abs_diff` within stated `rtol`/`atol` tolerances.

The included [`examples/stock_price_linear.json`](examples/stock_price_linear.json) and [`examples/stock_price_linear_parity.json`](examples/stock_price_linear_parity.json) are **illustrative smoke-test fixtures only**, not trained on real market data and not financial advice.

## Large owner-hosted models: API gateway

A large model should remain in its existing private serving runtime; the gateway does not need to receive or store its weights. `POST /gateway/predict` forwards requests to an owner-configured, exact-host-allowlisted endpoint. By default it relays successful responses unchanged. Owners may explicitly enable an experimental, model-aware response defense for a top-level classification probability array; see [`docs/api-gateway.md`](docs/api-gateway.md). An internal loopback mock is the default for local testing.

Remote upstreams require HTTPS and explicit `MODELGUARD_UPSTREAM_HOSTS` allowlisting. `MODELGUARD_UPSTREAM_TOKEN` is sent only server-to-server and is not returned by status endpoints. Do not configure an arbitrary third-party service. This first gateway supports synchronous JSON only—not SSE/streaming, binary/multipart payloads, or provider-specific chat formats. See [`docs/api-gateway.md`](docs/api-gateway.md).

## Demo user accounts and model catalog

Open `/account.html` (also linked from the main navigation) to create a local demo account, sign in, and try two examples: a synthetic student-outcome classifier and an illustrative price formula. The latter is not trained market data or financial advice. The portal does not expose owner-uploaded private models.

Account data is stored in `instance/accounts.sqlite3` (ignored by Git). Passwords are scrypt-hashed, session tokens are stored as hashes in the database, and model feature values are not written to account records. Demo accounts are not email-verified; this is not proof that a user is a genuine person. Limits are stored atomically in SQLite on this single host. A basic repeated/tightly clustered input monitor can put an account into a reversible `review` hold; this can produce false alarms and is not proof of extraction. An operator can inspect accounts and restore/review/suspend access only when `MODELGUARD_ADMIN_KEY` is configured. Operator endpoints must not be exposed without a protected deployment boundary.

This is a local prototype, not a production identity or billing service: no email verification, password reset, MFA, distributed database/quota service, customer-level model entitlements, or formal appeal workflow is provided. Use HTTPS and set `MODELGUARD_COOKIE_SECURE=true` outside localhost. Do not treat the demo monitor as an automatic accusation or permanent-ban system. See [`docs/account-portal.md`](docs/account-portal.md) for data handling, routes, operator controls, and limitations.

## Isolated extraction study & monitoring

The existing UI study (`GET /api/state`, `POST /api/run`, `POST /api/policy`, `POST /api/reset`) remains an isolated synthetic demo and its numbers are not the API-only benchmark. A separate reproducible local-only benchmark is available as [`scripts/eval_http_extraction.py`](scripts/eval_http_extraction.py): it trains an owned teacher on scikit-learn's licensed Wine dataset and exposes predictions only through a temporary authenticated loopback HTTP API. It reports substitute fidelity and task quality on a disjoint holdout, compares label-only and probability responses, measures utility shifts from ordered probability quantization, and includes a research-only sequential monitor calibrated on benign query sequences, with recommendations that never enforce a block. The monitor can be evaluated across multiple UCI sources with [`scripts/eval_sequential_monitor_datasets.py`](scripts/eval_sequential_monitor_datasets.py). Owner-keyed behavioral fingerprint evaluation is provided separately in [`scripts/eval_http_fingerprint.py`](scripts/eval_http_fingerprint.py); it is corroborative evidence, not proof of ownership. See [`docs/http-extraction-evaluation.md`](docs/http-extraction-evaluation.md) and [`docs/model-fingerprinting.md`](docs/model-fingerprinting.md) for protocols and limitations. Do not attack third-party endpoints or interpret this controlled benchmark as evidence of defense effectiveness.

## Local endpoints

- `GET /api/health` — liveness and ONNX Runtime availability
- `GET /api/gateway/status` — safe upstream mode and request limits (never the URL or secrets)
- `POST /gateway/predict` — owner API pass-through with bearer auth, per-client request limiting, exact response body, and sanitized audit event
- `GET /api/model` — active model metadata, feature order, output schema, persistence, and protection settings (never exposes secrets)
- `POST /api/model/upload` — deploy `modelguard.linear.v1` JSON, `modelguard.onnx.v1` JSON, or `application/octet-stream` `.onnx`
- `POST /api/model/reset` — restore built-in synthetic demo teacher and delete persisted `instance/` files
- `POST /api/predict` — protected pass-through inference (`401` invalid auth, `422` invalid features, `429` + `Retry-After` when throttled by RPM or optional `block_flagged` pattern monitor)
- `POST /api/parity` — original-vs-protected parity check on supplied reference rows
- `GET /api/audit` — sanitized recent protected API telemetry (in-memory ring buffer)
- `GET /api/state`, `POST /api/run`, `POST /api/policy`, `POST /api/reset` — isolated synthetic extraction study
- `/api/account/*` — local demo registration/login/logout, model catalog, account usage/events, and demo prediction; see [`docs/account-portal.md`](docs/account-portal.md)
- `/api/admin/accounts`, `/api/admin/account-status` — operator account review, enabled only when `MODELGUARD_ADMIN_KEY` is set

## Export any model safely (`export_model.py`)

Use [`export_model.py`](export_model.py) in your trusted Python training environment to convert owned scikit-learn (`LinearRegression`, `LogisticRegression`, `StandardScaler` pipelines, or `skl2onnx`-supported trees/ensembles) or PyTorch `nn.Module` models into safe `.onnx` / `modelguard.linear.v1` artifacts plus a matching `*_parity.json` file. To generate an illustrative PyTorch ONNX smoke-test bundle:

```bash
python export_model.py --demo-pytorch-stock
```

## Tests

The full test suite includes offline exporter tests that need scikit-learn and PyTorch. These are development-only dependencies and are not installed by the web service's `requirements.txt`.

```bash
# Full local test suite
python -m pip install --no-cache-dir -r requirements-dev.txt
python -m unittest discover -s tests -v
```

For the website/runtime environment only, install `requirements.txt`. Install `requirements-dev.txt` only when running the complete local test suite or PyTorch/scikit-learn exporter examples.

## Security boundary & documentation

- **Not production-hardened:** No TLS termination, external identity provider, key rotation, or distributed rate-limit store across processes. Do not expose the local server to the public internet.
- **Does not prevent all extraction:** Rate caps, bearer auth, experimental monitoring, and optional probability quantization raise extraction cost and surface signals, but cannot guarantee extraction is impossible. In our Stage 4 synthetic benchmark, slow natural-looking queries and diverse systematic sweeps evaded the experimental text monitor.
- **Docs:** [`docs/PROJECT_CONTEXT.md`](docs/PROJECT_CONTEXT.md) · [`docs/operations-and-security.md`](docs/operations-and-security.md) · [`docs/stage4-evaluation.md`](docs/stage4-evaluation.md) · [`docs/account-portal.md`](docs/account-portal.md) · [`docs/api-gateway.md`](docs/api-gateway.md) · [`docs/decisions.md`](docs/decisions.md) · [`docs/model-handoff.md`](docs/model-handoff.md) · [`docs/implementation-notes.md`](docs/implementation-notes.md) · [`docs/literature-review.md`](docs/literature-review.md)
- **Stage 4 evaluation:** `python eval_distilbert_stage4.py` (uses synthetic sentences and optional local DistilBERT ONNX weights under `MODELGUARD_MODEL_STORE`).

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
- `MODELGUARD_API_KEY`: optional bearer key required on `POST /api/model/upload`, `POST /api/model/reset`, `POST /api/predict`, `POST /api/parity`, and `GET /api/audit` (never embedded in browser code or returned by status endpoints)
- `MODELGUARD_RPM`: per-client requests-per-minute cap `1..6000` (default `120`)
- `MODELGUARD_MAX_MODEL_BYTES`: max upload size in bytes `10000..20000000` (default `5000000`)
- `MODELGUARD_MAX_FEATURES`: max feature count `1..1024` (default `128`)
- `MODELGUARD_LOG_FEATURES`: `"true"`/`"false"` — omit raw feature vectors in `/api/audit` by default (`false`)

The Three.js scene source is [`protection-scene.js`](protection-scene.js); the bundled browser module is [`vendor/protection-scene.bundle.js`](vendor/protection-scene.bundle.js). Rebuild after 3D edits with:

```bash
npm ci && npm run build:3d
```

## Supported model formats & pass-through parity

ModelGuard supports two safe, data/graph-declarative formats and rejects executable Python deserialization formats:
- **`modelguard.linear.v1` JSON:** linear regression and binary logistic regression with optional `feature_means` and `feature_scales`.
- **Constrained ONNX (`modelguard.onnx.v1` JSON or raw `.onnx`):** validated with `onnx.checker.check_model`, restricted to standard `""` / `"ai.onnx"` / `"ai.onnx.ml"` domains (no `Loop`/`Scan`, no external tensor data, no custom ops), and executed via `onnxruntime` `CPUExecutionProvider`.
- **Rejected:** `.pkl`, `.pickle`, `.joblib`, `.cloudpickle`, `.pt`, `.pth`, `.skops`, and standalone `.safetensors`.

For valid requests, `POST /api/predict` performs **pass-through inference** (no output rounding or perturbation). Use `POST /api/parity` (or the UI **Original vs Protected Parity Check** panel) with reference test rows from your training environment to measure exact label matches and numeric `max_abs_diff` / `mean_abs_diff` within stated `rtol`/`atol` tolerances.

The included [`examples/stock_price_linear.json`](examples/stock_price_linear.json) and [`examples/stock_price_linear_parity.json`](examples/stock_price_linear_parity.json) are **illustrative smoke-test fixtures only**, not trained on real market data and not financial advice.

## Isolated extraction study & monitoring

The extraction study (`GET /api/state`, `POST /api/run`, `POST /api/policy`, `POST /api/reset`) runs **only** against the project's isolated synthetic 4-feature logistic regression teacher and held-out synthetic split—never against your uploaded model. It evaluates random, adaptive uncertainty, natural-like, and low-rate natural probing strategies using a benign-calibrated input-distance/rate monitor, reporting teacher accuracy, substitute accuracy, substitute–teacher agreement, held-out benign false-positive rate, detection delay, and per-query latency separately under each run ID.

## Local endpoints

- `GET /api/health` — liveness and ONNX Runtime availability
- `GET /api/model` — active model metadata, feature order, output schema, persistence, and protection settings (never exposes secrets)
- `POST /api/model/upload` — deploy `modelguard.linear.v1` JSON, `modelguard.onnx.v1` JSON, or `application/octet-stream` `.onnx`
- `POST /api/model/reset` — restore built-in synthetic demo teacher and delete persisted `instance/` files
- `POST /api/predict` — protected pass-through inference (`401` invalid auth, `422` invalid features, `429` + `Retry-After` when throttled by RPM or optional `block_flagged` pattern monitor)
- `POST /api/parity` — original-vs-protected parity check on supplied reference rows
- `GET /api/audit` — sanitized recent protected API telemetry (in-memory ring buffer)
- `GET /api/state`, `POST /api/run`, `POST /api/policy`, `POST /api/reset` — isolated synthetic extraction study

## Export any model safely (`export_model.py`)

Use [`export_model.py`](export_model.py) in your trusted Python training environment to convert owned scikit-learn (`LinearRegression`, `LogisticRegression`, `StandardScaler` pipelines, or `skl2onnx`-supported trees/ensembles) or PyTorch `nn.Module` models into safe `.onnx` / `modelguard.linear.v1` artifacts plus a matching `*_parity.json` file. To generate an illustrative PyTorch ONNX smoke-test bundle:

```bash
python export_model.py --demo-pytorch-stock
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## Security boundary & documentation

- **Not production-hardened:** No TLS termination, external identity provider, key rotation, or distributed rate-limit store across processes. Do not expose the local server to the public internet.
- **Does not prevent all extraction:** Rate caps, bearer auth, and benign-calibrated monitoring raise extraction cost and surface signals, but low-rate or natural-distribution queries can remain below detection thresholds.
- **Docs:** [`docs/research_notes.md`](docs/research_notes.md) · [`docs/decisions.md`](docs/decisions.md) · [`docs/model-handoff.md`](docs/model-handoff.md) · [`docs/implementation-notes.md`](docs/implementation-notes.md) · [`docs/literature-review.md`](docs/literature-review.md)

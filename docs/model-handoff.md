# Upload, Protect, and Verify a Model

ModelGuard's Model Intake accepts two safe formats and never deserializes Python pickle/joblib objects:

1. **`modelguard.linear.v1` JSON** — linear regression and binary logistic regression with optional `feature_means` and `feature_scales`.
2. **Constrained ONNX (`modelguard.onnx.v1` JSON or raw `.onnx`)** — linear models, decision trees, tree ensembles (`ai.onnx.ml`), multi-class classifiers, and feedforward neural networks executed on CPU via `onnxruntime` (`CPUExecutionProvider`).

Uploaded models are validated and persisted under the ignored [`instance/`](../.gitignore) directory (`instance/deployed_model.json` and, for ONNX, `instance/deployed_model.onnx`), surviving local server restarts. `Restore demo teacher` (`POST /api/model/reset`) deletes those persisted files and switches back to the built-in synthetic student-outcome classifier.

## Unsupported formats

The server and UI reject `.pkl`, `.pickle`, `.joblib`, `.cloudpickle`, `.pt`, `.pth`, `.skops`, and standalone `.safetensors` files, as well as ONNX graphs containing:
- External tensor data references (`TensorProto.EXTERNAL` / `external_data`)
- Custom operator domains outside `""`, `"ai.onnx"`, and `"ai.onnx.ml"`
- Unbounded control-flow ops (`Loop`, `Scan`)
- Missing/non-2D `[batch, N]` numeric inputs or non-finite smoke-test outputs

## Pass-through inference & error behavior

For authorized, within-limit, valid inputs, `POST /api/predict` validates feature count, exact ordering, and finiteness (`NaN`/`Inf`/boolean rejected with HTTP `422`), then executes the declared linear/logistic or ONNX Runtime graph without modifying inputs or perturbing outputs.
- **HTTP `401`**: Missing or invalid `Authorization: Bearer ...` token when `MODELGUARD_API_KEY` is set.
- **HTTP `429`**: Per-client rate limit exceeded (`Retry-After` header included; no fabricated prediction returned).
- **HTTP `422`**: Input feature length, type, or finiteness error.

Response metadata (`request_id`, `policy_action`, `latency_ms`, `model_id`) is kept separate from `prediction` (and `score` / `probabilities` when the model exposes probability outputs).

## Examples

### 1. Illustrative linear regression fixture

[`examples/stock_price_linear.json`](../examples/stock_price_linear.json) and [`examples/stock_price_linear_parity.json`](../examples/stock_price_linear_parity.json) are illustrative smoke-test fixtures (not market data or financial advice):

```bash
export MODELGUARD_API_KEY='your-private-lab-key'
python server.py

curl -X POST http://localhost:8000/api/model/upload \
  -H "Authorization: Bearer $MODELGUARD_API_KEY" \
  -H "Content-Type: application/json" \
  --data-binary @examples/stock_price_linear.json

curl -X POST http://localhost:8000/api/predict \
  -H "Authorization: Bearer $MODELGUARD_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"features":[150,152,148,50]}'
```

### 2. Exporting a scikit-learn model to ONNX & running parity

Export only a model you own in a trusted Python environment (for example with `skl2onnx.to_onnx`), generate a parity reference file from the original model's predictions, upload the `.onnx` file in the Model Intake UI (or via `POST /api/model/upload` with `Content-Type: application/octet-stream`), and run **Original vs Protected Parity Check** (`POST /api/parity`) with your chosen `rtol`/`atol` (e.g., `1e-5` for float32 ONNX conversions).

```bash
curl -X POST http://localhost:8000/api/model/upload \
  -H "Authorization: Bearer $MODELGUARD_API_KEY" \
  -H "Content-Type: application/octet-stream" \
  -H "X-Model-Name: My Owned ONNX Model" \
  -H "X-Model-Task: regression" \
  -H "X-Feature-Names: f0,f1,f2,f3" \
  --data-binary @my_model.onnx
```

## How parity is measured

`POST /api/parity` evaluates each reference row through the exact protected inference function (`_infer_with_active`) and compares against `expected_prediction` (and `expected_score` when provided):
- **Regression / vector outputs:** passes when `abs(actual - expected) <= atol + rtol * abs(expected)` for every value; reports `max_abs_diff` and `mean_abs_diff`.
- **Classification outputs:** checks exact label equality (`actual_prediction == expected_prediction`) and, when `expected_score` is provided, numeric tolerance on `score`.
- Every check returns a unique `parity_run_id`, `model_id`, pass/fail counts, and row-level discrepancies.

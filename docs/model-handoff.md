# Upload and protect a model

The Model Intake panel accepts **data-only `modelguard.linear.v1` JSON**. It never deserializes Python objects. Pickle/joblib files are intentionally unsupported because loading arbitrary pickle can execute code. The uploaded artifact is validated and saved under the ignored local `instance/` directory; it becomes the active model served by `POST /api/predict` and remains active after a local server restart. `Restore demo teacher` switches back to the built-in student-outcome classifier and deletes the deployed JSON file.

## Supported model functions

- Linear regression: `y = intercept + sum(coef[i] * ((x[i] - mean[i]) / scale[i]))`.
- Binary logistic regression: the same linear score passed through the logistic sigmoid; output includes the binary prediction and score.
- Up to 128 numeric features, optional standardization vectors and a suggested example input for the UI.

For successful requests, the policy wrapper does not modify model features or prediction values. It validates the feature vector, enforces the per-client request limit and attaches request/latency metadata. Over-limit requests are rejected with HTTP 429 rather than receiving fabricated values. The API response carries the model prediction in `prediction` (or `label` for the built-in teacher); clients should read that field and ignore ModelGuard metadata. Network overhead can add latency; no model-accuracy change is intended.

## Example

The repository includes [`examples/stock_price_linear.json`](../examples/stock_price_linear.json). Its coefficients are illustrative only and are not trained on market data, a forecast, or financial advice.

Upload the model in the UI or use the local API. If the server starts with `MODELGUARD_API_KEY`, add the bearer header shown below (the server does not invent or expose a key):

```bash
export MODELGUARD_API_KEY='your-private-lab-key'
python server.py
curl -X POST http://localhost:8000/api/model/upload \
  -H "Authorization: Bearer $MODELGUARD_API_KEY" \
  -H 'Content-Type: application/json' \
  --data-binary @examples/stock_price_linear.json

curl -X POST http://localhost:8000/api/predict \
  -H "Authorization: Bearer $MODELGUARD_API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"features":[150,152,148,50]}'
```

A client uses its own feature order as declared by `feature_names`; the endpoint takes `features` in that exact order. `GET /api/model` returns the active model's metadata and its input field order. Do not expose the development server to public networks. It has no production identity provider, TLS termination or distributed rate-limit store.

## Export from a trusted scikit-learn linear pipeline

Only export a model you trained or have permission to use. Inspect the exact pipeline before exporting. For a `StandardScaler` followed by `LinearRegression` or binary `LogisticRegression`, copy `coef_`, `intercept_`, `mean_` and `scale_` into the corresponding JSON fields. For a model without scaling, use zero means and unit scales. Preserve feature order and target units. For logistic regression, only binary classes are supported. Do not upload the `.pkl` or `.joblib` file; extract its numeric parameters in your trusted Python environment and serialize the safe JSON schema instead.

This interface does not support neural networks, tree ensembles, custom preprocessing, categorical encoders, multi-class classification, or arbitrary executable model code. Those require a separately reviewed adapter and an explicit parity test against the original local inference function.

## Parity check before use

Before relying on the wrapper, compare a representative set of input rows between the original model in its training environment and `POST /api/predict`. For each row, compare the `prediction` value to the original output within a declared numeric tolerance; for binary classification, compare both predicted class and score. Record the model fingerprint and input order. The current example is a format/integration smoke test, not a real-world model validation suite.

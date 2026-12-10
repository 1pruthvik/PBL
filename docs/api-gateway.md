# ModelGuard API gateway (JSON pass-through)

## Why the gateway exists

A large model should ordinarily stay loaded in its owner's existing serving process. ModelGuard does not need to receive or store the weights to protect an API boundary. The owner routes authorized client traffic through ModelGuard, which performs checks before forwarding the request to the owner's private inference endpoint.

```text
Owner's client ── JSON request ──> ModelGuard gateway ──> Owner's model API
Owner's client <── unchanged response ─ ModelGuard gateway <── model response
                                      ├─ auth / per-client RPM
                                      ├─ request-size and JSON checks
                                      └─ sanitized latency / status audit
```

This repository includes a loopback mock upstream for a self-contained integration test. It can instead forward to an explicitly allow-listed owner API. A real deployment requires the model owner to route requests through this layer; ModelGuard cannot protect an API it does not control.

## Contract

- `POST /gateway/predict` accepts a JSON object and forwards the original request bytes with `Content-Type: application/json`.
- The gateway uses its configured upstream token, not an incoming caller `Authorization` header, when authenticating to the upstream.
- In the default configuration, successful responses retain the upstream HTTP status, response bytes and content type. ModelGuard adds request/policy headers without modifying the prediction body.
- Optional model-aware response defense: if `MODELGUARD_PROBABILITY_FIELD` names a top-level JSON array of class probabilities, the gateway applies bounded, class-conditional ordered L1 quantization inspired by ModelGuard-S. It preserves the argmax and bounds each replacement by `MODELGUARD_QUANTIZATION_EPSILON` (L1 distance on the returned probability vector); it is not the full USENIX ModelGuard-S implementation and is not a formal guarantee against functional extraction. Malformed responses fail closed with 502; reaching the bounded centroid cap passes outputs through unchanged. Per-request mode is indicated by a response header; exact quantizer status is kept in sanitized audit metadata rather than exposed in the public status endpoint.
- If authentication, input-size, rate-limit, upstream availability or response-size checks fail, the gateway returns an explicit error. It does not synthesize predictions.
- `GET /api/gateway/status` returns safe configuration status only; it does not disclose the upstream URL, API key or token.

## Owner endpoint configuration

Use environment variables; do not commit tokens or internal endpoint credentials:

```bash
MODELGUARD_API_KEY='client-to-gateway-secret' \
MODELGUARD_UPSTREAM_URL='https://inference.example.internal/v1/predict' \
MODELGUARD_UPSTREAM_HOSTS='inference.example.internal' \
MODELGUARD_UPSTREAM_TOKEN='gateway-to-model-service-secret' \
MODELGUARD_PROBABILITY_FIELD='probabilities' \
MODELGUARD_QUANTIZATION_EPSILON='0.05' \
python server.py
```

The remote hostname must exactly match the configured allowlist and use HTTPS. The server refuses an unlisted host. Loopback HTTP is permitted for the built-in demo. Redirects are not followed. The upstream token is never sent to browsers and should be rotated by the deployment owner. Secrets shown above are example names only—never use these literal example values. The optional calibration file is owner-supplied trusted model outputs, formatted as a JSON array of probability arrays (for example `[[0.8,0.2],[0.7,0.3]]`); keep it out of source control if sensitive. It is bounded to 20 MB/100000 vectors and loaded only at startup. Without it, the quantizer learns first-seen centroids online, which is weaker and has not been validated against adaptive attacks.

Caller example:

```bash
curl -X POST http://localhost:8000/gateway/predict \
  -H 'Authorization: Bearer <client-to-gateway-secret>' \
  -H 'Content-Type: application/json' \
  -d '{"features":[150,152,148,50]}'
```

## Scope and non-goals

The demo proxy currently supports bounded JSON request/response bodies and synchronous HTTP/HTTPS. It does not support streaming/SSE, binary/multipart payloads, provider-specific tool calling, distributed rate limiting, TLS termination, an identity provider, or high-throughput production serving. Those require adapters and load tests against the owner's authorized staging system. For an LLM API, preserving a streamed response and its protocol semantics is a separate engineering requirement; do not disable streaming silently or claim compatibility until tested.

The limiter helps control query volume; it cannot guarantee model extraction is impossible. Benign traffic must be profiled and thresholds calibrated before using behavioral detection to block clients. With quantization disabled, successful output bodies pass through unchanged; with it enabled, only the configured probability array can change. Refusal/throttling is explicit and measurable.

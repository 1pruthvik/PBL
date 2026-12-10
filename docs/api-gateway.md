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
- Successful responses retain the upstream HTTP status, response bytes and content type. ModelGuard adds request/policy headers without modifying the prediction body.
- If authentication, input-size, rate-limit, upstream availability or response-size checks fail, the gateway returns an explicit error. It does not synthesize or perturb predictions.
- `GET /api/gateway/status` returns safe configuration status only; it does not disclose the upstream URL, API key or token.

## Owner endpoint configuration

Use environment variables; do not commit tokens or internal endpoint credentials:

```bash
MODELGUARD_API_KEY='client-to-gateway-secret' \
MODELGUARD_UPSTREAM_URL='https://inference.example.internal/v1/predict' \
MODELGUARD_UPSTREAM_HOSTS='inference.example.internal' \
MODELGUARD_UPSTREAM_TOKEN='gateway-to-model-service-secret' \
python server.py
```

The remote hostname must exactly match the configured allowlist and use HTTPS. The server refuses an unlisted host. Loopback HTTP is permitted for the built-in demo. Redirects are not followed. The upstream token is never sent to browsers and should be rotated by the deployment owner. Secrets shown above are example names only—never use these literal example values.

Caller example:

```bash
curl -X POST http://localhost:8000/gateway/predict \
  -H 'Authorization: Bearer <client-to-gateway-secret>' \
  -H 'Content-Type: application/json' \
  -d '{"features":[150,152,148,50]}'
```

## Scope and non-goals

The demo proxy currently supports bounded JSON request/response bodies and synchronous HTTP/HTTPS. It does not support streaming/SSE, binary/multipart payloads, provider-specific tool calling, distributed rate limiting, TLS termination, an identity provider, or high-throughput production serving. Those require adapters and load tests against the owner's authorized staging system. For an LLM API, preserving a streamed response and its protocol semantics is a separate engineering requirement; do not disable streaming silently or claim compatibility until tested.

The limiter helps control query volume; it cannot guarantee model extraction is impossible. Benign traffic must be profiled and thresholds calibrated before using behavioral detection to block clients. A successful output is not modified; refusal/throttling is explicit and measurable.

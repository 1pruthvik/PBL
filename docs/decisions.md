

## ADR-011 — Put a bounded pass-through gateway in front of owner-hosted inference APIs

- **Status:** Accepted (prototype implemented)
- **Context:** Multi-gigabyte models should stay in their existing inference runtime; uploading full weights to the ModelGuard research server is neither necessary nor supported. The owner must route their own authorized client traffic through the gateway for protection to apply.
- **Decision:** Add `POST /gateway/predict` as a synchronous JSON reverse-proxy path. Default to a loopback mock for demos. For an owner endpoint, require an exact `MODELGUARD_UPSTREAM_HOSTS` allowlist, HTTPS for non-loopback hosts, no redirects, bounded request/response sizes, optional server-side upstream bearer credentials, optional client auth, and the existing per-client rate limit. Relay upstream status/body/content type without changing successful prediction bytes; attach separate ModelGuard headers and sanitized audit events. Never send gateway secrets to the browser.
- **Rejected:** Loading large model weights into the gateway, accepting arbitrary upstream URLs, following redirects, forwarding caller authorization to the model API, silently perturbing outputs, or allowing an unconfigured third-party endpoint.
- **Limitations:** This implementation is a blocking JSON proxy; it does not support SSE/streaming, binary/multipart, provider-specific protocols or distributed rate limiting. Behavior monitoring remains model/schema-dependent; the synthetic tabular monitor is not a universal detector for remote owner APIs. The owner must test and authorize the integration.

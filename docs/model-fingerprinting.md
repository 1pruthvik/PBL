# Owner-keyed behavioral fingerprint evaluation

`scripts/eval_http_fingerprint.py` is a controlled ownership-evidence experiment, not a watermarking system. It generates deterministic feature probes from an owner-held secret using HMAC-SHA-256, sends probes to an owner model, a candidate model, and a separate baseline using authenticated localhost HTTP, and reports observed prediction agreement with a binomial interval. Challenge vectors and the key are never written to the report.

## Reproduce privately

Use the development environment and set a private, random key of at least 32 bytes. Do not pass it on a command line or commit it:

```bash
export MODELGUARD_FINGERPRINT_KEY="<private random value of at least 32 bytes>"
python scripts/eval_http_fingerprint.py --owner random_forest --candidate logistic \
  --challenges 64 --seed 37 --output instance/evaluation/fingerprint.json
```

The report includes a commitment digest so a separately protected record can later be tied to the same probe set. With no key configured, an ephemeral key is generated and the output states that the probe sequence is not reproducible from the report. The report never includes challenge inputs or the secret key.

## Interpretation and limits

- Agreement is **corroborative behavioral evidence only**. High agreement does not prove copying, authorship, access, or legal ownership. The report deliberately contains no pass/fail verdict.
- The reported exact binomial interval uses an independent-trials assumption; generated feature probes and classifier predictions may be correlated. Treat it as a descriptive uncertainty aid, not a court-ready confidence claim.
- The included run trains simple local classifiers on Wine. It is not a watermark embedded into a production model, does not establish resistance to model adaptation, and has no external validation.
- Protect the key and any external evidence record with access controls. Do not store raw challenge values in Git, web roots, or ordinary reports.
- This tool cannot contact a remote endpoint: it uses `LocalOracle` instances bound to loopback and the common HTTP client rejects non-loopback destinations.

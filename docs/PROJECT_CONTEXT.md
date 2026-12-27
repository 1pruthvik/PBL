# ModelGuard Project Context

Last updated: 2026-12-27

## Project Goal & Honest Security Limits

This student project reduces the risk of **functional model extraction** through an online ML model API by layering authentication, authorization, atomic quotas, output minimization, experimental monitoring, graduated reversible responses, and human operator review.

**Honest security boundary:** These controls can make model extraction harder, costlier, or more visible, but they **cannot guarantee that extraction is impossible**. An account or email string does not prove identity or intent, and a detection score does not prove extraction. Automated responses must remain reversible and must never permanently ban an account solely from a heuristic score.

## Current Architecture

- **Web & API server:** [server.py](../server.py) — Python `ThreadingHTTPServer` bound to `127.0.0.1:8000` by default.
- **Database:** Single local SQLite source of truth (`MODELGUARD_DB_PATH`, default `instance/accounts.sqlite3`, ignored by Git), managed by [modelguard_accounts.py](../modelguard_accounts.py) at **schema version 2** (Argon2id + legacy `scrypt` re-hash, RBAC `user`/`model_owner`/`admin`, DB model catalog & access grants, graduated risk state, `operator_actions` audit trail, `appeal_requests`, session revocation on `suspended`/`active`, retention helpers).
- **Tabular models:** Safe `modelguard.linear.v1` JSON and constrained CPU-only ONNX (`modelguard_models.py`).
- **Text model adapter (Stage 3):** [modelguard_text_adapter.py](../modelguard_text_adapter.py) — validated CPU-only text-to-ONNX adapter (`distilbert/distilbert-base-uncased-finetuned-sst-2-english`, pinned SHA `714eb0fa89d2f80546fda750413ed43d93601a13`, `apache-2.0`) stored outside the repo at `D:\modelguard-models\distilbert-sst2-onnx\`.
- **Experimental text monitor (Stage 4):** [modelguard_text_monitor.py](../modelguard_text_monitor.py) — in-memory only, resets on restart, ephemeral HMAC digests/shingles (no raw text retained, no numeric clustering on text). Defaults: `MODELGUARD_TEXT_WARN_SCORE=0.32`, `MODELGUARD_TEXT_THROTTLE_SCORE=0.351`, `MODELGUARD_TEXT_REVIEW_SCORE=0.431`, **`MODELGUARD_TEXT_CROSS_ACCOUNT=false`**.
- **Optional output defense:** `OrderedProbabilityQuantizer` in [modelguard_output_defense.py](../modelguard_output_defense.py) (opt-in via `MODELGUARD_PROBABILITY_FIELD`).

## Stage 4 & 5 Summary

- **Stage 1–5 completed** on active branch `pruthvik` (uncommitted locally, not pushed/merged).
- Docs: [docs/stage4-evaluation.md](stage4-evaluation.md) and [docs/operations-and-security.md](operations-and-security.md).
- **Stage 4 caveats (explicitly carried into Stage 5):**
  - Cross-account matching defaults to **`false`** (25% benign warn/throttle observed on shared synthetic frames when enabled).
  - Observed `0/20` false alarms on held-out synthetic benign sessions carries an exact Clopper-Pearson 95% upper bound of **`13.9%`** FPR — too small to establish a low real-world FPR.
  - Known missed detections: `slow_queries` (`0/10`) and diverse `systematic_coverage` (`0/10`).
  - Both the 6-sentence smoke test and 40-sentence check of the quantizer measure **utility and CPU latency only** — not extraction resistance.
- **No secrets are required** for local Stages 2–5. Deferred for public deployment: `DATABASE_URL` (PostgreSQL), `SMTP_*` (email verification/resets), `HF_TOKEN` (only for gated models).

## Test Results

- Final full suite (`python -m unittest discover -s tests -v`): pending verification below.

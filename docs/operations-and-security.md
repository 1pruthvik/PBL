# Stage 5 — Security, Hardening & Operations Guide

Last updated: 2026-12-27

> **Prototype status:** ModelGuard is a local student research prototype, **not** a production-hardened public service. Do **not** expose the default HTTP `ThreadingHTTPServer` directly to the public internet.

## 1. Deployment Boundary & Local-Only vs Production Settings

| Setting | Local Dev Default | Public / Production Requirement |
| --- | --- | --- |
| `MODELGUARD_HOST` | `127.0.0.1` | Bind behind a TLS-terminating reverse proxy (Nginx, Caddy, cloud ALB) |
| `MODELGUARD_COOKIE_SECURE` | `false` *(local HTTP only)* | **`true`** (HTTPS only) |
| `MODELGUARD_API_KEY` | empty *(open local demo)* | Strong random secret from a secret manager (rotate periodically) |
| `MODELGUARD_ADMIN_KEY` | empty *(admin role sessions only)* | Prefer individual `admin` role accounts with MFA/SSO; avoid shared keys |
| `MODELGUARD_DB_PATH` | `instance/accounts.sqlite3` | Assess PostgreSQL (`DATABASE_URL`) for multi-replica deployments |
| `MODELGUARD_MODEL_STORE` | `D:\modelguard-models\` | Protected read-only volume or private object store outside Git/DB/web root |
| `MODELGUARD_TEXT_CROSS_ACCOUNT` | `false` | Keep `false` unless calibrated on real traffic (25% benign warn/throttle observed on shared synthetic frames) |
| `MODELGUARD_PROBABILITY_FIELD` | empty *(pass-through)* | Opt-in only for a known probability-vector JSON schema after utility/adaptive evaluation |
| `MODELGUARD_LOG_FEATURES` | `false` | Keep `false` by default to avoid persisting raw inputs |

## 2. Database Schema, Migrations & Retention

- Single SQLite source of truth at `MODELGUARD_DB_PATH` (default `instance/accounts.sqlite3`, ignored by Git).
- Account prediction quotas are transactional across accounts sharing an observed source address; `account_queries` stores only a SHA-256 source reference, not the raw IP. This is a single-host anti-Sybil friction, not identity proof, and distributed clients/proxy configuration can evade it.
- **Versioned migrations** tracked in `schema_migrations` (`v1` baseline → `v2` Argon2id + roles + DB model catalog & grants + risk state + operator audit + appeals).
- **Password hashing:** Argon2id (`argon2-cffi==25.1.0`) for all new accounts; legacy `scrypt` hashes transparently upgrade to Argon2id after a successful login.
- **Data stored vs NOT stored:**
  - *Stored:* account name/email/role/status/risk state, Argon2id PHC hash, SHA-256 session-token digests (12h expiry), query timestamps + `model_id`, account/operator audit events, appeal text, model metadata (revision, license, storage reference).
  - *NOT stored:* plaintext passwords, raw session tokens, raw text prompts, tabular feature vectors (unless `MODELGUARD_LOG_FEATURES=true`), model weights.
- **Retention cleanup (manual/scheduled):** Run periodically via cron/Task Scheduler:
  ```bash
  python -c "from modelguard_accounts import AccountStore; s = AccountStore('instance/accounts.sqlite3'); print('expired_sessions:', s.prune_expired_sessions()); print('pruned:', s.prune_old_records(query_days=90, event_days=180))"
  ```

## 3. Experimental Monitor Behavior & Limitations

Both `ProtectedTrafficMonitor` (numeric vectors) and `TextTrafficMonitor` (text digests/shingles) are **experimental**, **in-memory only**, and **reset on server restart**:
- `TextTrafficMonitor` generates a fresh ephemeral 32-byte HMAC key on every process start; digests cannot be correlated across restarts or reversed to raw text.
- **Known missed detections:** In [Stage 4 evaluation](stage4-evaluation.md), `slow_queries` (`0/10`) and diverse `systematic_coverage` (`0/10`) stayed below threshold.
- **False-positive uncertainty:** `0/20` flags on synthetic held-out benign sessions corresponds to an exact Clopper-Pearson 95% upper bound of **`13.9%`** FPR. Do **not** treat `0/20` as proof of a reliably low real-world FPR.
- **Reversible actions only:** Automated responses are limited to `warn`, `throttle` (reduced per-minute limit), and reversible `review` holds. **Never** permanently ban an account automatically from a heuristic score.
- **Output quantizer:** The 6-sentence smoke test and 40-sentence check measured **utility and CPU latency only** — not extraction resistance.

## 4. Operator Actions, Appeals & Audit Trail

- Protected endpoints (`/api/admin/*`) accept an active `admin` session (or `model_owner` for `/api/admin/models` and `/api/admin/model-access`), or optional `MODELGUARD_ADMIN_KEY` bearer fallback. Cookie-authenticated operator calls are CSRF-checked via `Origin` / `Sec-Fetch-Site`.
- Every status change, role change, model-grant update, session revocation, and appeal resolution writes an immutable entry to `operator_actions` with `actor_id`, `actor_label`, `prior_value`, `new_value`, `reason`, and timestamp.
- Setting an account to `suspended` **immediately revokes all active sessions**; restoring to `active` also revokes old sessions, resets `risk_level='normal'`, and clears the user's in-memory monitor windows.
- Users in `review` or `suspended` status can submit review requests via `POST /api/account/appeal` (and view their status via `GET /api/account/appeals`).

## 5. Backups, Restore & Migration Safety

- **SQLite online backup (safe while running):**
  ```bash
  python -c "import sqlite3; src=sqlite3.connect('instance/accounts.sqlite3'); dst=sqlite3.connect('instance/backup.sqlite3'); src.backup(dst); dst.close(); src.close()"
  ```
- **Restore:** Stop `server.py`, verify the backup with `PRAGMA integrity_check;`, copy into place at `MODELGUARD_DB_PATH`, restart `server.py` (pending migrations run idempotently on startup).
- **Production migration path:** For multi-replica public hosting, move to PostgreSQL (`DATABASE_URL`) using Alembic or versioned SQL migrations, plus Redis or DB-backed sliding windows so monitoring and rate limits survive restarts and scale across workers.

## 6. Safe Health Check & Incident-Response Checklist

- `GET /api/health` returns only `ok`, `scope`, `onnx_available`, `onnxruntime_version`, and `text_model_available` — **no secrets, no prompts, no private model details, and no internal file paths**.
- **If an extraction campaign or credential leak is suspected:**
  1. Rotate `MODELGUARD_API_KEY`, `MODELGUARD_ADMIN_KEY`, and any `MODELGUARD_UPSTREAM_TOKEN` immediately; restart the server to refresh ephemeral HMAC keys and clear in-memory caches.
  2. Review `/api/admin/audit`, `/api/admin/accounts`, and `/api/admin/appeals` for correlated bursts or anomalous quota consumption.
  3. Move affected accounts to reversible `review` hold (or `suspended` with documented reason, which revokes all active sessions immediately).
  4. Verify external model weights against `MODELGUARD_MANIFEST.json` SHA-256 digests.
  5. Preserve sanitized logs and notify affected users of any false-positive hold along with the appeal path.
  6. Never describe ModelGuard as guaranteeing extraction is impossible: these controls raise cost and visibility only.

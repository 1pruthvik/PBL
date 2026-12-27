# Demo account portal: implementation and limits

Open `/account.html` from the local ModelGuard site. The link is also in the main navigation.

## What the portal does

- Lets a person create a local account and sign in with an email and password.
- Shows two demo entries: a synthetic student-outcome classifier and an illustrative price formula. The price example is not trained market data or financial advice.
- Lets a signed-in account submit features to those demo models.
- Applies SQLite-backed rolling 24-hour and one-minute request limits per account. Defaults are 40 per rolling day and 12 per minute; set `MODELGUARD_ACCOUNT_DAILY_QUERIES` and `MODELGUARD_ACCOUNT_MINUTE_QUERIES` to change them. A distinct shared-origin cap defaults to 200/day (`MODELGUARD_ORIGIN_DAILY_QUERIES`, must be at least the account cap), and a global model cap defaults to 10,000/day (`MODELGUARD_MODEL_DAILY_QUERIES`). Only a hashed source reference is persisted.
- Uses an in-memory input-pattern monitor. High repeated or tightly clustered query patterns can place an account in a reversible `review` hold. An alert is not proof of extraction and may be a false positive.
- Provides an operator review queue. With `MODELGUARD_ADMIN_KEY` configured on the server, an operator can set an account to `active`, `review`, or `suspended`. Restoring to active clears that account's sessions, so it must sign in again.

The public portal does **not** expose owner-uploaded private models. Account demo predictions use the built-in synthetic classifier and the public illustrative linear formula. This avoids accidentally exposing a private model someone uploaded to the original owner workspace.

## API routes

- `GET /api/account/models` — public demo catalog; no private uploaded model details.
- `POST /api/account/register` — create a demo account; starts an HttpOnly, SameSite session.
- `POST /api/account/login` — sign in; session expires after 12 hours.
- `POST /api/account/logout` — revoke the current session.
- `GET /api/account/me` — signed-in profile and recent quota usage.
- `GET /api/account/events` — the current account's authentication/review events; no prompt or feature history.
- `POST /api/account/predict` — run a prediction on an allowlisted demo model; authentication and account budget required.
- `GET /api/admin/accounts` — operator-only account list, requires `Authorization: Bearer <MODELGUARD_ADMIN_KEY>`.
- `POST /api/admin/account-status` — operator-only status change; JSON fields `account_id`, `status` (`active`, `review`, or `suspended`), and optional `note`.

## Data and security notes

The local SQLite file is `instance/accounts.sqlite3` and is ignored by Git. Passwords are hashed with scrypt and random salts. Session tokens are random and only their SHA-256 digests are stored. The account usage ledger stores account ID, model ID, and query time; it does not store submitted feature values or their fingerprints. The short-lived detector keeps a small sliding window of numeric features in process memory only.

Login and registration are rate limited per source address in memory. Account sessions are sent in HttpOnly, SameSite=Strict cookies. For HTTPS deployment, set `MODELGUARD_COOKIE_SECURE=true`; do not expose the default HTTP development server to the public internet.

## Not production-ready

- There is no email confirmation, identity verification, MFA, password reset, external identity provider, or customer-support workflow. An email string does not prove a person is genuine.
- The operator key is shared; there are no individual moderator roles or moderator audit identities.
- SQLite budgets work for this single host. They are not a distributed quota service for multiple server replicas.
- The review heuristic is simple and not calibrated for real customer behavior. It can flag legitimate repeated use. It should create a reversible review, not a permanent accusation or automatic final ban.
- No formal data-retention settings, account deletion interface, appeal process, terms acceptance, or privacy/legal review is implemented.
- The demos and their outputs do not establish resistance to model extraction. Evaluate on models and data the team owns before making effectiveness claims.

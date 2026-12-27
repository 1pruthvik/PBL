# ModelGuard: AI Model Extraction — Detection, Limits, and Protection

**A beginner-friendly, end-to-end project guide**
**Report date:** 9 December 2026
**Project type:** Student research prototype and local web demonstration
**Source of truth:** this repository's code, tests, and documentation

> **Plain-language summary:** ModelGuard is a small website and Python service for learning how an online machine-learning model can be copied by repeatedly asking it questions. It also demonstrates practical controls—access checks, request limits, model validation, monitoring, and optional output changes—that can make some extraction attempts harder or easier to notice. It does **not** guarantee that copying is impossible, and an alert is not proof of wrongdoing.

## How to use this report

Read Sections 1–5 for the story and the system picture. Sections 6–12 explain the models, server, browser pages, routes, and data. Sections 13–17 show setup and worked examples. The final sections summarize test evidence, limitations, a glossary, and a repository map. Diagrams are conceptual maps of the code; they are not claims of production scale.

## 1. The project in one minute

A machine-learning model takes input and returns a prediction. If a service exposes that behavior through an API, a person may send many carefully chosen inputs, record the answers, and train another model to imitate it. This is called **functional model extraction** or **model stealing**. The original model file need not be stolen: its input/output behavior can itself reveal useful information.

ModelGuard places a server-controlled checkpoint in front of an owned model API. It can check authorization, request size and schema, apply rate limits, execute a validated local model or forward JSON to an allow-listed upstream, and record limited operational metadata. Experimental monitors look for some repeated or systematic query patterns. A separate, isolated research demo illustrates a student building a substitute model from an oracle's answers.

The key design rule is honesty: **the service can raise cost and visibility; it cannot promise to stop every copy.** Legitimate use can look unusual, and a slow or diverse extraction attempt can look ordinary.

### At-a-glance

| Question | Short answer |
|---|---|
| What problem is studied? | How much a model's behavior can be learned through prediction queries, and which API-layer controls can reduce or expose some risks. |
| Who is it for? | Students, instructors, and developers who want a local, inspectable demonstration—not a turnkey public security product. |
| What can a visitor do? | Explore the home explanation, run an isolated copy test, sign in to try demo models, inspect developer tools, and read Help. |
| What can an owner do? | Validate supported model artifacts, upload/restore an example, check output parity, inspect gateway status and audit metadata, and run controlled research experiments. |
| What must not be inferred? | An alert does not prove extraction; no control makes extraction impossible; demo numbers do not prove real-world defense effectiveness. |

## 2. Basics: the concepts behind the project

### 2.1 What is a model?

A trained machine-learning model is a function that maps an input to an output. For example, a classifier may map a row of measurements to `pass` or `at risk`; a sentiment model may map a sentence to `positive` or `negative`; a regressor may map numbers to another number. The model's learned parameters are often called its **weights**. The weights are not the only valuable thing: its behavior can also be commercially sensitive.

### 2.2 What is an API?

An **API** is a defined way for one program to ask another program for work. A prediction API commonly receives JSON, checks it, runs inference, and returns JSON. The calling program does not need to know how the model was trained.

### 2.3 What is model extraction?

Suppose the owner can be queried as an **oracle**: input goes in; an answer comes out. An attacker can collect input/answer pairs and fit a **substitute** model. The substitute need not have the same internal structure. It is a copy in the practical sense if it behaves similarly on the inputs that matter.

A high agreement score on a small test set means only that the two systems agreed on that test set. It is not proof that the substitute is identical, that the owner's model was compromised, or that the attack will generalize.

### 2.4 Why common defenses are incomplete

- Authentication identifies a credential, not necessarily a real person or their intent.
- Rate limits slow high-volume queries but may be bypassed by time, accounts, or distributed sources.
- Monitoring detects only patterns its features and thresholds can recognize.
- Hiding extra confidence/probability values may reduce information, but it also changes the response contract and may not stop copying from labels alone.
- Probability quantization can reduce repeated disclosure for a specifically identified probability array, but it is opt-in, bounded, and experimental here.

The defense layers are friction and evidence—not a mathematical guarantee.

## 3. A picture of the problem

[[FIGURE:extraction]]

**How to read it:** each oracle query is a labeled example for the substitute. More queries can improve a substitute, but the usefulness depends on query selection, model behavior, domain, labels, and evaluation data. The diagram explains the research question; it does not state that every model can be copied with a fixed number of questions.

## 4. What ModelGuard is—and is not

### It is

- A **local-first prototype** with a Python `ThreadingHTTPServer`, plain HTML/CSS/JavaScript, and browser-side pages.
- A **safe model handoff** for a small allowlist of declarative linear JSON and constrained ONNX formats.
- A **JSON gateway** that can forward authorized requests to a loopback mock or a specifically allow-listed owner endpoint.
- A **demo account portal** with SQLite-backed sessions, quotas, a public demo-model catalog, review controls, and operator actions.
- A **research bench** for controlled extraction and monitoring experiments on data and models included for the project.
- A teaching interface that separates the regular visitor journey from developer/operator controls.

### It is not

- A general-purpose hosted ML platform, model marketplace, identity provider, billing system, or multi-tenant production deployment.
- A loader for arbitrary model files or Python pickle/joblib objects.
- A guarantee against model stealing, a proof of ownership, a person-identification system, or an automatic cheating verdict.
- A live audit of any third-party model. Evaluate only models and endpoints that the operator owns or is authorized to test.
- A formal security certification or a substitute for threat modeling, penetration testing, legal review, and production operations.

## 5. Top-to-bottom architecture

[[FIGURE:architecture]]

### Layer 1 — Browser pages

The browser serves static, same-origin pages. The UI uses plain JavaScript and builds dynamic text with DOM text APIs rather than trusting model/user strings as HTML. `site-nav.js` provides shared navigation and reads health status. Page-specific scripts handle the home, copy test, account portal, and developer workspace. A Three.js scene is a visual aid; the non-3D steps and API demo remain the actual explanation.

### Layer 2 — HTTP application (`server.py`)

`server.py` is the route boundary and application coordinator. It serves the static-file allowlist and JSON APIs, authenticates protected calls, validates request shapes, applies quotas/rate limits, dispatches model evaluation, serializes explicit success/error responses, and returns safe health/status data. The default development server is not an Internet-facing production stack.

### Layer 3 — Model and policy modules

Separate modules keep model loading, account storage, monitoring, gateway behavior, text adapters, and output defense distinct. This is helpful for tests and review: a prediction route should not need to deserialize an unsafe artifact or trust browser-provided claims.

### Layer 4 — Local or owner-controlled inference

Small supported models can run locally through safe evaluators. For a large model, the gateway can send bounded JSON to an owner-configured upstream without storing its weights. The owner must actually route traffic through ModelGuard; an API outside that path is outside this prototype's control.

### Layer 5 — Persistence and transient state

SQLite stores account/session digests, quota events, model catalog metadata, review requests, and operator audit entries. Uploaded model files live in the ignored `instance/` directory. Some traffic monitors use bounded in-memory windows and reset when the server process restarts. These storage boundaries are different; “not stored in the account database” does not mean “never present in process memory.”

## 6. The request lifecycle

[[FIGURE:request]]

1. A browser or client sends a request to a same-origin endpoint.
2. The server parses a bounded request and checks authentication where required.
3. It checks the route, selected model, input type/shape, finite values, access grant, and applicable query budget.
4. The server may consult an experimental monitor. A monitor signal can warn, slow, or place a demo account into a reversible review state, depending on the route and policy.
5. If allowed, inference runs locally or is forwarded to the configured upstream.
6. The server returns the actual model result, or an explicit HTTP error. It must not invent a prediction for a rejected request.
7. Sanitized request metadata may be retained. Optional probability-field quantization can be applied only when explicitly configured for that schema.

**Important:** gateway state and account-portal state have different authentication, budgets, and storage behavior. Do not assume one page's limits or claims automatically apply to every route.

## 7. The website, page by page

The main navigation contains five destinations. Their jobs are intentionally separate.

| Page | Primary job | What a first-time visitor sees |
|---|---|---|
| **Home** (`/`) | Understand the central question and choose a next step. | Plain-language explanation of query-based copying, a server-confirmed protection status, and a link to the guided copy test. |
| **Copy test** (`/protection.html`) | Compare an isolated example with protection on and off. | Step-by-step model/context, asker scenario, run progress, answered counts, outcomes, and limits. The server must report guard status before protected comparisons are enabled. |
| **Try a model** (`/account.html`) | Sign in and submit one input to an available demo model. | Registration/login, server-driven model catalog and ranges, result, remaining quota, account state, activity, appeal/review features, and owner controls when available. |
| **My models** (`/models.html`) | Work with supported model files and developer/operator tools. | Upload/restore, metadata, direct inference, parity check, audit log, separate credentials, and a distinct isolated research bench. The UI does not claim that every model format is supported. |
| **Help** (`/help.html`) | Explain what the demo does, what happened, and what its limits are. | Local request-flow explanation, everyday/repeated examples, non-3D explanation, technical details, motion control, and common questions. |

### Key interaction distinction

The account portal's demo catalog is deliberately public-demo-only: it does not expose owner-uploaded private models. The developer workspace and the built-in research copy test are separate activities. The isolated practice test does not turn the user's uploaded model into a target.

## 8. The five most important components

| Component | Responsibility | Plain-language analogy |
|---|---|---|
| `server.py` | Routes, request checks, model selection, health/status, safe static-file serving. | Reception desk that directs and checks each request. |
| `modelguard_models.py` | Validate and execute supported linear JSON / constrained ONNX models; parity helpers. | A file inspector plus a carefully restricted calculator. |
| `modelguard_accounts.py` | Account persistence, password/session handling, catalog/grants, quotas, review/audit records. | A small local membership ledger. |
| `modelguard_student_data.py` + `modelguard_monitor.py` | Dataset partitions, baseline/model metrics, research simulation and numeric monitoring. | A controlled lab bench, not a real school assessment. |
| `modelguard_text_monitor.py` + `modelguard_text_adapter.py` | Optional local text inference integration and ephemeral pattern signals. | A specialized adapter that can operate only when separately installed model weights are available. |
| `modelguard_output_defense.py` | Optional bounded probability-vector quantization. | A narrowly scoped response filter for a known probability field. |
| `modelguard_fingerprint.py` | Owner-keyed behavioral fingerprinting tools and evaluation. | Corroborative comparison, not proof of ownership. |
| `protection-scene.js` | Three-dimensional request-flow illustration. | A visual teaching prop; not the enforcement layer. |

## 9. Models, datasets, and metrics

### 9.1 Included demonstrations

1. **Student pass example:** a small binary classifier using four input fields: age, study-time category, prior class failures, and absences. The displayed fields, integer bounds, and example values come from the server's catalog/schema. The UI sends named values; the server validates them and transforms them using the project's training-partition bounds. It is an educational illustration, not an assessment of a real student.
2. **Sample price formula:** a tiny linear arithmetic fixture with fields `open_price`, `high_price`, `low_price`, and `volume_millions`. It is not trained market data, is not a financial predictor, and is not financial advice.
3. **Optional text classifiers:** catalog adapters for sentiment/financial sentiment/emotion classification, backed by pinned external ONNX model files when installed. Those weights are not assumed to be present in the repository or in this test environment.

### 9.2 Student example: read the numbers honestly

The server exposes this demo's held-out metrics. In the recorded project run, accuracy was **82.5%** on **80** held-out rows, while the always-guess-pass baseline reached **85.0%** accuracy. Balanced accuracy was **52.0%** and macro-F1 was **51.4%**. The UI discloses that the model scored below the simple baseline.

This comparison matters because accuracy can hide class imbalance: if most examples are passes, always predicting pass can look “accurate” while being poor at recognizing the smaller class. Balanced accuracy averages class-specific recall; macro-F1 averages the F1 score for each class equally. Neither score makes a small, historical, held-out student dataset suitable for decisions about actual students. The example excludes final-grade fields G1 and G2 from model inputs to avoid target leakage.

Dataset attribution and license details are recorded in the repository's research documentation. Reproduce claims only from the versioned dataset/split and exact metric implementation; do not generalize the sample figures to a different population.

### 9.3 What parity means

A **parity check** compares outputs from the protected inference path with reference outputs generated by the owner's original model. For numeric values it checks configured absolute/relative tolerance; for classification it checks exact label agreement and optional score tolerance. Passing parity indicates the tested rows matched under that test contract. It does not prove identical behavior over all inputs, better security, or model quality.

## 10. Safe model intake and inference

### Supported handoff formats

- **`modelguard.linear.v1` JSON:** declarative linear regression or binary logistic model values and feature order.
- **Constrained ONNX:** validated graph for CPU inference with `onnxruntime`; the implementation restricts operators/domains and rejects unsafe/unbounded patterns or external tensor data.
- **Rejected executable formats:** pickle, joblib, cloudpickle, PyTorch `.pt`/`.pth`, and other listed executable/unsupported formats. The server does not load arbitrary Python object serialization.

### What validation checks

The server checks size, format, feature count/order, numeric finite values, graph constraints, and a test/smoke evaluation. A rejected upload gets an explicit error. Uploaded files persist under the ignored local `instance/` directory until reset; they are not served as public static files.

### Upload and restore example

```bash
# Run the local server after configuring MODELGUARD_API_KEY on the server.
curl -X POST http://localhost:8000/api/model/upload \
  -H 'Authorization: Bearer <your-lab-key>' \
  -H 'Content-Type: application/json' \
  --data-binary @examples/stock_price_linear.json

# Restore the built-in teacher/example model.
curl -X POST http://localhost:8000/api/model/reset \
  -H 'Authorization: Bearer <your-lab-key>' \
  -H 'Content-Type: application/json' -d '{}'
```

The included JSON is a synthetic arithmetic fixture only. Its example output should not be mistaken for market evidence.

## 11. Gateway and API examples

### 11.1 Owner API gateway

The gateway is useful when large model weights remain in an existing inference service. ModelGuard can forward a JSON request to an owner-configured HTTPS endpoint whose hostname matches an explicit allowlist. A server-to-server upstream token is not sent to the browser. Redirects are not followed; only synchronous JSON is supported today.

```bash
curl -X POST http://localhost:8000/gateway/predict \
  -H 'Authorization: Bearer <client-to-gateway-key>' \
  -H 'Content-Type: application/json' \
  -d '{"features":[150,152,148,50]}'
```

By default, successful upstream responses pass through unchanged. A rejected auth, rate, size, upstream, or response check returns an explicit error. Optional probability quantization requires the owner to configure the exact top-level probability field; it is disabled by default and does not modify arbitrary JSON.

### 11.2 Protected local prediction

For the locally deployed model route, the feature order is part of the model schema. A valid request has the correct number and type of values. The server rejects booleans, NaN, infinity, wrong lengths, and malformed inputs rather than creating an answer.

```json
{
  "features": [150.0, 152.0, 148.0, 50.0]
}
```

The exact request wrapper and authorization are route/config dependent. Check `GET /api/model` for active model metadata and `GET /api/health` for safe runtime status. Never paste a production secret into a report, browser source, URL, or screenshot.

### 11.3 Account prediction

A signed-in demo account selects an allow-listed public demo model. For the student example, it submits named values such as `age`, `studytime`, `failures`, and `absences`. The server checks required keys, whole-number types, finite values, and server-derived bounds, then normalizes the values for inference. The browser displays a friendly result, remaining quota, and the model's disclosed limitations.

## 12. Accounts, roles, and data handling

### Sign-in and storage

The portal creates local demo accounts; no verification email is sent. New password hashes use Argon2id in the current account store; legacy scrypt hashes can be upgraded after a successful login. Session cookies are HttpOnly and SameSite; only digests of random session tokens are stored. Local HTTP defaults are for development, not public deployment.

SQLite is a single-host database under `instance/`. The account portal records account/model/time quota events and role/status/review activity. Demo prediction feature values are not written to account records. Appeal/review text is stored because the user submits it for review. Operator/admin actions are audited. Account, operator, gateway, model, and research endpoints do not all share the same credential type.

### Roles and operator review

User, model-owner, and admin roles scope access. A model-owner may manage only resources allowed by that role. An admin/operator can inspect account state, resolve review/appeal requests, and change access where configured. Suspending or restoring an account revokes its old sessions. Heuristic review should remain reversible and human-reviewable; a score is not a permanent-ban verdict.

### Data map

| Data | Where/how | Important limitation |
|---|---|---|
| Password | Argon2id hash in SQLite; no plaintext stored. | No email verification, MFA, password recovery, or external identity provider. |
| Session token | Browser cookie; digest stored in SQLite. | Local demo is not a complete identity service. |
| Feature values | In-process for prediction/monitoring; not written to account query ledger. | Raw feature audit logging is a separate configurable setting for protected API routes. Memory is still exposure while the request is processed. |
| Text monitor signals | Short-lived keyed hashes/shingles in process; no raw prompt retained by this monitor. | Resets on process restart; not a privacy guarantee for every surrounding system or upstream. |
| Appeal text | Stored in the account database for an operator to review. | Do not submit sensitive personal data to the local demo. |
| Model weights | Local deployment files under ignored `instance/` or external owner store. | Protect the server filesystem and backups; ignore rules are not encryption. |
| Audit telemetry | Sanitized in-memory/request metadata and database operator records, depending on route. | Retention/rotation and production monitoring need operational design. |

## 13. Monitoring and the copy-test lab

### Numeric traffic monitor

The numeric monitor can observe a bounded recent window of query vectors and compare patterns such as repeated inputs or unusual coverage. The state is in-process. Similarity and coverage are risk cues, not a reliable classifier of intent. The public UI must not imply that a detector sees all extraction styles.

### Text traffic monitor

The optional text monitor uses ephemeral HMAC digests and bounded keyed shingles to signal exact repeats or overlapping templates, without retaining raw text in that monitor. It is experimental. In the documented Stage 4 study, repeated prompts/paraphrases were detected in those synthetic conditions, while low-rate natural-looking and diverse systematic queries were missed. A small benign sample cannot support a strong real-world false-alarm claim; observing zero flags in 20 sessions still permits a wide upper confidence bound.

### Isolated copy-test UI

The guided test uses a built-in research teacher, not the user's uploaded model or a third-party service. It can compare a protected and unprotected scenario under the server's calibrated demo guard. Scenarios include ordinary/honest use and patterned query behavior (random/systematic/careful-looking depending on the UI version). The server reports the actual result; the UI should say “not measured” when a quantity is not available.

One recorded local run found: ordinary use answered 6 requests in both conditions without a stop; a random pattern was stopped at 29 answers with the guard on versus 500 with it off; a careful-looking pattern returned 150 answers in both conditions with 95% copy agreement. These are **single-run demo observations**, not stable performance guarantees, user-study results, or effectiveness claims for other models.

### Research copy-vs-guard distinction

The separate developer research bench can choose a query strategy/budget, train a substitute on oracle responses, and report fidelity/task metrics plus monitor signals. This is synthetic/local research, distinct from the public account model catalog and the guided three-scenario copy-test API. A high “teacher agreement” is not automatically task accuracy; both the target model and substitute need their own held-out quality measures.

## 14. Optional output quantization

The `OrderedProbabilityQuantizer` is an opt-in response transformation for one owner-identified top-level class-probability array. It groups vectors by original top class, reuses a nearby centroid within a configured L1 bound, preserves the argmax when valid, optionally seeds from trusted owner calibration vectors, and caps memory. Malformed configured output fails closed; if capacity is reached, pass-through behavior is explicit.

This implementation is **inspired by** an ordered quantization research idea. It is not the full ModelGuard-S paper implementation, not a generic defense for text/regression/arbitrary JSON, and has no formal guarantee against adaptive extraction. A utility/latency check is not evidence of security. Keep it disabled unless the owner has verified the response schema and evaluated the trade-offs.

## 15. API map (grouped by purpose)

| Route family | Examples | Purpose and boundary |
|---|---|---|
| Health/catalog | `GET /api/health`, `GET /api/model`, `GET /api/gateway/status` | Safe status and metadata; do not disclose secrets or internal paths. |
| Local model management | `POST /api/model/upload`, `POST /api/model/reset`, `POST /api/predict`, `POST /api/parity`, `GET /api/audit` | Owner-controlled model deployment, prediction, comparisons, and sanitized telemetry; protected according to server configuration. |
| JSON gateway | `POST /gateway/predict` | Authenticated, bounded request to loopback mock or owner allow-listed upstream. |
| Research bench | `GET /api/state`, `POST /api/run`, `POST /api/policy`, `POST /api/reset` | Local synthetic extraction study. User API key and operator policy authorization are distinct. |
| Account portal | `GET /api/account/models`, `POST /api/account/register`, `POST /api/account/login`, `POST /api/account/logout`, `GET /api/account/me`, `POST /api/account/predict` | Public demo catalog plus session-required personal use and quota controls. |
| Reviews/admin | `GET /api/admin/accounts`, `POST /api/admin/account-status`, appeal/review routes | Operator/admin actions; must stay behind a protected boundary. |

Check current route handlers and tests before relying on exact payload fields: APIs evolve, and not every endpoint is intended for external clients.

## 16. Run the project locally

### Basic development run

```bash
# 1) Create and activate a Python virtual environment.
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

# 2) Install runtime dependencies.
pip install -r requirements.txt

# 3) Start the local server.
python server.py
```

Open `http://localhost:8000/`. Main pages are also available at `/protection.html`, `/account.html`, `/models.html`, and `/help.html`. The default host is loopback. Keep it local unless it is deployed behind a properly designed production boundary.

### Build the 3D illustration (only after editing its source)

```bash
npm ci
npm run build:3d
```

The committed browser bundle is `vendor/protection-scene.bundle.js`; source is `protection-scene.js`.

### Run automated tests

```bash
pip install -r requirements-dev.txt
python -m unittest discover -v
```

Development dependencies add offline exporter/model tests. Some tests skip when optional external model files are not present.

### Status and environment

`GET /api/health` reports whether the local guard is active, ONNX runtime availability, and whether optional text weights are available. Use server status—not static copy—to decide if a protection-on claim can be shown. Secrets belong in environment variables or a secret manager, never committed to source.

## 17. Security and operations checklist

### Before exposing any service

- Put TLS termination and a reverse proxy in front; set secure cookies.
- Configure high-entropy API/admin/upstream secrets outside the repo and rotate them.
- Use exact HTTPS upstream host allowlists; never forward credentials to a caller-supplied URL.
- Keep model files, databases, backups, manifests, and logs outside static serving and Git.
- Keep `MODELGUARD_LOG_FEATURES=false` unless an explicit, reviewed need exists.
- Set trusted proxy CIDRs only for proxies you control; do not trust arbitrary forwarded IP headers.
- Calibrate monitoring on representative benign traffic and document uncertainty before enforcement.
- Use only reversible automated responses and an accountable human review process.
- Plan retention, deletion, backup recovery, migration, incident response, monitoring, scaling, and accessibility review.
- Load test and test protocol semantics before claiming streaming, chat-completions, or high-throughput support.

### Production gaps

This repository's server is a local prototype: no built-in TLS termination, distributed quota store, external identity provider, MFA, password reset, email verification, large-scale audit pipeline, production incident workflow, or formal privacy/legal program. A local SQLite DB and in-memory windows are not a multi-replica architecture. Do not expose the default development process directly to the public Internet.

## 18. Test evidence and what it demonstrates

### Automated backend suite

The full local test run associated with the redesign completed **102 tests: 102 passed, 0 failed, 3 skipped** because optional external model files were unavailable. The suite covers account/session/quota behavior, CSRF/cross-site protection, model validation, gateway proxy behavior, output quantization, calibration/status, detector behavior, safe handoff/parity, static allowlists, and research tools. A test pass shows that the tested cases behaved as expected; it does not prove absence of vulnerabilities.

### Browser verification

The five public pages were checked in Chromium at 1366px, 390px, and 320px. The tested layouts had no document horizontal overflow, no visible text below 14px, no `undefined`/`NaN` text, and no axe-core violations in that run. The mobile navigation opened; a signed-in student-demo form rendered server-provided integer ranges and completed an example prediction. The repeated-query Help example ran. Screenshots are in the repository's `screenshots/` directory.

These are automated local checks, not a study with people. **The required three-person novice usability study remains unperformed.** The team must recruit real first-time users, observe them without coaching, record task completion/confusion, and avoid presenting results until sessions actually occur.

### Research evidence boundary

A controlled benchmark is not a production evaluation. Report dataset, split, query budget, baseline, confidence intervals, monitor thresholds, false alarms, missed cases, and model availability with every security claim. Separate model quality, substitute fidelity, detector behavior, latency, and output-utility metrics.

## 19. Limitations and a sensible next plan

1. **Complete the human usability study:** recruit three real novices; use the same neutral tasks and consent/privacy protections; document failures as well as successes.
2. **Reconcile product docs:** keep README and operational docs current with the current Argon2id/scrypt migration behavior and exact route/schema state.
3. **Improve evaluation strength:** expand benign and attacker scenarios, disjoint data, adaptive query strategies, uncertainty bounds, and model-specific test sets.
4. **Harden before any public deployment:** replace the development server, add TLS/proxy boundaries, external identity and secret management, shared persistent quotas, retention/deletion controls, and operational logging/recovery.
5. **Keep support scope explicit:** add formats or streaming only after protocol validation, parity, threat modeling, and performance tests.
6. **Review privacy and access:** minimize stored information, protect appeals/admin routes, and make data retention and user recourse explicit.

The project should only move from educational prototype to a product claim after owner-authorized threat testing, real-world representative data, external review, and operational controls exist.

## 20. Glossary

| Term | Meaning |
|---|---|
| API | A contract that lets one program request work from another. |
| Inference | Running a trained model on an input to produce an output. |
| Oracle | A model/API whose answers can be queried. |
| Model extraction / stealing | Learning a substitute model from input/output queries to another model. |
| Substitute / surrogate | A model trained to imitate an oracle's behavior. |
| Fidelity / agreement | How often substitute and teacher outputs match on a specified set. Not automatically task quality. |
| Accuracy | Fraction of evaluated examples classified correctly. Can mislead under class imbalance. |
| Balanced accuracy | Mean recall across classes; gives each class equal weight. |
| Macro-F1 | Mean per-class F1; gives each class equal weight. |
| Baseline | A simple comparison, such as always predicting the majority class. |
| Holdout | Data kept separate from model training for a later evaluation. |
| Parity | Comparison of original and protected outputs under an explicit tolerance/label contract. |
| Rate limit | Cap on requests per time window. It controls volume, not intent. |
| False positive / false alarm | Legitimate behavior reported as risky. |
| False negative / miss | Risky behavior not detected. |
| Calibration | Choosing a threshold on a defined calibration dataset; validity depends on how representative it is. |
| ONNX | A portable format for representing machine-learning computation graphs. This project accepts a restricted subset. |
| Argon2id | A password-hashing algorithm designed to make guessing attacks more expensive. |
| HMAC digest | A keyed cryptographic summary; in this monitor it is ephemeral and not a reversible plaintext prompt. |
| L1 distance | Sum of absolute coordinate changes, used here to bound a probability-vector modification. |
| CSRF | Cross-site request forgery: a browser tricked into sending an unwanted authenticated request. |
| RBAC | Role-based access control: permissions based on roles such as user, model owner, or admin. |

## 21. Repository map

| Path | What it contains |
|---|---|
| `server.py` | HTTP routes, startup configuration, health, model/gateway/account orchestration. |
| `modelguard_models.py` | Safe model validation, load/save, inference, and parity primitives. |
| `modelguard_accounts.py` | SQLite migrations, credentials, sessions, quotas, role grants, appeals, audit records. |
| `modelguard_student_data.py` | Deterministic dataset split, training/holdout/calibration and extraction-study helpers. |
| `modelguard_monitor.py` / `modelguard_detector.py` | Logistic model helpers and calibrated numeric pattern detection. |
| `modelguard_text_adapter.py` / `modelguard_text_monitor.py` | Optional text model execution and ephemeral text-pattern signals. |
| `modelguard_output_defense.py` | Optional probability-vector quantization. |
| `modelguard_model_registry.py` | Allowlisted model catalog and metadata. |
| `modelguard_fingerprint.py` | Owner-keyed behavioral fingerprint routines. |
| `index.html`, `account.html`, `protection.html`, `models.html`, `help.html` | Main visitor, portal, copy-test, developer, and help pages. |
| `styles.css`, `site-nav.js`, `home.js`, `accounts.js`, `copy-test.js`, `app.js`, `protection-scene.js` | Shared styles/navigation and page behavior. |
| `examples/` | Safe illustrative linear model and parity fixtures. |
| `tests/` | Unit, integration, API, deployment, security, and research regression checks. |
| `docs/` | Design decisions, evaluations, API/security documentation, and this report. |
| `instance/` | Runtime database/model artifacts; ignored by Git and not public static content. |

## 22. A final mental model

Imagine a librarian who owns a valuable recipe book. Visitors may ask for a recipe result, but do not see the book. The librarian can check a membership card, limit how quickly a visitor asks, check the form of a question, and notice some repeated patterns. A visitor could still infer recipes from enough answers, perhaps slowly or by asking varied questions. A warning may be mistaken. The librarian therefore uses transparent limits and careful review—not a promise that copying can never happen.

That is ModelGuard's role: **a teaching prototype for the boundary around model answers, with explicit controls, controlled experiments, and visible limits.**

### Further reading in this repository

- `README.md` — how to run the service and configure main controls.
- `docs/api-gateway.md` — gateway contract, safe upstream configuration, and non-goals.
- `docs/account-portal.md` — portal data, routes, security, and limitations.
- `docs/model-handoff.md` — supported model formats and parity examples.
- `docs/operations-and-security.md` — deployment and operational cautions.
- `docs/stage4-evaluation.md` — text-monitor synthetic study and missed detections.
- `docs/http-extraction-evaluation.md` and `docs/model-fingerprinting.md` — research protocols and evidence boundaries.

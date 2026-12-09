# ModelGuard architecture decision records

These are provisional Phase 1 choices for a safe, reproducible student prototype. They are not claims that the alternatives have been benchmarked in this repository. Revisit after source, licensing, dataset and stack verification.

## ADR-001 — Start with a local tabular research prototype

**Status:** Proposed  
**Context:** The project studies extraction through model predictions. A small tabular model is easier to inspect and exercise than an image-scale model, but conclusions must be scoped to that setting. The supplied brief suggests synthetic classification data and optionally UCI Wine; the blueprint names UCI Student Performance and OULAD.

| Option | Advantages | Costs / risks |
|---|---|---|
| Documented synthetic tabular generator | No sensitive records or download; controllable size, class balance and reproducible seeds | Does not establish real-world educational-data validity; generator can make the task unrealistically easy |
| UCI Student Performance | Directly matches the student-outcome narrative | Small sample size; licensing/metadata and prediction target need authoritative verification; sensitive interpretation risk |
| OULAD | Larger behavioural-learning context could support more queries | More ingestion and feature-engineering work; license and suitable aggregation/label require verification; risk of leakage and overclaiming |

**Decision:** Begin with a documented synthetic binary classification dataset and fixed train/validation/test partitions. Keep the dataset interface pluggable. Evaluate a public dataset only after verifying its terms, provenance, target construction and fit for the declared query budget. Do not use real student records.

**Consequences:** The initial result is a controlled method demonstration, not evidence about real student outcomes. UI and reports must label synthetic data clearly.

## ADR-002 — Python scientific stack for the first backend

**Status:** Proposed  
**Context:** The initial experiment is local, tabular and expected to run on a student machine.

| Option | Advantages | Costs / risks |
|---|---|---|
| Python + scikit-learn + FastAPI + SQLite + pytest | Direct fit for tabular classifiers, probability APIs and reproducible tests; lightweight local development | Async/background processing and persistence need deliberate design; no claim of production-scale readiness |
| Python + PyTorch + FastAPI + Postgres/Redis workers | Flexible neural models and scalable job infrastructure | Greater operational/dependency burden than the baseline needs; adds deployment complexity |
| Next.js/TypeScript full-stack plus separate Python ML service | Strong typed dashboard ecosystem and independent frontend/backend | Two runtimes, more integration and deployment surface; not needed to validate first experiments |

**Decision:** Use Python, scikit-learn, FastAPI, SQLite and pytest for an initial local service. Keep API, experiment runner, detector and UI loosely coupled. Reassess database and job queue only when measured runs require them. Current versions, maintenance and licenses must be checked before dependency pinning.

**Consequences:** No claim that SQLite is a multi-user production store. Browser code must use relative API paths; the model endpoint is local and must reject non-local target configuration.

## ADR-003 — Establish simple, interpretable attack baselines first

**Status:** Proposed  
**Context:** The blueprint enumerates many attack strategies, including image-oriented extraction methods and adaptive methods.

| Option | Advantages | Costs / risks |
|---|---|---|
| Random sampling, then uncertainty sampling | Simple reproducible baseline followed by a meaningful adaptive comparison | Not a complete extraction-method taxonomy; uncertainty sampling needs a substitute loop |
| Jacobian augmentation / image-library attacks | Relevant literature lineage and potentially query-efficient | Representation-specific; image implementations may not apply to tabular features |
| Equation-solving against restricted linear models | Demonstrates a strong restricted threat model and output leakage | Model-family-specific; can dominate results if compared as a generic attack |

**Decision:** Implement random queries first and uncertainty sampling after the substitute loop is testable. Treat equation-solving only as a clearly separated restricted-model experiment. Defer Jacobian/image attacks until a compatible tabular method is justified and independently tested.

**Consequences:** Early claims will be limited to these baselines and their attacker knowledge. All extraction experiments remain against the project-owned API.

## ADR-004 — Build detection from benign-calibrated transparent baselines

**Status:** Proposed  
**Context:** PRADA, anomaly detection and a combined score are proposed in the blueprint, but detector success depends on traffic and threshold calibration.

| Option | Advantages | Costs / risks |
|---|---|---|
| Request-rate / window heuristics | Transparent, cheap, easy to test | Weak against slow-and-low traffic; limited behavioural signal |
| PRADA-style inter-query distance statistic | Literature-grounded baseline | Statistical assumptions and minimum sample requirements; sensitive to query distribution |
| Isolation Forest or combined supervised score | Can combine multiple signals | Requires representative validation data; explanation and threshold leakage concerns; overfit risk |

**Decision:** Start with interpretable rate and input-diversity features, then compare a PRADA-style statistic only after implementing a documented benign traffic generator. Calibrate thresholds on benign validation sessions and report false positives and detection delay. Keep any learned detector as a later, separately evaluated baseline.

**Consequences:** A monitor is a risk signal, not proof of intent. No fixed threshold should be presented as universal.

## ADR-005 — Layer controls; do not claim universal prevention

**Status:** Proposed  
**Context:** Rate limits, response shaping, active perturbation and watermarking have distinct roles and utility costs.

| Option | Role | Cost / limitation |
|---|---|---|
| Request quotas / token bucket | Limit volume and pace | A patient or distributed client may still collect outputs |
| Reduce output precision | Reduce one information channel | May reduce utility; hard labels may still enable imitation |
| Active/deceptive response shaping | Interfere with extraction | Higher complexity and risk of incorrect benign responses |
| Watermark/fingerprint | Support ownership evidence | Not prevention; verification power and false claims require statistical testing |

**Decision:** First measure quotas and label-versus-probability outputs. Add risk-adaptive response changes only after utility tests exist. Defer deceptive outputs and watermarking until verification methodology and independent-model null distributions are designed.

**Consequences:** Report remaining attack success and benign utility, and describe watermarking separately from prevention.

## ADR-006 — Research website and backend are separate milestones

**Status:** Proposed  
**Context:** The repository currently has a responsive static dashboard prototype and a literature brief, but not a trained-model service. The supplied target stack proposes a Next.js application; the existing site requires no build step.

| Option | Advantages | Costs / risks |
|---|---|---|
| Keep static HTML/CSS/JS for a research-hub shell | Immediately runnable, small footprint, no build tooling | Not suitable for typed complex application state or live experiment workflows without API work |
| Next.js + TypeScript + component/chart libraries | Strong route and component structure for a larger dashboard | Adds runtime, dependency and build complexity; should follow API/schema decisions |

**Decision:** Keep the existing static prototype as an explicitly illustrative interface until the API contract and experiment schema are reviewed. Do not present its simulated values as measured research results. Adopt a framework only when moving beyond this shell.

**Consequences:** The existing dashboard's numbers/estimates are not persisted experiment outputs. The later real dashboard must source metrics from run records with IDs and must remove illustrative metrics from research-result views.

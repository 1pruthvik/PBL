# ModelGuard prototype: implementation notes

## What is implemented

- Locally trained binary logistic-regression teacher using a deterministic, generated four-feature dataset. No downloaded or real student records.
- A local prediction endpoint. Inputs are constrained to four numeric feature values in `[0, 1]`; probability is omitted by default.
- A separate logistic-regression substitute fit from the teacher's API labels, evaluated against the same fixed held-out set used for teacher evaluation. This is a demonstration; future research should separate evaluation populations more carefully and add multiple seeds.
- The website runs attacks against only the local teacher and displays the run ID, query count, teacher accuracy, substitute accuracy and teacher agreement returned by the API.
- Toggleable confidence exposure, a simple session query cap and a simple query-strategy monitor. The monitor is deliberately a baseline and does not establish malicious intent or prevent all extraction.
- In-memory run/session state; restarting the server resets it. Results are not a durable experiment database.

## Inspiration and reuse boundaries

The existing literature review references public research implementations: [Steal-ML](https://github.com/ftramer/Steal-ML), [PRADA](https://github.com/SSGAalto/prada-protecting-against-dnn-model-stealing-attacks), [Knockoff Nets](https://github.com/tribhuvanesh/knockoffnets) and the [Adversarial Robustness Toolbox](https://github.com/Trusted-AI/adversarial-robustness-toolbox). This prototype does not vendor, import, or claim to reproduce their code. The code uses their research problem framing to motivate a locally controlled extraction loop and a query-monitoring/response-policy interface. The first implementation is intentionally a small, transparent tabular baseline; image-specific methods and defenses are not silently represented as implemented.

Before adopting code from any external project, verify its current license, supported input modality, dependencies, tests and threat-model fit; attribute and retain license notices as required. No external repository was cloned into this project.

## Important limits

- Generated data is fictional and is not evidence about student achievement.
- A single deterministic synthetic dataset, model family and random seed cannot support broad claims about real systems.
- The current detector is a simple heuristic—not PRADA, an Isolation Forest, a calibrated risk model, or a measured low-FPR production detector.
- The session quota is process-local and not a secure multi-tenant rate limiter. There is no authentication, persistence, distributed coordination or internet deployment hardening.
- Confidence suppression, rate limits and monitoring can raise extraction costs, but do not make model extraction impossible.
- No watermark, deceptive output defense, probability calibration study, robust benign workload, benchmark comparison or production security review is implemented.

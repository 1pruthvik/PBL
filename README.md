# AI Model Extraction: Detection and Prevention

A student research project about what can be learned from prediction queries to a machine-learning model, and how an API owner can detect or limit unauthorized replication.

## Run the local ModelGuard website and model

The website is connected to a locally trained logistic-regression teacher and a separately fitted substitute. The included server uses only Python's standard library and a reproducible synthetic student-outcome dataset; no student records or remote model APIs are used. The attack simulator queries this owned teacher, trains a substitute from returned labels, and evaluates teacher agreement on a held-out synthetic set. Each run has a run ID. The separate Protection Center page uses Three.js to visualize the gateway, policy checks, local model, and a guided walkthrough that triggers a real local experiment. This is a research prototype, not a production security system or a real student-risk tool.

From the repository root, run:

```bash
python server.py
```

Then open `http://localhost:8000`. The protection center is available at `/protection.html`. The service binds to all interfaces for the development preview; use it only in this sandbox or a trusted lab. It has no public-facing authentication and must not be deployed to the internet.

The Three.js scene source is `protection-scene.js`; the bundled browser module is `vendor/protection-scene.bundle.js`. Rebuild it after changes with `npm install && npm run build:3d`.

Available local endpoints: `GET /api/health`, `GET /api/state`, `POST /api/predict`, `POST /api/run`, `POST /api/policy`, and `POST /api/reset`. `/api/predict` accepts four numeric features between zero and one. The initial defense policy hides confidence scores, applies a session query cap, and flags selected unusual query-pattern baselines; these are educational baselines, not guarantees against extraction.

**Ethics:** all experiments must target this project’s own locally trained model or an explicitly authorized environment. Do not use third-party prediction APIs or real student records. Synthetic results must not be presented as evidence about actual students.

## Start here

- **[Project overview image](docs/project-understanding.png)** — the project in one picture.
- **[Project brief and literature review](docs/literature-review.md)** — beginner explanation, white-box vs black-box, teacher/substitute models, 10 core papers, defense comparison, research gaps, proposed methodology, metrics, dataset and architecture.
- Editable vector source for the image: [`docs/project-understanding.svg`](docs/project-understanding.svg).

## One-sentence explanation

A caller can use a model's prediction API as a teacher: collect input–output examples and train a substitute model to imitate its behaviour, without seeing its source code, weights or original training data. This project measures that risk using a model and local API we own, then evaluates query monitoring and API protections.

## Safe project boundary

All attack simulations must use a student-developed model and a locally hosted API, or an explicitly authorized test environment. Begin with generated data; do not use real student records or query third-party services.

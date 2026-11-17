# AI Model Extraction: Detection and Prevention

A student research project about what can be learned from prediction queries to a machine-learning model, and how an API owner can detect or limit unauthorized replication.

## Start here

- **[Project overview image](docs/project-understanding.png)** — the project in one picture.
- **[Project brief and literature review](docs/literature-review.md)** — beginner explanation, white-box vs black-box, teacher/substitute models, 10 core papers, defense comparison, research gaps, proposed methodology, metrics, dataset and architecture.
- Editable vector source for the image: [`docs/project-understanding.svg`](docs/project-understanding.svg).

## One-sentence explanation

A caller can use a model's prediction API as a teacher: collect input–output examples and train a substitute model to imitate its behaviour, without seeing its source code, weights or original training data. This project measures that risk using a model and local API we own, then evaluates query monitoring and API protections.

## Safe project boundary

All attack simulations must use a student-developed model and a locally hosted API, or an explicitly authorized test environment. Begin with generated data; do not use real student records or query third-party services.

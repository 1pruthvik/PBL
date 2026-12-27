# Phase 2 — Local HTTP-only extraction benchmark

This is a controlled experiment against a teacher trained in-process on the scikit-learn Wine dataset. The teacher is exposed to the attack harness only through a short-lived authenticated HTTP server bound to `127.0.0.1`; the attack routine itself receives no estimator object. It refuses any non-loopback oracle URL and does not access `/api/run` or internal server functions for teacher answers.

## Data and use boundary

- `sklearn.datasets.load_wine()` supplies 178 tabular examples and 13 numeric features. It is a copy of the UCI Wine recognition dataset (R. A. Fisher; donor Michael Marshall). The UCI dataset is published under CC BY 4.0; retain dataset attribution and check the source terms before redistributing raw data.
- Train/holdout splitting is stratified and controlled by `--seed`. The holdout is used only for local scoring, never sent to the oracle or used for substitute training.
- The temporary oracle accepts only the exact numeric feature length and finite numeric values, requires a random bearer token, counts successful queries, and is shut down after the run.
- No external API, real account, personal data, model upload, or persistent prompt/query rows are involved.

## Factors and reported measures

Available teacher and substitute families: logistic regression, decision tree, random forest, and histogram gradient boosting. Query selection: random in-distribution examples, natural-order in-distribution examples, and an adaptive uncertainty strategy that selects high-entropy candidates using the current substitute. Output access defaults to labels; `--scores` explicitly returns probabilities and uses them as weighted soft targets for substitute fitting. Output controls can also be compared: `--defense label_only` suppresses scores, while `--defense ordered_quantization` maps probability vectors to bounded class-conditional centroids using the repository's experimental quantizer. The report includes measured L1 output shift and top-1 agreement when probability vectors are returned; these utility metrics do not imply extraction resistance.

The JSON report records dataset digest/features, seed, model families, strategy, response granularity, requested/actual HTTP query count, teacher and substitute holdout accuracy, substitute-teacher agreement, macro-F1, and mean/median HTTP latency. These are measurements for the run, not pre-filled results or claims about defensive performance. Repeat seeds and budgets before making comparisons; this first harness does not implement defense comparisons or confidence intervals.

## Reproduce

Install development dependencies, then run from the repository root:

```bash
python scripts/eval_http_extraction.py --teacher logistic --substitute random_forest \
  --strategy adaptive --budget 80 --seed 31 --output instance/evaluation/wine_adaptive_80.json
```

For a label-only baseline, omit `--scores`. Compare strategies and model pairs by changing the corresponding CLI choices. Outputs under `instance/` are local artifacts and should not be committed automatically.

## Limitations and next experiments

The small Wine dataset and single seeded split are teaching-scale, not representative of commercial APIs. The adaptive strategy has a finite known candidate pool and is not a universal attacker. The implementation records runtime latency, which varies by machine. It does not yet compare sequential monitoring, quota enforcement, output-defense utility, ownership watermarking, or multi-dataset uncertainty. Keep any eventual evaluation restricted to owned models and locally authorized HTTP endpoints; report misses and benign utility as well as fidelity.

# Phase 2 — Local HTTP-only extraction benchmark

This is a controlled experiment against a teacher trained in-process on the scikit-learn Wine dataset. The teacher is exposed to the attack harness only through a short-lived authenticated HTTP server bound to `127.0.0.1`; the attack routine itself receives no estimator object. It refuses any non-loopback oracle URL and does not access `/api/run` or internal server functions for teacher answers.

## Data and use boundary

- `sklearn.datasets.load_wine()` supplies 178 tabular examples and 13 numeric features. It is a copy of the UCI Wine recognition dataset (R. A. Fisher; donor Michael Marshall). The UCI dataset is published under CC BY 4.0; retain dataset attribution and check the source terms before redistributing raw data.
- Train/holdout splitting is stratified and controlled by `--seed`. The holdout is used only for local scoring, never sent to the oracle or used for substitute training.
- The temporary oracle accepts only the exact numeric feature length and finite numeric values, requires a random bearer token, counts successful queries, and is shut down after the run.
- No external API, real account, personal data, model upload, or persistent prompt/query rows are involved.

## Factors and reported measures

Available teacher and substitute families: logistic regression, decision tree, random forest, and histogram gradient boosting. Query selection: random in-distribution examples, natural-order in-distribution examples, adaptive uncertainty selection using the current substitute, repeated-query probing, and systematic ordering by a feature coordinate. Output access defaults to labels; `--scores` explicitly returns probabilities and uses them as weighted soft targets for substitute fitting. Output controls can also be compared: `--defense label_only` suppresses scores, while `--defense ordered_quantization` maps probability vectors to bounded class-conditional centroids using the repository's experimental quantizer. The report includes measured L1 output shift and top-1 agreement when probability vectors are returned; these utility metrics do not imply extraction resistance.

The JSON report records dataset digest/features, seed, model families, strategy, response granularity, requested/actual HTTP query count, teacher and substitute holdout accuracy, substitute-teacher agreement, macro-F1, mean/median HTTP latency, and a sequential nearest-neighbor CUSUM monitor calibrated from benign sequence permutations of the reference training population. The target false-alert fraction is configurable (`--monitor-target-fpr`); calibration uses an internal calibration-session split and separately generated held-out benign sequences, with an exact binomial 95% interval for the held-out false-alert rate. Calibration sample sizes are intentionally small in this teaching setup, so intervals can be wide. The monitor is research-only: low-confidence signals recommend annotate/continue, medium signals recommend considering a reversible rate reduction, and only the highest relative calibration tier recommends a reversible human-review hold. Each report includes the score threshold explanation and a confidence note; these are calibration-relative tiers, not probabilities that a user is extracting or acting improperly. The benchmark does not enforce recommendations, stop queries, deny access, or infer wrongdoing. For source-diverse benign calibration evidence, run `scripts/eval_sequential_monitor_datasets.py`; each dataset is listed with its own UCI source and CC BY 4.0 license link. Results are measurements for a run, not pre-filled defensive-performance claims.

## Reproduce

Install development dependencies, then run from the repository root:

```bash
python scripts/eval_http_extraction.py --teacher logistic --substitute random_forest \
  --strategy adaptive --budget 80 --seed 31 --output instance/evaluation/wine_adaptive_80.json
```

For a label-only baseline, omit `--scores`. Compare strategies and model pairs by changing the corresponding CLI choices. Outputs under `instance/` are local artifacts and should not be committed automatically.

## Limitations and next experiments

The small Wine dataset and single seeded split are teaching-scale, not representative of commercial APIs. The adaptive strategy has a finite known candidate pool and is not a universal attacker. The implementation records runtime latency, which varies by machine. It includes a calibrated sequential monitor and output-defense utility comparison, but does not model quota enforcement, watermark injection, or production behavior. The multi-dataset study is descriptive rather than an independent external validation. Behavioral fingerprint evidence is a separate tool described in `model-fingerprinting.md`. Keep any eventual evaluation restricted to owned models and locally authorized HTTP endpoints; report misses and benign utility as well as fidelity.

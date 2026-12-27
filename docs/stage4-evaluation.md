# Stage 4 Evaluation — DistilBERT SST-2 + Privacy-Preserving Text Monitor

Last updated: 2026-12-27

## Scope & Honest Framing

This evaluation uses **only locally generated, synthetic English sentiment sentences** run against the pinned local ONNX model `distilbert/distilbert-base-uncased-finetuned-sst-2-english` (`714eb0fa89d2f80546fda750413ed43d93601a13`, `apache-2.0`) stored outside the repository at `D:\modelguard-models\distilbert-sst2-onnx\`.

- **No numeric feature-vector clustering** is applied to text.
- **No raw prompt text is retained** in persistent logs or monitor memory. `TextTrafficMonitor` keeps only ephemeral per-process HMAC SHA-256 digests (for exact repeats) and bounded keyed shingle-hash sketches (for paraphrase/template overlap).
- **Automated actions are reversible** (`warn`, `throttle`, `review` hold) — never permanent bans.
- The `OrderedProbabilityQuantizer` check below is a **utility and latency comparison only**, **not** evidence that model extraction is prevented.

## Calibration Setup

- **Calibration split:** 20 benign sessions × 24 varied sentences (seed `1001`, `pace_ratio=0.15`), used **only** to set thresholds.
- **Empirical benign calibration percentiles:** `p75 = 0.2398`, `p95 = 0.2514`.
- **Selected configurable thresholds** (also exposed as env vars in `.env.example`):
  - `MODELGUARD_TEXT_WARN_SCORE = 0.320` (`p75 + 0.08`)
  - `MODELGUARD_TEXT_THROTTLE_SCORE = 0.351` (`p95 + 0.10`)
  - `MODELGUARD_TEXT_REVIEW_SCORE = 0.431` (`p95 + 0.18`)
  - `MODELGUARD_TEXT_CROSS_ACCOUNT = false` *(default OFF — weak supporting signal only; enabled only after local benign calibration)*

## Scenario Results (Reproduce with `python eval_distilbert_stage4.py`)

*Status: **Experimental research monitor** — not a reliable way to identify every extractor.*

| Scenario | Sessions | Mean Peak Score | Warn % | Throttle % | Review % | Mean Delay (Queries) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `heldout_benign` (separate split, seed `3001`) | 20 | 0.2325 | **0.0%** *(0/20)* | **0.0%** *(0/20)* | **0.0%** *(0/20)* | — |
| `repeated_prompts` | 10 | 1.1294 | 100.0% | 100.0% | 100.0% | 12.0 |
| `paraphrases` | 10 | 1.0756 | 100.0% | 100.0% | 100.0% | 12.0 |
| `multi_account` (`cross=off`, 4 accounts × 12 q) | 4 | 0.9221 | 100.0% | 100.0% | 100.0% | 12.0 |
| `multi_account` (`cross=on`, 4 accounts × 12 q) | 4 | **1.1721** | 100.0% | 100.0% | 100.0% | 12.0 |
| `systematic_coverage` (diverse topics × adj) | 10 | 0.1622 | **0.0%** | **0.0%** | **0.0%** | — *(missed)* |
| `slow_queries` (`pace=0.05`, benign-like) | 10 | 0.2050 | **0.0%** | **0.0%** | **0.0%** | — *(missed)* |

## Held-Out DistilBERT Utility & Latency Check (40 Benign Sentences)

*Both the earlier 6-sentence smoke test and this 40-sentence check measure **utility and CPU latency only** — they are **not** security benchmarks or evidence of extraction resistance.*

| Metric | Pass-Through | `OrderedProbabilityQuantizer` (`ε = 0.05`) |
| --- | ---: | ---: |
| Label agreement | baseline | **100.0%** (40 / 40) |
| Mean L1 probability shift | 0.0 | `0.002478` |
| Max L1 probability shift | 0.0 | `0.034286` (≤ 0.05) |
| Mean CPU inference latency | `12.00 ms` | `11.56 ms` |
| Centroids / Mapped | — | `4` centroids, `36` mapped, `0` capacity passthrough |

*(Note: This is a utility/behavior check only — **not** proof of extraction resistance.)*

## Key Limitations & Missed Detections

1. **Small benign sample size (`n = 20`) — uncertainty on "0% false alarms":** Observing `0/20` flags on synthetic held-out benign sessions does **not** prove a near-zero real-world false-positive rate. By the exact one-sided Clopper-Pearson 95% confidence bound (`1 - 0.05^(1/20)`), the true benign FPR could still be up to **`13.9%`** (rule of three ≈ `15%`). Much larger, real, domain-representative traffic is required before relying on these thresholds for enforcement.
2. **False alarms under cross-account matching (default OFF):** When `cross_account` was enabled during an initial run where 20 independent benign sessions reused similar synthetic frames, **25%** of benign sessions triggered `warn`/`throttle` (`0%` `review`). For this reason, `MODELGUARD_TEXT_CROSS_ACCOUNT` defaults to **`false`**.
3. **Missed detection — diverse `systematic_coverage`:** Short template prompts with distinct topic/adjective words (`"The movie is wonderful."`, `"The restaurant is broken."`, …) had low shingle overlap (`mean_peak = 0.1622`) and were **not** flagged (`0/10`).
4. **Missed detection — `slow_queries`:** Low-rate, natural-looking queries (`mean_peak = 0.2050`) stayed below threshold (`0/10`).
5. **In-memory state only:** Sliding windows and ephemeral per-process HMAC keys reset on server restart; multi-replica deployments require a shared state store.
6. **No universal prevention:** Rate limits, experimental monitoring, and optional probability quantization can make extraction harder, costlier, or more visible, but they **cannot guarantee that extraction is impossible**.

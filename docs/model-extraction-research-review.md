# Model-extraction defenses: focused literature and code review

**Reviewed:** 2026-12-09
**Scope:** API-based functional extraction (querying a model API and training a substitute), focused on owner-controlled inference APIs. This is a focused, source-linked review—not a claim to have read every paper, repository, blog, or page on the internet. Search coverage included foundational papers, a 2025 systematic survey and its maintained reading list, primary paper pages, and selected public research-code repositories. Search indexes are incomplete; a repository README is not proof its results reproduce.

## Bottom line

There is **no universal API wrapper that guarantees extraction is impossible while preserving unrestricted useful inference**. A defense has to target a particular asset, interface, attacker budget, and output type. The practical design is layered and model-specific; security and legitimate-user utility must be measured together.

For multiclass classification APIs returning probability vectors, a strong research starting point is **ModelGuard-S** (Tang et al., USENIX Security 2024), an information-theoretic, utility-constrained output quantization/perturbation defense evaluated against adaptive extraction. It is not a generic reverse proxy or proven solution for regression, text-generation, arbitrary JSON, or every adaptive attacker. Its official code is research code with old PyTorch/CUDA and dataset-specific setup. [2][3]

## Findings from selected literature

1. **Define the target.** Exact parameter recovery, functional agreement, and matching task accuracy are distinct extraction goals. A credible evaluation declares outputs, input control, attacker knowledge and data, identity/query budget, and held-out distribution. Report fidelity and task utility versus query/cost budget, benign-user degradation, detector TPR at stated FPR, detection delay, and latency. The 2025 survey provides a broad taxonomy and maintained reading list; it is a discovery source, not proof every listed method is validated. [1]
2. **Removing confidence scores is not a full defense.** Output truncation/rounding can reduce information per call, but label-only extraction remains possible; it should be treated as friction, not prevention. ModelGuard's paper also notes that detection based on distributional differences assumes attackers look different from benign callers. [2]
3. **Active output defenses are promising but task-specific.** Prediction Poisoning/MAD perturbs classification posteriors to poison the attacker's training objective under a utility constraint. ModelGuard-S studies information-theoretic ordered quantization against adaptive attackers. Both have task, output-schema, calibration, and utility assumptions; neither can be applied blindly to arbitrary model responses. [2][4]
4. **Formal guarantees are narrower.** Boundary Differential Privacy/BDPL studies randomized responses near the boundary of particular classification tasks. Any guarantee is tied to its definition and assumptions; it does not imply that arbitrary model behavior cannot be approximated. [5]
5. **Detection can be evaded.** PRADA analyzes query-sequence distribution shifts. Its results are tied to the attacks and datasets tested; in-distribution, slow, or distributed queries challenge the assumption that extraction traffic differs from normal use. Treat detector scores as risk signals, not proof of abuse. [6]
6. **Watermarks are post-hoc evidence.** DAWN alters a small subset of API responses to seed a client-linked watermark in a trained surrogate. It can support ownership verification under its assumptions; it does not stop querying or guarantee transfer to every clone. [7]
7. **Cost mechanisms complement, not replace, defenses.** Calibrated proof-of-work raises the cost of querying but does not remove the information in responses and may harm latency/accessibility. [8]

## Recommended solution for this project

Define the project narrowly as **functional extraction of an owner-authorized classifier through its inference API**. Do not conflate it with weight-file theft, training-data extraction, prompt theft, or general AI security.

Use a layered, owner-controlled design:

- **Limit and attribute access:** identity-bound per-customer/org quotas, cumulative query/token/cost budgets, and rate limits. An IP-only limit is not robust to distributed identities.
- **Minimize exposed output:** return only the information product users need. Evaluate label-only/top-k vs probabilities; don't claim label-only prevents extraction.
- **Use active defenses only with known schemas:** benchmark official ModelGuard-S and MAD on a local owned classifier; apply only if adaptive attack fidelity drops within a predeclared legitimate utility bound.
- **Monitor with calibrated, graduated responses:** compare suspicious traffic against representative benign query streams; include in-distribution and low-rate attackers, multiple identities, and held-out attack generators. Alert/challenge/tighten limits before blocking; measure false positives.
- **Keep ownership verification as a backstop:** evaluate watermark false positives/negatives and removal/adaptation risk; protect verification secrets.
- **Use controlled experiments:** no third-party APIs. Use an owned local model and synthetic/licensed query/evaluation data with query/evaluation split; multiple seeds; report confidence intervals and transparent baselines.

**Best choice by API:** For a probability-vector classifier, reproduce ModelGuard-S and MAD before selecting a perturbation. For a binary label-only API where boundary learning is the specified threat, evaluate BDP/BDPL within its assumptions. For a remote model whose response schema is unknown, the gateway can enforce auth/quotas and log telemetry but cannot perform model-aware output perturbation or promise extraction prevention.

## Selected papers and repositories

1. Zhao et al., *A Systematic Survey of Model Extraction Attacks and Defenses: State-of-the-Art and Perspectives*, arXiv:2508.15031 (2025): https://arxiv.org/abs/2508.15031 · paper index: https://github.com/kzhao5/ModelExtractionPapers
2. Tang et al., *ModelGuard: Information-Theoretic Defense Against Model Extraction Attacks*, USENIX Security 2024: https://www.usenix.org/conference/usenixsecurity24/presentation/tang · official code: https://github.com/Yoruko-Tang/ModelGuard
3. Official code repo inspected: https://github.com/Yoruko-Tang/ModelGuard. Its MIT license was reviewed; dependencies and image-dataset setup make it a research baseline, not a drop-in arbitrary API defense.
4. Orekondy et al., *Prediction Poisoning: Towards Defenses Against DNN Model Stealing Attacks*, ICLR 2020: https://arxiv.org/abs/1906.10908 · code: https://github.com/tribhuvanesh/prediction-poisoning
5. Zheng et al., *BDPL: A Boundary Differentially Private Layer Against Machine Learning Model Extraction Attacks*, ESORICS 2019: https://doi.org/10.1007/978-3-030-29959-0_4 · journal version: https://doi.org/10.1109/TDSC.2020.3043382
6. Juuti et al., *PRADA: Protecting Against DNN Model Stealing Attacks*, EuroS&P 2019: https://arxiv.org/abs/1805.02628 · code: https://github.com/SSGAalto/prada-protecting-against-dnn-model-stealing-attacks
7. Szyller et al., *DAWN: Dynamic Adversarial Watermarking of Neural Networks*, ACM Multimedia 2021: https://arxiv.org/abs/1906.00830 · code: https://github.com/ssg-research/dawn-dynamic-adversarial-watermarking-of-neural-networks
8. Dziedzic et al., *Increasing the Cost of Model Extraction with Calibrated Proof of Work*, ICLR 2022: https://openreview.net/forum?id=EAy7C1cgE1L · code: https://github.com/cleverhans-lab/model-extraction-iclr

Other repositories found but not adopted or independently reproduced: Knockoff Nets (attack baseline) https://github.com/tribhuvanesh/knockoffnets; FlowGuard (research benchmark) https://github.com/lMaxTl/flowguard; OWASP AISVS extraction-defense chapter (controls/evidence guidance) https://github.com/OWASP/AISVS/blob/main/1.0/research/chapters/C11-Adversarial-Robustness/C11-03-Model-Extraction-Defense.md. Repository presence is not endorsement; review license, maintenance, data provenance, and threat model before adopting.

## Implementation follow-up

The project now includes `modelguard_output_defense.py`, an **opt-in online ordered probability quantizer** for a response containing a top-level array of class probabilities. It groups vectors by original argmax, maps a new vector to the first prior centroid within an L1 radius, preserves the argmax, and caps centroid memory. It can use owner-supplied trusted probability vectors at startup (`MODELGUARD_CALIBRATION_FILE`) or online first-seen centroids. It is shared by the local prediction and gateway paths when configured. By default, arbitrary upstream responses still pass through unchanged. A malformed configured response fails closed; when the cap is reached, output passes through and the event is visible in status/response headers.

This is an independent, limited adaptation **inspired by** ModelGuard-S—not the full method. The paper implementation can seed class-specific centroids from a trusted target-model dataset and includes optimized variants; this adapter's seeded vectors are grouped with a simple first-fit epsilon rule and do not implement the paper's full optimization or evaluation. Without trusted calibration data it falls back to online first-seen centroids, which is weaker. It has not yet been evaluated against adaptive extraction and is not evidence of prevention. The upstream code was inspected in a temporary clone; no code was copied into this project and no model weights or datasets were downloaded.

Enable it only for a known response contract such as `{"probabilities":[...]}`:

```bash
MODELGUARD_PROBABILITY_FIELD=probabilities \
MODELGUARD_QUANTIZATION_EPSILON=0.05 \
MODELGUARD_QUANTIZER_MAX_CENTROIDS=2048 \
python server.py
```

Before making an effectiveness claim, compare no defense, this adapter, and the official ModelGuard-S/MAD baselines on a local owned classifier. Use held-out synthetic/licensed evaluation data and random, adaptive, in-distribution, repeated-query, and multi-identity attacks; measure substitute agreement/task utility by budget, benign utility, latency, and memory-cap behavior.

# ModelGuard research notes — Phase 1 checkpoint

**Project:** Detection and Prevention of Unauthorized AI Model Extraction and Replication  
**Phase:** Research and initial decision record; implementation has not started.  
**Scope:** Authorized experiments against a student-owned model/API only.

## Research boundary and verification status

The repository already contains a focused literature review at [`literature-review.md`](literature-review.md), with ten primary and survey references, paper summaries, limitations, a proposed methodology, and a clear authorized-use boundary. This checkpoint consolidates the decisions that can be made from that material and the supplied project blueprint.

**Source-verification limitation:** This session's configured network access does not permit opening publisher, arXiv, UCI, or general GitHub pages. Therefore, links below are carried over from the repository's prior bibliography, not independently re-opened or verified in this phase. Do not describe them as newly web-verified. Before making claims dependent on a citation, the next research pass should verify the publication record, paper text, repository license, dataset license and dataset metadata from their authoritative sources. No paper or repository code was downloaded or reused in this checkpoint.

## Findings that shape the project

1. **Extraction is behavioural imitation, not necessarily parameter recovery.** An API user can use prediction responses as labels for a substitute. A substitute that agrees on a declared evaluation distribution is not necessarily the same model and need not recover the original parameters.
2. **The output schema is an experimental variable.** Class probabilities can disclose more information than a top-1 label, but label-only access should be measured rather than treated as a complete defense.
3. **Attack strategy and threat model matter.** Random queries are a reproducible baseline; adaptive queries and natural-domain samples test different assumptions. A detector evaluated only on conspicuous synthetic queries would be incomplete.
4. **Accuracy and fidelity are different outcomes.** Report substitute task accuracy against ground truth separately from substitute–teacher agreement. Add probability error only when both APIs expose scores.
5. **A detector's false alarms matter.** Evaluate benign sessions and report false-positive rate, precision/recall and detection delay alongside attack recall. Calibrate thresholds using benign validation traffic, not test results.
6. **Controls have costs and limits.** Quotas slow extraction but do not establish prevention; reduced output precision may impair legitimate use; watermarking supports ownership evidence rather than guaranteed prevention. Compare layered controls and service impact.
7. **Educational prediction is sensitive.** Use generated or appropriately licensed data, never real classmates' records, and make no real educational decisions from the prototype.

## Reading map from the existing bibliography

The full notes and links are in [`literature-review.md`](literature-review.md). These are the first papers to verify and read in full:

| Work | Use in this project | Caution to preserve |
|---|---|---|
| Tramèr et al. (2016), *Stealing Machine Learning Models via Prediction APIs* | Foundational API extraction threat models; motivates output-mode and query-budget comparisons | Do not generalize model-specific extraction results to every model/API |
| Papernot et al. (2017), *Practical Black-Box Attacks against Machine Learning* | Substitute training and iterative query-generation background | Its core objective is transferable adversarial examples, not solely model-IP theft |
| Orekondy et al. (2019), *Knockoff Nets* | Natural/public transfer-data query strategy | Image results are not direct evidence for small tabular models |
| Jagielski et al. (2020), *High Accuracy and High Fidelity Extraction of Neural Networks* | Separate fidelity, accuracy and functional equivalence | State the evaluation distribution and attacker assumptions |
| Juuti et al. (2019), *PRADA* | A detection baseline based on query-distance behaviour | Treat as a baseline with distribution assumptions, not a universal detector |
| Kesarwani et al. (2018), *Model Extraction Warning in MLaaS Paradigm* | Coverage/information-gain monitoring context | A warning score is not proof of malicious intent |
| Orekondy et al. (2020), *Prediction Poisoning* | Active output-defense comparison for future work | More complex; utility and attacker-setting dependence must be measured |
| Szyller et al. (2021), *DAWN* | Ownership/forensic watermarking context | Attribution is not prevention; verify persistence and false-ownership risks |
| Oliynyk et al. (2023), model-stealing survey | Taxonomy and bibliography expansion | Survey cutoff/classification choices matter; verify primary studies |

The bibliography also lists Atli et al. (2019/2020), *Extraction of Complex DNN Models: Real Threat or Boogeyman?* These sources form a starting set, not a completed survey of the longer candidate list in the supplied blueprint.

## Repository and library review status

No external source repository has been inspected in this checkpoint because GitHub source access was not performed. The existing project brief recommends scikit-learn, FastAPI, pandas/NumPy, SQLite/CSV and pytest for a small local tabular prototype. That is a pragmatic proposal, not a verified comparison of current versions, maintenance, licenses, or extraction-library support. Before adopting ART or any watermarking/detection implementation, inspect its current code, supported data types, license, dependency footprint and tests. Prefer a transparent custom tabular baseline where image-oriented library attacks do not fit, and document the distinction.

## Working research questions

- How does substitute fidelity change with query budget and query strategy?
- How does probability-rich output compare with label-only output at fixed query budgets?
- Can a modest behaviour monitor improve detection over request-count limits while retaining low benign false-positive rates?
- How much utility and latency does each mitigation cost?
- Which conclusions persist against adaptive or natural-like query traffic?

## Adopt / defer

**Adopt for the first prototype:** local-only owned teacher/API; generated tabular data; random-query baseline; labels versus probabilities; substitute fidelity and task accuracy; benign session generator; simple, explainable rate and query-pattern monitoring; fixed held-out evaluation set.

**Defer until the baseline is reproducible:** real student datasets, OULAD-scale ingestion, XGBoost/LightGBM, deep-learning extraction libraries, Jacobian methods, multi-client/Sybil correlation, deceptive output perturbation, watermark trigger training, Postgres/Redis/Celery, full nine-page dashboard. Each adds dependencies or methodological assumptions that need evidence and separate tests.

## Sources to verify next

The primary bibliography is in [`literature-review.md`](literature-review.md). High-priority records include:

- https://arxiv.org/abs/1609.02943
- https://arxiv.org/abs/1812.02766
- https://www.usenix.org/system/files/sec20-jagielski.pdf
- https://doi.org/10.1109/EuroSP.2019.00044
- https://arxiv.org/abs/1910.05429
- https://doi.org/10.1145/3595292

These are copied from the existing repository review and remain **pending independent verification**.

# Project brief and literature review

**Project:** Detection and Prevention of Unauthorized AI Model Extraction and Replication  
**Prepared:** 17 November 2026  
**Scope:** A starter literature review and buildable student project plan—not an exhaustive census of every paper in this fast-moving field.

> **Ethics boundary:** Run attacks only against a model you trained and an API you operate or have explicit permission to test. Start with generated data. Do not query third-party services or use real student records for this project.

## 1. The idea in plain language

Imagine you own a trained classifier, called the **teacher** or **victim** model, and let people use it through an API. A caller sends an input `x`; the API returns the teacher's prediction `f(x)`, perhaps with class-confidence scores. A caller can save many input/answer pairs and train a separate **substitute** (or **stolen**) model `g` to imitate the teacher.

The core loop is:

```text
Your training data → your teacher f → prediction API
                                      ↑       ↓
                         query inputs x   labels / scores f(x)
                                      ↓       ↓
                           query–response pairs → substitute g
```

The substitute does **not** need to be the same architecture, parameters, source code, training algorithm, or training dataset. The attacker is usually trying to reproduce the teacher's *observable behaviour* on inputs that matter. That is why this is called **functionality extraction**. It is not necessarily an exact copy of the original model.

An API's responses leak information in aggregate. A hard class label reveals which side of a decision boundary an input falls on. Confidence/probability scores reveal more—such as relative class scores and how close a response is to a boundary—so they can make learning more query-efficient. Labels-only access reduces some leakage but is not a guarantee against extraction.

### Why the project is useful

The project demonstrates two things at once:

1. **Vulnerability:** measure how well a separately trained model can imitate a model using only authorized prediction queries.
2. **Protection:** test whether query monitoring and sensible API controls can detect or slow that imitation without breaking normal service.

The goal is not to build a real student-risk product. It is a controlled security experiment using a model and data you own.

## 2. Access models and terminology

| Setting | What the tester can see | Typical question |
|---|---|---|
| **White box** | Model architecture, weights/parameters, gradients and often implementation details; access varies by threat model | Can the model be inspected or copied directly? |
| **Black box** | Inputs and returned predictions only; no weights, training code or original dataset | How much behaviour can be learned from API queries? |
| **Gray box** | Some information, such as model family, output schema, or public pre-training data, but not the full model | How does partial prior knowledge change extraction cost? |

- **Teacher / victim / oracle:** the protected model that answers requests.
- **Substitute / student / knockoff:** a separately trained model that learns from the teacher's responses. “Student” here means a machine-learning model, not a human student.
- **Query:** one input sent to the API. A query budget is the number of answers the tester can collect.
- **Fidelity:** agreement between substitute and teacher on a stated test distribution.
- **Task accuracy:** correctness against ground-truth labels. A substitute can have good accuracy without matching the teacher's mistakes, or high fidelity while inheriting the teacher's mistakes. Report both.
- **Parameter recovery:** recovering internal model parameters. This is a stronger and different objective from approximating its input-output behaviour.

## 3. Main extraction strategies

| Strategy | How it selects queries | What it teaches | Trade-off / caveat |
|---|---|---|---|
| Random / broad coverage | Sample inputs across the valid feature space | A useful baseline and broad class coverage | Can waste queries in irrelevant or invalid regions |
| Natural or public transfer data | Query unlabeled, relevant-domain examples | Can work even without the original training set or class semantics | Depends on having suitable data; out-of-distribution data may transfer poorly |
| Adaptive / uncertainty sampling | Select examples near the current substitute's uncertain regions or estimated decision boundary | Spends the budget where another answer is expected to be informative | More involved; monitor must be tested against adaptive clients, not only obvious bursts |
| Synthetic / Jacobian-guided augmentation | Generate new inputs from a substitute's current boundary/gradient information, then label them with the oracle | Iteratively improves a substitute with a small seed set | Assumptions and feasibility depend on the input representation and chosen method |
| Simple-model equation solving | Use carefully chosen inputs and outputs to infer parameters of a restricted model family | Can recover much more than general behavioural imitation | Model-specific; not the same threat as copying an arbitrary deep network |

Confidence scores can make several strategies more informative, but scores are not required in every successful attack. Extraction effort depends on model class, query distribution, allowed outputs, substitute architecture, domain and the success metric.

## 4. Literature survey: foundational and representative papers

The papers below form a focused reading list spanning attacks, detection, active defenses, watermarking and systematization. The survey papers are useful starting points for expanding the bibliography.

### 4.1 Attack methods and threat models

1. **Florian Tramèr, Fan Zhang, Ari Juels, Michael K. Reiter, and Thomas Ristenpart (2016). “Stealing Machine Learning Models via Prediction APIs.” USENIX Security 2016.** [Paper / arXiv](https://arxiv.org/abs/1609.02943) · [USENIX proceedings PDF](https://www.usenix.org/system/files/conference/usenixsecurity16/sec16_paper_tramer.pdf)  
   **Contribution:** Established practical extraction through prediction APIs. Demonstrated extraction attacks on several model families, including logistic regression, decision trees, SVMs and neural networks. Crucially, the paper reports that removing confidence values is not a complete defense.  
   **Limitations / relevance:** Experiments are tied to the model families, API behaviour and settings in the paper; results are not a universal query-cost guarantee. This is the best first paper for explaining why black-box access can still leak model behaviour.

2. **Nicolas Papernot et al. (2017). “Practical Black-Box Attacks against Machine Learning.” ASIA CCS 2017.** [ACM DOI](https://doi.org/10.1145/3052973.3053009) · [author-hosted paper](https://patrickmcdaniel.org/pubs/asiaccs17.pdf)  
   **Contribution:** Developed substitute-model training with Jacobian-based dataset augmentation: query an oracle, train a substitute, generate informative synthetic inputs, and repeat. The original work's main goal is crafting transferable adversarial examples—not model-IP theft—so cite it as a foundational query-generation/substitute-training technique, not as a pure extraction study.  
   **Limitations / relevance:** The procedure assumes a differentiable substitute and a suitable way to initialize/represent inputs; performance is task- and query-budget-dependent. It motivates an adaptive-query condition for our local experiment.

3. **Manish Kesarwani, Bhaskar Mukhoty, Vijay Arya, and Sameep Mehta (2018). “Model Extraction Warning in MLaaS Paradigm.” ACSAC 2018, pp. 371–380.** [ACM DOI](https://doi.org/10.1145/3274694.3274740)  
   **Contribution:** Studies a warning/monitoring approach that tracks query information gain and input-space coverage to estimate extraction progress and alert a service provider.  
   **Limitations / relevance:** Monitoring is a warning mechanism rather than proof of malicious intent or prevention. Coverage-based signals can be affected by normal broad usage, attacker distribution, account splitting and other deployment assumptions. It motivates reporting alert quality and false positives, not just “attack detected.”

4. **Tribhuvanesh Orekondy, Bernt Schiele, and Mario Fritz (2019). “Knockoff Nets: Stealing Functionality of Black-Box Models.” CVPR 2019.** [Paper / arXiv](https://arxiv.org/abs/1812.02766) · [project page](https://resources.mpi-inf.mpg.de/d2/orekondy/knockoff/)  
   **Contribution:** Shows a functionality-stealing setup using natural images and black-box responses, including cases where the adversary lacks the original training data, model internals and output semantics. It highlights query sample selection and substitute training as core variables.  
   **Limitations / relevance:** It is principally an image-classification study with particular data and API assumptions; its reported performance should not be transferred directly to a small tabular student project. It is useful as a contrasting natural-data strategy.

5. **Matthew Jagielski, Nicholas Carlini, David Berthelot, Alex Kurakin, and Nicolas Papernot (2020). “High Accuracy and High Fidelity Extraction of Neural Networks.” USENIX Security 2020.** [USENIX paper](https://www.usenix.org/system/files/sec20-jagielski.pdf)  
   **Contribution:** Separates extraction goals that are often conflated: task accuracy, fidelity to the teacher and functionally-equivalent extraction. Proposes query-efficient approaches and studies how well a substitute can match a neural network.  
   **Limitations / relevance:** “Success” depends on the objective and evaluated distribution; high test accuracy does not prove high fidelity everywhere. Some methods assume more structure or access than a generic public API. This paper directly informs our choice to report accuracy and agreement separately.

### 4.2 Detection and defenses

6. **Mika Juuti, Sebastian Szyller, Samuel Marchal, and N. Asokan (2019). “PRADA: Protecting Against DNN Model Stealing Attacks.” IEEE EuroS&P 2019, pp. 512–527.** [Aalto publication page / DOI](https://doi.org/10.1109/EuroSP.2019.00044) · [paper PDF](https://ssg.aalto.fi/wp-content/uploads/2019/08/EuroSP19.pdf)  
   **Contribution:** A stateful detector that examines the distribution of consecutive query distances and looks for patterns associated with synthetic extraction queries. The paper reports strong detection for the attacks and benign traffic it evaluates.  
   **Limitations / relevance:** Its assumptions about benign and attack query distributions matter. Later work shows natural-data and more realistic/adaptive attacks can change the detection problem. Treat PRADA as a reproducible baseline, not a universal detector.

7. **Buse Gul Atli, Sebastian Szyller, Mika Juuti, Samuel Marchal, and N. Asokan (2019; revised 2020). “Extraction of Complex DNN Models: Real Threat or Boogeyman?”** [arXiv paper](https://arxiv.org/abs/1910.05429)  
   **Contribution:** Re-examines Knockoff Nets and studies how architecture, output granularity and query diversity affect extraction. It also evaluates detection of out-of-distribution query patterns and discusses more realistic attackers that can evade known defenses.  
   **Limitations / relevance:** The experiments are still bounded by the evaluated image models and attacker assumptions. Its key lesson for our project is to vary the query and output conditions and not evaluate a detector against only one conspicuous synthetic-query attack.

8. **Tribhuvanesh Orekondy, Bernt Schiele, and Mario Fritz (2020). “Prediction Poisoning: Towards Defenses Against DNN Model Stealing Attacks.” ICLR 2020.** [OpenReview paper](https://openreview.net/forum?id=SyevYxHtDB)  
   **Contribution:** Proposes actively perturbing selected prediction outputs to interfere with the attacker's training objective while retaining utility for benign users; evaluates against several extraction settings.  
   **Limitations / relevance:** More computationally involved than basic rate limiting or monitoring, and its effectiveness depends on attacker and model settings. It illustrates the central utility-versus-protection trade-off; do not implement this as a first project milestone.

9. **Sebastian Szyller, Buse Gul Atli, Samuel Marchal, and N. Asokan (2021). “DAWN: Dynamic Adversarial Watermarking of Neural Networks.” ACM Multimedia 2021.** [Paper / arXiv](https://arxiv.org/abs/1906.00830)  
   **Contribution:** Dynamically changes a small subset of API responses so that, if a client trains on them, a watermark may be carried into the substitute and later support ownership verification. It does not require changing the original model's training.  
   **Limitations / relevance:** Watermarking primarily provides post-extraction evidence/attribution, not guaranteed prevention. It introduces response changes and relies on the watermark persisting and being verifiable in a suspected model. For our scope, describe it as an optional forensic layer, not the main detector.

### 4.3 Systematization / survey

10. **Daryna Oliynyk, Rudolf Mayer, and Andreas Rauber (2023). “I Know What You Trained Last Summer: A Survey on Stealing Machine Learning Models and Defences.” ACM Computing Surveys 55(14s), Article 324.** [ACM article](https://doi.org/10.1145/3595292) · [open full text](http://www.ifs.tuwien.ac.at/~mayer/publications/pdf/2023_ACM_ComputingSurveys_Oliynyk_ModelStealing.pdf)  
    **Contribution:** Organizes attacks by goals/methods and defenses into prevention, detection and ownership verification; compares query-based methods and discusses the lack of consistent evaluation.  
    **Limitations / relevance:** As any survey, it reflects its search cutoff and classification choices; use it to discover primary papers rather than substitute it for reading the key studies. The review specifically highlights inconsistent reporting of query cost/model complexity, which is a strong motivation for explicit budgets and metrics in this project.

**Further reading:** A newer broad preprint, [“A Systematic Survey of Model Extraction Attacks and Defenses: State-of-the-Art and Perspectives” (2025)](https://arxiv.org/abs/2508.15031), may help extend the related-work section. Check its publication status and verify individual claims against primary papers before citing it as settled consensus.

## 5. Comparison of attack and defense families

### Extraction methods

| Family | Strength | Main limitation | Include in our prototype? |
|---|---|---|---|
| Random queries | Simple, reproducible baseline | Often uses budget inefficiently | Yes |
| Adaptive/uncertainty queries | Targets informative regions; tests stronger monitoring | Needs a substitute loop and careful query accounting | Yes, after baseline |
| Natural/public transfer samples | Tests a realistic source of unlabeled inputs | Depends on domain/data availability | Optional |
| Jacobian-guided synthetic queries | Strong research baseline for iterative substitute learning | More complex and representation-specific | Optional extension |
| Simple-model parameter recovery | Demonstrates how restricted model families can leak more | Not representative of all neural networks | Background/optional extension only |

### Defense mechanisms

| Defense | What it does | Main limitation / trade-off |
|---|---|---|
| Authentication, quotas and rate limits | Restrict identities, volume or burst rate | Raises cost/slows extraction; alone may not stop a patient attacker or multiple accounts |
| Output minimization / score rounding | Returns fewer or lower-precision outputs | Reduces leakage but can harm legitimate uses; labels-only is not a complete guarantee |
| Query-pattern detectors (PRADA, coverage monitors) | Flag unusual distance, diversity, rate or information-gain patterns | Distribution and threshold assumptions; benign unusual clients can false-alarm; adaptive traffic can evade |
| Active output perturbation / prediction poisoning | Makes responses less useful for training a substitute | Utility, compute, latency and attack-specific robustness must be measured |
| Watermark / fingerprint (e.g. DAWN) | Supports post-hoc ownership evidence | Usually attribution rather than prevention; watermark robustness and verification matter |
| Differential privacy | Bounds influence/leakage of individual training records under its formal setting | Protects training-data privacy; does not automatically prevent copying model functionality |

Use multiple layers, but measure each separately. Avoid claiming any one control “prevents model theft” unless the experiment defines a specific attacker, query budget, utility requirement and success criterion.

## 6. Research gaps suggested by this reading

These are **project-sized gaps and evaluation weaknesses**, not claims that no one has ever addressed them:

1. **Detection generalization:** detectors are often evaluated against particular attacks and benign workloads. Test whether detection still works when query strategy changes from random/synthetic to adaptive or natural-like.
2. **False-positive and operational cost reporting:** detection accuracy alone is not enough. Benign precision, false-positive rate, detection delay and API overhead should be reported together.
3. **Identity and collaboration:** per-key rate limits and profiles can be bypassed if an adversary distributes requests across clients or coordinates multiple users. A student prototype can discuss this threat; a small single-process demo should not claim to solve it.
4. **Output-granularity trade-off:** labels-only responses reduce one channel but may still permit useful imitation. Quantify fidelity versus response richness instead of assuming that hiding probabilities solves extraction.
5. **Standardized query-efficiency evaluation:** report query counts, substitute size/training settings, model family, dataset split, attacker access and both accuracy and fidelity. A paper's “high accuracy” is not directly comparable with another paper's “high fidelity.”
6. **Utility and fairness in sensitive applications:** student-risk prediction can affect real people. A security prototype should use synthetic data, avoid deployment claims, and recognize that an accurate model can still be biased or inappropriate for educational decisions.
7. **Layered, adaptive response:** combine low-cost telemetry, account controls and a graduated response while preserving benign service. Compare each component and the combined system; disclose which kinds of attacks remain outside scope.

A defensible student contribution is not “invent a universal defense.” It is a reproducible comparison of a few query strategies plus a transparent, low-cost risk-monitoring policy, with clear utility and false-alarm measurements.

## 7. Proposed project methodology

### Research questions

- **RQ1:** How does substitute fidelity change with query budget and query strategy?
- **RQ2:** How does returning class probabilities (versus labels only) change fidelity at a fixed budget?
- **RQ3:** Can simple multi-signal monitoring detect the tested extraction behaviour earlier than a query-count-only limit, while maintaining a low benign false-positive rate?
- **RQ4:** What legitimate API utility is lost under each response/mitigation policy?

### Suggested data and technology

- **Dataset:** First use a reproducible synthetic binary-classification dataset generated with `sklearn.datasets.make_classification`. For an optional public benchmark, use the small UCI Wine classification dataset. If keeping the student-performance story, make a fully synthetic, clearly fictional feature table (for example, attendance band, practice activity and prior assessment band); do not use classmates' records or make real educational decisions from it.
- **Teacher models:** Start with logistic regression and a small random forest or MLP. A simple model makes the pipeline explainable; a second family tests whether conclusions depend on one model class.
- **Substitute:** Train a different model or same-family baseline using only the logged API pairs. Keep the teacher's training set, code and weights out of the substitute-training path.
- **Stack:** Python, scikit-learn, FastAPI for a local-only prediction API, pandas/NumPy for experiment tables, SQLite or CSV for local query logs, and pytest for basic checks. No cloud deployment is needed.
- **Isolation:** Bind to localhost or a private lab network; use an explicit test client and a query-budget cap. Preserve a fixed, untouched test set that is not sent to the API during extraction.

### Experimental conditions

1. Train and freeze a teacher; record its test accuracy and model/configuration.
2. Expose only a prediction endpoint. Run two response modes: (A) predicted class, (B) class plus confidence/probabilities.
3. Simulate **authorized** query clients with fixed budgets (for example 100, 500, 1,000, 2,000; choose sizes appropriate to the dataset): random baseline, then adaptive/uncertainty queries. Document the sampling algorithm and seed.
4. Fit a substitute only from each condition's returned pairs. Repeat seeds where feasible.
5. Compare an unprotected API, a simple rate-limit baseline and a multi-signal monitor. Calibrate thresholds using a separate development split; report results on held-out benign and test traffic.
6. Never use the API's held-out evaluation samples for substitute training. That avoids inflating fidelity.

### Metrics to report

- **Fidelity / agreement:** fraction of held-out inputs where `g(x) == f(x)`.
- **Teacher and substitute task accuracy:** each against ground-truth labels; report separately from fidelity (plus macro-F1 if class balance warrants it).
- **Query efficiency:** fidelity versus query count; queries needed to cross a stated fidelity target, if it is reached.
- **Detection:** precision, recall, false-positive rate on benign sessions, detection delay / queries until alert, and threshold.
- **Service impact:** benign prediction accuracy/utility, response latency and any requests blocked or altered.
- **Reproducibility:** dataset generator/seed, split IDs, model hyperparameters, query generation, output mode and exact API response fields.

Do not compare only final accuracy. A good graph is **fidelity vs. query budget**, with separate curves for query strategy, response mode and defense policy.

## 8. Preliminary protection architecture

1. **Model owner / teacher:** train and version the model; keep training data, weights and source code private.
2. **Local prediction API:** validate schema, authenticate if relevant, return the minimum response needed for the task, and enforce per-client quotas.
3. **Privacy-conscious telemetry:** record a pseudonymous client key, timestamp, request count, input-space novelty/coverage summaries and response mode. Avoid retaining raw sensitive inputs longer than needed for the experiment.
4. **Risk scoring:** aggregate several signals over time windows (volume/burst rate, diversity/coverage, repeated boundary-like or unusual inputs, output/response usage). A score should be calibrated against both benign and authorized attack sessions.
5. **Graduated policy:** low risk—serve normally; medium risk—throttle or require stronger authentication; high risk—temporarily pause and review. Only reduce confidence precision when doing so preserves task utility.
6. **Owner alert and forensic option:** log an auditable alert. Consider watermarking/fingerprinting as a later ownership-verification experiment, while clearly distinguishing evidence from prevention.
7. **Evaluation harness:** maintain benign and authorized attack clients, fixed query budgets, held-out test data, experiment seeds and metrics.

This layered architecture is preliminary. It should be tuned using measured false alarms and service impact, not arbitrary thresholds.

## 9. Recommended next steps

1. Read Tramèr et al. (2016), PRADA (2019), Jagielski et al. (2020), the complex-DNN follow-up (Atli et al.) and the Oliynyk et al. survey first.
2. Implement the simplest local teacher/API/query-pair/substitute loop using generated data.
3. Add confidence-vs-label-only and random-vs-adaptive comparisons.
4. Add query logging and one transparent baseline detector, then evaluate against benign sessions.
5. Present results as a prototype defense with stated limitations—not as a production-ready protection system.

## References

Full links and paper notes appear inline above. Core bibliography:

- Atli, B. G. et al. (2019/2020). *Extraction of Complex DNN Models: Real Threat or Boogeyman?* [arXiv:1910.05429](https://arxiv.org/abs/1910.05429).
- Jagielski, M. et al. (2020). *High Accuracy and High Fidelity Extraction of Neural Networks.* USENIX Security. [Paper](https://www.usenix.org/system/files/sec20-jagielski.pdf).
- Juuti, M. et al. (2019). *PRADA: Protecting Against DNN Model Stealing Attacks.* IEEE EuroS&P. [DOI](https://doi.org/10.1109/EuroSP.2019.00044).
- Kesarwani, M. et al. (2018). *Model Extraction Warning in MLaaS Paradigm.* ACSAC. [DOI](https://doi.org/10.1145/3274694.3274740).
- Oliynyk, D., Mayer, R., and Rauber, A. (2023). *I Know What You Trained Last Summer: A Survey on Stealing Machine Learning Models and Defences.* ACM Computing Surveys. [DOI](https://doi.org/10.1145/3595292).
- Orekondy, T., Schiele, B., and Fritz, M. (2019). *Knockoff Nets: Stealing Functionality of Black-Box Models.* CVPR. [arXiv:1812.02766](https://arxiv.org/abs/1812.02766).
- Orekondy, T., Schiele, B., and Fritz, M. (2020). *Prediction Poisoning: Towards Defenses Against DNN Model Stealing Attacks.* ICLR. [OpenReview](https://openreview.net/forum?id=SyevYxHtDB).
- Papernot, N. et al. (2017). *Practical Black-Box Attacks against Machine Learning.* ASIA CCS. [DOI](https://doi.org/10.1145/3052973.3053009).
- Szyller, S. et al. (2021). *DAWN: Dynamic Adversarial Watermarking of Neural Networks.* ACM Multimedia. [arXiv:1906.00830](https://arxiv.org/abs/1906.00830).
- Tramèr, F. et al. (2016). *Stealing Machine Learning Models via Prediction APIs.* USENIX Security. [arXiv:1609.02943](https://arxiv.org/abs/1609.02943).

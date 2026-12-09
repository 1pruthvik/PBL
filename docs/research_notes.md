# ModelGuard Research Notes — Verified Format, Security, Detection & UI Review

**Project:** Detection and Prevention of Unauthorized AI Model Extraction and Replication  
**Review Date:** 2026-12-09  
**Scope:** Authorized local experiments and pass-through model protection using locally owned models only.

This document consolidates the verified external research for continuing ModelGuard beyond the initial `modelguard.linear.v1` prototype. Literature summaries and taxonomy background remain in [`literature-review.md`](literature-review.md); current prototype boundaries are in [`implementation-notes.md`](implementation-notes.md) and [`model-handoff.md`](model-handoff.md).

---

## Verification Scope & Honesty Note

In this session (2026-12-09), the primary software documentation, GitHub repositories, licenses, security policies, standards documents, and arXiv records listed in Sections 1–4 were **directly fetched and inspected**.

Older bibliographic records in [`literature-review.md`](literature-review.md) whose publisher full-text PDFs were **not** opened in this session remain marked as **unverified beyond abstract/prior notes**:
- Papernot et al. (2017) ACM DOI (`https://doi.org/10.1145/3052973.3053009`) — not opened in this session.
- Kesarwani et al. (2018) ACM DOI (`https://doi.org/10.1145/3274694.3274740`) — not opened in this session.
- Jagielski et al. (2020) USENIX PDF (`https://www.usenix.org/system/files/sec20-jagielski.pdf`) — not opened in this session.
- Orekondy et al. (2020) OpenReview (`https://openreview.net/forum?id=SyevYxHtDB`) — not opened in this session.
- Szyller et al. (2021) arXiv (`https://arxiv.org/abs/1906.00830`) — not opened in this session.
- Oliynyk et al. (2023) ACM DOI (`https://doi.org/10.1145/3595292`) — not opened in this session.

No third-party source code was copied into this repository.

---

## 1. Safe Model Interchange & Runtime Options

### Option A: Constrained Coefficient JSON (`modelguard.linear.v1`, current baseline)
- **Source:** [`docs/model-handoff.md`](model-handoff.md) and [`server.py`](../server.py) (reviewed 2026-12-09)
- **License:** Project repository license ([`LICENSE`](../LICENSE))
- **What it supports:** Numeric linear regression and binary logistic regression (`<= 128` features), optional `feature_means` and positive `feature_scales`, finite bounds checks (`abs <= 1e12`), 1 MB JSON payload cap, zero external runtime dependencies.
- **Threat model & limitations:** Eliminates arbitrary Python code execution (`pickle`/`joblib`) and is trivially auditable, *but* cannot express tree ensembles (`RandomForest`, `GradientBoosting`, `XGBoost`), multi-class classifiers, or neural networks.
- **ModelGuard stance:** **Retain** as the zero-dependency fast path for linear/logistic models; insufficient alone for common non-linear models.

### Option B: ONNX + ONNX Runtime (CPU-only, schema- & op-constrained)
- **Sources reviewed (2026-12-09):**
  - ONNX Runtime repository & license: `https://raw.githubusercontent.com/microsoft/onnxruntime/main/LICENSE` (MIT License)
  - ONNX Runtime security disclosure policy: `https://raw.githubusercontent.com/microsoft/onnxruntime/main/SECURITY.md`
  - ONNX Runtime overview & docs: `https://raw.githubusercontent.com/microsoft/onnxruntime/main/README.md`, `https://onnxruntime.ai/docs/`
  - ONNX specification & checker API: `https://raw.githubusercontent.com/onnx/onnx/main/LICENSE` (Apache-2.0), `https://onnx.ai/onnx/api/checker.html`
  - `sklearn-onnx` (`skl2onnx`) converter: `https://raw.githubusercontent.com/onnx/sklearn-onnx/main/README.md`, `https://raw.githubusercontent.com/onnx/sklearn-onnx/main/LICENSE` (Apache-2.0)
  - scikit-learn persistence guidance: `https://scikit-learn.org/stable/model_persistence.html`
- **What the sources actually support:**
  - `scikit-learn`'s official persistence guide classifies **ONNX** as the *"Most secure option"* among listed scikit-learn persistence formats because it serves models without reconstructing Python objects and decouples training and serving environments.
  - `skl2onnx` converts scikit-learn models/pipelines (linear models, trees, ensembles, SVMs, MLPs) into `.onnx` graphs (up to opset 21 documented in README; not all custom estimators are supported).
  - `onnxruntime` (v1.28.0 installed locally alongside `onnx` 1.22.0) runs portable graph inference on CPU via `providers=["CPUExecutionProvider"]`.
- **Threat model & limitations:**
  - ONNX is a declarative Protocol Buffers graph, not Python bytecode, so it avoids pickle's `__reduce__` RCE primitive.
  - However, ONNX Runtime parses binary graphs in C++, so **untrusted `.onnx` files carry parser, DoS, and filesystem risks** if unconstrained: oversized allocations, external tensor data references (`external_data` pointing to arbitrary host files), custom operator libraries/domains, or malformed graphs.
  - `onnx.checker.check_model` checks graph/opset structural conformance (up to protobuf's 2 GB serialization boundary) but does **not** enforce memory/compute budgets or reject external data paths on its own.
- **ModelGuard stance:** **Adopt with strict constraints** (pending Phase 1 approval) alongside `modelguard.linear.v1`:
  - Enforce a strict upload size cap (e.g., `<= 10 MB`), parse from memory without external data (`load_external_data=False`, and explicitly reject any initializer/tensor with `external_data` or `data_location == EXTERNAL`).
  - Run `onnx.checker.check_model`, restrict allowed domains (`""`, `"ai.onnx"`, `"ai.onnx.ml"`), reject custom operators, enforce `CPUExecutionProvider` only, require a single explicit 2D numeric tensor input (`[None, N_features]` or `[1, N_features]`) with declared `feature_names` and `task` metadata, and require finite float inputs/outputs.
  - Pair with an explicit original-vs-protected parity test because `skl2onnx`/float32 conversion can introduce small floating-point differences (`~1e-6` to `1e-5`) vs scikit-learn `float64`.

### Option C: Framework-Specific Adapters (`pickle`/`joblib`, `skops`, `safetensors`)
- **Sources reviewed (2026-12-09):**
  - Python `pickle` documentation: `https://docs.python.org/3/library/pickle.html`
  - scikit-learn persistence guide: `https://scikit-learn.org/stable/model_persistence.html`
  - `skops` persistence & license: `https://skops.readthedocs.io/en/stable/persistence.html`, `https://raw.githubusercontent.com/skops-dev/skops/main/LICENSE` (MIT License)
  - Hugging Face `safetensors` README & license: `https://raw.githubusercontent.com/huggingface/safetensors/main/README.md`, `https://raw.githubusercontent.com/huggingface/safetensors/main/LICENSE` (Apache-2.0)
- **What the sources actually support & limitations:**
  - **`pickle` / `joblib` / `cloudpickle`:** Official Python and scikit-learn docs warn that loading untrusted pickle files executes arbitrary code. **Rejected permanently.**
  - **`skops`:** Avoids pickle opcodes and exposes `get_untrusted_types()` for manual type auditing, *but* requires the exact Python/library training environment, is explicitly documented by `skops` as requiring manual review of untrusted types from trusted sources only, and supports only specific Python object types. **Rejected** for untrusted/general user uploads in favor of ONNX + JSON.
  - **`safetensors`:** Pure raw-tensor + JSON-header format with zero code execution in the weights file, *but* stores tensors only without computation graph/architecture. Serving a `.safetensors` upload still requires separate executable model code (e.g. PyTorch `nn.Module` definition). **Rejected** as a standalone user-upload serving format.

---

## 2. Authentication & Rate-Limiting Approaches for a Local Model API

### Option A: Env-Configured Bearer Key (`hmac.compare_digest`) + Thread-Safe Per-Client Sliding/Token-Bucket Rate Limit + Strict Payload Bounds
- **Sources reviewed (2026-12-09):**
  - OWASP API Security Top 10 `API4:2023 Unrestricted Resource Consumption`: `https://raw.githubusercontent.com/OWASP/API-Security/master/editions/2023/en/0xa4-unrestricted-resource-consumption.md`
  - OWASP REST Security Cheat Sheet: `https://raw.githubusercontent.com/OWASP/CheatSheetSeries/master/cheatsheets/REST_Security_Cheat_Sheet.md`
  - OWASP Authentication Cheat Sheet: `https://raw.githubusercontent.com/OWASP/CheatSheetSeries/master/cheatsheets/Authentication_Cheat_Sheet.md`
  - Python `hmac` documentation: `https://docs.python.org/3/library/hmac.html`
- **What the sources actually support:**
  - OWASP API4:2023 highlights missing limits on upload size, request rate, batch sizes, memory, and execution timeouts as primary API availability/resource risks.
  - OWASP REST Security Cheat Sheet recommends stateless request authentication, standard HTTP error codes (`401`, `413`, `422`, `429`), and avoiding client-supplied trusted state.
  - Python `hmac.compare_digest` provides constant-time string/byte comparison to avoid timing side channels when checking bearer keys.
- **Threat model & limitations:**
  - Local dev server (`http://localhost:8000` over plain HTTP) has no TLS termination, identity provider, key rotation, or distributed rate-limit store (e.g., Redis).
  - In-memory IP-keyed rate limits are bypassed by distributed/Sybil clients or proxy header spoofing (hence ignore `X-Forwarded-For` in local mode and bind strictly to `127.0.0.1` by default unless overridden).
  - Optional `MODELGUARD_API_KEY` must remain outside Git and never be exposed by `/api/model` or `/api/state` (only a boolean `auth_required` indicator).
- **Current gap found in `server.py`:** `ThreadingHTTPServer` spawns threads per request, while `protected_windows` and `protected_stats` in [`server.py`](../server.py) are currently mutated without a `threading.Lock`, and HTTP `429` omits `Retry-After`.
- **ModelGuard stance:** **Adopt & harden** thread-safe in-memory per-client rate limiting + `Retry-After`, configurable `MODELGUARD_API_KEY`, configurable bounds (`MODELGUARD_RPM`, upload size limits), sanitized audit events (omitting raw feature rows by default), and distinct HTTP `401`/`413`/`422`/`429` error responses that never substitute fake predictions.

### Option B: OAuth2 / JWT Identity Provider + External Redis Gateway
- **Sources reviewed:** Same OWASP Authentication & REST Security Cheat Sheets.
- **Threat model & limitations:** Required for multi-tenant internet deployment, but adds external service dependencies (Redis, IdP, TLS proxy) unnecessary and counterproductive for a reproducible single-user local lab.
- **ModelGuard stance:** **Reject/Defer** for local prototype; document explicitly in security boundary as a non-production gap.

---

## 3. Query Monitoring & Extraction Detection Approaches

### Option A: Fixed Heuristic Thresholds / Strategy Lookup (current `server.py` `/api/run`)
- **Source:** [`server.py`](../server.py) lines 140–143 (reviewed 2026-12-09).
- **What it currently does:** Assigns hardcoded base signals `{"random": 0.24, "adaptive": 0.66, "natural": 0.39}` plus `+0.2` if step distance `< 0.16`, flagging when `signal >= 0.35`.
- **Limitations:** Not derived from benign traffic calibration, depends on knowing the simulation strategy label (`"adaptive"` vs `"random"`), and does not evaluate real `/api/predict` query streams or false-positive rates on benign workloads.
- **ModelGuard stance:** **Reject** hardcoded strategy-lookup scoring as a research detector; replace with a feature-based, benign-calibrated baseline.

### Option B: PRADA-Style Inter-Query Distance & Benign-Calibrated Rate/Diversity Monitoring
- **Sources reviewed (2026-12-09):**
  - PRADA repository & Apache-2.0 license: `https://raw.githubusercontent.com/SSGAalto/prada-protecting-against-dnn-model-stealing-attacks/master/README.md`, `https://raw.githubusercontent.com/SSGAalto/prada-protecting-against-dnn-model-stealing-attacks/master/LICENSE`
  - PRADA source files (`src/growing_set.py`, `src/growing_set_ops.py`, `src/modes.py`, `src/model_ops.py`) inspected via GitHub API/raw URLs
  - ArXiv records verified (2026-12-09):
    - Tramèr et al. (2016) `https://arxiv.org/abs/1609.02943`
    - Juuti et al. (2018/2019, PRADA) `https://arxiv.org/abs/1805.02628`
    - Orekondy et al. (2019, Knockoff Nets) `https://arxiv.org/abs/1812.02766`
    - Atli et al. (2019/2020) `https://arxiv.org/abs/1910.05429`
- **What the sources actually support:**
  - Reading PRADA's `src/growing_set.py` shows `GrowingDistanceAgent` maintains per-predicted-class growing sets, computes minimum L2 distance to previously seen queries, and evaluates Shapiro-Wilk normality (`scipy.stats.shapiro`) against a `shapiro_threshold` with `mean_dif_std` outlier updates.
  - Reading `src/modes.py` and `src/model_ops.py` reveals the reference repo targets MNIST PyTorch image models (`28x28`), uses `torch.load()` (pickle-unsafe for untrusted artifacts), relies on deprecated `scipy.misc`, and cannot be dropped unmodified into a tabular multi-format API.
- **Threat model & limitations:**
  - PRADA and Atli et al. (`arXiv:1910.05429`) note that **natural-distribution queries** (e.g. Knockoff-style queries) and **low-rate / adaptive attackers** can mimic benign inter-query distributions and evade distance-based detection.
  - A statistical deviation or detector alert is a **monitoring risk signal, not proof of malicious intent**; high false-positive rates harm legitimate callers.
- **ModelGuard stance:** **Adopt a clean-room tabular adaptation** (no wholesale code copy) for the isolated extraction research loop:
  - Combine windowed query volume with tabular nearest-neighbor distance / dispersion metrics (after standardization) **calibrated on a held-out benign traffic baseline** (reporting benign false-positive rate, attack detection rate, and queries-to-detection delay).
  - Explicitly test and report low-rate/natural-like evasion limitations.

### Option C: Output Perturbation / Postprocessors (ART `reverse_sigmoid`, `gaussian_noise`, `rounded`)
- **Sources reviewed (2026-12-09):**
  - Adversarial Robustness Toolbox (ART) repository & MIT license: `https://raw.githubusercontent.com/Trusted-AI/adversarial-robustness-toolbox/main/README.md`, `https://raw.githubusercontent.com/Trusted-AI/adversarial-robustness-toolbox/main/LICENSE`
  - ART modules inspected: `art/attacks/extraction/` (`copycat_cnn.py`, `functionally_equivalent_extraction.py`, `knockoff_nets.py`) and `art/defences/postprocessor/` (`class_labels.py`, `gaussian_noise.py`, `high_confidence.py`, `reverse_sigmoid.py`, `rounded.py`)
  - Steal-ML reference repository: `https://raw.githubusercontent.com/ftramer/Steal-ML/master/README.md` (inspected repo file list; no license file present in root)
- **Threat model & limitations:** Output perturbation modifies returned probabilities/predictions, directly breaking behavior preservation for the owner's protected API. ART extraction attacks primarily target image/neural models.
- **ModelGuard stance:** **Reject** output perturbation on the user's protected pass-through prediction API (`/api/predict`). Keep output minimization (e.g., optional confidence-score suppression in the isolated extraction study) strictly opt-in and transparent.

---

## 4. UI & Accessible 3D Explanation Approaches

### Option A: Existing Native HTML/CSS/JS Research Bench + Bundled Three.js with WCAG 2.2 Accessibility Upgrades
- **Sources reviewed (2026-12-09):**
  - Three.js license: `https://raw.githubusercontent.com/mrdoob/three.js/dev/LICENSE` (MIT License; `three` `^0.180.0` bundled locally via `esbuild`)
  - W3C WCAG 2.2 Understanding docs:
    - `https://www.w3.org/WAI/WCAG22/Understanding/non-text-content.html` (SC 1.1.1)
    - `https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html` (SC 1.4.3)
    - `https://www.w3.org/WAI/WCAG22/Understanding/keyboard.html` (SC 2.1.1)
    - `https://www.w3.org/WAI/WCAG22/Understanding/animation-from-interactions.html` (SC 2.3.3)
  - MDN `prefers-reduced-motion`: `https://developer.mozilla.org/en-US/docs/Web/CSS/@media/prefers-reduced-motion`
- **What the sources actually support:**
  - WCAG SC 2.3.3 and MDN `prefers-reduced-motion` require honoring user reduced-motion preferences by pausing or disabling non-essential continuous animations (`requestAnimationFrame` rotation/camera drift/floating particles).
  - WCAG SC 1.1.1 and 2.1.1 require a non-3D textual equivalent, keyboard-operable controls, visible focus indicators, and graceful fallback when WebGL is unavailable or fails.
- **Current gaps found in [`protection-scene.js`](../protection-scene.js), [`protection.html`](../protection.html), and [`styles.css`](../styles.css):**
  - `protection-scene.js` runs an unconditional `requestAnimationFrame` loop with no `prefers-reduced-motion` check and no manual Pause/Animate toggle.
  - No `try/catch` / WebGL-unavailable fallback state if `THREE.WebGLRenderer` fails to initialize.
  - `styles.css` lacks consistent `:focus-visible` outlines across buttons/links/inputs, and `index.html` lacks a Parity Test comparison view and model format/feature-order/output-schema transparency for ONNX vs JSON.
- **ModelGuard stance:** **Adopt** the existing native HTML/CSS/JS + local Three.js bundle and close the accessibility, reduced-motion, WebGL fallback, and UI-truthfulness gaps.

### Option B: React / Next.js + Component Library (`shadcn/ui`) + `@react-three/fiber`
- **Sources reviewed:** [`docs/uiux-research.md`](uiux-research.md).
- **Threat model & limitations:** Introduces a multi-package frontend build framework and risks reverting the custom research-bench aesthetic to a generic SaaS layout without improving model security or local verification.
- **ModelGuard stance:** **Reject**; keep the lightweight static frontend served directly by the local Python server.

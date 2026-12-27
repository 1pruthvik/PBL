# Optional Offline Gemini Synthetic Evaluation Generator

> **Offline research tool only:** Never imported by `server.py`, never used in live account predictions, and never added to `requirements.txt`. Zero extra SDK packages are required (uses Python stdlib `urllib`).

## Safety & Cost Boundaries
- Never paste `GEMINI_API_KEY` into chat, Git, logs, or reports.
- Never send real user prompts, emails, passwords, database rows, or account data to Gemini.
- Never run extraction attacks against Gemini. It is used **only** to author synthetic review-like sentences.
- Generated files are saved under ignored `instance/evaluation/` and must **not** be committed.
- Calling `--generate` may consume Gemini API quota or incur billing.

## 1. Set `GEMINI_API_KEY` Privately in PowerShell
```powershell
$env:GEMINI_API_KEY = "YOUR_KEY_HERE"
```
*(Or place `GEMINI_API_KEY=...` in your local `.env` file, which is already ignored by `.gitignore`.)*

## 2. Preview Without Calling Gemini (Dry Run)
```powershell
cd c:\Users\Pruthvik\Desktop\PBL2\PBL
.\.venv\Scripts\python.exe scripts/generate_synthetic_eval_gemini.py --dry-run
```

## 3. Generate a Small Synthetic Dataset (Explicit Opt-In)
Default: **2 sessions × 16 sentences** across 4 categories (`benign_varied`, `repeated_prompts`, `paraphrases`, `systematic_coverage` = 8 API calls total, 128 sentences). Hard caps: max 20 sessions/category, max 32 items/session.
```powershell
.\.venv\Scripts\python.exe scripts/generate_synthetic_eval_gemini.py --generate
```

## 4. Evaluate Offline (Zero API Calls)
Cross-account matching stays **OFF** by default, and monitor thresholds are **not** modified automatically:
```powershell
.\.venv\Scripts\python.exe scripts/eval_generated_dataset.py --dataset instance/evaluation/gemini_eval_<TIMESTAMP>.json
```
*(Outputs per-category alert/review rates, detection delay, and exact two-sided 95% Clopper-Pearson confidence intervals.)*

## 5. Honest Limitations & Cleanup
- Gemini-generated sentences are **synthetic** and are **not** evidence of real-world false-positive rates or model-extraction resistance.
- Delete generated datasets anytime:
  ```powershell
  Remove-Item -Recurse -Force instance/evaluation
  ```

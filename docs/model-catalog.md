# Allowlisted Local CPU/ONNX Model Catalog

ModelGuard only allows models listed in [modelguard_model_registry.py](../modelguard_model_registry.py) with **pinned commit SHAs** and **trusted Hugging Face LFS SHA-256 hashes**. Arbitrary Hugging Face repo IDs or URLs from website users are never accepted.

Weights always live outside Git, SQLite, and the public web root under `MODELGUARD_MODEL_STORE` (default: `D:\modelguard-models` on Windows, `/var/data/modelguard-models` on Linux).

## Catalog Overview

| Model ID | Task & Post-Processing | License | Approx. Size | Source / Revision |
| --- | --- | --- | ---: | --- |
| `distilbert-sst2-sentiment` | Binary English sentiment (`softmax`) | `apache-2.0` | ~255.5 MB | [`distilbert/distilbert-base-uncased-finetuned-sst-2-english`](https://huggingface.co/distilbert/distilbert-base-uncased-finetuned-sst-2-english) @ `714eb0fa89d2` |
| `distilroberta-sentfin-onnx` | 3-class financial-news headline sentiment (`softmax`: `negative`/`neutral`/`positive`) | `apache-2.0` *(card)* | ~85.5 MB | [`Dhrupal-02/distilroberta-sentfin-onnx`](https://huggingface.co/Dhrupal-02/distilroberta-sentfin-onnx) @ `dc5b078d5422` |
| `roberta-go-emotions-onnx` | 28-label multi-label emotion (`sigmoid`, threshold `0.50`) | `mit` *(dataset: Apache-2.0)* | ~125.4 MB | [`SamLowe/roberta-base-go_emotions-onnx`](https://huggingface.co/SamLowe/roberta-base-go_emotions-onnx) @ `90ee0c1c4796` |

## Important Notes & Limitations
- **`distilroberta-sentfin-onnx`:** Intended for short English financial-news headlines only (not financial advice). Its Hugging Face model card declares `apache-2.0`; the linked GitHub source repo (`Dhrupal-01/Sentiment-Analyzer`) did not have a separately indexed license. Trusted `onnx/model_int8.onnx` SHA-256: `be51b9da4ecba1f01314c8e7fce9ec38024e0464c0445090aa0f8efd405ec7a9`.
- **`roberta-go-emotions-onnx`:** Uses **independent sigmoid scores** (NOT softmax — scores do **not** sum to 1). `OrderedProbabilityQuantizer` is explicitly disabled/rejected for multi-label sigmoid outputs. Outputs reflect surface text patterns only and are **not** facts about a person's internal feelings, identity, or mental health. Trusted `onnx/model_quantized.onnx` SHA-256: `0c1981c5b479674747911c8e2228f0c4ec90bf47bf66e830f7d4fc62be082958`.

## List, Download & Verify (Manual Opt-In Only)
```powershell
cd c:\Users\Pruthvik\Desktop\PBL2\PBL

# List allowlisted models (no download)
.\.venv\Scripts\python.exe scripts/download_model.py --list

# Download DistilRoBERTa financial headline sentiment (~85.5 MB)
.\.venv\Scripts\python.exe scripts/download_model.py --model distilroberta-sentfin-onnx

# Download RoBERTa GoEmotions 28-label (~125.4 MB)
.\.venv\Scripts\python.exe scripts/download_model.py --model roberta-go-emotions-onnx

# Verify an installed model without downloading
.\.venv\Scripts\python.exe scripts/download_model.py --model distilroberta-sentfin-onnx --verify-only
```
Restart `server.py` after downloading so newly installed models are registered in the local SQLite catalog.

## Remove Local Model Files
```powershell
Remove-Item -Recurse -Force "D:\modelguard-models\distilroberta-sentfin-onnx"
Remove-Item -Recurse -Force "D:\modelguard-models\roberta-go-emotions-onnx"
```

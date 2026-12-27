"""Validated CPU-only text-to-ONNX serving adapter for DistilBERT sentiment classification.

This adapter is intentionally separate from modelguard_models.py, which only accepts
tabular 2D numeric [batch, N] ONNX tensors. Weights live outside the repository under
MODELGUARD_MODEL_STORE (never in Git, SQLite, or the public web root).
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
from pathlib import Path
from typing import Any

from modelguard_output_defense import OrderedProbabilityQuantizer

try:
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    TEXT_ONNX_AVAILABLE = True
except Exception:  # pragma: no cover - optional runtime deps
    np = None
    ort = None
    Tokenizer = None
    TEXT_ONNX_AVAILABLE = False

DEFAULT_REPO_ID = "distilbert/distilbert-base-uncased-finetuned-sst-2-english"
DEFAULT_REVISION = "714eb0fa89d2f80546fda750413ed43d93601a13"
DEFAULT_SUBDIR = "distilbert-sst2-onnx"
DEFAULT_LICENSE = "apache-2.0"


def _softmax(logits: list[float]) -> list[float]:
    m = max(logits)
    exps = [math.exp(v - m) for v in logits]
    total = sum(exps)
    if total <= 0 or not math.isfinite(total):
        raise ValueError("Model returned non-finite logits.")
    return [v / total for v in exps]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class TextOnnxClassifierAdapter:
    """Thread-safe CPU ONNX adapter for tokenized binary/multiclass text classification."""

    def __init__(
        self,
        model_dir: str | Path,
        *,
        model_id: str = "distilbert-sst2-sentiment",
        repo_id: str = DEFAULT_REPO_ID,
        revision: str = DEFAULT_REVISION,
        max_chars: int = 1000,
        max_tokens: int = 128,
        verify_checksum: bool = True,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.model_id = model_id
        self.repo_id = repo_id
        self.revision = revision
        self.max_chars = max(16, int(max_chars))
        self.max_tokens = max(8, int(max_tokens))
        self.verify_checksum = verify_checksum

        self._lock = threading.Lock()
        self._session: Any | None = None
        self._tokenizer: Any | None = None
        self._input_names: set[str] = set()
        self._id2label: dict[int, str] = {0: "NEGATIVE", 1: "POSITIVE"}
        self._load_error: str | None = None
        self._loaded_revision: str | None = None
        self._model_bytes: int | None = None

    @property
    def is_available(self) -> bool:
        if not TEXT_ONNX_AVAILABLE:
            return False
        onnx_dir = self.model_dir / "onnx"
        return (onnx_dir / "model.onnx").is_file() and (onnx_dir / "tokenizer.json").is_file()

    def status(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "repo_id": self.repo_id,
            "revision": self._loaded_revision or self.revision,
            "available": self.is_available,
            "loaded": self._session is not None,
            "model_bytes": self._model_bytes,
            "max_chars": self.max_chars,
            "max_tokens": self.max_tokens,
            "error": self._load_error,
        }

    def load(self) -> None:
        with self._lock:
            if self._session is not None:
                return
            if not TEXT_ONNX_AVAILABLE:
                self._load_error = "onnxruntime, numpy, or tokenizers package is not installed."
                raise RuntimeError(self._load_error)
            onnx_dir = self.model_dir / "onnx"
            model_path = onnx_dir / "model.onnx"
            tok_path = onnx_dir / "tokenizer.json"
            cfg_path = onnx_dir / "config.json"
            manifest_path = self.model_dir / "MODELGUARD_MANIFEST.json"

            if not model_path.is_file() or not tok_path.is_file():
                self._load_error = "Required ONNX model or tokenizer files were not found in MODELGUARD_MODEL_STORE."
                raise FileNotFoundError(self._load_error)

            if self.verify_checksum and manifest_path.is_file():
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                self._loaded_revision = manifest.get("revision")
                expected_rev = self.revision
                if expected_rev and self._loaded_revision and self._loaded_revision != expected_rev:
                    self._load_error = f"Model revision mismatch (expected {expected_rev}, found {self._loaded_revision})."
                    raise ValueError(self._load_error)
                for rel, meta in manifest.get("files", {}).items():
                    target = self.model_dir / rel
                    if not target.is_file():
                        self._load_error = f"Missing manifest file: {rel}"
                        raise FileNotFoundError(self._load_error)
                    expected_sha = meta.get("sha256")
                    if expected_sha and _sha256_file(target) != expected_sha:
                        self._load_error = f"SHA-256 verification failed for {rel}"
                        raise ValueError(self._load_error)

            if cfg_path.is_file():
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                raw_id2label = cfg.get("id2label")
                if isinstance(raw_id2label, dict) and raw_id2label:
                    self._id2label = {int(k): str(v) for k, v in raw_id2label.items()}

            tokenizer = Tokenizer.from_file(str(tok_path))
            tokenizer.enable_truncation(max_length=self.max_tokens)

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            opts.inter_op_num_threads = 1
            opts.enable_mem_pattern = True
            opts.log_severity_level = 3
            session = ort.InferenceSession(str(model_path), sess_options=opts, providers=["CPUExecutionProvider"])

            self._tokenizer = tokenizer
            self._session = session
            self._input_names = {inp.name for inp in session.get_inputs()}
            self._model_bytes = model_path.stat().st_size
            self._load_error = None

    def predict(
        self,
        text: object,
        *,
        quantizer: OrderedProbabilityQuantizer | None = None,
    ) -> dict[str, Any]:
        if not isinstance(text, str):
            raise ValueError("text must be a non-empty string.")
        if "\x00" in text:
            raise ValueError("text must not contain null bytes.")
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("text must not be empty.")
        if len(cleaned) > self.max_chars:
            raise ValueError(f"text exceeds the {self.max_chars}-character limit.")

        if self._session is None:
            self.load()

        encoded = self._tokenizer.encode(cleaned)
        input_ids = np.array([encoded.ids], dtype=np.int64)
        attention_mask = np.array([encoded.attention_mask], dtype=np.int64)
        feed: dict[str, Any] = {"input_ids": input_ids}
        if "attention_mask" in self._input_names:
            feed["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feed["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

        outputs = self._session.run(None, feed)
        logits_arr = np.asarray(outputs[0]).reshape(-1).tolist()
        if len(logits_arr) < 2 or any(not math.isfinite(float(v)) for v in logits_arr):
            raise ValueError("Model returned invalid logits.")

        probs = _softmax([float(v) for v in logits_arr])
        defense_status = "disabled"
        if quantizer is not None:
            probs, defense_status = quantizer.apply(probs)

        pred_idx = max(range(len(probs)), key=probs.__getitem__)
        label = self._id2label.get(pred_idx, str(pred_idx))
        return {
            "prediction": label,
            "label": label,
            "score": round(float(probs[pred_idx]), 6),
            "probabilities": [round(float(p), 6) for p in probs],
            "labels": [self._id2label.get(i, str(i)) for i in range(len(probs))],
            "model_id": self.model_id,
            "revision": self._loaded_revision or self.revision,
            "tokens_processed": len(encoded.ids),
            "output_defense_status": defense_status,
        }

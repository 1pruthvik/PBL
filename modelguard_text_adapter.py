"""Validated CPU-only text-to-ONNX serving adapter for single-label (softmax)
and multi-label (independent sigmoid) text classification models.

This adapter is intentionally separate from modelguard_models.py, which only accepts
tabular 2D numeric [batch, N] ONNX tensors. Weights live outside the repository under
MODELGUARD_MODEL_STORE (never in Git, SQLite, or the public web root).
"""
from __future__ import annotations

import json
import math
import threading
from pathlib import Path
from typing import Any

from modelguard_model_registry import MODEL_REGISTRY, ModelSpec, sha256_file, verify_pinned_onnx_hash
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


def _sigmoid(logits: list[float]) -> list[float]:
    out: list[float] = []
    for v in logits:
        clamped = max(-50.0, min(50.0, float(v)))
        out.append(1.0 / (1.0 + math.exp(-clamped)))
    return out


class TextOnnxClassifierAdapter:
    """Thread-safe CPU ONNX adapter supporting softmax (single-label) and sigmoid (multi-label)."""

    def __init__(
        self,
        model_dir: str | Path,
        *,
        model_id: str = "distilbert-sst2-sentiment",
        repo_id: str = DEFAULT_REPO_ID,
        revision: str = DEFAULT_REVISION,
        post_processing: str = "softmax",
        onnx_relpath: str = "onnx/model.onnx",
        config_relpath: str = "onnx/config.json",
        tokenizer_relpath: str = "onnx/tokenizer.json",
        expected_onnx_sha256: str = "",
        multilabel_threshold: float = 0.50,
        max_chars: int = 1000,
        max_tokens: int = 128,
        verify_checksum: bool = True,
    ) -> None:
        if post_processing not in ("softmax", "sigmoid"):
            raise ValueError("post_processing must be 'softmax' or 'sigmoid'.")
        self.model_dir = Path(model_dir)
        self.model_id = model_id
        self.repo_id = repo_id
        self.revision = revision
        self.post_processing = post_processing
        self.onnx_relpath = onnx_relpath
        self.config_relpath = config_relpath
        self.tokenizer_relpath = tokenizer_relpath
        self.expected_onnx_sha256 = expected_onnx_sha256
        self.multilabel_threshold = float(multilabel_threshold)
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

    @classmethod
    def from_spec(cls, model_store: str | Path, spec: ModelSpec) -> "TextOnnxClassifierAdapter":
        return cls(
            Path(model_store) / spec.subdir,
            model_id=spec.model_id,
            repo_id=spec.repo_id,
            revision=spec.revision,
            post_processing=spec.post_processing,
            onnx_relpath=spec.onnx_relpath,
            config_relpath=spec.config_relpath,
            tokenizer_relpath=spec.tokenizer_relpath,
            expected_onnx_sha256=spec.expected_onnx_sha256,
            multilabel_threshold=spec.default_threshold if spec.default_threshold is not None else 0.50,
            max_chars=spec.max_chars,
            max_tokens=spec.max_tokens,
        )

    @property
    def is_available(self) -> bool:
        if not TEXT_ONNX_AVAILABLE:
            return False
        return (self.model_dir / self.onnx_relpath).is_file() and (self.model_dir / self.tokenizer_relpath).is_file()

    def status(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "repo_id": self.repo_id,
            "revision": self._loaded_revision or self.revision,
            "post_processing": self.post_processing,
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
            model_path = self.model_dir / self.onnx_relpath
            tok_path = self.model_dir / self.tokenizer_relpath
            cfg_path = self.model_dir / self.config_relpath
            manifest_path = self.model_dir / "MODELGUARD_MANIFEST.json"

            if not model_path.is_file() or not tok_path.is_file():
                self._load_error = "Required ONNX model or tokenizer files were not found in MODELGUARD_MODEL_STORE."
                raise FileNotFoundError(self._load_error)

            if self.verify_checksum:
                spec = MODEL_REGISTRY.get(self.model_id)
                if spec is not None:
                    verify_pinned_onnx_hash(model_path, spec)
                elif self.expected_onnx_sha256:
                    actual = sha256_file(model_path).lower()
                    exp = self.expected_onnx_sha256.strip().lower()
                    if (len(exp) == 64 and actual != exp) or (len(exp) < 64 and not actual.startswith(exp)):
                        self._load_error = f"SHA-256 verification failed for {self.onnx_relpath}"
                        raise ValueError(self._load_error)

                if manifest_path.is_file():
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    self._loaded_revision = manifest.get("revision")
                    if self.revision and self._loaded_revision and self._loaded_revision != self.revision:
                        self._load_error = f"Model revision mismatch (expected {self.revision}, found {self._loaded_revision})."
                        raise ValueError(self._load_error)
                    for rel, meta in manifest.get("files", {}).items():
                        target = self.model_dir / rel
                        if not target.is_file():
                            self._load_error = f"Missing manifest file: {rel}"
                            raise FileNotFoundError(self._load_error)
                        expected_sha = meta.get("sha256")
                        if expected_sha and sha256_file(target) != expected_sha:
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
        threshold: float | None = None,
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

        if self.post_processing == "sigmoid" and quantizer is not None:
            raise ValueError("OrderedProbabilityQuantizer applies only to single-label simplex probability vectors, not multi-label sigmoid outputs.")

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

        float_logits = [float(v) for v in logits_arr]

        if self.post_processing == "sigmoid":
            eff_threshold = self.multilabel_threshold if threshold is None else float(threshold)
            if not (0.0 < eff_threshold < 1.0):
                raise ValueError("threshold must be strictly between 0 and 1.")
            scores = _sigmoid(float_logits)
            label_pairs = [
                (self._id2label.get(i, str(i)), round(float(scores[i]), 6))
                for i in range(len(scores))
            ]
            label_pairs.sort(key=lambda item: item[1], reverse=True)
            active = [{"label": lbl, "score": sc} for lbl, sc in label_pairs if sc >= eff_threshold]
            top_scores = [{"label": lbl, "score": sc} for lbl, sc in label_pairs[:5]]
            return {
                "post_processing": "sigmoid",
                "threshold": eff_threshold,
                "active_labels": active,
                "top_scores": top_scores,
                "label_scores": {lbl: sc for lbl, sc in label_pairs},
                "model_id": self.model_id,
                "revision": self._loaded_revision or self.revision,
                "tokens_processed": len(encoded.ids),
                "output_defense_status": "not_applicable_multilabel",
                "disclaimer": "Scores reflect surface text patterns only; they are not facts about a person's internal feelings, identity, or mental health.",
            }

        probs = _softmax(float_logits)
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
            "post_processing": "softmax",
            "model_id": self.model_id,
            "revision": self._loaded_revision or self.revision,
            "tokens_processed": len(encoded.ids),
            "output_defense_status": defense_status,
        }

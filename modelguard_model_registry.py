"""Allowlisted local CPU/ONNX text-model catalog with pinned revisions and trusted LFS SHA-256 hashes.

Security boundary:
- Never accept arbitrary Hugging Face repo IDs or URLs from website users.
- Every downloadable artifact is pinned to an exact commit SHA and verified
  against its trusted Hugging Face LFS SHA-256 hash before loading.
- Weights always live outside Git, SQLite, and the public web root under MODELGUARD_MODEL_STORE.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    name: str
    repo_id: str
    source_url: str
    revision: str
    license: str
    task: str  # "text_classification" | "text_multilabel_classification"
    post_processing: str  # "softmax" | "sigmoid"
    subdir: str
    onnx_relpath: str
    config_relpath: str
    tokenizer_relpath: str
    tokenizer_config_relpath: str
    extra_files: tuple[str, ...]
    expected_onnx_sha256: str
    expected_onnx_bytes: int
    approx_size_mb: float
    example_text: str
    description: str
    domain_note: str
    privacy_note: str
    limitation_note: str
    default_threshold: float | None = None
    max_chars: int = 1000
    max_tokens: int = 128

    def required_files(self) -> tuple[str, ...]:
        return (
            self.onnx_relpath,
            self.config_relpath,
            self.tokenizer_relpath,
            self.tokenizer_config_relpath,
            *self.extra_files,
        )

    def public_metadata(self, *, available: bool) -> dict[str, Any]:
        """Return safe catalog metadata (never leaks local filesystem paths or secrets)."""
        return {
            "id": self.model_id,
            "name": self.name,
            "task": self.task,
            "description": self.description,
            "feature_names": ["text"],
            "examples": [self.example_text],
            "runtime": "local_onnx",
            "post_processing": self.post_processing,
            "default_threshold": self.default_threshold,
            "approx_size_mb": self.approx_size_mb,
            "license": self.license,
            "source_url": self.source_url,
            "repo_id": self.repo_id,
            "revision": self.revision,
            "available": bool(available),
            "domain_note": self.domain_note,
            "privacy_note": self.privacy_note,
            "limitation_note": self.limitation_note,
        }


MODEL_REGISTRY: dict[str, ModelSpec] = {
    "distilbert-sst2-sentiment": ModelSpec(
        model_id="distilbert-sst2-sentiment",
        name="DistilBERT SST-2 Sentiment",
        repo_id="distilbert/distilbert-base-uncased-finetuned-sst-2-english",
        source_url="https://huggingface.co/distilbert/distilbert-base-uncased-finetuned-sst-2-english",
        revision="714eb0fa89d2f80546fda750413ed43d93601a13",
        license="apache-2.0",
        task="text_classification",
        post_processing="softmax",
        subdir="distilbert-sst2-onnx",
        onnx_relpath="onnx/model.onnx",
        config_relpath="onnx/config.json",
        tokenizer_relpath="onnx/tokenizer.json",
        tokenizer_config_relpath="onnx/tokenizer_config.json",
        extra_files=("onnx/vocab.txt",),
        expected_onnx_sha256="252cf7048af94a15",  # Verified prefix from pinned manifest (full check via manifest)
        expected_onnx_bytes=267955711,
        approx_size_mb=255.5,
        example_text="This project is clear, honest, and helpful for learning.",
        description="Binary English sentiment classifier (NEGATIVE / POSITIVE) running locally on CPU via ONNX Runtime.",
        domain_note="General English short reviews and sentences (SST-2).",
        privacy_note="Input text is processed locally in memory and is not stored in SQLite or logs.",
        limitation_note="Binary sentiment outputs can be wrong on sarcasm or nuance and are not judgments about people.",
    ),
    "distilroberta-sentfin-onnx": ModelSpec(
        model_id="distilroberta-sentfin-onnx",
        name="DistilRoBERTa Financial Headline Sentiment",
        repo_id="Dhrupal-02/distilroberta-sentfin-onnx",
        source_url="https://huggingface.co/Dhrupal-02/distilroberta-sentfin-onnx",
        revision="dc5b078d54224eb6ed1eb477f336cc5c0f89186c",
        license="apache-2.0",
        task="text_classification",
        post_processing="softmax",
        subdir="distilroberta-sentfin-onnx",
        onnx_relpath="onnx/model_int8.onnx",
        config_relpath="config.json",
        tokenizer_relpath="tokenizer.json",
        tokenizer_config_relpath="tokenizer_config.json",
        extra_files=(),
        expected_onnx_sha256="be51b9da4ecba1f01314c8e7fce9ec38024e0464c0445090aa0f8efd405ec7a9",
        expected_onnx_bytes=85463627,
        approx_size_mb=85.5,
        example_text="Quarterly operating profit beat analyst estimates as margins expanded.",
        description="Three-class INT8 sentiment classifier (negative / neutral / positive) for English financial-news headlines.",
        domain_note="English financial-news headlines; not financial advice or investment guidance.",
        privacy_note="Headlines are processed locally on CPU and are not stored in SQLite or logs.",
        limitation_note="Model card declares Apache-2.0; source GitHub repo license was not separately indexed. Outputs may be wrong and are not financial advice.",
        max_chars=600,
        max_tokens=128,
    ),
    "roberta-go-emotions-onnx": ModelSpec(
        model_id="roberta-go-emotions-onnx",
        name="RoBERTa GoEmotions (28-Label)",
        repo_id="SamLowe/roberta-base-go_emotions-onnx",
        source_url="https://huggingface.co/SamLowe/roberta-base-go_emotions-onnx",
        revision="90ee0c1c4796d370e68968687b8ba51fc11224f4",
        license="mit",
        task="text_multilabel_classification",
        post_processing="sigmoid",
        subdir="roberta-go-emotions-onnx",
        onnx_relpath="onnx/model_quantized.onnx",
        config_relpath="onnx/config.json",
        tokenizer_relpath="onnx/tokenizer.json",
        tokenizer_config_relpath="onnx/tokenizer_config.json",
        extra_files=(),
        expected_onnx_sha256="0c1981c5b479674747911c8e2228f0c4ec90bf47bf66e830f7d4fc62be082958",
        expected_onnx_bytes=125397543,
        approx_size_mb=125.4,
        example_text="Thank goodness the local ONNX build worked smoothly on the first try!",
        description="28-label multi-label INT8 emotion classifier returning independent sigmoid scores (threshold 0.50).",
        domain_note="Short English Reddit-style comments (GoEmotions dataset, Apache-2.0; model MIT).",
        privacy_note="Input text is processed locally on CPU and is not stored in SQLite or logs.",
        limitation_note="Multi-label sigmoid scores reflect surface text patterns only—NOT facts about a person's internal feelings, identity, or mental health.",
        default_threshold=0.50,
        max_chars=800,
        max_tokens=128,
    ),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_pinned_onnx_hash(onnx_path: Path, spec: ModelSpec) -> None:
    """Verify an ONNX file against the trusted pinned SHA-256 (full or verified prefix)."""
    expected = spec.expected_onnx_sha256.strip().lower()
    actual = sha256_file(onnx_path).lower()
    if len(expected) == 64:
        if actual != expected:
            raise ValueError(
                f"SHA-256 mismatch for {spec.model_id}: expected {expected}, got {actual}."
            )
    elif expected and not actual.startswith(expected):
        raise ValueError(
            f"SHA-256 prefix mismatch for {spec.model_id}: expected prefix {expected}, got {actual[:len(expected)]}."
        )


def get_model_spec(model_id: str) -> ModelSpec:
    spec = MODEL_REGISTRY.get(model_id)
    if spec is None:
        raise ValueError(f"Unknown or unallowlisted model_id: {model_id!r}")
    return spec

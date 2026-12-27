"""One-time, pinned, SHA-256-verified downloader for DistilBERT SST-2 ONNX artifacts.

Run manually in a Render shell or build/setup step — NEVER inside an inference request.
Writes outside the repository into MODELGUARD_MODEL_STORE (never into Git or SQLite).
Refuses to silently fall back to a different model or revision.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from huggingface_hub import hf_hub_download

REPO_ID = "distilbert/distilbert-base-uncased-finetuned-sst-2-english"
PINNED_REVISION = "714eb0fa89d2f80546fda750413ed43d93601a13"
LICENSE = "apache-2.0"
SUBDIR = "distilbert-sst2-onnx"
REQUIRED_FILES = (
    "onnx/model.onnx",
    "onnx/config.json",
    "onnx/tokenizer.json",
    "onnx/tokenizer_config.json",
    "onnx/vocab.txt",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_existing(dest: Path) -> bool:
    manifest_path = dest / "MODELGUARD_MANIFEST.json"
    if not manifest_path.is_file():
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("repo_id") != REPO_ID or manifest.get("revision") != PINNED_REVISION:
        raise SystemExit(
            f"Manifest mismatch in {dest}: expected {REPO_ID}@{PINNED_REVISION}, "
            f"found {manifest.get('repo_id')}@{manifest.get('revision')}"
        )
    for rel in REQUIRED_FILES:
        meta = manifest.get("files", {}).get(rel)
        target = dest / rel
        if not meta or not target.is_file():
            return False
        if _sha256(target) != meta.get("sha256"):
            raise SystemExit(f"SHA-256 mismatch for {target}; refusing to use corrupted weights.")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Download pinned DistilBERT ONNX weights to MODELGUARD_MODEL_STORE")
    default_store = os.environ.get("MODELGUARD_MODEL_STORE", "").strip() or (
        r"D:\modelguard-models" if os.name == "nt" else "/var/data/modelguard-models"
    )
    parser.add_argument("--store", default=default_store, help="External model store root directory")
    parser.add_argument("--verify-only", action="store_true", help="Only verify existing files against manifest")
    args = parser.parse_args()

    dest = Path(args.store).expanduser() / SUBDIR
    dest.mkdir(parents=True, exist_ok=True)

    if verify_existing(dest):
        print(f"OK: verified {REPO_ID}@{PINNED_REVISION} at {dest}")
        return 0
    if args.verify_only:
        print(f"MISSING or incomplete artifacts at {dest}", file=sys.stderr)
        return 1

    manifest: dict = {"repo_id": REPO_ID, "revision": PINNED_REVISION, "license": LICENSE, "files": {}}
    for rel in REQUIRED_FILES:
        downloaded = Path(
            hf_hub_download(
                repo_id=REPO_ID,
                filename=rel,
                revision=PINNED_REVISION,
                local_dir=str(dest),
            )
        )
        size = downloaded.stat().st_size
        digest = _sha256(downloaded)
        manifest["files"][rel] = {"bytes": size, "sha256": digest}
        print(f"Downloaded {rel}: {size:,} bytes | sha256={digest[:16]}...")

    (dest / "MODELGUARD_MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Manifest written to {dest / 'MODELGUARD_MANIFEST.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

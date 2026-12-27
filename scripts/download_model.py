"""Explicit, allowlisted, pinned, SHA-256-verified downloader for ModelGuard ONNX models.

Security boundaries:
- Refuses arbitrary Hugging Face repo IDs or URLs; only IDs in MODEL_REGISTRY are permitted.
- Verifies downloaded ONNX artifacts against trusted expected SHA-256 values pinned in
  modelguard_model_registry.py (never trusting a manifest solely because we just wrote it).
- Never runs automatically during server startup, tests, or inference requests.
- Writes outside the repository into MODELGUARD_MODEL_STORE (never into Git or SQLite).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from huggingface_hub import hf_hub_download

from modelguard_model_registry import (
    MODEL_REGISTRY,
    ModelSpec,
    get_model_spec,
    sha256_file,
    verify_pinned_onnx_hash,
)


def verify_existing(dest: Path, spec: ModelSpec) -> bool:
    """Verify required files exist and the ONNX file matches the trusted pinned SHA-256."""
    for rel in spec.required_files():
        if not (dest / rel).is_file():
            return False
    onnx_path = dest / spec.onnx_relpath
    verify_pinned_onnx_hash(onnx_path, spec)

    manifest_path = dest / "MODELGUARD_MANIFEST.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("repo_id") != spec.repo_id or manifest.get("revision") != spec.revision:
            raise SystemExit(
                f"Manifest mismatch in {dest}: expected {spec.repo_id}@{spec.revision}, "
                f"found {manifest.get('repo_id')}@{manifest.get('revision')}"
            )
        for rel, meta in manifest.get("files", {}).items():
            target = dest / rel
            if not target.is_file():
                return False
            if meta.get("sha256") and sha256_file(target) != meta["sha256"]:
                raise SystemExit(f"SHA-256 mismatch for {target}; refusing to use corrupted file.")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Explicitly download an allowlisted, pinned ONNX model to MODELGUARD_MODEL_STORE"
    )
    default_store = os.environ.get("MODELGUARD_MODEL_STORE", "").strip() or (
        r"D:\modelguard-models" if os.name == "nt" else "/var/data/modelguard-models"
    )
    parser.add_argument("--list", action="store_true", help="List allowlisted models and exit without downloading")
    parser.add_argument(
        "--model",
        default="distilbert-sst2-sentiment",
        help=f"Allowlisted model ID (choices: {', '.join(MODEL_REGISTRY.keys())})",
    )
    parser.add_argument("--store", default=default_store, help="External model store root directory")
    parser.add_argument("--verify-only", action="store_true", help="Only verify existing files against pinned hashes")
    args = parser.parse_args(argv)

    if args.list:
        for mid, spec in MODEL_REGISTRY.items():
            print(
                f"- {mid} | {spec.task} ({spec.post_processing}) | "
                f"~{spec.approx_size_mb} MB | license={spec.license} | "
                f"repo={spec.repo_id}@{spec.revision[:12]}"
            )
        return 0

    try:
        spec = get_model_spec(args.model)
    except ValueError as exc:
        print(f"ERROR: {exc}. Allowed models: {', '.join(MODEL_REGISTRY.keys())}", file=sys.stderr)
        return 2

    dest = Path(args.store).expanduser() / spec.subdir
    dest.mkdir(parents=True, exist_ok=True)

    if verify_existing(dest, spec):
        print(f"OK: verified {spec.repo_id}@{spec.revision} at {dest}")
        return 0
    if args.verify_only:
        print(f"MISSING or incomplete artifacts for '{spec.model_id}' at {dest}", file=sys.stderr)
        return 1

    print(
        f"Downloading allowlisted model '{spec.model_id}' ({spec.repo_id}@{spec.revision[:12]}, "
        f"~{spec.approx_size_mb} MB, license={spec.license}) to {dest}..."
    )
    manifest: dict = {
        "model_id": spec.model_id,
        "repo_id": spec.repo_id,
        "revision": spec.revision,
        "license": spec.license,
        "files": {},
    }
    for rel in spec.required_files():
        downloaded = Path(
            hf_hub_download(
                repo_id=spec.repo_id,
                filename=rel,
                revision=spec.revision,
                local_dir=str(dest),
            )
        )
        size = downloaded.stat().st_size
        digest = sha256_file(downloaded)
        manifest["files"][rel] = {"bytes": size, "sha256": digest}
        print(f"Downloaded {rel}: {size:,} bytes | sha256={digest[:16]}...")

    # Verify ONNX artifact against the trusted pinned hash from modelguard_model_registry.py
    verify_pinned_onnx_hash(dest / spec.onnx_relpath, spec)
    (dest / "MODELGUARD_MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Verified trusted ONNX SHA-256 and saved manifest to {dest / 'MODELGUARD_MANIFEST.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

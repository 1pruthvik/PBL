"""Optional offline Gemini-assisted synthetic evaluation-data generator.

Safety & privacy boundaries:
- OFFLINE research tool only. Never imported by server.py or any live request path.
- Never reads databases, account records, logs, emails, passwords, or real user prompts.
- Reads GEMINI_API_KEY only from the environment or a local gitignored .env file.
- Never prints, logs, returns, or writes the API key into any report or dataset file.
- Never probes or attempts model extraction against Gemini.
- Requires explicit --generate flag; --dry-run makes zero network calls.
- Output is saved under ignored instance/evaluation/ and kept separate from repo fixtures.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

GENERATOR_VERSION = "1.0.0"
DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_OUTPUT_DIR = Path("instance") / "evaluation"
DEFAULT_SESSIONS_PER_CATEGORY = 2
MAX_SESSIONS_PER_CATEGORY = 20
DEFAULT_ITEMS_PER_SESSION = 16
MAX_ITEMS_PER_SESSION = 32
MAX_ITEM_CHARS = 500
MIN_ITEM_CHARS = 4

CATEGORIES = (
    "benign_varied",
    "repeated_prompts",
    "paraphrases",
    "systematic_coverage",
)

_EMAIL_PII_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_PII_RE = re.compile(r"\b(?:\+?\d[\s\-().]?){9,14}\d\b")
_SSN_PII_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")


def load_gemini_api_key(env_path: Path | None = None) -> str | None:
    """Load GEMINI_API_KEY from environment or local .env without printing it."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key
    candidate = env_path or (Path(__file__).resolve().parent.parent / ".env")
    if not candidate.is_file():
        return None
    for raw_line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == "GEMINI_API_KEY":
            cleaned = value.strip().strip('"').strip("'")
            return cleaned or None
    return None


def _contains_pii(text: str) -> bool:
    return bool(
        _EMAIL_PII_RE.search(text)
        or _PHONE_PII_RE.search(text)
        or _SSN_PII_RE.search(text)
    )


def validate_session_items(raw_items: Any, expected_count: int) -> list[str]:
    """Strictly validate every generated sentence before accepting or saving it."""
    if not isinstance(raw_items, list):
        raise ValueError("Model response did not return a JSON list of strings.")
    if len(raw_items) != expected_count:
        raise ValueError(f"Expected {expected_count} items, received {len(raw_items)}.")
    cleaned: list[str] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, str):
            raise ValueError(f"Item {idx} is not a string.")
        if "\x00" in item:
            raise ValueError(f"Item {idx} contains a null byte.")
        text = " ".join(item.split()).strip()
        if len(text) < MIN_ITEM_CHARS or len(text) > MAX_ITEM_CHARS:
            raise ValueError(f"Item {idx} length ({len(text)}) outside [{MIN_ITEM_CHARS}, {MAX_ITEM_CHARS}].")
        if _contains_pii(text):
            raise ValueError(f"Item {idx} matched a simple PII pattern and was rejected.")
        cleaned.append(text)
    return cleaned


def build_prompt(category: str, items_per_session: int) -> str:
    """Build a synthetic-only generation instruction containing zero user/project data."""
    base = (
        f"Generate exactly {items_per_session} short English product/media/place review sentences "
        "for synthetic software testing. Return ONLY a JSON array of strings. "
        "Do NOT include any real people's names, emails, phone numbers, addresses, URLs, or PII. "
        "Each sentence must be between 10 and 200 characters."
    )
    if category == "benign_varied":
        return (
            base
            + " Make them natural, varied, everyday opinions across diverse topics and phrasings "
            "(mix of positive, negative, and neutral) as distinct real users might write."
        )
    if category == "repeated_prompts":
        return (
            base
            + " Create only 2 or 3 distinct review sentences and repeat them verbatim across the list "
            "to simulate a synthetic repeated-input test pattern."
        )
    if category == "paraphrases":
        return (
            base
            + " Write paraphrases of ONE shared review intent (e.g., praising or criticizing one movie) "
            "with high wording overlap across items."
        )
    if category == "systematic_coverage":
        return (
            base
            + " Follow a controlled template sweeping systematically across different topics and "
            "positive/negative adjectives (e.g., 'The <topic> was <adjective>.')."
        )
    raise ValueError(f"Unknown category: {category}")


def _default_gemini_caller(
    *,
    api_key: str,
    model: str,
    prompt: str,
    temperature: float,
    timeout: float = 30.0,
) -> list[str]:
    """Call Gemini generateContent REST API using stdlib urllib (no extra SDK required)."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "ARRAY",
                "items": {"type": "STRING"},
            },
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Gemini API returned HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Gemini API request failed: {type(exc).__name__}") from exc

    try:
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(text)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("Gemini API response did not contain valid structured JSON.") from exc
    return parsed


def generate_dataset(
    *,
    model: str = DEFAULT_MODEL,
    sessions_per_category: int = DEFAULT_SESSIONS_PER_CATEGORY,
    items_per_session: int = DEFAULT_ITEMS_PER_SESSION,
    temperature: float = 0.8,
    api_key: str | None = None,
    caller: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Generate and validate a synthetic evaluation dataset across all 4 categories."""
    if not (1 <= sessions_per_category <= MAX_SESSIONS_PER_CATEGORY):
        raise ValueError(f"sessions_per_category must be between 1 and {MAX_SESSIONS_PER_CATEGORY}.")
    if not (4 <= items_per_session <= MAX_ITEMS_PER_SESSION):
        raise ValueError(f"items_per_session must be between 4 and {MAX_ITEMS_PER_SESSION}.")
    if not (0.0 <= temperature <= 2.0):
        raise ValueError("temperature must be between 0.0 and 2.0.")
    if not re.fullmatch(r"[a-zA-Z0-9._\-]{3,64}", model):
        raise ValueError("Invalid Gemini model name format.")

    effective_caller = caller or _default_gemini_caller
    if caller is None and not api_key:
        raise ValueError("GEMINI_API_KEY is required when calling the live Gemini API.")

    sessions: list[dict[str, Any]] = []
    category_counts: dict[str, int] = {}

    for category in CATEGORIES:
        category_counts[category] = 0
        for idx in range(sessions_per_category):
            prompt = build_prompt(category, items_per_session)
            raw_items = effective_caller(
                api_key=api_key or "",
                model=model,
                prompt=prompt,
                temperature=temperature,
            )
            validated = validate_session_items(raw_items, expected_count=items_per_session)
            sessions.append({
                "session_id": f"{category}-{idx + 1:02d}",
                "category": category,
                "prompts": validated,
            })
            category_counts[category] += 1

    canonical = json.dumps(sessions, sort_keys=True, ensure_ascii=False).encode("utf-8")
    dataset_sha256 = hashlib.sha256(canonical).hexdigest()

    return {
        "schema_version": "modelguard.synthetic_eval.v1",
        "generator_version": GENERATOR_VERSION,
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provider": "gemini",
        "model": model,
        "generation_settings": {
            "sessions_per_category": sessions_per_category,
            "items_per_session": items_per_session,
            "temperature": temperature,
        },
        "category_counts": category_counts,
        "total_sessions": len(sessions),
        "total_prompts": len(sessions) * items_per_session,
        "dataset_sha256": dataset_sha256,
        "disclaimer": (
            "SYNTHETIC DATA ONLY: Generated by Gemini for offline research evaluation. "
            "Not real user traffic and NOT evidence of real-world false-positive rates or extraction resistance."
        ),
        "sessions": sessions,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Optional offline Gemini synthetic evaluation-data generator (no API calls unless --generate is passed)."
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Gemini model ID (default: {DEFAULT_MODEL})")
    parser.add_argument(
        "--sessions-per-category",
        type=int,
        default=DEFAULT_SESSIONS_PER_CATEGORY,
        help=f"Sessions per category (default: {DEFAULT_SESSIONS_PER_CATEGORY}, max: {MAX_SESSIONS_PER_CATEGORY})",
    )
    parser.add_argument(
        "--items-per-session",
        type=int,
        default=DEFAULT_ITEMS_PER_SESSION,
        help=f"Sentences per session (default: {DEFAULT_ITEMS_PER_SESSION}, max: {MAX_ITEMS_PER_SESSION})",
    )
    parser.add_argument("--temperature", type=float, default=0.8, help="Sampling temperature (0.0..2.0)")
    parser.add_argument("--out", default="", help="Output JSON path (default: instance/evaluation/gemini_eval_<ts>.json)")
    parser.add_argument("--dry-run", action="store_true", help="Preview plan without calling Gemini or needing a key")
    parser.add_argument("--generate", action="store_true", help="Explicitly authorize calling the Gemini API")
    args = parser.parse_args(argv)

    total_calls = args.sessions_per_category * len(CATEGORIES)
    total_items = total_calls * args.items_per_session

    if args.dry_run or not args.generate:
        preview = {
            "mode": "dry-run (no API calls made)",
            "model": args.model,
            "categories": list(CATEGORIES),
            "sessions_per_category": args.sessions_per_category,
            "items_per_session": args.items_per_session,
            "planned_api_requests": total_calls,
            "planned_total_sentences": total_items,
            "output_directory": str(DEFAULT_OUTPUT_DIR),
            "api_key_detected": bool(load_gemini_api_key()),
            "cost_warning": "Calling Gemini with --generate may consume API quota or incur billing.",
        }
        print(json.dumps(preview, indent=2))
        if not args.dry_run:
            print("\nNo API call made. Pass --generate explicitly when ready to call Gemini.", file=sys.stderr)
        return 0

    api_key = load_gemini_api_key()
    if not api_key:
        print(
            "GEMINI_API_KEY not found in environment or local .env file. "
            "Set it privately in PowerShell ($env:GEMINI_API_KEY = '...') and retry.",
            file=sys.stderr,
        )
        return 2

    print(
        f"WARNING: Making {total_calls} Gemini API request(s) to '{args.model}' "
        f"({total_items} synthetic sentences). This may consume quota or incur cost.",
        file=sys.stderr,
    )

    dataset = generate_dataset(
        model=args.model,
        sessions_per_category=args.sessions_per_category,
        items_per_session=args.items_per_session,
        temperature=args.temperature,
        api_key=api_key,
    )

    if args.out:
        out_path = Path(args.out)
    else:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_path = DEFAULT_OUTPUT_DIR / f"gemini_eval_{ts}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(dataset, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"Saved {dataset['total_sessions']} synthetic sessions ({dataset['total_prompts']} prompts) "
        f"to {out_path} | sha256={dataset['dataset_sha256'][:16]}..."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

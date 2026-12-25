"""Check one published feed without preventing publication of its sibling."""

import argparse
from pathlib import Path

from crawler.constants import SCHEMA_VERSION
from crawler.store import load
from crawler.validate import validate_codes, validate_patch, validate_patch_feed


def check_feed(kind: str, document: dict | None) -> str:
    """Return an error message when the feed did not refresh successfully."""
    if not isinstance(document, dict) or document.get("schema_version") != SCHEMA_VERSION:
        return "Missing feed or unsupported schema"
    health = document.get("health") or {}
    if health.get("status") != "ok" or not health.get("last_success_at"):
        return f"Refresh status: {health.get('status', 'unknown')}"
    if health.get("last_attempt_at") != health["last_success_at"]:
        return "Latest refresh did not succeed"
    if kind == "patch":
        if "articles" in document and isinstance(document.get("articles"), list):
            valid, reason = validate_patch_feed(document, None)
        else:
            valid, reason = validate_patch(document.get("patch"), None)
    else:
        valid, reason = validate_codes(document.get("items"), [], document.get("expired"))
    return "" if valid else reason


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("patch", "codes"))
    kind = parser.parse_args().kind
    error = check_feed(kind, load(Path("data") / f"{kind}.json"))
    if error:
        raise SystemExit(f"::error title={kind} feed::{error}")
    print(f"{kind} feed refreshed successfully")


if __name__ == "__main__":
    main()

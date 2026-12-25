"""Validators for crawled giftcodes, legacy patch metadata, and multi-article feeds."""

from datetime import date
import re
from urllib.parse import urlparse

from crawler.constants import (
    MAX_PATCH_SUMMARY_LEN, MAX_PATCH_TITLE_LEN, OFFICIAL_DOMAINS, SHRINK_RATIO,
)
from crawler.patch_constants import IMAGE_HOSTS, VALID_CATEGORIES

_VERSION_RE = re.compile(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?")
_CODE_RE = re.compile(r"[A-Z0-9]{4,24}")
_DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_MAX_VERSION_COMPONENT = 99


def parse_version(version: str) -> tuple[int, ...] | None:
    """Parse a 2- or 3-part dot-separated version string with parts < 100."""
    if not isinstance(version, str) or not _VERSION_RE.fullmatch(version):
        return None
    parts = tuple(int(part) for part in version.split("."))
    return None if any(part > _MAX_VERSION_COMPONENT for part in parts) else parts


def pad_version(parts: tuple[int, ...]) -> tuple[int, int, int]:
    """Pad a parsed version tuple to 3 components for comparison."""
    return (parts + (0, 0, 0))[:3]


def _is_valid_iso_date(value: object) -> bool:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _is_official_https_url(url: object) -> bool:
    if not isinstance(url, str) or not url:
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme.lower() == "https" and any(host == d or host.endswith(f".{d}") for d in OFFICIAL_DOMAINS)


def _is_official_image_url(url: object) -> bool:
    if not isinstance(url, str) or not url:
        return False
    parsed = urlparse(url)
    return parsed.scheme.lower() == "https" and (parsed.hostname or "").lower() in IMAGE_HOSTS


def _is_valid_official_source(src: object) -> bool:
    return (
        isinstance(src, dict)
        and isinstance(src.get("title"), str)
        and bool(src["title"].strip())
        and _is_official_https_url(src.get("url"))
    )


def validate_codes(items: list[dict], prev_items: list[dict], expired: list[str]) -> tuple[bool, str]:
    """Validate crawled giftcode items against format and shrink rules."""
    if not items:
        return False, "codes list is empty"
    current_codes: set[str] = set()
    for item in items:
        code = item.get("code") if isinstance(item, dict) else None
        if not isinstance(code, str) or not _CODE_RE.fullmatch(code):
            return False, f"invalid code format: {code!r}"
        current_codes.add(code)
    prev_codes = {i["code"] for i in prev_items if isinstance(i, dict) and isinstance(i.get("code"), str)}
    still_expected = prev_codes - set(expired)
    if still_expected:
        ratio = len(current_codes & still_expected) / len(still_expected)
        if ratio < SHRINK_RATIO:
            return False, f"unexplained code shrink: retained {ratio:.2f} < {SHRINK_RATIO}"
    return True, "ok"


def validate_patch(patch: dict, prev: dict | None) -> tuple[bool, str]:
    """Validate a legacy patch note object against schema, source, and version rules."""
    if not isinstance(patch, dict):
        return False, "patch must be a dict"
    parsed_ver = parse_version(patch.get("version", ""))
    if parsed_ver is None:
        return False, f"invalid patch version: {patch.get('version')!r}"
    release_date = patch.get("releaseDate")
    if not _is_valid_iso_date(release_date):
        return False, f"invalid releaseDate: {release_date!r}"
    for field, max_len in (("title", MAX_PATCH_TITLE_LEN), ("summary", MAX_PATCH_SUMMARY_LEN)):
        val = patch.get(field)
        if not isinstance(val, str) or not val.strip():
            return False, f"missing or empty {field}"
        if len(val.strip()) > max_len:
            return False, f"{field} exceeds {max_len} chars"
    sources = patch.get("sources")
    if not isinstance(sources, list) or not any(_is_valid_official_source(s) for s in sources):
        return False, "patch requires at least one official https source with title"
    if isinstance(prev, dict) and isinstance(prev.get("version"), str):
        prev_ver = parse_version(prev["version"])
        if prev_ver is not None and pad_version(parsed_ver) < pad_version(prev_ver):
            return False, f"version regression: {patch['version']} < {prev['version']}"
        previous_date = prev.get("releaseDate")
        if _is_valid_iso_date(previous_date) and release_date < previous_date:
            return False, f"release date regression: {release_date} < {previous_date}"
    return True, "ok"


def validate_article(article: dict) -> tuple[bool, str]:
    """Validate a single translated current-patch article entry."""
    if not isinstance(article, dict):
        return False, "article must be a dict"
    if not isinstance(article.get("id"), str) or not article["id"].strip():
        return False, "missing article id"
    if article.get("category") not in VALID_CATEGORIES:
        return False, f"invalid article category: {article.get('category')!r}"
    if parse_version(article.get("version", "")) is None:
        return False, f"invalid article version: {article.get('version')!r}"
    for date_field in ("publishedDate", "effectiveDate"):
        if not _is_valid_iso_date(article.get(date_field)):
            return False, f"invalid {date_field}: {article.get(date_field)!r}"
    for field, max_len in (("title", MAX_PATCH_TITLE_LEN), ("summary", MAX_PATCH_SUMMARY_LEN)):
        val = article.get(field)
        if not isinstance(val, str) or not val.strip() or len(val.strip()) > max_len:
            return False, f"invalid article {field}"
    if not _is_valid_official_source(article.get("source")):
        return False, "article requires an official https source"
    cover = article.get("coverImage")
    if cover is not None and not _is_official_image_url(cover):
        return False, "coverImage outside official CDNs"
    images = article.get("images")
    if not isinstance(images, list) or any(not _is_official_image_url(img) for img in images):
        return False, "images contain invalid or untrusted URL"
    sections = article.get("sections")
    if not isinstance(sections, list):
        return False, "sections must be a list"
    for sec in sections:
        if not isinstance(sec, dict) or not isinstance(sec.get("title"), str) or not sec["title"].strip():
            return False, "invalid section title"
        if "date" in sec and not _is_valid_iso_date(sec["date"]):
            return False, f"invalid section date: {sec['date']!r}"
        items = sec.get("items")
        if not isinstance(items, list) or not items or any(not isinstance(it, str) or not it.strip() for it in items):
            return False, "invalid section items"
    return True, "ok"


def validate_patch_feed(doc: dict, prev_doc: dict | None = None) -> tuple[bool, str]:
    """Validate an extended multi-article patch.json document."""
    if not isinstance(doc, dict):
        return False, "patch document must be a dict"
    cur_ver = parse_version(doc.get("currentVersion", ""))
    if cur_ver is None:
        return False, f"invalid currentVersion: {doc.get('currentVersion')!r}"
    if isinstance(prev_doc, dict):
        prev_ver = parse_version(prev_doc.get("currentVersion") or (prev_doc.get("patch") or {}).get("version", ""))
        if prev_ver is not None and pad_version(cur_ver)[:2] < pad_version(prev_ver)[:2]:
            return False, f"major version regression: {doc['currentVersion']}"
    articles = doc.get("articles")
    if not isinstance(articles, list) or not articles:
        return False, "articles list is empty"
    for article in articles:
        ok, reason = validate_article(article)
        if not ok:
            return False, reason
    return validate_patch(doc.get("patch"), None)

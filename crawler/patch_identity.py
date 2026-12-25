"""Normalize dates, classify categories, and select the current patch window."""

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re
from urllib.parse import urlparse

from crawler.models import RawPatch
from crawler.patch_constants import (
    APPEARANCE_TITLE, CAMPAIGN_BRACKET, DEV_LETTER_TITLE, FIXES_TITLE, GAMEPLAY_TITLE,
    MAX_UNVERSIONED_LEAD_DAYS, MONTH_DAY, NON_PATCH_TITLE, OVERVIEW_TITLE,
    PATCH_TITLE, STEAM_HOST, VERSION,
)
from crawler.validate import pad_version, parse_version

_SLUG_CLEAN = re.compile(r"[^a-z0-9-]+")


def iso_date(value: str | None) -> str | None:
    if value:
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            pass
    return None


def publication_date(timestamp: object) -> str | None:
    if isinstance(timestamp, (int, float)) and not isinstance(timestamp, bool) and timestamp > 0:
        try:
            return datetime.fromtimestamp(timestamp, tz=timezone.utc).date().isoformat()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def effective_date(title: str, published: str | None, text: str = "") -> str | None:
    match = MONTH_DAY.search(title)
    if not match:
        lead = text[:350]
        prefix, marker, schedule = lead.partition("will undergo")
        match = MONTH_DAY.search(schedule) if marker and len(prefix) < 160 else MONTH_DAY.match(lead)
    if not match or (not published and not match[3]):
        return None
    try:
        month = datetime.strptime(match[1][:3].title(), "%b").month
        posted = date.fromisoformat(published) if published else None
        year = int(match[3]) if match[3] else posted.year
        result = date(year, month, int(match[2]))
        if not match[3] and posted and abs((result - posted).days) > 180:
            result = result.replace(year=year + (1 if result < posted else -1))
        return result.isoformat()
    except ValueError:
        return None


def is_patch_title(title: str, tagged: bool = False) -> bool:
    return not NON_PATCH_TITLE.search(title) and bool(tagged or PATCH_TITLE.search(title))


def has_steam_source(raw: RawPatch) -> bool:
    return urlparse(raw.url).hostname == STEAM_HOST


def patch_version(title: str) -> tuple[int, ...]:
    match = VERSION.search(title)
    parts = parse_version(match[1]) if match else None
    return pad_version(parts) if parts else ()


def version_string(title: str) -> str:
    match = VERSION.search(title)
    return match[1] if match and parse_version(match[1]) is not None else ""


def major_minor(parts: tuple[int, ...]) -> tuple[int, int] | None:
    return (parts[0], parts[1]) if len(parts) >= 2 and (parts[0] or parts[1]) else None


def extract_campaign_title(titles: list[str]) -> str:
    for title in titles:
        if match := CAMPAIGN_BRACKET.search(title):
            return match[1].strip()
    return ""


def classify_category(title: str, url: str = "") -> str:
    lower_url = url.lower()
    if APPEARANCE_TITLE.search(title) or "/appearance" in lower_url or "appearance.html" in lower_url:
        return "appearances"
    if OVERVIEW_TITLE.search(title):
        return "overview"
    if FIXES_TITLE.search(title):
        return "fixes"
    if GAMEPLAY_TITLE.search(title):
        return "gameplay"
    if DEV_LETTER_TITLE.search(title):
        return "dev_letter"
    return "announcement"


def article_slug(url: str) -> str:
    parsed = urlparse(url)
    if parsed.hostname == STEAM_HOST:
        tail = parsed.path.rstrip("/").split("/")[-1]
        return f"steam-{tail}" if tail.isdigit() else "steam-article"
    stem = parsed.path.rstrip("/").split("/")[-1].removesuffix(".html").lower()
    cleaned = _SLUG_CLEAN.sub("-", stem).strip("-")
    return cleaned or hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]


def compute_content_hash(raw: RawPatch) -> str:
    payload = json.dumps(
        [raw.title.strip(), raw.effective_at or "", raw.text, list(raw.images)],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def equivalent(first: RawPatch, second: RawPatch) -> bool:
    if first.url == second.url:
        return True
    if not (first.published_at and second.published_at):
        return False
    if abs((date.fromisoformat(first.published_at) - date.fromisoformat(second.published_at)).days) > 2:
        return False
    version = patch_version(first.title)
    same_version = bool(version and version == patch_version(second.title))
    return bool(
        same_version and patch_kind(first.title) == patch_kind(second.title)
        and (first.effective_at or first.published_at) == (second.effective_at or second.published_at)
    )


def patch_kind(title: str) -> str:
    folded = title.casefold()
    if "overview" in folded:
        return "overview"
    if "balance adjustment" in folded:
        return "balance"
    return "notes"


def select_current_patch_window(
    candidates: list[RawPatch],
    min_major: tuple[int, int] | None = None,
) -> tuple[str, list[RawPatch]]:
    """Keep all deduplicated articles belonging to the current major X.Y patch cycle."""
    majors = [m for raw in candidates if (m := major_minor(patch_version(raw.title))) is not None]
    if not majors:
        return "", []
    current_major = max(majors)
    if min_major is not None and current_major < min_major:
        return "", []

    prev_dates = [
        raw.published_at for raw in candidates
        if raw.published_at and (m := major_minor(patch_version(raw.title))) is not None and m < current_major
    ]
    cur_dates = [
        raw.published_at for raw in candidates
        if raw.published_at and major_minor(patch_version(raw.title)) == current_major
    ]
    prev_latest = max(prev_dates) if prev_dates else None
    cur_earliest = min(cur_dates) if cur_dates else None

    selected: dict[str, RawPatch] = {}
    for raw in candidates:
        mm = major_minor(patch_version(raw.title))
        in_window = mm == current_major
        if not in_window and mm is None and raw.published_at:
            if prev_latest is not None:
                in_window = raw.published_at > prev_latest
            elif cur_earliest is not None:
                cutoff = (date.fromisoformat(cur_earliest) - timedelta(days=MAX_UNVERSIONED_LEAD_DAYS)).isoformat()
                in_window = raw.published_at >= cutoff
        if in_window:
            selected.setdefault(raw.url, raw)

    ordered = sorted(
        selected.values(),
        key=lambda raw: (raw.effective_at or raw.published_at or "", raw.published_at or "", raw.category == "overview", raw.url),
        reverse=True,
    )
    return f"{current_major[0]}.{current_major[1]}", ordered

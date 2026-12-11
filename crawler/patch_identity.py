"""Normalize dates and match equivalent announcements across sources."""

from datetime import date, datetime, timezone
from urllib.parse import urlparse

from crawler.models import RawPatch
from crawler.patch_constants import MONTH_DAY, NON_PATCH_TITLE, PATCH_TITLE, STEAM_HOST, VERSION
from crawler.validate import pad_version, parse_version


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


def equivalent(first: RawPatch, second: RawPatch) -> bool:
    if first.url == second.url:
        return True
    if not (first.published_at and second.published_at):
        return False
    if abs((date.fromisoformat(first.published_at) - date.fromisoformat(second.published_at)).days) > 2:
        return False
    version = patch_version(first.title)
    same_version = bool(version and version == patch_version(second.title))
    first_kind, second_kind = (patch_kind(raw.title) for raw in (first, second))
    return bool(
        same_version and first_kind == second_kind
        and (first.effective_at or first.published_at) == (second.effective_at or second.published_at)
    )


def patch_kind(title: str) -> str:
    folded = title.casefold()
    if "overview" in folded:
        return "overview"
    if "balance adjustment" in folded:
        return "balance"
    return "notes"

"""Collect Global patch announcements from Steam and the official website."""

from dataclasses import replace
from pathlib import Path

import requests
from scrapling.fetchers import Fetcher, StealthyFetcher
from scrapling.parser import Selector

from crawler.constants import ADAPTIVE_DB_PATH, OFFICIAL_NEWS_URL, STEAM_APP_ID, STEAM_NEWS_API
from crawler.models import RawPatch, TierResult
from crawler.patch_constants import HTTP_TIMEOUT, MIN_OCR_WORDS, OFFICIAL_HOST, STEAM_COUNT, STEAM_FEED, STEAM_HOST
from crawler.patch_identity import effective_date, equivalent, has_steam_source, patch_kind, patch_version
from crawler.patch_ocr import recognize_patch
from crawler.sources.patch_parsers import article_to_raw, official_links, steam_raw_patches
from crawler.tiers import BlockedError, detect_block, run_tiers


def _candidate_links(page, adaptive=False):
    selector = "ul.news_list a[href]"
    anchors = page.css(selector, adaptive=adaptive)
    links = official_links(anchors)
    if links:
        if adaptive:
            page.css(selector, adaptive=True, auto_save=True)
        return links
    return official_links(page.css("a[href]"))


def find_patch_article(news_html: str) -> str | None:
    """Return the newest eligible article in the news listing."""
    if not news_html:
        return None
    links = _candidate_links(Selector(news_html, url=OFFICIAL_NEWS_URL))
    return links[0].url if links else None


def _selector_config() -> dict:
    Path(ADAPTIVE_DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    return {"adaptive": True, "storage_args": {"storage_file": ADAPTIVE_DB_PATH, "url": OFFICIAL_NEWS_URL}}


def _resp_body(resp) -> str:
    if isinstance(html := getattr(resp, "html_content", None), str) and html:
        return html
    raw = getattr(resp, "body", b"")
    return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw or "")


def _check_response(status: int, body: str, url: str) -> None:
    if detect_block(status, body):
        raise BlockedError(f"Blocked (HTTP {status}) from {url}")
    if status >= 400:
        raise RuntimeError(f"HTTP {status} from {url}")


def _collect_official(fetch, issues: list[TierResult], unavailable: dict[str, RawPatch]) -> list[RawPatch]:
    news = fetch(OFFICIAL_NEWS_URL, selector_config=_selector_config())
    _check_response(news.status, _resp_body(news), OFFICIAL_NEWS_URL)
    patches = []
    for listing in _candidate_links(news, adaptive=True):
        url = listing.url
        try:
            resp = fetch(url)
            body = _resp_body(resp)
            _check_response(resp.status, body, url)
            patch = article_to_raw(url, body)
            patch.published_at = patch.published_at or listing.published_at
            patch.effective_at = effective_date(patch.title, patch.published_at, patch.text)
            if patch.text or patch.images:
                patches.append(patch)
                unavailable.pop(url, None)
                continue
            else:
                issues.append(TierResult(OFFICIAL_HOST, "article", "empty", f"Missing body: {url}"))
        except (BlockedError, RuntimeError, OSError) as exc:
            issues.append(TierResult(OFFICIAL_HOST, "article", "error", f"{url}: {exc}"))
        if listing.published_at:
            unavailable[url] = listing
    return patches


def _collect_steam() -> list[RawPatch]:
    params = {"appid": STEAM_APP_ID, "count": STEAM_COUNT, "feeds": STEAM_FEED, "maxlength": 0}
    resp = requests.get(STEAM_NEWS_API, params=params, timeout=HTTP_TIMEOUT)
    _check_response(resp.status_code, resp.text, STEAM_NEWS_API)
    return steam_raw_patches(resp.json())


def _has_text(candidate: RawPatch) -> bool:
    return bool(candidate.text.strip()) and (not candidate.images or len(candidate.text.split()) >= MIN_OCR_WORDS)


def _release_key(raw: RawPatch) -> tuple[tuple[int, ...], str]:
    return patch_version(raw.title), raw.effective_at or raw.published_at or ""


def _selection_key(raw: RawPatch) -> tuple:
    return (*_release_key(raw), patch_kind(raw.title) == "overview", raw.published_at or "", has_steam_source(raw))


def _latest_patch(candidates: list[RawPatch]) -> RawPatch:
    latest_numbered = max(candidates, key=_selection_key)
    latest_date = _release_key(latest_numbered)[1]
    newer_unversioned = (
        raw for raw in candidates if not patch_version(raw.title) and _release_key(raw)[1] > latest_date
    )
    return max(newer_unversioned, key=_selection_key, default=latest_numbered)


def _read_group(group, recognize, results):
    text = [raw for raw in group if _has_text(raw)]
    if text:
        return max(text, key=has_steam_source)
    for raw in sorted(group, key=has_steam_source):
        if not raw.images:
            continue
        source = STEAM_HOST if has_steam_source(raw) else OFFICIAL_HOST
        try:
            recognized = recognize(raw)
        except (ValueError, OSError) as exc:
            results.append(TierResult(source, "ocr", "error", f"{raw.url}: {exc}"))
            continue
        results.append(TierResult(source, "ocr", "ok", f"{raw.url}: {len(recognized)} characters"))
        return replace(raw, text=recognized)
    return None


def select_patch(candidates: list[RawPatch], recognize=None) -> tuple[RawPatch | None, list[TierResult]]:
    """Try the best article, then other articles covering the same release."""
    if not candidates:
        return None, []
    recognize = recognize or recognize_patch
    newest = _latest_patch(candidates)
    release = _release_key(newest)
    remaining = sorted(
        (raw for raw in candidates if (release[0] and _release_key(raw) == release) or equivalent(newest, raw)),
        key=_selection_key, reverse=True,
    )
    results = []
    while remaining:
        anchor = remaining[0]
        group = [raw for raw in remaining if equivalent(anchor, raw)]
        previous_result_count = len(results)
        if selected := _read_group(group, recognize, results):
            if anchor is not newest:
                source = STEAM_HOST if has_steam_source(selected) else OFFICIAL_HOST
                results.append(TierResult(source, "fallback", "ok", f"{selected.url} instead of {newest.url}", newest))
            return selected, results
        if len(results) == previous_result_count:
            results.append(TierResult(OFFICIAL_HOST, "selection", "empty", f"Missing text or images: {anchor.url}"))
        remaining = [raw for raw in remaining if raw not in group]
    return None, results


def collect() -> tuple[RawPatch | None, list[TierResult]]:
    """Check both upstreams and publish only a usable current candidate."""
    issues = []
    unavailable = {}
    def stable(candidates):
        return bool(candidates), f"{len(candidates)} qualified articles"

    official, official_results = run_tiers(OFFICIAL_HOST, [
        ("html", lambda: _collect_official(lambda u, **kw: Fetcher.get(u, impersonate="chrome", **kw), issues, unavailable)),
        ("dynamic", lambda: _collect_official(
            lambda u, **kw: StealthyFetcher.fetch(u, network_idle=True, **kw), issues, unavailable,
        )),
    ], stable)
    steam, steam_results = run_tiers(STEAM_HOST, [("steam", _collect_steam)], stable)
    raw, selection = select_patch([*(official or []), *(steam or []), *unavailable.values()])
    results = official_results + steam_results + selection
    if raw and not selection:
        source = STEAM_HOST if has_steam_source(raw) else OFFICIAL_HOST
        for result in results:
            if result.name == source and result.result == "ok":
                result.message = f"Text: {raw.url}"
    return raw, results + issues

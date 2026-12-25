"""Collect Global announcements for the current major patch cycle."""

from dataclasses import replace
from pathlib import Path

import requests
from scrapling.fetchers import Fetcher, StealthyFetcher
from scrapling.parser import Selector

from crawler.constants import ADAPTIVE_DB_PATH, OFFICIAL_NEWS_URL, STEAM_APP_ID, STEAM_NEWS_API
from crawler.models import RawPatch, TierResult
from crawler.patch_constants import (
    HTTP_TIMEOUT, MAX_NEWS_PAGES, MIN_OCR_WORDS, OFFICIAL_HOST, STEAM_COUNT, STEAM_FEED, STEAM_HOST,
)
from crawler.patch_identity import (
    compute_content_hash, effective_date, equivalent, extract_campaign_title,
    has_steam_source, major_minor, patch_kind, patch_version, select_current_patch_window,
)
from crawler.patch_ocr import recognize_patch
from crawler.sources.patch_parsers import (
    article_to_raw, next_news_page_url, official_links, official_news_entries, steam_raw_patches,
)
from crawler.tiers import BlockedError, detect_block, run_tiers


def _candidate_links(page, adaptive=False):
    selector = "ul.news_list a[href]"
    links = official_links(page.css(selector, adaptive=adaptive))
    if links:
        if adaptive:
            page.css(selector, adaptive=True, auto_save=True)
        return links
    return official_links(page.css("a[href]"))


def find_patch_article(news_html: str) -> str | None:
    """Return the newest eligible patch article in a news listing."""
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


def _collect_listing_pages(fetch) -> list[RawPatch]:
    entries: dict[str, RawPatch] = {}
    url: str | None = OFFICIAL_NEWS_URL
    for page_num in range(1, MAX_NEWS_PAGES + 1):
        if not url:
            break
        kwargs = {"selector_config": _selector_config()} if page_num == 1 else {}
        resp = fetch(url, **kwargs)
        _check_response(resp.status, _resp_body(resp), url)
        anchors = resp.css("ul.news_list a[href]", adaptive=(page_num == 1))
        page_entries = official_news_entries(anchors) or official_news_entries(resp.css("a[href]"))
        if page_num == 1 and anchors:
            resp.css("ul.news_list a[href]", adaptive=True, auto_save=True)
        for item in page_entries:
            entries.setdefault(item.url, item)
        majors = [m for e in entries.values() if (m := major_minor(patch_version(e.title))) is not None]
        if majors and any(m < max(majors) for m in majors):
            break
        url = next_news_page_url(resp, page_num)
    return list(entries.values())


def _fetch_articles(fetch, listings: list[RawPatch], issues: list[TierResult]) -> list[RawPatch]:
    articles: list[RawPatch] = []
    for listing in listings:
        try:
            resp = fetch(listing.url)
            body = _resp_body(resp)
            _check_response(resp.status, body, listing.url)
            raw = article_to_raw(listing.url, body, cover_image=listing.cover_image)
            raw.published_at = raw.published_at or listing.published_at
            raw.effective_at = effective_date(raw.title, raw.published_at, raw.text) or listing.effective_at
            raw.content_hash = compute_content_hash(raw)
            if raw.text or raw.images:
                articles.append(raw)
            else:
                issues.append(TierResult(OFFICIAL_HOST, "article", "empty", f"Missing body: {listing.url}"))
        except (BlockedError, RuntimeError, OSError) as exc:
            issues.append(TierResult(OFFICIAL_HOST, "article", "error", f"{listing.url}: {exc}"))
    return articles


def _collect_steam(include_all: bool = False) -> list[RawPatch]:
    params = {"appid": STEAM_APP_ID, "count": STEAM_COUNT, "feeds": STEAM_FEED, "maxlength": 0}
    resp = requests.get(STEAM_NEWS_API, params=params, timeout=HTTP_TIMEOUT)
    _check_response(resp.status_code, resp.text, STEAM_NEWS_API)
    return steam_raw_patches(resp.json(), include_all=include_all)


def _has_text(candidate: RawPatch) -> bool:
    return bool(candidate.text.strip()) and (not candidate.images or len(candidate.text.split()) >= MIN_OCR_WORDS)


def _resolve_article_text(articles: list[RawPatch], steam_pool: list[RawPatch], recognize, results: list[TierResult]) -> list[RawPatch]:
    resolved: list[RawPatch] = []
    for raw in articles:
        if _has_text(raw):
            resolved.append(raw)
            continue
        match = next((s for s in steam_pool if _has_text(s) and equivalent(raw, s)), None)
        if match is not None:
            updated = replace(raw, text=match.text)
            updated.content_hash = compute_content_hash(updated)
            resolved.append(updated)
            results.append(TierResult(STEAM_HOST, "steam_text", "ok", f"{raw.url} <- {match.url}"))
            continue
        if raw.images:
            source = STEAM_HOST if has_steam_source(raw) else OFFICIAL_HOST
            try:
                recognized = recognize(raw)
                updated = replace(raw, text=recognized)
                updated.content_hash = compute_content_hash(updated)
                resolved.append(updated)
                results.append(TierResult(source, "ocr", "ok", f"{raw.url}: {len(recognized)} chars"))
                continue
            except (ValueError, OSError) as exc:
                results.append(TierResult(source, "ocr", "error", f"{raw.url}: {exc}"))
        resolved.append(raw)
    return resolved


def select_patch(candidates: list[RawPatch], recognize=None) -> tuple[RawPatch | None, list[TierResult]]:
    """Select the single best article for legacy callers and verify_patch."""
    if not candidates:
        return None, []
    recognize = recognize or recognize_patch
    newest = max(candidates, key=lambda r: (patch_version(r.title), r.effective_at or r.published_at or "",
                                            patch_kind(r.title) == "overview", r.published_at or "", has_steam_source(r)))
    release = (patch_version(newest.title), newest.effective_at or newest.published_at or "")
    group = [r for r in candidates if equivalent(newest, r) or (release[0] and (patch_version(r.title), r.effective_at or r.published_at or "") == release)]
    if text := [r for r in group if _has_text(r)]:
        return max(text, key=has_steam_source), []
    results: list[TierResult] = []
    for raw in sorted(group, key=has_steam_source):
        if raw.images:
            try:
                recognized = recognize(raw)
                results.append(TierResult(OFFICIAL_HOST, "ocr", "ok", f"{raw.url}: {len(recognized)} chars"))
                return replace(raw, text=recognized), results
            except (ValueError, OSError) as exc:
                results.append(TierResult(OFFICIAL_HOST, "ocr", "error", f"{raw.url}: {exc}"))
    return None, results


def collect_current_patch(min_major: tuple[int, int] | None = None, recognize=None) -> tuple[dict | None, list[TierResult]]:
    """Collect every official news article in the current major X.Y patch cycle."""
    recognize = recognize or recognize_patch
    issues: list[TierResult] = []

    def run_official(fetch) -> list[RawPatch]:
        listings = _collect_listing_pages(fetch)
        _, window = select_current_patch_window(listings, min_major=min_major)
        return _fetch_articles(fetch, window, issues)

    stable = lambda items: (bool(items), f"{len(items)} current-patch articles")
    official, official_results = run_tiers(OFFICIAL_HOST, [
        ("html", lambda: run_official(lambda u, **kw: Fetcher.get(u, impersonate="chrome", **kw))),
        ("dynamic", lambda: run_official(lambda u, **kw: StealthyFetcher.fetch(u, network_idle=True, **kw))),
    ], stable)
    steam, steam_results = run_tiers(STEAM_HOST, [("steam", lambda: _collect_steam(include_all=True))], stable)
    results = official_results + steam_results + issues

    base = official if official else (steam or [])
    current_version, windowed = select_current_patch_window(base, min_major=min_major)
    if not current_version or not windowed:
        return None, results

    resolved = _resolve_article_text(windowed, steam or [], recognize, results)
    campaign = extract_campaign_title([r.title for r in resolved])
    return {"current_version": current_version, "campaign_title": campaign, "articles": resolved}, results


def collect() -> tuple[RawPatch | None, list[TierResult]]:
    """Compatibility wrapper returning the top article from collect_current_patch."""
    bundle, results = collect_current_patch()
    if not bundle or not bundle["articles"]:
        return None, results
    return bundle["articles"][0], results

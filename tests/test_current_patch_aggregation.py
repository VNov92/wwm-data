"""Tests for current-patch multi-category aggregation, rolling chunks, and validation."""

from datetime import datetime, timezone
from scrapling.parser import Selector

from crawler.ai_articles import build_legacy_patch, needs_translation, translate_article_with_caller
from crawler.check_feed import check_feed
from crawler.main import _process_patch
from crawler.models import RawPatch
from crawler.patch_chunks import chunk_text, split_dated_chunks
from crawler.patch_identity import classify_category, extract_campaign_title, select_current_patch_window
from crawler.sources.official_patch import _collect_listing_pages
from crawler.sources.patch_parsers import article_to_raw
from crawler.validate import validate_patch_feed

SITE = "https://www.wherewindsmeetgame.com/news/official/"
CDN = "https://r.res.easebar.com/pic/20261225/"


def test_classify_all_six_categories():
    assert classify_category("[Blossoms in Bloom] Version 2.5.2 Update Overview - Dec 25", SITE + "Jiangnan1225.html") == "overview"
    assert classify_category("Version 2.5 Optimization and Fixes Announcement (December 25)", SITE + "BlossomsinBloomPatchNotes.html") == "fixes"
    assert classify_category("[Guild Gameplay Update] Gilded Foliage: Preliminary", SITE + "GildedFoliage.html") == "gameplay"
    assert classify_category("Version 2.5 New Appearances Overview - December 25", SITE + "1225appearance.html") == "appearances"
    assert classify_category("Dev Letter | A New Era Beyond", SITE + "1216devletter.html") == "dev_letter"
    assert classify_category("Account Suspension Notice", SITE + "Banreport.html") == "announcement"


def test_current_patch_window_excludes_pinned_and_previous_major():
    entries = [
        RawPatch(SITE + "519Announcement.html", "Crackdown Against Unofficial Trading", "", "2026-05-19", category="announcement"),
        RawPatch(SITE + "Jiangnan1225.html", "[Blossoms in Bloom] Version 2.5.2 Update Overview - December 25", "", "2026-12-25", "2026-12-25", category="overview"),
        RawPatch(SITE + "1216devletter.html", "Dev Letter | Setting Sail from Jiangnan", "", "2026-12-16", category="dev_letter"),
        RawPatch(SITE + "GildedFoliage.html", "[Guild Gameplay Update] Gilded Foliage", "", "2026-12-06", category="gameplay"),
        RawPatch(SITE + "1206update.html", "[Across Autumn Waters] Version 2.4 Update Overview - December 6", "", "2026-12-02", "2026-12-06", category="overview"),
    ]
    ver, window = select_current_patch_window(entries)
    urls = [item.url for item in window]
    assert ver == "2.5"
    assert extract_campaign_title([item.title for item in window]) == "Blossoms in Bloom"
    assert SITE + "Jiangnan1225.html" in urls
    assert SITE + "1216devletter.html" in urls
    assert SITE + "GildedFoliage.html" in urls
    assert SITE + "519Announcement.html" not in urls
    assert SITE + "1206update.html" not in urls


def test_multi_page_listing_stops_at_previous_major():
    page1 = (
        '<ul class="news_list"><li><a href="/news/official/Jiangnan1225.html">'
        '<p class="news_tit">Version 2.5.2 Update Overview</p><p class="date_day">12.25</p><p class="date_year">2026</p></a></li></ul>'
        '<div class="pager"><a href="https://www.wherewindsmeetgame.com/news/index_2.html" class="next-btn"></a></div>'
    )
    page2 = (
        '<ul class="news_list"><li><a href="/news/official/1206update.html">'
        '<p class="news_tit">Version 2.4 Update Overview</p><p class="date_day">12.02</p><p class="date_year">2026</p></a></li></ul>'
        '<div class="pager"><a href="https://www.wherewindsmeetgame.com/news/index_3.html" class="next-btn"></a></div>'
    )
    visited = []

    def fake_fetch(url, **kw):
        visited.append(url)
        html = page1 if url.endswith("/news/") else page2
        return type("Resp", (Selector,), {"status": 200})(html, url=url)

    entries = _collect_listing_pages(fake_fetch)
    assert len(visited) == 2
    assert len(entries) == 2


def test_rolling_page_splits_dates_and_chunks_without_truncation():
    body = (
        "<h4>December 25, 2026 Fixes and Optimizations</h4>"
        + "".join(f"<p>{i}. Fixed December 25 issue number {i} details.</p>" for i in range(1, 5))
        + "<h4>December 11, 2026 Fixes and Optimizations</h4>"
        + "".join(f"<p>{i}. Fixed December 11 issue number {i} details.</p>" for i in range(1, 5))
        + "<h4>December 10, 2026 Fixes and Optimizations</h4>"
        + "<p>" + ("Long detail line. " * 600) + "</p>"
    )
    raw = article_to_raw(SITE + "BlossomsinBloomPatchNotes.html", f'<h1 class="title">Version 2.5 Optimization and Fixes Announcement (December 25)</h1><div class="artText">{body}</div>')
    dated = split_dated_chunks(raw.text, "2026-12-25")
    assert [d for d, _ in dated] == ["2026-12-25", "2026-12-11", "2026-12-10"]
    assert len(chunk_text(dated[2][1], 8000)) >= 2

    calls = []

    def fake_gemini(prompt, key, schema, max_tokens, expect_type):
        calls.append(prompt)
        return {"title": "Tối ưu và sửa lỗi 2.5", "summary": "Tổng hợp đầy đủ", "sections": [{"title": "Sửa lỗi", "items": [f"Mục {len(calls)}"]}]}

    art = translate_article_with_caller(raw, "k", "2.5", fake_gemini, 8192)
    assert art["isRolling"] is True
    assert art["ocrPending"] is False
    assert {s.get("date") for s in art["sections"]} == {"2026-12-25", "2026-12-11", "2026-12-10"}
    assert needs_translation(raw, art) is False


def test_new_image_only_article_publishes_ocr_pending_with_images():
    raw = RawPatch(SITE + "Jiangnan1225.html", "[Blossoms in Bloom] Version 2.5.2 Update Overview - Dec 25", "", "2026-12-25", "2026-12-25", (CDN + "1.jpg",), CDN + "1.jpg", (CDN + "1.jpg",), "overview", "h-img")
    result = _process_patch(
        None, datetime(2026, 12, 25, tzinfo=timezone.utc),
        lambda **kw: ({"current_version": "2.5", "campaign_title": "Blossoms in Bloom", "articles": [raw]}, []),
        "key",
    )
    assert result["health"]["status"] == "ok"
    assert result["articles"][0]["ocrPending"] is True
    assert result["articles"][0]["images"] == [CDN + "1.jpg"]
    assert validate_patch_feed(result, None)[0] is True
    assert check_feed("patch", result) == ""


def test_validate_patch_feed_rejects_untrusted_image_and_checks_legacy_patch():
    art = {
        "id": "a", "category": "overview", "version": "2.5",
        "publishedDate": "2026-12-25", "effectiveDate": "2026-12-25",
        "title": "Tổng quan", "originalTitle": "Overview", "summary": "Tóm tắt",
        "sections": [{"title": "Nội dung", "items": ["Chi tiết"]}],
        "coverImage": "https://evil.example/x.jpg", "images": [],
        "source": {"title": "Official", "url": SITE + "a.html"},
        "contentHash": "abc", "isRolling": False, "ocrPending": False,
    }
    doc = {"schema_version": 1, "currentVersion": "2.5", "campaignTitle": "B", "patch": build_legacy_patch([art], "2.5", "B"), "articles": [art]}
    assert validate_patch_feed(doc, None)[0] is False

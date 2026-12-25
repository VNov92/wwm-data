from datetime import datetime, timezone
from scrapling.parser import Selector

from crawler.main import _process_patch
from crawler.models import RawPatch
from crawler.sources.official_patch import select_patch
from crawler.sources.patch_parsers import article_to_raw, official_links

SITE = "https://www.wherewindsmeetgame.com/news/official/"
OVERVIEW = "BlossomsinBloom.html"
NOTES = "BlossomsinBloomPatchNotes.html"
IMAGE_CDN = "https://r.res.easebar.com/pic/20261209/"


def test_numbered_images_and_unknown_labels_remain_available_for_ocr():
    raw = article_to_raw(SITE + OVERVIEW, """
        <h1 class="title">[Blossoms in Bloom] Version 2.5 Update Overview - December 10</h1>
        <div class="artText">
          <img alt="Layout" src="https://r.res.easebar.com/pic/20261209/other.png">
          <img alt="&#33521;1" src="https://r.res.easebar.com/pic/20261209/first.png">
          <img alt="&#33521;2" src="https://r.res.easebar.com/pic/20261209/second.png">
          <img alt="&#20013;&#25991;" src="https://r.res.easebar.com/pic/20261209/chinese.png">
          <img alt="English" src="https://example.com/outside.png">
        </div>
    """)
    assert raw.images == tuple(IMAGE_CDN + name for name in ("first.png", "second.png", "other.png"))


def test_optimization_and_fixes_title_is_discovered():
    html = f'<a href="{SITE + NOTES}"><h2>Version 2.5 Optimization and Fixes Announcement (December 10)</h2></a>'
    assert [item.url for item in official_links(Selector(html).css("a"))] == [SITE + NOTES]


def test_failed_overview_uses_same_release_notes():
    overview = RawPatch(SITE + OVERVIEW, "Version 2.5 Update Overview", "", "2026-12-09", "2026-12-10", (IMAGE_CDN + "first.png",))
    notes = RawPatch(SITE + NOTES, "Version 2.5 Optimization and Fixes Announcement", "Patch notes", "2026-12-09", "2026-12-10")
    selected, _ = select_patch([notes, overview], lambda raw: (_ for _ in ()).throw(ValueError("unreadable")))
    assert selected == notes


def test_new_release_beats_later_post_of_an_older_version():
    new = RawPatch(SITE + NOTES, "Version 2.5 Patch Notes", "New content", "2026-12-09", "2026-12-10")
    old = RawPatch(SITE + OVERVIEW, "Version 2.4 Patch Notes", "Old content", "2026-12-11", "2026-12-11")
    assert select_patch([old, new])[0] == new


def test_fallback_normalizes_optional_zero_version_component():
    overview = RawPatch(SITE + OVERVIEW, "Version 2.5.0 Update Overview", "", "2026-12-09", "2026-12-10")
    notes = RawPatch(SITE + NOTES, "Version 2.5 Patch Notes", "Current notes", "2026-12-09", "2026-12-10")
    assert select_patch([overview, notes])[0] == notes


def test_unknown_labels_do_not_exhaust_the_ocr_budget():
    from crawler.patch_constants import MAX_IMAGES
    images = "".join(f'<img alt="detail {index}" src="{IMAGE_CDN}{index}.png">' for index in range(MAX_IMAGES))
    raw = article_to_raw(SITE + OVERVIEW, f'<div class="artText">{images}<img alt="English" src="{IMAGE_CDN}english.png"></div>')
    assert len(raw.images) == MAX_IMAGES
    assert raw.images[0] == IMAGE_CDN + "english.png"


def test_already_published_overview_survives_a_later_ocr_failure(monkeypatch):
    overview = RawPatch(SITE + OVERVIEW, "Version 2.5 Update Overview", "", "2026-12-09", "2026-12-10", (IMAGE_CDN + "a.png",), category="overview", content_hash="h-empty")
    prev_article = {
        "id": "blossomsinbloom", "category": "overview", "version": "2.5",
        "publishedDate": "2026-12-09", "effectiveDate": "2026-12-10",
        "title": "Tổng quan 2.5", "originalTitle": overview.title, "summary": "Đã dịch",
        "sections": [{"title": "Nội dung", "items": ["Chi tiết"]}],
        "coverImage": None, "images": [IMAGE_CDN + "a.png"],
        "source": {"title": overview.title, "url": overview.url},
        "contentHash": "h-old", "isRolling": False, "ocrPending": False,
    }
    previous = {
        "schema_version": 1, "currentVersion": "2.5", "campaignTitle": "Blossoms in Bloom",
        "patch": {"version": "2.5", "releaseDate": "2026-12-10", "title": "2.5", "summary": "S", "sources": [prev_article["source"]]},
        "articles": [prev_article],
    }
    monkeypatch.setattr("crawler.main.translate_article", lambda *a: (_ for _ in ()).throw(AssertionError("should retain")))
    result = _process_patch(
        previous, datetime(2026, 12, 11, tzinfo=timezone.utc),
        lambda **kw: ({"current_version": "2.5", "campaign_title": "Blossoms in Bloom", "articles": [overview]}, []),
        "key",
    )
    assert result["articles"] == [prev_article]
    assert result["health"]["status"] == "ok"
    assert any(entry["tier"] == "retained" for entry in result["health"]["sources"])

from crawler.models import RawPatch
from crawler.ai import _normalize_patch
from crawler.constants import OFFICIAL_NEWS_URL
from crawler.sources import official_patch
from crawler.sources.official_patch import find_patch_article, article_to_raw
from crawler.validate import validate_patch
from scrapling.parser import Selector


def test_newer_update_is_selected_ahead_of_hotfix_url():
    html = """<ul class="news_list">
    <li><a href="/news/official/1206update.html">Version 2.4 Update Overview - December 6</a></li>
    <li><a href="/news/official/1127patchnotes.html">Version 2.4 Patch Notes (November 27)</a></li>
    </ul>"""
    assert find_patch_article(html).endswith("/1206update.html")


def test_image_article_keeps_english_images_and_separate_dates():
    raw = article_to_raw(
        "https://www.wherewindsmeetgame.com/news/official/1206update.html",
        """<h1 class="title">Version 2.4 Update Overview - December 6</h1>
        <div class="date"><span class="txt">2026-12-02</span></div>
        <div class="artText"><img src="https://r.res.easebar.com/part-one.jpg">
        <img alt="中文" src="https://r.res.easebar.com/zh.jpg">
        <img alt="EN" src="https://r.res.easebar.com/en.jpg"></div>""",
    )
    assert (raw.url, raw.title, raw.text, raw.published_at, raw.effective_at, raw.images) == (
        raw.url, raw.title, "", "2026-12-02", "2026-12-06",
        ("https://r.res.easebar.com/part-one.jpg", "https://r.res.easebar.com/en.jpg"),
    )
    assert raw.cover_image == "https://r.res.easebar.com/part-one.jpg"
    assert raw.category == "overview"
    assert len(raw.content_hash) == 16


def test_same_version_cannot_regress_to_older_patch_date():
    patch = {
        "version": "2.4",
        "releaseDate": "2026-11-27",
        "title": "Bản vá 2.4",
        "summary": "Sửa lỗi bản 2.4.",
        "sources": [{"title": "Steam", "url": "https://store.steampowered.com/news/app/3564740/view/1"}],
    }
    assert not validate_patch(patch, {**patch, "releaseDate": "2026-12-06"})[0]


def test_translation_uses_authoritative_version_and_effective_date():
    raw = RawPatch("https://www.wherewindsmeetgame.com/news/official/1206update.html",
                   "Version 2.4 Update Overview", "Contents", "2026-12-02", "2026-12-06")
    normalized = _normalize_patch({"version": "2.5", "releaseDate": "2026-12-02"}, raw)
    assert (normalized["version"], normalized["releaseDate"]) == ("2.4", "2026-12-06")


def test_known_newest_article_failure_preserves_previous_feed(monkeypatch, tmp_path):
    html = """<ul class="news_list"><li><a href="/news/official/1206update.html">
    <p class="news_tit">Version 2.4 Update Overview - December 6</p>
    <p class="date_day">12.02</p><p class="date_year">2026</p></a></li></ul>"""
    steam = RawPatch("https://store.steampowered.com/news/app/3564740/view/1",
                     "Version 2.4 Patch Notes", "Existing notes.", "2026-11-27")

    def fetch(url, **kwargs):
        if url != OFFICIAL_NEWS_URL:
            raise OSError("Article fetch timed out")
        return type("Response", (Selector,), {"status": 200})(html, url=url)

    monkeypatch.setattr(official_patch, "ADAPTIVE_DB_PATH", str(tmp_path / "adaptive.db"))
    monkeypatch.setattr(official_patch.Fetcher, "get", fetch)
    monkeypatch.setattr(official_patch.StealthyFetcher, "fetch", fetch)
    monkeypatch.setattr(official_patch, "_collect_steam", lambda: [steam])
    patch, results = official_patch.collect()
    assert patch is None
    assert any("1206update.html" in item.message for item in results)

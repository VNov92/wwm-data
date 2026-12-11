from crawler.models import RawPatch
from crawler.sources.official_patch import select_patch
from crawler.sources.patch_parsers import article_to_raw, official_links
from scrapling.parser import Selector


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
    html = f"""<a href="{SITE + NOTES}">
      <h2>Version 2.5 Optimization and Fixes Announcement (December 10)</h2>
    </a>"""
    assert [item.url for item in official_links(Selector(html).css("a"))] == [SITE + NOTES]


def test_failed_overview_uses_same_release_notes():
    overview = RawPatch(SITE + OVERVIEW, "Version 2.5 Update Overview", "", "2026-12-09",
                        "2026-12-10", (IMAGE_CDN + "first.png",))
    notes = RawPatch(SITE + NOTES, "Version 2.5 Optimization and Fixes Announcement",
                     "Patch notes", "2026-12-09", "2026-12-10")

    def fail_ocr(raw):
        raise ValueError("unreadable")

    selected, results = select_patch([notes, overview], fail_ocr)
    assert selected == notes
    assert [(item.tier, item.result) for item in results] == [("ocr", "error"), ("fallback", "ok")]


def test_new_release_beats_later_post_of_an_older_version():
    new = RawPatch(SITE + NOTES, "Version 2.5 Patch Notes", "New content", "2026-12-09", "2026-12-10")
    old = RawPatch(SITE + OVERVIEW, "Version 2.4 Patch Notes", "Old content", "2026-12-11", "2026-12-11")
    assert select_patch([old, new])[0] == new

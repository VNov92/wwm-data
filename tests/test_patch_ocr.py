import pytest

from crawler.models import RawPatch
from crawler.patch_ocr import extract_text
from crawler.sources.official_patch import select_patch


SITE = "https://www.wherewindsmeetgame.com/news/official/1206update.html"
STEAM = "https://store.steampowered.com/news/app/3564740/view/1"
TITLE = "Version 2.4 Update Overview - December 6"
IMAGE_ARTICLE = RawPatch(SITE, TITLE, "", "2026-12-02", "2026-12-06", ("https://r.res.easebar.com/o.jpg",))


def test_equivalent_steam_text_skips_ocr():
    steam = RawPatch(STEAM, TITLE, "Complete update notes.", "2026-12-01", "2026-12-06")
    chosen, _ = select_patch([IMAGE_ARTICLE, steam], lambda raw: pytest.fail("OCR should not run"))
    assert chosen == steam


def test_newer_image_only_article_uses_ocr_with_older_steam_available():
    steam = RawPatch(STEAM, "Version 2.4 Patch Notes (Nov 27)", "Notes.", "2026-11-27", "2026-11-27")
    chosen, results = select_patch([IMAGE_ARTICLE, steam], lambda raw: "Recognized patch body")
    assert chosen.url == SITE and chosen.text == "Recognized patch body"
    assert results[-1].tier == "ocr" and results[-1].result == "ok"


def test_ocr_failure_keeps_newest_unpublished_instead_of_offering_older_patch():
    def fail(raw):
        raise ValueError("low confidence")

    steam = RawPatch(STEAM, "Version 2.4 Patch Notes (Nov 27)", "Notes.", "2026-11-27", "2026-11-27")
    chosen, results = select_patch([IMAGE_ARTICLE, steam], fail)
    assert chosen is None and SITE in results[-1].message


@pytest.mark.parametrize("payload", [None, [{"text": "Patch 2.4", "confidence": 0.99}], [{"text": "bad", "confidence": 5}]])
def test_ocr_requires_valid_substantial_text(payload):
    with pytest.raises(ValueError):
        extract_text(payload, IMAGE_ARTICLE)


def test_ocr_rejects_conflicting_maintenance_date_after_title_lines():
    lines = ["Across Autumn Waters", "Version 2.4 Update Overview", "Dear Wanderer,",
             "Eastwind Pavilion will undergo an update on December 7, 2026."]
    lines += [f"Section {n} has several decoded words with more detailed data." for n in range(9)]
    payload = [{"text": line, "confidence": 0.98} for line in lines]
    with pytest.raises(ValueError, match="effective date conflicts"):
        extract_text(payload, IMAGE_ARTICLE)

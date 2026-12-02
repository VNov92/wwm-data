"""Check OCR against publisher announcements without modifying either feed."""

from pathlib import Path
import os
import re
from time import monotonic

import requests

from crawler.constants import OFFICIAL_NEWS_URL
from crawler.patch_constants import HTTP_TIMEOUT
from crawler.patch_ocr import recognize_patch
from crawler.sources.official_patch import _collect_steam, select_patch
from crawler.sources.patch_parsers import article_to_raw


ANNOUNCEMENTS = (
    ("official/1126update.html", "2026-11-25", "2026-11-26",
     ("version 2.4", "november 26 2026", "major updates", "jianghu tactics", "new appearances")),
    ("official/1206update.html", "2026-12-02", "2026-12-06",
     ("version 2.4", "new appearances", "scholar's legacy", "december 6 2026", "mobile storage")),
)


def _comparable(text: str) -> str:
    # Stylized captions sometimes omit spaces despite recognizing every letter.
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def run() -> None:
    results = []
    for suffix, posted, effective, headings in ANNOUNCEMENTS:
        url = OFFICIAL_NEWS_URL + suffix
        response = requests.get(url, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        raw = article_to_raw(url, response.content.decode("utf-8-sig"))
        if raw.published_at != posted or raw.effective_at != effective or not raw.images:
            raise ValueError(f"Unexpected article metadata: {url}: {raw.published_at}, {raw.effective_at}")
        start = monotonic()
        body = recognize_patch(raw)
        normalized = _comparable(body)
        positions = [normalized.find(_comparable(heading)) for heading in headings]
        if min(positions) < 0 or positions != sorted(positions):
            raise ValueError(f"Missing or misordered headings in {url}: {dict(zip(headings, positions, strict=True))}")
        results.append(f"- {url}: {len(raw.images)} images, {len(body.splitlines())} lines, {monotonic() - start:.1f} s")
    steam = _collect_steam()
    hotfix, _ = select_patch([raw for raw in steam if raw.text and not raw.images])
    if hotfix is None or not hotfix.published_at:
        raise ValueError("Steam did not return a dated patch with usable text")
    results.append(f"- Steam text: {hotfix.url}")
    report = "\n".join(results)
    print(report)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf-8") as stream:
            stream.write(f"### OCR and Steam verification\n\n{report}\n")


if __name__ == "__main__":
    run()

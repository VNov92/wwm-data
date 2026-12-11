"""Parse official website HTML and Steam announcements into patch candidates."""

import re
from urllib.parse import urljoin, urlparse

from scrapling.parser import Selector

from crawler.constants import OFFICIAL_NEWS_URL, STEAM_APP_ID
from crawler.models import RawPatch
from crawler.patch_constants import (
    ENGLISH_IMAGE_LABEL, IMAGE_HOSTS, MAX_ARTICLE_CHARS, MAX_IMAGES, NON_ENGLISH_IMAGE_LABEL, NON_PATCH_TITLE,
    OFFICIAL_HOST, PATCH_PATH, SITE_CANDIDATES, STEAM_CLAN_IMAGE, STEAM_FEED,
    STEAM_HOST,
)
from crawler.patch_identity import effective_date, is_patch_title, iso_date, publication_date

TITLE_SUFFIX = re.compile(r"\s*\|\s*Where Winds Meet.*$", re.I)
BBCODE_IMAGE = re.compile(r'\[img\b(?:\s+src="([^"]+)")?[^\]]*\]([^\[]*)\[/img\]', re.I)
BBCODE_TAG = re.compile(
    r"\[/?(?:p|b|i|u|h[1-6]|url|img|list|quote|code|spoiler|strike|table|tr|td|th|\*)(?:=[^\]]*|\s+[^\]]*)?\]",
    re.I,
)
HTML_TAG = re.compile(r"</?(?:p|br|div|span|ul|ol|li|h[1-6]|a|strong|em|b|i|img|table|tr|td|script|style)\b[^>]*>", re.I)


def clean_text(value: str) -> str:
    return " ".join(value.split())[:MAX_ARTICLE_CHARS]


def node_text(node) -> str:
    if node is None:
        return ""
    return str(node.get_all_text(separator=" ", strip=True, ignore_tags=("script", "style", "noscript")))


def official_links(anchors) -> list[RawPatch]:
    links = {}
    for anchor in anchors:
        url = urljoin(OFFICIAL_NEWS_URL, anchor.attrib.get("href", ""))
        parsed = urlparse(url)
        if parsed.hostname not in {OFFICIAL_HOST, f"www.{OFFICIAL_HOST}"} or parsed.scheme != "https":
            continue
        if not parsed.path.startswith("/news/official/"):
            continue
        heading = anchor.css(".news_tit, .title, h2, h3").first
        title = node_text(heading or anchor)
        if not is_patch_title(title) and (heading or NON_PATCH_TITLE.search(title) or not PATCH_PATH.search(parsed.path)):
            continue
        year, day = (node_text(anchor.css(selector).first) for selector in (".date_year", ".date_day"))
        published = iso_date(f"{year}-{day.replace('.', '-')}")
        links.setdefault(url, RawPatch(url, title, "", published, effective_date(title, published)))
    return sorted(links.values(), key=lambda raw: raw.published_at or "", reverse=True)[:SITE_CANDIDATES]


def image_url(url: str, base: str) -> str | None:
    url = urljoin(base, url.strip().replace("{STEAM_CLAN_IMAGE}", STEAM_CLAN_IMAGE))
    parsed = urlparse(url)
    if (
        parsed.scheme == "https" and parsed.netloc in IMAGE_HOSTS
        and parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
    ):
        return url
    return None


def html_images(node, base: str) -> tuple[str, ...]:
    preferred, unclassified = [], []
    for tag in node.css("img"):
        raw_url = tag.attrib.get("data-src") or tag.attrib.get("src") or ""
        if not (url := image_url(raw_url, base)):
            continue
        label = (tag.attrib.get("alt") or "").strip().casefold()
        if not label or ENGLISH_IMAGE_LABEL.fullmatch(label):
            preferred.append(url)
        elif not NON_ENGLISH_IMAGE_LABEL.fullmatch(label):
            unclassified.append(url)
    known = dict.fromkeys(preferred)
    other = [url for url in dict.fromkeys(unclassified) if url not in known]
    return (*known, *other[:max(0, MAX_IMAGES - len(known))])


def article_to_raw(url: str, html: str) -> RawPatch:
    if not isinstance(html, str) or not html.strip():
        return RawPatch(url, "", "")
    page = Selector(html, url=url)
    title = TITLE_SUFFIX.sub("", clean_text(node_text((page.css("h1.title") or page.css("title, h1")).first)))
    published = iso_date(clean_text(node_text(page.css(".date .txt, time[datetime]").first)))
    content = (page.css(".artText") or page.css("article") or page.css("main")).first
    text = clean_text(node_text(content or page.css("body").first))
    return RawPatch(url, title, text, published, effective_date(title, published, text),
                    html_images(content, url) if content is not None else ())


def steam_raw_patches(api_json: dict) -> list[RawPatch]:
    app_news = api_json.get("appnews") if isinstance(api_json, dict) else None
    entries = app_news.get("newsitems") if isinstance(app_news, dict) else None
    if not isinstance(entries, list):
        return []
    patches = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("feedname") != STEAM_FEED:
            continue
        title = clean_text(str(entry.get("title") or ""))
        gid = str(entry.get("gid") or "")
        tags = entry.get("tags")
        tagged = isinstance(tags, list) and any(isinstance(tag, str) and tag.lower() == "patchnotes" for tag in tags)
        if not gid.isascii() or not gid.isdigit() or not is_patch_title(title, tagged):
            continue
        url = f"https://{STEAM_HOST}/news/app/{STEAM_APP_ID}/view/{gid}"
        body = entry.get("contents")
        body = body if isinstance(body, str) else ""
        images = tuple(dict.fromkeys(
            image for match in BBCODE_IMAGE.finditer(body)
            if (image := image_url(match[1] or match[2], url))
        ))
        text = BBCODE_TAG.sub(" ", BBCODE_IMAGE.sub(" ", body)).replace("\\[", "[")
        if HTML_TAG.search(text):
            selector = Selector(text)
            images = tuple(dict.fromkeys((*images, *html_images(selector, url))))
            text = node_text(selector)
        text = clean_text(text)
        published = publication_date(entry.get("date"))
        patches.append(RawPatch(url, title, text, published, effective_date(title, published, text), images))
    return patches

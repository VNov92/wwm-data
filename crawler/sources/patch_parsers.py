"""Parse official website HTML and Steam announcements into patch candidates."""

import re
from urllib.parse import urljoin, urlparse

from scrapling.parser import Selector

from crawler.constants import OFFICIAL_NEWS_URL, STEAM_APP_ID
from crawler.models import RawPatch
from crawler.patch_chunks import extract_structured_text
from crawler.patch_constants import (
    ENGLISH_IMAGE_LABEL, IMAGE_HOSTS, MAX_ARTICLE_CHARS, MAX_GALLERY_IMAGES, MAX_IMAGES,
    NON_ENGLISH_IMAGE_LABEL, NON_PATCH_TITLE, OFFICIAL_HOST, PATCH_PATH, SITE_CANDIDATES,
    STEAM_CLAN_IMAGE, STEAM_FEED, STEAM_HOST,
)
from crawler.patch_identity import (
    classify_category, compute_content_hash, effective_date, is_patch_title, iso_date, publication_date,
)

TITLE_SUFFIX = re.compile(r"\s*\|\s*Where Winds Meet.*$", re.I)
BBCODE_IMAGE = re.compile(r'\[img\b(?:\s+src="([^"]+)")?[^\]]*\]([^\[]*)\[/img\]', re.I)
BBCODE_BREAK = re.compile(r"\[(?:/?(?:p|h[1-6]|li|tr|list)|br)\b[^\]]*\]", re.I)
BBCODE_TAG = re.compile(r"\[/?(?:b|i|u|url|img|quote|code|spoiler|strike|table|td|th|\*)(?:=[^\]]*|\s+[^\]]*)?\]", re.I)
HTML_TAG = re.compile(r"</?(?:p|br|div|span|ul|ol|li|h[1-6]|a|strong|em|b|i|img|table|tr|td|script|style)\b[^>]*>", re.I)


def clean_text(value: str) -> str:
    return " ".join(value.split())[:MAX_ARTICLE_CHARS]


def clean_multiline(value: str) -> str:
    return "\n".join(line for part in value.splitlines() if (line := " ".join(part.split())))[:MAX_ARTICLE_CHARS]


def node_text(node) -> str:
    if node is None:
        return ""
    return str(node.get_all_text(separator=" ", strip=True, ignore_tags=("script", "style", "noscript")))


def _parse_official_anchor(anchor) -> RawPatch | None:
    url = urljoin(OFFICIAL_NEWS_URL, anchor.attrib.get("href", ""))
    parsed = urlparse(url)
    if parsed.hostname not in {OFFICIAL_HOST, f"www.{OFFICIAL_HOST}"} or parsed.scheme != "https":
        return None
    if not parsed.path.startswith("/news/official/"):
        return None
    heading = anchor.css(".news_tit, .title, h2, h3").first
    title = node_text(heading or anchor)
    year, day = (node_text(anchor.css(selector).first) for selector in (".date_year", ".date_day"))
    published = iso_date(f"{year}-{day.replace('.', '-')}")
    img = anchor.css("img").first
    raw_cover = (img.attrib.get("data-src") or img.attrib.get("src") or "") if img is not None else ""
    cover = image_url(raw_cover, url) if raw_cover else None
    return RawPatch(
        url=url, title=title, text="", published_at=published,
        effective_at=effective_date(title, published), cover_image=cover,
        category=classify_category(title, url),
    )


def official_news_entries(anchors) -> list[RawPatch]:
    """Parse every official /news/official/ listing entry without capping or blacklisting."""
    seen: dict[str, RawPatch] = {}
    for anchor in anchors:
        if entry := _parse_official_anchor(anchor):
            seen.setdefault(entry.url, entry)
    return list(seen.values())


def official_links(anchors) -> list[RawPatch]:
    """Legacy patch-only selector kept for compatibility helpers."""
    links: dict[str, RawPatch] = {}
    for anchor in anchors:
        entry = _parse_official_anchor(anchor)
        if entry is None:
            continue
        heading = anchor.css(".news_tit, .title, h2, h3").first
        path = urlparse(entry.url).path
        if not is_patch_title(entry.title) and (heading or NON_PATCH_TITLE.search(entry.title) or not PATCH_PATH.search(path)):
            continue
        links.setdefault(entry.url, entry)
    return sorted(links.values(), key=lambda raw: raw.published_at or "", reverse=True)[:SITE_CANDIDATES]


def next_news_page_url(page, current_page: int) -> str | None:
    """Return the validated HTTPS URL for the next official news listing page."""
    candidates = page.css(".pager a.next-btn[href]")
    href = candidates.first.attrib.get("href", "") if candidates else ""
    if not href:
        target_label = str(current_page + 1)
        for anchor in page.css(".pager a.page-num[href]"):
            if node_text(anchor).strip() == target_label:
                href = anchor.attrib.get("href", "")
                break
    if not href:
        return None
    resolved = urljoin(OFFICIAL_NEWS_URL, href)
    parsed = urlparse(resolved)
    if parsed.scheme == "https" and parsed.hostname in {OFFICIAL_HOST, f"www.{OFFICIAL_HOST}"} and parsed.path.startswith("/news/"):
        return resolved
    return None


def image_url(url: str, base: str) -> str | None:
    url = urljoin(base, url.strip().replace("{STEAM_CLAN_IMAGE}", STEAM_CLAN_IMAGE))
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.netloc in IMAGE_HOSTS and parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
        return url
    return None


def html_images(node, base: str, limit: int = MAX_IMAGES) -> tuple[str, ...]:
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
    known = list(dict.fromkeys(preferred))
    other = [url for url in dict.fromkeys(unclassified) if url not in known]
    return tuple((known + other)[:limit])


def article_to_raw(url: str, html: str, cover_image: str | None = None) -> RawPatch:
    if not isinstance(html, str) or not html.strip():
        return RawPatch(url, "", "", cover_image=cover_image)
    page = Selector(html, url=url)
    title = TITLE_SUFFIX.sub("", clean_text(node_text((page.css("h1.title") or page.css("title, h1")).first)))
    published = iso_date(clean_text(node_text(page.css(".date .txt, time[datetime]").first)))
    content = (page.css(".artText") or page.css("article") or page.css("main")).first
    text = extract_structured_text(content or page.css("body").first)
    ocr_imgs = html_images(content, url, MAX_IMAGES) if content is not None else ()
    gallery = html_images(content, url, MAX_GALLERY_IMAGES) if content is not None else ()
    raw = RawPatch(
        url=url, title=title, text=text, published_at=published,
        effective_at=effective_date(title, published, text), images=ocr_imgs,
        cover_image=cover_image or (gallery[0] if gallery else None),
        gallery_images=gallery, category=classify_category(title, url),
    )
    raw.content_hash = compute_content_hash(raw)
    return raw


def steam_raw_patches(api_json: dict, include_all: bool = False) -> list[RawPatch]:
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
        if not gid.isascii() or not gid.isdigit() or (not include_all and not is_patch_title(title, tagged)):
            continue
        url = f"https://{STEAM_HOST}/news/app/{STEAM_APP_ID}/view/{gid}"
        body = entry.get("contents") if isinstance(entry.get("contents"), str) else ""
        imgs = tuple(dict.fromkeys(
            image for match in BBCODE_IMAGE.finditer(body)
            if (image := image_url(match[1] or match[2], url))
        ))
        stripped = BBCODE_TAG.sub(" ", BBCODE_BREAK.sub("\n", BBCODE_IMAGE.sub("\n", body))).replace("\\[", "[")
        if HTML_TAG.search(stripped):
            selector = Selector(stripped)
            imgs = tuple(dict.fromkeys((*imgs, *html_images(selector, url, MAX_GALLERY_IMAGES))))
            stripped = extract_structured_text(selector)
        published = publication_date(entry.get("date"))
        raw = RawPatch(
            url=url, title=title, text=clean_multiline(stripped), published_at=published,
            effective_at=effective_date(title, published, stripped), images=imgs[:MAX_IMAGES],
            cover_image=imgs[0] if imgs else None, gallery_images=imgs[:MAX_GALLERY_IMAGES],
            category=classify_category(title, url),
        )
        raw.content_hash = compute_content_hash(raw)
        patches.append(raw)
    return patches

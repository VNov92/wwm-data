"""Chunked faithful translation and legacy summary builders for patch articles."""

from crawler.constants import DEFAULT_PATCH_SOURCE_TITLE, MAX_PATCH_SUMMARY_LEN
from crawler.models import RawPatch
from crawler.patch_chunks import chunk_text, split_dated_chunks
from crawler.patch_constants import MAX_TRANSLATION_CHUNK_CHARS
from crawler.patch_identity import article_slug, extract_campaign_title, version_string

_SECTION_SCHEMA = {
    "type": "OBJECT",
    "properties": {"title": {"type": "STRING"}, "items": {"type": "ARRAY", "items": {"type": "STRING"}}},
    "required": ["title", "items"],
}
ARTICLE_CHUNK_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "summary": {"type": "STRING"},
        "sections": {"type": "ARRAY", "items": _SECTION_SCHEMA},
    },
    "required": ["title", "summary", "sections"],
}


def needs_translation(raw: RawPatch, prev_article: dict | None) -> bool:
    """Return True if article is new, changed contentHash, or gained OCR text."""
    if not isinstance(prev_article, dict):
        return True
    if prev_article.get("ocrPending") and raw.text.strip():
        return True
    return not raw.content_hash or prev_article.get("contentHash") != raw.content_hash


def clean_sections(raw_sections: object, block_date: str | None) -> list[dict]:
    """Normalize AI-returned sections and attach optional rolling block date."""
    sections: list[dict] = []
    for sec in (raw_sections if isinstance(raw_sections, list) else []):
        if not isinstance(sec, dict):
            continue
        sec_title = str(sec.get("title") or "").strip()
        items = [it.strip() for it in (sec.get("items") or []) if isinstance(it, str) and it.strip()]
        if sec_title and items:
            entry = {"title": sec_title, "items": items}
            if block_date:
                entry["date"] = block_date
            sections.append(entry)
    return sections


def _chunk_prompt(raw: RawPatch, chunk: str, index: int, total: int, block_date: str | None) -> str:
    date_note = f"Mốc ngày của phần này: {block_date}\n" if block_date else ""
    return (
        "Bạn là biên dịch viên chuyên nghiệp cho game Where Winds Meet.\n"
        f"Dịch SÁT VÀ ĐẦY ĐỦ sang tiếng Việt phần {index + 1}/{total} của bài viết chính thức ({raw.url}).\n"
        f"Tiêu đề gốc: {raw.title.strip() or DEFAULT_PATCH_SOURCE_TITLE}\n"
        f"{date_note}Nội dung:\n{chunk}\n\n"
        "Quy tắc bắt buộc:\n"
        "1. KHÔNG tóm tắt hay lược bỏ bất kỳ mục đánh số, điều chỉnh, lỗi đã sửa, tên vật phẩm, giá, mốc thời gian nào.\n"
        "2. Giữ nguyên tên riêng trong ngoặc vuông [...] và mọi thông số/phần trăm/ngày giờ.\n"
        "3. Chia sections rõ ràng ({title, items[]}), mỗi mục là một dòng hoàn chỉnh tiếng Việt.\n"
        "4. Trả title (tiêu đề tiếng Việt ngắn gọn) và summary (1-3 câu tổng quát phần này)."
    )


def translate_article_with_caller(raw: RawPatch, api_key: str, current_version: str, call_gemini, max_tokens: int) -> dict:
    """Faithfully translate an article in chunks using the supplied Gemini caller."""
    effective = raw.effective_at or raw.published_at or ""
    published = raw.published_at or effective
    source_title = raw.title.strip() or DEFAULT_PATCH_SOURCE_TITLE
    gallery = list(raw.gallery_images or raw.images)
    base = {
        "id": article_slug(raw.url),
        "category": raw.category,
        "version": version_string(raw.title) or current_version,
        "publishedDate": published,
        "effectiveDate": effective,
        "originalTitle": source_title,
        "coverImage": raw.cover_image or (gallery[0] if gallery else None),
        "images": gallery,
        "source": {"title": source_title, "url": raw.url},
        "contentHash": raw.content_hash,
    }
    if not raw.text.strip() and raw.images:
        return {
            **base, "title": source_title,
            "summary": "Bài viết gốc hiển thị nội dung dạng hình ảnh. Vui lòng xem bộ ảnh chính thức bên dưới trong lúc hệ thống chờ nhận dạng văn bản (OCR).",
            "sections": [], "isRolling": False, "ocrPending": True,
        }
    plan = [
        (d, part)
        for d, block in split_dated_chunks(raw.text, raw.published_at)
        for part in chunk_text(block, MAX_TRANSLATION_CHUNK_CHARS)
    ]
    title, summary, sections = "", "", []
    for idx, (block_date, part) in enumerate(plan):
        data = call_gemini(_chunk_prompt(raw, part, idx, len(plan), block_date), api_key, ARTICLE_CHUNK_SCHEMA, max_tokens, dict)
        if idx == 0:
            title = str(data.get("title") or "").strip()
            summary = str(data.get("summary") or "").strip()[:MAX_PATCH_SUMMARY_LEN]
        sections.extend(clean_sections(data.get("sections"), block_date))
    distinct_dates = {s["date"] for s in sections if s.get("date")}
    return {
        **base, "title": title or source_title, "summary": summary or source_title,
        "sections": sections, "isRolling": len(distinct_dates) > 1, "ocrPending": False,
    }


def build_legacy_patch(articles: list[dict], current_version: str, campaign_title: str) -> dict:
    """Build backward-compatible top-level `patch` summary from current-patch articles."""
    primary = next((a for a in articles if a.get("category") in ("overview", "fixes") and a.get("sections")), articles[0])
    latest_date = max(a.get("effectiveDate") or a.get("publishedDate") or "" for a in articles)
    label = campaign_title or extract_campaign_title([a.get("originalTitle", "") for a in articles])
    title = f"Bản cập nhật Phiên bản {current_version}: {label}" if label else primary["title"]
    highlights = [a["title"] for a in articles[:4] if a.get("title")]
    sources = [a["source"] for a in articles[:3] if isinstance(a.get("source"), dict)]
    return {
        "version": primary.get("version") or current_version,
        "releaseDate": latest_date,
        "title": title[:180],
        "summary": str(primary.get("summary") or title)[:MAX_PATCH_SUMMARY_LEN],
        "highlights": highlights,
        "sections": primary.get("sections") or [],
        "sources": sources,
    }

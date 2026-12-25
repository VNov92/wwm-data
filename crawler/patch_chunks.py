"""Extract structured article text and split long rolling posts into dated chunks."""

import re

from crawler.patch_constants import MAX_ARTICLE_CHARS, MAX_TRANSLATION_CHUNK_CHARS, MONTH_DAY
from crawler.patch_identity import effective_date

_BLOCK_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "tr"})
_HEADING_TAGS = frozenset({"h2", "h3", "h4"})
_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg"})
_DATED_HEADING = re.compile(r"^##\s+(.+)$")


def _normalize_line(value: str) -> str:
    return " ".join(value.split())


def _walk_blocks(element, out: list[str]) -> None:
    for child in element:
        tag = child.tag.lower() if isinstance(child.tag, str) else ""
        if tag in _SKIP_TAGS:
            continue
        if tag in _BLOCK_TAGS:
            has_nested_block = any(
                isinstance(desc.tag, str) and desc.tag.lower() in _BLOCK_TAGS
                for desc in child.iterdescendants()
            )
            if has_nested_block:
                _walk_blocks(child, out)
                continue
            text = _normalize_line(" ".join(child.itertext()))
            if text:
                out.append(f"## {text}" if tag in _HEADING_TAGS else text)
            continue
        _walk_blocks(child, out)


def extract_structured_text(content_node) -> str:
    """Extract block-ordered text preserving headings and paragraph newlines."""
    if content_node is None:
        return ""
    blocks: list[str] = []
    root = getattr(content_node, "_root", None)
    if root is not None:
        _walk_blocks(root, blocks)
    if not blocks:
        raw = str(content_node.get_all_text(separator="\n", strip=True, ignore_tags=("script", "style", "noscript")))
        blocks = [line for part in raw.splitlines() if (line := _normalize_line(part))]
    return "\n".join(blocks)[:MAX_ARTICLE_CHARS]


def split_dated_chunks(text: str, published_at: str | None) -> list[tuple[str | None, str]]:
    """Split multi-date rolling posts into ordered `(iso_date, text)` blocks."""
    lines = text.splitlines()
    markers: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        match = _DATED_HEADING.match(line.strip())
        if not match or not MONTH_DAY.search(match[1]):
            continue
        if parsed := effective_date(match[1], published_at):
            markers.append((index, parsed))
    if len(markers) < 2:
        return [(None, text)]

    chunks: list[tuple[str | None, str]] = []
    first_idx = markers[0][0]
    intro = "\n".join(lines[:first_idx]).strip()
    if intro:
        chunks.append((None, intro))
    for pos, (start_idx, iso) in enumerate(markers):
        end_idx = markers[pos + 1][0] if pos + 1 < len(markers) else len(lines)
        block = "\n".join(lines[start_idx:end_idx]).strip()
        if block:
            chunks.append((iso, block))
    return chunks


def chunk_text(text: str, max_chars: int = MAX_TRANSLATION_CHUNK_CHARS) -> list[str]:
    """Split a text block cleanly along line boundaries without dropping characters."""
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in text.splitlines():
        if len(line) > max_chars:
            if current:
                chunks.append("\n".join(current))
                current, current_len = [], 0
            for start in range(0, len(line), max_chars):
                chunks.append(line[start:start + max_chars])
            continue
        added = len(line) + (1 if current else 0)
        if current and current_len + added > max_chars:
            chunks.append("\n".join(current))
            current, current_len = [line], len(line)
        else:
            current.append(line)
            current_len += added
    if current:
        chunks.append("\n".join(current))
    return chunks

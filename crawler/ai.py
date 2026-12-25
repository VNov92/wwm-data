"""Gemini API client for patch note translation and giftcode extraction."""

import json
import re

import requests

from crawler.ai_articles import build_legacy_patch, clean_sections, needs_translation, translate_article_with_caller
from crawler.constants import DEFAULT_PATCH_SOURCE_TITLE, GEMINI_MODELS
from crawler.models import RawPatch
from crawler.patch_constants import MAX_PATCH_TRANSLATION_CHARS, VERSION_LABEL

_GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
_HTTP_TIMEOUT = 45
_MAX_PATCH_TOKENS = 8192
_MAX_CODES_TOKENS = 1024
_MAX_INPUT_CHARS = 12000
_CODE_RE = re.compile(r"[A-Z0-9]{4,24}")

_PATCH_RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "version": {"type": "STRING"},
        "releaseDate": {"type": "STRING"},
        "title": {"type": "STRING"},
        "summary": {"type": "STRING"},
        "highlights": {"type": "ARRAY", "items": {"type": "STRING"}},
        "sections": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"title": {"type": "STRING"}, "items": {"type": "ARRAY", "items": {"type": "STRING"}}},
                "required": ["title", "items"],
            },
        },
        "sources": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"title": {"type": "STRING"}, "url": {"type": "STRING"}},
                "required": ["title", "url"],
            },
        },
    },
    "required": ["version", "releaseDate", "title", "summary", "highlights", "sections", "sources"],
}
_CODES_RESPONSE_SCHEMA = {"type": "ARRAY", "items": {"type": "STRING"}}

__all__ = [
    "build_legacy_patch", "extract_codes", "needs_translation", "should_translate",
    "translate_article", "translate_patch",
]


def should_translate(raw: RawPatch, prev_patch: dict | None) -> bool:
    """Return False when prev_patch already cites raw.url in its sources."""
    if not isinstance(prev_patch, dict):
        return True
    return not any(isinstance(src, dict) and src.get("url") == raw.url for src in (prev_patch.get("sources") or []))


def _extract_candidate_text(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return None
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    for part in parts:
        if isinstance(part, dict) and isinstance(part.get("text"), str) and part["text"].strip():
            return part["text"]
    return None


def _error_message(resp) -> str:
    try:
        err = (resp.json() or {}).get("error") or {}
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
    except Exception:
        pass
    return f"HTTP {resp.status_code}"


def _call_gemini(prompt: str, api_key: str, schema: dict, max_tokens: int, expect_type: type) -> object:
    key = api_key.strip() if isinstance(api_key, str) else ""
    if not key:
        raise ValueError("Gemini API key is required")
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema, "maxOutputTokens": max_tokens},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": key}
    last_error: Exception | None = None
    for model in GEMINI_MODELS:
        try:
            resp = requests.post(_GEMINI_ENDPOINT.format(model=model), headers=headers, json=body, timeout=_HTTP_TIMEOUT)
            if resp.status_code in (400, 401, 403):
                raise RuntimeError(f"Gemini HTTP {resp.status_code} ({model}): {_error_message(resp)}")
            if resp.status_code >= 400:
                last_error = RuntimeError(f"Gemini HTTP {resp.status_code} ({model}): {_error_message(resp)}")
                continue
            text = _extract_candidate_text(resp.json())
            if not text:
                last_error = RuntimeError(f"Gemini returned empty response ({model})")
                continue
            parsed = json.loads(text)
            if not isinstance(parsed, expect_type):
                last_error = ValueError(f"Expected {expect_type.__name__} from Gemini ({model})")
                continue
            return parsed
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            last_error = exc
    raise RuntimeError(str(last_error) if last_error else "All Gemini models failed")


def _normalize_patch(data: dict, raw: RawPatch) -> dict:
    release_date = str(data.get("releaseDate") or data.get("release_date") or "").strip()
    title = str(data.get("title") or "").strip()
    version = VERSION_LABEL.search(raw.title)
    return {
        "version": version[1] if version else str(data.get("version") or "").strip(),
        "releaseDate": raw.effective_at or release_date,
        "title": title,
        "summary": str(data.get("summary") or "").strip(),
        "highlights": [i.strip() for i in (data.get("highlights") or []) if isinstance(i, str) and i.strip()],
        "sections": clean_sections(data.get("sections"), None),
        "sources": [{"title": raw.title.strip() or title or DEFAULT_PATCH_SOURCE_TITLE, "url": raw.url}],
    }


def translate_article(raw: RawPatch, api_key: str, current_version: str) -> dict:
    """Translate a current-patch article faithfully in chunks via Gemini."""
    return translate_article_with_caller(raw, api_key, current_version, _call_gemini, _MAX_PATCH_TOKENS)


def translate_patch(raw: RawPatch, api_key: str) -> dict:
    """Translate a single RawPatch into legacy Vietnamese PatchInfo JSON via Gemini."""
    prompt = (
        "Bạn là biên tập viên theo dõi bản cập nhật Where Winds Meet.\n"
        f"Thông báo chính thức ({raw.url}) — Tiêu đề: {raw.title.strip() or DEFAULT_PATCH_SOURCE_TITLE}\n"
        f"Ngày đăng: {raw.published_at or 'chưa rõ'} | Ngày áp dụng: {raw.effective_at or 'chưa rõ'}\n"
        f"Nội dung: {raw.text[:MAX_PATCH_TRANSLATION_CHARS]}\n\n"
        "Trích xuất và dịch sang tiếng Việt theo đúng JSON schema."
    )
    return _normalize_patch(_call_gemini(prompt, api_key, _PATCH_RESPONSE_SCHEMA, _MAX_PATCH_TOKENS, dict), raw)


def extract_codes(text: str, api_key: str) -> list[str]:
    """Extract normalized uppercase giftcodes from raw text using Gemini."""
    if not isinstance(text, str) or not text.strip() or not isinstance(api_key, str) or not api_key.strip():
        return []
    prompt = (
        "Extract all valid active Where Winds Meet giftcodes / redeem codes found in the text below. "
        "Return only a JSON array of alphanumeric code strings (4-24 chars). "
        "Do not guess or include ordinary English words.\n\n"
        f"Text:\n{text[:_MAX_INPUT_CHARS]}"
    )
    items = _call_gemini(prompt, api_key, _CODES_RESPONSE_SCHEMA, _MAX_CODES_TOKENS, list)
    normalized: list[str] = []
    for raw_code in items:
        if isinstance(raw_code, str) and _CODE_RE.fullmatch(code := raw_code.strip().upper()) and code not in normalized:
            normalized.append(code)
    return normalized

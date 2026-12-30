"""Main orchestration runner for the self-healing crawler."""

from datetime import datetime, timezone
import logging
import os
from pathlib import Path

from crawler.ai import build_legacy_patch, needs_translation, translate_article
from crawler.constants import SCHEMA_VERSION
from crawler.health import build_health
from crawler.models import RawPatch, TierResult
from crawler.patch_identity import major_minor
from crawler.sources import official_patch, yar_codes
from crawler.store import load, save_atomic
from crawler.validate import parse_version, validate_article, validate_codes, validate_patch_feed

logger = logging.getLogger(__name__)


def _log_results(label: str, results: list[TierResult]) -> None:
    for res in results:
        logger.info("[%s] tier=%s name=%s result=%s message=%s", label, res.tier, res.name, res.result, res.message)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write(f"### Feed {label}\n\n")
            for res in results:
                message = " ".join(res.message.split()).replace("`", "'")
                stream.write(f"- {res.name} / {res.tier} / {res.result} · `{message}`\n")
            stream.write("\n")


def _prev_list(doc: dict | None, key: str) -> list:
    val = doc.get(key) if isinstance(doc, dict) else None
    return val if isinstance(val, list) else []


def _prev_dict(doc: dict | None, key: str) -> dict | None:
    val = doc.get(key) if isinstance(doc, dict) else None
    return val if isinstance(val, dict) else None


def _process_codes(prev_doc: dict | None, now: datetime, codes_source, api_key: str | None) -> dict:
    prev_items = _prev_list(prev_doc, "items")
    prev_expired = _prev_list(prev_doc, "expired")
    prev_health = _prev_dict(prev_doc, "health")
    codes_data, raw_results = codes_source(prev_items=prev_items, api_key=api_key)
    results = list(raw_results or [])
    items, expired, success = prev_items, prev_expired, False

    if isinstance(codes_data, dict):
        cand_items = codes_data.get("items") if isinstance(codes_data.get("items"), list) else []
        cand_expired = codes_data.get("expired") if isinstance(codes_data.get("expired"), list) else []
        ok, reason = validate_codes(cand_items, prev_items, cand_expired)
        if ok:
            if not cand_expired:
                active = {item["code"] for item in cand_items}
                cand_expired = [code for code in prev_expired if code not in active]
            items, expired, success = cand_items, cand_expired, True
        else:
            results.append(TierResult("codes.yar.gg", "validate", "error", reason))

    _log_results("codes", results)
    return {
        "schema_version": SCHEMA_VERSION,
        "health": build_health(prev_health, now, success, results),
        "items": items,
        "expired": expired,
    }


def _prev_major(prev_doc: dict | None) -> tuple[int, int] | None:
    if not isinstance(prev_doc, dict):
        return None
    raw_ver = prev_doc.get("currentVersion") or (prev_doc.get("patch") or {}).get("version", "")
    parsed = parse_version(raw_ver) if isinstance(raw_ver, str) else None
    return major_minor(parsed) if parsed else None


def _process_article(raw: RawPatch, prev_art: dict | None, current_ver: str, key: str, results: list[TierResult]) -> tuple[dict | None, bool]:
    # Preserve a previously translated article if OCR temporarily failed.
    if not raw.text.strip() and prev_art and not prev_art.get("ocrPending") and prev_art.get("sections"):
        results.append(TierResult("patch", "retained", "ok", raw.url))
        return prev_art, False
    if prev_art and not needs_translation(raw, prev_art):
        refreshed = {**prev_art}
        if raw.cover_image and not refreshed.get("coverImage"):
            refreshed["coverImage"] = raw.cover_image
        if raw.gallery_images and len(raw.gallery_images) > len(refreshed.get("images") or []):
            refreshed["images"] = list(raw.gallery_images)
        return refreshed, False
    if not raw.text.strip() and raw.images:
        pending = translate_article(raw, "", current_ver)
        ok, reason = validate_article(pending)
        if ok:
            results.append(TierResult("patch", "ocr_pending", "empty", raw.url))
            return pending, False
        results.append(TierResult("patch", "validate", "error", f"{raw.url}: {reason}"))
        return prev_art, True
    if not key:
        results.append(TierResult("gemini", "translate", "error", "missing GEMINI_API_KEY"))
        return prev_art, True
    try:
        candidate = translate_article(raw, key, current_ver)
        ok, reason = validate_article(candidate)
        if ok:
            results.append(TierResult("gemini", "translate", "ok", f"{candidate['id']} ({candidate['category']})"))
            return candidate, False
        results.append(TierResult("gemini", "translate", "error", f"{raw.url}: {reason}"))
    except Exception as exc:
        results.append(TierResult("gemini", "translate", "error", f"{raw.url}: {exc}"))
    return prev_art, True


def _process_patch(prev_doc: dict | None, now: datetime, patch_source, api_key: str | None) -> dict:
    prev_health = _prev_dict(prev_doc, "health")
    prev_patch = _prev_dict(prev_doc, "patch")
    prev_articles = _prev_list(prev_doc, "articles")
    prev_by_url = {
        a["source"]["url"]: a for a in prev_articles
        if isinstance(a, dict) and isinstance(a.get("source"), dict) and isinstance(a["source"].get("url"), str)
    }
    prev_ver = prev_doc.get("currentVersion") if isinstance(prev_doc, dict) else None
    prev_campaign = prev_doc.get("campaignTitle", "") if isinstance(prev_doc, dict) else ""

    bundle, raw_results = patch_source(min_major=_prev_major(prev_doc))
    results = list(raw_results or [])
    key = api_key.strip() if isinstance(api_key, str) else ""

    out_doc = {
        "schema_version": SCHEMA_VERSION,
        "currentVersion": prev_ver,
        "campaignTitle": prev_campaign,
        "patch": prev_patch,
        "articles": prev_articles,
    }
    success = False

    if isinstance(bundle, dict) and isinstance(bundle.get("articles"), list) and bundle["articles"]:
        current_ver = str(bundle.get("current_version") or "").strip()
        campaign = str(bundle.get("campaign_title") or "").strip()
        had_error = False
        next_articles: list[dict] = []
        for raw in bundle["articles"]:
            art, failed = _process_article(raw, prev_by_url.get(raw.url), current_ver, key, results)
            had_error = had_error or failed
            if art is not None:
                next_articles.append(art)
        if next_articles:
            next_articles.sort(key=lambda a: (a.get("effectiveDate", ""), a.get("publishedDate", ""), a.get("category") == "overview"), reverse=True)
            candidate = {
                "schema_version": SCHEMA_VERSION,
                "currentVersion": current_ver,
                "campaignTitle": campaign,
                "patch": build_legacy_patch(next_articles, current_ver, campaign),
                "articles": next_articles,
            }
            ok, reason = validate_patch_feed(candidate, prev_doc)
            if ok:
                out_doc = candidate
                success = not had_error
            else:
                results.append(TierResult("patch", "validate", "error", reason))

    _log_results("patch", results)
    return {
        "schema_version": SCHEMA_VERSION,
        "health": build_health(prev_health, now, success, results),
        "currentVersion": out_doc["currentVersion"],
        "campaignTitle": out_doc["campaignTitle"],
        "patch": out_doc["patch"],
        "articles": out_doc["articles"],
    }


def run(
    now: datetime | None = None,
    data_dir: Path = Path("data"),
    codes_source=yar_codes.collect,
    patch_source=official_patch.collect_current_patch,
    api_key: str | None = None,
) -> int:
    attempt_at = now or datetime.now(timezone.utc)
    codes_path = data_dir / "codes.json"
    patch_path = data_dir / "patch.json"
    save_atomic(codes_path, _process_codes(load(codes_path), attempt_at, codes_source, api_key))
    save_atomic(patch_path, _process_patch(load(patch_path), attempt_at, patch_source, api_key))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    raise SystemExit(run(api_key=os.environ.get("GEMINI_API_KEY")))

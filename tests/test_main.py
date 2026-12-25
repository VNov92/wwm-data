"""Tests for atomic JSON storage and multi-article crawler orchestration."""

from datetime import datetime, timezone

from crawler.main import run
from crawler.models import RawPatch, TierResult
from crawler.store import load, save_atomic

NOW = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)
OLD_CODES = {
    "schema_version": 1,
    "health": {"last_success_at": "2026-12-25T00:00:00Z", "status": "ok"},
    "items": [{"code": "KEEPME1", "reward_text": None, "added_at": None}],
    "expired": [],
}
OLD_PATCH = {
    "schema_version": 1,
    "health": {"last_success_at": "2026-12-25T00:00:00Z", "status": "ok"},
    "currentVersion": "2.5",
    "campaignTitle": "Blossoms in Bloom",
    "patch": {
        "version": "2.5",
        "releaseDate": "2026-12-10",
        "title": "Bản cập nhật 2.5",
        "summary": "Tóm tắt",
        "highlights": ["Điểm 1"],
        "sections": [{"title": "Cập nhật", "items": ["Nội dung cũ"]}],
        "sources": [{"title": "O", "url": "https://www.wherewindsmeetgame.com/news/official/25.html"}],
    },
    "articles": [{
        "id": "25",
        "category": "overview",
        "version": "2.5",
        "publishedDate": "2026-12-10",
        "effectiveDate": "2026-12-10",
        "title": "Tổng quan 2.5",
        "originalTitle": "Version 2.5 Update Overview",
        "summary": "Tóm tắt",
        "sections": [{"title": "Cập nhật", "items": ["Nội dung cũ"]}],
        "coverImage": None,
        "images": [],
        "source": {"title": "O", "url": "https://www.wherewindsmeetgame.com/news/official/25.html"},
        "contentHash": "hash-same",
        "isRolling": False,
        "ocrPending": False,
    }],
}


def _bundle(raw: RawPatch, version: str = "2.5", campaign: str = "Blossoms in Bloom") -> dict:
    return {"current_version": version, "campaign_title": campaign, "articles": [raw]}


def _translated(raw: RawPatch, version: str = "2.5") -> dict:
    return {
        "id": "art",
        "category": raw.category,
        "version": version,
        "publishedDate": raw.published_at or "2026-12-25",
        "effectiveDate": raw.effective_at or "2026-12-25",
        "title": f"Bản dịch {version}",
        "originalTitle": raw.title,
        "summary": "Tóm tắt đầy đủ",
        "sections": [{"title": "Sửa lỗi", "items": ["Chi tiết 1"]}],
        "coverImage": None,
        "images": [],
        "source": {"title": raw.title, "url": raw.url},
        "contentHash": raw.content_hash,
        "isRolling": False,
        "ocrPending": False,
    }


def test_codes_failure_keeps_items_updates_health(tmp_path):
    save_atomic(tmp_path / "codes.json", OLD_CODES)
    save_atomic(tmp_path / "patch.json", OLD_PATCH)
    rc = run(
        NOW, tmp_path,
        lambda **kw: (None, [TierResult("codes.yar.gg", "api", "blocked", "403")]),
        lambda **kw: (None, [TierResult("official", "html", "error", "500")]),
        api_key=None,
    )
    assert rc == 0
    saved = load(tmp_path / "codes.json")
    assert saved["items"] == OLD_CODES["items"]
    assert saved["health"]["status"] == "degraded"


def test_codes_success_writes_items_and_expired(tmp_path):
    save_atomic(tmp_path / "codes.json", OLD_CODES)
    save_atomic(tmp_path / "patch.json", OLD_PATCH)
    new_data = {"items": [{"code": "NEWCODE1", "reward_text": "Jade", "added_at": None}], "expired": ["KEEPME1"]}
    run(NOW, tmp_path, lambda **kw: (new_data, [TierResult("codes.yar.gg", "api", "ok", "1")]), lambda **kw: (None, []), api_key=None)
    saved = load(tmp_path / "codes.json")
    assert saved["items"][0]["code"] == "NEWCODE1"
    assert saved["expired"] == ["KEEPME1"]
    assert saved["health"]["status"] == "ok"


def test_patch_same_content_hash_skips_translation(tmp_path, monkeypatch):
    save_atomic(tmp_path / "codes.json", OLD_CODES)
    save_atomic(tmp_path / "patch.json", OLD_PATCH)
    monkeypatch.setattr("crawler.main.translate_article", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("called")))
    raw = RawPatch(
        "https://www.wherewindsmeetgame.com/news/official/25.html",
        "Version 2.5 Update Overview", "body", "2026-12-10", "2026-12-10",
        category="overview", content_hash="hash-same",
    )
    run(NOW, tmp_path, lambda **kw: (None, []), lambda **kw: (_bundle(raw), [TierResult("official", "html", "ok", "same")]), api_key="k")
    saved = load(tmp_path / "patch.json")
    assert saved["health"]["status"] == "ok"
    assert len(saved["articles"]) == 1


def test_patch_changed_content_hash_on_same_url_retranslates(tmp_path, monkeypatch):
    save_atomic(tmp_path / "codes.json", OLD_CODES)
    save_atomic(tmp_path / "patch.json", OLD_PATCH)
    raw = RawPatch(
        "https://www.wherewindsmeetgame.com/news/official/25.html",
        "Version 2.5 Update Overview", "updated rolling body", "2026-12-10", "2026-12-25",
        category="overview", content_hash="hash-new",
    )
    called = []
    monkeypatch.setattr("crawler.main.translate_article", lambda r, k, v: (called.append(r.content_hash), _translated(r, v))[1])
    run(NOW, tmp_path, lambda **kw: (None, []), lambda **kw: (_bundle(raw), [TierResult("official", "html", "ok", "updated")]), api_key="ok")
    assert called == ["hash-new"]
    assert load(tmp_path / "patch.json")["articles"][0]["contentHash"] == "hash-new"


def test_output_has_schema_version_1(tmp_path):
    run(NOW, tmp_path, lambda **kw: (None, []), lambda **kw: (None, []), api_key=None)
    assert load(tmp_path / "codes.json")["schema_version"] == 1
    assert load(tmp_path / "patch.json")["schema_version"] == 1


def test_patch_missing_and_invalid_api_key_keep_previous(tmp_path, monkeypatch):
    save_atomic(tmp_path / "codes.json", OLD_CODES)
    save_atomic(tmp_path / "patch.json", OLD_PATCH)
    raw = RawPatch("https://www.wherewindsmeetgame.com/news/official/26.html", "Version 2.6", "body", "2026-12-25", "2026-12-25", content_hash="h26")
    run(NOW, tmp_path, lambda **kw: (None, []), lambda **kw: (_bundle(raw, "2.6"), []), api_key="")
    saved = load(tmp_path / "patch.json")
    assert saved["currentVersion"] == "2.5"
    assert saved["health"]["status"] == "degraded"
    assert any(s["name"] == "gemini" and s["message"] == "missing GEMINI_API_KEY" for s in saved["health"]["sources"])

    monkeypatch.setattr("crawler.main.translate_article", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Gemini HTTP 401")))
    run(NOW, tmp_path, lambda **kw: (None, []), lambda **kw: (_bundle(raw, "2.6"), []), api_key="bad")
    saved2 = load(tmp_path / "patch.json")
    assert saved2["currentVersion"] == "2.5"
    assert any(s["name"] == "gemini" and "401" in s["message"] for s in saved2["health"]["sources"])


def test_version_jump_and_regression_guard(tmp_path, monkeypatch):
    save_atomic(tmp_path / "codes.json", OLD_CODES)
    save_atomic(tmp_path / "patch.json", OLD_PATCH)
    raw26 = RawPatch("https://www.wherewindsmeetgame.com/news/official/26.html", "Version 2.6", "new", "2026-12-25", "2026-12-25", category="overview", content_hash="h26")
    monkeypatch.setattr("crawler.main.translate_article", lambda r, k, v: _translated(r, v))
    run(NOW, tmp_path, lambda **kw: (None, []), lambda **kw: (_bundle(raw26, "2.6", "New Era"), []), api_key="ok")
    saved = load(tmp_path / "patch.json")
    assert saved["currentVersion"] == "2.6"
    assert len(saved["articles"]) == 1
    assert saved["health"]["status"] == "ok"

    raw24 = RawPatch("https://www.wherewindsmeetgame.com/news/official/24.html", "Version 2.4", "old", "2026-11-26", "2026-11-26", category="overview", content_hash="h24")
    run(NOW, tmp_path, lambda **kw: (None, []), lambda **kw: (_bundle(raw24, "2.4"), []), api_key="ok")
    assert load(tmp_path / "patch.json")["currentVersion"] == "2.6"


def test_codes_invalid_payload_keeps_old_items(tmp_path):
    save_atomic(tmp_path / "codes.json", OLD_CODES)
    save_atomic(tmp_path / "patch.json", OLD_PATCH)
    run(NOW, tmp_path, lambda **kw: ({"items": [{"code": "!!"}], "expired": []}, []), lambda **kw: (None, []))
    saved = load(tmp_path / "codes.json")
    assert saved["items"] == OLD_CODES["items"]
    assert saved["health"]["status"] == "degraded"


def test_store_load_missing_or_corrupted_and_atomic_write(tmp_path):
    assert load(tmp_path / "missing.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert load(bad) is None
    target = tmp_path / "nested" / "out.json"
    save_atomic(target, {"xin_chao": "Việt Nam"})
    assert load(target) == {"xin_chao": "Việt Nam"}
    assert not target.with_name("out.json.tmp").exists()

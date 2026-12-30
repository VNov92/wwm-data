from datetime import datetime, timezone

from scrapling.parser import Selector

from crawler.main import _process_codes
from crawler.sources import yar_codes


class Response(Selector):
    status = 200


def test_valid_cards_with_passive_challenge_script(monkeypatch):
    def offline(*args, **kwargs):
        raise OSError("primary unavailable")

    page = Response('<article class="code-card is-unused" data-code="NEW123"></article>'
                    '<script src="/cdn-cgi/challenge-platform/test"></script>')
    monkeypatch.setattr(yar_codes.requests, "get", offline)
    monkeypatch.setattr(yar_codes.Fetcher, "get", lambda *a, **kw: page)
    monkeypatch.setattr(yar_codes.StealthyFetcher, "fetch", offline)
    doc = _process_codes({"expired": ["OLD123", "NEW123"]}, datetime.now(timezone.utc),
                         yar_codes.collect, None)
    assert doc["health"]["status"] == "ok"
    assert doc["health"]["sources"][-1]["tier"] == "html"
    assert doc["expired"] == ["OLD123"]
    assert [row["code"] for row in doc["items"]] == ["NEW123"]


def test_challenge_with_unrelated_data_attribute_is_blocked():
    import pytest
    page = Response('<div data-code="FAKE123"></div><script>challenge-platform</script>')
    with pytest.raises(yar_codes.BlockedError):
        yar_codes._parse_dom_tier(page, "html")


def test_primary_failure_remains_visible(monkeypatch):
    failures = iter(["primary timeout", "second failure"])

    def offline(*args, **kwargs):
        raise OSError(next(failures, "offline"))

    monkeypatch.setattr(yar_codes.requests, "get", offline)
    monkeypatch.setattr(yar_codes.Fetcher, "get", offline)
    monkeypatch.setattr(yar_codes.StealthyFetcher, "fetch", offline)
    _, results = yar_codes.collect()
    assert "primary timeout" in results[0].message

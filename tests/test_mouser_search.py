"""Mouser as a parts source: search rows, the write-only key, MOUSER_API_KEY."""

import json
import os
import sys
import urllib.parse

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import settings_store as st  # noqa: E402
import view_parts  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "mouser", "keyword.json")
LONG_KEY = "mouser-secret-0123456789-abcdefghijkl"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.delenv("MOUSER_API_KEY", raising=False)


@pytest.fixture
def calls(monkeypatch):
    got = []

    def fake(url, data=None, headers=None, form=False):
        got.append({"url": url, "data": data})
        with open(FIXTURE, encoding="utf-8") as fh:
            return json.load(fh)
    monkeypatch.setattr(view_parts, "_http_json", fake)
    return got


def _source():
    out = view_parts.get("/api/v1/parts/sources", {}, ".")
    return next(s for s in out["sources"] if s["id"] == "mouser")


def test_rows_and_price_ladder(calls):
    st.write({"mouser_key": LONG_KEY})
    out = view_parts.search_mouser("LM358", 30)
    assert out["total"] == 2
    a, b = out["results"]
    for row in out["results"]:
        assert row["source"] == "mouser" and row["importable"] is False
        for k in ("mpn", "manufacturer", "desc", "stock", "price", "datasheet", "url"):
            assert k in row
    assert a["mpn"] == "LM358DR" and a["manufacturer"] == "Texas Instruments"
    assert a["stock"] == 1234 and isinstance(a["stock"], int)
    assert a["prices"] == [{"qty": 1, "usd": 0.52}, {"qty": 10, "usd": 0.431},
                           {"qty": 1000, "usd": 1234.5}]
    assert a["price"] == 0.52 and a["currency"] == "USD"
    assert b["stock"] == 0
    assert b["prices"] == [{"qty": 1, "usd": 0.52}, {"qty": 2500, "usd": 1234.56}]
    assert b["currency"] == "EUR"


def test_no_price_breaks(monkeypatch):
    st.write({"mouser_key": LONG_KEY})
    monkeypatch.setattr(view_parts, "_http_json", lambda *a, **k: {
        "SearchResults": {"NumberOfResult": 1, "Parts": [
            {"ManufacturerPartNumber": "X", "Availability": "5 In Stock"}]}})
    row = view_parts.search_mouser("X")["results"][0]
    assert row["price"] is None and row["prices"] == []


def test_request_url_carries_key(calls):
    st.write({"mouser_key": LONG_KEY})
    view_parts.search_mouser("LM358", 5)
    url = urllib.parse.urlsplit(calls[0]["url"])
    assert url.netloc == "api.mouser.com" and url.path.endswith("/search/keyword")
    assert urllib.parse.parse_qs(url.query)["apiKey"] == [LONG_KEY]
    assert calls[0]["data"]["SearchByKeywordRequest"]["keyword"] == "LM358"


def test_without_key_501_and_no_http(monkeypatch):
    monkeypatch.setattr(view_parts, "_http_json",
                        lambda *a, **k: pytest.fail("no HTTP without a key"))
    assert _source()["ready"] is False
    for call in (lambda: view_parts.search("x", "mouser", "."),
                 lambda: view_parts.get("/api/v1/parts/search",
                                        {"q": ["x"], "source": ["mouser"]}, ".")):
        with pytest.raises(view_parts.PartsError) as err:
            call()
        assert err.value.code == 501
        assert "MOUSER_API_KEY" in str(err.value) and "Settings" in str(err.value)


def test_saved_key_makes_source_ready(calls):
    st.write({"mouser_key": LONG_KEY})
    assert _source()["ready"] is True
    assert view_parts.search("LM358", "mouser", ".")["total"] == 2


def test_key_is_write_only():
    out = st.write({"mouser_key": LONG_KEY})
    assert out["mouser"]["key_set"] is True
    assert out["mouser"]["key_source"] == "settings"
    assert out["mouser"]["key_hint"] == "…" + LONG_KEY[-4:]
    assert LONG_KEY not in json.dumps(out)
    assert LONG_KEY not in json.dumps(st.public())


def test_env_wins(monkeypatch, calls):
    st.write({"mouser_key": LONG_KEY})
    monkeypatch.setenv("MOUSER_API_KEY", "env-key-abcdefgh")
    assert st.mouser_key() == ("env-key-abcdefgh", "env")
    view_parts.search_mouser("x")
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(calls[0]["url"]).query)["apiKey"] \
        == ["env-key-abcdefgh"]
    assert st.public()["mouser"]["key_source"] == "env"
    assert "env-key-abcdefgh" not in json.dumps(st.public())


def test_empty_clears_and_bad_values_rejected():
    st.write({"mouser_key": LONG_KEY})
    out = st.write({"mouser_key": ""})
    assert out["mouser"]["key_set"] is False and out["mouser"]["key_source"] is None
    assert _source()["ready"] is False
    for bad in (5, None, "a\nb", "x" * 500):
        with pytest.raises(ValueError):
            st.write({"mouser_key": bad})


def test_other_settings_untouched():
    st.write({"base_url": "https://api.deepseek.com/v1", "key": "agent-key-123456",
              "web": {"search_key": "web-key-123456"}})
    before = st.agent()
    st.write({"mouser_key": LONG_KEY})
    assert st.agent() == before
    st.write({"model": "deepseek-chat"})
    assert st.mouser_key() == (LONG_KEY, "settings")


def test_http_error_hides_key(monkeypatch):
    st.write({"mouser_key": LONG_KEY})

    def boom(url, *a, **k):
        raise view_parts.PartsError(502, "api.mouser.com answered 403: bad %s" % url)
    monkeypatch.setattr(view_parts, "_http_json", boom)
    with pytest.raises(view_parts.PartsError) as err:
        view_parts.search_mouser("x")
    assert err.value.code == 502 and LONG_KEY not in str(err.value)


def test_api_errors_in_body_hide_key(monkeypatch):
    st.write({"mouser_key": LONG_KEY})
    monkeypatch.setattr(view_parts, "_http_json", lambda *a, **k: {
        "Errors": [{"Message": "Invalid key " + LONG_KEY}], "SearchResults": None})
    with pytest.raises(view_parts.PartsError) as err:
        view_parts.search_mouser("x")
    assert LONG_KEY not in str(err.value)

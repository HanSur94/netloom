"""Per-source MPN price lookups (Mouser partnumber, DigiKey keyword); no network."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_parts  # noqa: E402

FX = os.path.join(ROOT, "tests", "fixtures")
KEY = "mouser-secret-0123456789-abcdefghijkl"


def _load(*parts):
    with open(os.path.join(FX, *parts), encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings.json"))
    for n in ("MOUSER_API_KEY", "DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "DIGIKEY_CURRENCY"):
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setitem(view_parts._TOKEN, "value", None)
    monkeypatch.setitem(view_parts._TOKEN, "exp", 0)


def _net(monkeypatch, responder):
    calls = []

    def fake(url, data=None, headers=None, form=False):
        calls.append({"url": url, "data": data, "headers": headers})
        return responder(url, data)
    monkeypatch.setattr(view_parts, "_http_json", fake)
    return calls


# ---- Mouser ---- #

def test_mouser_batches_of_ten(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", KEY)
    calls = _net(monkeypatch, lambda u, d: {"Errors": [], "SearchResults": {"Parts": []}})
    mpns = ["P%d" % i for i in range(25)]
    out = view_parts.mouser_prices(mpns)
    assert len(calls) == 3
    sizes = [len(c["data"]["SearchByPartRequest"]["mouserPartNumber"].split("|")) for c in calls]
    assert sizes == [10, 10, 5]
    assert all("/search/partnumber" in c["url"] for c in calls)
    assert set(out) == set(mpns) and all(v["ladder"] is None and v["reason"] for v in out.values())


def test_mouser_ladder_stock_currency(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", KEY)
    _net(monkeypatch, lambda u, d: _load("mouser", "partnumber.json"))
    out = view_parts.mouser_prices(["LM358DR", "NE555P"])
    assert out["LM358DR"] == {"ladder": [{"qty": 1, "price": 0.52}, {"qty": 10, "price": 0.431},
                                         {"qty": 1000, "price": 0.30}],
                              "stock": 1234, "currency": "USD"}
    assert out["NE555P"]["currency"] == "EUR" and out["NE555P"]["stock"] == 0
    assert out["NE555P"]["ladder"][1] == {"qty": 100, "price": 0.4}


def test_mouser_near_match_is_no_price_but_case_matches(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", KEY)
    _net(monkeypatch, lambda u, d: _load("mouser", "no_match.json"))
    out = view_parts.mouser_prices(["LM358DR"])
    assert out["LM358DR"]["ladder"] is None and out["LM358DR"]["reason"]
    out = view_parts.mouser_prices(["lm358dr2"])
    assert out["lm358dr2"]["ladder"] == [{"qty": 1, "price": 0.6}]


def test_mouser_without_key_no_network(monkeypatch):
    calls = _net(monkeypatch, lambda u, d: pytest.fail("network"))
    out = view_parts.mouser_prices(["A", "B"])
    assert not calls
    assert all(v["ladder"] is None and "key" in v["reason"] for v in out.values())


def test_mouser_errors_become_no_price_without_key(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", KEY)
    _net(monkeypatch, lambda u, d: {"Errors": [{"Message": "Invalid key " + KEY}]})
    out = view_parts.mouser_prices(["A"])
    assert out["A"]["ladder"] is None and "Invalid key" in out["A"]["reason"]
    assert KEY not in out["A"]["reason"]

    def boom(u, d):
        raise view_parts.PartsError(502, "failed " + u)
    _net(monkeypatch, boom)
    out = view_parts.mouser_prices(["A"])
    assert out["A"]["ladder"] is None and KEY not in out["A"]["reason"]


# ---- DigiKey ---- #

def _dk(monkeypatch):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "sec")

    def resp(url, data):
        if url == view_parts.DIGIKEY_TOKEN_URL:
            return {"access_token": "tok", "expires_in": 600}
        return _load("digikey", "keyword.json")
    return _net(monkeypatch, resp)


def _search_calls(calls):
    return [c for c in calls if c["url"] == view_parts.DIGIKEY_SEARCH_URL]


def test_digikey_exact_mpn_standard_pricing(monkeypatch):
    calls = _dk(monkeypatch)
    out = view_parts.digikey_prices(["lm358dr"])
    e = out["lm358dr"]
    assert e["ladder"] == [{"qty": 1, "price": 0.58}, {"qty": 10, "price": 0.45},
                           {"qty": 100, "price": 0.31}]
    assert e["stock"] == 4321
    assert _search_calls(calls)[0]["data"]["Keywords"] == "lm358dr"


def test_digikey_no_exact_match(monkeypatch):
    _dk(monkeypatch)
    out = view_parts.digikey_prices(["LM358"])
    assert out["LM358"]["ladder"] is None and out["LM358"]["reason"]


def test_digikey_currency_header_matches_reported(monkeypatch):
    monkeypatch.setenv("DIGIKEY_CURRENCY", "EUR")
    calls = _dk(monkeypatch)
    e = view_parts.digikey_prices(["LM358DR"])["LM358DR"]
    assert _search_calls(calls)[0]["headers"]["X-DIGIKEY-Locale-Currency"] == "EUR"
    assert e["currency"] == "EUR"


def test_digikey_default_currency_usd_with_note(monkeypatch):
    calls = _dk(monkeypatch)
    e = view_parts.digikey_prices(["LM358DR"])["LM358DR"]
    assert _search_calls(calls)[0]["headers"]["X-DIGIKEY-Locale-Currency"] == "USD"
    assert e["currency"] == "USD" and "DIGIKEY_CURRENCY" in e["note"]
    miss = view_parts.digikey_prices(["NOPE"])["NOPE"]
    assert "DIGIKEY_CURRENCY" in miss["reason"]


def test_search_digikey_still_defaults_to_eur(monkeypatch):
    calls = _dk(monkeypatch)
    view_parts.search_digikey("LM358")
    assert _search_calls(calls)[0]["headers"]["X-DIGIKEY-Locale-Currency"] == "EUR"


@pytest.mark.parametrize("missing", ["DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET"])
def test_digikey_missing_credentials(monkeypatch, missing):
    calls = _dk(monkeypatch)
    monkeypatch.delenv(missing)
    out = view_parts.digikey_prices(["A", "B"])
    assert not calls
    assert all(v["ladder"] is None and missing in v["reason"] for v in out.values())


def test_digikey_network_error(monkeypatch):
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "cid")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "sec")

    def boom(u, d):
        raise view_parts.PartsError(502, "down")
    _net(monkeypatch, boom)
    out = view_parts.digikey_prices(["A"])
    assert out["A"]["ladder"] is None and "down" in out["A"]["reason"]

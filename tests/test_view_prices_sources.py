"""Per-source MPN prices in prices.json (LCSC, DigiKey, Mouser); every lookup is replaced, no network."""

import datetime
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))

import view_api_v1 as api  # noqa: E402
import view_parts  # noqa: E402
import view_prices as vp  # noqa: E402

DAY = 86400
T0 = 1_800_000_000.0


@pytest.fixture
def net(monkeypatch):
    """LCSC detail, DigiKey and Mouser lookups replaced and counted."""
    calls = {"lcsc": [], "digikey": [], "mouser": []}
    vp._mouser_calls.clear()

    def lcsc(code):
        calls["lcsc"].append(code)
        return {"lcsc": code, "mpn": "FROM-LCSC", "stock": 500,
                "prices": [{"qty": 10, "usd_price": 0.2}, {"qty": 1, "usd_price": 0.3}]}

    def ladder(cur):
        return {"ladder": [{"qty": 1, "price": 0.5}], "stock": 7, "currency": cur}

    def digikey(mpns):
        calls["digikey"].append(list(mpns))
        return {m: ladder("USD") for m in mpns}

    def mouser(mpns):
        calls["mouser"].append(list(mpns))
        return {m: ladder("EUR") for m in mpns}
    monkeypatch.setattr(vp, "lookup", lcsc)
    monkeypatch.setattr(view_parts, "digikey_prices", digikey)
    monkeypatch.setattr(view_parts, "mouser_prices", mouser)
    return calls


def store(root):
    with open(os.path.join(root, ".netloom", "prices.json")) as fh:
        return json.load(fh)


def ask(root, lines, now=T0, **more):
    return vp.prices(str(root), dict({"lines": lines}, **more), now=now)


def test_a_line_with_mpn_and_code_answers_for_all_three_sources(tmp_path, net):
    out = ask(tmp_path, [{"mpn": "abc-1", "lcsc": "C7593"}])
    entry = out["mpns"]["ABC-1"]
    assert set(entry) == {"lcsc", "digikey", "mouser"}
    assert entry["lcsc"]["ladder"] == [{"qty": 1, "price": 0.3}, {"qty": 10, "price": 0.2}]
    assert entry["lcsc"]["stock"] == 500 and entry["lcsc"]["currency"] == "USD"
    assert entry["digikey"]["currency"] == "USD" and entry["mouser"]["currency"] == "EUR"
    for src in entry.values():
        assert datetime.datetime.fromisoformat(src["fetched"]).utcoffset() == datetime.timedelta(0)
    assert net["digikey"] == [["abc-1"]]


def test_the_line_mpn_wins_over_the_lcsc_detail_and_is_not_stored_as_mpn(tmp_path, net):
    out = ask(tmp_path, [{"mpn": "FROM-SYMBOL", "lcsc": "C7593"}])
    assert list(out["mpns"]) == ["FROM-SYMBOL"]
    assert "mpn" not in store(str(tmp_path))["catalog"].get("C7593", {})


def test_the_mpn_of_a_code_only_line_comes_from_the_detail_and_is_stored(tmp_path, net):
    out = ask(tmp_path, [{"lcsc": "C7593"}])
    assert list(out["mpns"]) == ["FROM-LCSC"] and out["lines"][0]["mpn"] == "FROM-LCSC"
    data = store(str(tmp_path))
    assert data["catalog"]["C7593"]["mpn"] == "FROM-LCSC"
    assert set(data["sources"]) == {"lcsc", "digikey", "mouser"}
    assert data["sources"]["mouser"]["FROM-LCSC"]["ladder"] == [{"qty": 1, "price": 0.5}]
    assert "none" not in out["mpns"]["FROM-LCSC"]["lcsc"]


def test_a_repeat_request_makes_no_lookup_at_all(tmp_path, net):
    first = ask(tmp_path, [{"lcsc": "C7593"}])
    for v in net.values():
        v.clear()
    again = ask(tmp_path, [{"lcsc": "C7593"}], now=T0 + 6 * DAY)
    assert net == {"lcsc": [], "digikey": [], "mouser": []}
    assert again["mpns"] == first["mpns"]


def test_after_seven_days_the_sources_are_asked_again(tmp_path, net):
    ask(tmp_path, [{"mpn": "X1"}])
    ask(tmp_path, [{"mpn": "X1"}], now=T0 + 8 * DAY)
    assert len(net["digikey"]) == 2 and len(net["mouser"]) == 2


def test_refresh_fetches_that_mpn_again_but_not_others(tmp_path, net):
    ask(tmp_path, [{"mpn": "X1"}, {"mpn": "X2"}])
    net["digikey"].clear()
    ask(tmp_path, [{"mpn": "X1"}, {"mpn": "X2"}], refresh=["x1"])
    assert net["digikey"] == [["X1"]]


def test_a_code_without_mpn_has_no_lcsc_entry_for_a_bare_mpn(tmp_path, net):
    out = ask(tmp_path, [{"mpn": "X1"}])
    assert out["mpns"]["X1"]["lcsc"]["none"] and net["lcsc"] == []
    assert "lcsc" not in store(str(tmp_path))["sources"]


def test_mouser_stops_after_30_calls_in_60_seconds_and_resumes_later(tmp_path, net):
    out = ask(tmp_path, [{"mpn": "P%d" % i} for i in range(300)])
    assert len(net["mouser"]) == 30 and all(len(b) <= 10 for b in net["mouser"])
    out = ask(tmp_path, [{"mpn": "Q%d" % i} for i in range(10)], now=T0 + 30)
    assert net["mouser"][30:] == []
    limited = out["mpns"]["Q0"]["mouser"]
    assert limited["none"] and "Rate-Limit" in limited["reason"]
    assert "Q0" not in store(str(tmp_path))["sources"]["mouser"]
    ask(tmp_path, [{"mpn": "Q%d" % i} for i in range(10)], now=T0 + 61)
    assert len(net["mouser"]) == 31


def test_a_failing_source_is_no_price_and_not_stored(tmp_path, net, monkeypatch):
    monkeypatch.setattr(view_parts, "digikey_prices",
                        lambda ms: {m: {"ladder": None, "stock": None, "currency": None,
                                        "reason": "DigiKey: DIGIKEY_CLIENT_ID missing"} for m in ms})
    monkeypatch.setattr(view_parts, "mouser_prices", lambda ms: 1 / 0)
    out = ask(tmp_path, [{"mpn": "X1"}])
    assert "DIGIKEY_CLIENT_ID" in out["mpns"]["X1"]["digikey"]["reason"]
    assert out["mpns"]["X1"]["mouser"]["none"]
    assert not os.path.exists(tmp_path / ".netloom")        # nothing succeeded, nothing stored


def test_codes_only_requests_keep_the_old_behaviour(tmp_path, net):
    root = str(tmp_path)
    os.makedirs(tmp_path / ".netloom")
    (tmp_path / ".netloom" / "prices.json").write_text(json.dumps(
        {"catalog": {"C7593": {"ladder": [{"qty": 1, "usd": 1.0}], "fetched": T0 - 10 * DAY,
                               "mpn": "KEEP"}}, "manual": {"k": 2.0}}))
    out = vp.prices(root, {"codes": ["C7593"]}, now=T0)
    assert "mpns" not in out and "lines" not in out
    assert net == {"lcsc": ["C7593"], "digikey": [], "mouser": []}
    data = store(root)
    assert set(data) == {"catalog", "manual"} and data["catalog"]["C7593"]["mpn"] == "KEEP"
    assert data["manual"] == {"k": 2.0}


def test_old_files_load_and_invalid_source_entries_and_mpn_are_dropped(tmp_path, net):
    root = str(tmp_path)
    os.makedirs(tmp_path / ".netloom")
    good = {"ladder": [{"qty": 1, "price": 1.0}], "stock": 1, "currency": "USD",
            "fetched": "2026-01-01T00:00:00+00:00"}
    (tmp_path / ".netloom" / "prices.json").write_text(json.dumps(
        {"catalog": {"C1": {"ladder": [], "fetched": 1, "mpn": 5}, "C2": {"mpn": "OK"}},
         "manual": {"k": 1.5},
         "sources": {"mouser": {"A": good, "B": {"ladder": "x"}, "C": 3}, "bogus": {"A": good},
                     "digikey": "nope"}}))
    loaded = vp.load(root)
    assert "mpn" not in loaded["catalog"]["C1"] and loaded["catalog"]["C2"]["mpn"] == "OK"
    assert loaded["sources"] == {"mouser": {"A": good}}
    (tmp_path / ".netloom" / "prices.json").write_text(json.dumps({"catalog": {"C1": {"ladder": [
        {"qty": 1, "usd": 1.0}], "fetched": 1}}, "manual": {"k": 1.5}}))
    ask(tmp_path, [{"mpn": "X1"}])
    data = store(root)
    assert data["manual"] == {"k": 1.5} and data["catalog"]["C1"]["ladder"] == [{"qty": 1, "usd": 1.0}]


@pytest.mark.parametrize("lines", ["x", {"mpn": "a"}, [{"mpn": "a"}] * 301, [{"mpn": "a" * 101}],
                                   [{"mpn": 5}], ["a"], [{"lcsc": 3}]])
def test_invalid_lines_are_refused(tmp_path, net, lines):
    with pytest.raises(api.ApiError) as exc:
        vp.post("/api/v1/prices", {"lines": lines}, str(tmp_path))
    assert exc.value.code == 400

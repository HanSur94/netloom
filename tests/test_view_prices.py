"""Part prices: LCSC ladders cached in .netloom/prices.json, manual prices (network mocked)."""

import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))

import view_api_v1 as api  # noqa: E402
import view_prices as vp  # noqa: E402

DAY = 86400


@pytest.fixture
def net(monkeypatch):
    """The detail lookup, answered from a table; records every call."""
    calls = []
    table = {"C7593": [(1, 0.25), (10, 0.2), (100, 0.15)], "C49678": [(100, 0.004), (20, 0.006)],
             "C100": []}

    def lookup(code):
        calls.append(code)
        if code == "C404":
            raise RuntimeError("GET failed: timed out")
        return {"lcsc": code, "prices": [{"qty": q, "usd_price": p} for q, p in table.get(code, [])]}
    monkeypatch.setattr(vp, "lookup", lookup)
    return calls, table


def store(root):
    with open(os.path.join(root, ".netloom", "prices.json")) as fh:
        return json.load(fh)


def ask(root, codes, **more):
    return vp.post("/api/v1/prices", dict({"codes": codes}, **more), root)


def refused(root, path, body):
    with pytest.raises(api.ApiError) as exc:
        vp.post(path, body, root)
    return exc.value


def test_a_ladder_comes_from_the_detail_lookup_with_its_fetch_time(tmp_path, net):
    out = vp.prices(str(tmp_path), {"codes": ["C7593", "C49678"]}, now=1000.0)
    assert out["prices"]["C7593"] == {"ladder": [{"qty": 1, "usd": 0.25}, {"qty": 10, "usd": 0.2},
                                                 {"qty": 100, "usd": 0.15}], "fetched": 1000.0}
    assert [r["qty"] for r in out["prices"]["C49678"]["ladder"]] == [20, 100]     # sorted
    assert net[0] == ["C7593", "C49678"] and out["manual"] == {} and out["cache_days"] == 7


def test_the_store_is_created_and_holds_ladder_and_time_per_code(tmp_path, net):
    assert not os.path.exists(tmp_path / ".netloom")
    vp.prices(str(tmp_path), {"codes": ["C7593"]}, now=1000.0)
    data = store(str(tmp_path))
    assert data["catalog"]["C7593"]["fetched"] == 1000.0
    assert data["catalog"]["C7593"]["ladder"][0] == {"qty": 1, "usd": 0.25}
    assert sorted(os.listdir(tmp_path / ".netloom")) == ["prices.json"]     # no temp file left


def test_inside_the_cache_window_nothing_is_fetched_and_after_it_everything_is(tmp_path, net):
    root = str(tmp_path)
    vp.prices(root, {"codes": ["C7593"]}, now=1000.0)
    again = vp.prices(root, {"codes": ["C7593"]}, now=1000.0 + 7 * DAY - 1)
    assert net[0] == ["C7593"] and again["prices"]["C7593"]["fetched"] == 1000.0
    net[1]["C7593"] = [(1, 0.3)]
    late = vp.prices(root, {"codes": ["C7593"]}, now=1000.0 + 7 * DAY + 1)
    assert net[0] == ["C7593", "C7593"]
    assert late["prices"]["C7593"] == {"ladder": [{"qty": 1, "usd": 0.3}], "fetched": 1000.0 + 7 * DAY + 1}


def test_refresh_refetches_that_code_only(tmp_path, net):
    root = str(tmp_path)
    vp.prices(root, {"codes": ["C7593", "C49678"]}, now=1000.0)
    net[1]["C7593"] = [(1, 0.5)]
    out = vp.prices(root, {"codes": ["C7593", "C49678"], "refresh": ["C7593"]}, now=2000.0)
    assert net[0] == ["C7593", "C49678", "C7593"]
    assert out["prices"]["C7593"] == {"ladder": [{"qty": 1, "usd": 0.5}], "fetched": 2000.0}
    assert out["prices"]["C49678"]["fetched"] == 1000.0


def test_a_failed_or_empty_lookup_is_no_price_and_is_not_cached(tmp_path, net):
    root = str(tmp_path)
    out = vp.prices(root, {"codes": ["C404", "C100", "C7593"]}, now=1000.0)
    assert out["ok"] and out["prices"]["C404"]["none"] and "timed out" in out["prices"]["C404"]["reason"]
    assert out["prices"]["C100"] == {"none": True, "reason": "LCSC lists no price for this part"}
    assert "ladder" in out["prices"]["C7593"]
    assert sorted(store(root)["catalog"]) == ["C7593"]
    vp.prices(root, {"codes": ["C404"]}, now=1001.0)
    assert net[0].count("C404") == 2               # asked again: the failure was not remembered


def test_a_failed_refresh_keeps_nothing_but_does_not_lose_the_request(tmp_path, net, monkeypatch):
    root = str(tmp_path)
    vp.prices(root, {"codes": ["C7593"]}, now=1000.0)
    monkeypatch.setattr(vp, "lookup", lambda code: (_ for _ in ()).throw(OSError("offline")))
    out = vp.prices(root, {"codes": ["C7593"], "refresh": ["C7593"]}, now=2000.0)
    assert out["prices"]["C7593"]["none"] and "offline" in out["prices"]["C7593"]["reason"]
    assert store(root)["catalog"]["C7593"]["fetched"] == 1000.0     # the old price is still there


@pytest.mark.parametrize("code", ["R1", "c7593", "C", "7593", "C75 93", "", "CABC"])
def test_text_that_is_no_lcsc_code_is_no_price_without_a_lookup(tmp_path, net, code):
    out = ask(str(tmp_path), [code])
    assert out["prices"][code] == {"none": True, "reason": "not an LCSC code"}
    assert net[0] == [] and not os.path.exists(tmp_path / ".netloom")


@pytest.mark.parametrize("body", [{}, {"codes": "C7593"}, {"codes": [5]}, {"codes": ["C1"] * 400},
                                  {"codes": [], "refresh": "C1"}])
def test_malformed_price_requests_are_400(tmp_path, net, body):
    assert refused(str(tmp_path), "/api/v1/prices", body).code == 400


def test_manual_prices_are_stored_cleared_and_survive_a_refresh(tmp_path, net):
    root = str(tmp_path)
    out = vp.post("/api/v1/prices/manual", {"key": "C7593", "price": 0.11}, root)
    assert out["manual"] == {"C7593": 0.11}
    vp.post("/api/v1/prices/manual", {"key": '["10k","R_0805"]', "price": 0}, root)
    got = vp.prices(root, {"codes": ["C7593"], "refresh": ["C7593"]}, now=1000.0)
    assert got["manual"] == {"C7593": 0.11, '["10k","R_0805"]': 0.0}
    assert got["prices"]["C7593"]["ladder"][0]["usd"] == 0.25
    assert store(root)["manual"]["C7593"] == 0.11
    cleared = vp.post("/api/v1/prices/manual", {"key": "C7593", "price": None}, root)
    assert cleared["manual"] == {'["10k","R_0805"]': 0.0}
    assert vp.post("/api/v1/prices/manual", {"key": "never-set", "price": None}, root)["ok"]


@pytest.mark.parametrize("body", [{"key": "C1", "price": -1}, {"key": "C1", "price": "1.5"},
                                  {"key": "C1", "price": True}, {"key": "", "price": 1},
                                  {"key": 5, "price": 1}, {"price": 1}, {"key": "C1", "price": float("nan")},
                                  {"key": "C1", "price": 1e9}, {"key": "a\nb", "price": 1}])
def test_a_bad_manual_price_is_refused_and_leaves_the_file_unchanged(tmp_path, body):
    root = str(tmp_path)
    vp.post("/api/v1/prices/manual", {"key": "C2", "price": 2}, root)
    before = open(os.path.join(root, ".netloom", "prices.json")).read()
    assert refused(root, "/api/v1/prices/manual", body).code == 400
    assert open(os.path.join(root, ".netloom", "prices.json")).read() == before


@pytest.mark.parametrize("text", ["", "{ not json", "[1, 2]", '{"catalog": 5, "manual": "x"}'])
def test_a_missing_empty_or_corrupt_store_is_an_empty_store(tmp_path, net, text):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, ".netloom"))
    open(os.path.join(root, ".netloom", "prices.json"), "w").write(text)
    out = vp.prices(root, {"codes": ["C7593"]}, now=1000.0)
    assert out["manual"] == {} and "ladder" in out["prices"]["C7593"]
    assert store(root)["catalog"]["C7593"]["fetched"] == 1000.0


def test_unknown_endpoint_is_404(tmp_path):
    assert refused(str(tmp_path), "/api/v1/prices/nope", {}).code == 404


# ---- applying an alternative: several symbols, one undo step -------------------- #

def test_set_fields_on_several_symbols_is_one_undo_step(tmp_path):
    import shutil
    import view_commands
    root = str(tmp_path)
    sample = os.path.join(HERE, "..", "samples", "rc_led")
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(sample, name), root)
    path = os.path.join(root, "rc_led.kicad_sch")

    def fields():
        doc = api.document(root, "sch", "rc_led.kicad_sch")
        return {s["ref"]: (s["uuid"], s["value"], next(f["text"] for f in s["fields"]
                                                       if f["name"] == "Footprint"))
                for s in doc["symbols"] if not s["power"]}
    before = fields()
    ids = [before["R1"][0], before["C1"][0]]
    view_commands.apply("sch", path, root, [{"op": "set-fields", "uuids": ids,
                                             "fields": {"Value": "2k2", "Footprint": "Lib:Alt"}}])
    now = fields()
    assert now["R1"][1:] == ("2k2", "Lib:Alt") and now["C1"][1:] == ("2k2", "Lib:Alt")
    assert now["D1"] == before["D1"]
    view_commands.apply("sch", path, root, [{"op": "undo"}])
    assert fields() == before
    view_commands.apply("sch", path, root, [{"op": "redo"}])
    assert fields()["C1"][1:] == ("2k2", "Lib:Alt")
    with pytest.raises(view_commands.CommandError):
        view_commands.apply("sch", path, root, [{"op": "set-fields", "uuids": [ids[0], "nope"],
                                                 "fields": {"Value": "x"}}])

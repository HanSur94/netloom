"""Project-wide search (view_search) and the LCSC part preview data
(view_parts.detail_lcsc / part_svg) with the network mocked."""

import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_api_v1  # noqa: E402
import view_parts  # noqa: E402
import view_search  # noqa: E402


@pytest.fixture
def project(tmp_path_factory):
    d = str(tmp_path_factory.mktemp("search-"))
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), d)
    os.makedirs(os.path.join(d, "sub"))
    shutil.copy(os.path.join(ROOT, "samples", "broken", "erc_fail.kicad_sch"), os.path.join(d, "sub"))
    return d


def find(project, q, current=""):
    return view_search.search(project, q, view_api_v1, current)["results"]


def test_refs_rank_exact_first_and_open_file_first(project):
    hits = find(project, "R1", current="rc_led.kicad_pcb")
    assert hits[0]["label"] == "R1" and hits[0]["file"] == "rc_led.kicad_pcb"   # open file wins a tie
    assert {(h["kind"], h["file"]) for h in hits if h["label"] == "R1"} >= {
        ("symbol", "rc_led.kicad_sch"), ("footprint", "rc_led.kicad_pcb")}
    sym = next(h for h in hits if h["kind"] == "symbol" and h["file"] == "rc_led.kicad_sch")
    assert sym["uuid"] and sym["detail"].startswith("1k")


def test_values_fields_nets_and_word_matching(project):
    assert any(h["kind"] == "symbol" and h["label"] == "C1" for h in find(project, "100n"))
    nets = [h for h in find(project, "led a") if h["kind"] == "net"]
    assert nets and all(h["label"] == "LED_A" for h in nets)
    assert [h["kind"] for h in find(project, "gnd")][:1] == ["net"]
    fp = [h for h in find(project, "0805") if h["kind"] == "footprint"]
    assert {h["label"] for h in fp} >= {"C1", "R1", "D1"}                   # footprint library match
    assert find(project, "zzz-nothing") == [] and find(project, "   ") == []
    # power symbols are not parts (their net is the hit)
    assert not any(h["kind"] == "symbol" and h["label"].startswith("#") for h in find(project, "pwr"))


LCSC = {"result": {
    "productModel": "NE555DR", "brandNameEn": "TI", "productNameEn": "Precision Timers",
    "productDescEn": "SOIC-8 timer", "catalogName": "Timers", "encapStandard": "SOIC-8",
    "productImages": ["//assets.lcsc.com/a.jpg", "http://assets.lcsc.com/b.jpg"],
    "edaSvgInfo": {"schSvg": "//image.easyeda.com/component_svgs/prod/s.svg", "pcbSvg": "//image.easyeda.com/component_svgs/prod/p.svg"},
    "pdfUrl": "https://datasheet.lcsc.com/x.pdf", "stockNumber": 1200, "isEnvironment": True, "minBuyNumber": 5,
    "productPriceList": [{"ladder": 5, "usdPrice": 0.109}, {"ladder": 50, "usdPrice": 0.0848}],
    "paramVOList": [{"paramNameEn": "Supply Current", "paramValueEn": "2mA"}, {"paramNameEn": "", "paramValueEn": "x"}],
}}


def test_lcsc_detail_maps_everything_the_preview_shows(monkeypatch, tmp_path):
    monkeypatch.setattr(view_parts, "DETAIL_CACHE", str(tmp_path))
    monkeypatch.setattr(view_parts, "_http_json", lambda url, *a, **k: LCSC)
    monkeypatch.setattr(view_parts, "search_jlcpcb", lambda q, limit=30: {"results": [
        {"lcsc": "C7593", "library_type": "expand", "preferred": True, "stock": 99, "prices": [{"qty": 1, "usd": 0.1}],
         "attributes": [], "datasheet": ""}]})
    d = view_parts.detail_lcsc("C7593")
    assert d["mpn"] == "NE555DR" and d["images"] == ["https://assets.lcsc.com/a.jpg", "https://assets.lcsc.com/b.jpg"]
    assert d["symbol_svg"].startswith("https://image.easyeda.com/")
    assert d["prices"] == [{"qty": 5, "usd": 0.109}, {"qty": 50, "usd": 0.0848}]
    assert d["attributes"] == [{"name": "Supply Current", "value": "2mA"}]
    assert d["library_type"] == "expand" and d["jlc_stock"] == 99 and d["rohs"] is True
    # cached: no network the second time
    monkeypatch.setattr(view_parts, "_http_json", lambda *a, **k: pytest.fail("not cached"))
    assert view_parts.detail_lcsc("C7593")["mpn"] == "NE555DR"
    for bad in ("7593", "C7593; rm", "../C1"):
        with pytest.raises(view_parts.PartsError):
            view_parts.detail_lcsc(bad)


def test_part_svg_only_serves_easyeda_svgs(monkeypatch, tmp_path):
    monkeypatch.setattr(view_parts, "DETAIL_CACHE", str(tmp_path))
    detail = {"symbol_svg": "https://image.easyeda.com/s.svg", "footprint_svg": "https://evil.example/p.svg"}
    monkeypatch.setattr(view_parts, "detail_lcsc", lambda code: detail)
    bodies = {"https://image.easyeda.com/s.svg": b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'}

    class Resp:
        def __init__(self, url):
            self.data = bodies.get(url, b"<html>nope</html>")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=-1):
            return self.data

    monkeypatch.setattr(view_parts.urllib.request, "urlopen", lambda req, timeout=0: Resp(req.full_url))
    assert view_parts.part_svg("C7593", "symbol").startswith(b"<svg")
    with pytest.raises(view_parts.PartsError):
        view_parts.part_svg("C7593", "footprint")            # not image.easyeda.com
    with pytest.raises(view_parts.PartsError):
        view_parts.part_svg("C7593", "script")
    bodies["https://image.easyeda.com/s.svg"] = b"<html>not an svg</html>"
    os.remove(os.path.join(str(tmp_path), "C7593.symbol.svg"))
    with pytest.raises(view_parts.PartsError):
        view_parts.part_svg("C7593", "symbol")


# ---- part filters on the endpoints and in the agent tool ------------------- #

CATALOGUE = [
    {"source": "jlcpcb", "lcsc": "C1", "mpn": "AP2112K-3.3", "manufacturer": "Diodes",
     "package": "SOT-23-5", "library_type": "expand", "stock": 5200, "price": 0.11},
    {"source": "jlcpcb", "lcsc": "C2", "mpn": "AMS1117-3.3", "manufacturer": "AMS",
     "package": "SOT-223", "library_type": "base", "stock": 0, "price": 0.09},
    {"source": "jlcpcb", "lcsc": "C3", "mpn": "XC6206P332MR", "manufacturer": "Torex",
     "package": "SOT-23", "library_type": "base", "stock": 900, "price": 0.05},
]


@pytest.fixture
def catalogue(monkeypatch):
    asked = []

    def jlc(q, limit=30, basic=False):
        asked.append(limit)
        return {"total": len(CATALOGUE), "results": [dict(r) for r in CATALOGUE]}
    monkeypatch.setattr(view_parts, "search_jlcpcb", jlc)
    return asked


def _search(**qs):
    return view_parts.get("/api/v1/parts/search",
                          {k: [str(v)] for k, v in dict(qs, q="ldo 3.3").items()}, "/tmp")


def test_parts_search_takes_the_four_filters(catalogue):
    plain = _search()
    assert [r["lcsc"] for r in plain["results"]] == ["C1", "C2", "C3"] and plain["filters"] == {}
    assert catalogue == [30]
    out = _search(min_stock=1)
    assert [r["lcsc"] for r in out["results"]] == ["C1", "C3"] and out["total"] == 2
    assert out["filters"] == {"min_stock": 1} and catalogue[-1] == 100
    assert [r["lcsc"] for r in _search(basic_only="true")["results"]] == ["C2", "C3"]
    assert [r["lcsc"] for r in _search(package="sot-23", manufacturer="torex")["results"]] == ["C3"]
    assert _search(min_stock=1, basic_only=1, package="SOT-223")["results"] == []


def test_a_bad_filter_is_a_400_that_names_it(catalogue):
    for qs, word in (({"min_stock": "lots"}, "min_stock"), ({"basic_only": "maybe"}, "basic_only"),
                     ({"package": "x" * 70}, "package")):
        with pytest.raises(view_parts.PartsError) as err:
            _search(**qs)
        assert err.value.code == 400 and word in str(err.value)
    assert catalogue == []                                  # refused before any search


def test_the_old_parts_endpoint_passes_the_filters_as_single_argv_items():
    import netloom
    argv = netloom.build_parts_argv("ldo", filters={"min_stock": 5, "package": "--json x",
                                                    "manufacturer": "Torex", "basic_only": True})
    assert argv[-4:] == ["--min-stock=5", "--package=--json x", "--manufacturer=Torex",
                         "--basic-only"]
    assert netloom.build_parts_argv("ldo")[-2:] == ["--limit", "20"]


def test_the_agent_tool_filters_and_reports_stock_package_and_basic(catalogue, tmp_path):
    import agent_core
    out = agent_core.execute_tool(str(tmp_path), "design.search-parts", {
        "query": "LDO 3.3 V 500 mA", "source": "jlcpcb", "min_stock": 1})
    assert out["ok"] and out["filters"] == {"min_stock": 1}
    assert [r["lcsc"] for r in out["results"]] == ["C1", "C3"]
    assert all(r["stock"] > 0 for r in out["results"])
    assert out["results"][1] == {"mpn": "XC6206P332MR", "manufacturer": "Torex",
                                 "package": "SOT-23", "price": 0.05, "stock": 900,
                                 "lcsc": "C3", "source": "jlcpcb", "basic": True}
    none = agent_core.execute_tool(str(tmp_path), "design.search-parts", {
        "query": "ldo", "source": "jlcpcb", "min_stock": 1, "package": "QFN"})
    assert none["ok"] and none["results"] == [] and "loosen" in none["note"]
    for bad, word in (({"min_stock": -1}, "min_stock"), ({"basic_only": "yes please"}, "basic_only")):
        res = agent_core.execute_tool(str(tmp_path), "design.search-parts",
                                      dict(bad, query="ldo", source="jlcpcb"))
        assert res["ok"] is False and word in res["error"]
    kicad = agent_core.execute_tool(str(tmp_path), "design.search-parts",
                                    {"query": "ldo", "min_stock": 1})
    assert kicad["ok"] is False and "jlcpcb" in kicad["error"]


def test_the_prompt_tells_the_agent_how_to_choose_a_part(tmp_path):
    import agent_core
    text = agent_core.system_prompt(str(tmp_path))
    assert "min_stock" in text and "basic part" in text and "alternatives" in text
    tool = {t["function"]["name"]: t["function"] for t in agent_core.tool_schemas()}["design.search-parts"]
    assert {"min_stock", "package", "manufacturer", "basic_only"} <= set(tool["parameters"]["properties"])

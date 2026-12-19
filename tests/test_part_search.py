#!/usr/bin/env python3
"""assert checks for part_search.py (python3 tests/test_part_search.py)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import part_search as ps  # noqa: E402
import netloom as ev  # noqa: E402

# canned jlcsearch response (https://jlcsearch.tscircuit.com/api/search)
CANNED_SEARCH = {"components": [
    {"lcsc": 318884, "mfr": "TS-1187A-B-A-B", "package": "SMD-4P,5.1x5.1mm",
     "is_basic": False, "is_preferred": True, "description": "Tactile Switch SPST",
     "stock": 5580, "price": 0.0207},
    {"lcsc": 123, "mfr": "OLDCAP", "package": "0402", "is_basic": True,
     "is_preferred": False, "description": "old cap", "stock": 0, "price": 0.001},
    {"lcsc": 456, "mfr": "BIGSTOCK", "package": "0603", "is_basic": False,
     "is_preferred": False, "description": "big stock", "stock": 999, "price": 0.01},
]}

# canned wmsc.lcsc.com detail response
CANNED_DETAIL = {"code": 200, "result": {
    "productCode": "C318884", "productModel": "TS-1187A-B-A-B",
    "brandNameEn": "XKB Connection", "encapStandard": "SMD-4P,5.1x5.1mm",
    "productIntroEn": "Tactile Switch SPST 160gf 1.5mm", "stockNumber": 5580,
    "pdfUrl": "https://datasheet.lcsc.com/x.pdf",
    "productPriceList": [
        {"ladder": 20, "productPrice": "0.0207", "usdPrice": 0.0207},
        {"ladder": 200, "productPrice": "0.0161", "usdPrice": 0.0161},
    ],
}}


def raises(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError as exc:
        return str(exc)
    raise AssertionError("expected ValueError from %s%r" % (fn.__name__, args))


def main():
    # query builder
    assert ps.build_query_url("100nF 0402", 3) == (
        "https://jlcsearch.tscircuit.com/api/search?q=100nF+0402&limit=3&full=true")
    assert ps.build_query_url("C318884", 20, "easyeda") == \
        ps.build_query_url("C318884", 20, "lcsc")      # easyeda = lcsc alias
    assert "OAuth" in raises(ps.build_query_url, "x", 20, "digikey")
    assert raises(ps.build_query_url, "x", 20, "mouser")
    assert raises(ps.build_query_url, "")
    assert raises(ps.build_query_url, "   ")
    assert raises(ps.build_query_url, "x" * 81)        # trust boundary: <=80
    assert raises(ps.build_query_url, "x", 0)
    assert raises(ps.build_query_url, "x", 101)

    # LCSC code detection (C + 3-8 digits)
    assert ps.is_lcsc_code("C318884")
    assert ps.is_lcsc_code("C123") and ps.is_lcsc_code("C12345678")
    for bad in ("C123456789", "c318884", "318884", "C318884 ", "C3188A", ""):
        assert not ps.is_lcsc_code(bad), bad

    # search row normalization
    row = ps.normalize_row(CANNED_SEARCH["components"][0])
    assert row == {"lcsc": "C318884", "mpn": "TS-1187A-B-A-B", "manufacturer": "",
                   "desc": "Tactile Switch SPST", "package": "SMD-4P,5.1x5.1mm",
                   "basic": False, "price_1": 0.0207, "stock": 5580}
    row = ps.normalize_row({"lcsc": "C12345", "mfr": "X", "is_basic": True})
    assert row["lcsc"] == "C12345" and row["basic"] is True
    assert row["stock"] == 0 and row["price_1"] is None and row["desc"] == ""

    # detail normalization (enriched single-part view)
    d = ps.normalize_detail(CANNED_DETAIL["result"], "C318884")
    assert d["lcsc"] == "C318884" and d["mpn"] == "TS-1187A-B-A-B"
    assert d["manufacturer"] == "XKB Connection"
    assert d["package"] == "SMD-4P,5.1x5.1mm" and d["stock"] == 5580
    assert d["datasheet"] == "https://datasheet.lcsc.com/x.pdf"
    assert d["prices"] == [{"qty": 20, "usd_price": 0.0207},
                           {"qty": 200, "usd_price": 0.0161}]
    assert d["price_1"] == 0.0207
    d = ps.normalize_detail({}, "C1")
    assert d["mpn"] == "" and d["prices"] == [] and d["price_1"] is None

    # detail url
    assert ps.build_detail_url("C318884") == (
        "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode=C318884")
    assert raises(ps.build_detail_url, "bogus")

    # search pipeline with canned fetch: sorted stock>0 first, then stock desc
    urls = []

    def canned(url):
        urls.append(url)
        return CANNED_SEARCH

    rows = ps.search("100nF 0402", 3, fetch_fn=canned)
    assert urls == [ps.build_query_url("100nF 0402", 3)]
    assert [r["lcsc"] for r in rows] == ["C318884", "C456", "C123"]
    assert rows[-1]["stock"] == 0
    assert len(ps.search("100nF 0402", 2, fetch_fn=canned)) == 2

    # exact C-code query: exactly one extra request, row enriched
    urls = []

    def canned2(url):
        urls.append(url)
        return CANNED_DETAIL if "wmsc.lcsc.com" in url else CANNED_SEARCH

    rows = ps.search("C318884", fetch_fn=canned2)
    assert len(urls) == 2 and "wmsc.lcsc.com" in urls[1]
    hit = [r for r in rows if r["lcsc"] == "C318884"][0]
    assert hit["manufacturer"] == "XKB Connection"
    assert hit["datasheet"] == "https://datasheet.lcsc.com/x.pdf"
    assert hit["prices"][0] == {"qty": 20, "usd_price": 0.0207}
    assert hit["price_1"] == 0.0207
    assert "datasheet" not in [r for r in rows if r["lcsc"] == "C456"][0]

    # detail subcommand path
    d = ps.detail("C318884", fetch_fn=lambda url: CANNED_DETAIL)
    assert d["mpn"] == "TS-1187A-B-A-B" and d["manufacturer"] == "XKB Connection"
    assert d["price_1"] == 0.0207
    assert raises(ps.detail, "bogus", fetch_fn=lambda url: CANNED_DETAIL)

    # viewer /parts query validation (trust boundary: q -> subprocess argv)
    assert ev.build_parts_argv("") is None
    assert ev.build_parts_argv("   ") is None
    assert ev.build_parts_argv("x" * 81) is None        # <= 80 chars
    a = ev.build_parts_argv(" 100nF 0402 ")
    assert a[1].endswith("part_search.py") and a[2] == "100nF 0402"
    assert a[3:] == ["--json", "--limit", "20"]

    # viewer /part import ids (trust boundary: C + 3-8 digits only)
    b = ev.build_part_argv("C2040", "/tmp/x")
    assert b[1].endswith("part_fetch.py")
    assert b[2:] == ["--lcsc_id", "C2040", "--project", "/tmp/x", "--json"]
    for bad in ("C123456789", "c2040", "2040", "C12A", "", "rm -rf /",
                "C2040 --x", "C2040;ls"):
        assert ev.build_part_argv(bad, "/tmp/x") is None, bad

    # viewer /parts-detail ids (trust boundary: C + 3-8 digits only)
    c = ev.build_parts_detail_argv("C2040")
    assert c[1].endswith("part_search.py") and c[2:] == ["detail", "C2040", "--json"]
    for bad in ("C123456789", "c2040", "2040", "C12A", "", "C2040 --x", "C2040;ls"):
        assert ev.build_parts_detail_argv(bad) is None, bad

    # part_fetch metrics land in the activity row
    detail, metrics = ev.run_detail(
        {"part": {"symbols": ["A"], "footprints": ["B", "C"]}}, 0)
    assert detail == "imported 1 symbols, 2 footprints"
    assert metrics == {"symbols": 1, "footprints": 2}

    print("PASS")


if __name__ == "__main__":
    main()


# ---- filters: stock, package, manufacturer, basic -------------------------- #

import pytest  # noqa: E402

part_search = ps

ROWS = [
    {"lcsc": "C1", "mpn": "AP2112K-3.3", "manufacturer": "Diodes Inc", "package": "SOT-23-5",
     "basic": False, "stock": 5200},
    {"lcsc": "C2", "mpn": "AMS1117-3.3", "manufacturer": "Advanced Monolithic", "package": "SOT-223",
     "basic": True, "stock": 0},
    {"lcsc": "C3", "mpn": "XC6206", "manufacturer": "Torex", "package": "SOT-23", "basic": True,
     "stock": 90},
    {"lcsc": "C4", "mpn": "ME6211", "manufacturer": "Microne", "package": "SOT-23-5",
     "library_type": "base"},                           # no stock field: counts as 0
]


def _codes(**filters):
    return [r["lcsc"] for r in part_search.filter_rows(ROWS, **filters)]


def test_filters_narrow_the_rows_one_by_one_and_together():
    assert _codes() == ["C1", "C2", "C3", "C4"]
    assert _codes(min_stock=1) == ["C1", "C3"]
    assert _codes(min_stock=100) == ["C1"]
    assert _codes(package="sot-23") == ["C1", "C3", "C4"]
    assert _codes(manufacturer="DIODES") == ["C1"]
    assert _codes(basic_only=True) == ["C2", "C3", "C4"]
    assert _codes(basic_only=True, min_stock=1, package="SOT-23") == ["C3"]
    assert _codes(min_stock=0, package="", manufacturer=None, basic_only=False) == \
        ["C1", "C2", "C3", "C4"]


def test_clean_filters_accepts_text_forms_and_names_the_bad_filter():
    clean = part_search.clean_filters
    assert clean("25", " 0603 ", "Yageo", "true") == {
        "min_stock": 25, "package": "0603", "manufacturer": "Yageo", "basic_only": True}
    assert clean(5.0, None, None, "0") == {"min_stock": 5}
    assert clean() == {} and clean("0", "", "", "false") == {}
    for kwargs, word in (({"min_stock": "-1"}, "min_stock"), ({"min_stock": "many"}, "min_stock"),
                         ({"min_stock": True}, "min_stock"), ({"min_stock": 1.5}, "min_stock"),
                         ({"package": "x" * 65}, "package"), ({"manufacturer": 7}, "manufacturer"),
                         ({"basic_only": "maybe"}, "basic_only"), ({"basic_only": 3}, "basic_only")):
        with pytest.raises(ValueError, match=word):
            clean(**kwargs)


def test_a_filtered_search_asks_for_more_rows_and_filters_after_the_fetch():
    urls = []

    def fetch_fn(url):
        urls.append(url)
        return {"components": [
            {"lcsc": 100 + i, "mfr": "P%d" % i, "package": "0603" if i % 2 else "0805",
             "stock": i * 10, "is_basic": bool(i % 3 == 0), "price": 0.01}
            for i in range(30)]}
    rows = part_search.search("10k", limit=5, fetch_fn=fetch_fn, min_stock=1, package="0603")
    assert "limit=100" in urls[0]
    assert len(rows) == 5 and all(r["package"] == "0603" and r["stock"] > 0 for r in rows)
    assert rows == sorted(rows, key=lambda r: -r["stock"])
    part_search.search("10k", limit=5, fetch_fn=fetch_fn)
    assert "limit=5" in urls[1]


def test_cli_takes_the_filter_flags(monkeypatch, capsys):
    seen = {}

    def fake(query, limit, vendor, **filters):
        seen.update(filters, query=query)
        return []
    monkeypatch.setattr(part_search, "search", fake)
    assert part_search.main(["ldo", "3.3", "--min-stock", "1", "--package", "SOT-23",
                             "--manufacturer", "Torex", "--basic-only", "--json"]) == 0
    assert seen == {"query": "ldo 3.3", "min_stock": 1, "package": "SOT-23",
                    "manufacturer": "Torex", "basic_only": True}
    assert '"filters"' in capsys.readouterr().out

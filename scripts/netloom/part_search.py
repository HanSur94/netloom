#!/usr/bin/env python3
"""part_search - keyword search the LCSC parts catalog (jlcsearch API).

Usage:
  part_search.py QUERY [--limit N] [--vendor lcsc] [--json]
  part_search.py detail Cxxxxx [--json]

QUERY searches the jlcsearch community API (no key needed). An exact LCSC
code query (C + 3-8 digits) is enriched with one extra request to the LCSC
detail endpoint (manufacturer, datasheet url, price ladder).

--vendor: lcsc (default). easyeda is an alias of lcsc (same catalog).
  digikey is unavailable: needs DigiKey API OAuth credentials.

--json prints: {"query": ..., "vendor": "lcsc", "results": [{lcsc, mpn,
manufacturer, desc, package, basic, price_1, stock}, ...]} sorted with
in-stock parts first, then stock descending. The detail view adds
datasheet and prices (price ladder) keys.

Exit codes: 0 ok | 1 network/tool error | 2 usage | 4 missing dependency
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

SEARCH_URL = "https://jlcsearch.tscircuit.com/api/search"
DETAIL_URL = "https://wmsc.lcsc.com/ftps/wm/product/detail"
LCSC_CODE = re.compile(r"C\d{3,8}")
_last_call = [0.0]  # ponytail: module-global pacing; per-session ok for a CLI


def is_lcsc_code(s):
    return bool(LCSC_CODE.fullmatch(s or ""))


def build_query_url(query, limit=20, vendor="lcsc"):
    """jlcsearch search URL; raises ValueError on bad query/limit/vendor."""
    if vendor == "digikey":
        raise ValueError("vendor digikey is unavailable: needs DigiKey API "
                         "OAuth credentials")
    if vendor not in ("lcsc", "easyeda"):
        raise ValueError("unknown vendor %r (available: lcsc, easyeda)"
                         % vendor)
    q = (query or "").strip()
    if not q:
        raise ValueError("empty query")
    if len(q) > 80:
        raise ValueError("query too long (max 80 chars)")
    if not 1 <= int(limit) <= 100:
        raise ValueError("limit must be 1..100")
    return SEARCH_URL + "?" + urllib.parse.urlencode(
        {"q": q, "limit": int(limit), "full": "true"})


def build_detail_url(code):
    if not is_lcsc_code(code):
        raise ValueError("not an LCSC code (C + 3-8 digits): %s" % code)
    return DETAIL_URL + "?productCode=" + code


def normalize_row(comp):
    """jlcsearch component -> {lcsc, mpn, manufacturer, desc, package,
    basic, price_1, stock}."""
    lcsc = str(comp.get("lcsc") or "")
    if lcsc and not lcsc.startswith("C"):
        lcsc = "C" + lcsc
    return {
        "lcsc": lcsc,
        "mpn": comp.get("mfr") or "",
        "manufacturer": comp.get("vendor") or comp.get("brandNameEn")
                        or comp.get("manufacturer") or "",
        "desc": comp.get("description") or "",
        "package": comp.get("package") or "",
        "basic": bool(comp.get("is_basic")),
        "price_1": comp.get("price"),
        "stock": int(comp.get("stock") or 0),
    }


def normalize_detail(result, lcsc=""):
    """wmsc detail `result` -> enriched single-part view (adds datasheet,
    prices ladder; price_1 = first ladder rung)."""
    ladder = [{"qty": e.get("ladder"), "usd_price": e.get("usdPrice")}
              for e in (result.get("productPriceList") or [])]
    return {
        "lcsc": result.get("productCode") or lcsc,
        "mpn": result.get("productModel") or "",
        "manufacturer": result.get("brandNameEn") or "",
        "desc": result.get("productIntroEn") or "",
        "package": result.get("encapStandard") or "",
        "stock": int(result.get("stockNumber") or 0),
        "price_1": ladder[0]["usd_price"] if ladder else None,
        "prices": ladder,
        "datasheet": result.get("pdfUrl") or "",
    }


def fetch(url, timeout=20):
    """GET url -> parsed JSON. 0.5 s polite gap between calls, one retry."""
    err = None
    for _ in (0, 1):
        gap = 0.5 - (time.time() - _last_call[0])
        if gap > 0:
            time.sleep(gap)
        _last_call[0] = time.time()
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "netloom/part_search"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:  # URLError/timeout/bad JSON -> retry once
            err = exc
    raise RuntimeError("GET %s failed: %s" % (url, err))


FILTERS = ("min_stock", "package", "manufacturer", "basic_only", "category")
FILTER_FETCH = 100          # rows asked upstream when a filter narrows them
FILTER_TEXT_MAX = 64


def clean_filters(min_stock=None, package=None, manufacturer=None, basic_only=None,
                  category=None):
    """the five filters, validated -> {name: value} of the ones that are set.

    min_stock: whole number >= 0 (a number or digits); package / manufacturer /
    category: text, matched case-insensitively as a substring; basic_only: a boolean
    (true/false, 1/0, yes/no as text). ValueError names the bad filter.
    """
    out = {}
    if isinstance(min_stock, float) and min_stock.is_integer():
        min_stock = int(min_stock)          # a JSON number from a model
    if min_stock not in (None, ""):
        if isinstance(min_stock, bool) or not re.fullmatch(r"\d{1,9}", str(min_stock).strip()):
            raise ValueError("min_stock must be a whole number >= 0")
        if int(min_stock) > 0:
            out["min_stock"] = int(min_stock)
    for name, value in (("package", package), ("manufacturer", manufacturer),
                         ("category", category)):
        if value in (None, ""):
            continue
        if not isinstance(value, str) or len(value.strip()) > FILTER_TEXT_MAX:
            raise ValueError("%s must be text of at most %d characters"
                             % (name, FILTER_TEXT_MAX))
        if value.strip():
            out[name] = value.strip()
    if basic_only not in (None, "", False):
        if isinstance(basic_only, str):
            word = basic_only.strip().lower()
            if word not in ("1", "0", "true", "false", "yes", "no"):
                raise ValueError("basic_only must be true or false")
            basic_only = word in ("1", "true", "yes")
        elif not isinstance(basic_only, bool):
            raise ValueError("basic_only must be true or false")
        if basic_only:
            out["basic_only"] = True
    return out


def is_basic(row):
    """JLCPCB basic part: this script's `basic` flag or JLCPCB's library type."""
    return bool(row.get("basic")) or row.get("library_type") == "base"


def filter_rows(rows, min_stock=None, package=None, manufacturer=None, basic_only=None,
                category=None):
    """the rows that pass every set filter (a missing stock counts as 0)."""
    want = clean_filters(min_stock, package, manufacturer, basic_only, category)

    def has(row, field):
        return want[field].lower() in str(row.get(field) or "").lower()

    return [r for r in rows
            if int(r.get("stock") or 0) >= want.get("min_stock", 0)
            and ("package" not in want or has(r, "package"))
            and ("manufacturer" not in want or has(r, "manufacturer"))
            and ("category" not in want or has(r, "category"))
            and ("basic_only" not in want or is_basic(r))]


def search(query, limit=20, vendor="lcsc", fetch_fn=fetch, **filters):
    """Search rows sorted stock>0 first, then stock desc. An exact C-code
    query costs at most one extra request (detail enrichment). The filters
    (FILTERS) are applied here, after the fetch: the catalogue does not take
    them, so a filtered search asks it for more rows."""
    want = clean_filters(**filters)
    data = fetch_fn(build_query_url(query, max(limit, FILTER_FETCH) if want else limit,
                                    vendor))
    rows = [normalize_row(c) for c in (data.get("components") or [])]
    q = (query or "").strip()
    if is_lcsc_code(q):
        det = normalize_detail(
            (fetch_fn(build_detail_url(q)) or {}).get("result") or {}, q)
        for r in rows:
            if r["lcsc"] == q:
                r["manufacturer"] = det["manufacturer"] or r["manufacturer"]
                r["price_1"] = det["price_1"] if det["price_1"] is not None \
                    else r["price_1"]
                r["datasheet"] = det["datasheet"]
                r["prices"] = det["prices"]
    rows.sort(key=lambda r: (r["stock"] <= 0, -r["stock"]))
    return filter_rows(rows, **want)[:limit]


def detail(code, fetch_fn=fetch):
    """Enriched single-part view straight from the LCSC detail endpoint."""
    return normalize_detail(
        (fetch_fn(build_detail_url(code)) or {}).get("result") or {}, code)


def format_row(r):
    return "%s  %s  %s  %s  $%s  stock=%s%s" % (
        r["lcsc"], r["mpn"] or "-", r["manufacturer"] or "-",
        r["package"] or "-", r["price_1"] if r["price_1"] is not None else "-",
        r["stock"], "  [basic]" if r["basic"] else "")


def format_detail(d):
    lines = ["%s  %s  %s" % (d["lcsc"], d["mpn"] or "-", d["manufacturer"] or "-"),
             "%s  stock=%s  $%s" % (d["package"] or "-", d["stock"],
                                    d["price_1"] if d["price_1"] is not None else "-"),
             d["desc"]]
    if d["prices"]:
        lines.append("prices: " + ", ".join(
            "%s+ $%s" % (p["qty"], p["usd_price"]) for p in d["prices"]))
    if d["datasheet"]:
        lines.append("datasheet: " + d["datasheet"])
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("terms", nargs="+",
                    help="search query terms, or: detail Cxxxxx")
    ap.add_argument("--limit", type=int, default=20,
                    help="max results, 1..100 (default 20)")
    ap.add_argument("--vendor", default="lcsc",
                    help="parts catalog: lcsc (default; easyeda is an alias "
                         "of lcsc - same catalog). digikey is unavailable: "
                         "needs DigiKey API OAuth credentials. detail is "
                         "always LCSC.")
    ap.add_argument("--min-stock", default=None,
                    help="only parts with at least this many in stock")
    ap.add_argument("--package", default=None,
                    help="only parts whose package contains this text (0603)")
    ap.add_argument("--manufacturer", default=None,
                    help="only parts whose manufacturer contains this text")
    ap.add_argument("--basic-only", action="store_true",
                    help="only JLCPCB basic parts")
    ap.add_argument("--json", action="store_true", help="print JSON on stdout")
    a = ap.parse_args(argv)
    common.set_json(a.json)
    try:
        if a.terms[0] == "detail":
            if len(a.terms) != 2 or not is_lcsc_code(a.terms[1]):
                common.error("usage", "usage: part_search.py detail Cxxxxx "
                                      "[--json]")
            view = detail(a.terms[1])
            common.emit(view, a.json, format_detail(view))
            return common.EXIT_OK
        query = " ".join(a.terms).strip()
        want = clean_filters(a.min_stock, a.package, a.manufacturer, a.basic_only)
        rows = search(query, a.limit, a.vendor, **want)
        payload = {"query": query, "vendor": "lcsc", "results": rows}
        if want:
            payload["filters"] = want
        text = "\n".join(format_row(r) for r in rows) \
            or "no results for %s" % query
        common.emit(payload, a.json, text)
        return common.EXIT_OK
    except ValueError as exc:
        common.error("usage", str(exc))
    except RuntimeError as exc:
        common.error("tool_error", str(exc))


if __name__ == "__main__":
    sys.exit(main())

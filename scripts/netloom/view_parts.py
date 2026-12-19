"""Component search + import for /api/v1/parts/* (v6 parts drawer).

Sources
  jlcpcb   JLCPCB's parts catalogue (= LCSC codes; EasyEDA holds the CAD
           data for every LCSC part). No key needed. Falls back to the
           jlcsearch mirror (part_search.py) when JLCPCB is unreachable.
  digikey  DigiKey Product Information API v4 (OAuth2 client credentials in
           DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET). Results are for
           sourcing; CAD comes from LCSC (search the MPN there to import).
  mouser   Mouser Search API (key in MOUSER_API_KEY or saved in Settings).
           Results are for sourcing, like DigiKey.
  kicad    the installed KiCad symbol libraries + the project's own.

Import: an LCSC code goes through part_fetch.py (easyeda2kicad) into
<project>/local-parts and the project lib tables; the answer names the
`parts:<symbol>` lib_id the client then places with a place-symbol command.
"""

import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))
for _p in (HERE, os.path.dirname(os.path.dirname(HERE))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import part_search  # noqa: E402
import settings_store  # noqa: E402
import part_fetch  # noqa: E402
from netloomcore import footprints, library  # noqa: E402

JLCPCB_URL = ("https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/"
              "smtGood/selectSmtComponentList")
DIGIKEY_TOKEN_URL = "https://api.digikey.com/v1/oauth2/token"
DIGIKEY_SEARCH_URL = "https://api.digikey.com/products/v4/search/keyword"
MOUSER_SEARCH_URL = "https://api.mouser.com/api/v1/search/keyword"
MOUSER_PARTNUMBER_URL = "https://api.mouser.com/api/v1/search/partnumber"
MOUSER_PART_BATCH = 10      # Mouser accepts at most 10 part numbers per request
LCSC_CODE = re.compile(r"C\d{3,9}")
LCSC_DETAIL_URL = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode=%s"
DETAIL_CACHE = os.path.join(os.path.expanduser("~"), ".netloom", "parts")
DETAIL_TTL = 24 * 3600
TIMEOUT = 20

_TOKEN = {"value": None, "exp": 0.0}
_TOKEN_LOCK = threading.Lock()


class PartsError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _query(qs):
    q = ((qs.get("q") or [""])[0] or "").strip()
    if not q:
        raise PartsError(400, "empty query")
    if len(q) > 80:
        raise PartsError(400, "query too long")
    return q


def _http_json(url, data=None, headers=None, form=False):
    body = None
    hdrs = {"User-Agent": "netloom/v6", "Accept": "application/json"}
    hdrs.update(headers or {})
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise PartsError(502, "%s answered %d: %s" % (urllib.parse.urlparse(url).netloc,
                                                      exc.code, detail))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise PartsError(502, "%s unreachable: %s" % (urllib.parse.urlparse(url).netloc, exc))


# ---- JLCPCB / LCSC -------------------------------------------------------- #

def _jlc_row(it):
    prices = [{"qty": p.get("startNumber"), "usd": p.get("productPrice")}
              for p in it.get("componentPrices") or []]
    return {
        "source": "jlcpcb",
        "lcsc": it.get("componentCode") or "",
        "mpn": it.get("componentModelEn") or "",
        "manufacturer": it.get("componentBrandEn") or "",
        "desc": it.get("describe") or "",
        "package": it.get("componentSpecificationEn") or "",
        "category": it.get("firstSortName") or it.get("componentTypeEn") or "",
        "library_type": it.get("componentLibraryType") or "",     # base | expand
        "preferred": bool(it.get("preferredComponentFlag")),
        "stock": int(it.get("stockCount") or 0),
        "price": prices[0]["usd"] if prices else None,
        "prices": prices,
        "datasheet": it.get("dataManualUrl") or it.get("dataManualOfficialLink") or "",
        "url": it.get("lcscGoodsUrl") or "",
        "attributes": [{"name": a.get("attribute_name_en"), "value": a.get("attribute_value_name")}
                       for a in (it.get("attributes") or [])][:12],
        "importable": True,
    }


def search_jlcpcb(q, limit=30, basic=False):
    ask = {"keyword": q, "currentPage": 1, "pageSize": limit}
    if basic:                      # the catalogue narrows to basic parts itself: the
        ask["componentLibraryType"] = "base"   # first rows of a plain search hold few
    data = _http_json(JLCPCB_URL, ask)
    info = ((data or {}).get("data") or {}).get("componentPageInfo") or {}
    rows = [_jlc_row(it) for it in info.get("list") or []]
    return {"total": info.get("total", len(rows)), "results": rows}


def search_lcsc_mirror(q, limit=30):
    rows = part_search.search(q, limit=limit)
    for r in rows:
        r.update(source="lcsc", price=r.pop("price_1", None), importable=True,
                 library_type="base" if r.pop("basic", False) else "expand")
    return {"total": len(rows), "results": rows}


def _https(url):
    """Protocol-relative / http asset links -> https (images, EasyEDA svgs)."""
    url = str(url or "")
    if url.startswith("//"):
        return "https:" + url
    return "https://" + url[len("http://"):] if url.startswith("http://") else url


def detail_lcsc(code):
    """Everything the parts preview shows for one LCSC part: photos, the
    EasyEDA schematic symbol + footprint drawings, attributes, price breaks,
    stock, datasheet; JLCPCB's assembly class (Basic / Extended) merged in.
    Cached a day in ~/.netloom/parts."""
    if not isinstance(code, str) or not LCSC_CODE.fullmatch(code):
        raise PartsError(400, "lcsc must look like C7593")
    cache = os.path.join(DETAIL_CACHE, code + ".json")
    try:
        if time.time() - os.path.getmtime(cache) < DETAIL_TTL:
            with open(cache, encoding="utf-8") as fh:
                return json.load(fh)
    except (OSError, ValueError):
        pass
    data = _http_json(LCSC_DETAIL_URL % code)
    r = (data or {}).get("result") or {}
    if not r:
        raise PartsError(404, "LCSC has no part %s" % code)
    svg = r.get("edaSvgInfo") or {}
    out = {
        "ok": True, "lcsc": code, "source": "lcsc",
        "mpn": r.get("productModel") or "",
        "manufacturer": r.get("brandNameEn") or "",
        "title": r.get("productNameEn") or "",
        "desc": r.get("productDescEn") or r.get("productIntroEn") or "",
        "category": r.get("catalogName") or "",
        "package": r.get("encapStandard") or "",
        "images": [_https(u) for u in r.get("productImages") or [] if u][:6],
        "symbol_svg": _https(svg.get("schSvg")),         # source; the client loads
        "footprint_svg": _https(svg.get("pcbSvg")),      # them via /api/v1/parts/svg
        "datasheet": _https(r.get("pdfUrl")),
        "url": "https://www.lcsc.com/product-detail/%s.html" % code,
        "stock": int(r.get("stockNumber") or 0),
        "prices": [{"qty": p.get("ladder"), "usd": p.get("usdPrice") or p.get("productPrice")}
                   for p in r.get("productPriceList") or []][:10],
        "attributes": [{"name": a.get("paramNameEn"), "value": a.get("paramValueEn")}
                       for a in r.get("paramVOList") or [] if a.get("paramNameEn")][:40],
        "rohs": bool(r.get("isEnvironment")),
        "min_order": r.get("minBuyNumber"),
    }
    try:                                   # JLCPCB assembly view of the same part
        jlc = next((x for x in search_jlcpcb(code, limit=5)["results"] if x["lcsc"] == code), None)
    except PartsError:
        jlc = None
    if jlc:
        out.update(library_type=jlc["library_type"], preferred=jlc["preferred"],
                   jlc_stock=jlc["stock"], jlc_prices=jlc["prices"])
        if not out["attributes"]:
            out["attributes"] = jlc["attributes"]
        out["datasheet"] = out["datasheet"] or jlc["datasheet"]
    os.makedirs(DETAIL_CACHE, exist_ok=True)
    tmp = cache + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    os.replace(tmp, cache)
    return out


SVG_MAX = 2 * 1024 * 1024


def part_svg(code, kind):
    """EasyEDA's symbol / footprint drawing of an LCSC part. image.easyeda.com
    serves it as text/html (browsers will not show that as an image), so the
    viewer fetches it, checks it is an SVG and hands it out as one."""
    if kind not in ("symbol", "footprint"):
        raise PartsError(400, "kind: symbol or footprint")
    cache = os.path.join(DETAIL_CACHE, "%s.%s.svg" % (code, kind))
    try:
        if time.time() - os.path.getmtime(cache) < DETAIL_TTL:
            with open(cache, "rb") as fh:
                return fh.read()
    except OSError:
        pass
    url = detail_lcsc(code).get("symbol_svg" if kind == "symbol" else "footprint_svg")
    if not url or urllib.parse.urlparse(url).netloc != "image.easyeda.com":
        raise PartsError(404, "no %s drawing for %s" % (kind, code))
    req = urllib.request.Request(url, headers={"User-Agent": "netloom/v6"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = resp.read(SVG_MAX + 1)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise PartsError(502, "image.easyeda.com unreachable: %s" % exc)
    if len(data) > SVG_MAX or not data.lstrip()[:200].lower().startswith((b"<svg", b"<?xml")):
        raise PartsError(502, "EasyEDA did not return an SVG")
    os.makedirs(DETAIL_CACHE, exist_ok=True)
    with open(cache + ".tmp", "wb") as fh:
        fh.write(data)
    os.replace(cache + ".tmp", cache)
    return data


# ---- 3D body (.wrl) -------------------------------------------------------- #

EASYEDA_TIMEOUT = 120      # seconds one easyeda2kicad --3d run may take
WRL_MAX = 64 * 1024 * 1024
_NO_3D = re.compile(r"no 3d model|3d model[^\n]*(not (found|available)|missing)", re.I)
_MODEL_VAR = re.compile(r"^\$\{(?:KICAD\d*_3DMODEL_DIR|KISYS3DMOD)\}[/\\]?")


def _easyeda2kicad():
    for cand in (shutil.which("easyeda2kicad"),
                 os.path.join(os.path.dirname(os.path.realpath(sys.executable)), "easyeda2kicad")):
        if cand and os.path.isfile(cand):
            return cand
    return "easyeda2kicad"


def _read_wrl(path):
    with open(path, "rb") as fh:
        return fh.read(WRL_MAX)


def lcsc_model(code):
    """The .wrl body of an LCSC part: DETAIL_CACHE/<code>.wrl, fetched once with
    a time-limited easyeda2kicad --3d run."""
    if not isinstance(code, str) or not LCSC_CODE.fullmatch(code):
        raise PartsError(400, "lcsc must look like C7593")
    cache = os.path.join(DETAIL_CACHE, code + ".wrl")
    if os.path.isfile(cache):
        return _read_wrl(cache)
    import tempfile
    with tempfile.TemporaryDirectory(prefix="netloom-3d-") as tmp:
        cmd = [_easyeda2kicad(), "--3d", "--lcsc_id=" + code,
               "--output", os.path.join(tmp, "part"), "--overwrite"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=EASYEDA_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise PartsError(504, "easyeda2kicad took longer than %d s for %s" % (EASYEDA_TIMEOUT, code))
        except FileNotFoundError:
            raise PartsError(500, "easyeda2kicad is missing (pip install easyeda2kicad)")
        text = "%s\n%s" % (proc.stdout or "", proc.stderr or "")
        if proc.returncode != 0 and not _NO_3D.search(text):
            raise PartsError(502, "easyeda2kicad failed for %s: %s" % (code, (proc.stderr or proc.stdout or "").strip()[-300:]))
        found = sorted(os.path.join(r, f) for r, _d, files in os.walk(tmp) for f in files
                       if f.lower().endswith(".wrl"))
        if proc.returncode != 0 or not found:
            raise PartsError(404, "no 3D model for %s" % code)
        data = _read_wrl(found[0])
        os.makedirs(DETAIL_CACHE, exist_ok=True)
        with open(cache + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(cache + ".tmp", cache)
    return data


def footprint_model(lib_id, root):
    """The .wrl body of the 3D model a KiCad footprint names, read only from
    inside KiCad's 3D folder."""
    try:
        footprints.split(lib_id)
    except ValueError:
        raise PartsError(400, "fp must look like Library:Name")
    path = footprints.path_of(lib_id, root)
    if not path:
        raise PartsError(404, "unknown footprint %s" % lib_id)
    base = library.model_dir()
    if not base:
        raise PartsError(404, "KiCad 3D folder not found")
    base = os.path.realpath(base)
    with open(path, encoding="utf-8", errors="replace") as fh:
        models = re.findall(r'\(model\s+"((?:[^"\\]|\\.)*)"', fh.read())
    for raw in models:
        m = _MODEL_VAR.match(raw)
        if m:
            rel = raw[m.end():]
            full = os.path.join(base, rel)
        elif os.path.isabs(raw):
            rel, full = raw, raw
        else:
            continue                    # ${KIPRJMOD} / relative: outside the 3D folder
        if ".." in re.split(r"[/\\]", rel):
            raise PartsError(400, "3D model path leaves the KiCad 3D folder")
        stem, ext = os.path.splitext(full)
        if ext.lower() in (".step", ".stp"):
            full = stem + ".wrl"
        elif ext.lower() != ".wrl":
            continue
        real = os.path.realpath(full)
        if os.path.commonpath([real, base]) != base:
            if os.path.exists(real):
                raise PartsError(400, "3D model path leaves the KiCad 3D folder")
            continue
        if os.path.isfile(real):
            return _read_wrl(real)
    raise PartsError(404, "no 3D model for %s" % lib_id)


# ---- DigiKey -------------------------------------------------------------- #

def _digikey_token():
    cid = os.environ.get("DIGIKEY_CLIENT_ID")
    secret = os.environ.get("DIGIKEY_CLIENT_SECRET")
    if not cid or not secret:
        raise PartsError(501, "DigiKey search needs API credentials: set DIGIKEY_CLIENT_ID "
                              "and DIGIKEY_CLIENT_SECRET (developer.digikey.com, "
                              "Product Information v4) and restart the viewer")
    with _TOKEN_LOCK:
        if _TOKEN["value"] and time.time() < _TOKEN["exp"] - 60:
            return cid, _TOKEN["value"]
        data = _http_json(DIGIKEY_TOKEN_URL, {"client_id": cid, "client_secret": secret,
                                              "grant_type": "client_credentials"}, form=True)
        _TOKEN["value"] = data.get("access_token")
        _TOKEN["exp"] = time.time() + float(data.get("expires_in") or 600)
        return cid, _TOKEN["value"]


def _digikey_keyword(q, limit, currency):
    """One keyword search; `currency` is what the Locale-Currency header asks for."""
    cid, token = _digikey_token()
    return _http_json(DIGIKEY_SEARCH_URL, {"Keywords": q, "Limit": limit, "Offset": 0},
                      headers={"X-DIGIKEY-Client-Id": cid, "Authorization": "Bearer " + token,
                               "X-DIGIKEY-Locale-Site": os.environ.get("DIGIKEY_SITE", "DE"),
                               "X-DIGIKEY-Locale-Currency": currency,
                               "X-DIGIKEY-Locale-Language": "en"})


def search_digikey(q, limit=30):
    data = _digikey_keyword(q, limit, os.environ.get("DIGIKEY_CURRENCY", "EUR"))
    rows = []
    for p in data.get("Products") or []:
        variations = p.get("ProductVariations") or []
        rows.append({
            "source": "digikey",
            "digikey": (variations[0].get("DigiKeyProductNumber") if variations else "") or "",
            "mpn": p.get("ManufacturerProductNumber") or "",
            "manufacturer": (p.get("Manufacturer") or {}).get("Name", ""),
            "desc": (p.get("Description") or {}).get("ProductDescription", ""),
            "package": next((par.get("ValueText") for par in p.get("Parameters") or []
                             if "Package" in (par.get("ParameterText") or "")), ""),
            "category": (p.get("Category") or {}).get("Name", ""),
            "stock": int(p.get("QuantityAvailable") or 0),
            "price": p.get("UnitPrice"),
            "datasheet": p.get("DatasheetUrl") or "",
            "url": p.get("ProductUrl") or "",
            "image": _https(p.get("PhotoUrl")),
            "attributes": [{"name": par.get("ParameterText"), "value": par.get("ValueText")}
                           for par in p.get("Parameters") or [] if par.get("ParameterText")][:30],
            "importable": False,
        })
    return {"total": data.get("ProductsCount", len(rows)), "results": rows}


def _no_price(reason):
    return {"ladder": None, "stock": None, "currency": None, "reason": reason}


def _digikey_ladder(product):
    """Ladder from StandardPricing of the first variation that has one."""
    for var in product.get("ProductVariations") or []:
        ladder = []
        for b in var.get("StandardPricing") or []:
            try:
                ladder.append({"qty": int(b.get("BreakQuantity")),
                               "price": float(b.get("UnitPrice"))})
            except (TypeError, ValueError):
                continue
        if ladder:
            return sorted(ladder, key=lambda b: b["qty"])
    return []


def digikey_prices(mpns):
    """{mpn: {ladder, stock, currency} or {ladder: None, reason}} via the keyword
    search, exact (case-insensitive) MPN matches only. Never raises."""
    mpns = list(mpns)
    missing = [n for n in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET") if not os.environ.get(n)]
    if missing:
        return {m: _no_price("DigiKey: %s missing" % " and ".join(missing)) for m in mpns}
    currency = os.environ.get("DIGIKEY_CURRENCY")
    note = ""
    if not currency:
        currency, note = "USD", "DIGIKEY_CURRENCY not set, USD requested"
    out = {}
    for mpn in mpns:
        try:
            data = _digikey_keyword(mpn, 10, currency)
        except Exception as exc:
            out[mpn] = _no_price("DigiKey: %s" % exc)
            continue
        want = mpn.strip().lower()
        ladder, stock = [], 0
        for p in (data or {}).get("Products") or []:
            if str(p.get("ManufacturerProductNumber") or "").strip().lower() != want:
                continue
            ladder = _digikey_ladder(p)
            if ladder:
                stock = int(p.get("QuantityAvailable") or 0)
                break
        if ladder:
            out[mpn] = {"ladder": ladder, "stock": stock, "currency": currency}
            if note:
                out[mpn]["note"] = note
        else:
            out[mpn] = _no_price("DigiKey: no exact MPN match with a price"
                                 + (" (%s)" % note if note else ""))
    return out


# ---- Mouser --------------------------------------------------------------- #

def _mouser_price(text):
    """"$1,234.50" / "1.234,56 €" / "0,52 €" -> float; None when no number.
    The last separator is the decimal one when both kinds occur; a lone one is
    decimal if it occurs once, else it groups thousands."""
    s = re.sub(r"[^\d.,]", "", str(text or ""))
    if not re.search(r"\d", s):
        return None
    last = max(s.rfind("."), s.rfind(","))
    if last < 0 or (("." in s) != ("," in s) and s.count(s[last]) > 1):
        whole, frac = s, ""
    else:
        whole, frac = s[:last], s[last + 1:]
    return float("%s.%s" % (re.sub(r"\D", "", whole) or "0", re.sub(r"\D", "", frac) or "0"))


def _mouser_row(p):
    prices, currency = [], ""
    for b in p.get("PriceBreaks") or []:
        usd = _mouser_price(b.get("Price"))
        try:
            qty = int(b.get("Quantity"))
        except (TypeError, ValueError):
            continue
        if usd is None:
            continue
        prices.append({"qty": qty, "usd": usd})
        currency = currency or b.get("Currency") or ""
    stock = re.match(r"\s*([\d.,]+)", str(p.get("Availability") or ""))
    return {
        "source": "mouser",
        "mouser": p.get("MouserPartNumber") or "",
        "mpn": p.get("ManufacturerPartNumber") or "",
        "manufacturer": p.get("Manufacturer") or "",
        "desc": p.get("Description") or "",
        "category": p.get("Category") or "",
        "stock": int(re.sub(r"\D", "", stock.group(1)) or 0) if stock else 0,
        "price": prices[0]["usd"] if prices else None,
        "prices": prices,
        "currency": currency,
        "datasheet": p.get("DataSheetUrl") or "",
        "url": p.get("ProductDetailUrl") or "",
        "image": _https(p.get("ImagePath")),
        "importable": False,
    }


def search_mouser(q, limit=30):
    key, _source = settings_store.mouser_key()
    if not key:
        raise PartsError(501, "Mouser search needs an API key: set MOUSER_API_KEY or save "
                              "it under Settings (mouser.com/api-search)")
    url = MOUSER_SEARCH_URL + "?" + urllib.parse.urlencode({"apiKey": key})
    try:
        data = _http_json(url, {"SearchByKeywordRequest": {
            "keyword": q, "records": limit, "startingRecord": 0}})
        errors = (data or {}).get("Errors") or []
        if errors:
            raise PartsError(502, "api.mouser.com: %s" % (
                errors[0].get("Message") if isinstance(errors[0], dict) else errors[0]))
    except PartsError as exc:                # never let the key out in a message
        raise PartsError(exc.code, str(exc).replace(key, "…")) from None
    res = data.get("SearchResults") or {}
    rows = [_mouser_row(p) for p in res.get("Parts") or []]
    return {"total": res.get("NumberOfResult", len(rows)), "results": rows}


def mouser_prices(mpns):
    """{mpn: {ladder, stock, currency} or {ladder: None, reason}} via
    /search/partnumber, at most MOUSER_PART_BATCH part numbers per call, exact
    (case-insensitive) MPN matches only. Never raises; the key stays out of reasons."""
    mpns = list(mpns)
    key, _source = settings_store.mouser_key()
    if not key:
        return {m: _no_price("Mouser: API key missing (MOUSER_API_KEY or Settings)") for m in mpns}
    url = MOUSER_PARTNUMBER_URL + "?" + urllib.parse.urlencode({"apiKey": key})
    out = {}
    for i in range(0, len(mpns), MOUSER_PART_BATCH):
        batch = mpns[i:i + MOUSER_PART_BATCH]
        try:
            data = _http_json(url, {"SearchByPartRequest": {
                "mouserPartNumber": "|".join(batch), "partSearchOptions": "Exact"}})
            errors = (data or {}).get("Errors") or []
            if errors:
                raise PartsError(502, "api.mouser.com: %s" % (
                    errors[0].get("Message") if isinstance(errors[0], dict) else errors[0]))
        except Exception as exc:
            reason = "Mouser: %s" % str(exc).replace(key, "…")
            out.update({m: _no_price(reason) for m in batch})
            continue
        parts = ((data or {}).get("SearchResults") or {}).get("Parts") or []
        for mpn in batch:
            out[mpn] = _no_price("Mouser: no exact MPN match with a price")
            want = mpn.strip().lower()
            for p in parts:
                if str(p.get("ManufacturerPartNumber") or "").strip().lower() != want:
                    continue
                row = _mouser_row(p)
                if row["prices"]:
                    out[mpn] = {"ladder": [{"qty": b["qty"], "price": b["usd"]}
                                           for b in sorted(row["prices"], key=lambda b: b["qty"])],
                                "stock": row["stock"], "currency": row["currency"]}
                    break
    return out


# ---- KiCad libraries ------------------------------------------------------- #

def search_kicad(q, root, limit=40):
    rows = [dict(r, source="kicad", importable=True) for r in library.search(q, root, limit)]
    return {"total": len(rows), "results": rows}


# ---- import ---------------------------------------------------------------- #

def cached_part(code, root):
    """An entry from parts-index.json, if its symbol is still in the library.

    Re-importing must not hit the network again, but a stale index (library
    deleted, project copied without local-parts) must not answer either.
    """
    index = os.path.join(root, "local-parts", "parts-index.json")
    sym_lib = os.path.join(root, "local-parts", "parts.kicad_sym")
    if not (os.path.isfile(index) and os.path.isfile(sym_lib)):
        return None
    try:
        with open(index, encoding="utf-8") as fh:
            entry = (json.load(fh) or {}).get(code) or {}
    except (OSError, ValueError):
        return None
    symbol = entry.get("symbol") or ""
    if not symbol or part_fetch.symbol_for_lcsc(sym_lib, code) != symbol:
        return None
    fp = entry.get("footprint") or _footprint_of(root, symbol)
    return {"ok": True, "lcsc": code, "lib_id": "parts:" + symbol,
            "footprint": fp, "cached": True,
            "symbols": entry.get("symbols") or [symbol],
            "footprints": entry.get("footprints") or [],
            "model": _model_of(root, fp)}


def import_lcsc(code, root):
    if not isinstance(code, str) or not LCSC_CODE.fullmatch(code):
        raise PartsError(400, "lcsc must look like C7593")
    hit = cached_part(code, root)
    if hit:
        return hit
    proc = subprocess.run([sys.executable, os.path.join(HERE, "part_fetch.py"),
                           "--lcsc_id", code, "--project", root, "--json"],
                          capture_output=True, text=True, timeout=240)
    if proc.returncode != 0:
        try:
            reason = json.loads(proc.stderr or "{}").get("error", {}).get("message")
        except ValueError:
            reason = None
        raise PartsError(502 if proc.returncode == 1 else 500,
                         reason or "import failed: %s" % (proc.stderr or proc.stdout)[-300:])
    part = json.loads(proc.stdout).get("part") or {}
    symbols = part.get("symbols") or []
    if not symbols:
        raise PartsError(502, "EasyEDA has no symbol for %s" % code)
    # easyeda2kicad appends; the part just fetched is the last symbol
    symbol = symbols[-1]
    fp = _footprint_of(root, symbol)
    project_relative_models(root)
    return {"ok": True, "lcsc": code, "lib_id": "parts:" + symbol, "footprint": fp,
            "symbols": symbols, "footprints": part.get("footprints") or [],
            "model": _model_of(root, fp)}


def _model_of(root, footprint):
    """The 3D model the imported footprint names ("" when EasyEDA had none)."""
    name = footprint.split(":", 1)[-1]
    path = os.path.join(root, "local-parts", "parts.pretty", name + ".kicad_mod")
    if not name or not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8") as fh:
        m = re.search(r'\(model "([^"]*)"', fh.read())
    return m.group(1) if m else ""


def project_relative_models(root):
    """easyeda2kicad writes absolute 3D model paths into the footprints it
    fetches; name them through ${KIPRJMOD} so the project (and its 3D view)
    survives being moved or checked out elsewhere. Returns the model paths."""
    pretty = os.path.join(root, "local-parts", "parts.pretty")
    prefixes = sorted({os.path.join(r, "") for r in (root, os.path.realpath(root))}, key=len, reverse=True)
    found = []
    for name in sorted(os.listdir(pretty)) if os.path.isdir(pretty) else []:
        if not name.endswith(".kicad_mod"):
            continue
        path = os.path.join(pretty, name)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        new = text
        for pre in prefixes:
            new = new.replace('(model "%s' % pre, '(model "${KIPRJMOD}/')
        found += re.findall(r'\(model "([^"]*)"', new)
        if new != text:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(new)
            os.replace(tmp, path)
    return found


def _footprint_of(root, symbol):
    node = library.find_symbol("parts:" + symbol, root)
    if node is None:
        return ""
    from netloomcore import sexpr as ks
    for prop in ks.children(node, "property"):
        if len(prop) > 2 and prop[1].text == "Footprint":
            return ks.unescape(prop[2].text)
    return ""


# ---- dispatch -------------------------------------------------------------- #

FILTER_FETCH = 100          # rows asked from a catalogue when a filter narrows them


def filters_of(args):
    """the part filters of a query string ({name: [value]}) or an
    argument dict -> validated {name: value}; PartsError 400 names a bad one."""
    def one(name):
        value = args.get(name)
        return value[0] if isinstance(value, list) and value else value
    try:
        return part_search.clean_filters(**{name: one(name) for name in part_search.FILTERS})
    except ValueError as exc:
        raise PartsError(400, str(exc))


WORDS_MAX = 5                    # words of a query that are searched one by one


def _row_text(row):
    return " ".join([str(row.get(k) or "") for k in ("mpn", "desc", "package", "category",
                                                     "manufacturer", "name")]
                    + [str(a.get("value") or "") for a in row.get("attributes") or []
                       if isinstance(a, dict)]).lower()


def _by_words(q, one):
    """A query the catalogue has nothing for as a whole: each word is searched by itself
    (`one(word)` -> rows) and the rows that carry most of the words come first.
    -> (rows, words matched by the best row); only rows with two or more words count."""
    words = list(dict.fromkeys(w for w in re.split(r"[\s,;/]+", q.lower()) if len(w) > 1))
    if len(words) < 2:
        return [], 0
    found = {}
    for word in sorted(words, key=len, reverse=True)[:WORDS_MAX]:
        try:
            rows = one(word)
        except PartsError:
            continue
        for row in rows:
            found.setdefault(row.get("lcsc") or row.get("code") or row.get("mpn"), row)
    scored = []
    for row in found.values():
        text = _row_text(row)
        hits = sum(1 for w in words if w in text)
        if hits >= 2:
            scored.append((hits, int(row.get("stock") or 0), row))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    return [t[2] for t in scored], (scored[0][0] if scored else 0)


def search(q, source, root, filters=None, limit=None, words=False):
    """one catalogue search with the filters applied -> {"total", "results"}.

    The catalogues do not take the filters, so a filtered search asks for
    more rows and narrows them here; `total` is then the number that passed.
    KiCad library symbols carry no stock or package: filters skip that source.
    """
    want = dict(filters or {})
    fetch = FILTER_FETCH if want else None
    if words and source != "kicad":
        out = search(q, source, root, want, limit)
        if out.get("results"):
            return out
        rows, hits = _by_words(q, lambda w: search(w, source, root, want).get("results") or [])
        if rows:
            return {"total": len(rows), "results": rows, "words_matched": hits}
        return out
    if source == "jlcpcb":
        basic = bool(want.get("basic_only"))
        try:
            out = search_jlcpcb(q, fetch or 30, **({"basic": True} if basic else {}))
        except PartsError:
            out = search_lcsc_mirror(q, *([fetch] if fetch else []))
    elif source in ("lcsc", "lcscmirror"):
        out = search_lcsc_mirror(q, *([fetch] if fetch else []))
    elif source == "digikey":
        out = search_digikey(q, *([fetch] if fetch else []))
    elif source == "mouser":
        out = search_mouser(q, *([fetch] if fetch else []))
    elif source == "kicad":
        return search_kicad(q, root, *([limit] if limit else []))
    else:
        raise PartsError(400, "unknown source %r" % source)
    if want:
        rows = part_search.filter_rows(out.get("results") or [], **want)
        out = {"total": len(rows), "results": rows}
    return out


def _one(qs, key):
    return (qs.get(key) or [""])[0]


def datasheet_info(root, mpn="", lcsc=""):
    """the cached datasheet of a part (fetched once) and the facts beside it."""
    import datasheet
    try:
        got = datasheet.fetch(root, mpn=mpn or None, lcsc=lcsc or None)
    except datasheet.DatasheetError as exc:
        raise PartsError(exc.status, str(exc))
    facts = got.get("facts") or {}
    return {"ok": True, "mpn": got["mpn"], "lcsc": got["lcsc"], "file": got["file"],
            "pages": got["pages"], "outline": got["outline"],
            "facts": {"mpn": got["mpn"], "manufacturer": facts.get("manufacturer") or "",
                      "lcsc": got["lcsc"], "package": facts.get("package") or "",
                      "description": facts.get("desc") or facts.get("title") or "",
                      "attributes": facts.get("attributes") or [],
                      "source": facts.get("datasheet") or ""}}


def datasheet_file(root, part):
    """bytes of a cached datasheet PDF; PartsError 400 / 404."""
    import datasheet
    try:
        with open(datasheet.pdf_path(root, part), "rb") as fh:
            return fh.read()
    except datasheet.DatasheetError as exc:
        raise PartsError(exc.status, str(exc))
    except OSError:
        raise PartsError(404, "datasheet is not cached")


def get(path, qs, root):
    if path == "/api/v1/parts/search":
        q = _query(qs)
        source = (qs.get("source") or ["jlcpcb"])[0]
        want = filters_of(qs)
        out = search(q, source, root, want)
        return dict({"ok": True, "query": q, "source": source, "filters": want}, **out)
    if path == "/api/v1/parts/detail":
        return detail_lcsc((qs.get("lcsc") or [""])[0])
    if path == "/api/v1/parts/datasheet":
        return datasheet_info(root, _one(qs, "mpn"), _one(qs, "lcsc"))
    if path == "/api/v1/parts/datasheet/search":
        import datasheet
        try:
            return dict({"ok": True}, **datasheet.search(root, _one(qs, "part"), _one(qs, "q")))
        except ValueError as exc:
            raise PartsError(getattr(exc, "status", 400), str(exc))
    if path == "/api/v1/parts/sources":
        return {"ok": True, "sources": [
            {"id": "jlcpcb", "label": "JLCPCB / LCSC", "ready": True,
             "note": "EasyEDA CAD import"},
            {"id": "digikey", "label": "DigiKey",
             "ready": bool(os.environ.get("DIGIKEY_CLIENT_ID") and os.environ.get("DIGIKEY_CLIENT_SECRET")),
             "note": "needs DIGIKEY_CLIENT_ID / DIGIKEY_CLIENT_SECRET"},
            {"id": "mouser", "label": "Mouser",
             "ready": bool(settings_store.mouser_key()[0]),
             "note": "needs MOUSER_API_KEY or a key in Settings"},
            {"id": "kicad", "label": "KiCad libraries", "ready": True, "note": "symbols"}]}
    raise PartsError(404, "unknown parts endpoint")


def post(path, body, root):
    if path == "/api/v1/parts/import":
        return import_lcsc(body.get("lcsc"), root)
    raise PartsError(404, "unknown parts endpoint")

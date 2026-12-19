"""Part prices of the v1 API: LCSC price ladders, cached per project, and manual prices.

  POST /api/v1/prices          {codes: [LCSC code, ...], refresh?: [code, ...]}
                               -> {prices: {code: {ladder: [{qty, usd}], fetched} | {none, reason}},
                                   manual: {line key: unit price}}
  POST /api/v1/prices/manual   {key, price}   store a manual unit price (USD); price null clears it

Catalog prices come from part_search.py's detail lookup and are kept in
<project>/.netloom/prices.json with the time they were fetched: a request
inside the cache window (7 days) does not touch the network. A lookup that
fails is answered as "no price" and never stored. Manual prices live in the
same file under a line key - an LCSC code, or value + footprint for a line
without one - and survive a refresh.

Lines with an MPN add per-source prices (LCSC, DigiKey, Mouser):

  POST /api/v1/prices          {lines: [{mpn?, lcsc?}, ...], codes?, refresh?: [mpn or code, ...]}
                               -> additionally {lines: [{mpn, lcsc, reason?}],
                                   mpns: {MPN: {lcsc|digikey|mouser: {ladder: [{qty, price}],
                                   stock, currency, fetched} | {none, reason}}}}

A line's MPN (from the symbol) wins over the MPN in the LCSC detail of its
code; the latter is kept as "mpn" in the code's catalog entry so that a repeat
request needs no lookup at all. Per-source answers are kept under "sources"
in prices.json ({source: {MPN: {ladder, stock, currency, fetched}}}, fetched
as ISO-8601 UTC) for 7 days; only successful answers are stored. Mouser is
limited to 30 API calls per 60 s; beyond that a part gets "no price" (Rate-Limit).
"""

import collections
import datetime
import json
import os
import tempfile
import time

import part_search
import view_api_v1 as api
import view_parts

PRICES_DIR, PRICES_FILE = ".netloom", "prices.json"
CACHE_S = 7 * 24 * 3600
CODES_MAX = 300
KEY_MAX = 300
PRICE_MAX = 1e6
LINES_MAX = 300
MPN_MAX = 100
SOURCES = ("lcsc", "digikey", "mouser")
MOUSER_CALLS, MOUSER_WINDOW_S = 30, 60
_mouser_calls = collections.deque()      # times of the recent Mouser API calls
ROUTE = "/api/v1/prices"


def lookup(code):
    """The detail lookup of one LCSC code (online; replaceable in tests)."""
    return part_search.detail(code)


def _path(root):
    return os.path.join(root, PRICES_DIR, PRICES_FILE)


def load(root):
    """The store; a missing, empty or corrupt file is an empty store."""
    try:
        with open(_path(root), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        data = {}
    catalog = data.get("catalog") if isinstance(data.get("catalog"), dict) else {}
    manual = data.get("manual") if isinstance(data.get("manual"), dict) else {}
    catalog = {k: v for k, v in catalog.items() if isinstance(v, dict)}
    for entry in catalog.values():
        if "mpn" in entry and not (isinstance(entry["mpn"], str) and entry["mpn"].strip()
                                   and len(entry["mpn"]) <= MPN_MAX):
            del entry["mpn"]
    return {"catalog": catalog,
            "manual": {k: v for k, v in manual.items()
                       if isinstance(v, (int, float)) and not isinstance(v, bool)},
            "sources": _load_sources(data.get("sources"))}


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and v >= 0


def _valid_entry(e):
    """A stored source entry: ladder of {qty, price}, stock, currency, fetched (ISO)."""
    if not isinstance(e, dict) or not isinstance(e.get("ladder"), list) or not e["ladder"]:
        return False
    if not all(isinstance(r, dict) and isinstance(r.get("qty"), int) and not isinstance(r["qty"], bool)
               and r["qty"] > 0 and _num(r.get("price")) for r in e["ladder"]):
        return False
    if not _num(e.get("stock")) or not isinstance(e.get("currency"), str) or not e["currency"]:
        return False
    return _parse_time(e.get("fetched")) is not None


def _load_sources(raw):
    out = {}
    for src, table in (raw.items() if isinstance(raw, dict) else []):
        if src in SOURCES and isinstance(table, dict):
            good = {m: e for m, e in table.items() if isinstance(m, str) and _valid_entry(e)}
            if good:
                out[src] = good
    return out


def _iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.timezone.utc).isoformat()


def _parse_time(text):
    try:
        dt = datetime.datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return dt.timestamp() if dt.tzinfo else None


def save(root, store):
    if not store.get("sources"):                 # old files and codes-only requests stay as they were
        store = {k: v for k, v in store.items() if k != "sources"}
    folder = os.path.join(root, PRICES_DIR)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(store, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, _path(root))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _ladder(detail):
    """[{qty, usd}] sorted by quantity; rungs without a number are dropped."""
    out = []
    for rung in (detail or {}).get("prices") or []:
        qty, usd = rung.get("qty"), rung.get("usd_price", rung.get("usd"))
        try:
            qty, usd = int(qty), float(usd)
        except (TypeError, ValueError):
            continue
        if qty > 0 and usd >= 0:
            out.append({"qty": qty, "usd": usd})
    return sorted(out, key=lambda r: r["qty"])


def _check_lines(lines):
    if not isinstance(lines, list) or len(lines) > LINES_MAX:
        raise api.ApiError(400, "lines must be a list of up to %d {mpn, lcsc} objects" % LINES_MAX)
    out = []
    for ln in lines:
        mpn, code = (ln.get("mpn"), ln.get("lcsc")) if isinstance(ln, dict) else (0, 0)
        if (mpn is not None and not isinstance(mpn, str)) or len(mpn or "") > MPN_MAX \
                or (code is not None and not isinstance(code, str)) or len(code or "") > 40:
            raise api.ApiError(400, "each line needs an mpn string (up to %d characters) "
                                    "and/or an lcsc code" % MPN_MAX)
        out.append(((mpn or "").strip(), (code or "").strip()))
    return out


def _none(reason):
    return {"none": True, "reason": reason}


def _fresh(entry, now):
    t = _parse_time(entry.get("fetched")) if entry else None
    return t is not None and 0 <= now - t < CACHE_S


def _mouser_lookup(mpns, now):
    """Mouser prices, at most MOUSER_CALLS API calls (batches) per MOUSER_WINDOW_S."""
    out = {}
    for i in range(0, len(mpns), view_parts.MOUSER_PART_BATCH):
        batch = mpns[i:i + view_parts.MOUSER_PART_BATCH]
        while _mouser_calls and _mouser_calls[0] <= now - MOUSER_WINDOW_S:
            _mouser_calls.popleft()
        if len(_mouser_calls) >= MOUSER_CALLS:
            out.update({m: {"ladder": None, "reason": "Rate-Limit"} for m in batch})
            continue
        _mouser_calls.append(now)
        try:
            out.update(view_parts.mouser_prices(batch))
        except Exception as exc:
            out.update({m: {"ladder": None, "reason": "Mouser: %s" % str(exc)[:160]} for m in batch})
    return out


def _lcsc_answer(code, details):
    if not code:
        return {"ladder": None, "reason": "no LCSC code for this MPN"}
    try:
        if code not in details:
            details[code] = lookup(code)
        d = details[code] or {}
        return {"ladder": [{"qty": r["qty"], "price": r["usd"]} for r in _ladder(d)] or None,
                "stock": d.get("stock") or 0, "currency": "USD",
                "reason": "LCSC lists no price for this part"}
    except Exception as exc:
        return {"ladder": None, "reason": "lookup failed: %s" % str(exc)[:160]}


def _source_prices(store, mpns, details, refresh, now):
    """{MPN: {source: entry}}: from the store inside the window, else looked up.
    mpns: {MPN: (name as given, LCSC code or "")}. Returns (result, dirty)."""
    result, dirty = {k: {} for k in mpns}, False
    todo = {s: [] for s in SOURCES}
    for key in mpns:
        for src in SOURCES:
            hit = store["sources"].get(src, {}).get(key)
            if key not in refresh and _fresh(hit, now):
                result[key][src] = dict(hit)
            else:
                todo[src].append(key)
    got = {("lcsc", k): _lcsc_answer(mpns[k][1], details) for k in todo["lcsc"]}
    for src, fn in (("digikey", view_parts.digikey_prices),
                    ("mouser", lambda ms: _mouser_lookup(ms, now))):
        names = [mpns[k][0] for k in todo[src]]
        if not names:
            continue
        try:
            answer = fn(names) or {}
        except Exception as exc:
            answer = {n: {"ladder": None, "reason": "%s: %s" % (src, str(exc)[:160])} for n in names}
        for key in todo[src]:
            got[(src, key)] = answer.get(mpns[key][0]) or {"ladder": None, "reason": "no answer"}
    for (src, key), a in got.items():
        entry = {"ladder": a.get("ladder"), "stock": a.get("stock"), "currency": a.get("currency"),
                 "fetched": _iso(now)}
        if _valid_entry(entry):
            store["sources"].setdefault(src, {})[key] = entry
            result[key][src] = dict(entry, **({"note": a["note"]} if a.get("note") else {}))
            dirty = True
        else:
            result[key][src] = _none(str(a.get("reason") or "no price"))
    return result, dirty


def _lines(store, lines, details, refresh, now):
    """Resolve the MPN of every line. Returns (resolved lines, {MPN: (name, code)}, dirty)."""
    resolved, mpns, dirty = [], {}, False
    for mpn, code in lines:
        row = {"mpn": mpn or None, "lcsc": code or None}
        if code and not part_search.is_lcsc_code(code):
            row.update(lcsc=None, reason="not an LCSC code")
            code = ""
        if not mpn and code:
            hit = store["catalog"].get(code, {})
            if hit.get("mpn") and code.upper() not in refresh:
                mpn = hit["mpn"]
            else:
                try:
                    details[code] = lookup(code)
                    mpn = str((details[code] or {}).get("mpn") or "").strip()[:MPN_MAX]
                except Exception as exc:
                    row["reason"] = "lookup failed: %s" % str(exc)[:160]
                if mpn:
                    entry = store["catalog"].setdefault(code, {})
                    if entry.get("mpn") != mpn:
                        entry["mpn"] = mpn
                        dirty = True
                elif "reason" not in row:
                    row["reason"] = "LCSC lists no MPN for this part"
            row["mpn"] = mpn or None
        if not mpn and "reason" not in row:
            row["reason"] = "line has neither MPN nor LCSC code"
        if mpn:
            key = mpn.upper()
            if key not in mpns or (code and not mpns[key][1]):
                mpns[key] = (mpn, code or mpns.get(key, ("", ""))[1])
        resolved.append(row)
    return resolved, mpns, dirty


def prices(root, body, now=None):
    lines = body.get("lines")
    if lines is not None:
        lines = _check_lines(lines)
        if "codes" not in body:
            body = dict(body, codes=[])
    codes, refresh = body.get("codes"), body.get("refresh") or []
    if not isinstance(codes, list) or len(codes) > CODES_MAX \
            or not all(isinstance(c, str) and len(c) <= 40 for c in codes):
        raise api.ApiError(400, "codes must be a list of up to %d LCSC codes" % CODES_MAX)
    if not isinstance(refresh, list) or not all(isinstance(c, str) for c in refresh):
        raise api.ApiError(400, "refresh must be a list of LCSC codes")
    now = time.time() if now is None else now
    store = load(root)
    out, dirty, extra = {}, False, {}
    if lines is not None:
        details, wanted = {}, {r.upper() for r in refresh}
        resolved, mpns, dirty = _lines(store, lines, details, wanted, now)
        result, more = _source_prices(store, mpns, details, wanted, now)
        dirty = dirty or more
        extra = {"lines": resolved, "mpns": result}
    for code in dict.fromkeys(codes):
        if not part_search.is_lcsc_code(code):
            out[code] = {"none": True, "reason": "not an LCSC code"}
            continue
        hit = store["catalog"].get(code)
        fresh = hit and isinstance(hit.get("fetched"), (int, float)) \
            and now - hit["fetched"] < CACHE_S and isinstance(hit.get("ladder"), list)
        if fresh and code not in refresh:
            out[code] = {"ladder": hit["ladder"], "fetched": hit["fetched"]}
            continue
        try:
            ladder = _ladder(lookup(code))
        except Exception as exc:
            out[code] = {"none": True, "reason": "lookup failed: %s" % str(exc)[:160]}
            continue
        if not ladder:
            out[code] = {"none": True, "reason": "LCSC lists no price for this part"}
            continue
        store["catalog"][code] = dict({"mpn": hit["mpn"]} if hit and "mpn" in hit else {},
                                      ladder=ladder, fetched=now)
        out[code] = {"ladder": ladder, "fetched": now}
        dirty = True
    if dirty:
        save(root, store)
    return dict({"ok": True, "prices": out, "manual": store["manual"],
                 "cache_days": CACHE_S // 86400}, **extra)


def manual(root, body):
    key, price = body.get("key"), body.get("price")
    if not isinstance(key, str) or not key.strip() or len(key) > KEY_MAX \
            or any(ord(c) < 32 for c in key):
        raise api.ApiError(400, "key must name a BOM line")
    if price is not None and (isinstance(price, bool) or not isinstance(price, (int, float))
                              or price != price or not 0 <= price <= PRICE_MAX):
        raise api.ApiError(400, "price must be a number from 0 up, or null to clear it")
    store = load(root)
    if price is None:
        if key not in store["manual"]:
            return {"ok": True, "manual": store["manual"]}
        del store["manual"][key]
    else:
        store["manual"][key] = float(price)
    save(root, store)
    return {"ok": True, "manual": store["manual"]}


def post(path, body, root):
    if path == ROUTE:
        return prices(root, body)
    if path == ROUTE + "/manual":
        return manual(root, body)
    raise api.ApiError(404, "unknown prices endpoint")

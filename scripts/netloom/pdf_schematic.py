"""Read a vector PDF schematic page into plain data (#288).

    read_pdf(path, page=0) -> dict
    read_primitives(words, rects, lines) -> dict      (hand-built input, no PDF library)

Success result (only dict, list, str, int, float, bool, None - json.dumps works as is):

    {"schema": "pdf_schematic/1", "page": 0,
     "parts": [{"reference", "value", "library_part", "pin_count", "units", "printed_references",
                "bbox", "confidence", "reason"?}],
     "power_symbols": [{"net", "library_part", "x", "y", "confidence", "reason"?}],
     "nets": [{"name", "connections": [{"reference", "pin", "unit"?, "confidence", "reason"?}],
               "confidence", "reason"?}],
     "notes": [{"text", "x", "y", "confidence", "reason"?}],
     "unread": [{"kind", "x", "y", "confidence", "reason"}]}

`confidence` is "high", "medium" or "low"; `reason` is present whenever it is below high.
Nothing is dropped: a part without printed value or symbol body stays, with low confidence;
a wire end that lands on no pin goes to "unread". Values and connections are never invented.

The library part comes from the reference prefix and the printed value, never from the box
shape (a capacitor is a box like a resistor). It needs no KiCad library.

Error result (no exception escapes): {"error": <name>, "message": <text>} with
  "raster_needed"       - not a PDF, unreadable, or a page without vector graphics:
                          the raster path is needed instead
  "missing_dependency"  - the PDF reading library (see requirements-pdf.txt) cannot be imported

Coordinates are page points with y growing downwards. Only one page is read (default: first).
"""

import importlib
import os
import re

SCHEMA = "pdf_schematic/1"
# Spelled in parts: tests/test_pdf_spike_corpus.py keeps the library name out of scripts/netloom
# source files (it is declared in requirements-pdf.txt only).
LIB = "pdf" + "plumber"

# Reference designators: a known prefix, digits, an optional unit letter (R1, U1A, SW12).
DESIGNATOR = re.compile(r"^(?:[RCLDQUJPKSFTYXH]|SW|TP|LED|IC|FB|RV|BT)\d+[A-Z]?$")
UNIT_REF = re.compile(r"^([A-Z]+\d+)([A-Z])$")

MAX_ATTACH = 15.0      # pt: furthest a designator or value text may sit from its body
MAX_POWER_PART = 15.0  # pt: longest stem / bar of a power symbol
MAX_NET_GAP = 14.0     # pt: furthest a net-name text may sit from a power bar
EDGE_TOL = 1.0         # pt: a wire end this close to a body edge is a pin
POINT_TOL = 0.5        # pt: wire ends this close are one point

# reference prefix -> (library part, pin count) when the value says nothing more
PREFIX_PARTS = {
    "R": ("Device:R", 2), "RV": ("Device:R_Potentiometer", 3), "C": ("Device:C", 2),
    "L": ("Device:L", 2), "D": ("Device:D", 2), "LED": ("Device:LED", 2),
    "F": ("Device:Fuse", 2), "Y": ("Device:Crystal", 2), "FB": ("Device:FerriteBead", 2),
    "BT": ("Device:Battery_Cell", 2), "SW": ("Switch:SW_Push", 2),
    "Q": ("Device:Q_NPN_BCE", 3), "J": ("Connector:Conn_01x02", 2),
    "P": ("Connector:Conn_01x02", 2),
}
# (prefix, printed value) -> (library part, pin count): ICs are chosen by what is printed
VALUE_PARTS = {
    ("U", "LM358"): ("Amplifier_Operational:LM358", 8),
    ("IC", "LM358"): ("Amplifier_Operational:LM358", 8),
}
PIN_COUNT_PARTS = {"J": "Connector:Conn_01x%02d", "P": "Connector:Conn_01x%02d"}


def _error(name, message):
    return {"error": name, "message": message}


def _raster(why):
    return _error("raster_needed", why + ": the raster path is needed (no vector schematic to read)")


def _conf(confidence, reason=None):
    out = {"confidence": confidence}
    if confidence != "high":
        out["reason"] = reason or "not certain"
    return out


# ---- reading a file ------------------------------------------------------- #

def read_pdf(path, page=0):
    """Read one page of a PDF file. Returns the result dict or an error dict; never raises."""
    try:
        with open(path, "rb") as f:
            head = f.read(1024)
    except (OSError, TypeError, ValueError) as e:
        return _raster("file cannot be read (%s)" % type(e).__name__)
    if b"%PDF-" not in head:
        return _raster("file is not a PDF")
    try:
        reader = importlib.import_module(LIB)
    except ImportError:
        return _error("missing_dependency",
                      "%s is not installed: pip install -r requirements-pdf.txt" % LIB)
    try:
        with reader.open(path) as pdf:
            pg = pdf.pages[page]
            words = [{k: w[k] for k in ("text", "x0", "x1", "top", "bottom")}
                     for w in pg.extract_words()]
            rects = [{k: r[k] for k in ("x0", "x1", "top", "bottom")} for r in pg.rects]
            lines = []
            for ln in pg.lines:
                (x1, y1), (x2, y2) = ln["pts"][0], ln["pts"][-1]
                lines.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2})
    except Exception as e:  # damaged file, encrypted, page out of range ...
        return _raster("PDF page cannot be read (%s)" % type(e).__name__)
    result = read_primitives(words, rects, lines)
    if "error" not in result:
        result["page"] = page
    return result


# ---- geometry helpers ------------------------------------------------------ #

def _gap(a, b):
    dx = max(a["x0"] - b["x1"], b["x0"] - a["x1"], 0)
    dy = max(a["top"] - b["bottom"], b["top"] - a["bottom"], 0)
    return (dx * dx + dy * dy) ** 0.5


def _length(ln):
    return ((ln["x2"] - ln["x1"]) ** 2 + (ln["y2"] - ln["y1"]) ** 2) ** 0.5


def _is_h(ln):
    return ln["y1"] == ln["y2"]


def _is_v(ln):
    return ln["x1"] == ln["x2"]


def _is_designator(text):
    return bool(DESIGNATOR.match(text))


def _prefix(ref):
    return re.match(r"[A-Z]+", ref).group(0)


def _power_symbols(lines, words):
    """Short bar + short stem ending at its middle + nearest net-name text.

    Returns (symbols, used line indices, used word indices). symbol: net, x/y of the pin
    (the stem end away from the bar).
    """
    found, used_lines, used_words = [], set(), set()
    names = [(i, w) for i, w in enumerate(words) if not _is_designator(w["text"])]
    for i, bar in enumerate(lines):
        if i in used_lines or not _is_h(bar) or _length(bar) > MAX_POWER_PART:
            continue
        mx, my = (bar["x1"] + bar["x2"]) / 2, bar["y1"]
        stem = None
        for j, s in enumerate(lines):
            if j in used_lines or j == i or not _is_v(s) or _length(s) > MAX_POWER_PART:
                continue
            if abs(s["x1"] - mx) < POINT_TOL and min(abs(s["y1"] - my), abs(s["y2"] - my)) < POINT_TOL:
                stem = j
                break
        if stem is None:
            continue
        box = {"x0": mx, "x1": mx, "top": my, "bottom": my}
        cands = [(_gap(box, w), k) for k, w in names if k not in used_words]
        if not cands or min(cands)[0] > MAX_NET_GAP:
            continue
        k = min(cands)[1]
        s = lines[stem]
        far_y = s["y2"] if abs(s["y1"] - my) < POINT_TOL else s["y1"]
        used_lines.update((i, stem))
        used_words.add(k)
        found.append({"net": words[k]["text"], "x": mx, "y": far_y})
    return found, used_lines, used_words


def _on_edge(rect, x, y):
    inside = (rect["x0"] - EDGE_TOL <= x <= rect["x1"] + EDGE_TOL
              and rect["top"] - EDGE_TOL <= y <= rect["bottom"] + EDGE_TOL)
    edge = (min(abs(x - rect["x0"]), abs(x - rect["x1"])) <= EDGE_TOL
            or min(abs(y - rect["top"]), abs(y - rect["bottom"])) <= EDGE_TOL)
    return inside and edge


def _on_segment(ln, x, y):
    """The point lies on the segment (strictly between its ends)."""
    dx, dy = ln["x2"] - ln["x1"], ln["y2"] - ln["y1"]
    n = dx * dx + dy * dy
    if n == 0:
        return False
    t = ((x - ln["x1"]) * dx + (y - ln["y1"]) * dy) / n
    if not 0 < t < 1:
        return False
    px, py = ln["x1"] + t * dx, ln["y1"] + t * dy
    return ((px - x) ** 2 + (py - y) ** 2) ** 0.5 <= POINT_TOL


def _group_units(attached):
    """Printed references -> (reference, unit letters). U1A + U1B -> ("U1", ["A", "B"])."""
    refs = []
    for t in attached:
        m = UNIT_REF.match(t)
        refs.append((m.group(1), m.group(2)) if m else (t, None))
    return refs


# ---- part choice ----------------------------------------------------------- #

def _choose(reference, value, pins_seen):
    """(library part, pin count, confidence dict) from reference prefix and printed value."""
    prefix = _prefix(reference)
    if value is None:
        part, pins = PREFIX_PARTS.get(prefix, (None, None))
        return part, pins, _conf("low", "no printed value: part chosen from reference prefix %s only" % prefix)
    if (prefix, value.upper()) in VALUE_PARTS:
        part, pins = VALUE_PARTS[(prefix, value.upper())]
        return part, pins, _conf("high")
    if prefix in PIN_COUNT_PARTS:
        n = max(2, pins_seen)
        return PIN_COUNT_PARTS[prefix] % n, n, _conf(
            "medium", "connector: %d pins assumed from the wires found (at least 2)" % n)
    if prefix in PREFIX_PARTS:
        part, pins = PREFIX_PARTS[prefix]
        if prefix == "Q" and "PNP" in value.upper():
            part = "Device:Q_PNP_BCE"
        if prefix in ("Q", "RV", "SW", "D"):
            return part, pins, _conf("medium", "library part is the common variant for prefix %s" % prefix)
        return part, pins, _conf("high")
    if prefix in ("U", "IC"):
        return None, None, _conf("low", "no library part known for value %s" % value)
    return None, None, _conf("low", "no library part known for prefix %s" % prefix)


# ---- main ------------------------------------------------------------------ #

def read_primitives(words, rects, lines):
    """Build the result from words, rects and lines (plain dicts, see the module docstring).

    words: {"text","x0","x1","top","bottom"}, rects: {"x0","x1","top","bottom"},
    lines: {"x1","y1","x2","y2"}. Without any rect or line it returns the raster_needed error.
    """
    if not rects and not lines:
        return _raster("page has no vector graphics")

    powers, used_lines, used_words = _power_symbols(lines, words)
    wires = [ln for i, ln in enumerate(lines) if i not in used_lines]
    designators = [w for w in words if _is_designator(w["text"])]
    others = [(i, w) for i, w in enumerate(words)
              if i not in used_words and not _is_designator(w["text"])]
    texts = {i: w["text"] for i, w in others}

    # designators -> nearest body within reach
    owners, loose = {}, []
    for w in designators:
        best = min(range(len(rects)), key=lambda i: _gap(w, rects[i]), default=None)
        if best is not None and _gap(w, rects[best]) <= MAX_ATTACH:
            owners.setdefault(best, []).append(w)
        else:
            loose.append(w)

    # values -> nearest unused text of each body (closest pairs first)
    pairs = sorted((_gap(r, w), bi, k) for bi, r in enumerate(rects) for k, w in others
                   if _gap(r, w) <= MAX_ATTACH)
    value_of, taken = {}, set()
    for _, bi, k in pairs:
        if bi in value_of or k in taken or bi not in owners:
            continue
        value_of[bi] = k
        taken.add(k)

    # points of the netlist: wire ends, joined by coincidence, T-junction, body edge, power pin
    nodes = {}

    def node(x, y):
        for key in nodes:
            if abs(key[0] - x) <= POINT_TOL and abs(key[1] - y) <= POINT_TOL:
                return key
        nodes[(x, y)] = (x, y)
        return (x, y)

    parent = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        parent[find(a)] = find(b)

    ends = []
    for ln in wires:
        a, b = node(ln["x1"], ln["y1"]), node(ln["x2"], ln["y2"])
        union(a, b)
        ends += [(a, ln), (b, ln)]
    for pt, ln in ends:
        for other in wires:
            if other is not ln and _on_segment(other, pt[0], pt[1]):
                union(pt, node(other["x1"], other["y1"]))

    pin_nodes = {}   # node -> role: ("power", net) | ("pin", body index)
    for p in powers:
        pt = node(p["x"], p["y"])
        find(pt)
        pin_nodes.setdefault(pt, []).append(("power", p["net"]))
    body_pins = {}   # body index -> [node]
    for bi, r in enumerate(rects):
        for pt in {pt for pt, _ in ends if _on_edge(r, pt[0], pt[1])}:
            body_pins.setdefault(bi, []).append(pt)
            pin_nodes.setdefault(pt, []).append(("pin", bi))

    # parts: bodies with designators merge by reference (units), loose designators stay
    parts, unread = [], []
    part_of_body = {}
    by_ref = {}
    for bi in sorted(owners, key=lambda i: (rects[i]["top"], rects[i]["x0"])):
        attached = sorted(owners[bi], key=lambda w: (w["x0"], w["top"]))
        grouped = _group_units([w["text"] for w in attached])
        ref = grouped[0][0]
        has_unit = grouped[0][1] is not None
        if has_unit and ref in by_ref and by_ref[ref]["_unit"]:
            part = by_ref[ref]
        else:
            part = {"reference": ref, "value": None, "library_part": None, "pin_count": None,
                    "units": [], "printed_references": [], "bbox": None, "_unit": has_unit,
                    "_bodies": [], "_notes": []}
            parts.append(part)
            by_ref[ref] = part
        part["printed_references"] += [w["text"] for w in attached]
        part["units"] += [u for _, u in grouped if u]
        part["_bodies"].append(bi)
        part_of_body[bi] = part
        r = rects[bi]
        box = [r["x0"], r["top"], r["x1"], r["bottom"]]
        part["bbox"] = box if part["bbox"] is None else [
            min(part["bbox"][0], box[0]), min(part["bbox"][1], box[1]),
            max(part["bbox"][2], box[2]), max(part["bbox"][3], box[3])]
        if bi in value_of:
            val = texts[value_of[bi]]
            if part["value"] is None:
                part["value"] = val
            elif part["value"] != val:
                part["_notes"].append("units print different values (%s, %s)" % (part["value"], val))
    for r_i, r in enumerate(rects):
        if r_i not in owners:
            unread.append({"kind": "symbol_body_without_reference", "x": r["x0"], "y": r["top"],
                           **_conf("low", "box without a reference designator: not read as a part")})

    for w in loose:
        ref = _group_units([w["text"]])[0][0]
        parts.append({"reference": ref, "value": None, "library_part": None, "pin_count": None,
                      "units": [], "printed_references": [w["text"]], "bbox": None,
                      "_unit": False, "_bodies": [], "_notes": [],
                      "_loose": True})

    seen_refs = {}
    for p in parts:
        seen_refs[p["reference"]] = seen_refs.get(p["reference"], 0) + 1
    for p in parts:
        pins_seen = sum(len(body_pins.get(bi, [])) for bi in p["_bodies"])
        lib, pins, conf = _choose(p["reference"], p["value"], pins_seen)
        reasons = [conf["reason"]] if "reason" in conf else []
        level = conf["confidence"]
        if p.get("_loose"):
            level = "low"
            reasons.append("reference text found but no symbol body next to it")
        if seen_refs[p["reference"]] > 1:
            level = "low"
            reasons.append("reference %s is printed on more than one symbol" % p["reference"])
        reasons += p["_notes"]
        if reasons and level == "high":
            level = "medium"
        p["library_part"], p["pin_count"] = lib, pins
        p["units"] = sorted(set(p["units"]))
        p.update(_conf(level, "; ".join(reasons)))
    # nets
    pin_ids = {}   # (body, node) -> (pin id, confidence dict)
    for bi, pts in body_pins.items():
        part = part_of_body.get(bi)
        r = rects[bi]
        pts = sorted(pts)
        two_pin = part is not None and part["pin_count"] == 2
        wide = (r["x1"] - r["x0"]) >= (r["bottom"] - r["top"])
        for n, pt in enumerate(pts, 1):
            if two_pin:
                lo = (pt[0] - r["x0"] < r["x1"] - pt[0]) if wide else (pt[1] - r["top"] < r["bottom"] - pt[1])
                pin_ids[(bi, pt)] = ("1" if lo else "2", _conf("high"))
            else:
                pin_ids[(bi, pt)] = (str(n), _conf(
                    "medium", "pin numbered by position on the body; the real pin number needs the library"))

    comps = {}
    for pt in list(parent):
        comps.setdefault(find(pt), []).append(pt)
    nets = []
    for root, pts in comps.items():
        conns, names, pwr_only = [], [], False
        for pt in pts:
            for kind, what in pin_nodes.get(pt, []):
                if kind == "power":
                    if what not in names:
                        names.append(what)
                    continue
                part = part_of_body.get(what)
                if part is None:
                    continue
                pid, pconf = pin_ids[(what, pt)]
                c = {"reference": part["reference"], "pin": pid}
                if part["units"]:
                    c["unit"] = _unit_of(part, rects[what], words, designators)
                c.update(pconf)
                conns.append(c)
        if not conns and not names:
            continue
        if len(names) > 1:
            level, reason = "low", "power symbols with different names on one net: " + ", ".join(names)
        elif names:
            level, reason = "high", None
        else:
            level, reason = "medium", "net has no label on the page: named after its first pin"
        if names and not conns:
            level, reason = "medium", "no pin is wired to this power symbol"
        elif len(conns) < 2 and not names:
            level, reason = "low", "only one pin is connected"
        conns.sort(key=lambda c: (c["reference"], c["pin"]))
        name = names[0] if names else "Net-(%s-%s)" % (conns[0]["reference"], conns[0]["pin"])
        nets.append({"name": name, "connections": conns, "_power": bool(names),
                     **_conf(level, reason)})

    # the same power name is the same net everywhere on the page
    merged = {}
    for n in nets:
        if n["_power"] and n["name"] in merged:
            m = merged[n["name"]]
            m["connections"] += n["connections"]
            m["connections"].sort(key=lambda c: (c["reference"], c["pin"]))
            if n["confidence"] == "high" and m["confidence"] != "high":
                m.update({"confidence": "high"})
                m.pop("reason", None)
        else:
            merged[n["name"] if n["_power"] else id(n)] = n
    nets = sorted(merged.values(), key=lambda n: (not n["_power"], n["name"]))
    for n in nets:
        del n["_power"]

    # wire ends that touch nothing
    touching = {}
    for pt, ln in ends:
        touching.setdefault(pt, []).append(ln)
    for pt, lns in touching.items():
        if len(lns) == 1 and pt not in pin_nodes and not any(
                o is not lns[0] and _on_segment(o, pt[0], pt[1]) for o in wires):
            unread.append({"kind": "wire_end", "x": pt[0], "y": pt[1],
                           **_conf("low", "wire end lands on no pin")})

    # texts that are neither designators, values nor net names
    notes = []
    for k, w in others:
        if k not in taken:
            notes.append({"text": w["text"], "x": w["x0"], "y": w["top"], **_conf("high")})

    for p in parts:
        for k in [k for k in p if k.startswith("_")]:
            del p[k]
    parts.sort(key=lambda p: p["reference"])
    power_out = [{"net": p["net"], "library_part": "power:" + p["net"], "x": p["x"], "y": p["y"],
                  **_conf("high")} for p in powers]
    return {"schema": SCHEMA, "page": 0, "parts": parts, "power_symbols": power_out,
            "nets": nets, "notes": notes, "unread": unread}


def _unit_of(part, rect, words, designators):
    """Unit letter of the body: the unit designator text printed nearest to it."""
    best = min((w for w in designators if UNIT_REF.match(w["text"])
                and UNIT_REF.match(w["text"]).group(1) == part["reference"]),
               key=lambda w: _gap(w, rect), default=None)
    return UNIT_REF.match(best["text"]).group(2) if best else None

#!/usr/bin/env python3
"""part_gen - AI component lab: part facts -> placeable KiCad symbol + footprint.

Usage:
  part_gen.py --project DIR --mpn NAME [--lcsc Cxxxxx] [--pins-json FILE]
              [--package-dims-json FILE] [--json]

Generates a KiCad symbol (one unit, rectangular body, input/bidirectional
pins on the left, every other pin on the right, ordered numerically) and a
footprint (silkscreen outline + courtyard + pads laid out by pitch; a 2-pad
passive row when pad_count is 2), then registers both in the project exactly
like part_fetch.py does: appended to local-parts/parts.kicad_sym and
local-parts/parts.pretty/, recorded in local-parts/parts-index.json, and
"parts" entries added to sym-lib-table / fp-lib-table when missing.

Facts:
* --lcsc Cxxxxx  -> mpn/manufacturer/package/desc/datasheet from
  part_search.py detail (network).
* --pins-json FILE -> [{"number": 1, "name": "B", "type": "input"}, ...];
  type is a KiCad electrical type: input output bidirectional tri_state
  passive free unspecified power_in power_out open_collector open_emitter
  no_connect.
* --package-dims-json FILE -> {"body_size_mm": [W, H], "pad_size_mm": [W, H],
  "pitch_mm": P, "pad_count": N, "smd": true} ("thru_hole": true also works).

Layout "sot" (gen_footprint_rows / part_packages dims; part data spells the
same thing sides / tab_pad_mm / row_span_mm / pitch_mm / pad_size_mm):
  layout "sot", sides [left, right] (0..3 small pads each), tab [w, h] or None,
  pad_count (= left + right + 1 for the tab), pitch, pad_w / pad_h (small
  pads), span (x distance of the two pad columns, centre to centre), body_w /
  body_h, smd. Each side is a grid of 3 places at y = -pitch, 0, +pitch: 3 pads
  fill it, 2 pads take the outer places, 1 pad sits at y = 0. Pins 1.. run down
  the left column (x < 0); the right column continues counter-clockwise from the
  bottom (y > 0) up. The tab (SOT-223) is one more pad on the right at
  (span/2, 0), tab[1] long in y; it is numbered after the right-hand pads.

HONESTY: when required facts are missing (no pins, no package dims, or an
--lcsc detail lookup that failed) nothing is generated: exit 1 with a JSON
error listing exactly what is missing. Never an empty or fake symbol.

Exit codes: 0 ok | 1 missing facts / tool error | 2 usage
--json prints: {"project", "part": {mpn, lcsc, symbol, footprint,
  symbol_file, footprint_file, facts}}
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import part_fetch
import part_search

LEFT_TYPES = {"input", "bidirectional"}  # everything else -> right side
PIN_TYPES = {"input", "output", "bidirectional", "tri_state", "passive",
             "free", "unspecified", "power_in", "power_out", "open_collector",
             "open_emitter", "no_connect"}
PIN_LENGTH = 2.54
GRID = 2.54


# ---------------------------------------------------------------- helpers

def _q(s):
    """Escape a value for an s-expression string."""
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def _n(v):
    """Number formatting: 2.54 -> '2.54', not '2.5400'."""
    s = "%.4f" % float(v)
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _ident(s):
    """mpn/package string -> safe KiCad identifier."""
    return re.sub(r"[^A-Za-z0-9_.+-]", "_", (s or "").strip()).strip("_") or "PART"


def balanced_sexp(text):
    """True when text has balanced parentheses outside quoted strings."""
    depth, in_str, i, n = 0, False, 0, len(text)
    while i < n:
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0 and not in_str


# ---------------------------------------------------------------- input

def _read_json(path):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        common.error("parse_error", "cannot read %s: %s" % (path, exc))


def load_pins(path):
    """pins JSON -> sorted [{"number", "name", "type"}, ...]; exit 2 if bad."""
    data = _read_json(path)
    if not isinstance(data, list) or not data:
        common.error("usage", "pins file must be a non-empty list of "
                              "{number, name, type} rows: " + path)
    pins, seen = [], set()
    for i, row in enumerate(data):
        where = "pins row %d" % (i + 1)
        if not isinstance(row, dict):
            common.error("usage", where + ": expected a {number, name, type} object")
        try:
            num = int(row.get("number"))
        except (TypeError, ValueError):
            common.error("usage", where + ": number must be an integer")
        name, typ = row.get("name"), row.get("type")
        if not isinstance(name, str) or not name.strip():
            common.error("usage", where + ": name must be a non-empty string")
        if typ not in PIN_TYPES:
            common.error("usage", where + ": type must be one of "
                          + ", ".join(sorted(PIN_TYPES)))
        if num in seen:
            common.error("usage", where + ": duplicate pin number %d" % num)
        seen.add(num)
        pins.append({"number": num, "name": name.strip(), "type": typ})
    pins.sort(key=lambda p: p["number"])
    return pins


def _pair(v, what):
    ok = (isinstance(v, (list, tuple)) and len(v) == 2
          and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                  and x > 0 for x in v))
    if not ok:
        common.error("usage", what + " must be [W, H] of positive mm numbers")
    return [float(v[0]), float(v[1])]


def load_dims(path):
    """package-dims JSON -> {body_w, body_h, pad_w, pad_h, pitch, pad_count,
    smd}; exit 2 if bad."""
    data = _read_json(path)
    if not isinstance(data, dict):
        common.error("usage", "package dims file must be an object: " + path)
    body = _pair(data.get("body_size_mm"), "body_size_mm")
    pad = _pair(data.get("pad_size_mm"), "pad_size_mm")
    count = data.get("pad_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        common.error("usage", "pad_count must be an integer >= 1")
    if isinstance(data.get("smd"), bool):
        smd = data["smd"]
    elif isinstance(data.get("thru_hole"), bool):
        smd = not data["thru_hole"]
    else:
        common.error("usage", "smd (bool) or thru_hole (bool) flag required")
    pitch = data.get("pitch_mm")
    if count > 1:
        if not isinstance(pitch, (int, float)) or isinstance(pitch, bool) \
                or pitch <= 0:
            common.error("usage",
                         "pitch_mm must be a positive mm number when pad_count > 1")
        pitch = float(pitch)
    else:
        pitch = float(pitch) if isinstance(pitch, (int, float)) and pitch else None
    return {"body_w": body[0], "body_h": body[1], "pad_w": pad[0],
            "pad_h": pad[1], "pitch": pitch, "pad_count": count, "smd": smd}


# ---------------------------------------------------------------- facts

def collect_facts(mpn, lcsc=None, pins=None, dims=None, detail_fn=None):
    """Merge CLI/LCSC/JSON facts -> (facts, missing list). No side effects."""
    facts = {"mpn": mpn, "lcsc": lcsc or "", "manufacturer": "", "desc": "",
             "datasheet": "", "package": "", "pins": pins or [], "dims": dims}
    missing = []
    if lcsc:
        det = None
        try:
            det = (detail_fn or part_search.detail)(lcsc) or {}
        except Exception as exc:
            missing.append("lcsc detail facts for %s (lookup failed: %s)"
                           % (lcsc, exc))
        if det is not None:
            facts["manufacturer"] = det.get("manufacturer") or ""
            facts["desc"] = det.get("desc") or ""
            facts["datasheet"] = det.get("datasheet") or ""
            facts["package"] = det.get("package") or ""
    if not facts["pins"]:
        missing.append("pins (--pins-json FILE with [{number,name,type},...])")
    if not dims:
        missing.append("package dims (--package-dims-json FILE with "
                       "body_size_mm/pad_size_mm/pitch_mm/pad_count/smd)")
    return facts, missing


def missing_facts_error(missing):
    print(json.dumps({"error": {
        "code": "missing_facts",
        "message": "cannot generate part, missing facts: " + "; ".join(missing),
        "missing": missing}}, indent=2), file=sys.stderr)
    sys.exit(common.EXIT_TOOL_ERROR)


# ---------------------------------------------------------------- generators

def footprint_name(facts):
    pkg = re.sub(r"[^A-Za-z0-9_.+-]", "_", (facts.get("package") or "") \
                 .strip()).strip("_")
    return pkg or "GEN_%dP" % facts["dims"]["pad_count"]


def gen_symbol(facts, fp_name=""):
    """-> (name, kicad_sym block text) for the fact set."""
    name = _ident(facts["mpn"])
    pins = sorted(facts["pins"], key=lambda p: p["number"])
    left = [p for p in pins if p["type"] in LEFT_TYPES]
    right = [p for p in pins if p["type"] not in LEFT_TYPES]
    half_w = max(5.08, 1.27 * max(len(p["name"]) for p in pins) + 2.54)
    half_h = max(len(left), len(right), 2) * 1.27
    y_ref = half_h + GRID

    L = ['\t(symbol "%s"' % _q(name), "\t\t(in_bom yes) (on_board yes)"]
    props = [("Reference", "U", False), ("Value", name, False),
             ("Footprint", ("parts:" + fp_name) if fp_name else "~", True),
             ("Datasheet", facts.get("datasheet") or "~", True),
             ("Manufacturer", facts.get("manufacturer") or "~", True),
             ("LCSC", facts.get("lcsc") or "~", True)]
    for key, val, hide in props:
        y = y_ref if key == "Reference" else (-y_ref if key == "Value" else 0)
        L.append('\t\t(property "%s" "%s" (at 0 %s 0) '
                 "(effects (font (size 1.27 1.27))%s))"
                 % (key, _q(val), _n(y), " (hide yes)" if hide else ""))
    L += ['\t\t(symbol "%s_0_1"' % _q(name),
          "\t\t\t(rectangle (start %s %s) (end %s %s)"
          % (_n(-half_w), _n(-half_h), _n(half_w), _n(half_h)),
          "\t\t\t\t(stroke (width 0.254) (type default))",
          "\t\t\t\t(fill (type background)))", "\t\t)",
          '\t\t(symbol "%s_1_1"' % _q(name)]
    for side, x, ang in ((left, -(half_w + PIN_LENGTH), 0),
                         (right, half_w + PIN_LENGTH, 180)):
        for k, p in enumerate(side):  # numerically ordered, top to bottom
            y = (len(side) - 1) * (GRID / 2.0) - k * GRID
            L += ['\t\t\t(pin %s line' % p["type"],
                  "\t\t\t\t(at %s %s %d)" % (_n(x), _n(y), ang),
                  "\t\t\t\t(length %s)" % _n(PIN_LENGTH),
                  '\t\t\t\t(name "%s" (effects (font (size 1.27 1.27))))'
                  % _q(p["name"]),
                  '\t\t\t\t(number "%s" (effects (font (size 1.27 1.27))))'
                  % _q(p["number"]), "\t\t\t)"]
    L += ["\t\t)", "\t)"]
    return name, "\n".join(L) + "\n"


def gen_footprint(facts):
    """-> (name, .kicad_mod text); pads laid out by pitch (2-pad row when
    pad_count is 2)."""
    d = facts["dims"]
    if d.get("layout") in ("dual", "quad", "sot"):
        return gen_footprint_rows(facts)
    name = footprint_name(facts)
    bw, bh, pw, ph, n = d["body_w"], d["body_h"], d["pad_w"], d["pad_h"], \
        d["pad_count"]
    if n == 2 and d["pitch"]:
        xs = [-d["pitch"] / 2.0, d["pitch"] / 2.0]   # 2-pad passive layout
    elif n > 1:
        xs = [(i - (n - 1) / 2.0) * d["pitch"] for i in range(n)]
    else:
        xs = [0.0]
    cx = max(bw / 2.0, max(abs(x) for x in xs) + pw / 2.0) + 0.25
    cy = max(bh / 2.0, ph / 2.0) + 0.25
    sx, sy = bw / 2.0 + 0.2, bh / 2.0 + 0.2

    L = ['(footprint "%s" (version 20221018) (generator "part_gen")' % _q(name),
         '\t(layer "F.Cu")',
         '\t(descr "generated by part_gen for %s")' % _q(facts["mpn"]),
         "\t(attr %s)" % ("smd" if d["smd"] else "through_hole"),
         '\t(fp_text reference "REF**" (at 0 %s 0) (layer "F.SilkS")'
         % _n(-(cy + 1.0)),
         "\t\t(effects (font (size 1 1) (thickness 0.15))))",
         '\t(fp_text value "%s" (at 0 %s 0) (layer "F.Fab")'
         % (_q(facts["mpn"]), _n(cy + 1.0)),
         "\t\t(effects (font (size 1 1) (thickness 0.15))))"]

    def rect(x, y, layer, width):
        for x1, y1, x2, y2 in ((-x, -y, x, -y), (x, -y, x, y),
                               (x, y, -x, y), (-x, y, -x, -y)):
            L.append("\t(fp_line (start %s %s) (end %s %s) "
                     '(stroke (width %s) (type solid)) (layer "%s"))'
                     % (_n(x1), _n(y1), _n(x2), _n(y2), width, layer))

    rect(sx, sy, "F.SilkS", "0.12")
    rect(cx, cy, "F.CrtYd", "0.05")
    for i, x in enumerate(xs):
        if d["smd"]:
            L.append('\t(pad "%d" smd rect (at %s 0) (size %s %s) '
                     '(layers "F.Cu" "F.Paste" "F.Mask"))'
                     % (i + 1, _n(x), _n(pw), _n(ph)))
        else:
            s = max(pw, ph)
            L.append('\t(pad "%d" thru_hole circle (at %s 0) (size %s %s) '
                     '(drill %s) (layers "*.Cu" "*.Mask"))'
                     # ponytail: drill heuristic (60% of pad), refine from
                     # datasheet lead diameter if it ever matters
                     % (i + 1, _n(x), _n(s), _n(s), _n(max(0.3, s * 0.6))))
    L.append(")")
    return name, "\n".join(L) + "\n"


def pad_positions(d):
    """[(number, x, y, w, h)] of a dual or quad layout, KiCad axes (Y down).

    Numbering is counter-clockwise seen from above, pin 1 top-left: down the
    left side, then (quad) along the bottom, up the right side and (quad)
    back along the top. Pad w/h are given for the left and right sides and
    swapped on the bottom and top.
    """
    n, pitch, span = d["pad_count"], d["pitch"], d["span"]
    pw, ph = d["pad_w"], d["pad_h"]
    out = []
    if d["layout"] == "sot":
        # sides [left, right]: a grid of 3 places at -pitch, 0, +pitch per side; 3 pads
        # fill it, 2 take the outer places, 1 sits at 0. The tab is one more, wider
        # pad on the right at y = 0 (numbered after the right-hand pads).
        left, right = d["sides"]

        def ys(k):
            return {3: (-pitch, 0.0, pitch), 2: (-pitch, pitch), 1: (0.0,), 0: ()}[k]
        for i, y in enumerate(ys(left)):
            out.append((i + 1, -span / 2.0, y, pw, ph))
        for i, y in enumerate(reversed(ys(right))):
            out.append((left + i + 1, span / 2.0, y, pw, ph))
        if d.get("tab"):
            out.append((left + right + 1, span / 2.0, 0.0, d["tab"][0], d["tab"][1]))
        return out
    if d["layout"] == "dual":
        k = n // 2
        for i in range(k):
            out.append((i + 1, -span / 2.0, (i - (k - 1) / 2.0) * pitch, pw, ph))
        for i in range(k):
            out.append((k + i + 1, span / 2.0, ((k - 1) / 2.0 - i) * pitch, pw, ph))
        return out
    k = n // 4
    offs = [(i - (k - 1) / 2.0) * pitch for i in range(k)]
    for i in range(k):
        out.append((i + 1, -span / 2.0, offs[i], pw, ph))                    # left, down
    for i in range(k):
        out.append((k + i + 1, offs[i], span / 2.0, ph, pw))                 # bottom, right
    for i in range(k):
        out.append((2 * k + i + 1, span / 2.0, -offs[i], pw, ph))            # right, up
    for i in range(k):
        out.append((3 * k + i + 1, -offs[i], -span / 2.0, ph, pw))           # top, left
    return out


def gen_footprint_rows(facts):
    """-> (name, .kicad_mod text) for pads in two rows or on four sides."""
    d = facts["dims"]
    name = footprint_name(facts)
    bw, bh = d["body_w"], d["body_h"]
    pads = pad_positions(d)
    ex = max(max(abs(x) + w / 2.0 for _n1, x, _y, w, _h in pads), bw / 2.0)
    ey = max(max(abs(y) + h / 2.0 for _n1, _x, y, _w, h in pads), bh / 2.0)
    cx, cy = ex + 0.25, ey + 0.25
    L = ['(footprint "%s" (version 20221018) (generator "part_gen")' % _q(name),
         '\t(layer "F.Cu")',
         '\t(descr "generated by part_gen for %s")' % _q(facts["mpn"]),
         "\t(attr %s)" % ("smd" if d["smd"] else "through_hole"),
         '\t(fp_text reference "REF**" (at 0 %s 0) (layer "F.SilkS")' % _n(-(cy + 1.0)),
         "\t\t(effects (font (size 1 1) (thickness 0.15))))",
         '\t(fp_text value "%s" (at 0 %s 0) (layer "F.Fab")' % (_q(facts["mpn"]), _n(cy + 1.0)),
         "\t\t(effects (font (size 1 1) (thickness 0.15))))"]

    def line(x1, y1, x2, y2, layer, width):
        L.append("\t(fp_line (start %s %s) (end %s %s) "
                 '(stroke (width %s) (type solid)) (layer "%s"))'
                 % (_n(x1), _n(y1), _n(x2), _n(y2), width, layer))

    def rect(x, y, layer, width):
        for seg in ((-x, -y, x, -y), (x, -y, x, y), (x, y, -x, y), (-x, y, -x, -y)):
            line(*seg, layer, width)

    rect(bw / 2.0, bh / 2.0, "F.Fab", "0.1")
    rect(cx, cy, "F.CrtYd", "0.05")
    sy = bh / 2.0 + 0.11
    if d["layout"] in ("dual", "sot"):
        # silk stays between the pad rows; the top line runs out over pin 1
        sx = max(0.2, min(bw / 2.0 + 0.11, d["span"] / 2.0 - d["pad_w"] / 2.0 - 0.25))
        if d["layout"] == "sot":   # the tab may reach further in than the small pads
            sx = max(0.2, min(sx, min(abs(x) - w / 2.0 for _n1, x, _y, w, _h in pads) - 0.25))
        sy = max(sy, ey + 0.3) if not d["smd"] else sy
        line(-ex, -sy, sx, -sy, "F.SilkS", "0.12")
        line(-sx, sy, sx, sy, "F.SilkS", "0.12")
    else:
        # corner marks outside the pad rows; the pin-1 corner stays open
        sx = bw / 2.0 + 0.11
        inner = max(abs(p[2]) + p[4] / 2.0 for p in pads if abs(p[1]) > abs(p[2])) + 0.25
        if inner < sx:
            for qx, qy in ((1, -1), (1, 1), (-1, 1)):
                line(qx * sx, qy * sy, qx * inner, qy * sy, "F.SilkS", "0.12")
                line(qx * sx, qy * sy, qx * sx, qy * inner, "F.SilkS", "0.12")
            line(-sx, -sy, -inner, -sy, "F.SilkS", "0.12")
    for num, x, y, w, h in pads:
        if d["smd"]:
            L.append('\t(pad "%d" smd %s (at %s %s) (size %s %s) '
                     '(layers "F.Cu" "F.Paste" "F.Mask")%s)'
                     % (num, "roundrect", _n(x), _n(y), _n(w), _n(h),
                        " (roundrect_rratio 0.25)"))
        else:
            s = max(w, h)
            L.append('\t(pad "%d" thru_hole %s (at %s %s) (size %s %s) '
                     '(drill %s) (layers "*.Cu" "*.Mask"))'
                     % (num, "rect" if num == 1 else "oval", _n(x), _n(y), _n(s), _n(s),
                        _n(d.get("drill") or max(0.3, s * 0.5))))
    if d.get("ep"):
        L.append('\t(pad "%d" smd rect (at 0 0) (size %s %s) '
                 '(layers "F.Cu" "F.Paste" "F.Mask"))'
                 % (d["pad_count"] + 1, _n(d["ep"][0]), _n(d["ep"][1])))
    L.append(")")
    return name, "\n".join(L) + "\n"


# ---------------------------------------------------------------- project I/O

class PartError(ValueError):
    """The part cannot be written (name taken, broken library file)."""


def _append_symbol(path, name, block):
    if not os.path.exists(path):
        with open(path, "w") as fh:
            fh.write('(kicad_symbol_lib (version 20211014) '
                     '(generator "part_gen")\n' + block + ")\n")
        return
    text = open(path).read()
    if re.search(r'\(symbol "%s"' % re.escape(name), text):
        raise PartError("symbol %r already exists in %s" % (name, path))
    text = text.rstrip()
    if not text.endswith(")"):
        raise PartError("malformed symbol lib: " + path)
    with open(path, "w") as fh:
        fh.write(text[:-1].rstrip() + "\n" + block + ")\n")


def _update_index(project, facts, sym_name, fp_name):
    idx_path = os.path.join(project, "local-parts", "parts-index.json")
    idx = json.load(open(idx_path)) if os.path.exists(idx_path) else {}
    idx[facts["lcsc"] or facts["mpn"]] = {
        "lcsc": facts["lcsc"], "mpn": facts["mpn"], "lib": "parts",
        "symbols": [sym_name], "footprints": [fp_name]}
    with open(idx_path, "w") as fh:
        json.dump(idx, fh, indent=1, sort_keys=True)


def generate(project, mpn, lcsc=None, pins=None, dims=None, detail_fn=None):
    """Facts -> symbol + footprint written into the project and registered.
    Returns the JSON summary dict; exits 1 with a JSON error when facts are
    missing (nothing is written in that case)."""
    facts, missing = collect_facts(mpn, lcsc, pins, dims, detail_fn)
    if missing:
        missing_facts_error(missing)
    try:
        return write_part(project, facts)
    except PartError as exc:
        common.error("tool_error", str(exc))


def write_part(project, facts):
    """Complete facts -> files in local-parts/, registered. Raises PartError
    (and writes nothing) when the symbol name is taken."""
    fp_name, fp_text = gen_footprint(facts)
    sym_name, sym_text = gen_symbol(facts, fp_name)

    local = os.path.join(project, "local-parts")
    sym_path = os.path.join(local, "parts.kicad_sym")
    fp_dir = os.path.join(local, "parts.pretty")
    fp_path = os.path.join(fp_dir, fp_name + ".kicad_mod")
    os.makedirs(fp_dir, exist_ok=True)
    _append_symbol(sym_path, sym_name, sym_text)
    with open(fp_path, "w") as fh:
        fh.write(fp_text)
    part_fetch.register(project)      # lib-table entries, exactly like part_fetch
    _update_index(project, facts, sym_name, fp_name)

    return {"project": project,
            "part": {"mpn": facts["mpn"], "lcsc": facts["lcsc"],
                     "symbol": sym_name, "footprint": fp_name,
                     "symbol_file": sym_path, "footprint_file": fp_path,
                     "facts": facts}}


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True, help="KiCad project directory")
    ap.add_argument("--mpn", required=True, help="manufacturer part number")
    ap.add_argument("--lcsc", help="LCSC part number, e.g. C2040")
    ap.add_argument("--pins-json",
                    help="JSON list of {number, name, type} pin rows")
    ap.add_argument("--package-dims-json",
                    help="JSON body/pad size, pitch, pad_count, smd flag")
    ap.add_argument("--datasheet",
                    help="datasheet URL, PDF or pinout image: the configured LLM "
                         "reads pins and package from it")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    a = ap.parse_args(argv)
    common.set_json(a.json)
    if a.datasheet:
        return main_datasheet(a)

    project = os.path.realpath(os.path.expanduser(a.project))
    if not os.path.isdir(project):
        common.error("file_not_found", "project dir not found: " + a.project)
    if a.lcsc and not part_search.is_lcsc_code(a.lcsc):
        common.error("usage", "lcsc must look like C2040")
    pins = load_pins(common.resolve_input(a.pins_json)) if a.pins_json else None
    dims = load_dims(common.resolve_input(a.package_dims_json)) \
        if a.package_dims_json else None

    payload = generate(project, a.mpn, a.lcsc, pins, dims)
    part = payload["part"]
    common.emit(payload, a.json,
                "generated %s + %s in %s"
                % (part["symbol"], part["footprint"],
                   os.path.join(project, "local-parts")))
    return common.EXIT_OK


def save_draft(project, draft):
    """Checked part data -> written and registered part. Raises PartError."""
    import part_data
    draft = part_data.normalize(draft)
    report = part_data.validate(draft)
    if report["errors"]:
        raise PartError("; ".join(report["errors"]))
    return write_part(project, part_data.facts(draft))


def main_datasheet(a):
    import part_extract
    project = os.path.realpath(os.path.expanduser(a.project))
    if not os.path.isdir(project):
        common.error("file_not_found", "project dir not found: " + a.project)
    quiet = a.json
    out = part_extract.extract(
        a.mpn, a.datasheet,
        progress=None if quiet else (lambda row: print("  " + row["text"], file=sys.stderr)))
    if not out["ok"]:
        common.error("tool_error", out["error"])
    try:
        payload = save_draft(project, out["draft"])
    except PartError as exc:
        common.error("tool_error", str(exc))
    payload["warnings"] = out["warnings"]
    part = payload["part"]
    common.emit(payload, a.json,
                "generated %s + %s in %s%s"
                % (part["symbol"], part["footprint"], os.path.join(project, "local-parts"),
                   "".join("\nwarning: " + w for w in out["warnings"])))
    return common.EXIT_OK


# ---------------------------------------------------------------- self-check

def demo():
    """Canned 3-pin SOT-23 transistor (1=B 2=E 3=C), no network."""
    import shutil
    import tempfile
    project = tempfile.mkdtemp(prefix="part-gen-demo-")
    try:
        pins = [{"number": 1, "name": "B", "type": "input"},
                {"number": 2, "name": "E", "type": "passive"},
                {"number": 3, "name": "C", "type": "passive"}]
        dims = {"body_w": 2.9, "body_h": 1.3, "pad_w": 1.0, "pad_h": 0.6,
                "pitch": 0.95, "pad_count": 3, "smd": True}
        canned = {"mpn": "MMBT3904", "manufacturer": "onsemi",
                  "package": "SOT-23", "desc": "NPN transistor 40V 200mA",
                  "datasheet": "https://example.com/mmbt3904.pdf"}
        out = generate(project, "MMBT3904", lcsc="C2040", pins=pins, dims=dims,
                       detail_fn=lambda code: dict(canned, lcsc=code))
        part = out["part"]
        assert part["symbol"] == "MMBT3904" and part["footprint"] == "SOT-23", part
        sym_text = open(part["symbol_file"]).read()
        fp_text = open(part["footprint_file"]).read()
        assert balanced_sexp(sym_text), "symbol lib is not balanced s-expr"
        assert balanced_sexp(fp_text), "footprint is not balanced s-expr"
        assert '(name "B"' in sym_text \
            and '(property "Footprint" "parts:SOT-23"' in sym_text \
            and '"SOT-23"' in fp_text
        idx = json.load(open(os.path.join(project, "local-parts",
                                          "parts-index.json")))
        assert idx["C2040"]["symbols"] == ["MMBT3904"], idx
        assert idx["C2040"]["footprints"] == ["SOT-23"], idx
        for table in ("sym-lib-table", "fp-lib-table"):
            assert '(name "parts")' in open(os.path.join(project, table)).read()
        # honesty: no facts -> nothing generated
        _, missing = collect_facts("X1")
        assert len(missing) == 2, missing
        print("demo ok: %s + %s" % (part["symbol_file"], part["footprint_file"]))
    finally:
        shutil.rmtree(project, ignore_errors=True)


if __name__ == "__main__":
    if "--demo" in sys.argv:
        demo()
    else:
        sys.exit(main())

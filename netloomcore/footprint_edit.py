"""Library footprints as editable descriptions.

    describe(node)       (footprint ...) node -> description (JSON-able)
    build(desc, base)    description -> (footprint ...) node; texts, models
                         and shapes the description does not carry come
                         from `base`
    check(desc)          findings: no courtyard, overlapping pads, silk on pads
    grid_array / circular_array      pad positions and numbers
    generate(kind, ...)  chip, SOIC, BGA and named-package (PACKAGES) land patterns
    load / save          one .kicad_mod in a .pretty folder

A description (mm, KiCad axes: Y down):

    {"name", "descr", "tags", "attr": "smd" | "through_hole",
     "pads": [{"number", "type", "shape", "at": [x, y], "angle",
               "size": [w, h], "drill", "layers": [...], "rratio",
               "zone_connect", "property"}],
     "graphics": [{"kind": "line", "a", "b", "layer", "width"},
                  {"kind": "rect", "a", "b", "layer", "width", "fill"},
                  {"kind": "circle", "c", "r", "layer", "width", "fill"},
                  {"kind": "poly", "pts", "layer", "width", "fill"}],
     "kept": n}

A pad of a custom shape and arcs / curves are kept from `base` untouched
(`kept` counts them).

The generator's numbers are IPC-7351-style nominal land patterns written
down here; they are not copied from a library.
"""

import copy
import math
import os
import re

from . import sexpr as ks

PAD_TYPES = ("smd", "thru_hole", "np_thru_hole", "connect")
PAD_SHAPES = ("rect", "roundrect", "circle", "oval")
PAD_PROPS = ("", "pad_prop_bga", "pad_prop_fiducial_glob", "pad_prop_fiducial_loc",
             "pad_prop_testpoint", "pad_prop_heatsink", "pad_prop_castellated")
ZONE_CONNECT = (None, 0, 1, 2, 3)      # inherit | none | thermal relief | solid | THT thermal
SMD_LAYERS = ["F.Cu", "F.Paste", "F.Mask"]
THT_LAYERS = ["*.Cu", "*.Mask"]
LAYER_RE = re.compile(r"[A-Za-z0-9*.&]{1,24}")
NAME_RE = re.compile(r"[A-Za-z0-9_.+\-]{1,80}")
BGA_ROWS = "ABCDEFGHJKLMNPRTUVWY"     # JEDEC row letters: no I O Q S X Z
MAX_PADS = 2500
MAX_GRAPHICS = 2000
SILK = ("F.SilkS", "B.SilkS")
COURTYARD = ("F.CrtYd", "B.CrtYd")


class FootprintError(ValueError):
    """A description, a request or a file that cannot be used."""


def _q(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def _n(value):
    return ks.fmt_num(round(float(value), 4))


def _f(text, default=0.0):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _xy(node, default=(0.0, 0.0)):
    if node is None:
        return list(default)
    vals = [a.text for a in node[1:] if isinstance(a, ks.Atom)]
    return [_f(vals[0]) if vals else 0.0, _f(vals[1]) if len(vals) > 1 else 0.0]


def _layer(node):
    value = ks.value(node, "layer")
    return ks.unescape(value) if value else ""


def _width(node):
    stroke = ks.child(node, "stroke")
    if stroke is not None:
        return _f(ks.value(stroke, "width"), 0.12)
    return _f(ks.value(node, "width"), 0.12)


def _filled(node):
    fill = ks.child(node, "fill")
    if fill is None:
        return False
    vals = [a.text for a in fill[1:] if isinstance(a, ks.Atom)]
    return (vals[0] if vals else ks.value(fill, "type", "none")) in ("solid", "yes")


# ---- node -> description ---------------------------------------------------- #

def _pad(node):
    """An editable pad, or None when it must be kept as it is."""
    atoms = [a.text for a in node[1:] if isinstance(a, ks.Atom)]
    if len(atoms) < 3 or atoms[1] not in PAD_TYPES or atoms[2] not in PAD_SHAPES:
        return None
    if ks.child(node, "primitives") is not None or ks.child(node, "padstack") is not None:
        return None
    at = ks.child(node, "at")
    at_vals = [a.text for a in at[1:] if isinstance(a, ks.Atom)] if at is not None else []
    drill_node = ks.child(node, "drill")
    drill = None
    if drill_node is not None:
        vals = [a.text for a in drill_node[1:] if isinstance(a, ks.Atom)]
        if vals and vals[0] == "oval":
            return None                         # slots are kept
        drill = _f(vals[0]) if vals else None
    layers = ks.child(node, "layers")
    zone = ks.value(node, "zone_connect")
    return {"number": ks.unescape(atoms[0]), "type": atoms[1], "shape": atoms[2],
            "at": [_f(at_vals[0]) if at_vals else 0.0, _f(at_vals[1]) if len(at_vals) > 1 else 0.0],
            "angle": _f(at_vals[2]) if len(at_vals) > 2 else 0.0,
            "size": _xy(ks.child(node, "size"), (1.0, 1.0)), "drill": drill,
            "layers": [ks.unescape(a.text) for a in layers[1:] if isinstance(a, ks.Atom)]
            if layers is not None else [],
            "rratio": _f(ks.value(node, "roundrect_rratio"), 0.25),
            "zone_connect": int(_f(zone)) if zone is not None else None,
            "property": ks.value(node, "property") or ""}


def _graphic(node):
    head = node.head
    base = {"layer": _layer(node), "width": _width(node)}
    if head == "fp_line":
        return dict(base, kind="line", a=_xy(ks.child(node, "start")), b=_xy(ks.child(node, "end")))
    if head == "fp_rect":
        return dict(base, kind="rect", a=_xy(ks.child(node, "start")), b=_xy(ks.child(node, "end")),
                    fill=_filled(node))
    if head == "fp_circle":
        c, e = _xy(ks.child(node, "center")), _xy(ks.child(node, "end"))
        return dict(base, kind="circle", c=c, r=round(math.hypot(e[0] - c[0], e[1] - c[1]), 4),
                    fill=_filled(node))
    if head == "fp_poly":
        pts = ks.child(node, "pts")
        if pts is None or any(isinstance(p, ks.Node) and p.head != "xy" for p in pts[1:]):
            return None                         # arcs inside the outline: kept
        return dict(base, kind="poly", pts=[_xy(p) for p in ks.children(pts, "xy")],
                    fill=_filled(node))
    return None


EDITABLE_HEADS = ("pad", "fp_line", "fp_rect", "fp_circle", "fp_poly")


def describe(node):
    name = ks.unescape(node[1].text).split(":", 1)[-1]
    attr = ks.child(node, "attr")
    attrs = [a.text for a in attr[1:] if isinstance(a, ks.Atom)] if attr is not None else []
    desc = {"name": name, "descr": ks.unescape(ks.value(node, "descr") or ""),
            "tags": ks.unescape(ks.value(node, "tags") or ""),
            "attr": "smd" if "smd" in attrs else "through_hole" if "through_hole" in attrs else "",
            "pads": [], "graphics": [], "kept": 0}
    for item in node[1:]:
        if not isinstance(item, ks.Node):
            continue
        if item.head == "pad":
            pad = _pad(item)
            if pad is None:
                desc["kept"] += 1
            else:
                desc["pads"].append(pad)
        elif item.head in EDITABLE_HEADS:
            g = _graphic(item)
            if g is None:
                desc["kept"] += 1
            else:
                desc["graphics"].append(g)
        elif item.head in ("fp_arc", "fp_curve"):
            desc["kept"] += 1
    return desc


# ---- description checks ----------------------------------------------------- #

def _num(value, what, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise FootprintError("%s must be a number from %s to %s" % (what, low, high))
    return float(value)


def _pt(value, what):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise FootprintError("%s must be [x, y] in mm" % what)
    return [_num(value[0], what, -1000, 1000), _num(value[1], what, -1000, 1000)]


def clean_pad(pad, what="pad"):
    if not isinstance(pad, dict):
        raise FootprintError("%s must be an object" % what)
    number = pad.get("number", "")
    if not isinstance(number, str) or len(number) > 12:
        raise FootprintError("%s: number must be a short text" % what)
    kind, shape = pad.get("type", "smd"), pad.get("shape", "rect")
    if kind not in PAD_TYPES:
        raise FootprintError("%s: type must be one of: %s" % (what, ", ".join(PAD_TYPES)))
    if shape not in PAD_SHAPES:
        raise FootprintError("%s: shape must be one of: %s" % (what, ", ".join(PAD_SHAPES)))
    size = pad.get("size")
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        raise FootprintError("%s: size must be [w, h] in mm" % what)
    size = [_num(size[0], what + ": size", 0.01, 200), _num(size[1], what + ": size", 0.01, 200)]
    drill = pad.get("drill")
    holed = kind in ("thru_hole", "np_thru_hole")
    if holed:
        drill = _num(drill if drill is not None else min(size) * 0.6, what + ": drill", 0.05, 100)
        if kind == "thru_hole" and drill >= min(size):
            raise FootprintError("%s: the drill (%s mm) must be smaller than the pad"
                                 % (what, _n(drill)))
    else:
        drill = None
    layers = pad.get("layers") or (THT_LAYERS if holed else SMD_LAYERS)
    if not isinstance(layers, list) or not layers or len(layers) > 12 \
            or not all(isinstance(l, str) and LAYER_RE.fullmatch(l) for l in layers):
        raise FootprintError("%s: layers must be layer names" % what)
    zone = pad.get("zone_connect")
    if zone not in ZONE_CONNECT or isinstance(zone, bool):
        raise FootprintError("%s: zone_connect must be empty, 0, 1, 2 or 3" % what)
    prop = pad.get("property") or ""
    if prop not in PAD_PROPS:
        raise FootprintError("%s: property must be one of: %s" % (what, ", ".join(PAD_PROPS[1:])))
    return {"number": number.strip(), "type": kind, "shape": shape,
            "at": _pt(pad.get("at"), what + ": at"),
            "angle": _num(pad.get("angle", 0), what + ": angle", -360, 360) % 360,
            "size": size, "drill": drill, "layers": list(layers),
            "rratio": _num(pad.get("rratio", 0.25), what + ": rratio", 0, 0.5),
            "zone_connect": zone, "property": prop}


def clean(desc):
    """A validated copy of a description; FootprintError names what is wrong."""
    if not isinstance(desc, dict):
        raise FootprintError("footprint must be an object")
    name = desc.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise FootprintError("name: letters, digits and _ . + - only (1 to 80 characters)")
    pads, graphics = desc.get("pads") or [], desc.get("graphics") or []
    if not isinstance(pads, list) or len(pads) > MAX_PADS:
        raise FootprintError("pads must be a list (at most %d)" % MAX_PADS)
    if not isinstance(graphics, list) or len(graphics) > MAX_GRAPHICS:
        raise FootprintError("graphics must be a list (at most %d)" % MAX_GRAPHICS)
    attr = desc.get("attr") or ""
    if attr not in ("", "smd", "through_hole"):
        raise FootprintError("attr must be smd or through_hole")
    out = {"name": name, "descr": str(desc.get("descr") or "")[:300],
           "tags": str(desc.get("tags") or "")[:200], "attr": attr,
           "pads": [clean_pad(p, "pad %d" % (i + 1)) for i, p in enumerate(pads)],
           "graphics": []}
    for i, g in enumerate(graphics):
        what = "graphic %d" % (i + 1)
        if not isinstance(g, dict):
            raise FootprintError("%s must be an object" % what)
        layer = g.get("layer")
        if not isinstance(layer, str) or not LAYER_RE.fullmatch(layer):
            raise FootprintError("%s: layer must be a layer name" % what)
        row = {"kind": g.get("kind"), "layer": layer,
               "width": _num(g.get("width", 0.12), what + ": width", 0, 5)}
        if row["kind"] in ("line", "rect"):
            row.update(a=_pt(g.get("a"), what + ": a"), b=_pt(g.get("b"), what + ": b"))
        elif row["kind"] == "circle":
            row.update(c=_pt(g.get("c"), what + ": c"), r=_num(g.get("r"), what + ": r", 0.01, 500))
        elif row["kind"] == "poly":
            pts = g.get("pts")
            if not isinstance(pts, list) or not 2 <= len(pts) <= 400:
                raise FootprintError("%s: a polygon has 2 to 400 points" % what)
            row["pts"] = [_pt(p, what + ": point") for p in pts]
        else:
            raise FootprintError("%s: kind must be line, rect, circle or poly" % what)
        if row["kind"] != "line":
            row["fill"] = bool(g.get("fill"))
        out["graphics"].append(row)
    return out


def pad_box(pad):
    """[x0, y0, x1, y1] of a pad (axis-aligned; a rotated pad gets its outer box)."""
    w, h = pad["size"]
    a = math.radians(pad.get("angle") or 0)
    bw = abs(w * math.cos(a)) + abs(h * math.sin(a))
    bh = abs(w * math.sin(a)) + abs(h * math.cos(a))
    x, y = pad["at"]
    return [x - bw / 2, y - bh / 2, x + bw / 2, y + bh / 2]


def _sides(layers):
    """{"F", "B"} of the copper sides a layer list names."""
    out = set()
    for layer in layers:
        if layer in ("*.Cu", "F&B.Cu"):
            out |= {"F", "B"}
        elif layer.endswith(".Cu") and layer[0] in "FB":
            out.add(layer[0])
    return out


def _graphic_box(g):
    half = g["width"] / 2.0
    if g["kind"] == "circle":
        return [g["c"][0] - g["r"] - half, g["c"][1] - g["r"] - half,
                g["c"][0] + g["r"] + half, g["c"][1] + g["r"] + half]
    pts = g["pts"] if g["kind"] == "poly" else [g["a"], g["b"]]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half]


def _segments(g):
    if g["kind"] == "line":
        return [(g["a"], g["b"])]
    if g["kind"] == "rect":
        (x0, y0), (x1, y1) = g["a"], g["b"]
        c = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        return [(c[i], c[(i + 1) % 4]) for i in range(4)]
    if g["kind"] == "poly":
        pts = g["pts"]
        return [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]
    n = 24
    pts = [[g["c"][0] + g["r"] * math.cos(2 * math.pi * i / n),
            g["c"][1] + g["r"] * math.sin(2 * math.pi * i / n)] for i in range(n)]
    return [(pts[i], pts[(i + 1) % n]) for i in range(n)]


def _seg_hits_box(a, b, box):
    """Does segment a-b touch the box? (Liang-Barsky clip)"""
    x0, y0, x1, y1 = box
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def check(desc):
    """[{"level": "error" | "warning", "code", "text", "pads": [indexes]}]."""
    out = []
    pads, graphics = desc.get("pads") or [], desc.get("graphics") or []
    if not any(g["layer"] in COURTYARD for g in graphics):
        out.append({"level": "error", "code": "no-courtyard",
                    "text": "the footprint has no courtyard (F.CrtYd or B.CrtYd outline)",
                    "pads": []})
    boxes = [pad_box(p) for p in pads]
    sides = [_sides(p["layers"]) for p in pads]
    order = sorted(range(len(pads)), key=lambda i: boxes[i][0])
    for n, i in enumerate(order):
        for j in order[n + 1:]:
            if boxes[j][0] >= boxes[i][2] - 1e-6:
                break
            if pads[i]["number"] == pads[j]["number"] and pads[i]["number"]:
                continue                        # one net: allowed to touch
            if not sides[i] & sides[j]:
                continue
            if boxes[i][1] < boxes[j][3] - 1e-6 and boxes[j][1] < boxes[i][3] - 1e-6:
                a, b = sorted((i, j))
                out.append({"level": "error", "code": "pad-overlap",
                            "text": "pads %s and %s overlap"
                                    % (pads[a]["number"] or "(no number)",
                                       pads[b]["number"] or "(no number)"),
                            "pads": [a, b]})
    hit = set()
    for g in graphics:
        if g["layer"] not in SILK:
            continue
        side = g["layer"][0]
        half = g["width"] / 2.0
        gbox = _graphic_box(g)
        for i, pad in enumerate(pads):
            if i in hit or side not in sides[i]:
                continue
            box = [boxes[i][0] - half, boxes[i][1] - half, boxes[i][2] + half, boxes[i][3] + half]
            if gbox[0] > box[2] or gbox[2] < box[0] or gbox[1] > box[3] or gbox[3] < box[1]:
                continue
            if any(_seg_hits_box(a, b, box) for a, b in _segments(g)):
                hit.add(i)
    if hit:
        numbers = [pads[i]["number"] or "(no number)" for i in sorted(hit)]
        out.append({"level": "warning", "code": "silk-on-pad",
                    "text": "silkscreen runs over pad%s %s"
                            % ("" if len(numbers) == 1 else "s",
                               ", ".join(numbers[:8]) + (" …" if len(numbers) > 8 else "")),
                    "pads": sorted(hit)})
    if not pads:
        out.append({"level": "warning", "code": "no-pads", "text": "the footprint has no pads",
                    "pads": []})
    return out


# ---- description -> node ---------------------------------------------------- #

def _pad_text(p):
    extra = ""
    if p["drill"] is not None:
        extra += " (drill %s)" % _n(p["drill"])
    if p["property"]:
        extra += " (property %s)" % p["property"]
    extra += " (layers %s)" % " ".join('"%s"' % _q(l) for l in p["layers"])
    if p["shape"] == "roundrect":
        extra += " (roundrect_rratio %s)" % _n(p["rratio"])
    if p["zone_connect"] is not None:
        extra += " (zone_connect %d)" % p["zone_connect"]
    at = "%s %s" % (_n(p["at"][0]), _n(p["at"][1]))
    if p["angle"]:
        at += " " + _n(p["angle"])
    return ('(pad "%s" %s %s (at %s) (size %s %s)%s)'
            % (_q(p["number"]), p["type"], p["shape"], at, _n(p["size"][0]), _n(p["size"][1]), extra))


def _graphic_text(g):
    tail = '(stroke (width %s) (type solid))%s (layer "%s")' % (
        _n(g["width"]),
        "" if g["kind"] == "line" else " (fill %s)" % ("yes" if g.get("fill") else "no"),
        _q(g["layer"]))
    if g["kind"] == "line":
        return "(fp_line (start %s %s) (end %s %s) %s)" % (
            _n(g["a"][0]), _n(g["a"][1]), _n(g["b"][0]), _n(g["b"][1]), tail)
    if g["kind"] == "rect":
        return "(fp_rect (start %s %s) (end %s %s) %s)" % (
            _n(g["a"][0]), _n(g["a"][1]), _n(g["b"][0]), _n(g["b"][1]), tail)
    if g["kind"] == "circle":
        return "(fp_circle (center %s %s) (end %s %s) %s)" % (
            _n(g["c"][0]), _n(g["c"][1]), _n(g["c"][0] + g["r"]), _n(g["c"][1]), tail)
    return "(fp_poly (pts %s) %s)" % (
        " ".join("(xy %s %s)" % (_n(x), _n(y)) for x, y in g["pts"]), tail)


def extent(desc):
    """[x0, y0, x1, y1] of pads and graphics ([-1,-1,1,1] when empty)."""
    boxes = [pad_box(p) for p in desc["pads"]] + [_graphic_box(g) for g in desc["graphics"]]
    if not boxes:
        return [-1.0, -1.0, 1.0, 1.0]
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def build(desc, base=None):
    """A (footprint "NAME" ...) node of a cleaned description."""
    desc = clean(desc)
    name = desc["name"]
    box = extent(desc)
    head = ['(footprint "%s" (version 20241229) (generator "netloom") (generator_version "9.0")'
            % _q(name), '(layer "F.Cu")']
    if desc["descr"]:
        head.append('(descr "%s")' % _q(desc["descr"]))
    if desc["tags"]:
        head.append('(tags "%s")' % _q(desc["tags"]))
    node = ks.parse(" ".join(head) + ")")
    kept_texts = False
    if base is not None:
        for item in base[1:]:
            if isinstance(item, ks.Node) and item.head in ("property", "fp_text"):
                node.append(copy.deepcopy(item))
                kept_texts = True
    if not kept_texts:
        for key, value, y, layer in (("Reference", "REF**", box[1] - 1.2, "F.SilkS"),
                                     ("Value", name, box[3] + 1.2, "F.Fab")):
            node.append(ks.parse(
                '(property "%s" "%s" (at 0 %s 0) (layer "%s") '
                "(effects (font (size 1 1) (thickness 0.15))))" % (key, _q(value), _n(y), layer)))
    attr = desc["attr"] or ("through_hole" if any(p["type"] == "thru_hole" for p in desc["pads"])
                            else "smd")
    node.append(ks.parse("(attr %s)" % attr))
    for g in desc["graphics"]:
        node.append(ks.parse(_graphic_text(g)))
    if base is not None:
        for item in base[1:]:
            if not isinstance(item, ks.Node):
                continue
            if item.head in ("fp_arc", "fp_curve", "fp_text_box", "zone", "group") \
                    or (item.head in EDITABLE_HEADS and item.head != "pad" and _graphic(item) is None):
                node.append(copy.deepcopy(item))
    for p in desc["pads"]:
        node.append(ks.parse(_pad_text(p)))
    if base is not None:
        for item in base[1:]:
            if isinstance(item, ks.Node) and (
                    (item.head == "pad" and _pad(item) is None)
                    or item.head in ("model", "embedded_fonts")):
                node.append(copy.deepcopy(item))
    return node


# ---- pad arrays ------------------------------------------------------------- #

def row_label(index):
    """JEDEC row letters: A..Y without I O Q S X Z, then AA, AB, ..."""
    n = len(BGA_ROWS)
    if index < n:
        return BGA_ROWS[index]
    return BGA_ROWS[index // n - 1] + BGA_ROWS[index % n]


def grid_array(rows, cols, pitch_x, pitch_y, numbering="numeric", start=1, center=(0.0, 0.0)):
    """[(number, x, y)] row by row from the top-left, centred on `center`."""
    for value, what in ((rows, "rows"), (cols, "cols")):
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 50:
            raise FootprintError("%s must be 1 to 50" % what)
    pitch_x = _num(pitch_x, "pitch_x", 0.05, 100)
    pitch_y = _num(pitch_y, "pitch_y", 0.05, 100)
    if numbering not in ("numeric", "jedec"):
        raise FootprintError("numbering must be numeric or jedec")
    if isinstance(start, bool) or not isinstance(start, int) or not 0 <= start <= 9999:
        raise FootprintError("start must be 0 to 9999")
    out = []
    for r in range(rows):
        for c in range(cols):
            number = ("%s%d" % (row_label(r), c + 1) if numbering == "jedec"
                      else str(start + r * cols + c))
            out.append((number, round(center[0] + (c - (cols - 1) / 2.0) * pitch_x, 4),
                        round(center[1] + (r - (rows - 1) / 2.0) * pitch_y, 4)))
    return out


def circular_array(count, radius, start_angle=0.0, clockwise=True, start=1, center=(0.0, 0.0)):
    """[(number, x, y, angle)] on a circle; 0 degrees is at the right, Y down."""
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 360:
        raise FootprintError("count must be 1 to 360")
    radius = _num(radius, "radius", 0.05, 500)
    start_angle = _num(start_angle, "start_angle", -360, 360)
    if isinstance(start, bool) or not isinstance(start, int) or not 0 <= start <= 9999:
        raise FootprintError("start must be 0 to 9999")
    out = []
    for i in range(count):
        deg = start_angle + (1 if clockwise else -1) * 360.0 * i / count
        a = math.radians(deg)
        out.append((str(start + i), round(center[0] + radius * math.cos(a), 4),
                    round(center[1] + radius * math.sin(a), 4), round(-deg % 360, 4)))
    return out


# ---- package generator ------------------------------------------------------ #

# imperial code -> body L x W, pad (along the part, across), pad centre distance
CHIP = {"0201": (0.6, 0.3, 0.3, 0.3, 0.56), "0402": (1.0, 0.5, 0.5, 0.55, 0.96),
        "0603": (1.6, 0.8, 0.8, 0.9, 1.6), "0805": (2.0, 1.25, 1.0, 1.35, 1.9),
        "1206": (3.2, 1.6, 1.15, 1.75, 2.9), "1210": (3.2, 2.5, 1.15, 2.65, 2.9),
        "2010": (5.0, 2.5, 1.3, 2.65, 4.7), "2512": (6.3, 3.2, 1.4, 3.35, 5.9)}
# pitch, pad (w away from the body, h), row span, body width
SOIC = {"pitch": 1.27, "pad": (1.95, 0.6), "span": 4.95, "body_w": 3.9, "extra": 1.09}
SOIC_WIDE = {"pitch": 1.27, "pad": (2.0, 0.6), "span": 9.3, "body_w": 7.5, "extra": 1.09}


def _lines(x0, y0, x1, y1, layer, width):
    return [{"kind": "line", "a": [x0, y0], "b": [x1, y0], "layer": layer, "width": width},
            {"kind": "line", "a": [x1, y0], "b": [x1, y1], "layer": layer, "width": width},
            {"kind": "line", "a": [x1, y1], "b": [x0, y1], "layer": layer, "width": width},
            {"kind": "line", "a": [x0, y1], "b": [x0, y0], "layer": layer, "width": width}]


def _r(value):
    return round(value, 4)


def _courtyard(pads, body, margin=0.25):
    x = max([abs(v) for p in pads for v in (pad_box(p)[0], pad_box(p)[2])] + [body[0] / 2.0])
    y = max([abs(v) for p in pads for v in (pad_box(p)[1], pad_box(p)[3])] + [body[1] / 2.0])
    grid = 0.01
    x = math.ceil((x + margin) / grid - 1e-9) * grid
    y = math.ceil((y + margin) / grid - 1e-9) * grid
    return _lines(_r(-x), _r(-y), _r(x), _r(y), "F.CrtYd", 0.05)


def _smd(number, x, y, w, h, shape="roundrect", **more):
    return dict({"number": str(number), "type": "smd", "shape": shape, "at": [_r(x), _r(y)],
                 "angle": 0, "size": [w, h], "drill": None, "layers": list(SMD_LAYERS),
                 "rratio": 0.25, "zone_connect": None, "property": ""}, **more)


def gen_chip(size):
    if size not in CHIP:
        raise FootprintError("chip size must be one of: %s" % ", ".join(CHIP))
    length, width, pw, ph, span = CHIP[size]
    pads = [_smd(1, -span / 2.0, 0, pw, ph), _smd(2, span / 2.0, 0, pw, ph)]
    g = _lines(_r(-length / 2), _r(-width / 2), _r(length / 2), _r(width / 2), "F.Fab", 0.1)
    gap = span / 2.0 - pw / 2.0 - 0.2          # silk only between the pads
    sy = _r(ph / 2.0 + 0.11)
    if gap > 0.1:
        for y in (-sy, sy):
            g.append({"kind": "line", "a": [_r(-gap), y], "b": [_r(gap), y],
                      "layer": "F.SilkS", "width": 0.12})
    g += _courtyard(pads, (length, width), 0.15 if size in ("0201", "0402") else 0.25)
    return {"name": "CHIP_%s" % size, "descr": "chip %s, generated land pattern" % size,
            "tags": "chip resistor capacitor", "attr": "smd", "pads": pads, "graphics": g}


def gen_soic(pins, wide=False):
    if isinstance(pins, bool) or not isinstance(pins, int) or pins % 2 or not 4 <= pins <= 48:
        raise FootprintError("SOIC pins must be an even number from 4 to 48")
    spec = SOIC_WIDE if wide else SOIC
    k = pins // 2
    pw, ph = spec["pad"]
    pads = []
    for i in range(k):
        pads.append(_smd(i + 1, -spec["span"] / 2.0, (i - (k - 1) / 2.0) * spec["pitch"], pw, ph))
    for i in range(k):
        pads.append(_smd(k + i + 1, spec["span"] / 2.0, ((k - 1) / 2.0 - i) * spec["pitch"], pw, ph))
    bw, bh = spec["body_w"], _r((k - 1) * spec["pitch"] + spec["extra"])
    g = _lines(_r(-bw / 2), _r(-bh / 2), _r(bw / 2), _r(bh / 2), "F.Fab", 0.1)
    sy = _r(bh / 2.0 + 0.11)
    sx = _r(min(bw / 2.0 + 0.11, spec["span"] / 2.0 - pw / 2.0 - 0.25))
    left = _r(-(spec["span"] / 2.0 + pw / 2.0))
    g.append({"kind": "line", "a": [left, -sy], "b": [sx, -sy], "layer": "F.SilkS", "width": 0.12})
    g.append({"kind": "line", "a": [-sx, sy], "b": [sx, sy], "layer": "F.SilkS", "width": 0.12})
    g += _courtyard(pads, (bw, bh))
    return {"name": "SOIC-%d%s" % (pins, "W" if wide else ""),
            "descr": "SOIC, %d pins, pitch 1.27 mm, body %s mm, generated land pattern"
                     % (pins, _n(bw)),
            "tags": "SOIC SO", "attr": "smd", "pads": pads, "graphics": g}


def gen_bga(rows, cols, pitch, ball=None):
    pitch = _num(pitch, "pitch", 0.2, 5)
    pad = _num(ball, "ball", 0.05, pitch * 0.9) if ball is not None else _r(pitch * 0.5)
    spots = grid_array(rows, cols, pitch, pitch, "jedec")
    pads = [_smd(number, x, y, pad, pad, "circle", property="pad_prop_bga")
            for number, x, y in spots]
    bw, bh = _r((cols - 1) * pitch + 2 * pitch), _r((rows - 1) * pitch + 2 * pitch)
    g = _lines(_r(-bw / 2), _r(-bh / 2), _r(bw / 2), _r(bh / 2), "F.Fab", 0.1)
    sx, sy = _r(bw / 2 + 0.11), _r(bh / 2 + 0.11)
    g += _lines(-sx, -sy, sx, sy, "F.SilkS", 0.12)
    g.append({"kind": "line", "a": [_r(-sx - 0.4), -sy], "b": [_r(-sx - 0.4), _r(-sy + 1.0)],
              "layer": "F.SilkS", "width": 0.12})                  # A1 marker
    g += _courtyard(pads, (bw + 0.5, bh + 0.5), 1.0)
    return {"name": "BGA-%d_%dx%d_P%smm" % (rows * cols, cols, rows, _n(pitch)),
            "descr": "BGA, %d balls, %d x %d, pitch %s mm, generated land pattern"
                     % (rows * cols, cols, rows, _n(pitch)),
            "tags": "BGA", "attr": "smd", "pads": pads, "graphics": g}


PACKAGES = (
    tuple("QFN-%d-EP" % n for n in (16, 20, 24, 28, 32, 40, 48, 64))
    + tuple("LQFP-%d" % n for n in (32, 44, 48, 64, 100))
    + tuple("TQFP-%d" % n for n in (32, 44, 48, 64, 100))
    + ("SOT-23-3", "SOT-23-5", "SOT-223")
    + tuple("TSSOP-%d" % n for n in (8, 14, 16, 20, 24, 28))
    + tuple("DIP-%d" % n for n in (8, 14, 16, 18, 20, 24, 28, 40)))


def canonical_package(name):
    """Canonical supported package name of `name` (aliases such as 'qfn32' resolve);
    FootprintError listing every supported name otherwise."""
    try:
        import part_packages
    except ImportError:         # netloomcore used without scripts/netloom on sys.path
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "scripts", "netloom"))
        import part_packages
    canon = part_packages.canonical(name) if isinstance(name, str) else None
    if canon not in PACKAGES:
        raise FootprintError("package must be one of %s" % ", ".join(PACKAGES))
    return canon


def gen_package(name):
    """Land pattern of a supported package name (see PACKAGES), laid out by
    part_gen from the part_packages tables."""
    try:
        import part_gen
        import part_packages
    except ImportError:         # netloomcore used without scripts/netloom on sys.path
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "scripts", "netloom"))
        import part_gen
        import part_packages
    canon = canonical_package(name)
    dims = part_packages.resolve(canon)
    _name, text = part_gen.gen_footprint_rows({"mpn": canon, "package": canon, "dims": dims})
    desc = describe(ks.parse(text))
    desc["descr"] = "%s, %d pads, generated land pattern" % (canon, len(desc["pads"]))
    desc["tags"] = canon.split("-")[0]
    return desc


def generate(kind, params):
    params = params if isinstance(params, dict) else {}
    if kind == "package":
        return gen_package(params.get("name"))
    if kind == "chip":
        return gen_chip(str(params.get("size") or ""))
    if kind == "soic":
        return gen_soic(params.get("pins"), bool(params.get("wide")))
    if kind == "bga":
        return gen_bga(params.get("rows"), params.get("cols"), params.get("pitch"),
                       params.get("ball"))
    raise FootprintError("kind must be chip, soic, bga or package")


# ---- one footprint in a .pretty folder --------------------------------------- #

def load(path):
    with open(path, encoding="utf-8") as fh:
        node = ks.parse(fh.read())
    if not isinstance(node, ks.Node) or node.head not in ("footprint", "module"):
        raise FootprintError("%s is not a KiCad footprint" % os.path.basename(path))
    node[0] = ks.atom("footprint")
    return node


def save(folder, desc, base=None, overwrite=False):
    """Write <folder>/<name>.kicad_mod; an existing file needs overwrite=True
    (it is kept as .bak). Returns the path."""
    node = build(desc, base)
    name = clean(desc)["name"]
    path = os.path.join(folder, name + ".kicad_mod")
    if os.path.exists(path) and not overwrite:
        raise FootprintError("a footprint named %s already exists in the library" % name)
    os.makedirs(folder, exist_ok=True)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh, open(path + ".bak", "w", encoding="utf-8") as bak:
            bak.write(fh.read())
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(ks.dumps(node) + "\n")
    os.replace(tmp, path)
    return path

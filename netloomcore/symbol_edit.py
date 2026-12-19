"""Library symbols as editable descriptions.

    describe(node)        (symbol ...) node -> description (JSON-able)
    build(desc, base)     description -> (symbol ...) node; what the
                          description does not carry is kept from `base`
    check(desc)           findings: duplicate numbers, off-grid and
                          overlapping pins, a power symbol without a power pin
    names / load / save   one symbol in a .kicad_sym file

A description (library coordinates, mm, Y up):

    {"name", "power", "units", "fields": {"Reference": "U", ...},
     "pin_names": {"offset", "hide"}, "pin_numbers": {"hide"},
     "pins": [{"unit", "number", "name", "type", "shape", "at": [x, y],
               "angle", "length", "hidden"}],
     "graphics": [{"unit", "kind": "rect", "a", "b", "fill", "width"},
                  {"unit", "kind": "poly", "pts", "fill", "width"},
                  {"unit", "kind": "circle" | "arc" | ..., "locked": true,
                   "data": {...}, "raw": "(circle ...)"}],
     "kept": n}

unit 0 is "all units". Rectangles and polylines are edited; every other
shape is locked: drawn from `data`, written back from `raw`. Sub-symbols of
an alternate body style are kept from `base` untouched (`kept` counts them).
"""

import copy
import os
import re

from . import sexpr as ks
from .schematic import load as sch_load

GRID = 1.27                      # mm; the grid KiCad puts symbol pins on
PIN_TYPES = ("input", "output", "bidirectional", "tri_state", "passive", "free",
             "unspecified", "power_in", "power_out", "open_collector", "open_emitter",
             "no_connect")
PIN_SHAPES = ("line", "inverted", "clock", "inverted_clock", "input_low", "clock_low",
              "output_low", "edge_clock_high", "non_logic")
FILLS = ("none", "outline", "background")
ANGLES = (0, 90, 180, 270)
NAME_RE = re.compile(r"[A-Za-z0-9_.+\-#~]{1,80}")
MAX_UNITS = 64
MAX_ITEMS = 2000


class SymbolError(ValueError):
    """A description or a library file that cannot be used."""


def _q(text):
    return str(text).replace("\\", "\\\\").replace('"', '\\"')


def _n(value):
    return ks.fmt_num(round(float(value), 4))


def _name(node):
    return ks.unescape(node[1].text)


# ---- node -> description ---------------------------------------------------- #

def describe(node):
    lib = sch_load.load_lib_symbol(node)
    name = _name(node).split(":", 1)[-1]
    pn = ks.child(node, "pin_names")
    desc = {"name": name, "power": lib.power, "extends": lib.extends, "units": lib.unit_count,
            "fields": {ks.unescape(p[1].text): ks.unescape(p[2].text)
                       for p in ks.children(node, "property") if len(p) > 2},
            "pin_names": {"offset": lib.pin_name_offset, "hide": lib.pin_names_hidden},
            "pin_numbers": {"hide": lib.pin_numbers_hidden},
            "pins": [], "graphics": [], "kept": 0}
    if pn is None:
        desc["pin_names"]["offset"] = sch_load.DEFAULT_PIN_NAME_OFFSET
    for sub in [node] + ks.children(node, "symbol"):
        unit, style = (0, 0) if sub is node else sch_load._split_unit(_name(sub))
        if style > 1:
            desc["kept"] += 1
            continue
        for item in sub[1:]:
            if not isinstance(item, ks.Node):
                continue
            if item.head == "pin":
                pin = sch_load._lib_pin(item, unit, style)
                desc["pins"].append({
                    "unit": unit, "number": pin.number, "name": pin.name, "type": pin.etype,
                    "shape": pin.shape, "at": [pin.at[0], pin.at[1]], "angle": int(pin.angle) % 360,
                    "length": pin.length, "hidden": pin.hidden})
            elif item.head in ("rectangle", "polyline", "bezier", "circle", "arc", "text",
                               "text_box"):
                kind, data = sch_load._graphic_data(item)
                fill, width = sch_load._fill(item), sch_load._stroke_width(item)
                if kind == "rect":
                    desc["graphics"].append({"unit": unit, "kind": "rect",
                                             "a": list(data["start"]), "b": list(data["end"]),
                                             "fill": fill if fill in FILLS else "none",
                                             "width": width})
                elif kind == "poly":
                    desc["graphics"].append({"unit": unit, "kind": "poly",
                                             "pts": [list(p) for p in data["pts"]],
                                             "fill": fill if fill in FILLS else "none",
                                             "width": width})
                else:
                    if item.head in ("text", "text_box"):
                        at, _angle = sch_load._at(item)
                        kind, data = "text", {"text": ks.unescape(item[1].text), "at": list(at)}
                    desc["graphics"].append({
                        "unit": unit, "kind": kind or item.head, "locked": True,
                        "data": {k: (list(v) if isinstance(v, tuple) else
                                     [list(p) for p in v] if isinstance(v, list) else v)
                                 for k, v in (data or {}).items()},
                        "raw": ks.dumps(item)})
    return desc


# ---- description checks ----------------------------------------------------- #

def _pt(value, what):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
            or not all(abs(v) <= 2000 for v in value)):
        raise SymbolError("%s must be [x, y] in mm" % what)
    return [float(value[0]), float(value[1])]


def clean(desc):
    """A validated copy of a description; SymbolError names what is wrong."""
    if not isinstance(desc, dict):
        raise SymbolError("symbol must be an object")
    name = desc.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise SymbolError("name: letters, digits and _ . + - # ~ only (1 to 80 characters)")
    units = desc.get("units", 1)
    if isinstance(units, bool) or not isinstance(units, int) or not 1 <= units <= MAX_UNITS:
        raise SymbolError("units must be 1 to %d" % MAX_UNITS)
    fields = desc.get("fields") or {}
    if not isinstance(fields, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and len(k) <= 60 and len(v) <= 400
            for k, v in fields.items()):
        raise SymbolError("fields must map names to texts")
    pins = desc.get("pins") or []
    graphics = desc.get("graphics") or []
    if not isinstance(pins, list) or not isinstance(graphics, list) \
            or len(pins) + len(graphics) > MAX_ITEMS:
        raise SymbolError("pins and graphics must be lists (at most %d items)" % MAX_ITEMS)
    out = {"name": name, "power": bool(desc.get("power")), "units": units,
           "fields": dict(fields), "pins": [], "graphics": [],
           "pin_names": {"offset": 1.016, "hide": False}, "pin_numbers": {"hide": False}}
    pn = desc.get("pin_names") if isinstance(desc.get("pin_names"), dict) else {}
    if isinstance(pn.get("offset"), (int, float)) and not isinstance(pn.get("offset"), bool) \
            and 0 <= pn["offset"] <= 10:
        out["pin_names"]["offset"] = float(pn["offset"])
    out["pin_names"]["hide"] = bool(pn.get("hide"))
    out["pin_numbers"]["hide"] = bool((desc.get("pin_numbers") or {}).get("hide")) \
        if isinstance(desc.get("pin_numbers"), dict) else False

    def unit_of(row, what, low):
        unit = row.get("unit", low)
        if isinstance(unit, bool) or not isinstance(unit, int) or not low <= unit <= units:
            raise SymbolError("%s: unit must be %d to %d" % (what, low, units))
        return unit

    for i, pin in enumerate(pins):
        what = "pin %d" % (i + 1)
        if not isinstance(pin, dict):
            raise SymbolError("%s must be an object" % what)
        number, pname = pin.get("number"), pin.get("name")
        if not isinstance(number, str) or not 0 < len(number.strip()) <= 12:
            raise SymbolError("%s: number must be a short text" % what)
        if not isinstance(pname, str) or len(pname) > 60:
            raise SymbolError("%s: name must be a text" % what)
        if pin.get("type") not in PIN_TYPES:
            raise SymbolError("%s: type must be one of: %s" % (what, ", ".join(PIN_TYPES)))
        shape = pin.get("shape", "line")
        if shape not in PIN_SHAPES:
            raise SymbolError("%s: shape must be one of: %s" % (what, ", ".join(PIN_SHAPES)))
        angle = pin.get("angle", 0)
        if angle not in ANGLES:
            raise SymbolError("%s: angle must be 0, 90, 180 or 270" % what)
        length = pin.get("length", 2.54)
        if isinstance(length, bool) or not isinstance(length, (int, float)) or not 0 <= length <= 50:
            raise SymbolError("%s: length must be 0 to 50 mm" % what)
        out["pins"].append({"unit": unit_of(pin, what, 0) or 1 if units == 1 else unit_of(pin, what, 0),
                            "number": number.strip(), "name": pname.strip() or "~",
                            "type": pin["type"], "shape": shape,
                            "at": _pt(pin.get("at"), what + ": at"), "angle": int(angle),
                            "length": float(length), "hidden": bool(pin.get("hidden"))})
    for i, g in enumerate(graphics):
        what = "graphic %d" % (i + 1)
        if not isinstance(g, dict):
            raise SymbolError("%s must be an object" % what)
        unit = unit_of(g, what, 0)
        if g.get("locked"):
            raw = g.get("raw")
            try:
                node = ks.parse(raw) if isinstance(raw, str) and len(raw) < 20000 else None
            except Exception:
                node = None
            if not isinstance(node, ks.Node) or node.head not in (
                    "bezier", "circle", "arc", "text", "text_box"):
                raise SymbolError("%s: a locked shape must be kept as it was" % what)
            out["graphics"].append({"unit": unit, "kind": g.get("kind"), "locked": True,
                                    "data": g.get("data") or {}, "raw": raw})
            continue
        fill = g.get("fill", "none")
        width = g.get("width", 0.254)
        if fill not in FILLS:
            raise SymbolError("%s: fill must be one of: %s" % (what, ", ".join(FILLS)))
        if isinstance(width, bool) or not isinstance(width, (int, float)) or not 0 <= width <= 5:
            raise SymbolError("%s: width must be 0 to 5 mm" % what)
        if g.get("kind") == "rect":
            out["graphics"].append({"unit": unit, "kind": "rect", "a": _pt(g.get("a"), what + ": a"),
                                    "b": _pt(g.get("b"), what + ": b"), "fill": fill,
                                    "width": float(width)})
        elif g.get("kind") == "poly":
            pts = g.get("pts")
            if not isinstance(pts, list) or not 2 <= len(pts) <= 200:
                raise SymbolError("%s: a polyline has 2 to 200 points" % what)
            out["graphics"].append({"unit": unit, "kind": "poly",
                                    "pts": [_pt(p, what + ": point") for p in pts],
                                    "fill": fill, "width": float(width)})
        else:
            raise SymbolError("%s: kind must be rect or poly" % what)
    return out


def _on_grid(value):
    steps = value / GRID
    return abs(steps - round(steps)) < 1e-4


def check(desc):
    """[{"level": "error" | "warning", "code", "text", "pins": [indexes]}]."""
    out = []
    pins = desc.get("pins") or []
    by_number = {}
    for i, pin in enumerate(pins):
        by_number.setdefault(pin["number"], []).append(i)
    for number, hits in sorted(by_number.items()):
        if len(hits) > 1:
            out.append({"level": "error", "code": "duplicate-number",
                        "text": "pin number %s is used %d times" % (number, len(hits)),
                        "pins": hits})
    for i, pin in enumerate(pins):
        if not (_on_grid(pin["at"][0]) and _on_grid(pin["at"][1])):
            out.append({"level": "warning", "code": "off-grid",
                        "text": "pin %s (%s) is off the %.2f mm grid at %s, %s"
                                % (pin["number"], pin["name"], GRID,
                                   _n(pin["at"][0]), _n(pin["at"][1])),
                        "pins": [i]})
    spots = {}
    for i, pin in enumerate(pins):
        key = (round(pin["at"][0], 3), round(pin["at"][1], 3))
        for j in spots.get(key, []):
            other = pins[j]
            if other["unit"] == pin["unit"] or 0 in (other["unit"], pin["unit"]):
                out.append({"level": "error", "code": "overlap",
                            "text": "pins %s and %s sit on the same point %s, %s"
                                    % (other["number"], pin["number"], _n(key[0]), _n(key[1])),
                            "pins": [j, i]})
        spots.setdefault(key, []).append(i)
    if desc.get("power") and not any(p["type"] == "power_in" for p in pins):
        out.append({"level": "error", "code": "power-pin",
                    "text": "a power symbol needs one pin typed power_in", "pins": []})
    if not pins:
        out.append({"level": "warning", "code": "no-pins", "text": "the symbol has no pins",
                    "pins": []})
    return out


# ---- description -> node ---------------------------------------------------- #

DEFAULT_FIELDS = (("Reference", "U"), ("Value", ""), ("Footprint", ""), ("Datasheet", ""),
                  ("Description", ""))
EFFECTS = "(effects (font (size 1.27 1.27)))"


def _stroke_fill(g):
    return ("(stroke (width %s) (type default)) (fill (type %s))"
            % (_n(g["width"]), g["fill"]))


def _graphic(g):
    if g.get("locked"):
        return g["raw"]
    if g["kind"] == "rect":
        return ("(rectangle (start %s %s) (end %s %s) %s)"
                % (_n(g["a"][0]), _n(g["a"][1]), _n(g["b"][0]), _n(g["b"][1]), _stroke_fill(g)))
    return ("(polyline (pts %s) %s)"
            % (" ".join("(xy %s %s)" % (_n(x), _n(y)) for x, y in g["pts"]), _stroke_fill(g)))


def _pin(p):
    return ('(pin %s %s (at %s %s %d) (length %s)%s (name "%s" %s) (number "%s" %s))'
            % (p["type"], p["shape"], _n(p["at"][0]), _n(p["at"][1]), p["angle"],
               _n(p["length"]), " (hide yes)" if p["hidden"] else "",
               _q(p["name"]), EFFECTS, _q(p["number"]), EFFECTS))


def build(desc, base=None):
    """A (symbol "NAME" ...) node of a cleaned description."""
    desc = clean(desc)
    name = desc["name"]
    old = _name(base).split(":", 1)[-1] if base is not None else name
    if base is not None and ks.value(base, "extends"):
        raise SymbolError("%s is derived from %s; edit the parent symbol"
                          % (old, ks.unescape(ks.value(base, "extends"))))
    head = ['(symbol "%s"' % _q(name)]
    if desc["power"]:
        head.append("(power)")
    if desc["pin_numbers"]["hide"]:
        head.append("(pin_numbers (hide yes))")
    head.append("(pin_names (offset %s)%s)" % (_n(desc["pin_names"]["offset"]),
                                              " (hide yes)" if desc["pin_names"]["hide"] else ""))
    keep_flags = {"exclude_from_sim": "no", "in_bom": "yes", "on_board": "yes"}
    if base is not None:
        for flag in keep_flags:
            if ks.value(base, flag) is not None:
                keep_flags[flag] = ks.value(base, flag)
    head += ["(%s %s)" % (flag, value) for flag, value in keep_flags.items()]
    node = ks.parse(" ".join(head) + ")")
    # properties: the base's own nodes keep position and visibility
    fields = dict(desc["fields"])
    if not fields.get("Value"):
        fields["Value"] = name
    for key, default in DEFAULT_FIELDS:
        fields.setdefault(key, default)
    done = set()
    if base is not None:
        for prop in ks.children(base, "property"):
            key = ks.unescape(prop[1].text)
            if key in fields and len(prop) > 2:
                prop = copy.deepcopy(prop)
                prop[2] = ks.atom(_q(fields[key]), quoted=True)
                node.append(prop)
                done.add(key)
    ys = [p["at"][1] for p in desc["pins"]] + [v[1] for g in desc["graphics"]
                                               if not g.get("locked")
                                               for v in (g.get("pts") or [g["a"], g["b"]])]
    top, bottom = (max(ys), min(ys)) if ys else (2.54, -2.54)
    for key, value in fields.items():
        if key in done:
            continue
        y = top + 2.54 if key == "Reference" else bottom - 2.54 if key == "Value" else 0
        hide = "" if key in ("Reference", "Value") else " (hide yes)"
        node.append(ks.parse('(property "%s" "%s" (at 0 %s 0) (effects (font (size 1.27 1.27))%s))'
                             % (_q(key), _q(value), _n(y), hide)))
    for unit in range(0, desc["units"] + 1):
        items = [_graphic(g) for g in desc["graphics"] if g["unit"] == unit]
        items += [_pin(p) for p in desc["pins"] if p["unit"] == unit]
        if items or unit == 1:
            node.append(ks.parse('(symbol "%s_%d_1" %s)' % (_q(name), unit, " ".join(items))))
    if base is not None:
        for sub in ks.children(base, "symbol"):       # alternate body styles, untouched
            unit, style = sch_load._split_unit(_name(sub))
            if style > 1 and unit <= desc["units"]:
                sub = copy.deepcopy(sub)
                sub[1] = ks.atom(_q("%s_%d_%d" % (name, unit, style)), quoted=True)
                node.append(sub)
        fonts = ks.child(base, "embedded_fonts")
        if fonts is not None:
            node.append(copy.deepcopy(fonts))
    return node


# ---- one symbol in a library file ------------------------------------------- #

HEADER = '(kicad_symbol_lib (version 20241209) (generator "netloom") (generator_version "9.0"))'


def _tree(path):
    if not os.path.isfile(path):
        return ks.parse(HEADER)
    with open(path, encoding="utf-8") as fh:
        tree = ks.parse(fh.read())
    if not isinstance(tree, ks.Node) or tree.head != "kicad_symbol_lib":
        raise SymbolError("%s is not a KiCad symbol library" % os.path.basename(path))
    return tree


def names(path):
    """[{"name", "pins", "units", "extends"}] of a library file, in file order."""
    out = []
    for node in ks.children(_tree(path), "symbol"):
        lib = sch_load.load_lib_symbol(node)
        out.append({"name": _name(node), "pins": len(lib.pins), "units": lib.unit_count,
                    "extends": lib.extends or "", "power": lib.power})
    return out


def load(path, name):
    for node in ks.children(_tree(path), "symbol"):
        if _name(node) == name:
            return node
    return None


def save(path, desc, original=None):
    """Write the symbol into the library (replacing `original`, else adding).

    Returns the written node. A name that another symbol holds is refused;
    the previous file is kept as <file>.bak.
    """
    tree = _tree(path)
    symbols = ks.children(tree, "symbol")
    by_name = {_name(n): n for n in symbols}
    name = clean(desc)["name"]
    base = by_name.get(original) if original else None
    if original and base is None:
        raise SymbolError("no symbol %s in the library" % original)
    if name in by_name and by_name[name] is not base:
        raise SymbolError("a symbol named %s already exists in the library" % name)
    if base is not None and name != original and any(
            ks.unescape(ks.value(n, "extends") or "") == original for n in symbols):
        raise SymbolError("%s has derived symbols; it cannot be renamed" % original)
    node = build(desc, base)
    if base is not None:
        tree[tree.index(base)] = node
    else:
        tree.append(node)
    text = ks.dumps_sch(tree).lstrip("\t") + "\n"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh, open(path + ".bak", "w", encoding="utf-8") as bak:
            bak.write(fh.read())
    tmp = path + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)
    return node

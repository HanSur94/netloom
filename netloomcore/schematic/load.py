"""Load a .kicad_sch file into the schematic model (KiCad 7-10 formats).

Tolerates both flag spellings KiCad has used: bare atoms (`hide`, `bold`)
in older files and `(hide yes)` children in newer ones.
"""

from __future__ import annotations

import os

from .. import sexpr as ks
from . import comments
from .model import (BusEntry, Carrier, Effects, Field, Graphic, Junction, Label,
                    LibGraphic, LibPin, LibSymbol, NoConnect, Schematic, Sheet, Image,
                    SheetPin, SymbolInstance, Text, Wire)

PAPER_MM = {
    "A5": (210, 148), "A4": (297, 210), "A3": (420, 297), "A2": (594, 420),
    "A1": (841, 594), "A0": (1189, 841), "A": (279.4, 215.9),
    "B": (431.8, 279.4), "C": (558.8, 431.8), "D": (863.6, 558.8),
    "E": (1117.6, 863.6), "USLetter": (279.4, 215.9),
    "USLegal": (355.6, 215.9), "USLedger": (431.8, 279.4),
}

DEFAULT_PIN_NAME_OFFSET = 0.508


# ---- small readers -------------------------------------------------------- #

def _num(text, default=0.0):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _atoms(node):
    return [a.text for a in node[1:] if isinstance(a, ks.Atom)]


def _flag(node, name):
    """True for a bare `name` atom or a `(name yes)` / `(name)` child."""
    if node is None:
        return False
    for item in node[1:]:
        if isinstance(item, ks.Atom) and not item.quoted and item.text == name:
            return True
        if isinstance(item, ks.Node) and item.head == name:
            vals = _atoms(item)
            return not vals or vals[0] != "no"
    return False


def _xy(node):
    vals = _atoms(node) if node is not None else []
    return (_num(vals[0]) if vals else 0.0, _num(vals[1]) if len(vals) > 1 else 0.0)


def _at(node):
    """(at x y [angle]) of node -> ((x, y), angle)."""
    vals = ks.values(node, "at")
    pos = (_num(vals[0]) if vals else 0.0, _num(vals[1]) if len(vals) > 1 else 0.0)
    return pos, (_num(vals[2]) if len(vals) > 2 else 0.0)


def _text(node, index=1):
    item = node[index] if len(node) > index else None
    return ks.unescape(item.text) if isinstance(item, ks.Atom) else ""


def _uuid(node):
    return ks.value(node, "uuid", "") or ""


def _stroke_width(node):
    stroke = ks.child(node, "stroke")
    return _num(ks.value(stroke, "width", 0)) if stroke is not None else 0.0


def _fill(node):
    fill = ks.child(node, "fill")
    return ks.value(fill, "type", "none") if fill is not None else "none"


def _pts(node):
    pts = ks.child(node, "pts")
    return [_xy(p) for p in ks.children(pts, "xy")] if pts is not None else []


def effects_of(node):
    eff = ks.child(node, "effects")
    out = Effects()
    if eff is None:
        return out
    font = ks.child(eff, "font")
    if font is not None:
        size = ks.values(font, "size")
        if size:
            h = _num(size[0], 1.27)
            out.size = (h, _num(size[1], h) if len(size) > 1 else h)
        out.bold = _flag(font, "bold")
        out.italic = _flag(font, "italic")
    just = ks.child(eff, "justify")
    if just is not None:
        for word in _atoms(just):
            if word in ("left", "right"):
                out.justify_h = word
            elif word in ("top", "bottom"):
                out.justify_v = word
            elif word == "mirror":
                out.mirror = True
    out.hidden = _flag(eff, "hide")
    return out


def _property(node):
    name = _text(node, 1)
    text = _text(node, 2)
    at, angle = _at(node)
    eff = effects_of(node)
    hidden = eff.hidden or _flag(node, "hide")
    return Field(name=name, text=text, at=at, angle=angle, effects=eff, hidden=hidden)


def _graphic_data(node):
    """Shared shape reader for library and sheet graphics -> (kind, data)."""
    head = node.head
    if head == "rectangle":
        return "rect", {"start": _xy(ks.child(node, "start")),
                        "end": _xy(ks.child(node, "end"))}
    if head == "polyline":
        return "poly", {"pts": _pts(node)}
    if head == "bezier":
        return "bezier", {"pts": _pts(node)}
    if head == "circle":
        return "circle", {"center": _xy(ks.child(node, "center")),
                          "radius": _num(ks.value(node, "radius", 0))}
    if head == "arc":
        if ks.child(node, "mid") is None:
            return None, None              # pre-2021 radius/angles arcs: not supported
        return "arc", {"start": _xy(ks.child(node, "start")),
                       "mid": _xy(ks.child(node, "mid")),
                       "end": _xy(ks.child(node, "end"))}
    return None, None


# ---- library symbols ------------------------------------------------------ #

def _split_unit(sub_name):
    """'R_1_1' -> (1, 1); anything unexpected -> (0, 0)."""
    parts = sub_name.rsplit("_", 2)
    if len(parts) == 3:
        try:
            return int(parts[1]), int(parts[2])
        except ValueError:
            pass
    return 0, 0


def _lib_pin(node, unit, style):
    vals = _atoms(node)
    at, angle = _at(node)
    name_node = ks.child(node, "name")
    num_node = ks.child(node, "number")
    return LibPin(
        number=_text(num_node) if num_node is not None else "",
        name=_text(name_node) if name_node is not None else "",
        etype=vals[0] if vals else "passive",
        shape=vals[1] if len(vals) > 1 else "line",
        at=at, angle=angle,
        length=_num(ks.value(node, "length", 0)),
        hidden=_flag(node, "hide"),
        unit=unit, style=style,
        name_size=effects_of(name_node).size[0] if name_node is not None else 1.27,
        number_size=effects_of(num_node).size[0] if num_node is not None else 1.27)


def _lib_body(node, lib, unit, style):
    for item in node[1:]:
        if not isinstance(item, ks.Node):
            continue
        if item.head == "pin":
            lib.pins.append(_lib_pin(item, unit, style))
        elif item.head in ("text", "text_box"):
            at, angle = _at(item)
            lib.graphics.append(LibGraphic(
                kind="text", unit=unit, style=style,
                data={"text": _text(item), "at": at, "angle": angle,
                      "effects": effects_of(item)}))
        else:
            kind, data = _graphic_data(item)
            if kind:
                lib.graphics.append(LibGraphic(
                    kind=kind, unit=unit, style=style, data=data,
                    width=_stroke_width(item), fill=_fill(item)))


def load_lib_symbol(node):
    lib = LibSymbol(lib_id=_text(node), node=node)
    lib.extends = ks.value(node, "extends")
    if lib.extends is not None:
        lib.extends = ks.unescape(lib.extends)
    lib.power = ks.child(node, "power") is not None
    pn = ks.child(node, "pin_names")
    if pn is not None:
        lib.pin_name_offset = _num(ks.value(pn, "offset", DEFAULT_PIN_NAME_OFFSET),
                                   DEFAULT_PIN_NAME_OFFSET)
        lib.pin_names_hidden = _flag(pn, "hide")
    lib.pin_numbers_hidden = _flag(ks.child(node, "pin_numbers"), "hide")
    lib.fields = [_property(p) for p in ks.children(node, "property")]
    _lib_body(node, lib, 0, 0)
    units = 1
    for sub in ks.children(node, "symbol"):
        unit, style = _split_unit(_text(sub))
        units = max(units, unit)
        _lib_body(sub, lib, unit, style)
    lib.unit_count = units
    return lib


def _flatten(libs):
    """Resolve `extends`: a derived symbol draws its parent's body."""
    for lib in libs.values():
        parent = libs.get(lib.extends) if lib.extends else None
        if parent is None and lib.extends:
            prefix = lib.lib_id.split(":")[0] + ":" if ":" in lib.lib_id else ""
            parent = libs.get(prefix + lib.extends)
        if parent is not None and not lib.graphics and not lib.pins:
            lib.graphics = parent.graphics
            lib.pins = parent.pins
            lib.unit_count = parent.unit_count
            lib.pin_name_offset = parent.pin_name_offset
            lib.pin_names_hidden = parent.pin_names_hidden
            lib.pin_numbers_hidden = parent.pin_numbers_hidden
            lib.power = lib.power or parent.power


# ---- sheet items ---------------------------------------------------------- #

def _instance_ref(node, root_uuid):
    """(reference, unit) from the instances block for this root, if any."""
    inst = ks.child(node, "instances")
    if inst is None:
        return None, None
    want = "/" + root_uuid
    found = None
    for project in ks.children(inst, "project"):
        for path in ks.children(project, "path"):
            p = _text(path)
            ref = ks.value(path, "reference")
            unit = ks.value(path, "unit")
            hit = (ks.unescape(ref) if ref else None, int(_num(unit, 1)) if unit else None)
            if p == want:
                return hit
            found = found or hit
    return found if found else (None, None)


def _symbol(node, root_uuid):
    at, rot = _at(node)
    mirror = ks.value(node, "mirror")
    fields = [_property(p) for p in ks.children(node, "property")]
    ref = next((f.text for f in fields if f.name == "Reference"), "")
    unit = int(_num(ks.value(node, "unit", 1), 1))
    inst_ref, inst_unit = _instance_ref(node, root_uuid)
    if inst_ref:
        ref = inst_ref
        for f in fields:
            if f.name == "Reference":
                f.text = inst_ref
    if inst_unit:
        unit = inst_unit
    style = int(_num(ks.value(node, "body_style", ks.value(node, "convert", 1)), 1))
    lib_id = ks.unescape(ks.value(node, "lib_id", ""))
    lib_name = ks.value(node, "lib_name")
    return SymbolInstance(
        uuid=_uuid(node), lib_id=lib_id,
        lib_name=ks.unescape(lib_name) if lib_name else None,
        at=at, rot=rot, mirror=mirror if mirror in ("x", "y") else None,
        unit=unit, style=style, reference=ref, fields=fields,
        in_bom=ks.value(node, "in_bom", "yes") != "no",
        on_board=ks.value(node, "on_board", "yes") != "no",
        dnp=ks.value(node, "dnp", "no") == "yes",
        exclude_from_sim=ks.value(node, "exclude_from_sim", "no") == "yes",
        node=node)


def _label(node, kind):
    at, angle = _at(node)
    return Label(uuid=_uuid(node), kind=kind, text=_text(node), at=at, angle=angle,
                 effects=effects_of(node), shape=ks.value(node, "shape", "") or "",
                 fields=[_property(p) for p in ks.children(node, "property")],
                 node=node)


def _sheet(node):
    at, _ = _at(node)
    fields = [_property(p) for p in ks.children(node, "property")]
    name = next((f.text for f in fields if f.name in ("Sheetname", "Sheet name")), "")
    file = next((f.text for f in fields if f.name in ("Sheetfile", "Sheet file")), "")
    pins = []
    for pin in ks.children(node, "pin"):
        pat, pangle = _at(pin)
        vals = _atoms(pin)
        pins.append(SheetPin(uuid=_uuid(pin), name=_text(pin),
                             etype=vals[1] if len(vals) > 1 else "passive",
                             at=pat, angle=pangle, effects=effects_of(pin)))
    return Sheet(uuid=_uuid(node), at=at, size=_xy(ks.child(node, "size")),
                 name=name, file=file, pins=pins, fields=fields, node=node)


def _paper(root):
    vals = ks.values(root, "paper")
    size = vals[0] if vals else "A4"
    if size == "User" and len(vals) >= 3:
        w, h = _num(vals[1], 297), _num(vals[2], 210)
    else:
        w, h = PAPER_MM.get(size, PAPER_MM["A4"])
    if "portrait" in vals:
        w, h = min(w, h), max(w, h)
    return {"size": size, "w": w, "h": h, "portrait": "portrait" in vals}


def load_tree(root, path=""):
    if root.head != "kicad_sch":
        raise ValueError("not a KiCad schematic: %s" % (path or "<text>"))
    root_uuid = _uuid(root)
    libs = {}
    lib_node = ks.child(root, "lib_symbols")
    if lib_node is not None:
        for node in ks.children(lib_node, "symbol"):
            lib = load_lib_symbol(node)
            libs[lib.lib_id] = lib
    _flatten(libs)
    sch = Schematic(path=path, version=int(_num(ks.value(root, "version", 0))),
                    uuid=root_uuid, paper=_paper(root), lib_symbols=libs,
                    symbols=[], wires=[], junctions=[], no_connects=[],
                    bus_entries=[], labels=[], sheets=[], texts=[], graphics=[], images=[],
                    tree=root)
    for node in root[1:]:
        if not isinstance(node, ks.Node):
            continue
        head = node.head
        if head == "symbol":
            sch.symbols.append(_symbol(node, root_uuid))
        elif head in ("wire", "bus"):
            sch.wires.append(Wire(uuid=_uuid(node), kind=head, pts=_pts(node),
                                  width=_stroke_width(node), node=node))
        elif head == "junction":
            sch.junctions.append(Junction(uuid=_uuid(node), at=_at(node)[0],
                                          diameter=_num(ks.value(node, "diameter", 0)),
                                          node=node))
        elif head == "no_connect":
            sch.no_connects.append(NoConnect(uuid=_uuid(node), at=_at(node)[0], node=node))
        elif head == "bus_entry":
            sch.bus_entries.append(BusEntry(uuid=_uuid(node), at=_at(node)[0],
                                            size=_xy(ks.child(node, "size")), node=node))
        elif head == "label":
            sch.labels.append(_label(node, "local"))
        elif head == "global_label":
            sch.labels.append(_label(node, "global"))
        elif head == "hierarchical_label":
            sch.labels.append(_label(node, "hier"))
        elif head == "directive_label":
            sch.labels.append(_label(node, "directive"))
        elif head == "sheet":
            sch.sheets.append(_sheet(node))
        elif head == "image":
            data = ks.child(node, "data")
            sch.images.append(Image(uuid=_uuid(node), at=_at(node)[0],
                                    scale=_num(ks.value(node, "scale", 1), 1),
                                    data="".join(_atoms(data)) if data is not None else "", node=node))
        elif head in ("text", "text_box"):
            at, angle = _at(node)
            box = _xy(ks.child(node, "size")) if head == "text_box" else None
            eff = effects_of(node)
            if head == "text" and comments.is_carrier(_text(node)):
                sch.carriers.append(Carrier(uuid=_uuid(node), text=_text(node), node=node))
                continue
            sch.texts.append(Text(uuid=_uuid(node), text=_text(node), at=at,
                                  angle=angle, effects=eff, box=box,
                                  node=node))
        else:
            kind, data = _graphic_data(node)
            if kind:
                sch.graphics.append(Graphic(uuid=_uuid(node), kind=kind, data=data,
                                            width=_stroke_width(node), fill=_fill(node),
                                            node=node))
    return sch


def load_text(text, path=""):
    return load_tree(ks.parse(text), path)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return load_text(fh.read(), os.path.abspath(path))

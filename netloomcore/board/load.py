"""Load a .kicad_pcb into world-space board items (KiCad 7-10 formats).

Unlike the schematic (where symbols need a separate resolve step), board
items are resolved while loading: footprint children are placed into world
space and pads become outline polygons. Every item keeps its uuid so the
edit layer (scripts/netloom/pcb_model.py today, netloomcore commands later) can
address it. Nets are identified by name: KiCad 10 writes `(net "GND")`,
older files `(net 3 "GND")` with a numbered net table.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field

from .. import sexpr as ks
from . import shapes


def _num(text, default=0.0):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


def _atoms(node):
    return [a.text for a in node[1:] if isinstance(a, ks.Atom)] if node is not None else []


def _xy(node):
    vals = _atoms(node)
    return (_num(vals[0]) if vals else 0.0, _num(vals[1]) if len(vals) > 1 else 0.0)


def _at(node):
    vals = ks.values(node, "at")
    pos = (_num(vals[0]) if vals else 0.0, _num(vals[1]) if len(vals) > 1 else 0.0)
    return pos, (_num(vals[2]) if len(vals) > 2 else 0.0)


def _flag(node, name):
    if node is None:
        return False
    for item in node[1:]:
        if isinstance(item, ks.Atom) and not item.quoted and item.text == name:
            return True
        if isinstance(item, ks.Node) and item.head == name:
            vals = _atoms(item)
            return not vals or vals[0] not in ("no", "false")
    return False


def _text(node, index=1):
    item = node[index] if len(node) > index else None
    return ks.unescape(item.text) if isinstance(item, ks.Atom) else ""


def _uuid(node):
    return ks.value(node, "uuid", "") or ks.value(node, "tstamp", "") or ""


def _width(node):
    stroke = ks.child(node, "stroke")
    if stroke is not None:
        return _num(ks.value(stroke, "width", 0))
    return _num(ks.value(node, "width", 0))


def _filled(node):
    fill = ks.value(node, "fill")
    return fill in ("yes", "solid")


def _pts(node):
    pts = ks.child(node, "pts")
    if pts is None:
        return []
    out = []
    for item in pts[1:]:
        if isinstance(item, ks.Node) and item.head == "xy":
            out.append(_xy(item))
        elif isinstance(item, ks.Node) and item.head == "arc":
            s, m, e = (_xy(ks.child(item, k)) for k in ("start", "mid", "end"))
            out.extend(shapes.arc_points(s, m, e, 12)[(1 if out else 0):])
    return out


@dataclass
class Board:
    path: str
    version: int
    layers: list                      # [{"name", "type", "user"}] in file order
    footprints: list = field(default_factory=list)
    tracks: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    zones: list = field(default_factory=list)
    graphics: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    nets: list = field(default_factory=list)
    aux_origin: tuple = (0.0, 0.0)    # (setup (aux_axis_origin x y)); (0, 0) when absent
    tree: object = None

    @property
    def copper(self):
        return [l["name"] for l in self.layers if l["name"].endswith(".Cu")]


class _Nets:
    """Net names from either `(net N "name")` or `(net "name")`."""

    def __init__(self, root):
        self.by_code = {}
        for node in ks.children(root, "net"):
            vals = _atoms(node)
            if len(vals) >= 2:
                self.by_code[vals[0]] = ks.unescape(vals[1])
        self.names = set(n for n in self.by_code.values() if n)

    def of(self, node):
        net = ks.child(node, "net")
        if net is None:
            name = ks.value(node, "net_name")
            return ks.unescape(name) if name else ""
        vals = [a for a in net[1:] if isinstance(a, ks.Atom)]
        if not vals:
            return ""
        if len(vals) >= 2:
            name = ks.unescape(vals[1].text)
        elif vals[0].quoted:
            name = ks.unescape(vals[0].text)
        else:
            name = self.by_code.get(vals[0].text, "")
        if name:
            self.names.add(name)
        return name


# ---- graphics (footprint-local or board-level) ---------------------------- #

def _graphic(node, place):
    """fp_*/gr_* shape -> world dict, or None for unsupported/empty ones."""
    head = node.head.split("_", 1)[1] if "_" in node.head else node.head
    layer = ks.value(node, "layer", "")
    base = {"uuid": _uuid(node), "layer": ks.unescape(layer) if layer else "",
            "w": round(_width(node), 4), "filled": _filled(node)}
    if head == "line":
        a, b = place(_xy(ks.child(node, "start"))), place(_xy(ks.child(node, "end")))
        return dict(base, t="poly", pts=[a, b])
    if head == "rect":
        s, e = _xy(ks.child(node, "start")), _xy(ks.child(node, "end"))
        pts = [place(p) for p in ((s[0], s[1]), (e[0], s[1]), (e[0], e[1]), (s[0], e[1]))]
        return dict(base, t="polygon", pts=pts)
    if head == "circle":
        c = _xy(ks.child(node, "center"))
        end = _xy(ks.child(node, "end"))
        r = math.hypot(end[0] - c[0], end[1] - c[1])
        return dict(base, t="circle", c=place(c), r=r)
    if head == "arc":
        if ks.child(node, "mid") is None:
            return None
        pts = [place(p) for p in (_xy(ks.child(node, k)) for k in ("start", "mid", "end"))]
        return dict(base, t="poly", pts=shapes.arc_points(*pts))
    if head == "poly":
        pts = [place(p) for p in _pts(node)]
        return dict(base, t="polygon", pts=pts) if len(pts) >= 2 else None
    if head == "curve":
        pts = [place(p) for p in _pts(node)]
        return dict(base, t="bezier", pts=pts) if len(pts) == 4 else None
    return None


def _effects(node):
    eff = ks.child(node, "effects")
    size, thick, jh, jv, mirror = 1.0, 0.15, "center", "center", False
    if eff is not None:
        font = ks.child(eff, "font")
        if font is not None:
            vals = ks.values(font, "size")
            if vals:
                size = _num(vals[0], 1.0)
            thick = _num(ks.value(font, "thickness", size * 0.15), size * 0.15)
        just = ks.child(eff, "justify")
        for word in _atoms(just):
            if word in ("left", "right"):
                jh = word
            elif word in ("top", "bottom"):
                jv = word
            elif word == "mirror":
                mirror = True
    return {"size": size, "thick": thick, "jh": jh, "jv": jv, "mirror": mirror,
            "hidden": _flag(eff, "hide")}


def _text_item(node, text, place, subst):
    at, angle = _at(node)
    layer = ks.value(node, "layer", "")
    eff = _effects(node)
    for key, val in subst.items():
        text = text.replace("${%s}" % key, val)
    hidden = eff.pop("hidden") or _flag(node, "hide")
    return dict({"uuid": _uuid(node), "text": text, "at": place(at), "angle": angle % 360,
                 "layer": ks.unescape(layer) if layer else "", "hidden": hidden}, **eff)


# ---- footprints ----------------------------------------------------------- #

def _pad(node, origin, rot, nets):
    vals = _atoms(node)
    number = _text(node, 1)
    ptype = vals[1] if len(vals) > 1 else "smd"
    shape = vals[2] if len(vals) > 2 else "rect"
    local, angle = _at(node)
    center = shapes.place(origin, rot, local)
    size = _xy(ks.child(node, "size"))
    layers = [ks.unescape(l) for l in ks.values(node, "layers")]
    drill = None
    dnode = ks.child(node, "drill")
    if dnode is not None:
        dv = _atoms(dnode)
        if dv and dv[0] == "oval":
            drill = (_num(dv[1] if len(dv) > 1 else 0), _num(dv[2] if len(dv) > 2 else 0))
        elif dv:
            drill = (_num(dv[0]), _num(dv[0]))
    rratio = _num(ks.value(node, "roundrect_rratio", 0.25), 0.25)
    delta = _xy(ks.child(node, "rect_delta")) if ks.child(node, "rect_delta") is not None else (0.0, 0.0)
    pad = {"uuid": _uuid(node), "number": number, "type": ptype, "shape": shape,
           "at": center, "angle": angle % 360, "size": size, "layers": layers,
           "drill": drill, "net": nets.of(node), "polys": [], "circle": None}
    outline = pad_outline_world(shape, size, rratio, delta, center, angle)
    if outline is None:
        pad["circle"] = (center, size[0] / 2)
    else:
        pad["polys"].append(outline)
    if shape == "custom":
        prims = ks.child(node, "primitives")
        for prim in (prims[1:] if prims is not None else []):
            if not isinstance(prim, ks.Node):
                continue
            g = _graphic(prim, lambda p: shapes.place(center, angle, p))
            if g and g["t"] == "polygon":
                pad["polys"].append(g["pts"])
            elif g and g["t"] == "circle":
                pad["polys"].append([
                    (g["c"][0] + g["r"] * math.cos(k * math.pi / 8),
                     g["c"][1] + g["r"] * math.sin(k * math.pi / 8)) for k in range(16)])
    return pad


def pad_outline_world(shape, size, rratio, delta, center, angle):
    local = shapes.pad_outline(shape, size, rratio, delta)
    if local is None:
        return None
    return [shapes.place(center, angle, p) for p in local]


def _model(node):
    """First (model ...) of a footprint: path plus offset/rotate/scale triples."""
    m = ks.child(node, "model")
    if m is None:
        return None

    def triple(name, default):
        xyz = ks.child(m, name)
        xyz = ks.child(xyz, "xyz") if xyz is not None else None
        vals = _atoms(xyz) if xyz is not None else []
        if len(vals) < 3:
            return list(default)
        return [_num(v, d) for v, d in zip(vals[:3], default)]

    return {"path": _text(m, 1), "offset": triple("offset", (0, 0, 0)),
            "rotate": triple("rotate", (0, 0, 0)), "scale": triple("scale", (1, 1, 1))}


def _footprint(node, nets):
    origin, rot = _at(node)
    layer = ks.unescape(ks.value(node, "layer", "F.Cu"))
    props = {}
    texts = []
    place = lambda p: shapes.place(origin, rot, p)  # noqa: E731
    for prop in ks.children(node, "property"):
        name, value = _text(prop, 1), _text(prop, 2)
        props[name] = value
    subst = {"REFERENCE": props.get("Reference", ""), "VALUE": props.get("Value", "")}
    for prop in ks.children(node, "property"):
        if ks.child(prop, "at") is None or ks.value(prop, "layer") is None:
            continue
        item = _text_item(prop, _text(prop, 2), place, subst)
        item["field"] = _text(prop, 1)
        texts.append(item)
    for t in ks.children(node, "fp_text"):
        kind = _atoms(t)[0] if _atoms(t) else "user"
        if kind == "reference" and "Reference" not in props:
            props["Reference"] = _text(t, 2)
        if kind == "value" and "Value" not in props:
            props["Value"] = _text(t, 2)
        item = _text_item(t, _text(t, 2), place, subst)
        item["field"] = {"reference": "Reference", "value": "Value"}.get(kind, "")
        texts.append(item)
    graphics = []
    for child in node[1:]:
        if isinstance(child, ks.Node) and child.head.startswith("fp_") and child.head != "fp_text":
            g = _graphic(child, place)
            if g:
                graphics.append(g)
    pads = [_pad(p, origin, rot, nets) for p in ks.children(node, "pad")]
    attrs = _atoms(ks.child(node, "attr"))
    return {
        "uuid": _uuid(node), "lib": _text(node, 1),
        "ref": props.get("Reference", ""), "value": props.get("Value", ""),
        "footprint_props": {k: v for k, v in props.items()
                            if k not in ("Reference", "Value") and v},
        "at": origin, "rot": rot % 360, "side": "B" if layer.startswith("B.") else "F",
        "locked": _flag(node, "locked"), "attrs": attrs,
        "graphics": graphics, "texts": texts, "pads": pads, "model": _model(node),
    }


def _zone(node, nets):
    layers = [ks.unescape(l) for l in ks.values(node, "layers")]
    if not layers and ks.value(node, "layer"):
        layers = [ks.unescape(ks.value(node, "layer"))]
    poly = ks.child(node, "polygon")
    fills = []
    for fp in ks.children(node, "filled_polygon"):
        lay = ks.value(fp, "layer")
        pts = _pts(fp)
        if pts:
            fills.append({"layer": ks.unescape(lay) if lay else (layers[0] if layers else ""),
                          "pts": pts})
    ko = ks.child(node, "keepout")
    flags = {}
    if ko is not None:
        for name in ("tracks", "vias", "pads", "copperpour", "footprints"):
            flags[name] = (ks.value(ko, name, "") or "").strip() != "allowed"
    return {"uuid": _uuid(node), "net": nets.of(node), "layers": layers,
            "name": ks.unescape(ks.value(node, "name", "") or ""),
            "keepout": ko is not None, "flags": flags,
            "outline": _pts(poly) if poly is not None else [], "fills": fills}


def load_tree(root, path=""):
    if root.head != "kicad_pcb":
        raise ValueError("not a KiCad board: %s" % (path or "<text>"))
    layers = []
    lnode = ks.child(root, "layers")
    for item in (lnode[1:] if lnode is not None else []):
        if isinstance(item, ks.Node):
            vals = _atoms(item)
            name = ks.unescape(item[1].text) if len(item) > 1 else ""
            layers.append({"name": name, "type": vals[1] if len(vals) > 1 else "",
                           "user": ks.unescape(vals[2]) if len(vals) > 2 else name})
    nets = _Nets(root)
    board = Board(path=path, version=int(_num(ks.value(root, "version", 0))),
                  layers=layers, tree=root)
    ident = lambda p: p  # noqa: E731
    for node in root[1:]:
        if not isinstance(node, ks.Node):
            continue
        head = node.head
        if head in ("footprint", "module"):          # module: KiCad 5 files
            board.footprints.append(_footprint(node, nets))
        elif head == "segment":
            board.tracks.append({"uuid": _uuid(node), "t": "seg",
                                 "a": _xy(ks.child(node, "start")),
                                 "b": _xy(ks.child(node, "end")),
                                 "w": _num(ks.value(node, "width", 0.25)),
                                 "layer": ks.unescape(ks.value(node, "layer", "F.Cu")),
                                 "net": nets.of(node), "locked": _flag(node, "locked")})
        elif head == "arc":
            s, m, e = (_xy(ks.child(node, k)) for k in ("start", "mid", "end"))
            board.tracks.append({"uuid": _uuid(node), "t": "arc", "a": s, "m": m, "b": e,
                                 "pts": shapes.arc_points(s, m, e),
                                 "w": _num(ks.value(node, "width", 0.25)),
                                 "layer": ks.unescape(ks.value(node, "layer", "F.Cu")),
                                 "net": nets.of(node), "locked": _flag(node, "locked")})
        elif head == "via":
            pos, _ = _at(node)
            board.vias.append({"uuid": _uuid(node), "at": pos,
                               "d": _num(ks.value(node, "size", 0.6)),
                               "drill": _num(ks.value(node, "drill", 0.3)),
                               "layers": [ks.unescape(l) for l in ks.values(node, "layers")]
                               or ["F.Cu", "B.Cu"],
                               "net": nets.of(node)})
        elif head == "zone":
            board.zones.append(_zone(node, nets))
        elif head in ("gr_text", "gr_text_box"):
            board.texts.append(_text_item(node, _text(node, 1), ident, {}))
        elif head.startswith("gr_"):
            g = _graphic(node, ident)
            if g:
                board.graphics.append(g)
    setup = ks.child(root, "setup")
    aux = ks.values(setup, "aux_axis_origin") if setup is not None else []
    if len(aux) >= 2:
        board.aux_origin = (_num(aux[0]), _num(aux[1]))
    board.nets = sorted(n for n in nets.names if n)
    return board


def load_text(text, path=""):
    return load_tree(ks.parse(text), path)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return load_text(fh.read(), os.path.abspath(path))

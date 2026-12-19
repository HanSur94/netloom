"""Resolve placed symbols into world-space geometry (pure, no I/O).

Everything returned is in sheet millimetres, Y down, with rotation, mirror,
unit and body style applied — the client never sees library coordinates.

Text placement is exact without knowing glyph widths: a text is sent as an
anchor, a draw angle (0 or 90, always readable) and a justification. KiCad
keeps symbol texts readable by toggling horizontal/vertical when the symbol
turns a quarter, and re-derives the justification from the transformed text
box; `text_frame` does the same with the orientation matrices.
"""

from __future__ import annotations

import math

from .. import geom
from .model import Effects

DEFAULT_LINE = 0.1524          # 6 mil: KiCad's default symbol/wire pen
PIN_TEXT_MARGIN = 0.2          # gap between a pin line and its name/number
INVERT_RADIUS = 0.635          # "inverted" pin bubble
CLOCK_SIZE = 0.635             # "clock" pin wedge half-height

_JX = {"left": 1, "center": 0, "right": -1}
_JY = {"top": 1, "center": 0, "bottom": -1}
_JX_NAME = {1: "left", 0: "center", -1: "right"}
_JY_NAME = {1: "top", 0: "center", -1: "bottom"}


def text_frame(own_angle, matrix, jh, jv):
    """(draw_angle, jh, jv) for a text whose box is anchored with (jh, jv) in
    its own frame rotated by own_angle, after the symbol matrix is applied."""
    cx, cy = _JX.get(jh, 0), _JY.get(jv, 0)
    full = geom.matmul(matrix, geom.rot_matrix(own_angle))
    for draw in (0, 90):
        q = geom.matmul(geom.invert(geom.rot_matrix(draw)), full)
        if q[1] == 0 and q[2] == 0:
            return draw, _JX_NAME[q[0] * cx], _JY_NAME[q[3] * cy]
    return 0, jh, jv                      # not reachable for quarter turns


def text_item(text, at, angle, size, jh="center", jv="center", **extra):
    out = {"t": "text", "text": text, "at": geom.pt(at), "angle": angle,
           "size": geom.r4(size), "jh": jh, "jv": jv}
    out.update(extra)
    return out


class Placement:
    """Library -> world transform of one placed symbol."""

    def __init__(self, at, rot, mirror):
        self.origin = at
        self.matrix = geom.symbol_matrix(rot, mirror)

    def point(self, lib_pt):
        return geom.add(self.origin, geom.apply(self.matrix, geom.lib_to_local(lib_pt)))

    def direction(self, lib_angle):
        """Unit vector (ints) of a library angle (Y-up, CCW) in world space."""
        a = geom.norm_angle(lib_angle)
        local = {0: (1, 0), 90: (0, -1), 180: (-1, 0), 270: (0, 1)}[a]
        return geom.apply(self.matrix, local)


def _width(w):
    return geom.r4(w if w and w > 0 else DEFAULT_LINE)


def _active(item, unit, style):
    return item.unit in (0, unit) and item.style in (0, style)


def _graphic(g, place, box):
    d = g.data
    base = {"w": _width(g.width), "fill": g.fill}
    if g.kind == "rect":
        a, b = place.point(d["start"]), place.point(d["end"])
        box.add(a).add(b)
        return dict(base, t="rect", a=geom.pt(a), b=geom.pt(b))
    if g.kind in ("poly", "bezier"):
        pts = [place.point(p) for p in d["pts"]]
        for p in pts:
            box.add(p)
        return dict(base, t=g.kind, pts=[geom.pt(p) for p in pts])
    if g.kind == "circle":
        c = place.point(d["center"])
        r = d["radius"]
        box.add(c, r)
        return dict(base, t="circle", c=geom.pt(c), r=geom.r4(r))
    if g.kind == "arc":
        s, m, e = (place.point(d[k]) for k in ("start", "mid", "end"))
        box.merge(geom.arc_bbox(s, m, e))
        return dict(base, t="arc", s=geom.pt(s), m=geom.pt(m), e=geom.pt(e))
    if g.kind == "text":
        eff = d["effects"]
        if eff.hidden:
            return None
        at = place.point(d["at"])
        # library text angles are in the Y-up frame; quarter turns map 1:1
        angle, jh, jv = text_frame(d["angle"], place.matrix, eff.justify_h,
                                   eff.justify_v)
        box.add(at)
        return text_item(d["text"], at, angle, eff.size[0], jh, jv)
    return None


def _pin_shape(pin, p, q, d, out):
    """Extra pin decorations (inversion bubble, clock wedge) in world space."""
    if pin.shape in ("inverted", "inverted_clock"):
        c = geom.sub(q, geom.scale(d, INVERT_RADIUS))
        out.append({"t": "circle", "c": geom.pt(c), "r": INVERT_RADIUS,
                    "w": DEFAULT_LINE, "fill": "none"})
    if pin.shape in ("clock", "inverted_clock", "clock_low", "falling_edge_clock"):
        n = (-d[1], d[0])
        tip = geom.add(q, geom.scale(d, CLOCK_SIZE))
        a = geom.add(q, geom.scale(n, CLOCK_SIZE))
        b = geom.sub(q, geom.scale(n, CLOCK_SIZE))
        out.append({"t": "poly", "pts": [geom.pt(a), geom.pt(tip), geom.pt(b)],
                    "w": DEFAULT_LINE, "fill": "none"})


def _text_axes(d):
    """For a pin running along world unit vector d: (draw angle, text +x
    axis, text 'up' axis) — horizontal pins get horizontal text, vertical
    pins text that reads bottom-to-top."""
    if d[1] == 0:
        return 0, (1, 0), (0, -1)
    return 90, (0, -1), (-1, 0)


def _pin_texts(lib, pin, p, q, d):
    out = []
    name = "" if pin.name in ("~", "") else pin.name
    show_name = bool(name) and not lib.pin_names_hidden
    show_num = bool(pin.number) and not lib.pin_numbers_hidden
    angle, xaxis, up = _text_axes(d)
    mid = geom.scale(geom.add(p, q), 0.5)
    if lib.pin_name_offset > 0:
        if show_name:
            at = geom.add(q, geom.scale(d, lib.pin_name_offset))
            jh = "left" if tuple(d) == xaxis else "right"
            out.append(text_item(name, at, angle, pin.name_size, jh, "center",
                                 role="pin-name"))
        if show_num:
            at = geom.add(mid, geom.scale(up, PIN_TEXT_MARGIN))
            out.append(text_item(pin.number, at, angle, pin.number_size, "center",
                                 "bottom", role="pin-number"))
    else:
        if show_name:
            at = geom.add(mid, geom.scale(up, PIN_TEXT_MARGIN))
            out.append(text_item(name, at, angle, pin.name_size, "center", "bottom",
                                 role="pin-name"))
        if show_num:
            at = geom.sub(mid, geom.scale(up, PIN_TEXT_MARGIN))
            out.append(text_item(pin.number, at, angle, pin.number_size, "center",
                                 "top", role="pin-number"))
    return out


def _unit_suffix(unit):
    """KiCad unit letters: 1 -> A, 26 -> Z, 27 -> AA."""
    s = ""
    while unit > 0:
        unit, rem = divmod(unit - 1, 26)
        s = chr(ord("A") + rem) + s
    return s


def _fields(sym, lib, place):
    out = []
    for f in sym.fields:
        text = f.text
        if f.name == "Reference" and lib is not None and lib.unit_count > 1:
            text = text + _unit_suffix(sym.unit)
        angle, jh, jv = text_frame(f.angle, place.matrix, f.effects.justify_h,
                                   f.effects.justify_v)
        out.append({"name": f.name, "text": text, "at": geom.pt(f.at),
                    "angle": angle, "size": geom.r4(f.effects.size[0]),
                    "jh": jh, "jv": jv, "hidden": f.hidden,
                    "bold": f.effects.bold, "italic": f.effects.italic})
    return out


def resolve_symbol(sym, lib):
    """One placed symbol -> document dict (graphics, pins, fields, bbox)."""
    place = Placement(sym.at, sym.rot, sym.mirror)
    box = geom.BBox()
    graphics, pins, pin_texts = [], [], []
    value = sym.field("Value")
    out = {
        "uuid": sym.uuid, "lib_id": sym.lib_id, "ref": sym.reference,
        "value": value.text if value else "", "unit": sym.unit,
        "at": geom.pt(sym.at), "rot": geom.norm_angle(sym.rot), "mirror": sym.mirror,
        "matrix": list(place.matrix), "power": bool(lib and lib.power),
        "dnp": sym.dnp, "in_bom": sym.in_bom, "on_board": sym.on_board,
        "exclude_from_sim": sym.exclude_from_sim,
        "missing": lib is None,
    }
    if lib is None:
        box.add(sym.at, 2.54)
        graphics.append({"t": "rect", "a": geom.pt((sym.at[0] - 2.54, sym.at[1] - 2.54)),
                         "b": geom.pt((sym.at[0] + 2.54, sym.at[1] + 2.54)),
                         "w": DEFAULT_LINE, "fill": "none"})
    else:
        for g in lib.graphics:
            if _active(g, sym.unit, sym.style):
                item = _graphic(g, place, box)
                if item:
                    graphics.append(item)
        for pin in lib.pins:
            if not _active(pin, sym.unit, sym.style):
                continue
            p = place.point(pin.at)
            d = place.direction(pin.angle)
            q = geom.add(p, geom.scale(d, pin.length))
            pins.append({"number": pin.number, "name": pin.name, "type": pin.etype,
                         "shape": pin.shape, "at": geom.pt(p), "end": geom.pt(q),
                         "hidden": pin.hidden})
            box.add(p).add(q)
            if not pin.hidden:
                _pin_shape(pin, p, q, d, graphics)
                pin_texts.extend(_pin_texts(lib, pin, p, q, d))
    out["graphics"] = graphics
    out["pins"] = pins
    out["pin_texts"] = pin_texts
    out["fields"] = _fields(sym, lib, place)
    if lib is not None:              # what the footprint browser filters on (CvPcb's)
        filt = next((f.text for f in lib.fields if f.name == "ki_fp_filters"), "")
        out["fp_filters"] = filt.split()
        out["pin_count"] = len({p.number for p in lib.pins if p.number})
    out["bbox"] = box.to_list() or geom.pt(sym.at) * 2
    out["detached"] = _detached(sym, lib, place, out["bbox"])
    return out


DETACHED_MM = 5.0


def _detached(sym, lib, place, bbox):
    """True when a visible Reference / Value sits far from where the library
    puts it for this placement *and* well clear of the body: texts left
    behind when a symbol moved (hand-placed texts next to the part are fine)."""
    if lib is None:
        return False
    for name in ("Reference", "Value"):
        f, lp = sym.field(name), next((x for x in lib.fields if x.name == name), None)
        if f is None or lp is None or f.hidden or not f.text:
            continue
        want = place.point(lp.at)
        dx = max(bbox[0] - f.at[0], 0, f.at[0] - bbox[2])
        dy = max(bbox[1] - f.at[1], 0, f.at[1] - bbox[3])
        if math.hypot(f.at[0] - want[0], f.at[1] - want[1]) > DETACHED_MM and \
                math.hypot(dx, dy) > DETACHED_MM:
            return True
    return False


# ---- sheet-level items ---------------------------------------------------- #

def sheet_graphic(g):
    """Sheet-level drawing (already in world space) -> (dict, bbox)."""
    box = geom.BBox()
    d = g.data
    base = {"uuid": g.uuid, "w": _width(g.width), "fill": g.fill}
    if g.kind == "rect":
        box.add(d["start"]).add(d["end"])
        return dict(base, t="rect", a=geom.pt(d["start"]), b=geom.pt(d["end"])), box
    if g.kind in ("poly", "bezier"):
        for p in d["pts"]:
            box.add(p)
        return dict(base, t=g.kind, pts=[geom.pt(p) for p in d["pts"]]), box
    if g.kind == "circle":
        box.add(d["center"], d["radius"])
        return dict(base, t="circle", c=geom.pt(d["center"]), r=geom.r4(d["radius"])), box
    if g.kind == "arc":
        box.merge(geom.arc_bbox(d["start"], d["mid"], d["end"]))
        return dict(base, t="arc", s=geom.pt(d["start"]), m=geom.pt(d["mid"]),
                    e=geom.pt(d["end"])), box
    return None, box


def label_frame(angle):
    """Label spin -> (draw angle, jh): 0 reads right, 180 left (right-
    justified), 90 up, 270 down (vertical text, right-justified)."""
    a = geom.norm_angle(angle)
    return (0 if a in (0, 180) else 90), ("left" if a in (0, 90) else "right")


def effects_dict(eff: Effects):
    return {"size": geom.r4(eff.size[0]), "jh": eff.justify_h, "jv": eff.justify_v,
            "hidden": eff.hidden, "bold": eff.bold, "italic": eff.italic}


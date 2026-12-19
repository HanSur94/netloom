#!/usr/bin/env python3
"""dxf_outline - read one DXF layer into closed board-outline loops.

Usage (as a module):
  list_layers(path)            -> ["0", "OUTLINE", ...]
  plan_outline(path, layer)    -> plan dict (plain data, board millimetres)

The plan:
  {"layer", "layers", "unit", "loops", "width_mm", "height_mm", "skipped"}
  loops[i] = {"segments": [...], "area_mm2": float, "hole_candidate": bool}
  segment  = {"kind": "line", "start", "end"}
           | {"kind": "arc", "start", "mid", "end", "center", "radius", "ccw"}
           | {"kind": "circle", "center", "radius"}
  skipped  = {"TEXT": 2, ...}  entities on the layer that are not imported

Board coordinates are mm with Y pointing down (DXF's Y is flipped, not
mirrored). Only reading a file needs ezdxf (requirements-dxf.txt); the joining
and geometry work on plain segment dicts. Writes no file.
"""

import math
import os

JOIN_TOL_MM = 1e-6
MOUNTING_HOLE_MAX_DIAMETER_MM = 6.5
SUPPORTED_TYPES = ("LINE", "ARC", "CIRCLE", "LWPOLYLINE")

# $INSUNITS code -> mm per unit; missing, 0 and unlisted codes read as mm.
_UNIT_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 13: 0.001,
            14: 100.0, 15: 10000.0}
_UNIT_NAME = {1: "in", 2: "ft", 5: "cm", 6: "m", 13: "um", 14: "dm", 15: "dam"}


class DxfOutlineError(Exception):
    """A DXF layer cannot be turned into an outline; the message says why."""

    def __init__(self, message, point=None):
        super().__init__(message)
        self.point = point


def _fmt(p):
    return "(%.3f, %.3f)" % (p[0] + 0.0, p[1] + 0.0)


# ---- segment geometry -----------------------------------------------------

def arc_from_center(center, radius, start_deg, end_deg):
    """DXF ARC: counter-clockwise from start_deg to end_deg."""
    a0 = math.radians(start_deg)
    sweep = math.radians((end_deg - start_deg) % 360.0)
    pt = lambda a: (center[0] + radius * math.cos(a), center[1] + radius * math.sin(a))
    return {"kind": "arc", "start": pt(a0), "mid": pt(a0 + sweep / 2),
            "end": pt(a0 + sweep), "center": tuple(center), "radius": radius,
            "ccw": True}


def arc_from_bulge(p1, p2, bulge):
    """Polyline segment p1->p2 with a DXF bulge (tan(sweep/4); + is ccw)."""
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    d = math.hypot(dx, dy)
    rn = (dy / d, -dx / d)  # right of travel
    s = bulge * d / 2.0
    mid = ((p1[0] + p2[0]) / 2 + s * rn[0], (p1[1] + p2[1]) / 2 + s * rn[1])
    r = d * (1 + bulge * bulge) / (4 * abs(bulge))
    sign = 1.0 if bulge > 0 else -1.0
    center = (mid[0] - sign * r * rn[0], mid[1] - sign * r * rn[1])
    return {"kind": "arc", "start": tuple(p1), "mid": mid, "end": tuple(p2),
            "center": center, "radius": r, "ccw": bulge > 0}


def _reversed(seg):
    if seg["kind"] == "line":
        return {"kind": "line", "start": seg["end"], "end": seg["start"]}
    if seg["kind"] == "arc":
        return dict(seg, start=seg["end"], end=seg["start"], ccw=not seg["ccw"])
    return seg


def _arc_sweep(arc):
    cx, cy = arc["center"]
    a0 = math.atan2(arc["start"][1] - cy, arc["start"][0] - cx)
    a1 = math.atan2(arc["end"][1] - cy, arc["end"][0] - cx)
    if arc["ccw"]:
        return a0, (a1 - a0) % (2 * math.pi)
    return a0, -((a0 - a1) % (2 * math.pi))


def _arc_points(arc, n=48):
    a0, sweep = _arc_sweep(arc)
    cx, cy = arc["center"]
    r = arc["radius"]
    return [(cx + r * math.cos(a0 + sweep * i / n), cy + r * math.sin(a0 + sweep * i / n))
            for i in range(n + 1)]


def _extent_points(seg):
    """Points whose bounding box is the segment's bounding box."""
    if seg["kind"] == "line":
        return [seg["start"], seg["end"]]
    cx, cy = seg["center"]
    r = seg["radius"]
    if seg["kind"] == "circle":
        return [(cx - r, cy - r), (cx + r, cy + r)]
    pts = [seg["start"], seg["end"]]
    a0, sweep = _arc_sweep(seg)
    for k in range(4):
        a = k * math.pi / 2
        t = (a - a0) % (2 * math.pi) if sweep >= 0 else -((a0 - a) % (2 * math.pi))
        if abs(t) <= abs(sweep):
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _polygon(loop):
    pts = []
    for seg in loop:
        if seg["kind"] == "arc":
            pts.extend(_arc_points(seg)[:-1])
        elif seg["kind"] == "line":
            pts.append(seg["start"])
        else:
            n = 48
            cx, cy = seg["center"]
            pts.extend((cx + seg["radius"] * math.cos(2 * math.pi * i / n),
                        cy + seg["radius"] * math.sin(2 * math.pi * i / n))
                       for i in range(n))
    return pts


def _area(loop):
    pts = _polygon(loop)
    return abs(sum(pts[i][0] * pts[(i + 1) % len(pts)][1]
                   - pts[(i + 1) % len(pts)][0] * pts[i][1]
                   for i in range(len(pts)))) / 2.0


def _inside(pt, loop):
    poly = _polygon(loop)
    x, y = pt
    inside = False
    for i in range(len(poly)):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % len(poly)]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


# ---- joining --------------------------------------------------------------

def join_loops(segments, tol=JOIN_TOL_MM):
    """Join line/arc segments (any order/direction) into closed loops.

    Returns a list of loops (lists of segments, each end equal to the next
    start, the last end to the first start). Raises DxfOutlineError for an open
    outline, a branch, or a segment that cannot be joined.
    """
    # Cluster the segment ends into nodes.
    ends = [(i, e) for i in range(len(segments)) for e in (0, 1)]
    pts = [segments[i]["start" if e == 0 else "end"] for i, e in ends]
    node = list(range(len(ends)))

    def find(a):
        while node[a] != a:
            node[a] = node[node[a]]
            a = node[a]
        return a

    for a in range(len(pts)):
        for b in range(a + 1, len(pts)):
            if abs(pts[a][0] - pts[b][0]) <= tol and abs(pts[a][1] - pts[b][1]) <= tol:
                node[find(b)] = find(a)

    at_node = {}
    for k, (i, e) in enumerate(ends):
        at_node.setdefault(find(k), []).append((i, e, pts[k]))

    for members in at_node.values():
        where = members[0][2]
        if len({m[0] for m in members}) == 1 and len(members) == 2:
            raise DxfOutlineError(
                "unjoinable segment (zero length or closing on itself) at %s"
                % _fmt(where), where)
        if len(members) == 1:
            raise DxfOutlineError(
                "open outline: open end at %s" % _fmt(where), where)
        if len(members) > 2:
            raise DxfOutlineError(
                "branch: %d segment ends meet at %s" % (len(members), _fmt(where)),
                where)

    used = [False] * len(segments)
    loops = []
    for first in range(len(segments)):
        if used[first]:
            continue
        loop = []
        cur, rev = first, False
        while True:
            used[cur] = True
            seg = _reversed(segments[cur]) if rev else segments[cur]
            loop.append(dict(seg))
            end_k = ends.index((cur, 0 if rev else 1))
            nxt = [m for m in at_node[find(end_k)] if m[0] != cur][0]
            if nxt[0] == first:
                break
            cur, rev = nxt[0], nxt[1] == 1
        for a, b in zip(loop, loop[1:]):
            b["start"] = a["end"]
        loop[-1]["end"] = loop[0]["start"]
        loops.append(loop)
    return loops


# ---- plan -----------------------------------------------------------------

def flip_y(loops):
    """DXF (Y up) -> board (Y down): negate Y; arcs keep their drawn side."""
    f = lambda p: (p[0], 0.0 - p[1])
    out = []
    for loop in loops:
        new = []
        for s in loop:
            n = dict(s)
            for key in ("start", "mid", "end", "center"):
                if key in n:
                    n[key] = f(n[key])
            if n["kind"] == "arc":
                n["ccw"] = not n["ccw"]
            new.append(n)
        out.append(new)
    return out


def hole_candidates(loops):
    """Per loop: a circle inside the largest-area loop, diameter <= the limit."""
    if not loops:
        return []
    areas = [_area(lp) for lp in loops]
    outer = areas.index(max(areas))
    return [i != outer and len(lp) == 1 and lp[0]["kind"] == "circle"
            and 2 * lp[0]["radius"] <= MOUNTING_HOLE_MAX_DIAMETER_MM + 1e-9
            and _inside(lp[0]["center"], loops[outer])
            for i, lp in enumerate(loops)]


def build_plan(pieces, closed, circles, *, layer, layers, skipped, unit="mm"):
    """Plan from plain geometry in mm, DXF orientation.

    pieces: loose line/arc segments to join; closed: segment lists that are
    closed loops already (closed polylines); circles: circle segments.
    """
    if not (pieces or closed or circles):
        raise DxfOutlineError(
            "no supported entity (%s) found on layer %r"
            % (", ".join(SUPPORTED_TYPES), layer))
    try:
        loops = join_loops(pieces) if pieces else []
    except DxfOutlineError as e:
        if e.point is None:
            raise
        raise DxfOutlineError(
            "%s [DXF mm; board mm %s]" % (e, _fmt((e.point[0], -e.point[1]))),
            e.point) from None
    loops = flip_y(loops + [list(c) for c in closed] + [[c] for c in circles])
    flags = hole_candidates(loops)
    pts = [p for lp in loops for s in lp for p in _extent_points(s)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return {
        "layer": layer,
        "layers": list(layers),
        "unit": unit,
        "loops": [{"segments": lp, "area_mm2": _area(lp), "hole_candidate": fl}
                  for lp, fl in zip(loops, flags)],
        "width_mm": max(xs) - min(xs),
        "height_mm": max(ys) - min(ys),
        "skipped": dict(skipped),
    }


# ---- reading --------------------------------------------------------------

MAX_DXF_BYTES = 4 * 1024 * 1024


def _plain(text):
    """(layer names, $INSUNITS, entities) of an ASCII DXF, read without ezdxf.

    Covers what an outline needs: LINE, ARC, CIRCLE, LWPOLYLINE of the
    ENTITIES section. entity = (type, layer, data) as _entities returns it.
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    pairs = []
    for i in range(0, len(lines) - 1, 2):
        try:
            pairs.append((int(lines[i].strip()), lines[i + 1].strip()))
        except ValueError:
            raise DxfOutlineError("not a valid DXF file: line %d is not a group code"
                                  % (i + 1)) from None
    if not any(c == 0 and v == "SECTION" for c, v in pairs):
        raise DxfOutlineError("not a valid DXF file: it has no SECTION")
    section, units, layers, entities, cur, last_var = None, 0, [], [], None, None
    in_layer_table = False

    def num(v):
        try:
            return float(v)
        except ValueError:
            raise DxfOutlineError("not a valid DXF file: %r is not a number" % v) from None

    def close():
        if cur is None:
            return
        t, g = cur["type"], cur["groups"]
        one = lambda code, default=0.0: num(next((v for c, v in g if c == code), default))
        layer = next((v for c, v in g if c == 8), "0")
        if t == "LINE":
            data = ((one(10), one(20)), (one(11), one(21)))
        elif t == "ARC":
            data = ((one(10), one(20)), one(40), one(50), one(51))
        elif t == "CIRCLE":
            data = ((one(10), one(20)), one(40))
        elif t == "LWPOLYLINE":
            pts = []
            for c, v in g:
                if c == 10:
                    pts.append([num(v), 0.0, 0.0])
                elif c == 20 and pts:
                    pts[-1][1] = num(v)
                elif c == 42 and pts:
                    pts[-1][2] = num(v)
            data = ([tuple(q) for q in pts], bool(int(one(70)) & 1))
        else:
            data = None
        entities.append((t, layer, data))

    for code, value in pairs:
        if code == 0:
            if section == "ENTITIES":
                close()
                cur = None
            if value == "SECTION":
                section = "?"
            elif value == "ENDSEC":
                section = None
            elif section == "ENTITIES":
                cur = {"type": value, "groups": []}
            in_layer_table = section == "TABLES" and value == "LAYER"
        elif code == 2 and section == "?":
            section = value
        elif section == "HEADER":
            if code == 9:
                last_var = value
            elif last_var == "$INSUNITS" and code == 70:
                units = int(num(value))
        elif section == "TABLES" and in_layer_table and code == 2:
            layers.append(value)
        elif cur is not None:
            cur["groups"].append((code, value))
    for _t, layer, _d in entities:
        if layer not in layers:
            layers.append(layer)
    return layers or ["0"], units, entities


def _layer_names(doc):
    """Layer names of an ezdxf document; ezdxf adds AutoCAD's own non-plotting "Defpoints"."""
    return [lay.dxf.name for lay in doc.layers if lay.dxf.name != "Defpoints"]


def _entities(doc):
    """(layer names, $INSUNITS, entities) of an ezdxf document."""
    out = []
    for e in doc.modelspace():
        t = e.dxftype()
        if t == "LINE":
            data = (tuple(e.dxf.start)[:2], tuple(e.dxf.end)[:2])
        elif t == "ARC":
            data = (tuple(e.dxf.center)[:2], float(e.dxf.radius),
                    float(e.dxf.start_angle), float(e.dxf.end_angle))
        elif t == "CIRCLE":
            data = (tuple(e.dxf.center)[:2], float(e.dxf.radius))
        elif t == "LWPOLYLINE":
            data = ([tuple(p) for p in e.get_points("xyb")], bool(e.closed))
        else:
            data = None
        out.append((t, e.dxf.layer, data))
    return _layer_names(doc), doc.header.get("$INSUNITS", 0), out


def _read(path):
    try:
        import ezdxf
    except ImportError:
        raise DxfOutlineError(
            "reading DXF files needs the Python package ezdxf; install it with "
            "'pip install -r requirements-dxf.txt'") from None
    if not path or not os.path.isfile(path):
        raise DxfOutlineError("DXF file not found: %s" % (path,))
    try:
        return ezdxf.readfile(path)
    except ezdxf.DXFError as e:
        raise DxfOutlineError("not a valid DXF file: %s (%s)" % (path, e)) from None
    except (OSError, UnicodeDecodeError) as e:
        raise DxfOutlineError("cannot read DXF file %s: %s" % (path, e)) from None


def _read_text(text):
    """(layers, units, entities) of DXF text: ezdxf when installed, else the
    built-in reader for plain ASCII files."""
    if not isinstance(text, str) or not text.strip():
        raise DxfOutlineError("the DXF file is empty")
    if len(text.encode("utf-8", "replace")) > MAX_DXF_BYTES:
        raise DxfOutlineError("the DXF file is over %d MB" % (MAX_DXF_BYTES >> 20))
    try:
        import ezdxf
    except ImportError:
        return _plain(text)
    if "SECTION" not in text:  # ezdxf reads such text as an empty drawing
        raise DxfOutlineError("not a valid DXF file: it has no SECTION")
    import io
    try:
        return _entities(ezdxf.read(io.StringIO(text)))
    except ezdxf.DXFError as e:
        try:                                 # minimal files ezdxf is too strict for
            return _plain(text)
        except DxfOutlineError:
            raise DxfOutlineError("not a valid DXF file (%s)" % e) from None


def list_layers(path):
    return [lay.dxf.name for lay in _read(path).layers]


def _plan(layers, code, entities, layer):
    k = _UNIT_MM.get(code, 1.0)
    sc = lambda p: (float(p[0]) * k, float(p[1]) * k)
    pieces, closed, circles, skipped = [], [], [], {}
    for t, on, data in entities:
        if on != layer:
            continue
        if t == "LINE":
            pieces.append({"kind": "line", "start": sc(data[0]), "end": sc(data[1])})
        elif t == "ARC":
            pieces.append(arc_from_center(sc(data[0]), data[1] * k, data[2], data[3]))
        elif t == "CIRCLE":
            circles.append({"kind": "circle", "center": sc(data[0]), "radius": data[1] * k})
        elif t == "LWPOLYLINE":
            pts, is_closed = data
            v = [(sc(p), float(p[2])) for p in pts]
            n = len(v) if is_closed else len(v) - 1
            segs = []
            for i in range(n):
                (p1, b), (p2, _) = v[i], v[(i + 1) % len(v)]
                if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) <= JOIN_TOL_MM:
                    continue
                segs.append(arc_from_bulge(p1, p2, b) if abs(b) > 1e-12
                            else {"kind": "line", "start": p1, "end": p2})
            if is_closed:
                closed.append(segs)
            else:
                pieces.extend(segs)
        else:
            skipped[t] = skipped.get(t, 0) + 1
    return build_plan(pieces, closed, circles, layer=layer, layers=layers,
                      skipped=skipped, unit=_UNIT_NAME.get(code, "mm"))


def plan_outline(path, layer):
    return _plan(*_entities(_read(path)), layer)


def layers_of_text(text):
    return _read_text(text)[0]


def plan_text(text, layer):
    """plan_outline for DXF text (an upload); the layer must exist."""
    layers, code, entities = _read_text(text)
    if layer not in layers:
        raise DxfOutlineError("the DXF file has no layer %r (it has: %s)"
                              % (layer, ", ".join(layers[:20])))
    return _plan(layers, code, entities, layer)

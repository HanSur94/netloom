"""Mounting holes in all four corners of a board, as one ledger entry.

Both entries (the PCB command `add-mounting-holes` and the agent tool
`design.mounting-holes`) call place(): it computes the four centres from the
Edge.Cuts outline, checks that every one is clear of the outline and of what
is already on the board, and adds the four library footprints in ONE edit.
Anything it cannot place cleanly it refuses as a whole (MountingHoleError, a
ValueError) before the board is touched; nothing existing is moved or changed.
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import board_sync  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
import project_new  # noqa: E402
from netloomcore import footprints as fplib  # noqa: E402

EDGE = "Edge.Cuts"
INSET = 4.0                 # mm, hole centre to each adjacent edge (and to a corner arc)
SIZES = {"M2": "MountingHole:MountingHole_2.2mm_M2",
         "M2.5": "MountingHole:MountingHole_2.7mm_M2.5",
         "M3": "MountingHole:MountingHole_3.2mm_M3"}
TRACK_CLEARANCE = 0.5       # mm between a hole's edge and copper next to it
STEP = 0.01                 # mm, the scan along a corner diagonal
_EPS = 1e-9


class MountingHoleError(ValueError):
    pass


CORNERS = ("top-left", "top-right", "bottom-left", "bottom-right")
INSET_RANGE = (2.0, 20.0)   # mm, what the distance from the edge may be


def check_inset(inset):
    """The distance from the edge in mm; None is the usual 4 mm."""
    if inset is None:
        return INSET
    if isinstance(inset, bool) or not isinstance(inset, (int, float)) or not math.isfinite(inset) \
            or not INSET_RANGE[0] <= inset <= INSET_RANGE[1]:
        raise MountingHoleError("the distance from the edge must be %g to %g mm" % INSET_RANGE)
    return float(inset)


def check_size(size):
    if not isinstance(size, str) or size not in SIZES:
        raise MountingHoleError("size must be one of %s" % ", ".join(SIZES))
    return size


# ---- outline ----------------------------------------------------------------- #

def _xy(node, head):
    v = ks.values(node, head)
    return (float(v[0]), float(v[1]))


def _arc_of(a, m, b):
    """(centre, radius, a, b) of the arc through three points (a to b via m)."""
    d = 2.0 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
    if abs(d) < 1e-12:
        raise MountingHoleError("the outline has an arc that is a straight line")
    s = lambda p: p[0] ** 2 + p[1] ** 2
    cx = (s(a) * (m[1] - b[1]) + s(m) * (b[1] - a[1]) + s(b) * (a[1] - m[1])) / d
    cy = (s(a) * (b[0] - m[0]) + s(m) * (a[0] - b[0]) + s(b) * (m[0] - a[0])) / d
    c = (cx, cy)
    return c, math.hypot(a[0] - cx, a[1] - cy), a, m, b


def outline_of(tree):
    """-> (segments [(a, b)], arcs [(c, r, a, m, b)]) of the Edge.Cuts graphics."""
    segs, arcs = [], []
    for node in tree[1:]:
        if not isinstance(node, ks.Node) or not node.head.startswith("gr_") \
                or ks.unescape(ks.value(node, "layer") or "") != EDGE:
            continue
        if node.head == "gr_line":
            segs.append((_xy(node, "start"), _xy(node, "end")))
        elif node.head == "gr_rect":
            (x0, y0), (x1, y1) = _xy(node, "start"), _xy(node, "end")
            pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            segs += [(pts[i], pts[(i + 1) % 4]) for i in range(4)]
        elif node.head == "gr_arc":
            arcs.append(_arc_of(_xy(node, "start"), _xy(node, "mid"), _xy(node, "end")))
        else:
            raise MountingHoleError("the outline has a %s: only lines, arcs and "
                                    "rectangles are supported" % node.head[3:])
    return segs, arcs


def _seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _ccw_sweep(c, frm, to):
    return (math.atan2(to[1] - c[1], to[0] - c[0]) - math.atan2(frm[1] - c[1], frm[0] - c[0])) % (2 * math.pi)


def _arc_dist(p, arc):
    c, r, a, m, b = arc
    # the arc runs a -> m -> b; flip to the counter-clockwise side if it does not
    if _ccw_sweep(c, a, m) > _ccw_sweep(c, a, b):
        a, b = b, a
    if _ccw_sweep(c, a, p) <= _ccw_sweep(c, a, b):
        return abs(math.hypot(p[0] - c[0], p[1] - c[1]) - r)
    return min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in (a, b))


def _arc_points(arc, n=32):
    """Points along the arc, for the inside test."""
    c, r, a, m, b = arc
    if _ccw_sweep(c, a, m) > _ccw_sweep(c, a, b):
        a, b = b, a
    sweep, start = _ccw_sweep(c, a, b), math.atan2(a[1] - c[1], a[0] - c[0])
    return [(c[0] + r * math.cos(start + sweep * i / n),
             c[1] + r * math.sin(start + sweep * i / n)) for i in range(n + 1)]


def _inside(p, segs, arcs):
    """Even-odd test of a ray to +x against the lines and the arcs (as chords)."""
    edges = list(segs)
    for arc in arcs:
        poly = _arc_points(arc)
        edges += list(zip(poly, poly[1:]))
    hit = False
    for (x0, y0), (x1, y1) in edges:
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < x0 + (p[1] - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _clearance(p, segs, arcs):
    return min([_seg_dist(p, a, b) for a, b in segs] + [_arc_dist(p, arc) for arc in arcs])


def _corner(box, corner, segs, arcs, inset=INSET):
    """The centre for one corner, or None: `inset` mm from the edges, pushed in
    along the diagonal until it is as far from corner arcs as well."""
    x0, y0, x1, y1 = box
    sx, sy = (1, -1)[corner & 1], (1, -1)[corner >> 1]
    ox, oy = (x0, x1)[corner & 1], (y0, y1)[corner >> 1]
    limit = min(x1 - x0, y1 - y0) / 2.0 - inset

    def ok(t):
        p = (ox + sx * (inset + t), oy + sy * (inset + t))
        return _inside(p, segs, arcs) and _clearance(p, segs, arcs) >= inset - _EPS

    t = 0.0
    while not ok(t):
        t += STEP
        if t > limit:
            return None
    if t > 0:                       # bisect inside the last step, then round inwards
        lo, hi = t - STEP, t
        for _ in range(40):
            mid = (lo + hi) / 2.0
            lo, hi = (lo, mid) if ok(mid) else (mid, hi)
        t = math.ceil((hi + 1e-6) * 1000.0) / 1000.0
    return [round(ox + sx * (inset + t), 4), round(oy + sy * (inset + t), 4)]


# ---- what is already on the board ----------------------------------------------- #

def _court_radius(node):
    """Courtyard radius of the library footprint (the circle on F.CrtYd)."""
    r = 0.0
    for c in ks.children(node, "fp_circle"):
        if (ks.value(c, "layer") or "").strip('"') == "F.CrtYd":
            r = max(r, math.hypot(*[float(e) - float(s) for e, s in
                                    zip(ks.values(c, "end"), ks.values(c, "center"))]))
    return r or 1.5


def _box_dist(p, box):
    return math.hypot(max(box[0] - p[0], 0.0, p[0] - box[2]), max(box[1] - p[1], 0.0, p[1] - box[3]))


def _collision(p, hole_r, court, items, footprints):
    for pad in items.get("pads") or []:
        if pad.get("bbox") and _box_dist(p, pad["bbox"]) < court:
            return pad.get("ref") or "a pad"
    for fp in footprints:
        if math.hypot(p[0] - fp["at"][0], p[1] - fp["at"][1]) < court:
            return fp["reference"]
    for s in items.get("segments") or []:
        if _seg_dist(p, s["start"], s["end"]) < hole_r + s["width"] / 2.0 + TRACK_CLEARANCE:
            return "a track"
    for v in items.get("vias") or []:
        if math.hypot(p[0] - v["at"][0], p[1] - v["at"][1]) < hole_r + v["size"] / 2.0 + TRACK_CLEARANCE:
            return "a via"
    return None


# ---- placement ------------------------------------------------------------------ #

def _free_references(taken, n):
    out, i = [], 1
    while len(out) < n:
        if "H%d" % i not in taken:
            out.append("H%d" % i)
        i += 1
    return out


def _hole_node(lib_id, project, ref, c):
    """The library footprint of one hole at `c` with reference `ref` (shared by
    place() and place_one(), so both produce identical footprints)."""
    node = board_sync._from_library(lib_id, project, board_sync._new_uuid(), c)
    prop = board_sync._prop(node, "Reference")
    board_sync._set_prop_value(prop, ref)
    # the library puts the reference on the silkscreen 4.15 mm from the
    # centre: over the edge, where DRC flags it
    prop.insert(prop.index(ks.child(prop, "effects")), board_sync._node("hide", ks.atom("yes")))
    attr = ks.child(node, "attr")
    if attr is None:
        node.insert(node.index(ks.child(node, "uuid")) + 2,
                    board_sync._node("attr", ks.atom("board_only")))
    elif not any(isinstance(a, ks.Atom) and a.text == "board_only" for a in attr):
        attr.insert(1, ks.atom("board_only"))
    return node


def check_at(at):
    """A board point [x, y] in mm: two finite numbers."""
    if not isinstance(at, (list, tuple)) or len(at) != 2 or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
            for v in at):
        raise MountingHoleError("at must be [x, y]: two finite numbers in mm")
    return [float(at[0]), float(at[1])]


def place(m, project, size, inset=None):
    """Add the four holes to the model as one edit -> {seq, size, lib_id, inset, holes}.
    `inset` is the distance of each centre from the two edges next to it (4 mm
    when it is not given)."""
    size = check_size(size)
    inset = check_inset(inset)
    lib_id = SIZES[size]
    segs, arcs = outline_of(m.tree)
    if not segs and not arcs:
        raise MountingHoleError("the board has no Edge.Cuts outline: draw one first")
    pts = [q for s in segs for q in s] + [q for arc in arcs for q in (arc[2], arc[4])]
    box = [min(q[0] for q in pts), min(q[1] for q in pts),
           max(q[0] for q in pts), max(q[1] for q in pts)]
    centres = [_corner(box, i, segs, arcs, inset) for i in range(4)]
    if None in centres:
        raise MountingHoleError("the board is too small or its outline too irregular: "
                                "no room for the holes %g mm clear of the outline" % inset)
    proto = board_sync._from_library(lib_id, project, "x", (0.0, 0.0))
    if proto is None:
        raise MountingHoleError("footprint %s not found in the libraries" % lib_id)
    court = _court_radius(proto)
    hole_r = max(float(ks.values(p, "size")[0]) for p in ks.children(proto, "pad")) / 2.0
    for i, a in enumerate(centres):
        for b in centres[i + 1:]:
            if math.hypot(a[0] - b[0], a[1] - b[1]) < 2 * court:
                raise MountingHoleError("the board is too small: the four %s holes "
                                        "would overlap each other" % size)
    items, footprints = m.items(), m.footprints()
    for name, c in zip(CORNERS, centres):
        hit = _collision(c, hole_r, court, items, footprints)
        if hit:
            raise MountingHoleError("the %s hole would overlap %s" % (name, hit))
    refs = _free_references({f["reference"] for f in footprints}, 4)
    specs, holes = [], []
    for ref, c in zip(refs, centres):
        node = _hole_node(lib_id, project, ref, c)
        specs.append({"sexpr": ks.dumps(node)})
        holes.append({"ref": ref, "at": c, "uuid": ks.value(node, "uuid")})
    project_new.ensure_for_footprint(project, lib_id)     # DRC wants the library in the table
    seq = m.edit("mounting-holes", [{"kind": "add-items", "items": specs}])
    return {"seq": seq, "size": size, "lib_id": lib_id, "inset": inset, "holes": holes}


def place_one(m, project, size, at):
    """Add one hole centred at the board point `at` as one edit -> {seq, size,
    lib_id, holes}. Refused (MountingHoleError, nothing changed) when the point
    is outside the outline, nearer to it than the courtyard radius, or on
    something already there."""
    size = check_size(size)
    at = check_at(at)  # as sent: the client already snapped it to its (possibly shifted) grid
    lib_id = SIZES[size]
    segs, arcs = outline_of(m.tree)
    if not segs and not arcs:
        raise MountingHoleError("the board has no Edge.Cuts outline: draw one first")
    proto = board_sync._from_library(lib_id, project, "x", (0.0, 0.0))
    if proto is None:
        raise MountingHoleError("footprint %s not found in the libraries" % lib_id)
    court = _court_radius(proto)
    hole_r = max(float(ks.values(p, "size")[0]) for p in ks.children(proto, "pad")) / 2.0
    if not _inside(at, segs, arcs):
        raise MountingHoleError("the point %g, %g is outside the board outline" % tuple(at))
    hit = _collision(at, hole_r, court, m.items(), m.footprints())
    if hit:
        raise MountingHoleError("the hole at %g, %g would overlap %s" % (at[0], at[1], hit))
    if _clearance(at, segs, arcs) < court - _EPS:
        raise MountingHoleError("the hole at %g, %g would be too close to the board edge "
                                "(needs %g mm)" % (at[0], at[1], court))
    ref = _free_references({f["reference"] for f in m.footprints()}, 1)[0]
    node = _hole_node(lib_id, project, ref, at)
    project_new.ensure_for_footprint(project, lib_id)
    seq = m.edit("mounting-holes", [{"kind": "add-items", "items": [{"sexpr": ks.dumps(node)}]}])
    return {"seq": seq, "size": size, "lib_id": lib_id,
            "holes": [{"ref": ref, "at": at, "uuid": ks.value(node, "uuid")}]}

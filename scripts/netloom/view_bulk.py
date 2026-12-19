"""Bulk edits on a selection (parity phase 1) for /api/v1/{sch,pcb}/commands.

Every edit builds edited copies of the item nodes and lands as ONE undo step
through the models' generic ops ("replace" for changed items, "add-items" for
new ones, "delete"), so undo / redo stay byte-exact and agents see the same
vocabulary.

Schematic: move / rotate / mirror any items around a point (symbols turn their
orientation and carry their fields; labels turn their spin), duplicate and
paste (also from another sheet, copying the library symbols it needs) with
fresh uuids and the next free references, symbol properties (reference rename
incl. the instances block, DNP / BOM / board / sim flags).

Board: rotate items around a point (footprints the way pcbnew does it, tracks,
vias, arcs, zones, graphics), duplicate / paste, footprint properties (numeric
position and angle, lock, reference / value text). Locked footprints refuse
to move, turn, flip or be deleted unless the command says force.
"""

import math
import os
import re
import uuid as _uuid

from netloomcore import geom
from netloomcore import sexpr as ks
from netloomcore.schematic import load as sch_load
from netloomcore.schematic.resolve import resolve_symbol

POINT_HEADS = ("at", "start", "end", "mid", "center", "xy")
MAX_ITEMS = 2000
REF_RE = re.compile(r"[A-Za-z#_][A-Za-z0-9#_.+\-]{0,30}")
SCH_FLAGS = ("dnp", "in_bom", "on_board", "exclude_from_sim")


class BulkError(ValueError):
    pass


# ---- s-expression helpers ---------------------------------------------------- #

def clone(node):
    return ks.parse(ks.dumps(node))


def fresh_uuids(node):
    """New uuids for an item and everything inside it (pins, pads, …)."""
    for kid in node[1:]:
        if isinstance(kid, ks.Node):
            if kid.head in ("uuid", "tstamp") and len(kid) > 1 and isinstance(kid[1], ks.Atom):
                kid[1] = ks.atom(str(_uuid.uuid4()), quoted=kid[1].quoted)
            else:
                fresh_uuids(kid)
    return node


def _num(v):
    return ks.atom(ks.fmt_num(round(float(v), 6)))


def map_points(node, fn, skip=()):
    """Apply fn((x, y)) -> (x, y) to every coordinate pair below `node`
    (heads in POINT_HEADS), not descending into heads listed in `skip`."""
    for kid in node[1:]:
        if not isinstance(kid, ks.Node) or kid.head in skip:
            continue
        if kid.head in POINT_HEADS and len(kid) >= 3 and isinstance(kid[1], ks.Atom) \
                and isinstance(kid[2], ks.Atom):
            x, y = fn((float(kid[1].text), float(kid[2].text)))
            kid[1], kid[2] = _num(x), _num(y)
        else:
            map_points(kid, fn, skip)


def _angle_of(at):
    return float(at[3].text) if len(at) > 3 and isinstance(at[3], ks.Atom) else 0.0


def _set_angle(at, a, keep_zero=True):
    a = round(a % 360.0, 6)
    if len(at) > 3:
        at[3] = _num(a)
    elif a or keep_zero:
        at.append(_num(a))


def _items(model, uuids):
    if not isinstance(uuids, list) or not 1 <= len(uuids) <= MAX_ITEMS:
        raise BulkError("uuids must be a list of 1..%d items" % MAX_ITEMS)
    nodes = []
    for u in uuids:
        node = model.find(str(u))
        if node is None:
            raise BulkError("no item %s in this file" % u)
        nodes.append(node)
    return nodes


def _rot_fn(center, angle):
    m = geom.rot_matrix(angle)
    cx, cy = center
    return lambda p: (cx + m[0] * (p[0] - cx) + m[1] * (p[1] - cy),
                      cy + m[2] * (p[0] - cx) + m[3] * (p[1] - cy))


def _mirror_fn(center, axis):
    cx, cy = center
    return (lambda p: (p[0], 2 * cy - p[1])) if axis == "x" else (lambda p: (2 * cx - p[0], p[1]))


# ---- schematic -------------------------------------------------------------- #

def _orientation(node):
    vals = ks.values(node, "at")
    mirror = (ks.values(node, "mirror") or [None])[0]
    return float(vals[2]) if len(vals) > 2 else 0.0, mirror


def _set_orientation(node, rot, mirror):
    at = ks.child(node, "at")
    if len(at) > 3:
        at[3] = _num(rot)
    else:
        at.append(_num(rot))
    old = ks.child(node, "mirror")
    if mirror is None:
        if old is not None:
            node.remove(old)
    elif old is not None:
        old[1] = ks.atom(mirror)
    else:
        node.insert(node.index(at) + 1, ks.Node([ks.atom("mirror"), ks.atom(mirror)]))


def compose_orientation(rot, mirror, transform, prefer=None):
    """(rot, mirror) of a symbol after applying `transform` (2x2) on screen,
    as eeschema stores it: rotation 0..270 plus at most one mirror axis."""
    target = geom.matmul(transform, geom.symbol_matrix(rot, mirror))
    order = [None, prefer, "x", "y"] if prefer else [None, mirror, "x", "y"]
    for m in dict.fromkeys(order):
        for r in (0, 90, 180, 270):
            if geom.symbol_matrix(r, m) == target:
                return float(r), m
    raise BulkError("orientation not representable")


def _sch_transform(nodes, fn, matrix, label_angle, prefer_mirror=None):
    """Edited copies of schematic items under a point map + its matrix."""
    out = []
    for node in nodes:
        if node.head == "sheet":
            raise BulkError("sheets cannot be rotated or mirrored (KiCad keeps them upright)")
        new = clone(node)
        map_points(new, fn)
        if new.head == "symbol":
            rot, mirror = _orientation(node)
            _set_orientation(new, *compose_orientation(rot, mirror, matrix, prefer_mirror))
        elif new.head in ("label", "global_label", "hierarchical_label"):
            at = ks.child(new, "at")
            _set_angle(at, label_angle(_angle_of(at)))
        elif new.head in ("text", "text_box"):
            at = ks.child(new, "at")
            if at is not None and geom.swaps_axes(matrix):
                _set_angle(at, 90.0 if _angle_of(at) % 180 == 0 else 0.0)
        elif new.head == "bus_entry":
            size = ks.child(new, "size")
            vx, vy = geom.apply(matrix, (float(size[1].text), float(size[2].text)))
            size[1], size[2] = _num(vx), _num(vy)
        out.append(new)
    return out


def _moving_connections(m, nodes):
    """Pin connection points of dragged symbols, before moving."""
    if not any(n.head == "symbol" for n in nodes):
        return {}
    sch = sch_load.load_tree(m.tree)
    resolved = {s.uuid: resolve_symbol(s, sch.lib_symbols.get(s.cache_key))
                for s in sch.symbols}
    points = {}
    for node in nodes:
        if node.head == "symbol":
            for pin in resolved[ks.value(node, "uuid")]["pins"]:
                points[geom.key(pin["at"])] = tuple(pin["at"])
    return points


def _strictly_on(p, a, b):
    return geom.on_segment(p, a, b) and geom.key(p) not in (geom.key(a), geom.key(b))


def _wire_points(node):
    return [(float(p[1].text), float(p[2].text))
            for p in ks.children(ks.child(node, "pts"), "xy")]


GRID = 1.27         # eeschema's default 50 mil connection grid
BODY_INSET = 0.3    # a symbol's bbox reaches its pin ends; its body is what lies inside this


def _on(p, a, b):
    return geom.on_segment(p, a, b)


def _collinear_overlap(a, b, c, d):
    """Do segments a-b and c-d lie on one line and share more than a point?"""
    cross = lambda o, p, q: (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])
    if abs(cross(a, b, c)) > 1e-6 or abs(cross(a, b, d)) > 1e-6:
        return False
    axis = 0 if abs(b[0] - a[0]) >= abs(b[1] - a[1]) else 1
    lo1, hi1 = sorted((a[axis], b[axis]))
    lo2, hi2 = sorted((c[axis], d[axis]))
    return min(hi1, hi2) - max(lo1, lo2) > 1e-6


class _Clearance:
    """What a re-routed wire must not touch: connection points (pins of
    parts that stay, moved pins at their new place, other wires' ends,
    labels, junctions, no-connects) and other wires' segments."""

    def __init__(self, m, moving, dx, dy, skip, selected=()):
        sch = sch_load.load_tree(m.tree)
        moved = set(moving)
        self.points = []
        self.arrived = set()      # new to their spot (moved pins, new legs): never "on the wire's own path"
        self.fresh = set()        # segments laid by this move
        self.bodies = []          # symbol bodies (bbox inset so pin ends stay outside), where they will be
        for sym in sch.symbols:
            res = resolve_symbol(sym, sch.lib_symbols.get(sym.cache_key))
            shifted = False
            for pin in res["pins"]:
                p = tuple(pin["at"])
                if geom.key(p) in moved:
                    p = (p[0] + dx, p[1] + dy)
                    self.arrived.add(geom.key(p))
                    shifted = True
                self.points.append(p)
            x0, y0, x1, y1 = res["bbox"]
            if shifted:
                x0, y0, x1, y1 = x0 + dx, y0 + dy, x1 + dx, y1 + dy
            if x1 - x0 > 2 * BODY_INSET and y1 - y0 > 2 * BODY_INSET:
                self.bodies.append((x0 + BODY_INSET, y0 + BODY_INSET, x1 - BODY_INSET, y1 - BODY_INSET))
        for head in ("label", "global_label", "hierarchical_label", "junction", "no_connect"):
            for node in ks.children(m.tree, head):
                vals = ks.values(node, "at")
                self.points.append((float(vals[0]), float(vals[1])))
        self.segments = []
        for w in ks.children(m.tree, "wire"):
            pts = _wire_points(w)
            if ks.value(w, "uuid") in skip:
                # being re-shaped by this move: its ends still count, where
                # they will be (a fixed end stays, a moved one arrives)
                whole = ks.value(w, "uuid") in selected or all(geom.key(p) in moved for p in (pts[0], pts[-1]))
                for p in (pts[0], pts[-1]):
                    if whole or geom.key(p) in moved:
                        p = (p[0] + dx, p[1] + dy)
                        self.arrived.add(geom.key(p))
                    self.points.append(p)
                if whole:
                    self.add([((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy)) for a, b in zip(pts, pts[1:])])
                continue
            self.points += [pts[0], pts[-1]]
            self.segments += list(zip(pts, pts[1:]))

    def add(self, legs):
        """Legs laid by this move become obstacles for the next re-route."""
        for a, b in legs:
            self.segments.append((a, b))
            self.fresh.add((geom.key(a), geom.key(b)))
            for p in (a, b):
                self.points.append(p)
                self.arrived.add(geom.key(p))

    def ok(self, a, b, allowed, own=None, bodies=False):
        """May a segment a-b be added, touching only the `allowed` points
        (and whatever lies on `own`, the wire's original path: same net)?
        With `bodies`, it must not run through a symbol's body either."""
        if bodies and any(min(a[0], b[0]) < x1 and max(a[0], b[0]) > x0 and
                          min(a[1], b[1]) < y1 and max(a[1], b[1]) > y0 for x0, y0, x1, y1 in self.bodies):
            return False
        keys = {geom.key(p) for p in allowed}
        mine = (lambda p: geom.key(p) not in self.arrived and _on(p, *own)) if own else (lambda p: False)
        if any(geom.key(p) not in keys and not mine(p) and _on(p, a, b) for p in self.points):
            return False
        for c, d in self.segments:
            mine = own and (geom.key(c), geom.key(d)) not in self.fresh and _on(c, *own) and _on(d, *own)
            if _collinear_overlap(a, b, c, d) and not mine:
                return False
            if any(geom.key(e) not in keys and _strictly_on(e, c, d) for e in (a, b)):
                return False
        return True


def _reroute(fixed, end, moved, clear, own=None):
    """New shape of a 2-point wire whose `end` follows a pin to `moved`:
    eeschema's 90° drag (keep the wire's direction up to a corner, then a new
    leg), else the other L, else a Z with its middle leg on the 50 mil grid
    (inside the span, then a U detour beside it), else a straight line — the
    first that touches nothing it should not, so a drag never connects
    foreign nets by accident. `own` is the path the wire had (same net: may
    be touched). Returns [segments] (the first replaces the wire)."""
    own = own or (fixed, end)
    options = []
    if abs(end[1] - fixed[1]) < 1e-9 or abs(end[0] - fixed[0]) < 1e-9:
        horizontal = abs(end[1] - fixed[1]) < 1e-9
        for corner in ((moved[0], fixed[1]), (fixed[0], moved[1])) if horizontal else \
                      ((fixed[0], moved[1]), (moved[0], fixed[1])):
            legs = [(fixed, corner), (corner, moved)]
            legs = [(a, b) for a, b in legs if geom.key(a) != geom.key(b)]
            if legs:
                options.append(legs)
        for axis in (0, 1) if horizontal else (1, 0):
            lo, hi = sorted((fixed[axis], moved[axis]))
            mid = (lo + hi) / 2
            inside = [round(lo + k * GRID, 4) for k in range(1, int((hi - lo) / GRID + 1e-6) + 1)]
            inside = sorted((v for v in inside if lo + 1e-6 < v < hi - 1e-6), key=lambda v: abs(v - mid))[:24]
            beside = [v for k in range(1, 9) for v in (round(lo - k * GRID, 4), round(hi + k * GRID, 4))]
            for v in inside + beside:
                a = (v, fixed[1]) if axis == 0 else (fixed[0], v)
                b = (v, moved[1]) if axis == 0 else (moved[0], v)
                legs = [(p, q) for p, q in ((fixed, a), (a, b), (b, moved)) if geom.key(p) != geom.key(q)]
                if len(legs) == 3:
                    options.append(legs)
    options.append([(fixed, moved)])
    for bodies in (True, False):                 # around symbol bodies if possible, through them if not
        for legs in options:
            if all(clear.ok(a, b, {fixed, moved}, own, bodies) for a, b in legs):   # corners land on nothing
                return legs
    return [(fixed, moved)]


def _with_section_parts(m, uuids):
    """uuids plus, for every section box or title among them, the box, the
    title and the parts inside the box right now."""
    sections = m.sections()
    ids = list(uuids)
    for sec in sections:
        if sec["id"] in uuids or sec["title_id"] in uuids:
            ids += [sec["id"], sec["title_id"]]
            ids += [ks.value(n, "uuid") for n in ks.children(m.tree, "symbol")
                    if _symbol_ref(n) in sec["members"]]
    return list(dict.fromkeys(ids))


def sch_move(m, uuids, dx, dy):
    """Move items; wires attached to moved pins follow at 90° like eeschema's
    drag (G) — KiCad wires are always two points, so a bend becomes a new
    segment — choosing a shape that touches no foreign connection point (see
    _reroute). A wire with both ends on moved pins moves whole; a wire with a
    junction on it is split there like eeschema does: the part beyond the
    junction stays, the stub follows the pin. A pin that taps the middle of a
    wire keeps the tap and gets a link to its new place."""
    original = _items(m, _with_section_parts(m, uuids))
    moving = _moving_connections(m, original) if (dx or dy) else {}
    selected = {ks.value(n, "uuid") for n in original}
    nodes = [clone(n) for n in original]
    for n in nodes:
        map_points(n, lambda p: (p[0] + dx, p[1] + dy))
    shift = lambda p: (p[0] + dx, p[1] + dy)
    wires = [w for w in ks.children(m.tree, "wire") if ks.value(w, "uuid") not in selected]
    junctions = [tuple(map(float, ks.values(j, "at")[:2]))
                 for j in ks.children(m.tree, "junction")]
    links = {}                                       # tapped pin -> the wire segment it taps
    for key, p in moving.items():
        for w in wires:
            pts = _wire_points(w)
            seg = next(((a, b) for a, b in zip(pts, pts[1:]) if _strictly_on(p, a, b)), None)
            if seg:
                links[key] = (p, seg)
                break
    plan = []                                        # (wire node, pts, attached ends, {end: junction})
    for wire in wires:
        pts = _wire_points(wire)
        if len(pts) < 2:
            continue
        attached = [i for i in (0, len(pts) - 1) if geom.key(pts[i]) in moving]
        if not attached:
            continue
        taps = {}
        for i in attached:
            a, b = (pts[0], pts[1]) if i == 0 else (pts[-1], pts[-2])
            on = [j for j in junctions if _strictly_on(j, a, b)]
            if on:
                taps[i] = min(on, key=lambda j: math.dist(j, a))   # the junction next to the end
        plan.append((wire, pts, attached, taps))
    touched = {ks.value(w, "uuid") for w, _, _, _ in plan} | selected
    clear = _Clearance(m, moving, dx, dy, touched, selected) if moving else None
    extra = []                                       # new segments (start, end)

    def route(fixed, end, own=None):
        legs = _reroute(fixed, end, shift(end), clear, own)
        clear.add(legs)                              # later re-routes avoid this one
        return legs

    for wire, pts, attached, taps in plan:
        if len(pts) != 2:                            # legacy polyline: stretch, link tapped ends
            for i in taps:
                links[geom.key(pts[i])] = (pts[i], (pts[i], pts[i]))
            stretch = [i for i in attached if i not in taps]
            if not stretch:
                continue
            new_pts = [shift(p) if i in stretch else p for i, p in enumerate(pts)]
        elif len(attached) == 2 and not taps:        # both ends follow
            new_pts = [shift(p) for p in pts]
        else:
            anchor = {i: taps.get(i, pts[i]) for i in (0, 1)}
            floating = [i for i in attached if i not in taps]
            segs = []
            if floating:
                i = floating[0]
                legs = route(anchor[1 - i], pts[i], (anchor[1 - i], pts[i]))
                segs += [(b, a) for a, b in reversed(legs)] if i == 0 else legs
            elif geom.key(anchor[0]) != geom.key(anchor[1]):
                segs.append((anchor[0], anchor[1]))  # the part between junctions stays
            for i, j in taps.items():
                segs += route(j, pts[i], (j, pts[i]))
            if not segs:
                continue
            new_pts = list(segs[0])
            extra += segs[1:]
        new = clone(wire)
        for xy, q in zip(ks.children(ks.child(new, "pts"), "xy"), new_pts):
            xy[1], xy[2] = _num(q[0]), _num(q[1])
        nodes.append(new)
    for p, seg in links.values():                    # links from tapped pins
        if geom.key(p) != geom.key(shift(p)):
            extra += route(p, p, seg)
    ops = [{"kind": "replace", "uuid": ks.value(n, "uuid"), "sexpr": ks.dumps(n)} for n in nodes]
    if extra:
        from sch_model import wire_node
        ops.append({"kind": "add-items", "items": [
            {"sexpr": ks.dumps(wire_node({"points": [list(a), list(b)]}))} for a, b in extra]})
    return m.edit("move-items", ops)


def sch_rotate(m, uuids, center, angle):
    matrix = geom.rot_matrix(angle)
    nodes = _sch_transform(_items(m, uuids), _rot_fn(center, angle), matrix,
                           lambda a: a + angle)
    return m.replace_items("rotate-items", nodes)


def sch_mirror(m, uuids, center, axis):
    matrix = (1, 0, 0, -1) if axis == "x" else (-1, 0, 0, 1)
    flip = (lambda a: (360 - a) % 360) if axis == "x" else (lambda a: (180 - a) % 360)
    nodes = _sch_transform(_items(m, uuids), _mirror_fn(center, axis), matrix, flip, prefer_mirror=axis)
    return m.replace_items("mirror-items", nodes)


def _references(tree):
    used = set()
    for sym in ks.children(tree, "symbol"):
        for prop in ks.children(sym, "property"):
            if len(prop) > 2 and prop[1].text == "Reference":
                used.add(prop[2].text)
    return used


def _next_ref(prefix, used):
    n = 1
    while "%s%d" % (prefix, n) in used:
        n += 1
    ref = "%s%d" % (prefix, n)
    used.add(ref)
    return ref


def _set_reference(sym, ref, project=None, sheet=None):
    for prop in ks.children(sym, "property"):
        if len(prop) > 2 and prop[1].text == "Reference":
            prop[2] = ks.atom(ref, quoted=True)
    inst = ks.child(sym, "instances")
    for proj in ks.children(inst, "project") if inst is not None else []:
        if project is not None:
            proj[1] = ks.atom(project, quoted=True)
        for path in ks.children(proj, "path"):
            if sheet is not None:
                path[1] = ks.atom("/" + sheet, quoted=True)
            r = ks.child(path, "reference")
            if r is not None:
                r[1] = ks.atom(ref, quoted=True)


def sch_duplicate(m, uuids, dx, dy, source_tree=None):
    """Copies of items (from this sheet, or `source_tree` for a paste from
    another sheet) shifted by dx, dy: fresh uuids, next free references, the
    library symbols they need. Returns (seq, new uuids)."""
    src = source_tree if source_tree is not None else m.tree
    index = {ks.value(n, "uuid"): n for n in src[1:] if isinstance(n, ks.Node) and ks.value(n, "uuid")}
    if not isinstance(uuids, list) or not 1 <= len(uuids) <= MAX_ITEMS:
        raise BulkError("uuids must be a list of 1..%d items" % MAX_ITEMS)
    used = _references(m.tree)
    project, sheet = m.project_name(), m.sheet_uuid()
    libs_needed, out = [], []
    for u in uuids:
        node = index.get(str(u))
        if node is None:
            raise BulkError("no item %s in the source sheet" % u)
        if node.head == "sheet":
            raise BulkError("sheets cannot be copied yet (their sheet file would be shared)")
        new = fresh_uuids(clone(node))
        map_points(new, lambda p: (p[0] + dx, p[1] + dy))
        if new.head == "symbol":
            old_ref = next((p[2].text for p in ks.children(new, "property")
                            if len(p) > 2 and p[1].text == "Reference"), "U?")
            prefix = re.match(r"#?[A-Za-z_]*", old_ref).group(0) or "U"
            _set_reference(new, _next_ref(prefix, used), project, sheet)
            libs_needed.append(ks.value(new, "lib_name") or ks.value(new, "lib_id"))
        out.append(new)
    if source_tree is not None:            # paste from another sheet: bring the symbols along
        src_lib = ks.child(source_tree, "lib_symbols")
        for name in dict.fromkeys(libs_needed):
            if m._lib_entry(name) is None and src_lib is not None:
                entry = next((k for k in ks.children(src_lib, "symbol") if k[1].text == name), None)
                if entry is not None:
                    m.add_lib_symbol(clone(entry))
    seq = m.add_items("paste" if source_tree is not None else "duplicate", out)
    return seq, [ks.value(n, "uuid") for n in out]


def _symbol_ref(sym):
    return next((p[2].text for p in ks.children(sym, "property")
                 if len(p) > 2 and p[1].text == "Reference"), "")


def sch_annotate(m, reannotate=False):
    """References for unannotated parts (or all, with reannotate), as
    eeschema's annotator does: each single-unit part gets its own number;
    units of a multi-unit part share one — already-annotated units keep
    their grouping, unannotated ones fill packages of the same part and
    value (unit 1..n) before a new reference starts. Numbering runs top to
    bottom, then left to right."""
    sch = sch_load.load_tree(m.tree)
    units_of = {s.uuid: (sch.lib_symbols.get(s.cache_key).unit_count
                         if sch.lib_symbols.get(s.cache_key) else 1) for s in sch.symbols}
    groups, used, loose = {}, set(), []
    for sym in ks.children(m.tree, "symbol"):
        ref = _symbol_ref(sym)
        if ref.startswith("#"):
            continue
        if reannotate and ref and "?" not in ref:
            groups.setdefault((ks.value(sym, "lib_id") or ks.value(sym, "lib_name"), ref), []).append(sym)
        elif not ref or "?" in ref:
            loose.append(sym)
        else:
            used.add(ref)
    pos = lambda sym: tuple(map(float, ks.values(sym, "at")[:2]))[::-1]
    packages = []                            # unannotated: fill multi-unit packages
    for sym in sorted(loose, key=pos):
        n = units_of.get(ks.value(sym, "uuid"), 1)
        unit = int(ks.value(sym, "unit", 1) or 1)
        key = (ks.value(sym, "lib_id"), _symbol_prop(sym, "Value"))
        home = next((pk for pk in packages if n > 1 and pk["key"] == key and unit not in pk["units"]), None)
        if home is None:
            home = {"key": key, "units": set(), "syms": [], "prefix": _symbol_ref(sym)}
            packages.append(home)
        home["units"].add(unit)
        home["syms"].append(sym)
    batches = [(old, syms) for (_, old), syms in groups.items()]
    batches += [(pk["prefix"], pk["syms"]) for pk in packages]
    if not batches:
        return None, 0
    nodes = []
    for old, syms in sorted(batches, key=lambda b: min(pos(s) for s in b[1])):
        match = re.match(r"[A-Za-z_]+", old)
        ref = _next_ref(match.group(0) if match else "U", used)
        for sym in syms:
            new = clone(sym)
            _set_reference(new, ref)
            nodes.append(new)
    return m.replace_items("annotate", nodes), len(nodes)


def _symbol_prop(sym, name):
    return next((p[2].text for p in ks.children(sym, "property")
                 if len(p) > 2 and p[1].text == name), "")


def sch_set_props(m, uuid, reference=None, flags=None):
    node = m.find(uuid)
    if node is None or node.head != "symbol":
        raise BulkError("not a symbol: %s" % uuid)
    new = clone(node)
    if reference is not None:
        if not REF_RE.fullmatch(reference):
            raise BulkError("reference: letters then digits, e.g. R12")
        current = next((p[2].text for p in ks.children(node, "property")
                        if len(p) > 2 and p[1].text == "Reference"), "")
        if reference != current and reference in _references(m.tree):
            raise BulkError("%s is already used" % reference)
        _set_reference(new, reference)
    for name, on in (flags or {}).items():
        if name not in SCH_FLAGS or not isinstance(on, bool):
            raise BulkError("flags: %s (true / false)" % ", ".join(SCH_FLAGS))
        kid = ks.child(new, name)
        val = ks.atom("yes" if on else "no")
        if kid is not None:
            kid[1] = val
        else:
            anchor = ks.child(new, "uuid")
            new.insert(new.index(anchor), ks.Node([ks.atom(name), val]))
    return m.replace_items("symbol-properties", [new])


def sch_set_flags(m, uuids, flags):
    """The same flags ({name: bool}, names from SCH_FLAGS) on several symbols,
    in one undo step."""
    nodes = []
    for uuid in uuids:
        node = m.find(uuid)
        if node is None or node.head != "symbol":
            raise BulkError("not a symbol: %s" % uuid)
        new = clone(node)
        for name, on in flags.items():
            if name not in SCH_FLAGS or not isinstance(on, bool):
                raise BulkError("flags: %s (true / false)" % ", ".join(SCH_FLAGS))
            kid = ks.child(new, name)
            val = ks.atom("yes" if on else "no")
            if kid is not None:
                kid[1] = val
            else:
                anchor = ks.child(new, "uuid")
                new.insert(new.index(anchor), ks.Node([ks.atom(name), val]))
        nodes.append(new)
    return m.replace_items("part-flags", nodes)


# ---- board ------------------------------------------------------------------ #

def fp_locked(node):
    for item in node[1:]:
        if isinstance(item, ks.Atom) and not item.quoted and item.text == "locked":
            return True
        if isinstance(item, ks.Node) and item.head == "locked":
            vals = [a.text for a in item[1:] if isinstance(a, ks.Atom)]
            return not vals or vals[0] not in ("no", "false")
    return False


def check_unlocked(nodes, force=False):
    if force:
        return
    locked = [_fp_ref(n) for n in nodes if n.head == "footprint" and fp_locked(n)]
    if locked:
        raise BulkError("locked: %s (unlock it first)" % ", ".join(locked))


def _fp_ref(fp):
    for prop in ks.children(fp, "property"):
        if len(prop) > 2 and prop[1].text == "Reference":
            return prop[2].text
    for text in ks.children(fp, "fp_text"):
        if len(text) > 2 and text[1].text == "reference":
            return text[2].text
    return "?"


def _rotate_fp(model, fp, center, angle):
    new = clone(fp)
    at = ks.child(new, "at")
    x, y = _rot_fn(center, angle)((float(at[1].text), float(at[2].text)))
    rot = _angle_of(at)
    model._rotate_children(new, angle)
    model._set_at(new, round(x, 6), round(y, 6), model_norm(rot + angle))
    return new


def model_norm(a):
    import pcb_model
    return pcb_model.norm_angle(a)


def pcb_rotate(model, uuids, center, angle, force=False):
    nodes = _items(model, uuids)
    check_unlocked(nodes, force)
    out = []
    for node in nodes:
        if node.head == "footprint":
            out.append(_rotate_fp(model, node, center, angle))
            continue
        new = clone(node)
        map_points(new, _rot_fn(center, angle))
        if new.head in ("gr_text", "gr_text_box", "dimension"):
            at = ks.child(new, "at")
            if at is not None:
                _set_angle(at, _angle_of(at) + angle, keep_zero=len(at) > 3)
        out.append(new)
    return model.replace_items("rotate-items", out)


def pcb_duplicate(model, uuids, dx, dy, source_tree=None):
    src = source_tree if source_tree is not None else model.tree
    index = {ks.value(n, "uuid"): n for n in src[1:] if isinstance(n, ks.Node) and ks.value(n, "uuid")}
    if not isinstance(uuids, list) or not 1 <= len(uuids) <= MAX_ITEMS:
        raise BulkError("uuids must be a list of 1..%d items" % MAX_ITEMS)
    used = {_fp_ref(n) for n in ks.children(model.tree, "footprint")}
    out = []
    for u in uuids:
        node = index.get(str(u))
        if node is None:
            raise BulkError("no item %s in the source board" % u)
        if source_tree is not None and node.head in ("segment", "via", "arc", "zone") \
                and model._has_declarations():
            raise BulkError("copper from another board cannot be pasted into a board with numbered nets")
        new = fresh_uuids(clone(node))
        if new.head == "footprint":
            at = ks.child(new, "at")
            at[1], at[2] = _num(float(at[1].text) + dx), _num(float(at[2].text) + dy)
            old = _fp_ref(new)
            prefix = re.match(r"[A-Za-z_]*", old).group(0) or "U"
            _set_fp_text(new, "Reference", _next_ref(prefix, used))
        else:
            map_points(new, lambda p: (p[0] + dx, p[1] + dy))
        out.append(new)
    seq = model.add_items("paste" if source_tree is not None else "duplicate", out)
    return seq, [ks.value(n, "uuid") for n in out]


def _set_fp_text(fp, name, text):
    found = False
    for prop in ks.children(fp, "property"):
        if len(prop) > 2 and prop[1].text == name:
            prop[2] = ks.atom(text, quoted=True)
            found = True
    legacy = name.lower()
    for t in ks.children(fp, "fp_text"):
        if len(t) > 2 and t[1].text == legacy:
            t[2] = ks.atom(text, quoted=True)
            found = True
    if not found:
        raise BulkError("footprint has no %s text" % name)


def pcb_set_props(model, uuid, at=None, rot=None, locked=None, reference=None, value=None):
    node = model.find(uuid)
    if node is None or node.head != "footprint":
        raise BulkError("not a footprint: %s" % uuid)
    new = clone(node)
    cur = ks.child(new, "at")
    x, y, r = float(cur[1].text), float(cur[2].text), _angle_of(cur)
    if rot is not None and model_norm(rot) != model_norm(r):
        model._rotate_children(new, model_norm(rot) - r)
        r = model_norm(rot)
    if at is not None:
        x, y = at
    model._set_at(new, x, y, r)
    if locked is not None:
        for item in list(new[1:]):
            if (isinstance(item, ks.Atom) and not item.quoted and item.text == "locked") or \
                    (isinstance(item, ks.Node) and item.head == "locked"):
                new.remove(item)
        if locked:                          # KiCad 7+ writes (locked yes) after the layer
            layer = ks.child(new, "layer")
            new.insert(new.index(layer), ks.Node([ks.atom("locked"), ks.atom("yes")]))
    if reference is not None:
        if not REF_RE.fullmatch(reference) or reference.startswith("#"):
            raise BulkError("reference: letters then digits, e.g. R12")
        others = {_fp_ref(n) for n in ks.children(model.tree, "footprint") if n is not node}
        if reference in others:
            raise BulkError("%s is already used on this board" % reference)
        _set_fp_text(new, "Reference", reference)
    if value is not None:
        _set_fp_text(new, "Value", value)
    return model.replace_items("footprint-properties", [new])


def pcb_set_model(model, uuid, values):
    """Write offset/rotate/scale ({name: [x, y, z]}) into the first (model ...)
    of a footprint; missing sub-entries are appended in that order."""
    node = model.find(uuid)
    if node is None or node.head != "footprint":
        raise BulkError("not a footprint: %s" % uuid)
    new = clone(node)
    mdl = ks.child(new, "model")
    if mdl is None:
        raise BulkError("footprint has no 3D model")
    for name in ("offset", "rotate", "scale"):
        if name not in values:
            continue
        xyz = ks.parse("(%s (xyz %s))" % (name, " ".join(ks.fmt_num(v) for v in values[name])))
        old = ks.child(mdl, name)
        if old is None:
            mdl.append(xyz)
        else:
            mdl[mdl.index(old)] = xyz
    return model.replace_items("footprint-model", [new])


def read_tree(path):
    with open(path, encoding="utf-8") as fh:
        return ks.parse(fh.read())


def same_file(a, b):
    return os.path.realpath(a) == os.path.realpath(b)

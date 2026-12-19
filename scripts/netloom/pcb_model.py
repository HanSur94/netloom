#!/usr/bin/env python3
"""pcb_model - in-memory PCB model for the hybrid editing engine (v5 M2).

Loads a .kicad_pcb into an s-expression tree (parsed with kicad_sexpr -
kiutils chokes on KiCad 10 boards, see the shim note in kicad_file_summary.py)
and edits it in memory: track segments and vias (add/move/delete), footprint
move/rotate/flip, zone-lite (read + net change). Every change lands in a ghost
diff (added/removed/changed geometry with old+new coords) for UI previews and
on the .netloom/workflow/edit-undo.jsonl ledger for undo/redo; write-back is
temp + os.replace with one .bak per session (pcb_edit.py semantics: an omitted
session continues the active one).

The pure geometry helpers (collisions, pad shapes, redundant-loop detection)
and the ledger op vocabulary (add-segments/add-vias/set-track-end/translate/
delete) live here too - pcb_edit.py is the thin CLI wrapper over this module.

Usage (library):
    from pcb_model import PcbModel
    m = PcbModel.load("board.kicad_pcb")
    m.add_track_segment((120, 120), (124, 120), netcode=1)
    m.undo()
    m.save(validate=True)
"""

import math
import re
import os
import sys
import uuid as _uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
from edit_session import (  # noqa: E402
    SESSION_FILE, UNDO_FILE, EditModel, backup_once, ledger_path,
    push_entry, read_json, read_ledger, redo_target, rename_uuids,
    undo_target,
    validate_file, workflow_dir, write_json, write_ledger)

EPS = 1e-6
DEFAULT_WIDTH = 0.25           # mm, KiCad-ish track default
DEFAULT_VIA_SIZE = 0.8         # mm
DEFAULT_VIA_DRILL = 0.4        # mm
DEFAULT_LAYER = "F.Cu"

def _hidden(node):
    """`(hide yes)` child or bare `hide` atom, as KiCad 7 and 8 write it."""
    child = ks.child(node, "hide")
    return (child is not None and ks.value(node, "hide") != "no") or \
        any(isinstance(a, ks.Atom) and a.text == "hide" for a in node[1:])


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _text_of(node, index=1):
    item = node[index] if len(node) > index else None
    return ks.unescape(item.text) if isinstance(item, ks.Atom) else ""


def _point_dist(a, b):
    if len(a) < 2 or len(b) < 2:
        return 0.0
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def _pts(node):
    """Points of a (pts ...) child of node: [[x, y], ...]."""
    pts = ks.child(node, "pts")
    if pts is None:
        return []
    out = []
    for item in pts[1:]:
        if isinstance(item, ks.Node) and item.head == "xy":
            out.append(_pt([a.text for a in item[1:] if isinstance(a, ks.Atom)]))
    return out


GRAPHIC_HEADS = ("gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly",
                 "arc")


FP_GRAPHIC_HEADS = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly")

ITEM_HEADS = ("segment", "via", "footprint", "zone", "arc", "gr_line", "gr_rect",
              "gr_circle", "gr_arc", "gr_poly", "gr_text", "gr_text_box", "dimension", "group")


def _pt(vals):
    return [float(v) for v in vals[:2]]


def _node(head, *kids):
    return ks.Node([ks.atom(head)] + list(kids))


def _xy(head, x, y):
    return _node(head, ks.atom(ks.fmt_num(x)), ks.atom(ks.fmt_num(y)))


def _rot_offset(lx, ly, deg):
    """Footprint-local (lx, ly) -> board offset for a footprint at deg.

    KiCad angles are counter-clockwise as displayed (y points down).
    """
    t = math.radians(deg)
    return (lx * math.cos(t) + ly * math.sin(t),
            -lx * math.sin(t) + ly * math.cos(t))


def _copper_layers(tokens):
    """A pad's copper layers. A through-hole pad (*.Cu) keeps the "*.Cu" marker
    after F.Cu and B.Cu: layer_match() takes it as every copper layer, inner
    ones included."""
    out = []
    if "*.Cu" in tokens:
        return ["F.Cu", "B.Cu", "*.Cu"]
    for tok in tokens:
        if tok.startswith("F.") and tok.endswith(".Cu"):
            out.append("F.Cu")
        elif tok.startswith("B.") and tok.endswith(".Cu"):
            out.append("B.Cu")
        elif re.fullmatch(r"In\d+\.Cu", tok):
            out.append(tok)
    return out


def _shape_bbox(pad):
    """[left, top, right, bottom] of a pad shape dict (see pad_shape)."""
    shape = pad_shape(pad)
    if shape[0] == "circle":
        (cx, cy), r = shape[1], shape[2]
        return [cx - r, cy - r, cx + r, cy + r]
    if shape[0] == "capsule":
        xs = [shape[1][0], shape[2][0]]
        ys = [shape[1][1], shape[2][1]]
        r = shape[3]
        return [min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r]
    xs = [p[0] for p in shape[1]]
    ys = [p[1] for p in shape[1]]
    return [min(xs), min(ys), max(xs), max(ys)]


def segment_node(spec, net_node=None):
    """(segment ...) node from a spec dict (ledger / CLI shape)."""
    return _node("segment",
                 _xy("start", spec["start"][0], spec["start"][1]),
                 _xy("end", spec["end"][0], spec["end"][1]),
                 _node("width", ks.atom(ks.fmt_num(
                     spec.get("width", DEFAULT_WIDTH)))),
                 _node("layer", ks.atom(spec.get("layer", DEFAULT_LAYER),
                                        quoted=True)),
                 net_node or _node("net", ks.atom(int(spec.get("netcode", 0)))),
                 _node("uuid", ks.atom(spec.get("uuid") or str(_uuid.uuid4()),
                                       quoted=True)))


def via_node(spec, net_node=None):
    """(via ...) node from a spec dict (ledger / CLI shape)."""
    layers = list(spec.get("layers") or ["F.Cu", "B.Cu"])
    return _node("via",
                 _xy("at", spec["at"][0], spec["at"][1]),
                 _node("size", ks.atom(ks.fmt_num(
                     spec.get("size", DEFAULT_VIA_SIZE)))),
                 _node("drill", ks.atom(ks.fmt_num(
                     spec.get("drill", DEFAULT_VIA_DRILL)))),
                 _node("layers", *[ks.atom(l, quoted=True) for l in layers]),
                 net_node or _node("net", ks.atom(int(spec.get("netcode", 0)))),
                 _node("uuid", ks.atom(spec.get("uuid") or str(_uuid.uuid4()),
                                       quoted=True)))


def spec_node(spec):
    """Rebuild an item node from a removed spec: exact text when the spec was
    captured by the model (sexpr), freshly built otherwise."""
    if spec.get("sexpr"):
        return ks.parse(spec["sexpr"])
    return via_node(spec) if spec.get("kind") == "via" else segment_node(spec)


# --------------------------------------------------------------------------- #
# geometry (pure python - asserted in tests/test_pcb_edit.py)
# --------------------------------------------------------------------------- #

def snap_to_grid(point, grid):
    """(x, y) -> the point on the grid lattice (grid <= 0 keeps it as is)."""
    x, y = float(point[0]), float(point[1])
    if not grid or grid <= 0:
        return (x, y)
    return (round(x / grid) * grid, round(y / grid) * grid)


def is_45_90(a, b, tol=EPS):
    """True when segment a->b runs along a multiple of 45 degrees."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    if abs(dx) < tol and abs(dy) < tol:
        return False                       # zero length has no direction
    angle = math.degrees(math.atan2(dy, dx)) % 45.0
    return min(angle, 45.0 - angle) <= 1e-6


def constrain_to_45(anchor, target):
    """Nearest 0/45/90/135-degree point from anchor toward target.

    Picks the allowed ray closest to the target direction (22.5-degree
    boundaries) and projects the target onto it: straight wins near the axes,
    the diagonal keeps the mean projection. Snap the target to the grid first
    to keep the result on the lattice with the anchor.
    """
    dx, dy = target[0] - anchor[0], target[1] - anchor[1]
    ax, ay = abs(dx), abs(dy)
    if ax < EPS and ay < EPS:
        return (float(anchor[0]), float(anchor[1]))
    tan22 = math.sqrt(2.0) - 1.0
    if ay <= ax * tan22:
        return (anchor[0] + dx, float(anchor[1]))
    if ax <= ay * tan22:
        return (float(anchor[0]), anchor[1] + dy)
    s = (ax + ay) / 2.0
    return (anchor[0] + math.copysign(s, dx), anchor[1] + math.copysign(s, dy))


def seg_point_distance(p, a, b):
    """Distance from point p to segment a-b (mm)."""
    px, py = p
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    span = dx * dx + dy * dy
    if span < EPS * EPS:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / span))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_intersect(a, b, c, d):
    """True when segments a-b and c-d touch or cross."""
    o1, o2 = _orient(a, b, c), _orient(a, b, d)
    o3, o4 = _orient(c, d, a), _orient(c, d, b)
    if (o1 > EPS) != (o2 > EPS) and (o3 > EPS) != (o4 > EPS):
        return True
    def on(p, q, r):
        return (abs(_orient(p, q, r)) <= EPS and
                min(p[0], q[0]) - EPS <= r[0] <= max(p[0], q[0]) + EPS and
                min(p[1], q[1]) - EPS <= r[1] <= max(p[1], q[1]) + EPS)
    return (on(a, b, c) or on(a, b, d) or on(c, d, a) or on(c, d, b))


def seg_seg_distance(a, b, c, d):
    """Distance between segments a-b and c-d (mm, 0 when they touch)."""
    if segments_intersect(a, b, c, d):
        return 0.0
    return min(seg_point_distance(a, c, d), seg_point_distance(b, c, d),
               seg_point_distance(c, a, b), seg_point_distance(d, a, b))


def pad_shape(pad):
    """Pad dict -> ('circle', (x, y), r) | ('capsule', p1, p2, r) | ('poly', [4]).

    pad: {"at": (x, y), "size": (w, h), "rot": deg, "shape": circle|oval|rect}.
    """
    (x, y), (w, h) = pad["at"], pad["size"]
    shape = (pad.get("shape") or "rect").lower()
    if shape == "circle" or (shape == "oval" and abs(w - h) <= EPS):
        return ("circle", (x, y), w / 2.0)
    rot = math.radians(pad.get("rot", 0.0) or 0.0)
    ux, uy = math.cos(rot), math.sin(rot)
    if shape == "oval":
        half = (max(w, h) - min(w, h)) / 2.0
        r = min(w, h) / 2.0
        return ("capsule", (x - ux * half, y - uy * half),
                (x + ux * half, y + uy * half), r)
    hw, hh = w / 2.0, h / 2.0
    corners = [(x + sx * hw * ux - sy * hh * uy, y + sx * hw * uy + sy * hh * ux)
               for sx, sy in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
    return ("poly", corners)


def _point_in_poly(p, corners):
    inside = False
    j = len(corners) - 1
    for i in range(len(corners)):
        xi, yi = corners[i]
        xj, yj = corners[j]
        if (yi > p[1]) != (yj > p[1]):
            if p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi:
                inside = not inside
        j = i
    return inside


def shape_distance_to_segment(shape, a, b):
    """Distance (mm) from segment a-b to a pad shape surface (<= 0 on contact)."""
    if shape[0] == "circle":
        return seg_point_distance(shape[1], a, b) - shape[2]
    if shape[0] == "capsule":
        return seg_seg_distance(shape[1], shape[2], a, b) - shape[3]
    corners = shape[1]
    if _point_in_poly(a, corners) or _point_in_poly(b, corners):
        return -EPS
    return min(seg_seg_distance(corners[i], corners[(i + 1) % len(corners)], a, b)
               for i in range(len(corners)))


def layer_match(layer, layers):
    """Obstacle layer list vs the layer of the item being edited."""
    if layer is None or layers is None:
        return True                        # None = any copper layer
    return layer in layers or "*.Cu" in layers


def obstacle_gap(obs, a, b):
    """Surface distance (mm) between segment a-b and one obstacle dict."""
    kind = obs.get("kind")
    if kind == "segment":
        return (seg_seg_distance(a, b, obs["start"], obs["end"])
                - obs.get("width", 0.0) / 2.0)
    if kind == "via":
        return seg_point_distance(obs["at"], a, b) - obs.get("size", 0.0) / 2.0
    return shape_distance_to_segment(pad_shape(obs), a, b)


def segment_collisions(a, b, width, layer, net, obstacles, clearance=0.0):
    """Obstacles of other nets touched by segment a-b (width mm).

    Same-net copper is a connection, never a collision. Obstacle dicts:
    {"kind": "segment"|"via"|"pad", "uuid", "net", "layers", ...geometry}.
    Returns [{"uuid", "kind", "net", "gap_mm"}] (gap < clearance is a hit).
    """
    hits = []
    for obs in obstacles:
        if obs.get("net") == net:
            continue
        if not layer_match(layer, obs.get("layers")):
            continue
        gap = obstacle_gap(obs, a, b) - width / 2.0
        if gap < clearance - EPS:
            hits.append({"uuid": obs.get("uuid"), "kind": obs.get("kind"),
                         "net": obs.get("net"), "gap_mm": round(gap, 4)})
    return hits


def via_collisions(at, size, net, obstacles, clearance=0.0):
    """Obstacles of other nets touched by a via at `at` (size mm)."""
    return segment_collisions(at, at, size, None, net, obstacles, clearance)


def find_redundant_loops(segments, pad_points, decimals=4):
    """Same-net copper loops that carry no pad-to-pad path.

    segments: [{"uuid", "start": (x, y), "end": (x, y)}, ...] of ONE net.
    pad_points: [(x, y, r), ...] pad locations that must stay wired to each
    other; a pad attaches to every endpoint node within r mm (0 = exact).

    An edge is a candidate when it lies on a closed loop (removing it alone
    cannot disconnect anything). Candidates are grouped by connectivity and a
    group is returned only when deleting the WHOLE group keeps every previously
    connected pad pair connected - i.e. the loop carries no pad-to-pad path.
    Returns a list of groups, each the sorted list of the group's uuids.
    """

    def key(p):
        return (round(p[0], decimals), round(p[1], decimals))

    ends = []
    incident = {}
    for s in segments:
        u, v = key(s["start"]), key(s["end"])
        if u == v:
            continue                       # zero length is not topology
        ends.append((u, v))
        incident.setdefault(u, set()).add(len(ends) - 1)
        incident.setdefault(v, set()).add(len(ends) - 1)

    pad_nodes = set()
    for p in pad_points:
        px, py = p[0], p[1]
        radius = p[2] if len(p) > 2 else 0.0
        for node in incident:
            if math.hypot(node[0] - px, node[1] - py) <= radius + EPS:
                pad_nodes.add(node)

    def walk(start, banned):
        """connected component of node `start` avoiding `banned` edges"""
        seen = {start}
        stack = [start]
        while stack:
            node = stack.pop()
            for ei in incident.get(node, ()):
                if ei in banned:
                    continue
                u, v = ends[ei]
                other = v if u == node else u
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        return seen

    def pad_partition(banned):
        parts, seen = [], set()
        for node in sorted(pad_nodes):
            if node in seen:
                continue
            comp = walk(node, banned)
            seen |= comp
            parts.append(frozenset(n for n in comp if n in pad_nodes))
        return set(parts)

    base = pad_partition(set())

    candidates = []
    for ei, (u, v) in enumerate(ends):
        rest = walk(u, {ei})
        if v in rest:                      # u-v still linked: on a loop
            candidates.append(ei)

    groups, used = [], set()
    for ei in candidates:
        if ei in used:
            continue
        group, stack = set(), [ei]
        used.add(ei)
        while stack:
            cur = stack.pop()
            group.add(cur)
            u, v = ends[cur]
            for node in (u, v):
                for nxt in incident.get(node, ()):
                    if nxt in candidates and nxt not in used:
                        used.add(nxt)
                        stack.append(nxt)
        if pad_partition(group) == base:   # the group carries no pad-to-pad path
            groups.append(sorted(segments[i]["uuid"] for i in group))
    groups.sort()
    return groups



def rewrite_ops(ops, applied):
    """Re-stamp op uuid references with the uuids pcbnew actually assigned."""
    out = []
    for op, rep in zip(ops, applied):
        kind = op["kind"]
        if kind == "add-segments":
            segs = [dict(s) for s in op["segments"]]
            uuids = list(rep.get("uuids", []))
            for spec, u in zip(segs, uuids):
                spec["uuid"] = u
            out.append({"kind": kind, "segments": segs, "uuids": uuids})
        elif kind == "add-vias":
            vias = [dict(v) for v in op["vias"]]
            uuids = list(rep.get("uuids", []))
            for spec, u in zip(vias, uuids):
                spec["uuid"] = u
            out.append({"kind": kind, "vias": vias, "uuids": uuids})
        elif kind == "delete":
            out.append({"kind": kind,
                        "uuids": [r["uuid"] for r in rep.get("removed", [])]})
        elif kind == "set-track-end":
            if rep.get("missing"):
                continue                   # nothing moved, nothing to redo
            out.append({"kind": kind, "uuid": rep["uuid"], "which": op["which"],
                        "point": list(op["point"])})
        elif kind == "translate":
            out.append({"kind": kind, "uuids": list(rep.get("uuids", [])),
                        "dx": op["dx"], "dy": op["dy"]})
        else:
            out.append(dict(op))
    return out


def inverse_of(applied):
    """Apply report -> the op list that reverts it (also the redo of an undo)."""
    inv = []
    for rep in applied:
        kind = rep["kind"]
        if kind in ("add-segments", "add-vias"):
            inv.append({"kind": "delete", "uuids": list(rep.get("uuids", []))})
        elif kind == "delete":
            removed = rep.get("removed", [])
            if removed and all(r.get("sexpr") for r in removed):
                # exact text + the index each had when removed: re-insert
                # the last removed first and the file comes back byte for byte
                inv.append({"kind": "add-items", "items": list(reversed(removed))})
            else:                           # geometry-only specs (pcb_edit / pcbnew path)
                segs = [r for r in removed if r.get("kind") == "segment"]
                vias = [r for r in removed if r.get("kind") == "via"]
                if segs:
                    inv.append({"kind": "add-segments", "segments": segs})
                if vias:
                    inv.append({"kind": "add-vias", "vias": vias})
        elif kind == "add-items":
            inv.append({"kind": "delete", "uuids": list(rep.get("uuids", []))})
        elif kind == "replace":
            inv.append({"kind": "replace", "uuid": rep["uuid"], "sexpr": rep["old_sexpr"]})
        elif kind == "set-nets":
            inv.append({"kind": "set-nets", "sexprs": list(rep["old"])})
        elif kind == "set-head":
            inv.append({"kind": "set-head", "head": rep["head"], "sexpr": rep["old_sexpr"]})
        elif kind == "set-aux-origin":
            inv.append({"kind": kind, "at": rep["old_at"], "index": rep["old_index"],
                        "drop_setup": rep["created"]})
        elif kind == "set-track-end":
            if not rep.get("missing"):
                inv.append({"kind": "set-track-end", "uuid": rep["uuid"],
                            "which": rep["which"], "point": list(rep["old"])})
        elif kind == "translate":
            inv.append({"kind": "translate", "uuids": list(rep.get("uuids", [])),
                        "dx": -rep["dx"], "dy": -rep["dy"]})
        elif kind == "set-footprint":
            inv.append({"kind": "set-footprint", "uuid": rep["uuid"],
                        "at": list(rep["old_at"]), "rot": rep["old_rot"],
                        "layer": rep["old_layer"]})
        elif kind == "set-zone-net":
            inv.append({"kind": "set-zone-net", "uuid": rep["uuid"],
                        "net": rep["old_net"], "netname": rep["old_netname"]})
        elif kind == "set-track-width":
            # one op per old width, so segments that differed come back apart
            for uid, width in rep.get("old", {}).items():
                inv.append({"kind": "set-track-width", "uuids": [uid],
                            "width": width})
    inv.reverse()
    return inv


POINT_HEADS = ("at", "start", "end", "mid", "center", "xy")


def norm_angle(a):
    """Degrees in pcbnew's stored range (-180, 180]."""
    a = round(float(a) % 360.0, 6)
    return a - 360.0 if a > 180.0 else a


def upright_angle(a):
    """Text angle kept readable, as pcbnew stores it: (-90, 90]."""
    a = norm_angle(a)
    if a > 90.0:
        return a - 180.0
    if a <= -90.0:
        return a + 180.0
    return a


def shift_points(node, dx, dy):
    """Translate every coordinate pair below `node` (absolute geometry only:
    callers do not pass footprints, whose children are footprint-local)."""
    for kid in node[1:]:
        if not isinstance(kid, ks.Node):
            continue
        if kid.head in POINT_HEADS and len(kid) >= 3 and isinstance(kid[1], ks.Atom) \
                and isinstance(kid[2], ks.Atom):
            kid[1] = ks.atom(ks.fmt_num(round(float(kid[1].text) + dx, 6)))
            kid[2] = ks.atom(ks.fmt_num(round(float(kid[2].text) + dy, 6)))
        else:
            shift_points(kid, dx, dy)


def reissue_map(ops, applied):
    """Requested add uuids vs the ones pcbnew assigned -> {old: new}."""
    mapping = {}
    for op, rep in zip(ops, applied):
        if op.get("kind") not in ("add-segments", "add-vias"):
            continue
        specs = op.get("segments") or op.get("vias") or []
        for spec, actual in zip(specs, rep.get("uuids", [])):
            want = spec.get("uuid")
            if want and actual and want != actual:
                mapping[want] = actual
    return mapping


# --------------------------------------------------------------------------- #



# --------------------------------------------------------------------------- #
# board model (in-memory s-expression tree + edit ops + ghost diffs)
# --------------------------------------------------------------------------- #

class PcbModel(EditModel):
    """In-memory .kicad_pcb model: edit ops, ghost diffs, undo ledger, write.

    Handles both net formats: legacy boards (KiCad <= 9) declare
    (net <code> "<name>") pairs and items carry bare netcodes; KiCad 10
    boards carry net names on the items and no codes at all (codes are
    synthesized in order of first appearance). flip_footprint() mirrors
    footprint-local geometry across the vertical axis (x -> -x) and swaps
    front/back layers; the ledger keeps both directions so undo is exact.
    """

    def parse(self, text):
        # the file's own ending (KiCad writes one newline; older files may not)
        self._ending = text[len(text.rstrip()):] or ""
        return ks.parse(text)

    def dumps(self):
        return ks.dumps(self.tree) + getattr(self, "_ending", "\n")

    # -- ledger op vocabulary (module-level, exposed for EditModel) ------- #
    def inverse_of(self, applied):
        return inverse_of(applied)

    def rewrite_ops(self, ops, applied):
        return rewrite_ops(ops, applied)

    # ---- index --------------------------------------------------------- #

    def item_nodes(self):
        """uuid -> node for segment/via/footprint/zone items."""
        out = {}
        for node in self.tree[1:]:
            if isinstance(node, ks.Node) and node.head in ITEM_HEADS:
                item_uuid = ks.value(node, "uuid")
                if item_uuid:
                    out[item_uuid] = node
        return out

    def find(self, item_uuid):
        return self.item_nodes().get(item_uuid)

    # ---- nets (both file formats) --------------------------------------- #

    def _has_declarations(self):
        return bool(ks.children(self.tree, "net"))

    @staticmethod
    def _net_name_of(node):
        """Net name of an item node: the quoted atom of its (net ...) child
        (legacy code atoms are bare; the name then lives in the declarations)."""
        net = ks.child(node, "net")
        for a in (net[1:] if net else []):
            if isinstance(a, ks.Atom) and a.quoted:
                return a.text
        return ""

    def nets(self):
        """Net list as {code, name} for items()/resolve_net()."""
        out = []
        for node in ks.children(self.tree, "net"):
            vals = [a.text for a in node[1:] if isinstance(a, ks.Atom)]
            out.append({"code": int(vals[0]),
                        "name": vals[1] if len(vals) > 1 else ""})
        if out:
            return out
        names = []
        for node in self.tree[1:]:
            if not isinstance(node, ks.Node):
                continue
            if node.head in ("segment", "via", "zone"):
                found = [self._net_name_of(node)]
            elif node.head == "footprint":
                found = [self._net_name_of(pad)
                         for pad in ks.children(node, "pad")]
            else:
                continue
            for name in found:
                if name and name not in names:
                    names.append(name)
        return [{"code": 0, "name": ""}] + [
            {"code": i + 1, "name": name} for i, name in enumerate(names)]

    def _net_of(self, node, names, codes):
        """(netcode, netname) of an item node in either file format."""
        net = ks.child(node, "net")
        atoms = [a for a in (net[1:] if net else []) if isinstance(a, ks.Atom)]
        if not atoms:
            return 0, ""
        if atoms[0].quoted:
            return codes.get(atoms[0].text, 0), atoms[0].text
        code = int(atoms[0].text)
        name = atoms[1].text if len(atoms) > 1 else names.get(code, "")
        return code, name

    def _resolve_net(self, netcode, netname):
        nets = self.nets()
        if netname is not None:
            for n in nets:
                if n["name"] == netname:
                    return n["code"], n["name"]
            return int(netcode or 0), netname
        code = int(netcode or 0)
        for n in nets:
            if n["code"] == code:
                return code, n["name"]
        return code, ""

    def _net_node(self, spec):
        """(net ...) child for a new item, in the file's own format."""
        if self._has_declarations():
            return _node("net", ks.atom(int(spec.get("netcode", 0))))
        name = spec.get("netname")
        if name is None:
            name = {n["code"]: n["name"] for n in self.nets()}.get(
                int(spec.get("netcode", 0)), "")
        return _node("net", ks.atom(name, quoted=True))

    # ---- geometry extraction (items JSON) ------------------------------- #

    def items(self):
        """Copper/pad geometry as JSON - the shape pcb_edit.py's `items`
        command and the collision helpers consume."""
        nets = self.nets()
        names = {n["code"]: n["name"] for n in nets}
        codes = {n["name"]: n["code"] for n in nets}
        segments, vias, pads = [], [], []
        zones, graphics, texts = [], [], []
        for node in self.tree[1:]:
            if not isinstance(node, ks.Node):
                continue
            if node.head == "segment":
                segments.append(self._segment_spec(node, names, codes))
            elif node.head == "via":
                vias.append(self._via_spec(node, names, codes))
            elif node.head == "footprint":
                pads.extend(self._pad_specs(node, names, codes))
            elif node.head == "zone":
                zones.append(self._zone_spec(node))
            elif node.head in GRAPHIC_HEADS:
                graphics.append(self._graphic_spec(node))
            elif node.head in ("gr_text", "gr_text_box"):
                texts.append(self._text_spec(node))
        return {"nets": nets, "segments": segments, "vias": vias, "pads": pads,
                "zones": zones, "graphics": graphics, "texts": texts,
                "copper": self.copper()}

    def copper(self):
        """The board's copper layer names from its (layers ...) table, front to back."""
        table = next((n for n in self.tree[1:] if isinstance(n, ks.Node) and n.head == "layers"),
                     None)
        names = [str(n[1].text) for n in (table[1:] if table is not None else [])
                 if isinstance(n, ks.Node) and len(n) > 1 and str(n[1].text).endswith(".Cu")]
        inner = sorted((x for x in names if x.startswith("In")), key=lambda x: int(x[2:-3]))
        return ["F.Cu"] + inner + ["B.Cu"] if names else ["F.Cu", "B.Cu"]

    def layer_names(self):
        """Every layer name of the board's (layers ...) table (canonical names, not
        the user aliases), or None for a board without one."""
        table = next((n for n in self.tree[1:] if isinstance(n, ks.Node) and n.head == "layers"),
                     None)
        if table is None:
            return None
        return [str(n[1].text) for n in table[1:] if isinstance(n, ks.Node) and len(n) > 1]

    def _segment_spec(self, node, names, codes):
        code, name = self._net_of(node, names, codes)
        return {"uuid": ks.value(node, "uuid"),
                "start": _pt(ks.values(node, "start")),
                "end": _pt(ks.values(node, "end")),
                "width": float(ks.value(node, "width") or 0.0),
                "layer": ks.value(node, "layer"),
                "netcode": code, "net": name,
                "locked": bool(ks.child(node, "locked"))}

    def _via_spec(self, node, names, codes):
        code, name = self._net_of(node, names, codes)
        return {"uuid": ks.value(node, "uuid"),
                "at": _pt(ks.values(node, "at")),
                "size": float(ks.value(node, "size") or 0.0),
                "drill": float(ks.value(node, "drill") or 0.0),
                "netcode": code, "net": name,
                "layers": list(ks.values(node, "layers"))}

    def _fp_ref(self, fp):
        for prop in ks.children(fp, "property"):
            vals = [a.text for a in prop[1:] if isinstance(a, ks.Atom)]
            if vals and vals[0] == "Reference":
                return vals[1] if len(vals) > 1 else ""
        for text in ks.children(fp, "fp_text"):
            vals = [a.text for a in text[1:] if isinstance(a, ks.Atom)]
            if vals and vals[0] == "reference":
                return vals[1] if len(vals) > 1 else ""
        return ""

    def _fp_value(self, fp):
        for prop in ks.children(fp, "property"):
            vals = [a.text for a in prop[1:] if isinstance(a, ks.Atom)]
            if vals and vals[0] == "Value":
                return vals[1] if len(vals) > 1 else ""
        for text in ks.children(fp, "fp_text"):
            vals = [a.text for a in text[1:] if isinstance(a, ks.Atom)]
            if vals and vals[0] == "value":
                return vals[1] if len(vals) > 1 else ""
        return ""

    def _pad_specs(self, fp, names, codes):
        fpat = ks.values(fp, "at")
        fx, fy = float(fpat[0]), float(fpat[1])
        frot = float(fpat[2]) if len(fpat) > 2 else 0.0
        ref = self._fp_ref(fp)
        out = []
        for pad in ks.children(fp, "pad"):
            scalars = [a.text for a in pad[1:] if isinstance(a, ks.Atom)]
            shape_tok = scalars[2] if len(scalars) > 2 else "rect"
            shape = {"circle": "circle", "oval": "oval"}.get(shape_tok, "rect")
            pat = ks.values(pad, "at")
            lx, ly = float(pat[0]), float(pat[1])
            prot = float(pat[2]) if len(pat) > 2 else 0.0
            ox, oy = _rot_offset(lx, ly, frot)
            size = [float(v) for v in ks.values(pad, "size")[:2]]
            code, name = self._net_of(pad, names, codes)
            at = [fx + ox, fy + oy]
            rot = prot % 360.0
            out.append({"uuid": ks.value(pad, "uuid")
                        or "%s:%s" % (ref, scalars[0] if scalars else ""),
                        "ref": ref, "pad": scalars[0] if scalars else "",
                        "at": at, "size": size, "rot": rot, "shape": shape,
                        "netcode": code, "net": name,
                        "layers": _copper_layers(ks.values(pad, "layers")),
                        "bbox": _shape_bbox({"at": at, "size": size,
                                             "rot": rot, "shape": shape})})
        return out

    def _zone_spec(self, node):
        """Zone as JSON: net name, layers, keep-out flags, outline, fills."""
        layers = [ks.unescape(l) for l in ks.values(node, "layers")]
        if not layers and ks.value(node, "layer"):
            layers = [ks.unescape(ks.value(node, "layer"))]
        poly = ks.child(node, "polygon")
        ko = ks.child(node, "keepout")
        flags = {}
        if ko is not None:
            for name in ("tracks", "vias", "pads", "copperpour", "footprints"):
                v = ks.value(ko, name)
                flags[name] = (v or "").strip() != "allowed"
        fills = []
        for fp in ks.children(node, "filled_polygon"):
            pts = _pts(fp)
            if pts:
                fills.append({"layer": ks.unescape(ks.value(fp, "layer") or ""),
                              "pts": pts})
        # older files write (net 1) (net_name "GND"): the name stands beside the number
        net = self._net_of(node, {}, {})[1] or ks.unescape(ks.value(node, "net_name", "") or "")
        return {"uuid": ks.value(node, "uuid"), "kind": "zone",
                "net": net,
                "layers": layers, "name": ks.unescape(ks.value(node, "name", "") or ""),
                "keepout": ko is not None, "flags": flags,
                "outline": _pts(poly) if poly is not None else [],
                "fills": fills}

    def _graphic_spec(self, node):
        """gr_* item as JSON: kind, layer, width, points/centre/radius."""
        spec = {"uuid": ks.value(node, "uuid"), "kind": node.head,
                "layer": ks.unescape(ks.value(node, "layer") or ""),
                "w": _f(ks.value(node, "width", 0))}
        if node.head == "gr_circle":
            spec["c"] = _pt(ks.values(node, "center"))
            spec["r"] = _point_dist(ks.values(node, "center"), ks.values(node, "end"))
        else:
            a, b = ks.values(node, "start"), ks.values(node, "end")
            if a and b:
                spec["pts"] = [_pt(a), _pt(b)]
            elif ks.child(node, "pts") is not None:
                spec["pts"] = _pts(node)
            elif ks.value(node, "center"):
                spec["c"] = _pt(ks.values(node, "center"))
                spec["r"] = _f(ks.value(node, "radius", 0))
        return spec

    def _text_spec(self, node):
        return {"uuid": ks.value(node, "uuid"), "kind": node.head,
                "text": _text_of(node) or ks.unescape(ks.value(node, "text") or ""),
                "at": _pt(ks.values(node, "at")),
                "layer": ks.unescape(ks.value(node, "layer") or ""),
                "size": _f(ks.value(node, "size", 1))}

    def item_spec(self, node):
        """Removed-item spec for the undo ledger: the documented geometry
        fields plus the exact node text (sexpr) and its tree index, so undo
        re-inserts the very bytes that were removed."""
        nets = self.nets()
        names = {n["code"]: n["name"] for n in nets}
        codes = {n["name"]: n["code"] for n in nets}
        if node.head == "via":
            spec = {"kind": "via"}
            spec.update(self._via_spec(node, names, codes))
        elif node.head == "segment":
            spec = {"kind": "segment"}
            spec.update(self._segment_spec(node, names, codes))
        else:
            spec = {"kind": node.head, "uuid": ks.value(node, "uuid")}
        spec.pop("net", None)
        spec["index"] = self.tree.index(node)
        spec["sexpr"] = ks.dumps(node)
        return spec

    # ---- low-level op replay (the ledger vocabulary) --------------------- #

    def apply_ops(self, ops):
        applied = []
        for op in ops:
            kind = op["kind"]
            if kind == "add-segments":
                applied.append(self._apply_add(op, "segment"))
            elif kind == "add-vias":
                applied.append(self._apply_add(op, "via"))
            elif kind == "delete":
                applied.append(self._apply_delete(op))
            elif kind == "set-track-end":
                applied.append(self._apply_set_track_end(op))
            elif kind == "translate":
                applied.append(self._apply_translate(op))
            elif kind == "set-footprint":
                applied.append(self._apply_set_footprint(op))
            elif kind == "set-zone-net":
                applied.append(self._apply_set_zone_net(op))
            elif kind == "set-track-width":
                applied.append(self._apply_set_track_width(op))
            elif kind == "add-items":
                applied.append(self._apply_add_items(op))
            elif kind == "replace":
                applied.append(self._apply_replace(op))
            elif kind == "set-nets":
                applied.append(self._apply_set_nets(op))
            elif kind == "set-head":
                applied.append(self._apply_set_head(op))
            elif kind == "set-aux-origin":
                applied.append(self._apply_set_aux_origin(op))
            else:
                raise ValueError("unknown board op kind: %s" % kind)
        return {"applied": applied}

    def _apply_add(self, op, kind):
        key = "segments" if kind == "segment" else "vias"
        uuids = []
        for spec in op.get(key) or []:
            if spec.get("sexpr"):
                node = ks.parse(spec["sexpr"])
            else:
                build = segment_node if kind == "segment" else via_node
                node = build(spec, self._net_node(spec))
            item_uuid = ks.value(node, "uuid")
            spec["uuid"] = item_uuid
            pos = spec.get("index")
            if pos is None or pos > len(self.tree):
                self.tree.append(node)
            else:
                self.tree.insert(pos, node)
            uuids.append(item_uuid)
            self.ghost.add(kind, item_uuid, self._geom(node))
        return {"kind": "add-" + key, "uuids": uuids}

    def _apply_delete(self, op):
        removed = []
        for item_uuid in op["uuids"]:
            node = self.find(item_uuid)
            if node is None:
                continue
            spec = self.item_spec(node)
            removed.append(spec)
            self._ghost("remove", node, item_uuid)
            self.tree.remove(node)
        return {"kind": "delete", "uuids": [r["uuid"] for r in removed],
                "removed": removed}

    def _ghost(self, how, node, item_uuid, before=None):
        """Ghost-diff bookkeeping for kinds with a geometry summary."""
        try:
            geom = self._geom(node)
        except ValueError:
            return
        if how == "add":
            self.ghost.add(node.head, item_uuid, geom)
        elif how == "remove":
            self.ghost.remove(node.head, item_uuid, geom)
        elif before is not None:
            self.ghost.change(node.head, item_uuid, before, geom)

    def _apply_add_items(self, op):
        """Insert items from their exact text (paste, duplicate, undo of a
        footprint / zone / graphic delete)."""
        uuids = []
        for spec in op.get("items") or []:
            node = ks.parse(spec["sexpr"])
            if node.head not in ITEM_HEADS:
                raise ValueError("cannot add a %s here" % node.head)
            item_uuid = ks.value(node, "uuid")
            if not item_uuid or self.find(item_uuid) is not None:
                raise ValueError("item uuid missing or already used: %s" % item_uuid)
            pos = spec.get("index")
            if pos is None or pos > len(self.tree):
                self.tree.append(node)
            else:
                self.tree.insert(pos, node)
            uuids.append(item_uuid)
            self._ghost("add", node, item_uuid)
        return {"kind": "add-items", "uuids": uuids}

    def _apply_replace(self, op):
        """Swap one item for new text with the same uuid (rotate around a
        point, property edits); the old text rides along for the inverse."""
        node = self.find(op["uuid"])
        if node is None:
            raise ValueError("no item %s" % op["uuid"])
        new = ks.parse(op["sexpr"])
        if new.head != node.head or ks.value(new, "uuid") != op["uuid"]:
            raise ValueError("replacement must keep the item's kind and uuid")
        try:
            before = self._geom(node)
        except ValueError:
            before = None
        old_sexpr = ks.dumps(node)
        self.tree[self.tree.index(node)] = new
        self._ghost("change", new, op["uuid"], before)
        return {"kind": "replace", "uuid": op["uuid"], "sexpr": op["sexpr"], "old_sexpr": old_sexpr}

    HEADS = ("general", "layers", "setup")       # board-level sections set-head may swap

    def _apply_set_head(self, op):
        """Swap one board-level section (layers, setup, general) for new text;
        sexpr None removes it. The old text rides along for the inverse."""
        head = op["head"]
        if head not in self.HEADS:
            raise ValueError("not a board section: %s" % head)
        old = next((n for n in self.tree[1:] if isinstance(n, ks.Node) and n.head == head), None)
        old_sexpr = ks.dumps(old) if old is not None else None
        new = ks.parse(op["sexpr"]) if op.get("sexpr") else None
        if new is not None and new.head != head:
            raise ValueError("replacement must be a (%s ...) section" % head)
        if old is not None and new is not None:
            self.tree[self.tree.index(old)] = new
        elif old is not None:
            self.tree.remove(old)
        elif new is not None:
            heads = [n.head if isinstance(n, ks.Node) else None for n in self.tree]
            before = [i for i, h in enumerate(heads) if h in self.HEADS[:self.HEADS.index(head)]]
            self.tree.insert((before[-1] + 1) if before else min(len(self.tree), 3), new)
        return {"kind": "set-head", "head": head, "sexpr": op.get("sexpr"), "old_sexpr": old_sexpr}

    def _apply_set_nets(self, op):
        """Swap the board's (net <code> "<name>") declarations (boards that
        still declare nets; Update PCB adds the new ones)."""
        old = [n for n in self.tree[1:] if isinstance(n, ks.Node) and n.head == "net"]
        at = self.tree.index(old[0]) if old else len(self.tree)
        for n in old:
            self.tree.remove(n)
        self.tree[at:at] = [ks.parse(t) for t in op["sexprs"]]
        return {"kind": "set-nets", "sexprs": list(op["sexprs"]), "old": [ks.dumps(n) for n in old]}

    def _apply_set_aux_origin(self, op):
        """Set (op["at"] = [x, y]) or remove (None) the (aux_axis_origin x y)
        entry of the (setup ...) section, creating the section when needed.
        "index" pins where a restored entry goes; "drop_setup" removes the
        section again when it ends up empty (undo of a created section)."""
        at = op["at"]
        setup = ks.child(self.tree, "setup")
        created = setup is None
        old = ks.child(setup, "aux_axis_origin") if setup is not None else None
        old_at = [float(a) for a in ks.values(setup, "aux_axis_origin")[:2]] if old is not None else None
        old_index = setup.index(old) if old is not None else None
        if at is not None and created:
            setup = ks.parse("(setup)")
            layers = ks.child(self.tree, "layers")
            self.tree.insert(self.tree.index(layers) + 1 if layers is not None else len(self.tree), setup)
        if old is not None:
            setup.remove(old)
        if at is not None:
            node = ks.parse("(aux_axis_origin %s %s)" % (ks.fmt_num(at[0]), ks.fmt_num(at[1])))
            index = op.get("index")
            if index is None:
                later = [setup.index(n) for n in setup[1:] if isinstance(n, ks.Node)
                         and n.head in ("grid_origin", "pcbplotparams")]
                index = min(later) if later else len(setup)
            setup.insert(index, node)
        elif setup is not None and op.get("drop_setup") and len(setup) == 1:
            self.tree.remove(setup)
        return {"kind": "set-aux-origin", "at": at, "old_at": old_at,
                "old_index": old_index, "created": created and at is not None}

    def replace_items(self, name, nodes, save=True):
        ops = [{"kind": "replace", "uuid": ks.value(n, "uuid"), "sexpr": ks.dumps(n)} for n in nodes]
        return self.edit(name, ops, save=save)

    def add_items(self, name, nodes, save=True):
        return self.edit(name, [{"kind": "add-items", "items": [{"sexpr": ks.dumps(n)} for n in nodes]}], save=save)

    def _apply_set_track_end(self, op):
        node = self.find(op["uuid"])
        which = op["which"]
        if node is None or node.head != "segment" \
                or which not in ("start", "end"):
            return {"kind": "set-track-end", "uuid": op["uuid"],
                    "which": which, "missing": True}
        end = ks.child(node, which)
        old = [float(end[1].text), float(end[2].text)]
        point = [float(op["point"][0]), float(op["point"][1])]
        before = self._geom(node)
        end[1] = ks.atom(ks.fmt_num(point[0]))
        end[2] = ks.atom(ks.fmt_num(point[1]))
        self.ghost.change("segment", op["uuid"], before, self._geom(node))
        return {"kind": "set-track-end", "uuid": op["uuid"], "which": which,
                "old": old, "point": point}

    def _apply_translate(self, op):
        dx, dy = float(op["dx"]), float(op["dy"])
        moved = []
        for item_uuid in op["uuids"]:
            node = self.find(item_uuid)
            if node is None:
                continue
            try:
                before = self._geom(node)
            except ValueError:
                before = None
            self._translate_node(node, dx, dy)
            self._ghost("change", node, item_uuid, before)
            moved.append(item_uuid)
        return {"kind": "translate", "uuids": moved, "dx": dx, "dy": dy}

    def _apply_set_footprint(self, op):
        node = self.find(op["uuid"])
        if node is None or node.head != "footprint":
            raise ValueError("not a footprint uuid: %s" % op["uuid"])
        before = self._geom(node)
        old_layer = ks.value(node, "layer")
        layer = str(op.get("layer", old_layer))
        if layer != old_layer:
            self._flip_fp_children(node)
            lay = ks.child(node, "layer")
            lay[1] = ks.atom(layer, quoted=lay[1].quoted)
        if layer == old_layer:
            # pads and texts store absolute angles: they turn with the footprint
            self._rotate_children(node, float(op.get("rot", 0.0)) - before["rot"])
        self._set_at(node, float(op["at"][0]), float(op["at"][1]),
                     float(op.get("rot", 0.0)))
        self.ghost.change("footprint", op["uuid"], before, self._geom(node))
        return {"kind": "set-footprint", "uuid": op["uuid"],
                "at": [float(op["at"][0]), float(op["at"][1])],
                "rot": float(op.get("rot", 0.0)), "layer": layer,
                "old_at": list(before["at"]), "old_rot": before["rot"],
                "old_layer": before["layer"]}

    def _apply_set_track_width(self, op):
        """One width for a set of track segments; the old widths ride along."""
        width = float(op["width"])
        old = {}
        for item_uuid in op["uuids"]:
            node = self.find(item_uuid)
            if node is None or node.head != "segment":
                raise ValueError("not a track segment: %s" % item_uuid)
            wnode = ks.child(node, "width")
            if wnode is None:
                raise ValueError("segment without a width: %s" % item_uuid)
            geom = self._geom(node)
            old[item_uuid] = float(wnode[1].text)
            wnode[1] = ks.atom(ks.fmt_num(width))
            self.ghost.change("segment", item_uuid,
                              dict(geom, width=old[item_uuid]),
                              dict(geom, width=width))
        return {"kind": "set-track-width", "uuids": list(old), "width": width,
                "old": old}

    def _apply_set_zone_net(self, op):
        node = self.find(op["uuid"])
        if node is None or node.head != "zone":
            raise ValueError("not a zone uuid: %s" % op["uuid"])
        before = self._geom(node)
        code = int(op.get("net") or 0)
        name = op.get("netname")
        net_node = ks.child(node, "net")
        if net_node is not None and net_node[1].quoted:
            net_node[1] = ks.atom(name or "", quoted=True)
        elif net_node is not None:
            net_node[1] = ks.atom(code)
        name_node = ks.child(node, "net_name")
        if name_node is not None:
            name_node[1] = ks.atom(name or "", quoted=True)
        elif name is not None and net_node is not None:
            node.insert(node.index(net_node) + 1,
                        _node("net_name", ks.atom(name, quoted=True)))
        self.ghost.change("zone", op["uuid"], before, self._geom(node))
        return {"kind": "set-zone-net", "uuid": op["uuid"], "net": code,
                "netname": name, "old_net": before["net"],
                "old_netname": before["netname"]}

    # ---- node mutation helpers ------------------------------------------ #

    def _geom(self, node):
        if node.head == "segment":
            return {"start": _pt(ks.values(node, "start")),
                    "end": _pt(ks.values(node, "end"))}
        if node.head == "via":
            return {"at": _pt(ks.values(node, "at"))}
        if node.head == "footprint":
            vals = ks.values(node, "at")
            return {"at": _pt(vals),
                    "rot": float(vals[2]) if len(vals) > 2 else 0.0,
                    "layer": ks.value(node, "layer")}
        if node.head in GRAPHIC_HEADS:
            a, b = ks.values(node, "start"), ks.values(node, "end")
            return {"pts": [_pt(a), _pt(b)] if a and b else
                    _pts(node),
                    "layer": ks.unescape(ks.value(node, "layer") or "")}
        if node.head in ("gr_text", "gr_text_box"):
            return {"at": _pt(ks.values(node, "at")),
                    "text": ks.unescape(ks.value(node, "text") or "")}
        if node.head == "zone":
            poly = ks.child(node, "polygon")
            net = ks.child(node, "net")
            atoms = [a for a in (net[1:] if net else [])
                     if isinstance(a, ks.Atom)]
            geo = {"outline": _pts(poly) if poly is not None else [],
                   "keepout": ks.child(node, "keepout") is not None}
            if atoms and atoms[0].quoted:
                geo.update({"net": 0, "netname": atoms[0].text})
            else:
                geo.update({"net": int(atoms[0].text) if atoms else 0,
                            "netname": ks.value(node, "net_name", "")})
            return geo
        raise ValueError("no geometry for %s" % node.head)

    @staticmethod
    def _set_at(node, x, y, rot):
        # KiCad omits the rotation atom when it is zero
        at = ks.child(node, "at")
        at[1] = ks.atom(ks.fmt_num(x))
        at[2] = ks.atom(ks.fmt_num(y))
        if rot:
            if len(at) > 3:
                at[3] = ks.atom(ks.fmt_num(rot))
            else:
                at.append(ks.atom(ks.fmt_num(rot)))
        elif len(at) > 3:
            del at[3:]

    @staticmethod
    def _rotate_children(node, delta):
        """Add `delta` degrees to the absolute angle of every pad, property
        and text of a footprint, as pcbnew does: pads in [0, 360) and without
        a zero angle, texts kept upright in (-90, 90]; the footprint's own
        angle is stored in (-180, 180] (checked against pcbnew's Rotate)."""
        if not delta % 360:
            return
        for kid in node[1:]:
            if not isinstance(kid, ks.Node) or kid.head not in ("pad", "property", "fp_text", "fp_text_box"):
                continue
            at = ks.child(kid, "at")
            if at is None or len(at) < 3:
                continue
            old = float(at[3].text) if len(at) > 3 and isinstance(at[3], ks.Atom) else 0.0
            if kid.head == "pad":           # pads: [0, 360)
                new = round((old + delta) % 360.0, 6)
            else:                           # texts stay upright: (-90, 90]
                new = upright_angle(old + delta)
            if new == 0 and kid.head == "pad":
                del at[3:]
            elif len(at) > 3:
                at[3] = ks.atom(ks.fmt_num(new))
            else:
                at.append(ks.atom(ks.fmt_num(new)))

    @staticmethod
    def _translate_node(node, dx, dy):
        if node.head in ("segment", "via", "footprint"):
            names = ("start", "end") if node.head == "segment" else ("at",)
            for name in names:
                c = ks.child(node, name)
                c[1] = ks.atom(ks.fmt_num(float(c[1].text) + dx))
                c[2] = ks.atom(ks.fmt_num(float(c[2].text) + dy))
            return
        # zones, arcs, board graphics: every absolute point they carry
        shift_points(node, dx, dy)

    def _flip_fp_children(self, node):
        """Mirror footprint-local geometry across the vertical axis: x -> -x,
        rotations negate, F/B layers swap, text gains/loses justify mirror."""
        for kid in node[1:]:
            if isinstance(kid, ks.Node):
                self._flip_tree(kid)

    def _flip_tree(self, node):
        head = node.head
        if head in ("at", "start", "end", "center", "mid", "xy") \
                and len(node) >= 3 and isinstance(node[1], ks.Atom):
            node[1] = ks.atom(ks.fmt_num(-float(node[1].text)))
            if head == "at" and len(node) > 3 and isinstance(node[3], ks.Atom):
                node[3] = ks.atom(ks.fmt_num(-float(node[3].text)))
        elif head == "layer" and len(node) > 1:
            self._swap_layer(node, 1)
        elif head == "layers":
            for i in range(1, len(node)):
                if isinstance(node[i], ks.Atom):
                    self._swap_layer(node, i)
        elif head in ("property", "fp_text"):
            for kid in node[1:]:
                if isinstance(kid, ks.Node):
                    self._flip_tree(kid)
            self._toggle_mirror(node)
        else:
            for kid in node[1:]:
                if isinstance(kid, ks.Node):
                    self._flip_tree(kid)

    @staticmethod
    def _swap_layer(node, i):
        tok = node[i].text
        if tok.startswith("F.") or tok.startswith("B."):
            node[i] = ks.atom(("B." if tok.startswith("F.") else "F.")
                              + tok[2:], quoted=node[i].quoted)

    @staticmethod
    def _toggle_mirror(node):
        effects = ks.child(node, "effects")
        if effects is None:
            return
        justify = ks.child(effects, "justify")
        if justify is None:
            justify = _node("justify")
            effects.append(justify)
        mirror = None
        for a in justify[1:]:
            if isinstance(a, ks.Atom) and a.text == "mirror":
                mirror = a
                break
        if mirror is not None:
            justify.remove(mirror)
            if len(justify) == 1:
                effects.remove(justify)
        else:
            justify.append(ks.atom("mirror"))

    # ---- zones (lite: read + net change only) ---------------------------- #

    def footprints(self):
        out = []
        for node in ks.children(self.tree, "footprint"):
            out.append(self._geom(node) | {
                "uuid": ks.value(node, "uuid"),
                "reference": self._fp_ref(node),
                "value": self._fp_value(node),
                "locked": self._fp_locked(node)})
        return out

    def footprint_texts(self):
        """footprint uuid -> {Reference|Value: {at [x, y] board mm, layer, hidden}}."""
        out = {}
        for node in ks.children(self.tree, "footprint"):
            fat = ks.values(node, "at")
            fx, fy = float(fat[0]), float(fat[1])
            frot = float(fat[2]) if len(fat) > 2 else 0.0
            texts = {}
            for kid in node[1:]:
                if not (isinstance(kid, ks.Node) and kid.head in ("property", "fp_text")
                        and len(kid) > 2 and isinstance(kid[1], ks.Atom)):
                    continue
                name = ks.unescape(kid[1].text).capitalize()
                at = ks.values(kid, "at")
                if name not in ("Reference", "Value") or len(at) < 2:
                    continue
                ox, oy = _rot_offset(_f(at[0]), _f(at[1]), frot)
                effects = ks.child(kid, "effects")
                texts[name] = {"at": [round(fx + ox, 4), round(fy + oy, 4)],
                               "layer": ks.unescape(ks.value(kid, "layer") or ""),
                               "hidden": bool(_hidden(kid) or (effects is not None and _hidden(effects)))}
            out[ks.value(node, "uuid")] = texts
        return out

    def footprint_text_op(self, fp_id, field, at=None, hidden=None):
        """One replace op that moves (`at`, board mm) or hides/shows the
        Reference or Value text of a footprint, named by uuid or reference.
        The text keeps its angle, layer and size."""
        hits = [n for n in ks.children(self.tree, "footprint") if ks.value(n, "uuid") == fp_id] \
            or [n for n in ks.children(self.tree, "footprint") if self._fp_ref(n) == fp_id]
        if len(hits) != 1:
            raise ValueError("%s: %s (use the reference or the uuid from model.list-items)"
                             % (fp_id, "not a footprint" if not hits else "names several footprints"))
        if self._fp_locked(hits[0]):
            raise ValueError("%s is locked" % fp_id)
        new = ks.parse(ks.dumps(hits[0]))
        text = None
        for kid in new[1:]:
            if isinstance(kid, ks.Node) and kid.head in ("property", "fp_text") and len(kid) > 2 \
                    and isinstance(kid[1], ks.Atom) and ks.unescape(kid[1].text).lower() == field.lower():
                text = kid
                break
        pos = ks.child(text, "at") if text is not None else None
        if pos is None:
            raise ValueError("%s has no %s text" % (fp_id, field))
        if at is not None:
            fat = ks.values(new, "at")
            lx, ly = _rot_offset(float(at[0]) - float(fat[0]), float(at[1]) - float(fat[1]),
                                 -(float(fat[2]) if len(fat) > 2 else 0.0))
            pos[1], pos[2] = ks.atom(ks.fmt_num(round(lx, 4))), ks.atom(ks.fmt_num(round(ly, 4)))
        if hidden is not None:
            for kid in list(text[1:]):           # every spelling of hidden goes first
                if (isinstance(kid, ks.Node) and kid.head == "hide") or \
                        (isinstance(kid, ks.Atom) and not kid.quoted and kid.text == "hide"):
                    text.remove(kid)
            effects = ks.child(text, "effects")
            if effects is not None:
                for kid in list(effects[1:]):
                    if (isinstance(kid, ks.Node) and kid.head == "hide") or \
                            (isinstance(kid, ks.Atom) and not kid.quoted and kid.text == "hide"):
                        effects.remove(kid)
            if hidden:
                if text.head == "property":
                    layer = ks.child(text, "layer")
                    text.insert(text.index(layer) + 1 if layer is not None else 3,
                                _node("hide", ks.atom("yes")))
                else:
                    # old fp_text: KiCad expects (at ...) right after the string and
                    # writes the bare word after (layer ...)
                    layer = ks.child(text, "layer") or ks.child(text, "at")
                    text.insert(text.index(layer) + 1 if layer is not None else len(text),
                                ks.atom("hide"))
        return {"kind": "replace", "uuid": ks.value(new, "uuid"), "sexpr": ks.dumps(new)}

    def footprint_extents(self):
        """reference -> {lib, box, courtyard}: the footprint's courtyard and silkscreen
        graphics, and the courtyard alone.

        `box` is [left, top, right, bottom] in board coordinates, turned with the
        footprint and widened by half the stroke; None for a footprint without
        such graphics. Visible Reference/Value silkscreen texts count (estimated box).
        """
        out = {}
        for node in ks.children(self.tree, "footprint"):
            at = ks.values(node, "at")
            fx, fy = float(at[0]), float(at[1])
            frot = float(at[2]) if len(at) > 2 else 0.0
            xs, ys, cxs, cys = [], [], [], []
            for g in node[1:]:
                if not isinstance(g, ks.Node) or g.head not in FP_GRAPHIC_HEADS:
                    continue
                layer = ks.unescape(ks.value(g, "layer") or "")
                if not layer.endswith((".CrtYd", ".SilkS")):
                    continue
                court = layer.endswith(".CrtYd")
                stroke = ks.child(g, "stroke")
                half = _f(ks.value(stroke, "width") if stroke is not None
                          else ks.value(g, "width")) / 2.0
                if g.head == "fp_circle":
                    (cx, cy), (ex, ey) = _pt(ks.values(g, "center")), _pt(ks.values(g, "end"))
                    r = math.hypot(ex - cx, ey - cy)
                    pts = [[cx - r, cy - r], [cx + r, cy + r]]
                elif g.head == "fp_poly":
                    pts = _pts(g)
                else:
                    pts = [_pt(ks.values(g, k)) for k in ("start", "mid", "end")
                           if len(ks.values(g, k)) >= 2]
                    if g.head == "fp_rect" and len(pts) == 2:      # the other two corners
                        pts += [[pts[0][0], pts[1][1]], [pts[1][0], pts[0][1]]]
                for lx, ly in pts:
                    ox, oy = _rot_offset(lx, ly, frot)
                    xs.append(fx + ox)
                    ys.append(fy + oy)
                    xs.append(fx + ox + half)
                    xs.append(fx + ox - half)
                    ys.append(fy + oy + half)
                    ys.append(fy + oy - half)
                    if court:
                        cxs += [fx + ox - half, fx + ox + half]
                        cys += [fy + oy - half, fy + oy + half]
            for text in list(ks.children(node, "property")) + list(ks.children(node, "fp_text")):
                atoms = [a.text for a in text[1:] if isinstance(a, ks.Atom)]
                if len(atoms) < 2 or atoms[0].lower() not in ("reference", "value") \
                        or "hide" in atoms or _hidden(text):
                    continue
                layer = ks.unescape(ks.value(text, "layer") or "")
                if not layer.endswith(".SilkS"):
                    continue
                effects = ks.child(text, "effects")
                if effects is not None and _hidden(effects):
                    continue
                font = ks.child(effects, "font") if effects is not None else None
                size = ks.values(font, "size") if font is not None else []
                sw = _f(size[0]) if size else 1.0
                sh = _f(size[1]) if len(size) > 1 else sw
                thick = _f(ks.value(font, "thickness")) if font is not None else 0.15
                tw, th = len(atoms[1]) * sw + thick, sh + thick
                at = ks.values(text, "at")
                tx, ty = _f(at[0]), _f(at[1])
                tw = th = max(tw, th)      # a square: the text stays upright when the part turns
                ox, oy = _rot_offset(tx, ty, frot)
                xs += [fx + ox - tw / 2, fx + ox + tw / 2]
                ys += [fy + oy - th / 2, fy + oy + th / 2]
            out[self._fp_ref(node)] = {
                "lib": ks.unescape(node[1].text) if len(node) > 1 and isinstance(node[1], ks.Atom) else "",
                "box": [min(xs), min(ys), max(xs), max(ys)] if xs else None,
                "courtyard": [min(cxs), min(cys), max(cxs), max(cys)] if cxs else None}
        return out

    @staticmethod
    def _fp_locked(node):
        """KiCad's locked flag: `(locked yes)`, or the bare `locked` atom of older files."""
        flag = ks.child(node, "locked")
        if flag is not None:
            return len(flag) < 2 or flag[1].text != "no"
        return any(isinstance(a, ks.Atom) and a.text == "locked" for a in node[1:])

    def zones(self):
        out = []
        for node in ks.children(self.tree, "zone"):
            out.append(self._geom(node) | {
                "uuid": ks.value(node, "uuid"),
                "layer": ks.value(node, "layer"),
                "layers": list(ks.values(node, "layers"))})
        return out

    # ---- model-level edit ops (task M2 vocabulary) ----------------------- #

    def add_track_segment(self, start, end, width=DEFAULT_WIDTH,
                          layer=DEFAULT_LAYER, netcode=0, netname=None,
                          save=True):
        code, name = self._resolve_net(netcode, netname)
        spec = {"start": list(start), "end": list(end), "width": width,
                "layer": layer, "netcode": code, "netname": name}
        return self.edit("add-track", [{"kind": "add-segments",
                                        "segments": [spec]}], save=save)

    def add_track_polyline(self, points, width=DEFAULT_WIDTH,
                           layer=DEFAULT_LAYER, netcode=0, netname=None,
                           save=True):
        code, name = self._resolve_net(netcode, netname)
        specs = [{"start": list(a), "end": list(b), "width": width,
                  "layer": layer, "netcode": code, "netname": name}
                 for a, b in zip(points, points[1:])]
        return self.edit("add-track", [{"kind": "add-segments",
                                        "segments": specs}], save=save)

    # ---- board graphics and text (phase-5 S2) --------------------------- #

    def _graphic_sexpr(self, kind, points, layer, width):
        """The board-file text of one gr_line|gr_rect|gr_circle|gr_arc|gr_poly.

        points: [start, end] (line/rect), [centre, edge] (circle),
        [start, mid, end] (arc), 2..64 vertices (poly). Node child order
        matches what pcbnew 10 writes (measured on samples/rc_led).
        """
        head = {"line": "gr_line", "rect": "gr_rect", "circle": "gr_circle",
                "arc": "gr_arc", "poly": "gr_poly"}[kind]
        pts = [[float(q) for q in p[:2]] for p in points]
        need = {"gr_line": 2, "gr_rect": 2, "gr_circle": 2, "gr_arc": 3}.get(head)
        if need and len(pts) != need:
            raise ValueError("%s needs %d points" % (kind, need))
        if not 2 <= len(pts) <= 64:
            raise ValueError("a graphic needs 2..64 points")
        stroke = _node("stroke", _node("width", ks.atom(ks.fmt_num(float(width)))),
                       _node("type", ks.atom("default")))
        if head == "gr_line":
            kids = [_xy("start", *pts[0]), _xy("end", *pts[1]), stroke]
        elif head == "gr_rect":
            kids = [_xy("start", *pts[0]), _xy("end", *pts[1]), stroke,
                    _node("fill", ks.atom("no"))]
        elif head == "gr_circle":
            kids = [_xy("center", *pts[0]), _xy("end", *pts[1]), stroke,
                    _node("fill", ks.atom("no"))]
        elif head == "gr_arc":
            kids = [_xy("start", *pts[0]), _xy("mid", *pts[1]),
                    _xy("end", *pts[2]), stroke]
        else:
            kids = [_node("pts", *[_xy("xy", *q) for q in pts]), stroke,
                    _node("fill", ks.atom("no"))]
        node = _node(head, *kids,
                     _node("layer", ks.atom(layer, quoted=True)),
                     _node("uuid", ks.atom(str(_uuid.uuid4()), quoted=True)))
        return ks.dumps(node)

    def add_graphic(self, kind, points, layer=DEFAULT_LAYER, width=0.1,
                    save=True):
        """Add one graphic (see _graphic_sexpr) as one ledger entry."""
        return self.add_graphics([(kind, points)], layer=layer, width=width,
                                 save=save)

    def add_graphics(self, graphics, layer=DEFAULT_LAYER, width=0.1, save=True,
                     label="add-graphic"):
        """Add several (kind, points) graphics as ONE ledger entry."""
        items = [{"sexpr": self._graphic_sexpr(kind, points, layer, width)}
                 for kind, points in graphics]
        return self.edit(label, [{"kind": "add-items", "items": items}],
                         save=save)

    def add_zone(self, points, net=None, layers=("F.Cu",), keepout=None,
                 name="", save=True, clearance=0.5, solid_pads=False):
        """Add a zone pour (net given) or a keep-out (`keepout` flag dict).

        Child order measured from pcbnew 10 (samples/rc_led_zone): hatch,
        connect_pads, min_thickness, keepout?, placement?, fill, polygon.
        """
        pts = [[float(q) for q in p[:2]] for p in points]
        if len(pts) < 3:
            raise ValueError("a zone outline needs 3 or more points")
        kids = []
        if keepout:
            kids.append(_node("layers", *[ks.atom(l, quoted=True) for l in layers]))
        else:
            if not net:
                raise ValueError("a copper zone needs a net")
            kids.append(_node("net", ks.atom(net, quoted=True)))
            if len(layers or ()) > 1:            # one zone poured on several copper layers
                kids.append(_node("layers", *[ks.atom(l, quoted=True) for l in layers]))
            else:
                kids.append(_node("layer", ks.atom(layers[0] if layers else "F.Cu",
                                                  quoted=True)))
        kids.append(_node("uuid", ks.atom(str(_uuid.uuid4()), quoted=True)))
        if name:
            kids.append(_node("name", ks.atom(name, quoted=True)))
        kids.append(_node("hatch", ks.atom("edge"), ks.atom("0.5")))
        gap = ks.fmt_num(round(float(clearance), 4))
        kids.append(_node("connect_pads", *(
            ([ks.atom("yes")] if solid_pads and not keepout else [])
            + [_node("clearance", ks.atom("0" if keepout else gap))])))
        kids.append(_node("min_thickness", ks.atom("0.25")))
        if keepout:
            flags = {k: bool(keepout.get(k)) for k in
                     ("tracks", "vias", "pads", "copperpour", "footprints")}
            kids.append(_node("keepout", *[
                _node(f, ks.atom("not_allowed" if flags[f] else "allowed"))
                for f in ("tracks", "vias", "pads", "copperpour", "footprints")]))
            kids.append(_node("placement", _node("enabled", ks.atom("no")),
                              _node("sheetname", ks.atom("", quoted=True))))
        kids.append(_node("fill",
                          _node("thermal_gap", ks.atom("0.5" if keepout else gap)),
                          _node("thermal_bridge_width", ks.atom("0.5")),
                          _node("island_removal_mode", ks.atom("0"))))
        kids.append(_node("polygon", _node("pts", *[_xy("xy", *q) for q in pts])))
        node = _node("zone", *kids)
        return self.edit("add-zone",
                         [{"kind": "add-items",
                           "items": [{"sexpr": ks.dumps(node)}]}], save=save)

    def set_zone_outline(self, item_uuid, points, save=True):
        """Replace a zone's outline, keeping every other child (the fills of
        a pour survive an outline edit; KiCad refills later)."""
        node = self.item_nodes().get(item_uuid)
        if node is None or node.head != "zone":
            raise ValueError("no zone with uuid %s" % item_uuid)
        pts = [[float(q) for q in p[:2]] for p in points]
        if len(pts) < 3:
            raise ValueError("a zone outline needs 3 or more points")
        node = ks.parse(ks.dumps(node))       # edit a copy, keep the original
        poly = ks.child(node, "polygon")
        fresh = _node("polygon", _node("pts", *[_xy("xy", *q) for q in pts]))
        if poly is None:
            node.append(fresh)
        else:
            node[node.index(poly)] = fresh
        return self.edit("set-zone-outline",
                         [{"kind": "replace", "uuid": item_uuid,
                           "sexpr": ks.dumps(node)}], save=save)

    def add_text(self, text, at, layer="F.SilkS", size=1.27, angle=0.0,
                 save=True):
        """Add one gr_text (stroke font). KiCad puts the angle in `at`."""
        x, y = float(at[0]), float(at[1])
        node = _node("gr_text", ks.atom(text, quoted=True),
                     _node("at", ks.atom(ks.fmt_num(x)), ks.atom(ks.fmt_num(y)),
                           ks.atom(ks.fmt_num(float(angle)))),
                     _node("layer", ks.atom(layer, quoted=True)),
                     _node("uuid", ks.atom(str(_uuid.uuid4()), quoted=True)),
                     _node("effects", _node("font",
                                            _node("size", ks.atom(ks.fmt_num(float(size))),
                                                  ks.atom(ks.fmt_num(float(size)))))))
        return self.edit("add-text",
                         [{"kind": "add-items",
                           "items": [{"sexpr": ks.dumps(node)}]}], save=save)

    def move_track_segment(self, item_uuid, dx=0.0, dy=0.0, save=True):
        return self.edit("move-segment",
                         [{"kind": "translate", "uuids": [item_uuid],
                           "dx": dx, "dy": dy}], save=save)

    def move_track_end(self, item_uuid, which, point, save=True):
        return self.edit("move-track-end",
                         [{"kind": "set-track-end", "uuid": item_uuid,
                           "which": which, "point": list(point)}], save=save)

    def set_track_width(self, uuids, width, save=True):
        return self.edit("set-track-width",
                         [{"kind": "set-track-width", "uuids": list(uuids),
                           "width": float(width)}], save=save)

    def delete_track_segment(self, item_uuid, save=True):
        return self.delete_items([item_uuid], save=save)

    def delete_items(self, uuids, save=True):
        return self.edit("delete-items", [{"kind": "delete",
                                           "uuids": list(uuids)}], save=save)

    def add_via(self, at, size=DEFAULT_VIA_SIZE, drill=DEFAULT_VIA_DRILL,
                layers=("F.Cu", "B.Cu"), netcode=0, netname=None, save=True):
        code, name = self._resolve_net(netcode, netname)
        spec = {"at": list(at), "size": size, "drill": drill,
                "layers": list(layers), "netcode": code, "netname": name}
        return self.edit("add-via", [{"kind": "add-vias", "vias": [spec]}],
                         save=save)

    def move_via(self, item_uuid, dx=0.0, dy=0.0, save=True):
        return self.move_track_segment(item_uuid, dx, dy, save=save)

    def delete_via(self, item_uuid, save=True):
        return self.delete_items([item_uuid], save=save)

    def _fp_op(self, item_uuid, at, rot, layer, name, save=True):
        return self.edit(name, [{"kind": "set-footprint", "uuid": item_uuid,
                                 "at": list(at), "rot": rot, "layer": layer}],
                         save=save)

    def move_footprint(self, item_uuid, at, save=True):
        geom = self._geom(self._fp(item_uuid))
        return self._fp_op(item_uuid, at, geom["rot"], geom["layer"],
                           "move-footprint", save=save)

    def rotate_footprint(self, item_uuid, degrees, save=True):
        geom = self._geom(self._fp(item_uuid))
        rot = norm_angle(geom["rot"] + float(degrees))
        return self._fp_op(item_uuid, geom["at"], rot, geom["layer"],
                           "rotate-footprint", save=save)

    def flip_footprint(self, item_uuid, save=True):
        geom = self._geom(self._fp(item_uuid))
        layer = "B.Cu" if geom["layer"] == "F.Cu" else "F.Cu"
        return self._fp_op(item_uuid, geom["at"], (-geom["rot"]) % 360.0, layer,
                           "flip-footprint", save=save)

    def set_zone_net(self, item_uuid, netcode=0, netname=None, save=True):
        code, name = self._resolve_net(netcode, netname)
        return self.edit("set-zone-net",
                         [{"kind": "set-zone-net", "uuid": item_uuid,
                           "net": code, "netname": name}], save=save)

    def _fp(self, item_uuid):
        node = self.find(item_uuid)
        if node is None or node.head != "footprint":
            raise ValueError("not a footprint uuid: %s" % item_uuid)
        return node

# --------------------------------------------------------------------------- #
# request building (trust boundaries + geometry rules)
# --------------------------------------------------------------------------- #

def parse_point(text):
    try:
        x, y = str(text).split(",")
        return (float(x), float(y))
    except (AttributeError, ValueError):
        common.error("usage", "expected 'x,y' point: %r" % (text,))


def parse_points(text):
    pts = [parse_point(tok) for tok in str(text or "").split() if tok.strip()]
    if len(pts) < 2:
        common.error("usage", "expected 2+ 'x,y' points: %r" % (text,))
    return pts


def resolve_net(items, want):
    """--net NAME|CODE -> (netcode, netname)."""
    text = str(want).strip()
    codes = {n["name"]: n["code"] for n in items.get("nets") or []}
    if text in codes:
        return codes[text], text
    try:
        code = int(text)
    except ValueError:
        common.error("usage", "unknown net: %s" % want)
    for n in items.get("nets") or []:
        if n["code"] == code:
            return code, n["name"]
    return code, ""


def keepouts_from(items):
    """Keep-out zones as absolute obstacles: net-less outlines, no clearance."""
    out = []
    for z in items.get("zones") or []:
        if not z.get("keepout") or len(z.get("outline") or []) < 3:
            continue
        out.append({"uuid": z["uuid"], "name": z.get("name") or "",
                    "layers": z.get("layers"),
                    "flags": z.get("flags") or {},
                    "poly": [tuple(p[:2]) for p in z["outline"]]})
    return out


def keepout_hits(a, b, kind, layer, keepouts):
    """Keep-outs whose flags forbid `kind` ("track"|"via") on `layer`.

    Absolute: a keep-out blocks whether or not clearance would allow it, and
    nets do not matter. `a == b` models a via centre.
    ponytail: enforces the tracks/vias flags on new insertion only; pads,
    footprints and copperpour stay kicad-cli DRC's job (it reports
    items_not_allowed for them).
    """
    hits = []
    for ko in keepouts:
        if not layer_match(layer, ko["layers"]):
            continue
        key = "tracks" if kind == "track" else "vias"
        if not ko["flags"].get(key, False):
            continue
        poly = ko["poly"]
        n = len(poly)
        if _point_in_poly(a, poly) or _point_in_poly(b, poly):
            hits.append(ko)
            continue
        if any(segments_intersect(a, b, poly[i], poly[(i + 1) % n])
               for i in range(n)):
            hits.append(ko)
    return hits


def obstacles_from(items):
    obs = []
    for s in items.get("segments") or []:
        obs.append({"kind": "segment", "uuid": s["uuid"], "net": s.get("netcode"),
                    "layers": [s.get("layer")], "start": s["start"],
                    "end": s["end"], "width": s.get("width", 0.0)})
    for v in items.get("vias") or []:
        obs.append({"kind": "via", "uuid": v["uuid"], "net": v.get("netcode"),
                    "layers": None, "at": v["at"], "size": v.get("size", 0.0)})
    for p in items.get("pads") or []:
        obs.append({"kind": "pad", "uuid": p["uuid"], "net": p.get("netcode"),
                    "layers": p.get("layers"), "at": p["at"],
                    "size": p.get("size", [0.0, 0.0]), "rot": p.get("rot", 0.0),
                    "shape": p.get("shape", "rect")})
    return obs


def copper_net_at(items, point, layer, tol=1e-3):
    """Net names of the netted pads, track ends and vias at `point` on `layer`."""
    found = []

    def add(name):
        if name and name not in found:
            found.append(name)

    for p in items.get("pads") or []:
        if p.get("net") and layer_match(layer, p.get("layers")) and \
                shape_distance_to_segment(pad_shape(p), point, point) <= tol:
            add(p["net"])
    for v in items.get("vias") or []:
        if math.hypot(v["at"][0] - point[0], v["at"][1] - point[1]) <= tol:
            add(v.get("net"))
    for s in items.get("segments") or []:
        if s.get("layer") == layer and any(
                math.hypot(e[0] - point[0], e[1] - point[1]) <= tol
                for e in (s["start"], s["end"])):
            add(s.get("net"))
    return found


def infer_track_net(items, start, end, layer):
    """Net a netless track from `start` to `end` joins ('' when it touches none).

    Raises ValueError naming both nets when the two ends touch different nets.
    """
    first = copper_net_at(items, start, layer)
    second = copper_net_at(items, end, layer)
    nets = first + [n for n in second if n not in first]
    if len(nets) > 1 and not (set(first) & set(second)):
        raise ValueError("refused: the track connects two different nets, "
                         "%s (start) and %s (end)" % (first[0], second[0]))
    return nets[0] if nets else ""


def known_layers(items):
    out = {DEFAULT_LAYER, "B.Cu"} | set(items.get("copper") or [])
    for s in items.get("segments") or []:
        out.add(s.get("layer"))
    for v in items.get("vias") or []:
        out.update(v.get("layers") or [])
    return {x for x in out if x}


def refuse_collision(collisions):
    hits = ", ".join("%s %s (net %s, gap %.3f mm)"
                     % (c["kind"], c["uuid"][:8], c["net"], c["gap_mm"])
                     for c in collisions[:6])
    common.error("collision",
                 "refused: %d collision(s) with other-net copper: %s "
                 "(--force applies anyway)" % (len(collisions), hits),
                 exit_code=common.EXIT_VIOLATIONS)


# --------------------------------------------------------------------------- #



# --------------------------------------------------------------------------- #
# one-shot helpers (CLI / verify pipeline)
# --------------------------------------------------------------------------- #

def query_items(path):
    """Copper/pad geometry as JSON, straight from the file (read-only)."""
    return PcbModel.load(path).items()


def load_model(path, project=None, session=None):
    return PcbModel.load(path, project=project, session=session)

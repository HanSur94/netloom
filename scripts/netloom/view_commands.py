"""Edit commands for /api/v1/{sch,pcb}/commands (trust boundary + apply).

Commands arrive as JSON from the browser (or an agent), are validated here
field by field, and applied through the M2 edit models (sch_model /
pcb_model): they own the .bak, the undo ledger and the atomic write-back.
One request = one batch; the models are cached per file and dropped when
the file changed on disk behind their back.
"""

import base64
import binascii
import math
import os
import sys
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for p in (HERE, REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import board_rules  # noqa: E402
import board_sync  # noqa: E402
import edit_session
import mounting_holes  # noqa: E402
import pcb_model  # noqa: E402
import sch_model  # noqa: E402
import view_bulk  # noqa: E402
from netloomcore import footprints, geom, library  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402
from netloomcore.schematic import load as sch_load  # noqa: E402
from netloomcore.schematic.model import Field, SymbolInstance  # noqa: E402
from netloomcore.schematic.resolve import resolve_symbol  # noqa: E402

MAX_COMMANDS = 64
MAX_POINTS = 256
COORD_LIMIT = 10000.0          # mm

_MODELS = {}
_LOCK = threading.Lock()


class CommandError(ValueError):
    pass


# ---- validation ------------------------------------------------------------ #

def _num(v, lo=-COORD_LIMIT, hi=COORD_LIMIT, name="number"):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise CommandError("%s must be a finite number" % name)
    if not lo <= v <= hi:
        raise CommandError("%s out of range" % name)
    return float(v)


def _pt(v, name="point"):
    if not isinstance(v, (list, tuple)) or len(v) != 2:
        raise CommandError("%s must be [x, y]" % name)
    return [_num(v[0], name=name), _num(v[1], name=name)]


def _pts(v, lo=2):
    if not isinstance(v, list) or not lo <= len(v) <= MAX_POINTS:
        raise CommandError("points must be a list of %d..%d points" % (lo, MAX_POINTS))
    return [_pt(p) for p in v]


def _str(v, name, maxlen=200, allow_empty=False):
    if not isinstance(v, str) or len(v) > maxlen or (not v and not allow_empty):
        raise CommandError("%s must be a string" % name)
    if any(ord(c) < 32 for c in v):
        raise CommandError("%s has control characters" % name)
    return v


def _multiline(v, name="text", maxlen=10000):
    if not isinstance(v, str) or len(v) > maxlen:
        raise CommandError("%s must be a string of at most %d characters" % (name, maxlen))
    if any(ord(c) < 32 and c not in "\n\r\t" for c in v):
        raise CommandError("%s has control characters" % name)
    return v


BULK_IDS = 50000    # a whole board's routing in one step (design.clear-routing)


def _ids(v, cap=512):
    if not isinstance(v, list) or not 1 <= len(v) <= cap:
        raise CommandError("uuids must be a non-empty list")
    return [_str(u, "uuid", 64) for u in v]


def _xyz(v, name):
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        raise CommandError("%s must be [x, y, z]" % name)
    return [_num(c, name=name) for c in v]


def _comment_anchors(v):
    if not isinstance(v, list) or not 1 <= len(v) <= 512:
        raise CommandError("anchors must be a non-empty list")
    return [_str(u, "anchor", 64) for u in v]


def _angle(v):
    a = _num(v, -720, 720, "angle")
    if abs(a / 90.0 - round(a / 90.0)) > 1e-9:
        raise CommandError("angle must be a multiple of 90")
    return a


def _brief(entry):
    """Ledger entry -> what the client needs ({seq, op}) or None."""
    return {"seq": entry.get("seq"), "op": entry.get("op")} if entry else None


def _route_check(m, project, targets, force):
    """Refuse copper that violates the project's clearance rules.

    targets: [{"kind": "track"|"via", "net", "layer", "start", "end",
               "width"|"size"|"drill"}]. Clearance is KiCad's pair semantics:
    max of both nets' clearances. The board's own DRC (kicad-cli) stays the
    authority; this mirrors its clearance rule for the live edits.
    """
    if force:
        return
    rs = board_rules.rules_for(project)
    if rs.dropped:
        names = ", ".join(n for n, _r in rs.dropped[:3])
        raise CommandError(
            "project rules are partially unsupported (%d dropped, e.g. %s); "
            "refusing non-force edits because the check would not match "
            "kicad-cli DRC" % (len(rs.dropped), names[:120]))
    items = m.items()
    keepouts = pcb_model.keepouts_from(items)
    obstacles = pcb_model.obstacles_from(items)
    obstacles = [o for o in obstacles if o.get("uuid") not in
                 {t.get("uuid") for t in targets if t.get("uuid")}]
    codes = {n["name"]: n["code"] for n in items.get("nets") or []}
    names = {n["code"]: n["name"] for n in items.get("nets") or []}
    hits = []
    for t in targets:
        net = t.get("net") or ""
        netcode = codes.get(net, -1)
        if t["kind"] == "via":
            a = b = t["at"]
            w = t["size"]
            checks = list(items.get("copper") or ["F.Cu", "B.Cu"])   # a through via: all of them
            # drill hole: center distance must exceed drill/2 + pair clearance
            # ponytail: hole modeled as point-vs-center; real annular-ring
            # check if a board shows hole-to-hole DRC misses.
            drill = t.get("drill") or 0.0
        else:
            a, b, w = t["start"], t["end"], t["width"]
            checks = [t["layer"]]
            drill = 0.0
        for layer in checks:
            for ko in pcb_model.keepout_hits(a, b, t["kind"], layer, keepouts):
                label = ko["name"] or ko["uuid"][:8]
                raise CommandError("refused: keep-out %s forbids %s"
                                   % (label, t["kind"]))
            for c in pcb_model.segment_collisions(a, b, w, layer, netcode,
                                                  obstacles, clearance=1e9):  # fetch all other-net obstacles; pair req below
                other = names.get(c["net"], "")
                req = board_rules.clearance_for(project, net, other, layer, "via"
                                                if t["kind"] == "via" else "track")
                gap = c["gap_mm"] - drill / 2.0 if drill else c["gap_mm"]
                if gap < req:
                    hits.append("%s %s %s gap %.3f (needs %.3f)" %
                                (t["kind"], layer, str(c["uuid"])[:8], gap, req))
        if drill:  # hole vs obstacle centers on both copper layers
            for o in obstacles:
                if o.get("net") == netcode or o["kind"] not in ("via", "pad"):
                    continue
                d = math.hypot(o["at"][0] - a[0], o["at"][1] - a[1])
                other = names.get(o["net"], "")
                req = board_rules.clearance_for(project, net, other, None, "via")
                if d < drill / 2.0 + req:
                    hits.append("via hole %s gap %.3f (needs %.3f)" %
                                (str(o["uuid"])[:8], d - drill / 2.0, req))
    if hits:
        raise CommandError("refused %d clearance violation(s): %s (force=true overrides)"
                           % (len(hits), "; ".join(hits))[:260])


# ---- models ---------------------------------------------------------------- #

def _model(kind, path, project, actor=None):
    key = os.path.realpath(path)
    with open(key, encoding="utf-8") as fh:
        text = fh.read()
    hit = _MODELS.get(key)
    if hit is not None and hit._saved_text == text:
        if actor:
            hit.session = actor  # ponytail: cached model, same file, new actor
        hit.history_author = _history_author(actor)
        return hit
    cls = pcb_model.PcbModel if kind == "pcb" else sch_model.SchModel
    model = cls.load(key, project=project, session=actor or None)
    model.history_author = _history_author(actor)
    _MODELS[key] = model
    return model


HUMAN_ACTORS = ("you",)                # what the web client calls its own edits


def _history_author(actor):
    """Who a batch is by, for the file history: the web client names itself
    "you"; any other actor is an agent posting through the API."""
    return "agent" if actor and actor not in HUMAN_ACTORS else "user"


def apply(kind, path, project, commands, actor=None):
    """Validate and apply one batch; returns per-command results.

    `actor` is the acting agent id — it becomes the ledger session, so API
    edits are attributed (a human edit through the UI leaves actor unset)."""
    if not isinstance(commands, list) or not 1 <= len(commands) <= MAX_COMMANDS:
        raise CommandError("commands must be a list of 1..%d commands" % MAX_COMMANDS)
    with _LOCK:
        model = _model(kind, path, project, actor)
        run = _apply_pcb if kind == "pcb" else _apply_sch
        for cmd in commands:
            if not isinstance(cmd, dict) or not isinstance(cmd.get("op"), str):
                raise CommandError("each command needs an op")
        # All-or-nothing (merge 2): dry-run the whole batch on a throwaway
        # model first; any failure refuses the entire batch before the live
        # model is touched (a late refusal must never leave a partial route).
        # Only multi-command batches need it — a single command is atomic.
        # The dry model loads the REAL file and project (commands like
        # update-from-schematic read sibling project files) with persistence
        # off; undo/redo are skipped in the dry run because they flip the
        # SHARED ledger (they cannot leave partial copper, so the batch
        # guarantee does not apply to them).
        # ponytail: a fresh dry load per multi-command batch costs a parse
        # (sch: symbol-library resolution); cache it if batches ever dominate.
        if len(commands) > 1:
            dry_cls = pcb_model.PcbModel if kind == "pcb" else sch_model.SchModel
            dry = dry_cls.load(os.path.realpath(path), project=project)
            with dry.dry():
                for cmd in commands:
                    if cmd.get("op") in ("undo", "redo"):
                        continue
                    try:
                        run(dry, cmd, project)
                    except view_bulk.BulkError as exc:
                        raise CommandError(str(exc)[:200])
                    except (KeyError, IndexError, TypeError) as exc:
                        raise CommandError("bad %s command: %s"
                                           % (cmd.get("op"), exc))
                    except ValueError as exc:
                        raise CommandError(str(exc)[:200])
        results = []
        for cmd in commands:
            try:
                results.append(run(model, cmd, project))
            except view_bulk.BulkError as exc:
                raise CommandError(str(exc)[:200])
            except (KeyError, IndexError, TypeError) as exc:
                raise CommandError("bad %s command: %s" % (cmd.get("op"), exc))
            except ValueError as exc:
                raise CommandError(str(exc)[:200])
        # one batch from the editor is one step for undo: the legs of a route with
        # its via, every footprint of a multi-flip
        if len(commands) > 1 and _history_author(actor) == "user":
            edit_session.tag_group(project, [r.get("seq") for r in results if isinstance(r, dict)])
        return results



def preview_move(path, project, uuids, dx, dy):
    """The wires and junctions a schematic move would leave — the same
    sch_move, run on a throwaway model with persistence off — so the drag
    preview shows exactly what dropping will write."""
    uuids = _ids(uuids)
    dx, dy = _num(dx, name="dx"), _num(dy, name="dy")
    with _LOCK:
        m = sch_model.SchModel.load(os.path.realpath(path), project=project)
    with m.dry():
        try:
            view_bulk.sch_move(m, uuids, dx, dy)
        except view_bulk.BulkError as exc:
            raise CommandError(str(exc)[:200])
    wires = [{"uuid": ks.value(w, "uuid"), "pts": [list(p) for p in view_bulk._wire_points(w)]}
             for w in ks.children(m.tree, "wire")]
    junctions = [[float(v) for v in ks.values(j, "at")[:2]] for j in ks.children(m.tree, "junction")]
    return {"wires": wires, "junctions": junctions}


def preview_auto_connect(path, project, uuids):
    """The pin pairs auto-connect would join for the selected parts (read-only)."""
    import sch_autoconnect
    uuids = _ids(uuids)
    try:
        return sch_autoconnect.propose(os.path.realpath(path), uuids)
    except sch_autoconnect.AutoConnectError as exc:
        raise CommandError(str(exc)[:200])


def preview_cleanup(path, project):
    """What schematic cleanup could remove or join (read-only)."""
    import view_cleanup
    m = sch_model.SchModel.load(os.path.realpath(path), project=project)
    return view_cleanup.find(m)


def _cleanup(m, cmd):
    """Remove the ticked junk and join collinear wires as one undoable edit."""
    import view_cleanup
    merge = cmd.get("merge", True)
    if not isinstance(merge, bool):
        raise CommandError("merge must be true or false")
    try:
        ops, removed, merged = view_cleanup.ops(m, cmd.get("uuids", []), merge)
    except view_cleanup.CleanupError as exc:
        raise CommandError(str(exc))
    return {"seq": m.edit("cleanup", ops), "removed": removed, "merged": merged}


def _add_section(m, cmd):
    """A named box around the selected parts (uuids) or the listed refs."""
    name = _str(cmd.get("name"), "name", 80)
    refs = cmd.get("refs")
    if refs is None:
        wanted = set(_ids(cmd.get("uuids")))
        refs = [view_bulk._symbol_ref(n) for n in ks.children(m.tree, "symbol")
                if ks.value(n, "uuid") in wanted]
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        raise CommandError("refs must be a list of references")
    refs = list(dict.fromkeys(refs))
    if not refs:
        raise CommandError("select at least one part for the section")
    try:
        return {"seq": m.add_section(name, refs, title=cmd.get("title", "top-left"))}
    except ValueError as exc:
        raise CommandError(str(exc))


def _auto_connect(m, cmd):
    """Write the chosen auto-connect proposals as one undoable edit."""
    import sch_autoconnect
    uuids = _ids(cmd["uuids"])
    ids = cmd["ids"]
    if not isinstance(ids, list) or not 1 <= len(ids) <= 512:
        raise CommandError("ids must be a non-empty list of proposal ids")
    ids = [_str(i, "id", 64) for i in ids]
    try:
        found = sch_autoconnect.propose(m.path, uuids)
    except sch_autoconnect.AutoConnectError as exc:
        raise CommandError(str(exc)[:200])
    by_id = {p["id"]: p for p in found["proposals"]}
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise CommandError("not a current auto-connect proposal for these parts: %s" % ", ".join(unknown[:3]))
    chosen = [by_id[i] for i in dict.fromkeys(ids)]
    return {"seq": m.edit("auto-connect", sch_autoconnect.edit_ops(m, chosen)), "applied": len(chosen)}


# ---- board ----------------------------------------------------------------- #

def _unlocked(m, uuids, cmd):
    nodes = []
    for u in uuids:
        node = m.find(u)
        if node is None:
            raise CommandError("no item %s on this board" % u)
        nodes.append(node)
    view_bulk.check_unlocked(nodes, bool(cmd.get("force")))
    return uuids


def _footprint(m, cmd):
    u = _str(cmd["uuid"], "uuid", 64)
    node = m.find(u)
    if node is None or node.head != "footprint":
        raise CommandError("not a footprint uuid: %s" % u)
    view_bulk.check_unlocked([node], bool(cmd.get("force")))
    return u


def _source(project, cmd, ext):
    """Tree of the file a paste comes from (project-relative, same kind)."""
    import view_api_v1
    try:
        path = view_api_v1.resolve_rel(project, _str(cmd["from_file"], "from_file", 300), ext)
    except view_api_v1.ApiError as exc:
        raise CommandError(exc.reason)
    return path, view_bulk.read_tree(path)


def _seg_specs(m, points, width, layer, net):
    """Resolved add-segments specs (netcode + netname in the file's format)."""
    specs = []
    for a, b in zip(points, points[1:]):
        code, name = m._resolve_net(0, net if net else None)
        specs.append({"start": list(a), "end": list(b), "width": width,
                      "layer": layer, "netcode": code, "netname": name})
    return specs


def _add_track(m, cmd, project):
    points = _pts(cmd["points"])
    layer = _str(cmd.get("layer", "F.Cu"), "layer", 32)
    if not layer.endswith(".Cu"):
        raise CommandError("tracks go on copper layers")
    if layer not in m.copper():
        raise CommandError("the board has no copper layer %s (it has: %s): Board Setup "
                           "changes the layer count" % (layer, ", ".join(m.copper())))
    net = _str(cmd.get("net", ""), "net", 200, allow_empty=True)
    force = bool(cmd.get("force"))
    if not net:
        items = m.items()
        try:
            net = pcb_model.infer_track_net(items, points[0], points[-1], layer)
        except ValueError as exc:
            if not force:
                raise CommandError(str(exc))
            net = (pcb_model.copper_net_at(items, points[0], layer)
                   or pcb_model.copper_net_at(items, points[-1], layer))[0]
    default_width = board_rules.rules_for(project).for_net(
        net or "", layer, "track")["track_width"]
    width = _num(cmd.get("width", default_width), 0.05, 10, "width")
    shove = cmd.get("shove") or []
    # merge-2 contract: exactly one track entry, no vias
    if not isinstance(shove, list) or len(shove) > 1:
        raise CommandError("shove must be at most one entry")
    ops, moved = [], []
    if shove:
        entry = shove[0]
        if not isinstance(entry, dict):
            raise CommandError("shove entry needs uuid, dx, dy")
        uuid = _str(entry["uuid"], "uuid", 64)
        # magnitude clamp: a shove may nudge, never teleport
        dx = _num(entry.get("dx"), -25, 25, "dx")
        dy = _num(entry.get("dy"), -25, 25, "dy")
        ops, moved = _shove_segment(m, uuid, dx, dy)
        # moved-vs-new-route cross-check, regardless of force: a shove must
        # never push copper into the route being added (force governs the
        # route clearance check only)
        items = m.items()
        codes = {n["name"]: n["code"] for n in items.get("nets") or []}
        for t in moved:
            obs = [{"kind": "segment", "uuid": t["uuid"], "net": codes.get(t["net"], -1),
                    "layers": [t["layer"]], "start": t["start"], "end": t["end"],
                    "width": t["width"]}]
            for a, b in zip(points, points[1:]):
                req = board_rules.clearance_for(project, net or "", t["net"],
                                                layer, "track")
                if pcb_model.segment_collisions(a, b, width, layer,
                                                codes.get(net, -1), obs,
                                                clearance=req):
                    raise CommandError(
                        "shove would push %s into the new route" % uuid[:12])
    targets = [{"kind": "track", "net": net or None, "layer": layer,
                "start": list(a), "end": list(b), "width": width}
               for a, b in zip(points, points[1:])] + moved
    _route_check(m, project, targets, force)
    specs = _seg_specs(m, points, width, layer, net if net else None)
    ops.append({"kind": "add-segments", "segments": specs})
    entry = m.edit("route-track" if shove else "add-track", ops)
    out = {"seq": entry}
    if shove:
        out["shoved"] = [t["uuid"] for t in moved]
    return out


def _shove_segment(m, uuid, dx, dy):
    # Guarded neighbour-following move of one track (the merge-2 shove
    # primitive, modelled on _drag_track). Touching same-net segments'
    # shared corners follow so joints stay closed. The guards run
    # regardless of the caller's force flag: a pad/via-attached endpoint
    # refuses - a shove must never open a circuit (this also covers locked
    # footprints: their pads are attached by definition).
    # Returns (ops, moved).
    items = m.items()
    seg = next((s2 for s2 in items["segments"] if s2["uuid"] == uuid), None)
    if seg is None:
        raise CommandError("shove target not on this board: %s" % uuid[:12])

    def same(p, q):
        return abs(p[0] - q[0]) < 1e-3 and abs(p[1] - q[1]) < 1e-3

    if seg.get("locked"):
        raise CommandError("shove refused: %s is locked (unlock it first)"
                           % uuid[:12])
    for pad in items.get("pads") or []:
        if same(pad["at"], seg["start"]) or same(pad["at"], seg["end"]):
            raise CommandError("shove refused: %s is pad-attached "
                               "(would open a circuit)" % uuid[:12])
    for via in items["vias"]:
        if same(via["at"], seg["start"]) or same(via["at"], seg["end"]):
            raise CommandError("shove refused: %s is via-attached "
                               "(would open a circuit)" % uuid[:12])

    ops = [{"kind": "set-track-end", "uuid": uuid, "which": "start",
            "point": [seg["start"][0] + dx, seg["start"][1] + dy]},
           {"kind": "set-track-end", "uuid": uuid, "which": "end",
            "point": [seg["end"][0] + dx, seg["end"][1] + dy]}]
    moved = [{"kind": "track", "uuid": uuid, "net": seg["net"],
              "layer": seg["layer"], "width": seg["width"],
              "start": [seg["start"][0] + dx, seg["start"][1] + dy],
              "end": [seg["end"][0] + dx, seg["end"][1] + dy]}]
    for other in items["segments"]:
        if other["uuid"] == uuid:
            continue
        ns = [pp for pp in ("start", "end") if same(other[pp], seg["start"])
              or same(other[pp], seg["end"])]
        if not ns:
            continue
        for which in ns:
            pt = other[which]
            ops.append({"kind": "set-track-end", "uuid": other["uuid"],
                        "which": which, "point": [pt[0] + dx, pt[1] + dy]})
        start = [other["start"][0] + (dx if same(other["start"], seg["start"])
                                      or same(other["start"], seg["end"]) else 0),
                 other["start"][1] + (dy if same(other["start"], seg["start"])
                                      or same(other["start"], seg["end"]) else 0)]
        end = [other["end"][0] + (dx if same(other["end"], seg["start"])
                                  or same(other["end"], seg["end"]) else 0),
               other["end"][1] + (dy if same(other["end"], seg["start"])
                                  or same(other["end"], seg["end"]) else 0)]
        moved.append({"kind": "track", "uuid": other["uuid"], "net": other["net"],
                      "layer": other["layer"], "width": other["width"],
                      "start": start, "end": end})
    return ops, moved


def _drag_track(m, cmd, project):
    """D-drag: move a track keeping its neighbours attached (45-degree
    posture); axis-aligned segments move only along their perpendicular."""
    uuid = _str(cmd["uuid"], "uuid", 64)
    dx, dy = _num(cmd.get("dx"), name="dx"), _num(cmd.get("dy"), name="dy")
    force = bool(cmd.get("force"))
    items = m.items()
    seg = next((s for s in items["segments"] if s["uuid"] == uuid), None)
    if seg is None:
        raise CommandError("not a track on this board: %s" % uuid[:12])
    (ax, ay), (bx, by) = seg["start"], seg["end"]
    if abs(by - ay) <= 1e-6:
        ddx, ddy = 0.0, dy
    elif abs(bx - ax) <= 1e-6:
        ddx, ddy = dx, 0.0
    else:
        # diagonal: slide perpendicular to the segment (pcbnew posture),
        # never free-translate — the 45-degree angle at both ends survives.
        ux = (bx - ax) / math.hypot(bx - ax, by - ay)
        uy = (by - ay) / math.hypot(bx - ax, by - ay)
        along = dx * ux + dy * uy
        ddx, ddy = dx - along * ux, dy - along * uy

    def same(p, q):
        return abs(p[0] - q[0]) < 1e-3 and abs(p[1] - q[1]) < 1e-3

    ops = [{"kind": "set-track-end", "uuid": uuid, "which": "start",
            "point": [ax + ddx, ay + ddy]},
           {"kind": "set-track-end", "uuid": uuid, "which": "end",
            "point": [bx + ddx, by + ddy]}]
    moved = [{"kind": "track", "uuid": uuid, "net": seg["net"],
              "layer": seg["layer"], "width": seg["width"],
              "start": [ax + ddx, ay + ddy], "end": [bx + ddx, by + ddy]}]
    touched = [uuid]
    for other in items["segments"]:
        if other["uuid"] == uuid:
            continue
        ns = [p for p in ("start", "end") if same(other[p], seg["start"])
              or same(other[p], seg["end"])]
        if not ns:
            continue
        for which in ns:
            p = other[which]
            ops.append({"kind": "set-track-end", "uuid": other["uuid"],
                        "which": which, "point": [p[0] + ddx, p[1] + ddy]})
        start = [other["start"][0] + (ddx if same(other["start"], seg["start"])
                                      or same(other["start"], seg["end"]) else 0),
                 other["start"][1] + (ddy if same(other["start"], seg["start"])
                                      or same(other["start"], seg["end"]) else 0)]
        end = [other["end"][0] + (ddx if same(other["end"], seg["start"])
                                  or same(other["end"], seg["end"]) else 0),
               other["end"][1] + (ddy if same(other["end"], seg["start"])
                                  or same(other["end"], seg["end"]) else 0)]
        moved.append({"kind": "track", "uuid": other["uuid"], "net": other["net"],
                      "layer": other["layer"], "width": other["width"],
                      "start": start, "end": end})
        touched.append(other["uuid"])
    for via in items["vias"]:
        if same(via["at"], seg["start"]) or same(via["at"], seg["end"]):
            ops.append({"kind": "translate", "uuids": [via["uuid"]],
                        "dx": ddx, "dy": ddy})
            moved.append({"kind": "via", "uuid": via["uuid"], "net": via["net"],
                          "at": [via["at"][0] + ddx, via["at"][1] + ddy],
                          "size": via["size"]})
            touched.append(via["uuid"])
    _route_check(m, project, moved, force)
    entry = m.edit("drag-track", ops)
    return {"seq": entry, "moved": touched}


def _apply_pcb(m, cmd, project):
    op = cmd["op"]
    if op == "move-footprint":
        at = _pt(cmd["at"], "at")
        return {"seq": m.move_footprint(_footprint(m, cmd), at)}
    if op == "rotate-footprint":
        angle = _angle(cmd["angle"])
        return {"seq": m.rotate_footprint(_footprint(m, cmd), angle)}
    if op == "flip-footprint":
        return {"seq": m.flip_footprint(_footprint(m, cmd))}
    if op == "move-items":
        uuids = _unlocked(m, _ids(cmd["uuids"]), cmd)
        dx, dy = _num(cmd["dx"], name="dx"), _num(cmd["dy"], name="dy")
        return {"seq": m.edit("move-items", [{"kind": "translate", "uuids": uuids,
                                               "dx": dx, "dy": dy}])}
    if op == "rotate-items":
        return {"seq": view_bulk.pcb_rotate(m, _ids(cmd["uuids"]), _pt(cmd["center"], "center"),
                                            _angle(cmd["angle"]), bool(cmd.get("force")))}
    if op in ("duplicate", "paste"):
        dx, dy = _num(cmd["dx"], name="dx"), _num(cmd["dy"], name="dy")
        tree = None
        if op == "paste":
            path, tree = _source(project, cmd, ".kicad_pcb")
            if view_bulk.same_file(path, m.path):
                tree = None
        seq, new = view_bulk.pcb_duplicate(m, _ids(cmd["uuids"]), dx, dy, tree)
        return {"seq": seq, "uuids": new}
    if op == "set-footprint-props":
        at = _pt(cmd["at"], "at") if cmd.get("at") is not None else None
        rot = _num(cmd["rot"], -360, 360, "rot") if cmd.get("rot") is not None else None
        locked = cmd.get("locked")
        if locked is not None and not isinstance(locked, bool):
            raise CommandError("locked must be true or false")
        ref = _str(cmd["reference"], "reference", 32) if cmd.get("reference") is not None else None
        val = _str(cmd["value"], "value", 200, True) if cmd.get("value") is not None else None
        return {"seq": view_bulk.pcb_set_props(m, _str(cmd["uuid"], "uuid", 64), at, rot, locked, ref, val)}
    if op == "set-footprint-model":
        extra = set(cmd) - {"op", "uuid", "offset", "rotate", "scale"}
        if extra:
            raise CommandError("unknown argument: %s" % ", ".join(sorted(extra)))
        given = {k: _xyz(cmd[k], k) for k in ("offset", "rotate", "scale") if k in cmd}
        if not given:
            raise CommandError("give at least one of offset, rotate, scale")
        if "scale" in given and 0 in given["scale"]:
            raise CommandError("scale must not contain 0")
        return {"seq": view_bulk.pcb_set_model(m, _str(cmd["uuid"], "uuid", 64), given)}
    if op == "add-track":
        return _add_track(m, cmd, project)
    if op == "add-via":
        at = _pt(cmd["at"], "at")
        net = _str(cmd.get("net", ""), "net", 200, allow_empty=True)
        via_vals = board_rules.rules_for(project).for_net(net or "", None, "via")
        size = _num(cmd.get("size", via_vals["via_diameter"]), 0.1, 10, "size")
        drill = _num(cmd.get("drill", via_vals["via_drill"]), 0.05, size, "drill")
        force = bool(cmd.get("force"))
        _route_check(m, project, [{"kind": "via", "at": at, "size": size,
                                   "drill": drill, "net": net or None}], force)
        return {"seq": m.add_via(at, size=size, drill=drill,
                                 netname=net if net else None)}
    if op == "add-zone":
        pts = _pts(cmd["points"], 3)
        raw = cmd.get("layers") or ["F.Cu"]
        copper = m.copper()
        if not isinstance(raw, list) or not 1 <= len(raw) <= len(copper):
            raise CommandError("layers must be 1 to %d copper layer names" % len(copper))
        layers = [_str(l, "layer", 24) for l in raw]
        unknown = [l for l in layers if l not in copper]
        if unknown:
            raise CommandError("the board has no copper layer %s (it has: %s)"
                               % (", ".join(unknown), ", ".join(copper)))
        layers = [l for l in copper if l in layers]      # front to back, once each
        name = _str(cmd.get("name", ""), "name", 64, allow_empty=True)
        ko = cmd.get("keepout")
        if ko is not None:
            if not isinstance(ko, dict):
                raise CommandError("keepout must be an object of flags")
            flags = {k: bool(ko.get(k)) for k in
                     ("tracks", "vias", "pads", "copperpour", "footprints")}
            return {"seq": m.add_zone(pts, layers=layers, keepout=flags, name=name)}
        return {"seq": m.add_zone(pts, net=_str(cmd["net"], "net", 200),
                                  layers=layers, name=name,
                                  clearance=_num(cmd.get("clearance", 0.5), 0.1, 2, "clearance"),
                                  solid_pads=cmd.get("pads") == "solid")}
    if op == "set-zone-outline":
        return {"seq": m.set_zone_outline(_str(cmd["uuid"], "uuid", 64),
                                          _pts(cmd["points"], 3))}
    if op == "add-graphic":
        kind = _str(cmd["kind"], "kind", 8)
        if kind not in ("line", "rect", "circle", "arc", "poly"):
            raise CommandError("kind must be line|rect|circle|arc|poly")
        layer = _str(cmd.get("layer", "F.SilkS"), "layer", 24)
        width = _num(cmd.get("width", 0.1), 0.01, 5, "width")
        pts = _pts(cmd["points"], 2)
        return {"seq": m.add_graphic(kind, pts, layer=layer, width=width)}
    if op == "add-text":
        text = _str(cmd["text"], "text", 128)
        at = _pt(cmd["at"], "at")
        layer = _str(cmd.get("layer", "F.SilkS"), "layer", 24)
        size = _num(cmd.get("size", 1.27), 0.2, 20, "size")
        angle = _num(cmd.get("angle", 0), -360, 360, "angle")
        return {"seq": m.add_text(text, at, layer=layer, size=size, angle=angle)}
    if op == "drag-track":
        return _drag_track(m, cmd, project)
    if op == "delete":
        cap = BULK_IDS if cmd.get("bulk") is True else 512
        return {"seq": m.delete_items(_unlocked(m, _ids(cmd["uuids"], cap), cmd))}
    if op == "update-from-schematic":
        try:
            return board_sync.update(m, project, **_sync_opts(cmd))
        except board_sync.SyncError as exc:
            raise CommandError(str(exc)[:300])
    if op == "add-mounting-holes":
        return mounting_holes.place(m, project, cmd.get("size"), cmd.get("inset"))
    if op == "add-mounting-hole":
        return mounting_holes.place_one(m, project, cmd.get("size"), cmd.get("at"))
    if op == "set-aux-origin":
        if "at" not in cmd:
            raise CommandError("at must be [x, y] or null")
        at = _pt(cmd["at"], "at") if cmd["at"] is not None else None
        if at == [0.0, 0.0]:
            at = None                      # KiCad reads a missing entry as (0, 0)
        return {"seq": m.edit("set-aux-origin", [{"kind": "set-aux-origin", "at": at}])}
    if op == "undo":
        try:
            return {"undone": _brief(m.undo_step())}
        except edit_session.BarrierError as exc:
            raise CommandError(str(exc))
    if op == "redo":
        return {"redone": _brief(m.redo_step())}
    raise CommandError("unknown pcb op: %s" % op)


def _sync_opts(cmd):
    out = {}
    for key in ("delete_extra", "replace"):
        v = cmd.get(key, True)
        if not isinstance(v, bool):
            raise CommandError("%s must be true or false" % key)
        out[key] = v
    return out


def preview_sync(path, project, opts):
    """What Update PCB from Schematic would do to this board, without doing it."""
    opts = _sync_opts(opts if isinstance(opts, dict) else {})
    with _LOCK:
        m = pcb_model.PcbModel.load(os.path.realpath(path), project=project)
    try:
        netlist = board_sync.read_netlist(board_sync.schematic_for(m.path))
    except board_sync.SyncError as exc:
        raise CommandError(str(exc)[:300])
    _, changes, warnings = board_sync.plan(m, netlist, project, **opts)
    symbols = [{"ref": c["ref"], "value": c["value"], "footprint": c["footprint"],
                "file": c["props"].get("Sheetfile", ""), "uuids": c["stamps"],
                "filters": c["props"].get("ki_fp_filters", "").split(),
                "pins": len(netlist["pins"].get(c["lib"], {}))}
               for c in sorted(netlist["components"], key=lambda c: board_sync._natural(c["ref"]))]
    return {"changes": changes, "warnings": warnings, "symbols": symbols,
            "schematic": os.path.basename(board_sync.schematic_for(m.path))}


def _new_board(sch_path, project):
    target = board_sync.board_for(sch_path)
    if os.path.exists(target):
        raise CommandError("%s already exists: it is updated from the schematic, not created"
                           % os.path.basename(target))
    try:
        return target, board_sync.build_new_board(sch_path, project)
    except board_sync.SyncError as exc:
        raise CommandError(str(exc)[:300])


def _created(target, project, built):
    return {"target": os.path.relpath(target, os.path.realpath(project)).replace(os.sep, "/"),
            "schematic": os.path.basename(board_sync.schematic_for(target)),
            "changes": built["changes"], "warnings": built["warnings"],
            "nets": built["nets"], "skipped": built["skipped"]}


def preview_create(sch_path, project):
    """What creating the board of a schematic would write; nothing is written."""
    with _LOCK:
        target, built = _new_board(sch_path, project)
    return _created(target, project, built)


def create_board(sch_path, project, actor=None):
    """Write <stem>.kicad_pcb from the schematic as one undoable ledger entry."""
    with _LOCK:
        target, built = _new_board(sch_path, project)
        try:
            seq, warning = edit_session.create_file(project, target, built["text"], session=actor)
        except FileExistsError:
            raise CommandError("%s already exists" % os.path.basename(target))
    out = dict(_created(target, project, built), seq=seq)
    if warning:
        out["history_warning"] = warning
    return out


def footprint_preview(lib_id, project):
    """A library footprint as a board-document footprint at the origin
    (pads, graphics, courtyard) for the footprint browser."""
    from netloomcore.board import document as pcb_document, load as pcb_load
    try:
        footprints.split(lib_id)
    except ValueError as exc:
        raise CommandError(str(exc))
    node = footprints.load(lib_id, project)
    if node is None:
        raise CommandError("no footprint %s in the libraries" % lib_id)
    return footprint_preview_node(node, lib_id)


def footprint_preview_node(node, lib_id):
    """A parsed (footprint ...) node as a board-document footprint at the origin."""
    from netloomcore.board import document as pcb_document, load as pcb_load
    board = pcb_load.load_tree(ks.parse('(kicad_pcb (version 20260206) (generator "netloom") %s)' % ks.dumps(node)), "")
    fp = pcb_document.build(board)["footprints"][0]
    fp["descr"] = ks.unescape(ks.value(node, "descr") or "")
    fp["tags"] = ks.unescape(ks.value(node, "tags") or "")
    fp["lib_id"] = lib_id
    return fp


# ---- schematic ------------------------------------------------------------- #

def _apply_sch(m, cmd, project):
    op = cmd["op"]
    if op == "move-symbol":
        uuid = _str(cmd["uuid"], "uuid", 64)
        node = m.find(uuid)
        if node is None or node.head != "symbol":
            raise CommandError("not a symbol uuid: %s" % uuid)
        at = _pt(cmd["at"], "at")
        old = ks.values(node, "at")
        return {"seq": view_bulk.sch_move(m, [uuid], at[0] - float(old[0]), at[1] - float(old[1]))}
    if op == "rotate-symbol":
        return {"seq": m.rotate_symbol(_str(cmd["uuid"], "uuid", 64), _angle(cmd["angle"]))}
    if op == "delete":
        return {"seq": m.delete_items(_ids(cmd["uuids"]))}
    if op == "add-wire":
        pts = _pts(cmd["points"])
        # every leg of one drawn wire in one edit: one undo takes the whole wire back
        wires = [{"kind": "wire", "points": [[float(a[0]), float(a[1])], [float(b[0]), float(b[1])]]}
                 for a, b in zip(pts, pts[1:]) if a != b]
        if not wires:
            return {"seq": None}
        return {"seq": m.edit("draw-wire", [{"kind": "add-wires", "wires": wires}])}
    if op == "add-label":
        kind = cmd.get("kind", "local")
        if kind not in ("local", "global", "hier"):
            raise CommandError("label kind: local, global or hier")
        shape = cmd.get("shape")
        if kind == "local" and shape is not None:
            raise CommandError("local labels do not have a shape")
        if shape is not None and shape not in ("input", "output", "bidirectional", "tri_state", "passive"):
            raise CommandError("unknown label shape: %s" % shape)
        return {"seq": m.add_net_label(_str(cmd["text"], "text", 100), _pt(cmd["at"], "at"),
                                       rot=_angle(cmd.get("angle", 0)), kind=kind, shape=shape)}
    if op == "add-no-connect":
        return {"seq": m.add_no_connect(_pt(cmd["at"], "at"))}
    if op == "add-drawing":
        return {"seq": _add_drawing(m, cmd)}
    if op == "set-text":
        return {"seq": m.set_item_text(_str(cmd["uuid"], "uuid", 64), _multiline(cmd["text"]))}
    if op == "add-comment":
        seq, comment_id = m.add_comment(_comment_anchors(cmd.get("anchors")),
                                        _multiline(cmd.get("text")))
        return {"seq": seq, "id": comment_id}
    if op == "comment-reply":
        author = cmd.get("author", "user")
        if author not in ("user", "agent"):
            raise CommandError("author must be user or agent")
        return {"seq": m.reply_comment(_str(cmd["id"], "id", 64), _multiline(cmd["text"]),
                                       author=author)}
    if op in ("comment-resolve", "comment-reopen"):
        return {"seq": m.set_comment_resolved(_str(cmd["id"], "id", 64), op == "comment-resolve")}
    if op == "set-page":
        return {"seq": _set_page(m, cmd)}
    if op == "place-symbol":
        return _place_symbol(m, cmd, project)
    if op == "set-fields":
        if cmd.get("uuids") is not None:      # several symbols, ONE undo step (a BOM line)
            return {"seq": m.set_symbols_fields(_ids(cmd["uuids"]), _fields(cmd["fields"]))}
        return {"seq": m.set_symbol_fields(_str(cmd["uuid"], "uuid", 64), _fields(cmd["fields"]))}
    if op == "move-items":
        return {"seq": view_bulk.sch_move(m, _ids(cmd["uuids"]), _num(cmd["dx"], name="dx"), _num(cmd["dy"], name="dy"))}
    if op == "rotate-items":
        return {"seq": view_bulk.sch_rotate(m, _ids(cmd["uuids"]), _pt(cmd["center"], "center"), _angle(cmd["angle"]) % 360)}
    if op == "mirror-items":
        axis = cmd.get("axis")
        if axis not in ("x", "y"):
            raise CommandError("axis: x (upside down) or y (left-right)")
        return {"seq": view_bulk.sch_mirror(m, _ids(cmd["uuids"]), _pt(cmd["center"], "center"), axis)}
    if op in ("duplicate", "paste"):
        dx, dy = _num(cmd["dx"], name="dx"), _num(cmd["dy"], name="dy")
        tree = None
        if op == "paste":
            path, tree = _source(project, cmd, ".kicad_sch")
            if view_bulk.same_file(path, m.path):
                tree = None
        seq, new = view_bulk.sch_duplicate(m, _ids(cmd["uuids"]), dx, dy, tree)
        return {"seq": seq, "uuids": new}
    if op == "set-props":
        ref = _str(cmd["reference"], "reference", 32) if cmd.get("reference") is not None else None
        flags = cmd.get("flags")
        if flags is not None and not isinstance(flags, dict):
            raise CommandError("flags must be an object")
        return {"seq": view_bulk.sch_set_props(m, _str(cmd["uuid"], "uuid", 64), ref, flags)}
    if op == "annotate":
        reannotate = cmd.get("all", False)
        if not isinstance(reannotate, bool):
            raise CommandError("all must be true or false")
        seq, count = view_bulk.sch_annotate(m, reannotate)
        return {"seq": seq, "count": count}
    if op == "reset-fields":
        return _reset_fields(m, _str(cmd["uuid"], "uuid", 64))
    if op == "auto-connect":
        return _auto_connect(m, cmd)
    if op == "cleanup":
        return _cleanup(m, cmd)
    if op == "add-section":
        return _add_section(m, cmd)
    if op == "undo":
        try:
            return {"undone": _brief(m.undo_step())}
        except edit_session.BarrierError as exc:
            raise CommandError(str(exc))
    if op == "redo":
        return {"redone": _brief(m.redo_step())}
    raise CommandError("unknown sch op: %s" % op)


def _size(v, name="size", signed=False):
    out = _pt(v, name)
    if any((x == 0 if signed else x <= 0) for x in out):
        raise CommandError("%s components must be %s" % (name, "non-zero" if signed else "positive"))
    return out


def _add_drawing(m, cmd):
    kind = cmd.get("kind")
    if kind not in ("text", "text_box", "polyline", "rectangle", "circle", "arc", "bus", "bus_entry", "image"):
        raise CommandError("unknown drawing kind: %s" % kind)
    spec = {}
    if kind in ("text", "text_box", "bus_entry", "image"):
        spec["at"] = _pt(cmd["at"], "at") + ([_angle(cmd.get("angle", 0))] if kind in ("text", "text_box") else [])
    if kind in ("text", "text_box"):
        spec["text"] = _multiline(cmd["text"])
    if kind == "text_box":
        spec["size"] = _size(cmd["size"])
    if kind in ("polyline", "bus"):
        spec["points"] = _pts(cmd["points"])
    if kind == "rectangle":
        spec["start"], spec["end"] = _pt(cmd["start"], "start"), _pt(cmd["end"], "end")
    if kind == "circle":
        spec["center"] = _pt(cmd["center"], "center")
        spec["radius"] = _num(cmd["radius"], 0.001, 10000, "radius")
    if kind == "arc":
        for name in ("start", "mid", "end"):
            spec[name] = _pt(cmd[name], name)
        a, b, c = spec["start"], spec["mid"], spec["end"]
        if abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) < 1e-6:
            raise CommandError("arc points must not be collinear")
    if kind == "bus_entry":
        spec["size"] = _size(cmd["size"], signed=True)
    if kind == "image":
        data = _str(cmd["data"], "image data", 7_000_000)
        try:
            raw = base64.b64decode(data, validate=True)
        except binascii.Error as exc:
            raise CommandError("image data must be base64") from exc
        if len(raw) > 5 * 1024 * 1024 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise CommandError("image must be a PNG of at most 5 MiB")
        spec["data"] = data
        spec["scale"] = _num(cmd.get("scale", 1), 0.01, 100, "scale")
    return m.add_drawing(kind, spec)


def _set_page(m, cmd):
    if not isinstance(cmd.get("paper"), dict) and not isinstance(cmd.get("title"), dict):
        raise CommandError("set-page needs paper and/or title")
    paper = ks.child(m.tree, "paper")
    title = ks.child(m.tree, "title_block")
    if isinstance(cmd.get("paper"), dict):
        spec = cmd["paper"]
        size = _str(spec["size"], "paper size", 20)
        if size not in set(sch_load.PAPER_MM) | {"User"}:
            raise CommandError("unknown paper size: %s" % size)
        portrait = spec.get("portrait", False)
        if not isinstance(portrait, bool):
            raise CommandError("portrait must be true or false")
        kids = [ks.atom("paper"), ks.atom(size, quoted=True)]
        if size == "User":
            kids += [ks.atom(ks.fmt_num(_num(spec["width"], 1, 10000, "width"))),
                     ks.atom(ks.fmt_num(_num(spec["height"], 1, 10000, "height")))]
        if portrait:
            kids.append(ks.atom("portrait"))
        paper = ks.Node(kids)
    if isinstance(cmd.get("title"), dict):
        spec = cmd["title"]
        if len(spec) > 13 or any(k not in ("title", "date", "rev", "company") and
                                 not (k.startswith("comment") and k[7:].isdigit() and 1 <= int(k[7:]) <= 9)
                                 for k in spec):
            raise CommandError("unknown title-block field")
        title = view_bulk.clone(title) if title is not None else ks.Node([ks.atom("title_block")])
        for name, value in spec.items():
            value = _str(value, name, 500, allow_empty=True)
            if name.startswith("comment"):
                number = name[7:]
                child = next((c for c in ks.children(title, "comment") if len(c) > 1 and c[1].text == number), None)
                if child is None:
                    child = ks.Node([ks.atom("comment"), ks.atom(number), ks.atom("", quoted=True)])
                    title.append(child)
                child[2] = ks.atom(value, quoted=True)
            else:
                child = ks.child(title, name)
                if child is None:
                    child = ks.Node([ks.atom(name), ks.atom("", quoted=True)])
                    title.append(child)
                child[1] = ks.atom(value, quoted=True)
    return m.set_page(paper, title)


MANDATORY_FIELDS = ("Reference", "Value", "Footprint", "Datasheet")


def _fields(v):
    """{name: value | null}; the reference is not renamed here (it also lives
    in the instances block) and mandatory fields cannot be removed."""
    if not isinstance(v, dict) or not 1 <= len(v) <= 16:
        raise CommandError("fields must be an object of 1..16 entries")
    out = {}
    for name, value in v.items():
        name = _str(name, "field name", 64)
        if name == "Reference":
            raise CommandError("the reference cannot be changed with set-fields")
        if value is None and name in MANDATORY_FIELDS:
            raise CommandError("%s cannot be removed" % name)
        out[name] = None if value is None else _str(value, "field value", 500, allow_empty=True)
    return out


def _next_reference(m, prefix):
    used = set()
    for node in ks.children(m.tree, "symbol"):
        for prop in ks.children(node, "property"):
            if len(prop) > 2 and prop[1].text == "Reference":
                used.add(prop[2].text)
    n = 1
    while "%s%d" % (prefix, n) in used:
        n += 1
    return "%s%d" % (prefix, n)


def _lib_prop(node, name):
    for prop in ks.children(node, "property"):
        if len(prop) > 2 and prop[1].text == name:
            return prop
    return None


def _place_symbol(m, cmd, project):
    lib_id = _str(cmd["lib_id"], "lib_id", 200)
    at = _pt(cmd["at"], "at")
    rot = _angle(cmd.get("angle", 0)) % 360
    node = library.find_symbol(lib_id, project)
    if node is None:
        raise CommandError("symbol not found in libraries: %s" % lib_id)
    lib = sch_load.load_lib_symbol(node)
    ref_prop = _lib_prop(node, "Reference")
    prefix = (ref_prop[2].text if ref_prop is not None else "U").rstrip("?") or "U"
    reference = cmd.get("reference")
    if reference is not None:
        reference = _str(reference, "reference", 32)
        if not view_bulk.REF_RE.fullmatch(reference):
            raise CommandError("invalid reference: %s" % reference)
    else:
        reference = _next_reference(m, "#PWR0" if lib.power else prefix)
    existing = []
    for sym in ks.children(m.tree, "symbol"):
        if view_bulk._symbol_ref(sym) == reference:
            if (ks.value(sym, "lib_id") or ks.value(sym, "lib_name")) != lib_id:
                raise CommandError("%s is already used" % reference)
            existing.append(int(ks.value(sym, "unit", 1)))
    unit = cmd.get("unit")
    if unit is not None and (isinstance(unit, bool) or not isinstance(unit, int)):
        raise CommandError("unit must be an integer")
    if unit is None:
        unit = next((u for u in range(1, lib.unit_count + 1) if u not in existing), None)
        if unit is None:
            raise CommandError("all units of %s are already placed" % reference)
    if not 1 <= unit <= lib.unit_count:
        raise CommandError("unit must be 1..%d" % lib.unit_count)
    if unit in existing:
        raise CommandError("%s unit %d is already placed" % (reference, unit))
    value = cmd.get("value")
    if value is not None:
        value = _str(value, "value", 200)
    else:
        vp = _lib_prop(node, "Value")
        value = vp[2].text if vp is not None else lib_id.split(":")[-1]
    props = {"Reference": reference, "Value": value}
    fp = cmd.get("footprint")
    fpp = _lib_prop(node, "Footprint")
    props["Footprint"] = _str(fp, "footprint", 200, True) if fp is not None else (
        fpp[2].text if fpp is not None else "")
    # simulation model fields travel with the instance (the netlister reads
    # the instance, not lib_symbols)
    for prop in ks.children(node, "property"):
        if len(prop) > 2 and prop[1].text.startswith("Sim."):
            props[prop[1].text] = prop[2].text
    extra = cmd.get("properties") or {}
    if not isinstance(extra, dict) or len(extra) > 16:
        raise CommandError("properties must be an object")
    for k, v in extra.items():
        props[_str(k, "property name", 64)] = _str(v, "property value", 300, True)
    fields = {name: {"at": pos, "hide": hide, "justify": just}
              for name, (pos, hide, just) in _library_fields(lib, at, rot, None).items()}
    seq = m.place_symbol(lib_id, at, rot=rot, reference=reference, value=value,
                         properties=props, lib_symbol=node, fields=fields, unit=unit)
    placed = set(existing) | {unit}
    next_unit = next((u for u in range(1, lib.unit_count + 1) if u not in placed), None)
    out = {"seq": seq, "reference": reference, "unit": unit, "next_unit": next_unit}
    if next_unit is not None:
        out["preview"] = symbol_preview(lib_id, project, next_unit)
    return out


def _library_fields(lib, at, rot, mirror):
    """Reference / Value where the library puts them for a symbol at `at`,
    turned (and mirrored) with it: {name: ([x, y, angle], hidden, justify)}."""
    mat = geom.symbol_matrix(rot, mirror)
    out = {}
    for name in ("Reference", "Value"):
        lp = next((f for f in lib.fields if f.name == name), None)
        if lp is None:
            continue
        off = geom.apply(mat, geom.lib_to_local(lp.at))
        out[name] = ([round(at[0] + off[0], 4), round(at[1] + off[1], 4), lp.angle],
                     lp.hidden or (lib.power and name == "Reference"),
                     [lp.effects.justify_h] if lp.effects.justify_h != "center" else [])
    return out


def _reset_fields(m, uuid):
    """Put a symbol's Reference / Value back where its library places them
    (repairs texts left behind by moves that did not carry them along)."""
    node = m.find(uuid)
    if node is None or node.head != "symbol":
        raise CommandError("not a symbol: %s" % uuid)
    libs = sch_load.load_tree(m.tree).lib_symbols
    lib = libs.get(ks.value(node, "lib_name") or "") or libs.get(ks.value(node, "lib_id") or "")
    if lib is None:
        raise CommandError("symbol has no library entry in this schematic")
    vals = ks.values(node, "at")
    mirror = (ks.values(node, "mirror") or [None])[0]
    pos = _library_fields(lib, [float(vals[0]), float(vals[1])],
                          float(vals[2]) if len(vals) > 2 else 0.0, mirror)
    have = {p[1].text for p in ks.children(node, "property") if len(p) > 2}
    return {"seq": m.set_field_positions(uuid, {k: v[0] for k, v in pos.items() if k in have})}


def symbol_preview(lib_id, project, unit=1):
    """Resolved geometry of a library symbol placed at the origin (ghost)."""
    node = library.find_symbol(lib_id, project)
    if node is None:
        raise CommandError("symbol not found in libraries: %s" % lib_id)
    return symbol_preview_node(node, lib_id, unit)


def symbol_preview_node(node, lib_id, unit=1):
    """Resolved geometry of a parsed library (symbol ...) node at the origin."""
    lib = sch_load.load_lib_symbol(node)
    if isinstance(unit, bool) or not isinstance(unit, int) or not 1 <= unit <= lib.unit_count:
        raise CommandError("unit must be 1..%d" % lib.unit_count)
    ref = next((f for f in lib.fields if f.name == "Reference"), None)
    val = next((f for f in lib.fields if f.name == "Value"), None)
    # reference / value where the library puts them (preview + placement ghost)
    fields = [Field(name=f.name, text=(f.text.rstrip("?") + "?") if f.name == "Reference" else f.text,
                    at=geom.lib_to_local(f.at), angle=f.angle, effects=f.effects, hidden=f.hidden)
              for f in (ref, val) if f is not None]
    inst = SymbolInstance(uuid="preview", lib_id=lib_id, lib_name=None, at=(0.0, 0.0), rot=0,
                          mirror=None, unit=unit, style=1,
                          reference=(ref.text if ref else "U") + "?", fields=fields)
    out = resolve_symbol(inst, lib)
    out["value"] = val.text if val else ""
    out["units"] = lib.unit_count
    return out

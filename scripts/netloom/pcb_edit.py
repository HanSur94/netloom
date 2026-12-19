#!/usr/bin/env python3
"""pcb_edit - copper editing for the PCB pane edit mode (tracks and vias).

Every board write of the edit mode goes through this CLI. It is a thin wrapper
over pcb_model.py, the in-memory s-expression editing engine (no pcbnew or
KiCad python needed): the board is parsed, edited in memory and written back
atomically (temp file next to the target + os.replace). Before the first edit
of a session the untouched board is kept as <board>.bak (one .bak per session,
taken once, never rewritten mid-session).

Usage:
  pcb_edit.py BOARD.kicad_pcb COMMAND [options] [--json]

Commands:
  items           read-only: copper/pad geometry as JSON (edit overlay data)
  add-track       --points "x,y x,y [...]" --net NAME|CODE [--layer F.Cu]
                  [--width MM]           (one ledger entry for the whole polyline)
  add-via         --at x,y --net NAME|CODE [--size MM] [--drill MM]
                  [--layers F.Cu,B.Cu]
  move-track-end  --uuid U --which start|end --to x,y
  move-segment    --uuid U --dx MM --dy MM
  delete-items    --uuid U [--uuid U ...]
  undo            revert the newest edit on the session ledger
  redo            re-apply the newest undone edit
  cleanup-loops   delete same-net closed loops that carry no pad-to-pad path

Geometry rules (safe dragging):
  * add-track / move-track-end segments must sit on a multiple of 45 degrees;
    move-track-end constrains the free end to the nearest 0/45/90/135-degree
    direction from the fixed end. --grid MM snaps points to the grid first.
  * collision guard: a new segment/via may not touch another net's copper or
    pads (default clearance 0.0 mm). Collisions refuse the edit with
    exit 5 + error code "collision" unless --force is given; --dry-run reports
    the outcome (including collisions) without writing the board.

Undo/redo ledger:
  <project>/.netloom/workflow/edit-undo.jsonl - one entry per edit, holding the
  forward and inverse op lists and an undone flag, so undo/redo survives page
  reloads and separate CLI invocations.

Exit codes: 0 ok | 1 tool error | 2 usage/validation | 3 timeout
            | 4 KiCad python or pcbnew not available (legacy - the model
              engine needs neither; kept for CLI compatibility)
            | 5 refused (collision)
"""

import argparse
import os
import sys
import uuid as _uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import pcb_model
# the engine lives in pcb_model; the names below stay importable here because
# tests/test_pcb_edit.py and the UI assert against this module
from pcb_model import (  # noqa: E402,F401
    DEFAULT_LAYER, DEFAULT_VIA_DRILL, DEFAULT_VIA_SIZE, DEFAULT_WIDTH, EPS,
    SESSION_FILE, UNDO_FILE, backup_once, constrain_to_45, find_redundant_loops,
    inverse_of, is_45_90, layer_match, ledger_path, obstacle_gap,
    obstacles_from, pad_shape, parse_point, parse_points, push_entry,
    read_json, read_ledger, redo_target, refuse_collision, rename_uuids,
    reissue_map, resolve_net, rewrite_ops, seg_point_distance,
    seg_seg_distance, segment_collisions, segments_intersect, shape_distance_to_segment,
    snap_to_grid, undo_target, via_collisions, known_layers, workflow_dir,
    write_json, write_ledger)


# --------------------------------------------------------------------------- #
# board access (delegated to the pcb_model engine)
# --------------------------------------------------------------------------- #

def query_items(interp, pcb, timeout):
    """Copper/pad geometry as JSON (interp/timeout kept for CLI compatibility)."""
    return pcb_model.query_items(pcb)


def _apply_and_record(ctx, name, forward):
    model = pcb_model.PcbModel.load(ctx["pcb"], project=ctx["project"],
                                    session=ctx["session"])
    seq = model.edit(name, forward, save=False)
    ctx["backup"] = model.backup
    model.save(None if ctx["out"] == ctx["pcb"] else ctx["out"])
    return seq


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def add_geometry_args(sp):
    sp.add_argument("--grid", type=float, default=0.0,
                    help="snap points to this grid in mm (default: no snap)")
    sp.add_argument("--clearance", type=float, default=0.0,
                    help="minimum gap to other-net copper in mm (default %(default)s)")
    sp.add_argument("--force", action="store_true",
                    help="apply even when the collision guard refuses")
    sp.add_argument("--dry-run", action="store_true",
                    help="report what would happen without writing the board")


def cmd_items(a, ctx):
    items = query_items(ctx["interp"], ctx["pcb"], a.timeout)
    data = dict(items)
    data["status"] = "ok"
    data["board"] = ctx["pcb"]
    common.emit(data, a.json, "%d nets, %d tracks, %d vias, %d pads"
                % (len(items["nets"]), len(items["segments"]),
                   len(items["vias"]), len(items["pads"])))
    return common.EXIT_OK


def cmd_add_track(a, ctx):
    points = [snap_to_grid(p, a.grid) for p in parse_points(a.points)]
    for p1, p2 in zip(points, points[1:]):
        if not is_45_90(p1, p2):
            common.error("usage",
                         "segments must run at 0/45/90 degrees: %s -> %s"
                         % (p1, p2))
    items = query_items(ctx["interp"], ctx["pcb"], a.timeout)
    netcode, netname = resolve_net(items, a.net)
    if a.layer not in known_layers(items):
        common.error("usage", "unknown layer: %s" % a.layer)
    obs = obstacles_from(items)
    collisions = []
    for p1, p2 in zip(points, points[1:]):
        collisions += segment_collisions(p1, p2, a.width, a.layer, netcode,
                                         obs, a.clearance)
    segments = [{"start": list(p1), "end": list(p2), "width": a.width,
                 "layer": a.layer, "netcode": netcode}
                for p1, p2 in zip(points, points[1:])]
    forward = [{"kind": "add-segments", "segments": segments}]
    return _commit(a, ctx, "add-track", forward, collisions,
                   {"segments": segments, "net": netcode, "netname": netname})


def cmd_add_via(a, ctx):
    at = snap_to_grid(parse_point(a.at), a.grid)
    layers = [x.strip() for x in str(a.layers).split(",") if x.strip()]
    if len(layers) != 2:
        common.error("usage", "expected two layers: --layers F.Cu,B.Cu")
    items = query_items(ctx["interp"], ctx["pcb"], a.timeout)
    netcode, netname = resolve_net(items, a.net)
    for lay in layers:
        if lay not in known_layers(items):
            common.error("usage", "unknown layer: %s" % lay)
    collisions = via_collisions(at, a.size, netcode, obstacles_from(items),
                                a.clearance)
    via = {"at": list(at), "size": a.size, "drill": a.drill,
           "layers": layers, "netcode": netcode}
    forward = [{"kind": "add-vias", "vias": [via]}]
    return _commit(a, ctx, "add-via", forward, collisions,
                   {"via": via, "net": netcode, "netname": netname})


def cmd_move_track_end(a, ctx):
    items = query_items(ctx["interp"], ctx["pcb"], a.timeout)
    track = next((s for s in items["segments"] if s["uuid"] == a.uuid), None)
    if track is None:
        common.error("usage", "not a track segment uuid: %s" % a.uuid)
    which = a.which
    fixed = track["end"] if which == "start" else track["start"]
    target = snap_to_grid(parse_point(a.to), a.grid)
    new_pt = constrain_to_45(tuple(fixed), target)
    old = track["start"] if which == "start" else track["end"]
    p1, p2 = (new_pt, tuple(fixed)) if which == "start" else (tuple(fixed), new_pt)
    collisions = segment_collisions(p1, p2, track["width"], track["layer"],
                                    track["netcode"], obstacles_from(items),
                                    a.clearance)
    forward = [{"kind": "set-track-end", "uuid": a.uuid, "which": which,
                "point": [round(new_pt[0], 4), round(new_pt[1], 4)]}]
    return _commit(a, ctx, "move-track-end", forward, collisions,
                   {"uuid": a.uuid, "which": which, "old": old,
                    "new": [round(new_pt[0], 4), round(new_pt[1], 4)],
                    "net": track["netcode"]})


def cmd_move_segment(a, ctx):
    items = query_items(ctx["interp"], ctx["pcb"], a.timeout)
    track = next((s for s in items["segments"] if s["uuid"] == a.uuid), None)
    if track is None:
        common.error("usage", "not a track segment uuid: %s" % a.uuid)
    dx, dy = a.dx, a.dy
    p1 = (track["start"][0] + dx, track["start"][1] + dy)
    p2 = (track["end"][0] + dx, track["end"][1] + dy)
    collisions = segment_collisions(p1, p2, track["width"], track["layer"],
                                    track["netcode"], obstacles_from(items),
                                    a.clearance)
    forward = [{"kind": "translate", "uuids": [a.uuid], "dx": dx, "dy": dy}]
    return _commit(a, ctx, "move-segment", forward, collisions,
                   {"uuids": [a.uuid], "dx": dx, "dy": dy,
                    "net": track["netcode"]})


def cmd_delete_items(a, ctx):
    items = query_items(ctx["interp"], ctx["pcb"], a.timeout)
    uuids = list(dict.fromkeys(a.uuid))
    known = {t["uuid"] for t in items["segments"] + items["vias"]}
    missing = [u for u in uuids if u not in known]
    found = [u for u in uuids if u in known]
    if not found:
        common.error("usage", "no such track/via: %s" % " ".join(missing))
    forward = [{"kind": "delete", "uuids": found}]
    return _commit(a, ctx, "delete-items", forward, [],
                   {"deleted": found, "missing": missing})


def cmd_cleanup_loops(a, ctx):
    items = query_items(ctx["interp"], ctx["pcb"], a.timeout)
    obs_segments = items["segments"]
    by_net = {}
    for s in obs_segments:
        by_net.setdefault(s["netcode"], []).append(s)
    loops, uuids_by_net = [], []
    for netcode, segs in sorted(by_net.items()):
        pad_points = [tuple(p["at"]) for p in items["pads"]
                      if p["netcode"] == netcode]
        for group in find_redundant_loops(segs, pad_points):
            loops.append({"net": netcode,
                          "netname": next((s["net"] for s in segs
                                           if s["netcode"] == netcode), ""),
                          "uuids": group})
            uuids_by_net += group
    data = {"op": "cleanup-loops", "board": ctx["pcb"], "loops": loops,
            "count": len(uuids_by_net)}
    if not loops:
        data["status"] = "ok"
        data["deleted"] = []
        common.emit(data, a.json, "no redundant loops found")
        return common.EXIT_OK
    if a.dry_run:
        data["status"] = "dry-run"
        data["deleted"] = None
        common.emit(data, a.json,
                    "%d redundant loop(s), %d segment(s) would be deleted"
                    % (len(loops), len(uuids_by_net)))
        return common.EXIT_OK
    forward = [{"kind": "delete", "uuids": uuids_by_net}]
    seq = _apply_and_record(ctx, "cleanup-loops", forward)
    data["status"] = "ok"
    data["deleted"] = uuids_by_net
    data["undo_seq"] = seq
    common.emit(data, a.json,
                "deleted %d segment(s) in %d redundant loop(s)"
                % (len(uuids_by_net), len(loops)))
    return common.EXIT_OK


def cmd_undo(a, ctx):
    return _undo_redo(a, ctx, "undo", lambda model: model.undo(save=False))


def cmd_redo(a, ctx):
    return _undo_redo(a, ctx, "redo", lambda model: model.redo(save=False))


def _undo_redo(a, ctx, name, model_call):
    model = pcb_model.PcbModel.load(ctx["pcb"], project=ctx["project"],
                                    session=ctx["session"])
    entry = model_call(model)
    if entry is None:
        common.emit({"op": name, "board": ctx["pcb"], "status": "noop"}, a.json,
                    "%s: nothing to do" % name)
        return common.EXIT_OK
    model.save(None if ctx["out"] == ctx["pcb"] else ctx["out"])
    data = {"op": name, "board": ctx["pcb"], "status": "ok",
            "seq": entry["seq"], "edit": entry.get("op"),
            "ts": entry.get("ts")}
    common.emit(data, a.json, "%s of edit %d (%s)"
                % (name, entry["seq"], entry.get("op")))
    return common.EXIT_OK


def _commit(a, ctx, name, forward, collisions, extra):
    if collisions and not a.force:
        if a.dry_run:
            data = {"op": name, "board": ctx["pcb"], "status": "collision",
                    "collisions": collisions, "applied": False}
            data.update(extra)
            common.emit(data, a.json,
                        "would collide with %d other-net item(s) (%d hits)"
                        % (len({c["uuid"] for c in collisions}), len(collisions)))
            return common.EXIT_OK
        refuse_collision(collisions)
    if a.dry_run:
        data = {"op": name, "board": ctx["pcb"], "status": "dry-run",
                "collisions": [], "applied": False}
        data.update(extra)
        common.emit(data, a.json, "%s ok (dry run)" % name)
        return common.EXIT_OK
    seq = _apply_and_record(ctx, name, forward)
    data = {"op": name, "board": ctx["pcb"], "status": "ok",
            "collisions": collisions, "applied": True,
            "undo_seq": seq, "session": ctx["session"],
            "backup": ctx["backup"]}
    data.update(extra)
    common.emit(data, a.json, "%s ok (undo #%d)" % (name, seq))
    return common.EXIT_OK


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", help="path to .kicad_pcb")
    sub = ap.add_subparsers(dest="cmd", required=True)

    base = argparse.ArgumentParser(add_help=False)
    base.add_argument("--json", action="store_true",
                      help="print JSON report on stdout")
    base.add_argument("-o", "--output", dest="output",
                      help="output board (default: edit in place)")
    base.add_argument("--project", dest="project",
                      help="project dir for .netloom/workflow (default: board dir)")
    base.add_argument("--session", dest="session",
                      help="edit session id (one .bak per session; default: "
                      "continue the active one; otherwise a fresh id)")
    base.add_argument("--timeout", type=int, default=120)
    base.add_argument("--kicad-python", dest="kicad_python")

    guard = argparse.ArgumentParser(add_help=False)
    add_geometry_args(guard)

    p = sub.add_parser("items", parents=[base],
                       help="read-only copper/pad geometry as JSON")
    p.set_defaults(func=cmd_items)

    p = sub.add_parser("add-track", parents=[base, guard],
                       help="add a track polyline (45/90-degree segments)")
    p.add_argument("--points", required=True,
                   help="'x,y x,y [...]' polyline points in mm")
    p.add_argument("--net", required=True, help="net name or code")
    p.add_argument("--layer", default=DEFAULT_LAYER)
    p.add_argument("--width", type=float, default=DEFAULT_WIDTH)
    p.set_defaults(func=cmd_add_track)

    p = sub.add_parser("add-via", parents=[base, guard], help="add one via")
    p.add_argument("--at", required=True, help="'x,y' position in mm")
    p.add_argument("--net", required=True, help="net name or code")
    p.add_argument("--size", type=float, default=DEFAULT_VIA_SIZE)
    p.add_argument("--drill", type=float, default=DEFAULT_VIA_DRILL)
    p.add_argument("--layers", default="F.Cu,B.Cu")
    p.set_defaults(func=cmd_add_via)

    p = sub.add_parser("move-track-end", parents=[base, guard],
                       help="move one end of a track segment")
    p.add_argument("--uuid", required=True, help="track segment uuid")
    p.add_argument("--which", choices=("start", "end"), required=True)
    p.add_argument("--to", required=True, help="'x,y' target in mm")
    p.set_defaults(func=cmd_move_track_end)

    p = sub.add_parser("move-segment", parents=[base, guard],
                       help="translate a track segment")
    p.add_argument("--uuid", required=True, help="track segment uuid")
    p.add_argument("--dx", type=float, required=True)
    p.add_argument("--dy", type=float, required=True)
    p.set_defaults(func=cmd_move_segment)

    p = sub.add_parser("delete-items", parents=[base, guard],
                       help="delete tracks and vias")
    p.add_argument("--uuid", action="append", required=True,
                   help="item uuid (repeatable)")
    p.set_defaults(func=cmd_delete_items)

    p = sub.add_parser("undo", parents=[base], help="revert the newest edit")
    p.set_defaults(func=cmd_undo)

    p = sub.add_parser("redo", parents=[base], help="re-apply the newest undone edit")
    p.set_defaults(func=cmd_redo)

    p = sub.add_parser("cleanup-loops", parents=[base],
                       help="delete same-net loops carrying no pad-to-pad path")
    p.add_argument("--dry-run", action="store_true",
                   help="list the loops without deleting anything")
    p.set_defaults(func=cmd_cleanup_loops)

    a = ap.parse_args(argv)
    common.set_json(a.json)

    pcb = common.resolve_input(a.pcb, ".kicad_pcb")
    project = (os.path.realpath(os.path.expanduser(a.project))
               if a.project else os.path.dirname(pcb))
    out = os.path.realpath(os.path.expanduser(a.output)) if a.output else pcb
    # omitted --session CONTINUES the active session (so one .bak per real
    # session survives a page reload / bare CLI calls); a fresh id is only
    # generated when no session is active yet
    _st = read_json(os.path.join(workflow_dir(project), SESSION_FILE))
    session = (a.session or (_st or {}).get("session")
               or "s-" + _uuid.uuid4().hex[:8])
    ctx = {"pcb": pcb, "out": out, "project": project, "session": session,
           "interp": common.kicad_python(a.kicad_python),
           "timeout": a.timeout, "backup": None}
    return a.func(a, ctx)


if __name__ == "__main__":
    sys.exit(main())

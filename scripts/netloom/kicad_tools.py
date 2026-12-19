#!/usr/bin/env python3
"""kicad_tools - single CLI catalog of KiCad design-tool verbs for an AI agent.

Usage:
  kicad_tools.py --list                        full catalog (status + backing)
  kicad_tools.py VERB PROJECT_DIR [args...]    run one verb, one JSON object on stdout
  kicad_tools.py demo [PROJECT_DIR]            assert-based self-check (default: demos/live-demo)

PROJECT_DIR holds the design's .kicad_sch / .kicad_pcb. Verbs backed by sibling
scripts (kicad_drc.py, kicad_erc.py, kicad_bom.py, kicad_netlist.py,
kicad_render.py, kicad_autoroute.py) wrap them via subprocess and forward extra
args to them. Component/routing verbs act on the BOARD (.kicad_pcb) via pcbnew under
KiCad's bundled python (kicad_python.py's runner); mutating verbs write a
.bak-<verb> backup of the board first. Export artifacts land in
PROJECT_DIR/reports/ unless an explicit -o is forwarded.

Exit codes (repo convention, common.py): 0 ok | 1 tool error | 2 usage
| 3 timeout | 4 missing dependency | 5 rule violations / unconnected left.
Errors print {"error": {"code", "message"}} JSON on stderr.
"""

import glob
import json
import os
import re
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import shutil
import sys
import tempfile
import zipfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(os.path.dirname(SCRIPT_DIR))
sys.path.insert(0, SCRIPT_DIR)
import common  # noqa: E402  (repo convention: sibling import after sys.path)
import kicad_netlist  # noqa: E402  (reuse its format->extension map)

# ---------------------------------------------------------------------------
# catalog: (category, verb, status, backing)
# ---------------------------------------------------------------------------
CATALOG = [
    ("Component", "place_component", "available",
     "existing part moved/rotated to exact coords via pcbnew, .bak-place backup "
     "(new-part library placement still not backed)"),
    ("Component", "select_component", "unavailable",
     "GUI selection concept - no non-interactive equivalent"),
    ("Component", "move_component", "available",
     "board edit via pcbnew (SetPosition), .bak-move backup"),
    ("Component", "rotate_component", "available",
     "board edit via pcbnew (SetOrientation), .bak-rotate backup"),
    ("Component", "delete_component", "available",
     "board edit via pcbnew (Remove), .bak-delete backup"),
    ("Component", "edit_component_value", "available",
     "board edit via pcbnew (SetValue), .bak-set_value backup"),
    ("Component", "edit_reference", "available",
     "board edit via pcbnew (SetReference), .bak-set_ref backup"),
    ("Component", "get_component_info", "available",
     "board footprint record + pads via pcbnew"),
    ("Component", "list_components", "available",
     "board footprints via pcbnew (schematic parts: use get_netlist)"),
    ("Component", "align_to_grid", "available",
     "board positions snapped to grid via pcbnew, .bak-align backup"),
    ("Component", "cleanup_dangling", "available",
     "board zero-length tracks + dangling tracks/vias removed via pcbnew, "
     ".bak-cleanup backup"),
    ("Wiring", "draw_wire", "unavailable", "needs schematic s-expr editing"),
    ("Wiring", "connect_pins", "unavailable", "needs schematic s-expr editing"),
    ("Wiring", "add_net_label", "unavailable", "needs schematic s-expr editing"),
    ("Wiring", "add_power_symbol", "unavailable", "needs schematic s-expr editing"),
    ("Wiring", "add_ground_symbol", "unavailable", "needs schematic s-expr editing"),
    ("Wiring", "add_no_connect", "unavailable", "needs schematic s-expr editing"),
    ("Wiring", "delete_wire", "unavailable", "needs schematic s-expr editing"),
    ("Wiring", "route_auto", "available",
     "kicad_autoroute.py (Freerouting headless)"),
    ("Wiring", "add_track", "available",
     "board edit via pcbnew (PCB_TRACK segment on F.Cu, B.Cu or an inner layer), .bak-add_track backup"),
    ("Wiring", "add_via", "available",
     "board edit via pcbnew (PCB_VIA through via), .bak-add_via backup"),
    ("Wiring", "delete_track", "available",
     "board edit via pcbnew (Remove segments within 0.05mm of point), .bak-del_track backup"),
    ("Canvas", "hit_test", "available",
     "nearest pad/track around a point via pcbnew (click-to-inspect)"),
    ("Canvas", "board_bbox", "available",
     "board outline bbox + component positions via pcbnew (canvas scene description)"),
    ("Analysis", "run_drc", "available", "kicad_drc.py (kicad-cli pcb drc)"),
    ("Analysis", "run_erc", "available", "kicad_erc.py (kicad-cli sch erc)"),
    ("Analysis", "generate_bom", "available",
     "kicad_bom.py (kicad-cli sch export bom)"),
    ("Analysis", "analyze_topology", "unavailable",
     "needs netlist graph analysis - not backed"),
    ("Analysis", "check_grid_alignment", "available",
     "board positions checked against grid via pcbnew"),
    ("Analysis", "get_netlist", "available",
     "kicad_netlist.py (kicad-cli sch export netlist)"),
    ("Analysis", "generate_diff", "available",
     "git status/diff when in a work tree, .bak-* file summary otherwise"),
    ("Files", "create_schematic", "unavailable",
     "needs schematic s-expr authoring"),
    ("Files", "rename_schematic", "unavailable",
     "needs project/sheet reference updates - not backed"),
    ("Files", "import_kicad", "unavailable",
     "no source format defined for this verb"),
    ("Files", "export_kicad", "available",
     "zip bundle of the project's KiCad design files (stdlib zipfile)"),
    ("Files", "export_png", "available", "kicad_render.py (kicad-cli plot + rasterize)"),
    ("Files", "export_pdf", "available", "kicad_render.py (kicad-cli plot)"),
    ("Search", "search_lcsc", "unavailable", "needs network APIs"),
    ("Search", "search_datasheet", "unavailable", "needs network APIs"),
    ("Search", "view_datasheet", "unavailable", "needs network APIs"),
    ("Search", "get_component_pricing", "unavailable", "needs network APIs"),
    ("Annotation", "add_text_annotation", "unavailable",
     "needs schematic/board s-expr editing"),
    ("Annotation", "add_rectangle", "unavailable",
     "needs schematic/board s-expr editing"),
    ("Annotation", "add_line", "unavailable",
     "needs schematic/board s-expr editing"),
    ("Annotation", "add_circle", "unavailable",
     "needs schematic/board s-expr editing"),
    ("Annotation", "define_region", "unavailable",
     "no region concept defined in this catalog"),
    ("Annotation", "analyze_region", "unavailable",
     "no region concept defined in this catalog"),
]

# ---------------------------------------------------------------------------
# pcbnew dispatch (same runner as kicad_python.py/pcb_info.py: code under
# KiCad's bundled python, one JSON object on stdout)
# ---------------------------------------------------------------------------
PCBNEW = r'''
import json
import sys

import pcbnew

path, cmd_s = sys.argv[1], sys.argv[2]

try:
    cmd = json.loads(cmd_s)
    board = pcbnew.LoadBoard(path)
    mm = pcbnew.ToMM

    def record(fp):
        pos = fp.GetPosition()
        return {
            "ref": fp.GetReference(),
            "value": fp.GetValue(),
            "footprint": fp.GetFPIDAsString(),
            "x_mm": round(mm(pos.x), 4),
            "y_mm": round(mm(pos.y), 4),
            "rotation_deg": round(fp.GetOrientation().AsDegrees(), 3),
            "side": "bottom" if fp.IsFlipped() else "top",
            "layer": board.GetLayerName(fp.GetLayer()),
        }

    def find(ref):
        fp = board.FindFootprintByReference(ref)
        if fp is None:
            raise KeyError("no footprint with reference %r on the board" % ref)
        return fp

    def seg_dist(px, py, x1, y1, x2, y2):
        dx, dy = x2 - x1, y2 - y1
        if dx == 0 and dy == 0:
            return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
        t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
        return ((px - (x1 + t * dx)) ** 2 + (py - (y1 + t * dy)) ** 2) ** 0.5

    def save():
        board.BuildConnectivity()
        pcbnew.SaveBoard(path, board)

    op = cmd["op"]
    if op == "list":
        fps = sorted(board.GetFootprints(), key=lambda f: f.GetReference())
        out = {"components": [record(f) for f in fps], "count": len(fps)}
    elif op == "info":
        fp = find(cmd["ref"])
        out = record(fp)
        pads = []
        for pad in fp.Pads():
            p = pad.GetPosition()
            pads.append({"number": pad.GetNumber(), "net": pad.GetNetname(),
                         "x_mm": round(mm(p.x), 4), "y_mm": round(mm(p.y), 4)})
        out["pads"] = pads
    elif op == "move":
        fp = find(cmd["ref"])
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(cmd["x_mm"]),
                                       pcbnew.FromMM(cmd["y_mm"])))
        save()
        out = {"moved": record(fp)}
    elif op == "rotate":
        fp = find(cmd["ref"])
        fp.SetOrientation(pcbnew.EDA_ANGLE(
            fp.GetOrientation().AsDegrees() + cmd["delta_deg"], pcbnew.DEGREES_T))
        save()
        out = {"rotated": record(fp)}
    elif op == "place":
        fp = find(cmd["ref"])
        fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(cmd["x_mm"]),
                                       pcbnew.FromMM(cmd["y_mm"])))
        fp.SetOrientation(pcbnew.EDA_ANGLE(cmd["rot_deg"], pcbnew.DEGREES_T))
        save()
        out = {"placed": record(fp)}
    elif op == "set_value":
        fp = find(cmd["ref"])
        fp.SetValue(cmd["value"])
        save()
        out = {"updated": record(fp)}
    elif op == "set_ref":
        fp = find(cmd["ref"])
        fp.SetReference(cmd["new_ref"])
        save()
        out = {"updated": record(fp)}
    elif op == "delete":
        fp = find(cmd["ref"])
        (getattr(board, "Remove", None) or getattr(board, "Delete"))(fp)
        save()
        out = {"deleted": cmd["ref"]}
    elif op in ("align_grid", "check_grid"):
        g = cmd["grid_mm"]
        off, moved = [], []
        for fp in sorted(board.GetFootprints(), key=lambda f: f.GetReference()):
            pos = fp.GetPosition()
            x, y = mm(pos.x), mm(pos.y)
            nx, ny = round(x / g) * g, round(y / g) * g
            if abs(nx - x) > 1e-4 or abs(ny - y) > 1e-4:
                entry = {"ref": fp.GetReference(),
                         "from": [round(x, 4), round(y, 4)],
                         "to": [round(nx, 4), round(ny, 4)]}
                off.append(entry)
                if op == "align_grid":
                    fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(nx),
                                                   pcbnew.FromMM(ny)))
                    moved.append(entry)
        if op == "align_grid" and moved:
            save()
        out = {"grid_mm": g, "off_grid": off, "off_grid_count": len(off),
               "on_grid_count": len(list(board.GetFootprints())) - len(off)}
        if op == "align_grid":
            out["moved"] = moved
    elif op == "add_track":
        x1, y1 = cmd["from"]
        x2, y2 = cmd["to"]
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(x1), pcbnew.FromMM(y1)))
        t.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(x2), pcbnew.FromMM(y2)))
        t.SetWidth(pcbnew.FromMM(cmd["width_mm"]))
        lid = board.GetLayerID(cmd["layer"])
        if lid < 0 or not pcbnew.IsCopperLayer(lid) or not board.IsLayerEnabled(lid):
            raise KeyError("the board has no copper layer %r" % cmd["layer"])
        t.SetLayer(lid)
        board.Add(t)
        save()
        out = {"added": {"kind": "segment", "layer": cmd["layer"],
                         "width_mm": cmd["width_mm"], "start": [x1, y1],
                         "end": [x2, y2]}}
    elif op == "add_via":
        x, y = cmd["at"]
        v = pcbnew.PCB_VIA(board)
        v.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y)))
        v.SetWidth(pcbnew.FromMM(cmd["size_mm"]))
        v.SetDrill(pcbnew.FromMM(cmd["drill_mm"]))
        v.SetViaType(pcbnew.VIATYPE_THROUGH)
        v.SetLayerPair(pcbnew.F_Cu, pcbnew.B_Cu)
        board.Add(v)
        save()
        out = {"added": {"kind": "via", "x_mm": x, "y_mm": y,
                         "size_mm": cmd["size_mm"], "drill_mm": cmd["drill_mm"]}}
    elif op == "delete_track":
        x, y = cmd["x_mm"], cmd["y_mm"]
        victims = []
        for t in board.GetTracks():
            if isinstance(t, pcbnew.PCB_VIA):
                continue
            # ponytail: chord distance - arcs matched by their endpoints only
            s, e = t.GetStart(), t.GetEnd()
            if seg_dist(x, y, mm(s.x), mm(s.y), mm(e.x), mm(e.y)) <= cmd.get("tol_mm", 0.05):
                victims.append(t)
        for t in victims:
            board.Remove(t)
        if victims:
            save()
        out = {"deleted": len(victims), "near": [x, y],
               "tol_mm": cmd.get("tol_mm", 0.05)}
    elif op == "hit_test":
        x, y = cmd["x_mm"], cmd["y_mm"]
        pad_hit = None
        for fp in board.GetFootprints():
            for pad in fp.Pads():
                p = pad.GetPosition()
                d = ((mm(p.x) - x) ** 2 + (mm(p.y) - y) ** 2) ** 0.5
                if pad_hit is None or d < pad_hit["distance_mm"]:
                    pad_hit = {"ref": fp.GetReference(), "pad": pad.GetNumber(),
                               "net": pad.GetNetname(),
                               "x_mm": round(mm(p.x), 4), "y_mm": round(mm(p.y), 4),
                               "distance_mm": round(d, 4)}
        track_hit = None
        for t in board.GetTracks():
            if isinstance(t, pcbnew.PCB_VIA):
                p = t.GetPosition()
                cand = {"kind": "via", "x_mm": round(mm(p.x), 4),
                        "y_mm": round(mm(p.y), 4),
                        "size_mm": round(mm(t.GetWidth()), 4),
                        "drill_mm": round(mm(t.GetDrill()), 4),
                        "distance_mm": round(
                            ((mm(p.x) - x) ** 2 + (mm(p.y) - y) ** 2) ** 0.5, 4)}
            else:
                s, e = t.GetStart(), t.GetEnd()
                cand = {"kind": "segment", "layer": board.GetLayerName(t.GetLayer()),
                        "width_mm": round(mm(t.GetWidth()), 4),
                        "start": [round(mm(s.x), 4), round(mm(s.y), 4)],
                        "end": [round(mm(e.x), 4), round(mm(e.y), 4)],
                        "distance_mm": round(
                            seg_dist(x, y, mm(s.x), mm(s.y), mm(e.x), mm(e.y)), 4)}
            if track_hit is None or cand["distance_mm"] < track_hit["distance_mm"]:
                track_hit = cand
        hit = None
        if pad_hit and (track_hit is None or pad_hit["distance_mm"] <= track_hit["distance_mm"]):
            hit = "pad"
        elif track_hit:
            hit = "track"
        out = {"at": [x, y], "hit": hit, "pad": pad_hit, "track": track_hit}
    elif op == "bbox":
        bb = board.GetBoardEdgesBoundingBox()
        fps = sorted(board.GetFootprints(), key=lambda f: f.GetReference())
        out = {"bbox": {"x1_mm": round(mm(bb.GetX()), 4),
                        "y1_mm": round(mm(bb.GetY()), 4),
                        "x2_mm": round(mm(bb.GetX() + bb.GetWidth()), 4),
                        "y2_mm": round(mm(bb.GetY() + bb.GetHeight()), 4),
                        "width_mm": round(mm(bb.GetWidth()), 4),
                        "height_mm": round(mm(bb.GetHeight()), 4)},
               "components": [record(f) for f in fps], "count": len(fps)}
    elif op == "cleanup_dangling":
        # drop zero-length tracks and items with a free end (DRC track_dangling/
        # via_dangling). Same-net geometry hits count as connected, so this
        # under-removes rather than eating live routing.
        def touching(pt, layer, net, skip):
            # skip = the item under test; SWIG hands out fresh wrappers per
            # GetTracks() call so identity compare is out - match on KIID
            skip_id = str(skip.m_Uuid.AsString())
            def same(n):   # net 0 = no-net wildcard (KiCad adopts nets on touch)
                return net == 0 or n == 0 or n == net
            for f in board.GetFootprints():   # pads: never the item under test
                for pad in f.Pads():
                    if same(pad.GetNetCode()) \
                            and (layer is None or pad.IsOnLayer(layer)) \
                            and pad.HitTest(pt, 0):
                        return True
            for o in board.GetTracks():
                if str(o.m_Uuid.AsString()) != skip_id and same(o.GetNetCode()) \
                        and (layer is None or o.IsOnLayer(layer)) \
                        and o.HitTest(pt, 0):
                    return True
            for z in board.Zones():
                if same(z.GetNetCode()) \
                        and (layer is None or z.IsOnLayer(layer)) \
                        and z.HitTest(pt, 0):
                    return True
            return False
        removed, changed, keep = [], True, []
        while changed:  # cascade: dropping one segment can dangle its neighbour
            changed = False
            for o in list(board.GetTracks()):
                is_via = isinstance(o, pcbnew.PCB_VIA)
                ends = [o.GetStart()] if is_via else [o.GetStart(), o.GetEnd()]
                zero = (not is_via and ends[0].x == ends[1].x
                        and ends[0].y == ends[1].y)
                # ponytail: via probed at centre, layer-blind (under-removes
                # blind/buried vias); fine for 2-layer boards
                layer = None if is_via else o.GetLayer()
                if zero or any(not touching(p, layer, o.GetNetCode(), o)
                               for p in ends):
                    entry = {"kind": "via" if is_via else "track",
                             "net": o.GetNetname(),
                             "at": [round(mm(ends[0].x), 4),
                                    round(mm(ends[0].y), 4)]}
                    (getattr(board, "Remove", None) or board.Delete)(o)
                    keep.append(o)   # SWIG proxy death deletes the C++ item and
                    # corrupts the track list - hold every removed proxy alive
                    removed.append(entry)
                    changed = True
        if removed:
            save()
        out = {"removed": removed, "removed_count": len(removed)}
    else:
        raise KeyError("unknown op: %r" % op)
    print(json.dumps(out))
except Exception as exc:  # report as JSON, never a traceback on stdout
    print(json.dumps({"error": {"message": "%s: %s" % (type(exc).__name__, exc)}}))
    sys.exit(1)
'''


def pcb_cmd(board, cmd, timeout=60):
    """Run one pcbnew op via kicad_python.py's runner; return its JSON payload."""
    interp = common.kicad_python()
    proc = common.run_in(interp, PCBNEW, args=[board, json.dumps(cmd)], timeout=timeout)
    err = proc.stderr or ""
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict) or "error" in data:
        if "ModuleNotFoundError" in err or "ImportError" in err:
            common.error("tool_missing", "pcbnew not available under %s" % interp,
                         stderr_tail=common.tail(err))
        msg = (data or {}).get("error", {}).get("message", "pcbnew produced no JSON")
        common.error("tool_error", msg, stderr_tail=common.tail(err) or None)
    return data


def run_wrapped(script, args, keep=False, timeout=300):
    """Run a sibling CLI script with --json; return (payload, exit_code)."""
    env = dict(os.environ)
    if keep:
        env["NETLOOM_KEEP"] = "1"  # keep the tool's report file so report_path is real
    proc = common.run([sys.executable, os.path.join(SCRIPT_DIR, script), "--json"] + list(args),
                      timeout=timeout, env=env)
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = None
    if proc.returncode not in (0, 5) or not isinstance(data, dict):
        sys.stderr.write(proc.stderr or proc.stdout or "")
        sys.exit(proc.returncode or common.EXIT_TOOL_ERROR)
    return data, proc.returncode


# ---------------------------------------------------------------------------
# project resolution
# ---------------------------------------------------------------------------
def resolve_project(project_dir):
    d = os.path.realpath(os.path.expanduser(project_dir))
    if not os.path.isdir(d):
        common.error("usage", "not a project directory: %s" % project_dir)
    roots = common.netloom_roots()
    if not any(d == r or d.startswith(r + os.sep) for r in roots):
        common.error("usage", "project is outside NETLOOM_ROOTS (%s): %s"
                      % (":".join(roots), project_dir))
    return d


def find_design(project, suffix):
    hits = sorted(p for p in glob.glob(os.path.join(project, "*" + suffix))
                  if ".bak-" not in os.path.basename(p))
    if not hits:
        common.error("file_not_found", "no %s file in %s" % (suffix, project))
    if len(hits) > 1:
        common.error("usage", "multiple %s files in %s: %s"
                      % (suffix, project, ", ".join(os.path.basename(h) for h in hits)))
    return hits[0]


def find_optional(project, suffix):
    hits = sorted(p for p in glob.glob(os.path.join(project, "*" + suffix))
                  if ".bak-" not in os.path.basename(p))
    return hits[0] if len(hits) == 1 else None


def board_of(project):
    return find_design(project, ".kicad_pcb")


def sch_of(project):
    return find_design(project, ".kicad_sch")


def report_path(project, name):
    path = os.path.join(project, "reports", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def backup(board, tag):
    shutil.copy2(board, "%s.bak-%s" % (board, tag))


def need(args, n, usage):
    if len(args) < n:
        common.error("usage", "usage: kicad_tools.py %s" % usage)


def ffloat(text, what):
    try:
        return float(text)
    except ValueError:
        common.error("usage", "%s must be a number, got %r" % (what, text))


def fpos(text, what):
    v = ffloat(text, what)
    if v <= 0:
        common.error("usage", "%s must be > 0, got %r" % (what, text))
    return v


def has_out_flag(args):
    return any(a == "-o" or a == "--output" or a.startswith("--output=") for a in args)


# ---------------------------------------------------------------------------
# verb handlers -> (payload, exit_code)
# ---------------------------------------------------------------------------
def h_list_components(project, args):
    return pcb_cmd(board_of(project), {"op": "list"}), common.EXIT_OK


def h_get_component_info(project, args):
    need(args, 1, "get_component_info PROJECT_DIR REF")
    return pcb_cmd(board_of(project), {"op": "info", "ref": args[0]}), common.EXIT_OK


def h_move_component(project, args):
    need(args, 3, "move_component PROJECT_DIR REF X_MM Y_MM")
    b = board_of(project)
    backup(b, "move")
    return pcb_cmd(b, {"op": "move", "ref": args[0],
                       "x_mm": ffloat(args[1], "x"), "y_mm": ffloat(args[2], "y")}), common.EXIT_OK


def h_rotate_component(project, args):
    need(args, 2, "rotate_component PROJECT_DIR REF DELTA_DEG")
    b = board_of(project)
    backup(b, "rotate")
    return pcb_cmd(b, {"op": "rotate", "ref": args[0],
                       "delta_deg": ffloat(args[1], "delta")}), common.EXIT_OK


def h_edit_component_value(project, args):
    need(args, 2, "edit_component_value PROJECT_DIR REF VALUE")
    b = board_of(project)
    backup(b, "set_value")
    return pcb_cmd(b, {"op": "set_value", "ref": args[0], "value": args[1]}), common.EXIT_OK


def h_edit_reference(project, args):
    need(args, 2, "edit_reference PROJECT_DIR REF NEW_REF")
    b = board_of(project)
    backup(b, "set_ref")
    return pcb_cmd(b, {"op": "set_ref", "ref": args[0], "new_ref": args[1]}), common.EXIT_OK


def h_delete_component(project, args):
    need(args, 1, "delete_component PROJECT_DIR REF")
    b = board_of(project)
    backup(b, "delete")
    return pcb_cmd(b, {"op": "delete", "ref": args[0]}), common.EXIT_OK


def h_align_to_grid(project, args):
    grid = ffloat(args[0], "grid") if args else 1.27
    b = board_of(project)
    backup(b, "align")
    return pcb_cmd(b, {"op": "align_grid", "grid_mm": grid}), common.EXIT_OK


def h_cleanup_dangling(project, args):
    b = board_of(project)
    backup(b, "cleanup")
    return pcb_cmd(b, {"op": "cleanup_dangling"}), common.EXIT_OK

def h_check_grid_alignment(project, args):
    grid = ffloat(args[0], "grid") if args else 1.27
    return pcb_cmd(board_of(project), {"op": "check_grid", "grid_mm": grid}), common.EXIT_OK


def h_place_component(project, args):
    need(args, 4, "place_component PROJECT_DIR REF X Y ROT_DEG")
    ref = args[0]
    x, y, rot = ffloat(args[1], "x"), ffloat(args[2], "y"), ffloat(args[3], "rot")
    b = board_of(project)
    backup(b, "place")
    return pcb_cmd(b, {"op": "place", "ref": ref, "x_mm": x, "y_mm": y,
                       "rot_deg": rot}), common.EXIT_OK


def h_add_track(project, args):
    need(args, 6, "add_track PROJECT_DIR X1 Y1 X2 Y2 WIDTH_MM LAYER")
    layer = args[5]
    if not re.fullmatch(r"F\.Cu|B\.Cu|In\d{1,2}\.Cu", layer):
        common.error("usage", "layer must be F.Cu, B.Cu or an inner layer In1.Cu..In6.Cu, "
                              "got %r" % layer)
    start = [ffloat(args[0], "x1"), ffloat(args[1], "y1")]
    end = [ffloat(args[2], "x2"), ffloat(args[3], "y2")]
    width = fpos(args[4], "width")
    b = board_of(project)
    backup(b, "add_track")
    return pcb_cmd(b, {"op": "add_track", "from": start, "to": end,
                       "width_mm": width, "layer": layer}), common.EXIT_OK


def h_add_via(project, args):
    need(args, 4, "add_via PROJECT_DIR X Y SIZE_MM DRILL_MM")
    at = [ffloat(args[0], "x"), ffloat(args[1], "y")]
    size, drill = fpos(args[2], "size"), fpos(args[3], "drill")
    b = board_of(project)
    backup(b, "add_via")
    return pcb_cmd(b, {"op": "add_via", "at": at,
                       "size_mm": size, "drill_mm": drill}), common.EXIT_OK


def h_delete_track(project, args):
    need(args, 2, "delete_track PROJECT_DIR X Y")
    x, y = ffloat(args[0], "x"), ffloat(args[1], "y")
    b = board_of(project)
    backup(b, "del_track")
    return pcb_cmd(b, {"op": "delete_track", "x_mm": x, "y_mm": y}), common.EXIT_OK


def h_hit_test(project, args):
    need(args, 2, "hit_test PROJECT_DIR X Y")
    x, y = ffloat(args[0], "x"), ffloat(args[1], "y")
    return pcb_cmd(board_of(project),
                   {"op": "hit_test", "x_mm": x, "y_mm": y}), common.EXIT_OK


def h_board_bbox(project, args):
    return pcb_cmd(board_of(project), {"op": "bbox"}), common.EXIT_OK


def h_run_drc(project, args):
    return run_wrapped("kicad_drc.py", [board_of(project)] + list(args), keep=True)


def h_run_erc(project, args):
    return run_wrapped("kicad_erc.py", [sch_of(project)] + list(args), keep=True)


def h_generate_bom(project, args):
    args = list(args)
    if not has_out_flag(args):
        args += ["-o", report_path(project, "bom.csv")]
    return run_wrapped("kicad_bom.py", [sch_of(project)] + args)


def h_get_netlist(project, args):
    args = list(args)
    if not has_out_flag(args):
        fmt = "kicadsexpr"
        if "--format" in args:
            fmt = args[args.index("--format") + 1]
        args += ["-o", report_path(project, "netlist." + kicad_netlist.EXT[fmt])]
    return run_wrapped("kicad_netlist.py", [sch_of(project)] + args)


def h_route_auto(project, args):
    args = list(args)
    if not has_out_flag(args):
        args += ["-o", report_path(project, "routed.kicad_pcb")]
    return run_wrapped("kicad_autoroute.py", [board_of(project)] + args, timeout=700)


def _export_image(fmt):
    def handler(project, args):
        base = report_path(project, "export-" + fmt) if not args else \
            os.path.realpath(os.path.expanduser(args[0]))
        out = {}
        for kind, suffix in (("sch", ".kicad_sch"), ("pcb", ".kicad_pcb")):
            design = find_optional(project, suffix)
            if design is None:
                out[kind] = None
                continue
            sub = os.path.join(base, kind)
            out[kind] = run_wrapped("kicad_render.py",
                                    [design, "-o", sub, "--format", fmt])[0]
        return {"output_dir": base, "format": fmt, "sch": out["sch"],
                "pcb": out["pcb"]}, common.EXIT_OK
    return handler


def h_export_kicad(project, args):
    out = os.path.realpath(os.path.expanduser(args[0])) if args else \
        report_path(project, os.path.basename(project) + "-kicad.zip")
    suffixes = (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_prl",
                ".kicad_sym", ".kicad_mod", ".kicad_dru", ".kicad_wks")
    names = ("fp-lib-table", "sym-lib-table")
    files = []
    for dirpath, dirs, fnames in os.walk(project):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "reports"]
        for fn in sorted(fnames):
            if fn.startswith(".") or ".bak-" in fn or fn == os.path.basename(out):
                continue
            if fn.endswith(suffixes) or fn in names:
                files.append(os.path.join(dirpath, fn))
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(files):
            zf.write(f, os.path.relpath(f, project))
    return {"zip_path": out, "files": sorted(os.path.relpath(f, project) for f in files),
            "bytes": os.path.getsize(out)}, common.EXIT_OK


def h_generate_diff(project, args):
    git = shutil.which("git")
    if git:
        proc = common.run([git, "-C", project, "rev-parse", "--is-inside-work-tree"],
                          timeout=15)
        if proc.returncode == 0 and (proc.stdout or "").strip() == "true":
            status = common.run([git, "-C", project, "status", "--porcelain", "--", project],
                                timeout=30)
            stat = common.run([git, "-C", project, "diff", "--stat", "HEAD", "--", project],
                              timeout=60)
            return {"mode": "git",
                    "changed": (status.stdout or "").splitlines(),
                    "diffstat": (stat.stdout or "").strip()}, common.EXIT_OK
    # fallback: compare each design file against its .bak-* siblings
    files = []
    for path in sorted(glob.glob(os.path.join(project, "*.kicad_*"))):
        baks = sorted(glob.glob(path + ".bak-*"))
        if baks:
            files.append({"file": os.path.basename(path),
                          "backups": [{"name": os.path.basename(b), "bytes": os.path.getsize(b)}
                                      for b in baks],
                          "current_bytes": os.path.getsize(path)})
    return {"mode": "backups",
            "note": "no git work tree; listing .bak-* siblings per design file",
            "files": files}, common.EXIT_OK


HANDLERS = {
    "list_components": h_list_components,
    "get_component_info": h_get_component_info,
    "move_component": h_move_component,
    "rotate_component": h_rotate_component,
    "edit_component_value": h_edit_component_value,
    "edit_reference": h_edit_reference,
    "delete_component": h_delete_component,
    "align_to_grid": h_align_to_grid,
    "cleanup_dangling": h_cleanup_dangling,
    "check_grid_alignment": h_check_grid_alignment,
    "place_component": h_place_component,
    "add_track": h_add_track,
    "add_via": h_add_via,
    "delete_track": h_delete_track,
    "hit_test": h_hit_test,
    "board_bbox": h_board_bbox,
    "run_drc": h_run_drc,
    "run_erc": h_run_erc,
    "generate_bom": h_generate_bom,
    "get_netlist": h_get_netlist,
    "route_auto": h_route_auto,
    "generate_diff": h_generate_diff,
    "export_kicad": h_export_kicad,
    "export_png": _export_image("png"),
    "export_pdf": _export_image("pdf"),
}


def print_catalog():
    width = max(len(v) for _c, v, _s, _b in CATALOG)
    print("%-*s  %-10s  %-11s  %s" % (width, "verb", "category", "status", "backing"))
    print("%-*s  %-10s  %-11s  %s" % (width, "-" * width, "-" * 10, "-" * 11, "-" * 7))
    for cat, verb, status, backing in CATALOG:
        print("%-*s  %-10s  %-11s  %s" % (width, verb, cat, status, backing))
    n_ok = sum(1 for _c, _v, s, _b in CATALOG if s == "available")
    print("\n%d verbs: %d available, %d unavailable" % (len(CATALOG), n_ok,
                                                        len(CATALOG) - n_ok))


# ---------------------------------------------------------------------------
# self-check
# ---------------------------------------------------------------------------
def demo(project=None):
    project = resolve_project(project or os.path.join(REPO_DIR, "demos", "live-demo"))
    listing, _rc = h_list_components(project, [])
    comps = listing["components"]
    assert comps, "list_components returned no components"
    ref = comps[0]["ref"]
    info, _rc = h_get_component_info(project, [ref])
    assert info["ref"] == ref and info["pads"], "get_component_info incomplete: %r" % info
    drc, _rc = h_run_drc(project, [])
    assert "counts" in drc and "violations" in drc, "run_drc payload missing counts"
    # routing verbs on a temp copy - demos/live-demo is never mutated
    tmp = tempfile.mkdtemp(prefix="kicad-tools-demo-")
    work = os.path.join(tmp, os.path.basename(project))
    try:
        shutil.copytree(project, work)
        bbox, _rc = h_board_bbox(work, [])
        assert bbox["count"] == 12 and len(bbox["components"]) == 12, \
            "board_bbox expected 12 components, got %r" % bbox["count"]
        # one segment clear of the outline: add_track + hit_test round trip
        x0, y0 = bbox["bbox"]["x2_mm"] + 2.0, bbox["bbox"]["y1_mm"] + 2.0
        trk, _rc = h_add_track(work, ["%.4f" % x0, "%.4f" % y0,
                                      "%.4f" % (x0 + 5), "%.4f" % y0,
                                      "0.25", "F.Cu"])
        assert trk["added"]["kind"] == "segment", "add_track payload: %r" % trk
        ht, _rc = h_hit_test(work, ["%.4f" % (x0 + 2.5), "%.4f" % y0])
        assert ht["hit"] == "track" and ht["track"]["distance_mm"] < 1e-3, \
            "hit_test missed the new track: %r" % ht
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps({"demo": "ok", "project_dir": project,
                      "components": len(comps), "checked_ref": ref,
                      "info_pads": len(info["pads"]), "drc_counts": drc["counts"],
                      "bbox_components": bbox["count"], "hit_test": ht["hit"]},
                     indent=2))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return common.EXIT_USAGE if not argv else common.EXIT_OK
    if argv[0] == "--list":
        print_catalog()
        return common.EXIT_OK
    if argv[0] == "demo":
        demo(argv[1] if len(argv) > 1 else None)
        return common.EXIT_OK
    verb = argv[0]
    handler = HANDLERS.get(verb)
    if handler is None:
        known = verb in (v for _c, v, _s, _b in CATALOG)
        common.error("usage",
                     ("verb %r is cataloged as unavailable - run --list" % verb) if known
                     else ("unknown verb %r - run --list" % verb))
    if len(argv) < 2:
        common.error("usage", "usage: kicad_tools.py %s PROJECT_DIR [args...]" % verb)
    project = resolve_project(argv[1])
    payload, rc = handler(project, argv[2:])
    print(json.dumps(dict(payload, verb=verb, project_dir=project), indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""pcb_autoplace - place UNPLACED footprints inside the Edge.Cuts outline.

Places footprints that still sit at the origin (KiCad's unplaced stack) using
simple row/column grid packing inside the outline bounding box, keeping every
already-placed footprint untouched (its area is treated as blocked). A
footprint is rotated 90 degrees when the rotated orientation is what makes it
fit better ("rotate 90 if width fits better"). HARD RULE: the default mode
never modifies Edge.Cuts.

If parts cannot fit, what fits is placed and the run reports status 'overflow'
with {placed, overflow, needed_area, outline_area} and exit 5; a workflow gate
(.netloom/workflow/gate.json) is written with the choices
'keep size (place what fits)' / 'enlarge board'.

--enlarge writes a bigger Edge.Cuts rectangle (top-left fixed, grows right and
down) so every unplaced footprint fits in free space, then places them all. It
is meant to be run only after the gate answer 'enlarge board' is received.

Usage:
  pcb_autoplace.py BOARD.kicad_pcb [--json] [-o OUT.kicad_pcb]
                   [--project DIR] [--spacing MM] [--margin MM] [--enlarge]

Exit codes: 0 ok, 2 usage, 5 overflow (violations family).
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

UNPLACED_EPS_MM = 0.01        # footprint at the origin == still in the stack
DEFAULT_SPACING_MM = 1.0      # gap between packed footprints
DEFAULT_MARGIN_MM = 1.0       # keep parts this far off the board edge

GATE_CHOICES = ["keep size (place what fits)", "enlarge board"]

SNIPPET_INFO = r'''
import json
import sys

import pcbnew


def mm(v):
    return round(pcbnew.ToMM(v), 4)


board = pcbnew.LoadBoard(sys.argv[1])
bbox = board.GetBoardEdgesBoundingBox()
outline = None
if bbox.GetWidth() > 0 and bbox.GetHeight() > 0:
    outline = [mm(bbox.GetX()), mm(bbox.GetY()),
               mm(bbox.GetRight()), mm(bbox.GetBottom())]
footprints = []
for fp in board.GetFootprints():
    xs, ys = [], []
    for pad in fp.Pads():
        bb = pad.GetBoundingBox()
        xs += [mm(bb.GetLeft()), mm(bb.GetRight())]
        ys += [mm(bb.GetTop()), mm(bb.GetBottom())]
    if not xs:
        bb = fp.GetBoundingBox()
        xs = [mm(bb.GetLeft()), mm(bb.GetRight())]
        ys = [mm(bb.GetTop()), mm(bb.GetBottom())]
    pos = fp.GetPosition()
    footprints.append({
        "ref": fp.GetReference(),
        "x": mm(pos.x),
        "y": mm(pos.y),
        "rot": fp.GetOrientationDegrees(),
        "w": max(xs) - min(xs),
        "h": max(ys) - min(ys),
        "bx": min(xs),
        "by": min(ys),
    })
print(json.dumps({"outline": outline, "footprints": footprints}))
'''

SNIPPET_APPLY = r'''
import json
import sys

import pcbnew

V2 = getattr(pcbnew, "VECTOR2I", None) or pcbnew.wxPoint


def iu(v):
    return pcbnew.FromMM(v)


board = pcbnew.LoadBoard(sys.argv[1])
spec = json.loads(sys.argv[3])
outline = spec.get("outline")
if outline:
    x1, y1, x2, y2 = [iu(v) for v in outline]
    for d in list(board.GetDrawings()):
        if d.GetLayer() == pcbnew.Edge_Cuts:
            board.Remove(d)
    rect = pcbnew.PCB_SHAPE(board)
    rect.SetShape(pcbnew.SHAPE_T_RECT if hasattr(pcbnew, "SHAPE_T_RECT")
                  else pcbnew.SHAPE_T.RECT)
    rect.SetStart(V2(x1, y1))
    rect.SetEnd(V2(x2, y2))
    rect.SetLayer(pcbnew.Edge_Cuts)
    rect.SetWidth(iu(0.1))
    board.Add(rect)
for item in spec["placements"]:
    fp = board.FindFootprintByReference(item["ref"])
    if fp is None:
        continue
    fp.SetOrientationDegrees(item["rot"])
    xs, ys = [], []
    for pad in fp.Pads():
        bb = pad.GetBoundingBox()
        xs += [bb.GetLeft(), bb.GetRight()]
        ys += [bb.GetTop(), bb.GetBottom()]
    if not xs:
        bb = fp.GetBoundingBox()
        xs = [bb.GetLeft(), bb.GetRight()]
        ys = [bb.GetTop(), bb.GetBottom()]
    # park the min corner of the (rotated) footprint extent at (cx, cy)
    pos = fp.GetPosition()
    fp.SetPosition(V2(iu(item["cx"]) + pos.x - min(xs),
                      iu(item["cy"]) + pos.y - min(ys)))
try:
    pcbnew.SaveBoard(sys.argv[2], board)
except AttributeError:
    board.Save(sys.argv[2])
print(json.dumps({"saved": sys.argv[2]}))
'''


# --------------------------------------------------------------------------- #
# packing (pure python - asserted in tests/test_pcb_autoplace.py)
# --------------------------------------------------------------------------- #

_EPS = 1e-9


def pack_grid(sizes, width, height, spacing, blocked=()):
    """Grid-pack (w, h) boxes row-by-row into a width x height rectangle.

    Boxes are placed topmost-leftmost and never overlap each other or the
    `blocked` rects [(x, y, w, h), ...], keeping >= spacing between them. A
    box keeps its orientation unless rotating 90 degrees is what makes it fit
    earlier ("rotate 90 if width fits better"). Returns (placements, overflow):
    placements[i] = (x, y, rot90) or None when box i did not fit, overflow =
    indices of the boxes that did not fit (in processing order, largest first).
    """
    placements = [None] * len(sizes)
    overflow = []
    rects = [(x, y, w, h) for (x, y, w, h) in blocked]
    zones = [(x - spacing, y - spacing, w + 2 * spacing, h + 2 * spacing)
             for (x, y, w, h) in rects]

    def overlaps(x, y, w, h):
        for zx, zy, zw, zh in zones:
            if x < zx + zw and zx < x + w and y < zy + zh and zy < y + h:
                return True
        return False

    def best_slot(w, h):
        xs, ys = {0.0}, {0.0}
        for (rx, ry, rw, rh) in rects:
            xs.add(rx + rw + spacing)
            xs.add(max(0.0, rx - w - spacing))
            ys.add(ry + rh + spacing)
            ys.add(max(0.0, ry - h - spacing))
        for y in sorted(ys):
            if y + h > height + _EPS:
                break
            for x in sorted(xs):
                if x + w > width + _EPS:
                    break
                if not overlaps(x, y, w, h):
                    return (x, y)
        return None

    order = sorted(range(len(sizes)), key=lambda i: (-max(sizes[i]), i))
    for i in order:
        w, h = sizes[i]
        slot, rot = best_slot(w, h), False
        slot_r = best_slot(h, w)
        if slot_r and (not slot or (slot_r[1], slot_r[0]) < (slot[1], slot[0])):
            slot, rot = slot_r, True        # rotated fits earlier in the grid
        if not slot:
            overflow.append(i)
            continue
        x, y = slot
        bw, bh = (h, w) if rot else (w, h)
        placements[i] = (x, y, rot)
        rects.append((x, y, bw, bh))
        zones.append((x - spacing, y - spacing,
                      bw + 2 * spacing, bh + 2 * spacing))
    return placements, sorted(overflow)


def needed_size(sizes, spacing, margin, min_w, min_h, blocked=()):
    """Smallest (w, h) >= (min_w, min_h) whose margin-inset area packs all
    boxes via pack_grid - the target rectangle for --enlarge."""
    widest = max([min(w, h) for w, h in sizes] or [0.0])
    tallest = max([max(w, h) for w, h in sizes] or [0.0])
    w = max(min_w, widest + 2 * margin)
    h = max(min_h, tallest + 2 * margin)
    for _ in range(256):                        # geometric growth, bounded
        _, overflow = pack_grid(sizes, w - 2 * margin, h - 2 * margin,
                                spacing, blocked)
        if not overflow:
            return w, h
        h *= 1.3
    return w, h


# --------------------------------------------------------------------------- #
# board I/O (pcbnew snippets - same pattern as pcb_info.py)
# --------------------------------------------------------------------------- #

def _run_snippet(interp, snippet, args, timeout):
    proc = common.run_in(interp, snippet, args=args, timeout=timeout)
    err = proc.stderr or ""
    if proc.returncode != 0:
        if "ModuleNotFoundError" in err or "ImportError" in err:
            common.error("tool_missing", "pcbnew not available under %s" % interp,
                         stderr_tail=common.tail(err))
        first = next((l.strip() for l in reversed(err.splitlines())
                      if l.strip() and "assert" not in l.lower()), "")
        common.error("parse_error",
                     "pcbnew failed on the board: %s" % (first or "unknown error"),
                     stderr_tail=common.tail(err))
    try:
        return json.loads(proc.stdout)
    except ValueError:
        common.error("parse_error", "pcbnew produced no JSON",
                     stderr_tail=common.tail(err))


def write_gate(project_dir, pcb, data):
    """overflow -> .netloom/workflow/gate.json (netloom-workflow spec §3/§7)."""
    wf = common.netloom_paths(project_dir)["workflow"]
    try:
        rel = os.path.relpath(pcb, project_dir)
    except ValueError:
        rel = os.path.basename(pcb)
    if rel.startswith(".."):
        rel = os.path.basename(pcb)
    question = ("auto-place overflow: %d of %d unplaced parts do not fit the "
                "board outline (need %.0f mm2, outline has %.0f mm2). Keep the "
                "size and place what fits, or enlarge the board?"
                % (data["overflow"], data["placed"] + data["overflow"],
                   data["needed_area"], data["outline_area"]))
    gate = {"id": os.urandom(4).hex(), "kind": "place-overflow",
            "question": question, "choices": GATE_CHOICES, "stage": None,
            "pcb": rel, "placed": data["placed"], "overflow": data["overflow"],
            "needed_area": data["needed_area"],
            "outline_area": data["outline_area"],
            "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    os.makedirs(wf, exist_ok=True)
    tmp = os.path.join(wf, "gate.json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(gate, fh, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, os.path.join(wf, "gate.json"))


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", help="path to .kicad_pcb")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("-o", "--output", dest="output",
                    help="output board (default: edit in place)")
    ap.add_argument("--project", dest="project",
                    help="project dir for the .netloom/workflow gate "
                         "(default: the board's directory)")
    ap.add_argument("--spacing", type=float, default=DEFAULT_SPACING_MM,
                    help="gap between packed footprints in mm (default %(default)s)")
    ap.add_argument("--margin", type=float, default=DEFAULT_MARGIN_MM,
                    help="keep parts this far off the outline in mm (default %(default)s)")
    ap.add_argument("--enlarge", action="store_true",
                    help="grow the Edge.Cuts rectangle so every unplaced "
                         "footprint fits, then place all (run only after the "
                         "gate answer 'enlarge board')")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--kicad-python", dest="kicad_python")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    if a.spacing < 0 or a.margin < 0:
        common.error("usage", "spacing/margin must be >= 0")
    pcb = common.resolve_input(a.pcb, ".kicad_pcb")
    out = os.path.realpath(os.path.expanduser(a.output)) if a.output else pcb
    project = (os.path.realpath(os.path.expanduser(a.project))
               if a.project else os.path.dirname(pcb))
    interp = common.kicad_python(a.kicad_python)

    info = _run_snippet(interp, SNIPPET_INFO, [pcb], a.timeout)
    outline = info.get("outline")
    if not outline:
        common.error("usage", "board has no Edge.Cuts outline: %s" % a.pcb)
    x1, y1, x2, y2 = outline
    cur_w, cur_h = x2 - x1, y2 - y1

    unplaced = [f for f in info.get("footprints") or []
                if abs(f["x"]) < UNPLACED_EPS_MM and abs(f["y"]) < UNPLACED_EPS_MM]
    sizes = [(f["w"], f["h"]) for f in unplaced]
    needed_area = round(sum((w + a.spacing) * (h + a.spacing) for w, h in sizes), 4)
    outline_area = round(cur_w * cur_h, 4)

    if not unplaced and not a.enlarge:
        data = {"status": "ok", "placed": 0, "overflow": 0,
                "needed_area": 0.0, "outline_area": outline_area,
                "positions": []}
        common.emit(data, a.json, "nothing to place (0 unplaced footprints)")
        return common.EXIT_OK

    margin = a.margin if (cur_w > 2 * a.margin and cur_h > 2 * a.margin) else 0.0
    x0, y0 = x1 + margin, y1 + margin
    unplaced_refs = {f["ref"] for f in unplaced}
    # placed footprints stay untouched: their extents are blocked rects,
    # relative to the margin-inset packing area (top-left fixed on growth)
    blocked = [(f["bx"] - x0, f["by"] - y0, f["w"], f["h"])
               for f in info["footprints"] if f["ref"] not in unplaced_refs]

    new_outline = None
    if a.enlarge:
        pack_w, pack_h = needed_size(sizes, a.spacing, margin,
                                     cur_w, cur_h, blocked)
        new_outline = [x1, y1, round(x1 + pack_w, 4), round(y1 + pack_h, 4)]
        x1, y1, x2, y2 = new_outline
        cur_w, cur_h = pack_w, pack_h
        outline_area = round(cur_w * cur_h, 4)

    placements, overflow_idx = pack_grid(sizes, cur_w - 2 * margin,
                                        cur_h - 2 * margin, a.spacing, blocked)
    overflow_set = set(overflow_idx)
    positions, apply = [], []
    for i, fp in enumerate(unplaced):
        if i in overflow_set:
            continue
        px, py, rot = placements[i]
        pos = {"ref": fp["ref"],
               "x": round(x0 + px, 4),
               "y": round(y0 + py, 4),
               "rot": round(fp["rot"] + (90.0 if rot else 0.0), 4),
               "w": fp["w"], "h": fp["h"]}
        positions.append(pos)
        apply.append({"ref": fp["ref"], "cx": pos["x"], "cy": pos["y"],
                      "rot": pos["rot"]})

    if apply or new_outline:
        _run_snippet(interp, SNIPPET_APPLY,
                     [pcb, out, json.dumps({"placements": apply,
                                            "outline": new_outline})],
                     a.timeout)

    data = {"status": "overflow" if overflow_idx else "ok",
            "placed": len(positions), "overflow": len(overflow_idx),
            "needed_area": needed_area, "outline_area": outline_area,
            "spacing": a.spacing, "outline": [x1, y1, x2, y2],
            "positions": positions}
    if overflow_idx and not a.enlarge:
        write_gate(project, out, data)
    if overflow_idx:
        common.emit(data, a.json,
                    "OVERFLOW: placed %d, %d parts do not fit "
                    "(need %.0f mm2, outline %.0f mm2)"
                    % (data["placed"], data["overflow"],
                       needed_area, outline_area))
        return common.EXIT_VIOLATIONS
    common.emit(data, a.json,
                "placed %d footprints inside the outline (%.0f mm2)"
                % (data["placed"], outline_area))
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""pcb_info - read a KiCad board via the bundled pcbnew Python API.

Usage:
  pcb_info.py BOARD.kicad_pcb [--json]

Runs under $NETLOOM_KICAD_PYTHON (default: KiCad's bundled python3). KiCad may
print a benign wxApp assert on stderr - ignore it.

Exit codes: 0 ok | 1 tool error / parse error | 2 usage | 3 timeout
            | 4 KiCad python or pcbnew not available

--json prints:
  {"layer_count": 2, "copper_layers": ["F.Cu", "B.Cu"],
   "board_bbox_mm": [x0, y0, x1, y1],
   "footprints": [{"ref","value","x_mm","y_mm","side","layer"}],
   "net_count": 4, "track_count": 8, "via_count": 0, "zone_count": 0}
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

SNIPPET = r'''
import json
import sys

import pcbnew

board = pcbnew.LoadBoard(sys.argv[1])
footprints = []
for fp in board.GetFootprints():
    pos = fp.GetPosition()
    footprints.append({
        "ref": fp.GetReference(),
        "value": fp.GetValue(),
        "x_mm": round(pcbnew.ToMM(pos.x), 4),
        "y_mm": round(pcbnew.ToMM(pos.y), 4),
        "side": "bottom" if fp.IsFlipped() else "top",
        "layer": board.GetLayerName(fp.GetLayer()),
    })
tracks = list(board.GetTracks())
vias = [t for t in tracks if isinstance(t, pcbnew.PCB_VIA)]
bbox = board.GetBoardEdgesBoundingBox()
out = {
    "layer_count": board.GetCopperLayerCount(),
    "copper_layers": [board.GetLayerName(i)
                      for i in range(pcbnew.PCB_LAYER_ID_COUNT)
                      if board.IsLayerEnabled(i) and pcbnew.IsCopperLayer(i)],
    "board_bbox_mm": [round(pcbnew.ToMM(v), 4) for v in
                      (bbox.GetX(), bbox.GetY(), bbox.GetRight(), bbox.GetBottom())],
    "footprints": footprints,
    "net_count": board.GetNetCount(),
    "track_count": len(tracks) - len(vias),
    "via_count": len(vias),
    "zone_count": board.GetAreaCount(),
}
print(json.dumps(out))
'''


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", help="path to .kicad_pcb")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--kicad-python", dest="kicad_python")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    pcb = common.resolve_input(a.pcb, ".kicad_pcb")
    interp = common.kicad_python(a.kicad_python)
    proc = common.run_in(interp, SNIPPET, args=[pcb], timeout=a.timeout)
    err = proc.stderr or ""
    if proc.returncode != 0:
        if "ModuleNotFoundError" in err or "ImportError" in err:
            common.error("tool_missing", "pcbnew not available under %s" % interp,
                         stderr_tail=common.tail(err))
        first = next((l.strip() for l in reversed(err.splitlines())
                      if l.strip() and "assert" not in l.lower()), "")
        common.error("parse_error",
                     "pcbnew failed to load the board: %s" % (first or "unknown error"),
                     stderr_tail=common.tail(err))
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        common.error("parse_error", "pcbnew produced no JSON",
                     stderr_tail=common.tail(err))
    common.emit(data, a.json, "%d copper layers, %d footprints, %d nets, "
                "%d tracks, %d vias, %d zones"
                % (data["layer_count"], len(data["footprints"]), data["net_count"],
                   data["track_count"], data["via_count"], data["zone_count"]))
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""kicad_tidy - tidy one board: align_to_grid + cleanup_dangling, one JSON.

Usage:
  kicad_tidy.py BOARD.kicad_pcb [--json]

Runs the two kicad_tools.py verbs on the board's project (the netloom /run
"tidy" tool): footprints snapped to the grid, then zero-length tracks and
dangling tracks/vias removed. One JSON object on stdout:
  {"tidy": {"moved": N, "removed": M}, "align": {...}, "cleanup": {...}}

Exit codes (common.py): 0 ok | 1 tool error | 2 usage | 4 missing dependency.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common      # noqa: E402  (repo convention: sibling import after sys.path)
import kicad_tools  # noqa: E402


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    if len(argv) != 1:
        common.error("usage", "usage: kicad_tidy.py BOARD.kicad_pcb [--json]")
    board = os.path.realpath(os.path.expanduser(argv[0]))
    if not board.endswith(".kicad_pcb") or not os.path.isfile(board):
        common.error("usage", "not a .kicad_pcb file: %s" % argv[0])
    project = kicad_tools.resolve_project(os.path.dirname(board))
    align, _rc = kicad_tools.HANDLERS["align_to_grid"](project, [])
    cleanup, _rc = kicad_tools.HANDLERS["cleanup_dangling"](project, [])
    payload = {"tidy": {"moved": len(align.get("moved") or []),
                        "removed": cleanup.get("removed_count", 0)},
               "align": align, "cleanup": cleanup}
    common.emit(payload, as_json, "%d moved, %d removed"
                % (payload["tidy"]["moved"], payload["tidy"]["removed"]))
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

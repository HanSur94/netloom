#!/usr/bin/env python3
"""kicad_file_summary - summarize a KiCad file with kiutils (no KiCad app).

Usage:
  kicad_file_summary.py FILE [--json]

FILE: .kicad_sch | .kicad_pcb | .kicad_sym | .kicad_mod.
Runs under $NETLOOM_PYTHON (default ~/.venvs/eda/bin/python; needs kiutils):
  python3 -m venv ~/.venvs/eda && ~/.venvs/eda/bin/pip install kiutils

Known limit: kiutils 1.4.8 chokes on KiCad 10 pads whose net is empty
("(net ...)" -> IndexError); a small in-process shim is applied below.
Board features beyond kiutils' parser still fail -> parse_error (use
pcb_info with the bundled KiCad python for real boards).

Exit codes: 0 ok | 1 parse error | 2 usage | 3 timeout
            | 4 NETLOOM_PYTHON or kiutils missing

--json prints: {"kind": "schematic", "version": "20250114",
                "counts": {...}, "title": null, "bytes": N}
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

# kiutils 1.4.8 shim: tolerate KiCad 10 pad net entries with empty names.
from kiutils.items.common import Net as _Net
_original = _Net.from_sexpr


def _safe_from_sexpr(expr):
    try:
        return _original(expr)
    except IndexError:
        return _Net()


_Net.from_sexpr = staticmethod(_safe_from_sexpr)

path = sys.argv[1]
if path.endswith(".kicad_sch"):
    from kiutils.schematic import Schematic
    obj = Schematic.from_file(path)
    counts = {
        "symbols": len(obj.schematicSymbols),
        "graphicalItems": len(obj.graphicalItems),
        "labels": (len(obj.labels) + len(obj.globalLabels)
                   + len(obj.hierarchicalLabels)),
        "junctions": len(obj.junctions),
        "noConnects": len(obj.noConnects),
        "sheets": len(obj.sheets),
    }
    kind = "schematic"
elif path.endswith(".kicad_pcb"):
    from kiutils.board import Board
    obj = Board.from_file(path)
    counts = {
        "footprints": len(obj.footprints),
        "tracks": len(obj.traceItems),
        "zones": len(obj.zones),
        "nets": len(obj.nets),
        "graphicItems": len(obj.graphicItems),
    }
    kind = "pcb"
elif path.endswith(".kicad_sym"):
    from kiutils.symbol import SymbolLib
    obj = SymbolLib.from_file(path)
    counts = {"symbols": len(obj.symbols)}
    kind = "symbol"
elif path.endswith(".kicad_mod"):
    from kiutils.footprint import Footprint
    obj = Footprint.from_file(path)
    counts = {"pads": len(obj.pads), "graphicItems": len(obj.graphicItems)}
    kind = "footprint"
else:
    print(json.dumps({"_unsupported": True}))
    sys.exit(3)

title = None
title_block = getattr(obj, "titleBlock", None)
if title_block is not None:
    title = title_block.title
print(json.dumps({"kind": kind, "version": str(getattr(obj, "version", "")),
                  "counts": counts, "title": title}))
'''


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help=".kicad_sch, .kicad_pcb, .kicad_sym or .kicad_mod")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=60)
    a = ap.parse_args(argv)
    common.set_json(a.json)

    path = common.resolve_input(
        a.input, (".kicad_sch", ".kicad_pcb", ".kicad_sym", ".kicad_mod"))
    interp = common.netloom_python()
    proc = common.run_in(interp, SNIPPET, args=[path], timeout=a.timeout)
    err = proc.stderr or ""
    if proc.returncode == 3:
        common.error("usage", "unsupported extension: %s" % path)
    if proc.returncode != 0:
        if "ModuleNotFoundError" in err or "ImportError" in err:
            common.error("tool_missing", "kiutils not available under %s" % interp,
                         stderr_tail=common.tail(err))
        first = next((l.strip() for l in reversed(err.splitlines()) if l.strip()), "")
        common.error("parse_error", "kiutils could not read %s: %s" % (path, first),
                     stderr_tail=common.tail(err))
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        common.error("parse_error", "no JSON from kiutils",
                     stderr_tail=common.tail(err))
    data["bytes"] = os.path.getsize(path)
    common.emit(data, a.json, "%s: %s (%d bytes)"
                % (data.get("kind"), data.get("counts"), data["bytes"]))
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

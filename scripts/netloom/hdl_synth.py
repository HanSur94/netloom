#!/usr/bin/env python3
"""hdl_synth - synthesize Verilog with yosys and report cell statistics.

Usage:
  hdl_synth.py SOURCES... --top TOP [-o OUT_DIR] [--json]
    SOURCES: one or more .v files (paths without spaces)

Runs: yosys -p "read_verilog <src...>; synth -top <top>; write_json OUT".
Default OUT_DIR: $NETLOOM_SCRATCH/hdl-synth-* (deleted unless NETLOOM_KEEP=1).

--json prints: {"json_path": "...", "cells": N, "wires": N,
                "cells_by_type": {"$_AND_": 3, ...}}
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

TOPO_RE = re.compile(r"^[A-Za-z_][\w$]*$")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="+", help="Verilog source file(s)")
    ap.add_argument("--top", required=True, help="top module name")
    ap.add_argument("-o", "--output-dir", dest="output_dir", help="output directory")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--yosys", dest="yosys")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    if not TOPO_RE.match(a.top):
        common.error("usage", "invalid top module name: %s" % a.top)
    srcs = [common.resolve_input(s) for s in a.sources]
    yosys = common.find_tool("yosys", a.yosys, env="NETLOOM_YOSYS",
                             hint="brew install yosys")
    scratch = common.scratch("hdl-synth")
    try:
        out_dir = os.path.abspath(a.output_dir or scratch)
        os.makedirs(out_dir, exist_ok=True)
        json_path = os.path.join(out_dir, a.top + ".json")
        script = "read_verilog %s; synth -top %s; write_json %s" % (
            " ".join(srcs), a.top, json_path)
        proc = common.run([yosys, "-p", script], a.timeout)
        common.ok_or_error(proc, "yosys synth")
        with open(json_path) as fh:
            design = json.load(fh)
        mod = (design.get("modules") or {}).get(a.top)
        if not mod:
            common.error("tool_error", "module '%s' not found in yosys output" % a.top)
        cells = mod.get("cells") or {}
        by_type = {}
        for cell in cells.values():
            kind = cell.get("type")
            by_type[kind] = by_type.get(kind, 0) + 1
        payload = {"json_path": json_path, "cells": len(cells),
                   "wires": len(mod.get("netnames") or {}),
                   "cells_by_type": by_type}
        common.emit(payload, a.json, "cells: %d, wires: %d -> %s"
                    % (payload["cells"], payload["wires"], json_path))
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

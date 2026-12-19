#!/usr/bin/env python3
"""hdl_netlist_svg - render a yosys JSON netlist to SVG with netlistsvg.

Usage:
  hdl_netlist_svg.py NETLIST.json [-o OUT.svg] [--json]

Default output: $NETLOOM_SCRATCH/hdl-netlist-svg-*/netlist.svg (deleted unless
NETLOOM_KEEP=1).

--json prints: {"svg_path": "...", "bytes": N}
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netlist_json", help="yosys write_json output (.json)")
    ap.add_argument("-o", "--output", help="output SVG path")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args(argv)
    common.set_json(a.json)

    src = common.resolve_input(a.netlist_json, ".json")
    netlistsvg = common.find_tool("netlistsvg", env="NETLOOM_NETLISTSVG",
                                  hint="npm i -g netlistsvg")
    scratch = common.scratch("hdl-netlist-svg")
    try:
        out = os.path.abspath(a.output or os.path.join(scratch, "netlist.svg"))
        proc = common.run([netlistsvg, src, "-o", out], a.timeout)
        common.ok_or_error(proc, "netlistsvg")
        if not os.path.isfile(out):
            common.error("tool_error", "netlistsvg produced no SVG")
        payload = {"svg_path": out, "bytes": os.path.getsize(out)}
        common.emit(payload, a.json, "SVG written to %s (%d bytes)"
                    % (out, payload["bytes"]))
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

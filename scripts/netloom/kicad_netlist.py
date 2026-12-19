#!/usr/bin/env python3
"""kicad_netlist - export a netlist from a schematic via kicad-cli.

Usage:
  kicad_netlist.py SCHEMATIC.kicad_sch [--format FMT] [-o OUT] [--json]

Formats: kicadsexpr (default), kicadxml, spice, spicemodel, cadstar,
orcadpcb2, pads, allegro.
Default output: $NETLOOM_SCRATCH/kicad-netlist-*/<stem>.<ext> (deleted unless
NETLOOM_KEEP=1) - pass -o to keep the netlist.

--json prints: {"netlist_path": "...", "format": "...", "bytes": N}
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

EXT = {"kicadsexpr": "net", "kicadxml": "xml", "spice": "cir",
       "spicemodel": "lib", "cadstar": "cdf", "orcadpcb2": "net",
       "pads": "net", "allegro": "net"}


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("schematic", help="path to .kicad_sch")
    ap.add_argument("--format", choices=sorted(EXT), default="kicadsexpr")
    ap.add_argument("-o", "--output", help="output file path")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--kicad-cli", dest="kicad_cli")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    sch = common.resolve_input(a.schematic, ".kicad_sch")
    kcli = common.kicad_cli(a.kicad_cli)
    scratch = common.scratch("kicad-netlist")
    try:
        out = a.output or os.path.join(
            scratch, os.path.splitext(os.path.basename(sch))[0] + "." + EXT[a.format])
        cmd = [kcli, "sch", "export", "netlist", "--format", a.format,
               "--output", out, sch]
        proc = common.run(cmd, a.timeout)
        if not os.path.isfile(out):
            common.error("tool_error", "netlist was not produced",
                         stderr_tail=common.tail(
                             (proc.stdout or "") + "\n" + (proc.stderr or "")))
        payload = {"netlist_path": os.path.abspath(out), "format": a.format,
                   "bytes": os.path.getsize(out)}
        common.emit(payload, a.json,
                    "netlist written to %s (%d bytes)" % (out, payload["bytes"]))
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

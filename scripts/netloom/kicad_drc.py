#!/usr/bin/env python3
"""kicad_drc - run KiCad DRC and report violations as JSON.

Usage:
  kicad_drc.py BOARD.kicad_pcb [--json] [--severity all|error|warning]
              [--schematic-parity] [--refill-zones] [--save-board]
              [--all-track-errors]

Exit codes: 0 clean | 5 violations | 1 tool error | 2 usage | 3 timeout
            | 4 kicad-cli missing

--json prints (same shape as kicad_erc):
  {"violations": [{"type","severity","description","group","position","items"}],
   "counts": {"error": N, "warning": N},
   "report_path": "..."}
"group" is one of violation | unconnected_items | schematic_parity.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

SEVERITY_FLAG = {
    "all": "--severity-all",
    "error": "--severity-error",
    "warning": "--severity-warning",
    "exclusions": "--severity-exclusions",
}


def flatten(items, group):
    out = []
    for v in items or []:
        entry_items = [{"description": i.get("description"), "pos": i.get("pos")}
                       for i in v.get("items", [])]
        out.append({
            "type": v.get("type"),
            "severity": v.get("severity") or "error",
            "description": v.get("description"),
            "group": group,
            "position": entry_items[0]["pos"] if entry_items else None,
            "items": entry_items,
        })
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", help="path to .kicad_pcb")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--severity", choices=sorted(SEVERITY_FLAG), default="all",
                    help="report level (default: all)")
    ap.add_argument("--schematic-parity", action="store_true",
                    help="also check PCB vs. schematic parity")
    ap.add_argument("--refill-zones", action="store_true",
                    help="refill zones before running DRC")
    ap.add_argument("--save-board", action="store_true",
                    help="write the refilled zones back into BOARD (needs --refill-zones; "
                         "pass a copy, the file is overwritten)")
    ap.add_argument("--all-track-errors", action="store_true",
                    help="report every error on each track")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--kicad-cli", dest="kicad_cli")
    a = ap.parse_args(argv)
    common.set_json(a.json)
    if a.save_board and not a.refill_zones:
        common.error("usage", "--save-board needs --refill-zones")

    pcb = common.resolve_input(a.pcb, ".kicad_pcb")
    if a.schematic_parity:
        # kicad-cli answers parity questions with [] and exit 0 when it cannot
        # fetch a schematic, which reads exactly like "no parity problems".
        board_dir = os.path.dirname(os.path.abspath(pcb))
        if not any(f.endswith(".kicad_sch") for f in os.listdir(board_dir)):
            common.error("usage", "schematic parity needs a .kicad_sch next to "
                                  "the board; none found in " + board_dir)
    kcli = common.kicad_cli(a.kicad_cli)
    scratch = common.scratch("kicad-drc")
    try:
        report = os.path.join(scratch, "drc.json")
        cmd = [kcli, "pcb", "drc", "--format", "json", "--output", report,
               SEVERITY_FLAG[a.severity]]
        if a.schematic_parity:
            cmd.append("--schematic-parity")
        if a.refill_zones:
            cmd.append("--refill-zones")
        if a.save_board:
            cmd.append("--save-board")
        if a.all_track_errors:
            cmd.append("--all-track-errors")
        cmd.append(pcb)
        proc = common.run(cmd, a.timeout)
        try:
            with open(report) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            common.error("tool_error", "DRC report was not produced",
                         stderr_tail=common.tail(
                             (proc.stdout or "") + "\n" + (proc.stderr or "")))
        violations = (flatten(data.get("violations"), "violation")
                      + flatten(data.get("unconnected_items"), "unconnected_items")
                      + flatten(data.get("schematic_parity"), "schematic_parity"))
        counts = {"error": 0, "warning": 0}
        for v in violations:
            if v["severity"] in counts:
                counts[v["severity"]] += 1
        parity = flatten(data.get("schematic_parity"), "schematic_parity")
        common.emit({"severity": a.severity, "violations": violations,
                     "counts": counts, "parity_count": len(parity),
                     "unconnected_count": len(data.get("unconnected_items") or []),
                     "report_path": report}, a.json,
                    "%d DRC violations (error: %d, warning: %d)"
                    % (len(violations), counts["error"], counts["warning"]))
        return (common.EXIT_VIOLATIONS
                if (counts["error"] or counts["warning"]) else common.EXIT_OK)
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

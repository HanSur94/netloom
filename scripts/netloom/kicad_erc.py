#!/usr/bin/env python3
"""kicad_erc - run KiCad ERC and report violations as JSON.

Usage:
  kicad_erc.py SCHEMATIC.kicad_sch [--json] [--severity all|error|warning]

Exit codes: 0 clean | 5 violations | 1 tool error | 2 usage | 3 timeout
            | 4 kicad-cli missing

--json prints:
  {"violations": [{"type","severity","description","sheet_path","position","items"}],
   "counts": {"error": N, "warning": N},
   "report_path": "..."}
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
}


def flatten(report):
    out = []
    for sheet in report.get("sheets", []):
        for v in sheet.get("violations", []):
            items = [{"description": i.get("description"), "pos": i.get("pos")}
                     for i in v.get("items", [])]
            out.append({
                "type": v.get("type"),
                "severity": v.get("severity") or "error",
                "description": v.get("description"),
                "sheet_path": sheet.get("path"),
                "position": items[0]["pos"] if items else None,
                "items": items,
            })
    return out


def counts_of(violations):
    counts = {"error": 0, "warning": 0}
    for v in violations:
        sev = v.get("severity")
        if sev in counts:
            counts[sev] += 1
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("schematic", help="path to .kicad_sch")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--severity", choices=sorted(SEVERITY_FLAG), default="all",
                    help="report level (default: all)")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--kicad-cli", dest="kicad_cli")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    sch = common.resolve_input(a.schematic, ".kicad_sch")
    kcli = common.kicad_cli(a.kicad_cli)
    scratch = common.scratch("kicad-erc")
    try:
        report = os.path.join(scratch, "erc.json")
        cmd = [kcli, "sch", "erc", "--format", "json", "--output", report,
               SEVERITY_FLAG[a.severity], sch]
        proc = common.run(cmd, a.timeout)
        try:
            with open(report) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            common.error("tool_error", "ERC report was not produced",
                         stderr_tail=common.tail(
                             (proc.stdout or "") + "\n" + (proc.stderr or "")))
        violations = flatten(data)
        counts = counts_of(violations)
        common.emit({"violations": violations, "counts": counts,
                     "report_path": report}, a.json,
                    "%d ERC violations (error: %d, warning: %d)"
                    % (len(violations), counts["error"], counts["warning"]))
        return (common.EXIT_VIOLATIONS
                if (counts["error"] or counts["warning"]) else common.EXIT_OK)
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

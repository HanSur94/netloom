#!/usr/bin/env python3
"""kicad_bom - export a BOM CSV from a schematic via kicad-cli.

Usage:
  kicad_bom.py SCHEMATIC.kicad_sch [--fields FIELDS] [--group-by FIELD]
              [--exclude-dnp] [--join PARTS-INDEX.json] [-o OUT.csv] [--json]

Default output: $NETLOOM_SCRATCH/kicad-bom-*/bom.csv (deleted unless NETLOOM_KEEP=1).

--join adds an LCSC column resolved from a part_fetch.py parts-index.json.

--json prints: {"csv_path": "...", "rows": N, "columns": ["Refs", ...]}
"""

import argparse
import csv
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common


def join_lcsc(rows, index_path):
    """Append an LCSC column, matched by footprint name then Value/symbol name."""
    with open(index_path) as fh:
        idx = json.load(fh)
    lookup, shared = {}, set()
    # older indexes list every name of the shared library under each part: a name
    # only counts for a part when no other part claims it
    for entry in idx.values():
        lcsc = entry.get("lcsc", "")
        for kind, names in (("fp", entry.get("footprints", [])), ("sym", entry.get("symbols", []))):
            for name in names:
                if lookup.get((kind, name), lcsc) != lcsc:
                    shared.add((kind, name))
                lookup[(kind, name)] = lcsc
    for key in shared:
        del lookup[key]
    own, twice = {}, set()         # the part's own symbol and footprint count, unless two
    for entry in idx.values():     # parts with different numbers call the same name their own
        lcsc = entry.get("lcsc", "")
        for key in ([("fp", entry["footprint"].split(":", 1)[-1])] if entry.get("footprint") else []) \
                + ([("sym", entry["symbol"])] if entry.get("symbol") else []):
            if own.get(key, lcsc) != lcsc:
                twice.add(key)
            own[key] = lcsc
    for key, lcsc in own.items():
        if key in twice:
            lookup.pop(key, None)
        else:
            lookup[key] = lcsc
    have = rows[0].index("LCSC") if "LCSC" in rows[0] else None   # asked for as a field too
    header = rows[0] + ([] if have is not None else ["LCSC"])
    fp_i = rows[0].index("Footprint") if "Footprint" in rows[0] else None
    val_i = rows[0].index("Value") if "Value" in rows[0] else None
    out = [header]
    for row in rows[1:]:
        row = row + [""] * (len(rows[0]) - len(row))
        lcsc = ""
        if fp_i is not None and ":" in row[fp_i]:
            # ponytail: join on footprint/symbol name; per-ref MPN field if parts share footprints
            lcsc = lookup.get(("fp", row[fp_i].split(":", 1)[1]), "")
        if not lcsc and val_i is not None:
            lcsc = lookup.get(("sym", row[val_i]), "")
        if have is None:
            out.append(row + [lcsc])
        else:
            if not row[have].strip():
                row[have] = lcsc
            out.append(row)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("schematic", help="path to .kicad_sch")
    ap.add_argument("--fields", default="Reference,Value,Footprint,QUANTITY,DNP",
                    help="ordered CSV fields (default: "
                         "Reference,Value,Footprint,QUANTITY,DNP)")
    ap.add_argument("--group-by", dest="group_by", default="",
                    help="group references by field, e.g. Value")
    ap.add_argument("--exclude-dnp", action="store_true",
                    help="exclude Do-Not-Populate symbols")
    ap.add_argument("--join", help="part_fetch parts-index.json -> add LCSC column")
    ap.add_argument("-o", "--output", help="output CSV path")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--kicad-cli", dest="kicad_cli")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    sch = common.resolve_input(a.schematic, ".kicad_sch")
    kcli = common.kicad_cli(a.kicad_cli)
    scratch = common.scratch("kicad-bom")
    try:
        csv_path = a.output or os.path.join(scratch, "bom.csv")
        cmd = [kcli, "sch", "export", "bom", "--output", csv_path,
               "--fields", a.fields]
        if a.group_by:
            cmd += ["--group-by", a.group_by]
        if a.exclude_dnp:
            cmd.append("--exclude-dnp")
        cmd.append(sch)
        proc = common.run(cmd, a.timeout)
        if not os.path.isfile(csv_path):
            common.error("tool_error", "BOM was not produced",
                         stderr_tail=common.tail(
                             (proc.stdout or "") + "\n" + (proc.stderr or "")))
        with io.open(csv_path, newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        if a.join and rows:
            rows = join_lcsc(rows, a.join)
            with io.open(csv_path, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerows(rows)
        payload = {"csv_path": os.path.abspath(csv_path),
                   "rows": max(len(rows) - 1, 0),
                   "columns": rows[0] if rows else []}
        common.emit(payload, a.json,
                    "%d BOM rows (%s)" % (payload["rows"], csv_path))
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""jlcpcb_audit - JLCPCB assembly-readiness audit for a KiCad project.

Usage:
  jlcpcb_audit.py PROJECT_DIR [--json] [--out DIR]
  jlcpcb_audit.py demo

Reads PROJECT_DIR/fab/bom.csv + fab/pos.csv and writes JLCPCB upload files
to --out (default PROJECT_DIR/fab/jlcpcb/):

  bom.csv  Comment, Designator, Footprint, LCSC Part #, MPN, Manufacturer,
           Quantity, Notes
  cpl.csv  Designator, Mid X, Mid Y, Layer, Rotation
           (mm units, Layer normalized to TopLayer/BottomLayer)

Format translation (headers, mil->mm, layer normalization, DNP/PCB-marker
skips) and the orphan-parity filter live in the vendored
translate_bom_pnp.py (Hermes `bom` skill, MIT). On top, this audit:

* applies documented JLCPCB rotation corrections per footprint family to
  the CPL Rotation column (ROTATION_FIXES):
    SOT-23 / SOT-23-5 / SOT-23-6, SOT-223     +180
    SOIC-8, SOIC-16                           +270  (= -90; the published
        +90/+270 split resolves to 270 in the matthewlai/KiBot table)
    QFN, all sizes                            +90
    SMA/SMB/SMC diodes (D_SMA/D_SMB/D_SMC,   +180
        DO-214AC/AA/AB); not RF SMA connectors
    USB-C receptacles                         varies per footprint - rows
        are flagged for manual check in flagged_for_manual and their
        rotation is left untouched
* drops CPL designators missing from the BOM and reports
  filtered_orphans + samples (the known JLCPCB upload rejection cause)
* classifies each unique LCSC-coded part basic vs extended via
  part_search.py and estimates the extended-part fee at 3 USD per unique
  extended part

Prints one JSON audit summary on stdout (always; --json additionally
switches the error format). If JLCPCB_API_KEY is set, one api.jlcpcb.com
component-detail call is attempted and its response or failure is included
verbatim; without the key the summary reports the official API as
"unavailable - approval-gated at api.jlcpcb.com".

Exit codes: 0 ok | 1 error | 2 usage | 4 missing dependency
"""

import argparse
import csv
import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import shutil
import sys
import tempfile
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import translate_bom_pnp as tb  # noqa: E402  (vendored, see module docstring)
import part_search  # noqa: E402

REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BOM_HEADER = ["Comment", "Designator", "Footprint", "LCSC Part #", "MPN",
              "Manufacturer", "Quantity", "Notes"]
CPL_HEADER = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]
LAYER_OUT = {"T": "TopLayer", "B": "BottomLayer"}
EXTENDED_FEE_USD = 3.0
LCSC_FIELDS = ("lcsc", "jlcpcb part", "jlc part")

# Documented JLCPCB zero-orientation offsets by footprint-family token
# (case-insensitive substring match on the footprint name after ":").
# First match wins. Offset None = correction varies -> manual check.
ROTATION_FIXES = (
    ("USB_C", None),
    ("USB-C", None),
    ("SOT-23", 180.0),    # SOT-23 / SOT-23-5 / SOT-23-6
    ("SOT-223", 180.0),
    ("SOIC-8", 270.0),
    ("SOIC-16", 270.0),
    ("QFN", 90.0),        # all sizes
    ("D_SMA", 180.0),     # SMA/SMB/SMC diodes (aliases DO-214AC/AA/AB)
    ("D_SMB", 180.0),
    ("D_SMC", 180.0),
    ("DO-214AC", 180.0),
    ("DO-214AA", 180.0),
    ("DO-214AB", 180.0),
)


def rotation_fix(footprint):
    """(offset_deg, manual_flag) for a footprint; (0.0, False) if no rule."""
    name = (footprint or "").split(":")[-1].upper()
    for token, offset in ROTATION_FIXES:
        if token in name:
            return (0.0, True) if offset is None else (offset, False)
    return (0.0, False)


def read_bom_maps(path):
    """(ref -> footprint, ref -> lcsc code) parsed from the fab BOM."""
    rows = tb._read_csv_rows(path)
    hi = tb._detect_header_row(rows)
    header = rows[hi]
    col_ref = tb._find_col(header, tb.BOM_DES_FIELDS)
    col_fp = tb._find_col(header, tb.BOM_FOOT_FIELDS)
    col_lcsc = tb._find_col(header, LCSC_FIELDS)
    if col_ref is None:
        raise ValueError("BOM has no designator column: %s" % header)
    footprints, lcsc_of = {}, {}

    def cell(raw, i):
        return (raw[i] or "").strip() if i is not None and i < len(raw) else ""

    for raw in rows[hi + 1:]:
        for ref in tb._expand_designators(cell(raw, col_ref)):
            footprints[ref] = cell(raw, col_fp)
            if cell(raw, col_lcsc):
                lcsc_of[ref] = cell(raw, col_lcsc)
    return footprints, lcsc_of


def fill_lcsc(bom_path, lcsc_of):
    """Copy LCSC codes from the fab BOM into the JLCPCB BOM's LCSC column."""
    rows = tb._read_csv_rows(bom_path)
    filled = 0
    for row in rows[1:]:
        if len(row) > 3 and not row[3].strip():
            codes = [lcsc_of[r] for r in tb._expand_designators(row[1])
                     if lcsc_of.get(r)]
            if codes:
                # ponytail: first code wins on multi-ref rows; group-merge if
                # the fab BOM ever emits one row for parts with different codes
                row[3] = codes[0]
                filled += 1
    with open(bom_path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    return filled


def fix_cpl(cpl_path, footprints):
    """Apply ROTATION_FIXES + TopLayer/BottomLayer to the CPL in place.

    Returns (adjusted_rows, flagged_rows). Flagged rows keep their rotation.
    """
    rows = tb._read_csv_rows(cpl_path)
    adjusted, flagged = [], []
    for row in rows[1:]:
        if not row or not row[0].strip():
            continue
        fp = footprints.get(row[0].strip(), "")
        offset, manual = rotation_fix(fp)
        if manual:
            flagged.append({
                "designator": row[0].strip(), "footprint": fp,
                "rotation": row[4],
                "note": "rotation correction varies by footprint - verify in "
                        "JLCPCB Component Placements before ordering"})
        elif offset:
            new = (float(row[4]) + offset) % 360.0
            adjusted.append({"designator": row[0].strip(), "footprint": fp,
                             "from": row[4], "to": "%.2f" % new})
            row[4] = "%.2f" % new
        row[3] = LAYER_OUT.get(row[3].strip(), row[3])
    with open(cpl_path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows(rows)
    return adjusted, flagged


def part_search_enrich(code):
    """Classify one LCSC code basic vs extended via part_search.py.

    part_search.py's `detail` subcommand output carries no basic/extended
    flag, so this uses the exact-code search, which auto-enriches through
    the same detail endpoint and keeps the matching row.
    """
    try:
        rows = part_search.search(code, limit=5)
    except Exception as exc:
        return {"lcsc": code, "error": str(exc)}
    for r in rows:
        if r.get("lcsc") == code:
            return r
    return {"lcsc": code, "error": "no exact match for %s" % code}


def official_api(codes):
    """One attempt at the official api.jlcpcb.com component-detail call.

    Access is approval-gated (jlcpcb.com/help/article/
    jlcpcb-online-api-available-now); auth scheme and exact paths are fixed
    at approval time (api.jlcpcb.com/docs/api-list). The response or the
    failure is reported verbatim - never faked.
    """
    key = os.environ.get("JLCPCB_API_KEY")
    if not key:
        return "unavailable - approval-gated at api.jlcpcb.com"
    url = "https://api.jlcpcb.com/api/v1/component/detail"
    if codes:
        url += "?componentCode=" + codes[0]
    try:
        req = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + key,
            "User-Agent": "netloom/jlcpcb_audit"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", "replace")
        return {"endpoint": url, "status": resp.status,
                "response": common.tail(body)}
    except Exception as exc:
        return {"endpoint": url, "error": str(exc)}


def run_audit(project_dir, out_dir=None, enrich_fn=None):
    """Run the full audit; returns the summary dict. enrich_fn is injectable
    for offline tests (default: part_search_enrich, hits the network)."""
    enrich_fn = enrich_fn or part_search_enrich
    project_dir = os.path.realpath(os.path.expanduser(project_dir))
    fab = os.path.join(project_dir, "fab")
    bom_in, pos_in = os.path.join(fab, "bom.csv"), os.path.join(fab, "pos.csv")
    for p in (bom_in, pos_in):
        if not os.path.isfile(p):
            common.error("file_not_found", "missing fab file: %s" % p)
    out_dir = out_dir or os.path.join(fab, "jlcpcb")
    os.makedirs(out_dir, exist_ok=True)
    bom_out = os.path.join(out_dir, "bom.csv")
    cpl_out = os.path.join(out_dir, "cpl.csv")

    footprints, lcsc_of = read_bom_maps(bom_in)
    try:
        bom_stats = tb.translate_bom(bom_in, bom_out)
        pnp_stats = tb.translate_pnp(pos_in, cpl_out, bom_filter_path=bom_out)
    except (ValueError, NotImplementedError) as exc:
        common.error("parse_error", str(exc))
    fill_lcsc(bom_out, lcsc_of)
    adjusted, flagged = fix_cpl(cpl_out, footprints)

    codes = sorted(set(lcsc_of.values()))
    basic = extended = 0
    enrich_errors = []
    for code in codes:
        r = enrich_fn(code)
        if r.get("error"):
            enrich_errors.append({"lcsc": code, "error": r["error"]})
        elif r.get("basic"):
            basic += 1
        else:
            extended += 1

    summary = {
        "project": project_dir,
        "bom_rows": bom_stats["rows_out"],
        "cpl_rows": pnp_stats["rows_out"],
        "filtered_orphans": pnp_stats["filtered_orphans"],
        "filtered_orphan_samples": pnp_stats["filtered_orphan_samples"],
        "basic_count": basic,
        "extended_count": extended,
        "extended_fee_usd": extended * EXTENDED_FEE_USD,
        "rotation_adjusted": len(adjusted),
        "rotation_adjusted_rows": adjusted,
        "flagged_for_manual": flagged,
        "files_written": [bom_out, cpl_out],
        "official_api": official_api(codes),
    }
    if enrich_errors:
        summary["enrich_errors"] = enrich_errors
    return summary


def demo():
    """assert self-check on demos/live-demo + a canned fixture (no network)."""
    out = tempfile.mkdtemp(prefix="jlcpcb-audit-demo-")
    try:
        _demo_in(out)
    finally:
        shutil.rmtree(out, ignore_errors=True)


def _demo_in(out):
    proj = os.path.join(REPO_DIR, "demos", "live-demo")
    s = run_audit(proj, out_dir=out)

    with open(os.path.join(out, "bom.csv")) as f:
        assert next(csv.reader(f)) == BOM_HEADER
    with open(os.path.join(out, "cpl.csv")) as f:
        assert next(csv.reader(f)) == CPL_HEADER
    assert s["bom_rows"] == 8, s["bom_rows"]
    assert s["cpl_rows"] == 8, s["cpl_rows"]
    assert s["filtered_orphans"] == 0
    assert s["rotation_adjusted"] == 0 and s["flagged_for_manual"] == []
    assert s["extended_fee_usd"] == 0.0     # live-demo carries no LCSC codes

    # canned fixture: rotation math + orphan parity + fee math
    fix = os.path.join(out, "fixture")
    os.makedirs(os.path.join(fix, "fab"))
    with open(os.path.join(fix, "fab", "bom.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Reference", "Value", "Footprint", "QUANTITY", "LCSC"])
        w.writerow(["U1", "AMS1117-3.3", "Package_TO_SOT_SMD:SOT-23-5", "1", "C100"])
        w.writerow(["U2", "MCU", "Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm", "1", "C200"])
        w.writerow(["U3", "MMBT3904", "Package_TO_SOT_SMD:SOT-23", "1", "C100"])
        w.writerow(["D1", "SS34", "Diode_SMD:D_SMA", "1", ""])
        w.writerow(["J1", "USB-C", "Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12", "1", ""])
        w.writerow(["R1", "1k", "Resistor_SMD:R_0805_2012Metric", "1", ""])
    with open(os.path.join(fix, "fab", "pos.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Ref", "Val", "Package", "PosX", "PosY", "Rot", "Side"])
        w.writerow(["U1", "reg", "SOT-23-5", 0, 0, 0, "top"])
        w.writerow(["U2", "mcu", "QFN-16", 1, 1, 0, "top"])
        w.writerow(["U3", "t", "SOT-23", 2, 2, 350, "top"])
        w.writerow(["D1", "SS34", "D_SMA", 3, 3, 90, "top"])
        w.writerow(["J1", "USB-C", "USB_C", 4, 4, 45, "top"])
        w.writerow(["R1", "1k", "R_0805", 5, 5, 0, "bottom"])
        w.writerow(["TP1", "tp", "TestPoint", 6, 6, 0, "top"])   # orphan

    def canned(code):
        return {"lcsc": code, "basic": code == "C100"}

    s2 = run_audit(fix, out_dir=os.path.join(out, "fixture-out"), enrich_fn=canned)
    assert s2["bom_rows"] == 6 and s2["cpl_rows"] == 6, s2
    assert s2["filtered_orphans"] == 1, s2
    assert s2["filtered_orphan_samples"] == ["TP1"], s2
    assert s2["basic_count"] == 1 and s2["extended_count"] == 1, s2
    assert s2["extended_fee_usd"] == 3.0
    rot = {r["designator"]: r["to"] for r in s2["rotation_adjusted_rows"]}
    assert rot == {"U1": "180.00", "U2": "90.00", "U3": "170.00",
                   "D1": "270.00"}, rot    # 350+180 wraps to 170
    assert [r["designator"] for r in s2["flagged_for_manual"]] == ["J1"]
    with open(os.path.join(out, "fixture-out", "cpl.csv")) as f:
        rows = {r[0]: r for r in csv.reader(f) if r and r[0] != "Designator"}
    assert rows["J1"][4] == "45", rows["J1"]        # manual flag: untouched
    assert rows["U1"][3] == "TopLayer" and rows["R1"][3] == "BottomLayer"
    assert rows["U1"][1].endswith("mm")             # mm units
    with open(os.path.join(out, "fixture-out", "bom.csv")) as f:
        brows = {r[1]: r for r in csv.reader(f) if r and r[1] != "Designator"}
    assert brows["U1"][3] == "C100" and brows["D1"][3] == ""   # LCSC passthrough
    print(json.dumps({
        "demo": "ok",
        "live_demo": {"bom_rows": s["bom_rows"], "cpl_rows": s["cpl_rows"]},
        "fixture": {"rotation_adjusted": s2["rotation_adjusted"],
                    "filtered_orphans": s2["filtered_orphans"],
                    "extended_fee_usd": s2["extended_fee_usd"]}}, indent=2))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "demo":
        demo()
        return common.EXIT_OK
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project_dir",
                    help="KiCad project dir (expects fab/bom.csv + fab/pos.csv)")
    ap.add_argument("--json", action="store_true",
                    help="JSON error format (the audit summary is always JSON)")
    ap.add_argument("--out", help="output dir (default PROJECT_DIR/fab/jlcpcb/)")
    a = ap.parse_args(argv)
    common.set_json(a.json)
    print(json.dumps(run_audit(a.project_dir, a.out), indent=2))
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

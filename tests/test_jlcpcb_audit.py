#!/usr/bin/env python3
"""assert checks for jlcpcb_audit.py (python3 tests/test_jlcpcb_audit.py).

Canned BOM/CPL fixtures only - no network (enrich_fn injected).
"""
import csv
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import jlcpcb_audit as ja  # noqa: E402

BOM_FIXTURE = (
    "Reference,Value,Footprint,QUANTITY,LCSC\n"
    "U1,AMS1117-3.3,Package_TO_SOT_SMD:SOT-23-5,1,C100\n"
    "U2,MCU,Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm,1,C200\n"
    "U3,MMBT3904,Package_TO_SOT_SMD:SOT-23,1,C100\n"     # same code as U1
    "D1,SS34,Diode_SMD:D_SMA,1,\n"
    "J1,USB-C,Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12,1,\n"
    "R1,1k,Resistor_SMD:R_0805_2012Metric,1,\n"
)

CPL_FIXTURE = (
    "Ref,Val,Package,PosX,PosY,Rot,Side\n"
    "U1,reg,SOT-23-5,0,0,0,top\n"
    "U2,mcu,QFN-16,1,1,0,top\n"
    "U3,t,SOT-23,2,2,350,top\n"
    "D1,SS34,D_SMA,3,3,90,top\n"
    "J1,USB-C,USB_C,4,4,45,top\n"
    "R1,1k,R_0805,5,5,0,bottom\n"
    "TP1,tp,TestPoint,6,6,0,top\n"                        # orphan (not in BOM)
)


def write_fixture(tmp):
    proj = os.path.join(tmp, "proj")
    os.makedirs(os.path.join(proj, "fab"))
    with open(os.path.join(proj, "fab", "bom.csv"), "w") as f:
        f.write(BOM_FIXTURE)
    with open(os.path.join(proj, "fab", "pos.csv"), "w") as f:
        f.write(CPL_FIXTURE)
    return proj


def main():
    # rotation family table (offset, manual_flag)
    assert ja.rotation_fix("Package_TO_SOT_SMD:SOT-23-5") == (180.0, False)
    assert ja.rotation_fix("SOT-23") == (180.0, False)
    assert ja.rotation_fix("SOT-23-6") == (180.0, False)
    assert ja.rotation_fix("SOT-223-3") == (180.0, False)
    assert ja.rotation_fix("SOIC-8_3.9x4.9mm_P1.27mm") == (270.0, False)
    assert ja.rotation_fix("SOIC-16") == (270.0, False)
    assert ja.rotation_fix("QFN-16-1EP_3x3mm_P0.5mm") == (90.0, False)
    assert ja.rotation_fix("QFN-32") == (90.0, False)     # all sizes
    assert ja.rotation_fix("Diode_SMD:D_SMA") == (180.0, False)
    assert ja.rotation_fix("D_SMB_Handsoldering") == (180.0, False)
    assert ja.rotation_fix("DO-214AB") == (180.0, False)
    assert ja.rotation_fix("USB_C_Receptacle_HRO_TYPE-C-31-M-12") == (0.0, True)
    assert ja.rotation_fix("R_0805_2012Metric") == (0.0, False)
    assert ja.rotation_fix("") == (0.0, False)
    assert ja.rotation_fix(None) == (0.0, False)

    os.environ.pop("JLCPCB_API_KEY", None)
    assert ja.official_api([]) == "unavailable - approval-gated at api.jlcpcb.com"

    canned = lambda code: {"lcsc": code, "basic": code == "C100"}  # noqa: E731

    with tempfile.TemporaryDirectory() as tmp:
        proj = write_fixture(tmp)
        out = os.path.join(tmp, "out")
        s = ja.run_audit(proj, out_dir=out, enrich_fn=canned)

        # headers exact (JLCPCB upload format)
        with open(os.path.join(out, "bom.csv")) as f:
            assert next(csv.reader(f)) == ja.BOM_HEADER
        with open(os.path.join(out, "cpl.csv")) as f:
            assert next(csv.reader(f)) == ja.CPL_HEADER

        # row counts + orphan parity (CPL ref missing from BOM -> dropped)
        assert s["bom_rows"] == 6, s
        assert s["cpl_rows"] == 6, s
        assert s["filtered_orphans"] == 1, s
        assert s["filtered_orphan_samples"] == ["TP1"], s
        assert s["files_written"] == [os.path.join(out, "bom.csv"),
                                      os.path.join(out, "cpl.csv")]

        # rotation math: offsets applied modulo 360, USB-C untouched
        rot = {r["designator"]: r["to"] for r in s["rotation_adjusted_rows"]}
        assert rot == {"U1": "180.00", "U2": "90.00", "U3": "170.00",
                       "D1": "270.00"}, rot       # 350+180 wraps to 170
        assert s["rotation_adjusted"] == 4
        assert [r["designator"] for r in s["flagged_for_manual"]] == ["J1"]
        with open(os.path.join(out, "cpl.csv")) as f:
            rows = {r[0]: r for r in csv.reader(f) if r and r[0] != "Designator"}
        assert rows["U1"][4] == "180.00" and rows["U3"][4] == "170.00"
        assert rows["J1"][4] == "45", rows["J1"]   # flagged: rotation untouched
        assert rows["R1"][4] == "0", rows["R1"]    # no rule: untouched
        assert "TP1" not in rows

        # mm units + layer normalization to TopLayer/BottomLayer
        assert rows["U1"][1].endswith("mm") and rows["U1"][2].endswith("mm")
        assert rows["U1"][3] == "TopLayer" and rows["R1"][3] == "BottomLayer"

        # LCSC passthrough + basic/extended classification (unique parts)
        with open(os.path.join(out, "bom.csv")) as f:
            brows = {r[1]: r for r in csv.reader(f) if r and r[1] != "Designator"}
        assert brows["U1"][3] == "C100" and brows["U3"][3] == "C100"
        assert brows["D1"][3] == "" and brows["J1"][3] == ""
        assert s["basic_count"] == 1, s            # C100 (counted once)
        assert s["extended_count"] == 1, s         # C200
        assert s["extended_fee_usd"] == 3.0        # 3 USD per unique extended

        # enrichment failure is reported, not fatal
        s3 = ja.run_audit(proj, out_dir=os.path.join(tmp, "out3"),
                          enrich_fn=lambda code: {"lcsc": code,
                                                  "error": "nope"})
        assert s3["basic_count"] == 0 and s3["extended_count"] == 0
        assert len(s3["enrich_errors"]) == 2       # C100, C200

    print("PASS")


if __name__ == "__main__":
    main()

"""PCBWay / NextPCB writers (scripts/netloom/fab_formats.py) against golden files."""
import csv
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
import fab_formats as ff  # noqa: E402

FX = os.path.join(HERE, "fixtures", "fab_formats")
BOM = os.path.join(FX, "bom.csv")
POS = os.path.join(FX, "pos.csv")
UTF8_BOM = b"\xef\xbb\xbf"


def _mount():
    with open(os.path.join(FX, "mount.json")) as f:
        return json.load(f)


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


def _rows(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.reader(f))


@pytest.fixture
def pcbway(tmp_path):
    res = ff.write_pcbway(BOM, POS, _mount(), str(tmp_path))
    return tmp_path, res


@pytest.fixture
def nextpcb(tmp_path):
    res = ff.write_nextpcb(BOM, POS, _mount(), str(tmp_path), "demo")
    return tmp_path, res


@pytest.mark.parametrize("name", ["PCBWay_bom.csv", "PCBWay_positions.csv"])
def test_pcbway_golden(pcbway, name):
    out, _ = pcbway
    assert _bytes(out / name) == _bytes(os.path.join(FX, "golden", name))


@pytest.mark.parametrize("name", ["BOM-demo.csv", "CPL-demo.csv"])
def test_nextpcb_golden(nextpcb, name):
    out, _ = nextpcb
    assert _bytes(out / name) == _bytes(os.path.join(FX, "golden", name))


def test_pcbway_utf8_bom_and_headers(pcbway):
    out, res = pcbway
    for name in ("PCBWay_bom.csv", "PCBWay_positions.csv"):
        assert _bytes(out / name).startswith(UTF8_BOM)
    assert _rows(out / "PCBWay_bom.csv")[0] == [
        "Designator", "Quantity", "Value", "Footprint", "Package", "MPN", "DNP", "Mount_Type"]
    assert _rows(out / "PCBWay_positions.csv")[0] == [
        "pos_x", "pos_y", "rotation", "side", "designator", "mpn", "pack", "footprint",
        "value", "mount_type"]
    assert sorted(os.path.basename(p) for p in res["files"]) == [
        "PCBWay_bom.csv", "PCBWay_positions.csv"]


def test_pcbway_groups_designators(pcbway):
    out, _ = pcbway
    rows = _rows(out / "PCBWay_bom.csv")[1:]
    grouped = [r for r in rows if r[2] == "100nF"]
    assert len(grouped) == 1
    assert grouped[0][0] == "C1, C2" and grouped[0][1] == "2"


def test_pcbway_positions_bottom_and_tht(pcbway):
    out, _ = pcbway
    pos = {r[4]: r for r in _rows(out / "PCBWay_positions.csv")[1:]}
    assert pos["C3"][2] == "30" and pos["C3"][3] == "bottom"
    assert pos["J1"][9] == "tht"
    assert {r[3] for r in pos.values()} <= {"top", "bottom"}
    assert {r[9] for r in pos.values()} <= {"smt", "tht"}
    assert pos["C1"][0] == "10.5" and pos["C1"][1] == "-20.25"  # mm, Y up, untouched


def test_nextpcb_no_utf8_bom_and_headers(nextpcb):
    out, res = nextpcb
    for name in ("BOM-demo.csv", "CPL-demo.csv"):
        assert not _bytes(out / name).startswith(UTF8_BOM)
    assert _rows(out / "BOM-demo.csv")[0] == [
        "Designator", "Quantity", "MPN", "manufacturer", "Package/Footprint",
        "Description", "Procurement Type", "Customer Note"]
    assert _rows(out / "CPL-demo.csv")[0] == [
        "Designator", "Val", "Package", "Mid X", "Mid Y", "Rotation", "Layer"]
    assert sorted(os.path.basename(p) for p in res["files"]) == [
        "BOM-demo.csv", "CPL-demo.csv"]


def test_nextpcb_rotation_and_description(nextpcb):
    out, _ = nextpcb
    cpl = {r[0]: r for r in _rows(out / "CPL-demo.csv")[1:]}
    assert cpl["C3"][5] == "150" and cpl["C3"][6] == "bottom"
    assert cpl["C1"][5] == "90" and cpl["U1"][5] == "180" and cpl["C1"][6] == "top"
    for r in _rows(out / "BOM-demo.csv")[1:]:
        assert r[5] == _value_of(r[0]) and r[6] == "" and r[7] == ""


def _value_of(designators):
    first = designators.split(",")[0].strip()
    return {r[0]: r[1] for r in _rows(POS)[1:]}[first]


def test_missing_mpn_counted_and_empty(pcbway, nextpcb):
    # R1 and J1 have no MPN in the fixture
    assert pcbway[1]["missing_mpn"] == 2
    assert nextpcb[1]["missing_mpn"] == 2
    r1 = [r for r in _rows(pcbway[0] / "PCBWay_bom.csv")[1:] if r[0] == "R1"][0]
    assert r1[5] == ""


def test_unmapped_part_is_smt(tmp_path):
    ff.write_pcbway(BOM, POS, {}, str(tmp_path))
    pos = _rows(tmp_path / "PCBWay_positions.csv")[1:]
    assert {r[9] for r in pos} == {"smt"}

"""Thermal screening estimate: Tj = Ta + P x thetaJA per part.

Pure calculation, no ngspice and no kicad-cli (no subprocess calls).
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import thermal  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "thermal")
NOTE = "screening estimate: θJA is measured on a JEDEC test board"


def _op():
    with open(os.path.join(FIX, "ldo_op.json"), encoding="utf-8") as fh:
        return json.load(fh)


def _row(rows, ref):
    return next(r for r in rows if r["ref"] == ref)


def _one(**kw):
    part = {"ref": "U9", "footprint": "Package_TO_SOT_SMD:SOT-223-3"}
    part.update(kw)
    return thermal.estimate([part])[0]


def test_tj_formula():
    r = _one(power_w=0.51)
    assert r["ta_c"] == 25.0
    assert r["theta_ja"] == 60.0
    assert r["tj_c"] == pytest.approx(55.6, abs=0.1)


def test_sources_and_labels_default():
    r = _one(power_w=0.5)
    assert r["ta_source"] == "default"
    assert r["power_source"] == "entered"
    assert r["theta_ja_source"] == "package default"
    assert r["package"] == "SOT-223"
    assert r["tj_max_c"] == 125.0
    assert r["tj_max_label"] == "typical limit, check the datasheet"
    assert r["note"] == NOTE


def test_entered_ambient_and_theta():
    r = thermal.estimate([{"ref": "U9", "footprint": "X", "power_w": 1.0,
                           "theta_ja": 40.0}], ambient_c=40.0)[0]
    assert r["ta_c"] == 40.0 and r["ta_source"] == "entered"
    assert r["theta_ja_source"] == "entered"
    assert r["tj_c"] == pytest.approx(80.0)


def test_package_lookup_case_insensitive_first_match():
    assert thermal.lookup_package("package_to_sot_smd:sot-223-3")[0] == "SOT-223"
    name, theta = thermal.lookup_package("Package_TO_SOT_SMD:SOT-223-3_TabPin2")
    assert (name, theta) == ("SOT-223", 60.0)
    assert thermal.lookup_package("Foo:Bar") is None


def test_unknown_package_no_theta_no_tj():
    r = thermal.estimate([{"ref": "X1", "footprint": "Foo:Bar", "power_w": 1.0}])[0]
    assert r["theta_ja"] is None and r["tj_c"] is None
    assert "θJA" in r["reason"] and "package" in r["reason"]
    assert r["severity"] == "info"
    assert r["note"] == NOTE


def test_operating_point_wins_over_entered_power():
    parts = [{"ref": "U1", "footprint": "SOT-223", "power_w": 9.0}]
    r = thermal.estimate(parts, op=_op())[0]
    assert r["power_source"] == "operating point"
    assert r["power_w"] == pytest.approx(0.51, abs=0.01)


def test_entered_power_when_op_has_no_part():
    parts = [{"ref": "U7", "footprint": "SOT-223", "power_w": 0.4}]
    r = thermal.estimate(parts, op=_op())[0]
    assert r["power_source"] == "entered" and r["power_w"] == 0.4


def test_no_power_value():
    r = _one()
    assert r["power_w"] is None and r["tj_c"] is None
    assert r["reason"] == "no power value"
    assert r["severity"] == "info"


def test_ldo_fixture_powers():
    board = thermal.parts_from_board(os.path.join(FIX, "ldo", "ldo.kicad_pcb"))
    rows = thermal.estimate(board, op=_op())
    u1 = _row(rows, "U1")
    assert u1["power_w"] == pytest.approx(0.51, abs=0.01)
    assert u1["power_source"] == "operating point"
    assert u1["tj_c"] == pytest.approx(25 + u1["power_w"] * 60, abs=0.1)
    r1 = _row(rows, "R1")
    assert r1["power_w"] == pytest.approx(1.0, abs=0.02)
    assert r1["power_source"] == "operating point"
    j1 = _row(rows, "J1")
    assert j1["tj_c"] is None and j1["reason"] == "no power value"


def test_fixture_board_footprint_finds_sot223():
    board = thermal.parts_from_board(os.path.join(FIX, "ldo", "ldo.kicad_pcb"))
    assert sorted(p["ref"] for p in board) == ["J1", "R1", "U1"]
    u1 = next(p for p in board if p["ref"] == "U1")
    assert thermal.lookup_package(u1["footprint"]) == ("SOT-223", 60.0)


def test_severity_levels():
    # Ta 25, theta 60: P 1.0 -> 85 (info), 1.1 -> 91 (warning), 1.7 -> 127 (error)
    assert _one(power_w=1.0)["severity"] == "info"
    assert _one(power_w=1.1)["severity"] == "warning"
    assert _one(power_w=1.7)["severity"] == "error"
    # exactly at Tj max is an error
    assert _one(power_w=100 / 60)["severity"] == "error"


def test_ambient_zero_is_entered():
    r = _one(power_w=0.1)
    r0 = thermal.estimate([{"ref": "U9", "footprint": "SOT-223", "power_w": 0.1}],
                          ambient_c=0)[0]
    assert r0["ta_c"] == 0.0 and r0["ta_source"] == "entered"
    assert r["ta_source"] == "default"


def test_module_has_mit_notice():
    src = open(os.path.join(ROOT, "scripts", "netloom", "thermal.py"), encoding="utf-8").read()
    assert "MIT License" in src and "kicad-happy" in src
    assert "analyze_thermal.py" in src
    assert "subprocess" not in src

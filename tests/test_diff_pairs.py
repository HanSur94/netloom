"""Differential-pair detection from net names, and the usb_pair fixture."""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import board_setup  # noqa: E402
import diff_pairs  # noqa: E402
from netloomcore.board import document as board_document  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "usb_pair")
PCB = os.path.join(FIX, "usb_pair.kicad_pcb")


def pairs(names):
    return [(p["base"], p["positive"], p["negative"]) for p in diff_pairs.detect(names)]


def _text():
    with open(PCB, encoding="utf-8") as fh:
        return fh.read()


def test_underscore_suffix():
    assert pairs(["X_P", "X_N"]) == [("X", "X_P", "X_N")]


def test_bare_p_n_suffix():
    assert pairs(["XP", "XN"]) == [("X", "XP", "XN")]


def test_plus_minus_suffix():
    assert pairs(["A+", "A-"]) == [("A", "A+", "A-")]


def test_case_insensitive_reports_actual_names():
    assert pairs(["clk_p", "CLK_n"]) == [("clk", "clk_p", "CLK_n")]
    assert pairs(["dp", "DN"]) == [("d", "dp", "DN")]


def test_missing_partner_not_reported():
    assert pairs(["CLK_P"]) == []
    assert pairs(["D+"]) == []
    assert pairs(["CLK_P", "CLK_X"]) == []
    assert pairs(["A_P", "B_N"]) == []


def test_unrelated_nets():
    assert pairs(["GND", "VCC", "+3V3", "Net-(R1-Pad1)"]) == []
    assert pairs([]) == []


def test_hierarchical_path_kept_in_base():
    assert pairs(["/sub/CLK_P", "/sub/CLK_N"]) == [("/sub/CLK", "/sub/CLK_P", "/sub/CLK_N")]
    assert pairs(["/a/CLK_P", "/b/CLK_N"]) == []


def test_sorted_and_deterministic():
    names = ["Z_N", "Z_P", "A+", "A-", "M_N", "M_P"]
    assert [p[0] for p in pairs(names)] == ["A", "M", "Z"]
    assert pairs(names) == pairs(list(reversed(names)))


def test_each_net_in_at_most_one_pair():
    # X_P/X_N also fit the bare P/N rule (base "X_"); the _P/_N rule wins.
    out = diff_pairs.detect(["X_P", "X_N", "XP", "XN"])
    members = [m for p in out for m in (p["positive"], p["negative"])]
    assert len(members) == len(set(members))
    assert ("X", "X_P", "X_N") in pairs(["X_P", "X_N", "XP", "XN"])


def test_duplicate_names_ignored():
    assert pairs(["X_P", "X_P", "X_N"]) == [("X", "X_P", "X_N")]


def test_fixture_detects_usb_pair():
    nets = sorted(set(re.findall(r'\(net [1-9]\d* "([^"]+)"\)', _text())))
    assert pairs(nets) == [("USB_D", "USB_D+", "USB_D-")]


def test_fixture_nets_on_connector_and_ic():
    parts = re.split(r"\n\t\(footprint ", _text())[1:]
    assert len(parts) >= 2
    for fp in parts:
        for net in ("USB_D+", "USB_D-"):
            assert re.search(r'\(net \d+ "%s"\)' % re.escape(net), fp)


def test_fixture_loads_in_board_readers():
    assert board_document.load_document(PCB)[0] is not None
    out = board_setup.read(PCB)
    cls = {c["name"]: c for c in out["classes"]}
    assert cls["USB"]["diff_pair_gap"] == 0.15
    assert cls["USB"]["diff_pair_width"] == 0.2
    assert sorted(cls["USB"]["nets"]) == ["USB_D+", "USB_D-"]

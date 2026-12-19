"""netloomcore schematic model: resolve + connectivity against kicad-cli (phase 1).

The netlist oracle is the main guard: for every sample schematic, netloomcore's
nets (as sets of (ref, pin)) and their names must equal what
`kicad-cli sch export netlist --format kicadxml` reports. samples/orient
exercises all 12 rotation x mirror combinations, multi-unit parts and a
De Morgan body style (see samples/generators/gen_orient.py).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from netloomcore import geom, sexpr  # noqa: E402
from netloomcore.schematic import document, load  # noqa: E402
from netloomcore.schematic.resolve import text_frame  # noqa: E402

SAMPLES = [
    "samples/rc_led/rc_led.kicad_sch",
    "samples/broken/erc_fail.kicad_sch",
    "samples/orient/orient.kicad_sch",
]


def kicad_cli():
    return os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli")


def kicad_nets(path):
    # Self-cleaning: other test files import this helper, so no fixture here can cover it.
    with tempfile.TemporaryDirectory(prefix="netloomcore-net-") as tmp:
        out = os.path.join(tmp, "net.xml")
        proc = subprocess.run([kicad_cli(), "sch", "export", "netlist", "--format",
                               "kicadxml", "-o", out, path], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr[-400:]
        root = ET.parse(out).getroot()
    nets = {}
    for net in root.iter("net"):
        group = frozenset((n.get("ref"), n.get("pin")) for n in net.iter("node")
                          if not n.get("ref").startswith("#"))
        if group:
            nets[group] = net.get("name")
    return nets


def our_nets(doc):
    nets = {}
    for net in doc["nets"]:
        group = frozenset((r, p) for r, p in net["pins"] if not r.startswith("#"))
        if group:
            nets[group] = net["name"]
    return nets


@pytest.mark.skipif(not kicad_cli(), reason="kicad-cli missing")
@pytest.mark.parametrize("rel", SAMPLES)
def test_nets_match_kicad(rel):
    path = os.path.join(ROOT, rel)
    doc, _ = document.load_document(path)
    ours, theirs = our_nets(doc), kicad_nets(path)
    assert set(ours) == set(theirs), (
        "only ours: %s\nonly kicad: %s" % (
            [sorted(g) for g in set(ours) - set(theirs)][:5],
            [sorted(g) for g in set(theirs) - set(ours)][:5]))
    wrong = {theirs[g]: ours[g] for g in theirs if ours[g] != theirs[g]}
    assert not wrong, wrong


def test_orient_fixture_pins_on_labels():
    """Independent of kicad-cli: every visible pin has its label on it."""
    doc, _ = document.load_document(os.path.join(ROOT, SAMPLES[2]))
    anchors = {(lab["text"]): tuple(lab["at"]) for lab in doc["labels"]}
    checked = 0
    for sym in doc["symbols"]:
        for pin in sym["pins"]:
            if pin["hidden"]:
                continue
            assert anchors["%s_%s" % (sym["ref"], pin["number"])] == tuple(pin["at"])
            checked += 1
    assert checked >= 200


def test_document_is_json_and_complete():
    doc, sch = document.load_document(os.path.join(ROOT, SAMPLES[0]))
    json.dumps(doc)
    assert doc["version"] == 1 and len(doc["rev"]) == 40
    r1 = next(s for s in doc["symbols"] if s["ref"] == "R1")
    assert r1["graphics"] and len(r1["pins"]) == 2
    assert all(p["net"] is not None for p in r1["pins"])
    assert {w["net"] for w in doc["wires"]} - {None}
    assert doc["bbox"][0] < r1["bbox"][0] and doc["bbox"][2] > r1["bbox"][2]


def test_resistor_pins_follow_rotation():
    # Device:R pin 1 sits at library (0, 3.81): above the body at 0 deg,
    # left at 90 (CCW), below at 180, right at 270.
    text = open(os.path.join(ROOT, SAMPLES[0]), encoding="utf-8").read()
    sch = load.load_text(text)
    lib = sch.lib_symbols["Device:R"]
    from netloomcore.schematic.model import SymbolInstance
    from netloomcore.schematic.resolve import resolve_symbol
    want = {0: (0, -3.81), 90: (-3.81, 0), 180: (0, 3.81), 270: (3.81, 0)}
    for rot, off in want.items():
        sym = SymbolInstance(uuid="u", lib_id="Device:R", lib_name=None, at=(10, 10),
                             rot=rot, mirror=None, unit=1, style=1, reference="R",
                             fields=[])
        pin1 = next(p for p in resolve_symbol(sym, lib)["pins"] if p["number"] == "1")
        assert pin1["at"] == [round(10 + off[0], 4), round(10 + off[1], 4)], rot


def test_text_frame_keeps_text_readable():
    m90 = geom.symbol_matrix(90, None)
    # a horizontal, left-justified field on a symbol turned 90 deg reads
    # vertically and still starts at its anchor
    assert text_frame(0, m90, "left", "bottom") == (90, "left", "bottom")
    # a vertical field on a symbol turned 90 deg becomes horizontal and its
    # box now grows to the left
    assert text_frame(90, m90, "left", "center") == (0, "right", "center")
    m180 = geom.symbol_matrix(180, None)
    assert text_frame(0, m180, "left", "top") == (0, "right", "bottom")
    my = geom.symbol_matrix(0, "y")
    assert text_frame(0, my, "left", "center") == (0, "right", "center")


def test_old_format_flags():
    text = """(kicad_sch (version 20231120) (generator eeschema) (uuid "r")
      (paper "A4")
      (lib_symbols
        (symbol "power:GND" (power) (pin_names (offset 0) hide)
          (property "Reference" "#PWR" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
          (symbol "GND_1_1"
            (pin power_in line (at 0 0 270) (length 0) hide
              (name "GND" (effects (font (size 1.27 1.27))))
              (number "1" (effects (font (size 1.27 1.27))))))))
      (symbol (lib_id "power:GND") (at 10 10 0) (unit 1) (uuid "s")
        (property "Reference" "#PWR01" (at 10 10 0) (effects (font (size 1.27 1.27)) hide))
        (property "Value" "GND" (at 10 14 0) (effects (font (size 1.27 1.27))))))"""
    sch = load.load_text(text)
    lib = sch.lib_symbols["power:GND"]
    assert lib.power and lib.pin_names_hidden and lib.pins[0].hidden
    ref = sch.symbols[0].field("Reference")
    assert ref.hidden and not sch.symbols[0].field("Value").hidden
    doc = document.build(sch)
    assert doc["symbols"][0]["power"]
    assert doc["nets"][0]["name"] == "GND"


def test_extends_draws_parent_body():
    text = """(kicad_sch (version 20250114) (generator "eeschema") (uuid "r") (paper "A4")
      (lib_symbols
        (symbol "L:BASE"
          (symbol "BASE_1_1"
            (rectangle (start -1 -1) (end 1 1) (stroke (width 0)) (fill (type none)))
            (pin passive line (at -2.54 0 0) (length 1.54)
              (name "A" (effects (font (size 1 1)))) (number "1" (effects (font (size 1 1)))))))
        (symbol "L:CHILD" (extends "BASE")))
      (symbol (lib_id "L:CHILD") (at 0 0 0) (unit 1) (uuid "s")
        (property "Reference" "X1" (at 0 0 0) (effects (font (size 1 1))))))"""
    doc = document.build(load.load_text(text))
    sym = doc["symbols"][0]
    assert not sym["missing"] and sym["graphics"][0]["t"] == "rect"
    assert sym["pins"][0]["at"] == [-2.54, 0]


def test_sexpr_shim_reexports():
    sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
    import kicad_sexpr
    assert kicad_sexpr.parse is sexpr.parse and kicad_sexpr.dumps_sch is sexpr.dumps_sch
    assert sexpr.unescape('a\\"b\\\\c') == 'a"b\\c'

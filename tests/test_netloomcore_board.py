"""netloomcore board model: geometry + ratsnest against KiCad.

Oracles:
  * airwires == the number of "unconnected items" kicad-cli's DRC reports,
    on the samples and after edits that break / move connections;
  * pad positions == pcb_model's (an independent reader of the same file).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import pcb_model  # noqa: E402
from netloomcore.board import document, load  # noqa: E402
from netloomcore.board import shapes  # noqa: E402

BOARDS = ["samples/rc_led/rc_led.kicad_pcb", "samples/broken/drc_fail.kicad_pcb"]


_TMP_DIRS = []


def _mkdtemp(prefix):
    """mkdtemp whose result is removed after the test, even when it fails."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TMP_DIRS.append(d)
    return d


@pytest.fixture(autouse=True)
def _remove_tmp_dirs():
    yield
    while _TMP_DIRS:
        shutil.rmtree(_TMP_DIRS.pop(), ignore_errors=True)


def kicad_cli():
    return os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli")


def kicad_unconnected(path):
    out = os.path.join(_mkdtemp("netloomcore-drc-"), "drc.json")
    subprocess.run([kicad_cli(), "pcb", "drc", "--format", "json", "-o", out, path],
                   capture_output=True, text=True, timeout=300)
    with open(out, encoding="utf-8") as fh:
        return len(json.load(fh).get("unconnected_items", []))


def scratch_board(rel="samples/rc_led"):
    d = _mkdtemp("netloomcore-board-")
    for name in os.listdir(os.path.join(ROOT, rel)):
        if os.path.isfile(os.path.join(ROOT, rel, name)):    # not a stray .netloom/ state dir
            shutil.copy(os.path.join(ROOT, rel, name), d)
    return d, os.path.join(d, "rc_led.kicad_pcb")


@pytest.mark.skipif(not kicad_cli(), reason="kicad-cli missing")
@pytest.mark.parametrize("rel", BOARDS)
def test_airwires_match_kicad(rel):
    path = os.path.join(ROOT, rel)
    doc, _ = document.load_document(path)
    assert doc["unrouted"] == kicad_unconnected(path)


@pytest.mark.skipif(not kicad_cli(), reason="kicad-cli missing")
def test_airwires_follow_edits():
    d, pcb = scratch_board()
    model = pcb_model.PcbModel.load(pcb, project=d)
    doc, _ = document.load_document(pcb)
    # cut one GND track: the ratsnest must show exactly what DRC sees
    gnd = [t for t in doc["tracks"] if t["net"] == "GND"]
    model.delete_items([gnd[0]["uuid"]])
    doc, _ = document.load_document(pcb)
    assert doc["unrouted"] >= 1
    assert doc["unrouted"] == kicad_unconnected(pcb)
    assert {w["net"] for w in doc["ratsnest"]} == {"GND"}
    # and moving a footprint off its tracks
    c1 = next(f for f in doc["footprints"] if f["ref"] == "C1")
    model.move_footprint(c1["uuid"], [c1["at"][0] + 6, c1["at"][1] + 4])
    doc, _ = document.load_document(pcb)
    assert doc["unrouted"] == kicad_unconnected(pcb)


def test_pad_positions_match_pcb_model():
    for rel in BOARDS:
        path = os.path.join(ROOT, rel)
        doc, _ = document.load_document(path)
        ours = {p["uuid"]: p["at"] for f in doc["footprints"] for p in f["pads"]}
        theirs = {p["uuid"]: p["at"] for p in pcb_model.PcbModel.load(path).items()["pads"]}
        assert ours.keys() == theirs.keys()
        for u, at in ours.items():
            assert at == pytest.approx(theirs[u], abs=1e-4), u


def test_rotated_footprint_geometry():
    # local (1, 0) turned 90 deg CCW on screen (Y down) points up
    assert shapes.rotate((1, 0), 90) == pytest.approx((0, -1))
    assert shapes.place((10, 10), 180, (1, 2)) == pytest.approx((9, 8))
    rr = shapes.pad_outline("roundrect", (2, 1), 0.25)
    xs = [p[0] for p in rr]
    ys = [p[1] for p in rr]
    assert min(xs) == pytest.approx(-1) and max(ys) == pytest.approx(0.5)
    assert shapes.pad_outline("circle", (1, 1)) is None


def test_document_shape():
    doc, board = document.load_document(os.path.join(ROOT, BOARDS[0]))
    json.dumps(doc)
    assert doc["kind"] == "pcb" and doc["copper"] == ["F.Cu", "B.Cu"]
    assert doc["outline_bbox"] and len(doc["footprints"]) == 4
    j1 = next(f for f in doc["footprints"] if f["ref"] == "J1")
    assert any(p["type"] == "thru_hole" and p["drill"] for p in j1["pads"])
    assert {t["field"] for t in j1["texts"]} >= {"Reference"}
    assert set(doc["nets"]) == {"+3V3", "GND", "LED_A"}


def test_aux_origin_is_read_from_setup():
    path = os.path.join(ROOT, BOARDS[0])
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    assert load.load_text(text).aux_origin == (0.0, 0.0)
    text = text.replace("\t(setup\n", "\t(setup\n\t\t(aux_axis_origin 10.5 -2)\n", 1)
    assert document.build(load.load_text(text))["aux_origin"] == [10.5, -2]


def test_legacy_module_and_zone_fill_parsing():
    text = """(kicad_pcb (version 20171130) (host pcbnew 5)
      (layers (0 F.Cu signal) (31 B.Cu signal) (44 Edge.Cuts user))
      (net 0 "") (net 1 GND)
      (module R (layer F.Cu) (tstamp 1) (at 10 10 90)
        (fp_text reference R1 (at 0 -2) (layer F.SilkS) (effects (font (size 1 1) (thickness 0.15))))
        (pad 1 smd rect (at -1 0 90) (size 1 1) (layers F.Cu) (net 1 GND))
        (pad 2 smd rect (at 1 0 90) (size 1 1) (layers F.Cu) (net 1 GND)))
      (zone (net 1) (net_name GND) (layer F.Cu) (tstamp 2)
        (polygon (pts (xy 0 0) (xy 20 0) (xy 20 20) (xy 0 20)))
        (filled_polygon (pts (xy 0 0) (xy 20 0) (xy 20 20) (xy 0 20)))))"""
    board = load.load_text(text)
    doc = document.build(board)
    fp = doc["footprints"][0]
    assert fp["ref"] == "R1"
    # pad 1 at local (-1, 0) on a footprint turned 90 deg CCW lands below it (Y down)
    assert fp["pads"][0]["at"] == pytest.approx([10, 11])
    # both pads sit in the GND fill: one island, no airwire
    assert doc["unrouted"] == 0

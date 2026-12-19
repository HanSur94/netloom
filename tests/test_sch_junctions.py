"""Junction upkeep after schematic edits (sch_model.SchModel.edit).

eeschema's rule (SCH_SCREEN::IsExplicitJunctionNeeded): at a point, count the
distinct directions in which wire ends leave it, one per pin, two per wire
running through it; three or more need a junction. Like eeschema's cleanup
after an edit, only points whose need the edit changed are touched, so the
rest of a sheet — including spots KiCad itself left without a junction —
comes through byte for byte.
"""

import os
import re
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_commands as vc  # noqa: E402
from netloomcore.schematic import document as sd  # noqa: E402

SHEETS = ["samples/rc_led/rc_led.kicad_sch", "samples/broken/erc_fail.kicad_sch",
          "demos/live-demo/rc_led.kicad_sch"]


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


def copy(rel):
    d = _mkdtemp("junctions-")
    path = os.path.join(d, os.path.basename(rel))
    shutil.copy(os.path.join(ROOT, rel), path)
    return d, path


def junctions(path):
    return sorted(tuple(j["at"]) for j in sd.load_document(path)[0]["junctions"])


@pytest.mark.parametrize("rel", SHEETS)
def test_an_unrelated_edit_leaves_every_junction_alone(rel):
    d, path = copy(rel)
    before = junctions(path)
    sym = next(s for s in sd.load_document(path)[0]["symbols"] if not s["power"])
    vc.apply("sch", path, d, [{"op": "set-fields", "uuid": sym["uuid"], "fields": {"Note": "x"}}])
    assert junctions(path) == before


def test_a_junction_kicad_left_out_stays_out():
    # three wire ends meet at (60, 60) without a junction (as in a sheet KiCad
    # saved that way); editing elsewhere must not "fix" it
    d, path = copy("samples/rc_led/rc_led.kicad_sch")
    text = open(path, encoding="utf-8").read()
    wires = "".join('\t(wire (pts (xy 60 60) (xy %s)) (stroke (width 0) (type default)) (uuid "%s"))\n' % (end, u)
                    for end, u in (("50 60", "a0000000-0000-4000-8000-000000000001"),
                                   ("70 60", "a0000000-0000-4000-8000-000000000002"),
                                   ("60 70", "a0000000-0000-4000-8000-000000000003")))
    text = re.sub(r"\n\t\(sheet_instances", "\n" + wires + "\t(sheet_instances", text, count=1)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    assert (60.0, 60.0) not in junctions(path)
    sym = next(s for s in sd.load_document(path)[0]["symbols"] if s["ref"] == "R1")
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [sym["uuid"]], "dx": 0, "dy": 0},
                              {"op": "set-fields", "uuid": sym["uuid"], "fields": {"Note": "x"}}])
    assert (60.0, 60.0) not in junctions(path)


def test_three_wire_ends_meeting_get_a_junction_and_lose_it_again():
    d, path = copy("samples/rc_led/rc_led.kicad_sch")
    original = open(path, encoding="utf-8").read()
    for end in ([150, 150], [170, 150]):
        vc.apply("sch", path, d, [{"op": "add-wire", "points": [[160, 150], end]}])
    assert (160.0, 150.0) not in junctions(path)          # two ends in a line: no junction
    vc.apply("sch", path, d, [{"op": "add-wire", "points": [[160, 150], [160, 160]]}])
    assert (160.0, 150.0) in junctions(path)              # a third direction: eeschema adds one
    stub = next(w for w in sd.load_document(path)[0]["wires"] if w["pts"] == [[160, 150], [160, 160]])
    vc.apply("sch", path, d, [{"op": "delete", "uuids": [stub["uuid"]]}])
    assert (160.0, 150.0) not in junctions(path)
    for _ in range(4):
        vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == original


def test_a_pin_landing_on_a_wire_gets_a_junction():
    d, path = copy("samples/rc_led/rc_led.kicad_sch")
    doc = sd.load_document(path)[0]
    r1 = next(s for s in doc["symbols"] if s["ref"] == "R1")
    pin = r1["pins"][0]["at"]
    # a wire running straight through where R1's first pin will be after a 30 mm move
    target = [pin[0] + 30, pin[1]]
    vc.apply("sch", path, d, [{"op": "add-wire", "points": [[target[0] - 5, target[1]], [target[0] + 5, target[1]]]}])
    assert tuple(target) not in junctions(path)
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [r1["uuid"]], "dx": 30, "dy": 0}])
    assert tuple(target) in junctions(path)

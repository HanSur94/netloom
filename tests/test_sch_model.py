"""Assert tests for scripts/netloom/sch_model.py (v5 M2 hybrid engine).

Covers the schematic edit ops (place/move/rotate/delete symbols, power and
ground symbols, wires, net labels, no-connects), ghost diffs (added/removed/
changed with old+new coords), the undo/redo stack (in-memory +
.netloom/workflow/edit-undo.jsonl), write-back round-trip stability on
samples/rc_led copies, and the write-back validation hooks
(kicad_file_summary + kicad-cli must accept the written file).

Run: python3 tests/test_sch_model.py
"""

import json
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import sch_model  # noqa: E402
from edit_session import validate_file  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "samples", "rc_led")
FIXTURES = ("rc_led.kicad_sch", "rc_led.kicad_pro", "fp-lib-table",
            "sym-lib-table")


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


def scratch():
    proj = _mkdtemp("sch-model-")
    for name in FIXTURES:
        shutil.copyfile(os.path.join(SAMPLE, name), os.path.join(proj, name))
    return proj, os.path.join(proj, "rc_led.kicad_sch")


def label_by(items, text):
    return next(l for l in items["labels"] if l["text"] == text)


def test_roundtrip_and_noop_save():
    proj, sch = scratch()
    raw = open(sch, encoding="utf-8").read()
    m = sch_model.SchModel.load(sch)
    assert m.dumps() == raw, "parse->dumps must be byte-stable"
    assert not m.dirty
    it = m.items()
    assert len(it["symbols"]) == 8 and len(it["wires"]) == 7
    assert label_by(it, "LED_A")
    assert m.save() is None
    assert open(sch, encoding="utf-8").read() == raw


def test_ops_and_ghosts():
    proj, sch = scratch()
    raw = open(sch, encoding="utf-8").read()
    m = sch_model.SchModel.load(sch, session="s-ops")

    # place a symbol (pins picked up from the Device:R lib entry)
    m.clear_ghost()
    m.place_symbol("Device:R", (63.5, 55.88), reference="R9", value="1k")
    g = m.ghost_diff()
    assert [e["kind"] for e in g["added"]] == ["symbol"]
    assert g["added"][0]["new"]["lib_id"] == "Device:R"
    assert g["added"][0]["new"]["at"] == [63.5, 55.88]
    sym = next(s for s in m.items()["symbols"] if s["reference"] == "R9")
    assert sym["value"] == "1k"

    # move + rotate: ghost carries old and new coordinates
    m.clear_ghost()
    m.move_symbol(sym["uuid"], to=(60, 50))
    g = m.ghost_diff()["changed"]
    assert g[0]["old"]["at"] == [63.5, 55.88]
    assert g[0]["new"]["at"] == [60.0, 50.0]
    m.clear_ghost()
    m.rotate_symbol(sym["uuid"], 90)
    g = m.ghost_diff()["changed"]
    assert g[0]["old"]["rot"] == 0.0 and g[0]["new"]["rot"] == 90.0

    # power/ground symbol
    m.place_power_symbol("GND", (40, 40))
    pwr = next(s for s in m.items()["symbols"] if s["at"] == [40.0, 40.0])
    assert pwr["lib_id"] == "power:GND" and pwr["value"] == "GND"
    assert pwr["reference"].startswith("#PWR") and "?" not in pwr["reference"]

    # wire draw + delete
    m.clear_ghost()
    m.draw_wire((10, 10), (10, 20))
    g = m.ghost_diff()["added"]
    assert g[0]["kind"] == "wire"
    assert g[0]["new"]["points"] == [[10.0, 10.0], [10.0, 20.0]]
    wire = next(w for w in m.items()["wires"]
                if w["start"] == [10.0, 10.0])
    m.clear_ghost()
    m.delete_wire(wire["uuid"])
    assert m.ghost_diff()["removed"][0]["kind"] == "wire"

    # net labels: add + rename (ghost keeps the old text)
    m.add_net_label("NETX", (30, 30))
    lab = label_by(m.items(), "NETX")
    m.clear_ghost()
    m.rename_net_label(lab["uuid"], "NETX_RENAMED")
    g = m.ghost_diff()["changed"]
    assert g[0]["old"]["text"] == "NETX"
    assert g[0]["new"]["text"] == "NETX_RENAMED"
    old = label_by(m.items(), "LED_A")
    m.rename_net_label(old["uuid"], "LED_A_RENAMED")
    assert label_by(m.items(), "LED_A_RENAMED")

    # no-connect flag
    m.clear_ghost()
    m.add_no_connect((50, 50))
    nc = m.items()["no_connects"][0]
    assert m.ghost_diff()["added"][0]["new"]["at"] == [50.0, 50.0]
    m.clear_ghost()
    m.delete_no_connect(nc["uuid"])
    assert m.ghost_diff()["removed"][0]["old"]["at"] == [50.0, 50.0]

    # delete the placed symbol
    m.clear_ghost()
    m.delete_symbol(sym["uuid"])
    assert m.ghost_diff()["removed"][0]["kind"] == "symbol"
    assert not [s for s in m.items()["symbols"] if s["reference"] == "R9"]

    # full undo cycle restores the original bytes
    while m.undo(save=False) is not None:
        pass
    m.save()
    assert open(sch, encoding="utf-8").read() == raw, "undo must be byte-exact"
    assert not m.dirty


def test_undo_redo_ledger():
    proj, sch = scratch()
    raw = open(sch, encoding="utf-8").read()
    m = sch_model.SchModel.load(sch, session="s1")
    m.place_symbol("Device:R", (63.5, 55.88), reference="R9", value="1k")
    m.draw_wire((10, 10), (10, 20))
    m.add_no_connect((50, 50))
    edited = open(sch, encoding="utf-8").read()
    assert edited != raw

    # undo/redo survive a fresh model instance (page reload)
    m2 = sch_model.SchModel.load(sch)
    assert m2.session == "s1", "omitted session continues the active one"
    for seq in (3, 2, 1):
        assert m2.undo()["seq"] == seq
    assert m2.undo() is None
    assert open(sch, encoding="utf-8").read() == raw
    for seq in (1, 2, 3):
        assert m2.redo()["seq"] == seq
    assert m2.redo() is None
    assert open(sch, encoding="utf-8").read() == edited

    # a new edit drops the undone tail (classic redo stack)
    m2.undo()
    m2.undo()
    assert m2.add_net_label("TAIL", (20, 20)) == 2
    assert m2.redo() is None

    ledger = os.path.join(proj, ".netloom", "workflow", "edit-undo.jsonl")
    rows = [json.loads(x) for x in open(ledger, encoding="utf-8") if x.strip()]
    assert rows and all("forward" in r and "inverse" in r and "undone" in r
                        for r in rows)
    assert all(r["target"] == "rc_led.kicad_sch" for r in rows)


def test_roundtrip_stability():
    proj, sch = scratch()
    raw = open(sch, encoding="utf-8").read()
    m = sch_model.SchModel.load(sch, session="s-rt")
    m.place_symbol("Device:R", (63.5, 55.88), reference="R9", value="1k")
    sym = next(s for s in m.items()["symbols"] if s["reference"] == "R9")
    m.move_symbol(sym["uuid"], dx=2, dy=2)
    m.rotate_symbol(sym["uuid"], 180)
    before = m.items()
    m.save()
    # load -> edit -> save -> load is stable
    m2 = sch_model.SchModel.load(sch)
    assert m2.dumps() == open(sch, encoding="utf-8").read(), \
        "a written schematic must stay byte-stable"
    assert m2.items() == before, "geometry must survive the write-back"
    # and the whole cycle unwinds to the exact original bytes
    while m2.undo(save=False) is not None:
        pass
    m2.save()
    assert open(sch, encoding="utf-8").read() == raw


def test_validation_hooks():
    proj, sch = scratch()
    m = sch_model.SchModel.load(sch, session="s-val")
    m.place_symbol("Device:R", (63.5, 55.88), reference="R9", value="1k")
    m.save(validate=True)                  # raises when either check fails
    report = validate_file(sch)
    if report["summary"] == "kiutils missing":
        import pytest
        pytest.skip("NETLOOM_PYTHON venv (skidl+kiutils) not installed")
    assert report["summary"] == "ok", report
    if report["kicad_cli"] not in (None, "kicad-cli missing"):
        assert report["kicad_cli"] == "ok", report


def main():
    test_roundtrip_and_noop_save()
    test_ops_and_ghosts()
    test_undo_redo_ledger()
    test_roundtrip_stability()
    test_validation_hooks()
    print("PASS")


if __name__ == "__main__":
    main()

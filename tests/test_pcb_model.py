"""Assert tests for scripts/netloom/pcb_model.py (v5 M2 hybrid engine).

Covers the model edit ops, ghost diffs (added/removed/changed with old+new
coords), the undo/redo stack (in-memory + .netloom/workflow/edit-undo.jsonl),
session .bak semantics, write-back round-trip stability on samples/rc_led
copies, and the write-back validation hooks (kicad_file_summary + kicad-cli,
DRC results identical before/after a no-op save).

Run: python3 tests/test_pcb_model.py
"""

import common
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import pcb_model  # noqa: E402
from edit_session import validate_file  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDA = os.path.join(ROOT, "scripts", "netloom")
SAMPLE = os.path.join(ROOT, "samples", "rc_led")
ZONE_SAMPLE = os.path.join(ROOT, "samples", "rc_led_zone")
BROKEN = os.path.join(ROOT, "samples", "broken")
FIXTURES = ("rc_led.kicad_pcb", "rc_led.kicad_pro", "fp-lib-table",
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
    proj = _mkdtemp("pcb-model-")
    for name in FIXTURES:
        shutil.copyfile(os.path.join(SAMPLE, name), os.path.join(proj, name))
    return proj, os.path.join(proj, "rc_led.kicad_pcb")


# *.kicad_prl is gitignored (KiCad writes it), so it is not part of the fixture.
ZONE_FIXTURES = ("rc_led_zone.kicad_pcb", "rc_led_zone.kicad_pro",
                 "fp-lib-table", "sym-lib-table")


def zoned_scratch():
    proj = _mkdtemp("pcb-model-zone-")
    for name in ZONE_FIXTURES:
        src = os.path.join(ZONE_SAMPLE, name)
        # *.kicad_prl is gitignored local UI state: absent in a fresh checkout
        if name.endswith(".kicad_prl") and not os.path.exists(src):
            continue
        shutil.copyfile(src, os.path.join(proj, name))
    return proj, os.path.join(proj, "rc_led_zone.kicad_pcb")


def test_items_see_zones_graphics_and_texts():
    """Phase-5 S1: the agent's item list carries zones (with keep-out flags),
    graphics and texts; deleting a zone leaves a truthful ghost diff."""
    proj, pcb = zoned_scratch()
    m = pcb_model.PcbModel.load(pcb, session="s-shapes")
    it = m.items()
    ko = [z for z in it["zones"] if z["keepout"]]
    pour = [z for z in it["zones"] if not z["keepout"]]
    assert len(ko) == 1 and len(pour) == 1
    assert ko[0]["flags"] == {"tracks": True, "vias": True, "pads": False,
                              "copperpour": True, "footprints": False}
    assert ko[0]["fills"] == [] and pour[0]["fills"]
    assert pour[0]["net"] == "GND"
    assert any(g["kind"] == "gr_rect" and g["pts"] for g in it["graphics"])
    m.apply_ops([{"kind": "delete", "uuids": [ko[0]["uuid"]]}])
    removed = m.ghost_diff()["removed"]
    assert removed and removed[0]["old"]["keepout"] is True
    assert removed[0]["old"]["outline"]


def seg_by(items, start):
    return next(s for s in items["segments"] if s["start"] == start)


def drc(board):
    proc = subprocess.run(
        [sys.executable, os.path.join(EDA, "kicad_drc.py"), board, "--json"],
        capture_output=True, text=True)
    if proc.returncode == 4:
        return None                        # kicad-cli missing: skip
    data = json.loads(proc.stdout)
    return sorted((v["type"], v.get("description", ""))
                  for v in data["violations"])


def test_roundtrip_and_noop_save():
    proj, pcb = scratch()
    raw = open(pcb, encoding="utf-8").read()
    m = pcb_model.PcbModel.load(pcb)
    assert m.dumps() == raw, "parse->dumps must be byte-stable"
    assert not m.dirty
    it = m.items()
    assert len(it["segments"]) == 8 and len(it["pads"]) == 8
    assert {n["name"] for n in it["nets"]} >= {"GND", "LED_A", "+3V3"}
    # a no-op save is a true no-op: nothing written, bytes untouched
    assert m.save() is None
    assert open(pcb, encoding="utf-8").read() == raw


def test_ops_and_ghosts():
    proj, pcb = scratch()
    raw = open(pcb, encoding="utf-8").read()
    m = pcb_model.PcbModel.load(pcb, session="s-ops")
    gnd = next(n for n in m.items()["nets"] if n["name"] == "GND")

    # add a track segment: ghost carries the new geometry
    m.clear_ghost()
    m.add_track_segment((120, 120), (124, 120), netname="GND")
    g = m.ghost_diff()
    assert [e["kind"] for e in g["added"]] == ["segment"]
    assert g["added"][0]["new"] == {"start": [120.0, 120.0],
                                    "end": [124.0, 120.0]}
    assert not g["removed"] and not g["changed"]
    seg = seg_by(m.items(), [120.0, 120.0])
    assert seg["netcode"] == gnd["code"] and seg["net"] == "GND"

    # move (translate): ghost carries old + new coordinates
    m.clear_ghost()
    m.move_track_segment(seg["uuid"], 1, -1)
    g = m.ghost_diff()["changed"]
    assert len(g) == 1
    assert g[0]["old"]["start"] == [120.0, 120.0]
    assert g[0]["new"]["start"] == [121.0, 119.0]

    # move one end
    m.clear_ghost()
    m.move_track_end(seg["uuid"], "end", (126, 118))
    g = m.ghost_diff()["changed"]
    assert g[0]["old"]["end"] == [125.0, 119.0]
    assert g[0]["new"]["end"] == [126.0, 118.0]

    # delete: ghost carries the removed geometry
    m.clear_ghost()
    m.delete_track_segment(seg["uuid"])
    g = m.ghost_diff()["removed"]
    assert len(g) == 1 and g[0]["kind"] == "segment"
    assert g[0]["old"]["start"] == [121.0, 119.0]
    assert len(m.items()["segments"]) == 8

    # via: add / move / delete
    m.add_via((140, 140), netname="GND")
    via = m.items()["vias"][0]
    assert via["at"] == [140.0, 140.0] and via["layers"] == ["F.Cu", "B.Cu"]
    m.move_via(via["uuid"], 1, 1)
    assert m.items()["vias"][0]["at"] == [141.0, 141.0]
    m.delete_via(via["uuid"])
    assert m.items()["vias"] == []

    # footprint move / rotate / flip
    fp = m.footprints()[0]
    ref = fp["reference"]
    before = [p for p in m.items()["pads"] if p["ref"] == ref]
    assert all(p["layers"] == ["F.Cu"] for p in before)
    m.move_footprint(fp["uuid"], (100.0, 90.0))
    assert m.footprints()[0]["at"] == [100.0, 90.0]
    m.rotate_footprint(fp["uuid"], 90)
    assert m.footprints()[0]["rot"] == 90.0
    m.flip_footprint(fp["uuid"])
    fp2 = m.footprints()[0]
    assert fp2["layer"] == "B.Cu" and fp2["rot"] == 270.0
    flipped = [p for p in m.items()["pads"] if p["ref"] == ref]
    assert all(p["layers"] == ["B.Cu"] for p in flipped)

    # full undo cycle restores the original bytes
    while m.undo(save=False) is not None:
        pass
    m.save()
    assert open(pcb, encoding="utf-8").read() == raw, "undo must be byte-exact"
    assert not m.dirty


def test_zone_lite():
    proj, pcb = scratch()
    zone = ('\t(zone\n\t\t(net "GND")\n\t\t(net_name "GND")\n'
            '\t\t(layer "F.Cu")\n'
            '\t\t(uuid "00000000-0000-0000-0000-0000000000ff")\n\t)\n')
    base = open(pcb, encoding="utf-8").read()
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(base[:-2] + zone + ")\n")
    raw = open(pcb, encoding="utf-8").read()
    m = pcb_model.PcbModel.load(pcb, session="s-zone")
    zs = m.zones()
    assert len(zs) == 1 and zs[0]["netname"] == "GND"
    uuid = zs[0]["uuid"]
    m.set_zone_net(uuid, netname="LED_A")
    assert m.zones()[0]["netname"] == "LED_A"
    assert m.ghost_diff()["changed"][0]["old"]["netname"] == "GND"
    m.undo()
    assert m.zones()[0]["netname"] == "GND"
    while m.undo(save=False) is not None:
        pass
    m.save()
    assert open(pcb, encoding="utf-8").read() == raw


def test_legacy_netcodes():
    proj = _mkdtemp("pcb-model-legacy-")
    pcb = os.path.join(proj, "legacy.kicad_pcb")
    open(pcb, "w", encoding="utf-8").write(
        '(kicad_pcb\n'
        '\t(version 20240108)\n'
        '\t(generator "pcbnew")\n'
        '\t(net 0 "")\n'
        '\t(net 1 "SIG")\n'
        '\t(segment\n\t\t(start 10 10)\n\t\t(end 20 10)\n\t\t(width 0.25)\n'
        '\t\t(layer "F.Cu")\n\t\t(net 1)\n'
        '\t\t(uuid "aaaaaaaa-0000-0000-0000-000000000001")\n\t)\n)\n')
    m = pcb_model.PcbModel.load(pcb, session="s-legacy")
    nets = m.items()["nets"]
    assert (nets[1]["code"], nets[1]["name"]) == (1, "SIG")
    seg = m.items()["segments"][0]
    assert (seg["netcode"], seg["net"]) == (1, "SIG")
    m.add_track_segment((30, 10), (40, 10), netcode=1)
    text = open(pcb, encoding="utf-8").read()
    assert '(net 1)' in text, "legacy boards keep bare netcodes"
    assert '(net "SIG")' not in text
    m.undo()
    assert '(start 30 10)' not in open(pcb, encoding="utf-8").read()


def test_undo_redo_ledger():
    proj, pcb = scratch()
    raw = open(pcb, encoding="utf-8").read()
    m = pcb_model.PcbModel.load(pcb, session="s1")
    m.add_track_segment((120, 120), (124, 120), netname="GND")
    m.add_via((140, 140), netname="GND")
    m.move_track_segment(seg_by(m.items(), [120.0, 120.0])["uuid"], 1, 1)
    edited = open(pcb, encoding="utf-8").read()
    assert edited != raw

    # undo/redo survive a fresh model instance (page reload)
    m2 = pcb_model.PcbModel.load(pcb)
    assert m2.session == "s1", "omitted session continues the active one"
    for seq in (3, 2, 1):
        entry = m2.undo()
        assert entry["seq"] == seq
    assert m2.undo() is None
    assert open(pcb, encoding="utf-8").read() == raw
    for seq in (1, 2, 3):
        assert m2.redo()["seq"] == seq
    assert m2.redo() is None
    assert open(pcb, encoding="utf-8").read() == edited

    # a new edit drops the undone tail (classic redo stack)
    m2.undo()
    m2.undo()
    assert m2.add_track_segment((150, 150), (154, 150), netname="GND") == 2
    assert m2.redo() is None

    ledger = os.path.join(proj, ".netloom", "workflow", "edit-undo.jsonl")
    rows = [json.loads(x) for x in open(ledger, encoding="utf-8") if x.strip()]
    assert rows and all("forward" in r and "inverse" in r and "undone" in r
                        for r in rows)
    assert all(r["target"] == "rc_led.kicad_pcb" for r in rows)
    assert rows[0]["session"] == "s1"


def test_session_backup():
    proj, pcb = scratch()
    raw = open(pcb, encoding="utf-8").read()
    m = pcb_model.PcbModel.load(pcb, session="sA")
    m.add_track_segment((120, 120), (124, 120), netname="GND")
    bak = common.backup_path(proj, pcb)
    assert open(bak, encoding="utf-8").read() == raw
    m2 = pcb_model.PcbModel.load(pcb, session="sA")
    m2.add_track_segment((130, 130), (134, 130), netname="GND")
    assert open(bak, encoding="utf-8").read() == raw, "one .bak per session"
    m3 = pcb_model.PcbModel.load(pcb, session="sB")
    m3.add_track_segment((140, 140), (144, 140), netname="GND")
    assert open(bak, encoding="utf-8").read() != raw, "new session re-backs-up"


def test_roundtrip_stability():
    proj, pcb = scratch()
    raw = open(pcb, encoding="utf-8").read()
    m = pcb_model.PcbModel.load(pcb, session="s-rt")
    m.add_track_segment((120, 120), (124, 120), netname="GND")
    seg = seg_by(m.items(), [120.0, 120.0])
    m.move_track_segment(seg["uuid"], 2, 2)
    before = m.items()
    m.save()
    # load -> edit -> save -> load is stable
    m2 = pcb_model.PcbModel.load(pcb)
    assert m2.dumps() == open(pcb, encoding="utf-8").read(), \
        "a written board must stay byte-stable"
    assert m2.items() == before, "geometry must survive the write-back"
    # and the whole cycle unwinds to the exact original bytes
    while m2.undo(save=False) is not None:
        pass
    m2.save()
    assert open(pcb, encoding="utf-8").read() == raw


def test_validation_hooks():
    proj, pcb = scratch()
    m = pcb_model.PcbModel.load(pcb, session="s-val")
    m.add_track_segment((120, 120), (124, 120), netname="GND")
    m.save(validate=True)                  # raises when either check fails
    report = validate_file(pcb)
    if report["summary"] == "kiutils missing":
        import pytest
        pytest.skip("NETLOOM_PYTHON venv (skidl+kiutils) not installed")
    assert report["summary"] == "ok", report
    if report["kicad_cli"] not in (None, "kicad-cli missing"):
        assert report["kicad_cli"] == "ok", report


def test_drc_identical():
    results = []
    for src, name in ((os.path.join(SAMPLE, "rc_led.kicad_pcb"), "rc_led"),
                      (os.path.join(BROKEN, "drc_fail.kicad_pcb"),
                       "drc_fail")):
        proj = _mkdtemp("pcb-model-drc-")
        pcb = os.path.join(proj, os.path.basename(src))
        shutil.copyfile(src, pcb)
        base = drc(pcb)
        if base is None:
            print("SKIP drc identity (kicad-cli missing)")
            return
        m = pcb_model.PcbModel.load(pcb)
        assert m.save() is None, "no-op save"
        assert drc(pcb) == base, "%s: DRC must be identical after no-op save" % name
        net = next((n["name"] for n in m.items()["nets"] if n["name"]), None)
        m.add_track_segment((200, 200), (204, 200), netname=net)
        m.undo()
        assert drc(pcb) == base, "%s: DRC must be identical after edit+undo" % name
        results.append((name, len(base)))
    assert results and all(count >= 0 for _, count in results)


def main():
    test_roundtrip_and_noop_save()
    test_ops_and_ghosts()
    test_zone_lite()
    test_items_see_zones_graphics_and_texts()
    test_legacy_netcodes()
    test_undo_redo_ledger()
    test_session_backup()
    test_roundtrip_stability()
    test_validation_hooks()
    test_drc_identical()
    print("PASS")


if __name__ == "__main__":
    main()

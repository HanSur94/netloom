#!/usr/bin/env python3
"""assert checks for pcb_edit.py (python3 tests/test_pcb_edit.py).

Pure-python checks (segment angle constraint, collision check, loop detection,
ledger helpers) always run. The CLI round-trip section needs KiCad's python
(pcbnew) and is skipped with a note when it is unavailable.
"""
import common
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import common  # noqa: E402
import pcb_edit as pe  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDA = os.path.join(ROOT, "scripts", "netloom")
SAMPLE = os.path.join(ROOT, "samples", "rc_led")
HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")


def kicad_python():
    try:
        return common.kicad_python()
    except SystemExit:
        return None


needs_pcbnew = pytest.mark.skipif(not kicad_python(), reason="KiCad python missing")
FIXTURES = ("rc_led.kicad_pcb", "rc_led.kicad_pro", "fp-lib-table", "sym-lib-table")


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


def run(*args):
    return subprocess.run(
        [sys.executable, os.path.join(EDA, "pcb_edit.py")] + [str(a) for a in args],
        capture_output=True, text=True)


def jload(proc):
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return None


def jerr(proc):
    try:
        return json.loads(proc.stderr)
    except ValueError:
        return None


def norm_board(path):
    with open(path, encoding="utf-8") as fh:
        return re.sub(r"\(uuid [0-9a-f-]+\)", "(uuid X)", fh.read())


def scratch():
    proj = os.path.join(_mkdtemp("pcb-edit-test-"), "proj")
    os.makedirs(proj)
    for name in FIXTURES:
        shutil.copy(os.path.join(SAMPLE, name), proj)
    return proj, os.path.join(proj, "rc_led.kicad_pcb")


def items(pcb):
    return jload(run(pcb, "items", "--json"))


def test_geometry():
    # segment angle constraint
    assert pe.is_45_90((0, 0), (5, 0))
    assert pe.is_45_90((0, 0), (5, 5))
    assert pe.is_45_90((0, 0), (0, -5))
    assert pe.is_45_90((3, 3), (-2, -2))
    assert not pe.is_45_90((0, 0), (5, 3))
    assert not pe.is_45_90((0, 0), (0, 0))          # zero length has no angle
    assert pe.constrain_to_45((0, 0), (5, 0.5)) == (5.0, 0.0)
    assert pe.constrain_to_45((0, 0), (0.5, 5)) == (0.0, 5.0)
    assert pe.constrain_to_45((0, 0), (5, 4)) == (4.5, 4.5)
    assert pe.constrain_to_45((0, 0), (5, 4.2)) == (4.6, 4.6)
    assert pe.constrain_to_45((10, 10), (10, 10)) == (10.0, 10.0)
    assert pe.constrain_to_45((0, 0), (-5, -2)) == (-5.0, 0.0)
    for target in ((5, 0.5), (0.5, 5), (5, 4), (-3, -2.7), (2, -6)):
        got = pe.constrain_to_45((0, 0), target)
        assert pe.is_45_90((0, 0), got), (target, got)
    # grid snap runs before the constraint and keeps both on the lattice
    assert pe.snap_to_grid((1.23, 4.77), 0.5) == (1.0, 5.0)
    assert pe.snap_to_grid((1.23, 4.77), 0) == (1.23, 4.77)
    snapped = pe.constrain_to_45(pe.snap_to_grid((0, 0), 0.5),
                                 pe.snap_to_grid((5.2, 4.8), 0.5))
    assert snapped == (5.0, 5.0) and pe.is_45_90((0, 0), snapped)

    # collision check
    obs = [
        {"kind": "segment", "uuid": "s1", "net": 1, "layers": ["F.Cu"],
         "start": (0, 0), "end": (10, 0), "width": 0.25},
        {"kind": "via", "uuid": "v1", "net": 1, "layers": None,
         "at": (5, 5), "size": 0.8},
        {"kind": "pad", "uuid": "p1", "net": 1, "layers": ["F.Cu"],
         "at": (2, 2), "size": (1.6, 1.6), "rot": 0.0, "shape": "rect"},
    ]
    hits = pe.segment_collisions((5, -5), (5, 5), 0.25, "F.Cu", 7, obs)
    assert sorted(h["uuid"] for h in hits) == ["s1", "v1"]    # crossing + via
    assert pe.segment_collisions((5, -5), (5, 5), 0.25, "F.Cu", 1, obs) == []
    assert pe.segment_collisions((5, -5), (5, -1), 0.25, "F.Cu", 7, obs) == []
    assert [h["uuid"] for h in pe.segment_collisions(
        (0.5, 2), (3.5, 2), 0.25, "F.Cu", 7, obs)] == ["p1"]  # through the pad
    assert [h["uuid"] for h in pe.via_collisions((5, 5), 0.8, 7, obs)] == ["v1"]
    assert pe.via_collisions((50, 50), 0.8, 7, obs) == []
    # a through via blocks every copper layer; a same-layer miss does not
    assert [h["uuid"] for h in pe.segment_collisions(
        (5, -5), (5, 5), 0.25, "B.Cu", 7, obs)] == ["v1"]
    # clearance widens the guard band
    far = pe.segment_collisions((5, -1.2), (5, -1.0), 0.25, "F.Cu", 7, obs,
                                clearance=1.0)
    assert [h["uuid"] for h in far] == ["s1"]
    # rotated rect and oval pad shapes
    rect = {"at": (0, 0), "size": (2, 1), "rot": 90, "shape": "rect"}
    assert abs(pe.shape_distance_to_segment(
        pe.pad_shape(rect), (3, 0), (5, 0)) - 2.5) < 1e-6
    oval = {"at": (0, 0), "size": (4, 2), "rot": 0, "shape": "oval"}
    assert abs(pe.shape_distance_to_segment(
        pe.pad_shape(oval), (0, 3), (0, 5)) - 2.0) < 1e-6
    circ = {"at": (0, 0), "size": (2, 2), "rot": 0, "shape": "circle"}
    assert abs(pe.shape_distance_to_segment(
        pe.pad_shape(circ), (4, 0), (6, 0)) - 3.0) < 1e-6


def test_loops():
    def seg(i, a, b):
        return {"uuid": "u%d" % i, "start": a, "end": b}

    tree = [seg(1, (0, 0), (10, 0))]
    loop = [seg(2, (0, 0), (0, -5)), seg(3, (0, -5), (5, -5)),
            seg(4, (5, -5), (5, 0)), seg(5, (5, 0), (0, 0))]
    # a loop hanging off the net carries no pad-to-pad path -> redundant
    assert pe.find_redundant_loops(tree + loop,
                                   [(0, 0, 0.3), (10, 0, 0.3)]) == \
        [["u2", "u3", "u4", "u5"]]
    # a loop between two pads IS a pad-to-pad path -> kept
    bridging = [seg(6, (0, 0), (5, -5)), seg(7, (5, -5), (10, 0))]
    assert pe.find_redundant_loops(tree + bridging,
                                   [(0, 0, 0.3), (10, 0, 0.3)]) == []
    # no pads at all -> the loop is removable
    assert pe.find_redundant_loops(loop, []) == [["u2", "u3", "u4", "u5"]]
    # a pad sitting ON the loop does not save it (still no pad-to-pad path)
    assert pe.find_redundant_loops(
        tree + loop, [(0, 0, 0.3), (10, 0, 0.3), (2.5, -5, 0.3)]) == \
        [["u2", "u3", "u4", "u5"]]
    # pad radius attaches off-center endpoints to the pad node
    assert pe.find_redundant_loops([seg(8, (0.15, 0.15), (10, 0))],
                                   [(0, 0, 0.3)]) == []
    # two loops on one net group separately (groups sorted by uuid list)
    loop2 = [seg(9, (10, 0), (10, -5)), seg(10, (10, -5), (15, -5)),
             seg(11, (15, -5), (15, 0)), seg(12, (15, 0), (10, 0))]
    groups = pe.find_redundant_loops(tree + loop + loop2,
                                     [(0, 0, 0.3), (10, 0, 0.3)])
    assert groups == [["u10", "u11", "u12", "u9"],
                      ["u2", "u3", "u4", "u5"]]
    # bare tree branches are not loops -> never offered
    assert pe.find_redundant_loops(tree + [seg(13, (10, 0), (12, 3))],
                                   [(0, 0, 0.3), (10, 0, 0.3)]) == []


def test_ledger_helpers():
    ops = [{"kind": "add-segments",
            "segments": [{"start": [0, 0], "end": [1, 1], "uuid": "A"}],
            "uuids": ["A"]},
           {"kind": "delete", "uuids": ["B", "C"]},
           {"kind": "translate", "uuids": ["C"], "dx": 1, "dy": -1}]
    renamed = pe.rename_uuids(ops, {"A": "a2", "C": "c2"})
    assert renamed[0]["segments"][0]["uuid"] == "a2"
    assert renamed[0]["uuids"] == ["a2"]
    assert renamed[1]["uuids"] == ["B", "c2"]
    assert renamed[2]["uuids"] == ["c2"]
    # undo/redo targets follow the classic stack shape
    entries = [{"seq": 1, "undone": False}, {"seq": 2, "undone": False},
               {"seq": 3, "undone": True}]
    assert pe.undo_target(entries) == 1 and pe.redo_target(entries) == 2
    assert pe.undo_target([{"seq": 1, "undone": True}]) is None
    assert pe.redo_target([{"seq": 1, "undone": False}]) is None
    # inverse_of: add -> delete, delete -> re-add (segments and vias)
    applied = [{"kind": "add-vias", "uuids": ["v1"]}]
    assert pe.inverse_of(applied) == [{"kind": "delete", "uuids": ["v1"]}]
    applied = [{"kind": "delete", "uuids": ["s1"],
                "removed": [{"kind": "segment", "uuid": "s1", "start": [0, 0],
                             "end": [1, 0], "width": 0.25, "layer": "F.Cu",
                             "netcode": 3},
                            {"kind": "via", "uuid": "v1", "at": [2, 2],
                             "size": 0.8, "drill": 0.4, "netcode": 3,
                             "layers": ["F.Cu", "B.Cu"]}]}]
    inv = pe.inverse_of(applied)
    assert [o["kind"] for o in inv] == ["add-vias", "add-segments"]
    assert inv[1]["segments"][0]["netcode"] == 3
    # reissue map only covers re-added items whose uuid changed
    ops = [{"kind": "add-segments", "segments": [{"uuid": "A"}], "uuids": ["A"]}]
    assert pe.reissue_map(ops, [{"kind": "add-segments", "uuids": ["A"]}]) == {}
    assert pe.reissue_map(ops, [{"kind": "add-segments", "uuids": ["A2"]}]) == \
        {"A": "A2"}


@needs_pcbnew
def test_cli_roundtrip():
    proj, pcb = scratch()
    orig = norm_board(pcb)
    raw_orig = open(pcb, encoding="utf-8").read()
    it = items(pcb)
    assert it and it["status"] == "ok"
    named = {n["name"]: n["code"] for n in it["nets"] if n["name"]}
    net, other = list(named)[:2]

    # geometry rules are enforced on the CLI too
    p = run(pcb, "add-track", "--points", "130,130 133,131", "--net", net,
            "--json")
    assert p.returncode == 2 and jerr(p)["error"]["code"] == "usage"

    # track A + track B on different nets (far from the stock copper)
    p = run(pcb, "add-track", "--points", "120,120 124,120", "--net", net,
            "--session", "s1", "--grid", "0.5", "--json")
    d = jload(p)
    assert p.returncode == 0 and d["applied"] and d["undo_seq"] == 1
    assert d["backup"] and d["backup"].endswith(".kicad_pcb.bak")
    uuid = [s["uuid"] for s in items(pcb)["segments"]
            if s["start"] == [120.0, 120.0]][0]
    p = run(pcb, "add-track", "--points", "130,130 134,130", "--net", other,
            "--session", "s1", "--force", "--json")
    assert jload(p)["undo_seq"] == 2

    # collision guard: crossing other-net copper refuses with exit 5
    p = run(pcb, "add-track", "--points", "132,128 132,132", "--net", net,
            "--json")
    d = jload(p)
    assert p.returncode == 5 and jerr(p)["error"]["code"] == "collision"
    p = run(pcb, "add-track", "--points", "132,128 132,132", "--net", net,
            "--force", "--json")
    assert jload(p)["undo_seq"] == 3

    # safe dragging: moving an endpoint across other-net copper refuses too
    p = run(pcb, "move-track-end", "--uuid", uuid, "--which", "end",
            "--to", "134,134", "--json")
    d = jload(p)
    assert p.returncode == 5 and jerr(p)["error"]["code"] == "collision"
    # ... and the 45/90 + grid constraint lands the endpoint exactly
    p = run(pcb, "move-track-end", "--uuid", uuid, "--which", "end",
            "--to", "124,124.8", "--grid", "0.5", "--json")
    d = jload(p)
    assert p.returncode == 0 and d["new"] == [124.5, 124.5]
    assert d["undo_seq"] == 4 and d["old"] == [124.0, 120.0]

    # dry-run reports without writing
    before = norm_board(pcb)
    p = run(pcb, "add-via", "--at", "140,140", "--net", net,
            "--dry-run", "--json")
    d = jload(p)
    assert p.returncode == 0 and d["status"] == "dry-run" and not d["applied"]
    assert norm_board(pcb) == before

    p = run(pcb, "add-via", "--at", "140,140", "--net", net, "--json")
    assert jload(p)["undo_seq"] == 5
    p = run(pcb, "move-segment", "--uuid", uuid, "--dx", "1", "--dy", "1",
            "--json")
    assert jload(p)["undo_seq"] == 6
    p = run(pcb, "delete-items", "--uuid", uuid, "--json")
    assert jload(p)["deleted"] == [uuid] and jload(p)["undo_seq"] == 7

    # undo/redo survive separate invocations (page reload) and round-trip
    for seq in (7, 6, 5, 4, 3, 2, 1):
        d = jload(run(pcb, "undo", "--json"))
        assert d["status"] == "ok" and d["seq"] == seq, (seq, d)
    assert jload(run(pcb, "undo", "--json"))["status"] == "noop"
    assert norm_board(pcb) == orig                 # full cycle: back to start
    for seq in (1, 2, 3, 4, 5, 6, 7):
        d = jload(run(pcb, "redo", "--json"))
        assert d["status"] == "ok" and d["seq"] == seq, (seq, d)
    assert jload(run(pcb, "redo", "--json"))["status"] == "noop"

    # a new edit drops the undone tail (classic redo stack semantics)
    for seq in (7, 6):
        assert jload(run(pcb, "undo", "--json"))["seq"] == seq
    d = jload(run(pcb, "add-via", "--at", "141,141", "--net", net,
                  "--session", "s1", "--json"))
    assert d["undo_seq"] == 6
    assert jload(run(pcb, "redo", "--json"))["status"] == "noop"

    # one .bak per session, taken before the first edit only
    bak = common.backup_path(proj, pcb)
    assert open(bak, encoding="utf-8").read() == raw_orig
    run(pcb, "add-via", "--at", "142,142", "--net", net, "--session", "s1",
        "--json")
    assert open(bak, encoding="utf-8").read() == raw_orig
    run(pcb, "add-via", "--at", "143,143", "--net", net, "--session", "s2",
        "--json")
    assert open(bak, encoding="utf-8").read() != raw_orig

    # the undo ledger lives under .netloom/workflow and carries both directions
    ledger = os.path.join(proj, ".netloom", "workflow", "edit-undo.jsonl")
    assert os.path.isfile(ledger)
    rows = [json.loads(x) for x in open(ledger, encoding="utf-8") if x.strip()]
    assert rows and rows[-1]["session"] in ("s1", "s2")
    assert all("forward" in r and "inverse" in r and "undone" in r for r in rows)


@needs_pcbnew
def test_cleanup_loops_fixture():
    proj, pcb = scratch()
    it = items(pcb)
    named = {n["name"]: n["code"] for n in it["nets"] if n["name"]}
    net = list(named)[0]
    # synthetic redundant loop: 4 segments closing on themselves, no pads
    assert run(pcb, "add-track", "--points", "120,120 124,120 124,124 120,124",
               "--net", net, "--json").returncode == 0
    assert run(pcb, "add-track", "--points", "120,124 120,120",
               "--net", net, "--json").returncode == 0
    loop_segs = [s for s in items(pcb)["segments"] if s["start"][0] >= 120.0]
    assert len(loop_segs) == 4

    before = norm_board(pcb)
    d = jload(run(pcb, "cleanup-loops", "--dry-run", "--json"))
    assert d["status"] == "dry-run" and d["count"] == 4
    assert d["deleted"] is None and norm_board(pcb) == before
    assert len(d["loops"]) == 1 and len(d["loops"][0]["uuids"]) == 4

    d = jload(run(pcb, "cleanup-loops", "--json"))
    assert d["status"] == "ok" and d["count"] == 4 and d["undo_seq"] == 3
    left = [s for s in items(pcb)["segments"] if s["start"][0] >= 120.0]
    assert left == []
    assert len(items(pcb)["segments"]) == 8          # stock tracks untouched

    d = jload(run(pcb, "undo", "--json"))            # cleanup is undoable
    assert d["status"] == "ok" and d["edit"] == "cleanup-loops"
    back = [s for s in items(pcb)["segments"] if s["start"][0] >= 120.0]
    assert len(back) == 4


@needs_cli
@needs_pcbnew
def test_drc_roundtrip():
    proj, pcb = scratch()
    clean = subprocess.run(
        [sys.executable, os.path.join(EDA, "kicad_drc.py"), pcb, "--json"],
        capture_output=True, text=True)
    d = json.loads(clean.stdout)
    assert clean.returncode == 0 and d["counts"] == {"error": 0, "warning": 0}

    named = {n["name"]: n["code"] for n in items(pcb)["nets"] if n["name"]}
    net, other = list(named)[:2]
    # a foreign-net track forced across another one -> DRC must see the edit
    assert run(pcb, "add-track", "--points", "120,120 124,120",
               "--net", net, "--json").returncode == 0
    p = run(pcb, "add-track", "--points", "122,118 122,122",
            "--net", other, "--force", "--json")
    assert p.returncode == 0 and jload(p)["applied"]
    p = subprocess.run(
        [sys.executable, os.path.join(EDA, "kicad_drc.py"), pcb, "--json"],
        capture_output=True, text=True)
    d = json.loads(p.stdout)
    types = [v["type"] for v in d["violations"]]
    assert p.returncode == 5 and d["counts"]["error"] >= 1, (p.returncode, types)
    assert any("short" in t or "clearance" in t or "crossing" in t
               for t in types), types


def main():
    test_geometry()
    test_loops()
    test_ledger_helpers()
    p = run(os.path.join(SAMPLE, "rc_led.kicad_pcb"), "items", "--json")
    if p.returncode == 4:
        print("SKIP CLI round-trip (KiCad python / pcbnew unavailable)")
    else:
        test_cli_roundtrip()
        test_cleanup_loops_fixture()
        test_drc_roundtrip()
    print("PASS")


if __name__ == "__main__":
    main()

"""Phase 4: rule-aware routing commands - clearance refusal, shove,
connected D-drag, custom-rule clearance."""

import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import pytest

import view_commands as vc  # noqa: E402
from netloomcore.board import document as board_document  # noqa: E402

EPS = 1e-3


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


def project(extra_pro=None, dru=None):
    d = _mkdtemp("v6-route-")
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    if extra_pro:
        with open(os.path.join(d, "rc_led.kicad_pro"), encoding="utf-8") as fh:
            pro = json.load(fh)
        pro.update(extra_pro)
        with open(os.path.join(d, "rc_led.kicad_pro"), "w", encoding="utf-8") as fh:
            json.dump(pro, fh)
    if dru:
        with open(os.path.join(d, "rc_led.kicad_dru"), "w", encoding="utf-8") as fh:
            fh.write(dru)
    return d, os.path.join(d, "rc_led.kicad_pcb")


def doc(pcb):
    return board_document.load_document(pcb)[0]


def test_clearance_refusal_and_force():
    d, pcb = project()
    # an obstacle at a known free spot, then a violating track on top of it
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70], [80, 70]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1"}])
    with pytest.raises(vc.CommandError, match="clearance violation"):
        vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70], [80, 70]],
                                  "width": 0.25, "layer": "F.Cu", "net": "T2"}])
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70], [80, 70]],
                              "width": 0.25, "layer": "F.Cu", "net": "T2",
                              "force": True}])
    board = doc(pcb)
    assert len(board["tracks"]) == len(doc(pcb)["tracks"])  # sanity: still loads


def test_shove_moves_the_obstacle_in_one_step():
    d, pcb = project()
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70], [80, 70]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1"}])
    before = doc(pcb)
    obstacle = next(t for t in before["tracks"] if abs(t["a"][1] - 70) < 0.01
                    and abs(t["a"][0] - 70) < 0.01)
    out = vc.apply("pcb", pcb, d, [{
        "op": "add-track", "points": [[70, 70], [80, 70]], "width": 0.25,
        "layer": "F.Cu", "net": "T2",
        "shove": [{"uuid": obstacle["uuid"], "dx": 0, "dy": 0.6}],
    }])
    assert out[0]["shoved"] == [obstacle["uuid"]]
    after = doc(pcb)
    moved = next(t for t in after["tracks"] if t["uuid"] == obstacle["uuid"])
    assert moved["a"][1] == pytest.approx(70.6, abs=1e-3)
    # one ledger step: a single undo restores the pre-route board
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    restored = doc(pcb)
    assert len(restored["tracks"]) == len(before["tracks"])


def test_drag_track_keeps_neighbours_attached_and_undo_is_exact():
    d, pcb = project()
    before = doc(pcb)
    seg = next(t for t in before["tracks"]
               if abs(t["b"][0] - t["a"][0]) > 1 and abs(t["b"][1] - t["a"][1]) < 0.01)
    neighbours = [t for t in before["tracks"] if t["uuid"] != seg["uuid"] and (
        any(abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01
            for p in (seg["a"], seg["b"]) for q in (t["a"], t["b"])))]
    original = open(pcb, encoding="utf-8").read()
    out = vc.apply("pcb", pcb, d, [{"op": "drag-track", "uuid": seg["uuid"],
                                    "dx": 3, "dy": 1, "force": True}])
    assert seg["uuid"] in out[0]["moved"]
    after = doc(pcb)
    new = next(t for t in after["tracks"] if t["uuid"] == seg["uuid"])
    # horizontal segment: only the perpendicular delta applies
    assert new["a"][1] == pytest.approx(seg["a"][1] + 1, abs=EPS)
    assert new["b"][1] == pytest.approx(seg["b"][1] + 1, abs=EPS)
    assert new["a"][0] == pytest.approx(seg["a"][0], abs=EPS)
    for n in neighbours:
        moved_n = next(t for t in after["tracks"] if t["uuid"] == n["uuid"])
        shared_before = [q for q in (n["a"], n["b"])
                         if any(abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01
                                for p in (seg["a"], seg["b"]))]
        shared_after = [q for q in (moved_n["a"], moved_n["b"])
                        if any(abs(p[0] - q[0]) < 0.01 and abs(p[1] - q[1]) < 0.01
                               for p in (new["a"], new["b"]))]
        assert shared_before and shared_after  # still connected at the corner
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert open(pcb, encoding="utf-8").read() == original  # byte-exact undo


def test_drag_track_diagonal_slides_perpendicular():
    """A 45-degree segment dragged off-axis keeps its orientation: the motion
    is projected perpendicular to the segment, never free-translated."""
    d, pcb = project()
    vc.apply("pcb", pcb, d, [{"op": "add-track",
                              "points": [[60, 100], [70, 110]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1",
                              "force": True}])
    before = doc(pcb)
    seg = next(t for t in before["tracks"]
               if abs(t["a"][0] - 60) < 0.01 and abs(t["a"][1] - 100) < 0.01)
    vc.apply("pcb", pcb, d, [{"op": "drag-track", "uuid": seg["uuid"],
                              "dx": 2, "dy": 0, "force": True}])
    after = doc(pcb)
    new = next(t for t in after["tracks"] if t["uuid"] == seg["uuid"])
    # perpendicular projection of (2,0) onto the 45-degree axis normal:
    # u = (sqrt2/2, sqrt2/2), along = sqrt2, d = (2,0) - sqrt2*u = (1, -1)
    assert new["a"][0] == pytest.approx(61, abs=EPS)
    assert new["a"][1] == pytest.approx(99, abs=EPS)
    assert new["b"][0] == pytest.approx(71, abs=EPS)
    assert new["b"][1] == pytest.approx(109, abs=EPS)
    # orientation preserved (still exactly 45 degrees)
    assert (new["b"][0] - new["a"][0]) == pytest.approx(new["b"][1] - new["a"][1], abs=EPS)


def test_dropped_rules_refuse_edits_without_force():
    dru = """(version 1)
(rule "regex"
  (constraint clearance (min 0.5))
  (condition "A.NetName matches 'T.*'"))
"""
    d, pcb = project(dru=dru)
    # any non-force edit is refused: the resolver dropped a rule, so the
    # server cannot promise the check matches kicad-cli DRC
    with pytest.raises(vc.CommandError, match="partially unsupported"):
        vc.apply("pcb", pcb, d, [{"op": "add-track",
                                  "points": [[50, 120], [60, 120]],
                                  "width": 0.25, "layer": "F.Cu",
                                  "net": "T1"}])
    # force is the documented escape hatch
    vc.apply("pcb", pcb, d, [{"op": "add-track",
                              "points": [[50, 120], [60, 120]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1",
                              "force": True}])


def test_via_defaults_come_from_the_net_class():
    extra = {"net_settings": {"classes": [
        {"name": "Default", "clearance": 0.2, "track_width": 0.2,
         "via_diameter": 0.6, "via_drill": 0.3},
        {"name": "Power", "clearance": 0.35, "track_width": 0.4,
         "via_diameter": 0.9, "via_drill": 0.45}],
        "netclass_patterns": [{"pattern": "LED_*", "netclass": "Power"}]}}
    d, pcb = project(extra_pro=extra)
    vc.apply("pcb", pcb, d, [{"op": "add-via", "at": [120, 120],
                              "net": "LED_A", "force": True}])
    after = doc(pcb)
    via = next(v for v in after["vias"] if abs(v["at"][0] - 120) < 0.01)
    assert via["d"] == pytest.approx(0.9, abs=EPS)
    assert via["drill"] == pytest.approx(0.45, abs=EPS)


def test_pair_clearance_is_enforced_from_both_nets():
    extra = {"net_settings": {"classes": [
        {"name": "Default", "clearance": 0.2, "track_width": 0.2,
         "via_diameter": 0.6, "via_drill": 0.3},
        {"name": "Wide", "clearance": 1.0, "track_width": 0.4,
         "via_diameter": 0.8, "via_drill": 0.4}],
        "netclass_patterns": [{"pattern": "T1*", "netclass": "Wide"}]}}
    d, pcb = project(extra_pro=extra)
    # T1 (Wide, clearance 1.0) obstacle; T2 (Default 0.2) approaching.
    # per-net-only would allow gap 0.2; pair semantics require 1.0.
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[100, 100], [110, 100]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1",
                              "force": True}])
    with pytest.raises(vc.CommandError, match="clearance violation"):
        vc.apply("pcb", pcb, d, [{"op": "add-track",
                                  "points": [[100, 100.5], [110, 100.5]],
                                  "width": 0.25, "layer": "F.Cu",
                                  "net": "T2"}])


def test_shove_refuses_pad_attached_tracks():
    d, pcb = project()
    before = doc(pcb)
    # a track whose endpoint sits on a pad (J1 pad 1 at [105.0, 106.0])
    pad_track = next(t for t in before["tracks"]
                     if any(abs(p[0] - 105.0) < 0.01 and abs(p[1] - 106.0) < 0.01
                            for p in (t["a"], t["b"])))
    with pytest.raises(vc.CommandError, match="pad-attached"):
        vc.apply("pcb", pcb, d, [{
            "op": "add-track", "points": [[50, 120], [60, 120]],
            "width": 0.25, "layer": "F.Cu", "net": "T2",
            "shove": [{"uuid": pad_track["uuid"], "dx": 0, "dy": 1}],
            "force": True}])


def test_shove_refuses_locked_tracks():
    d, pcb = project()
    # lock one track directly in the file, then try to shove it
    import kicad_sexpr as ks
    from netloomcore import sexpr as esx
    txt = open(pcb, encoding="utf-8").read()
    seg = next(t for t in doc(pcb)["tracks"] if t["net"] == "GND")
    locked = txt.replace(
        '(uuid "%s")' % seg["uuid"],
        '(locked)\n\t\t(uuid "%s")' % seg["uuid"], 1)
    assert locked != txt
    open(pcb, "w", encoding="utf-8").write(locked)
    with pytest.raises(vc.CommandError, match="locked"):
        vc.apply("pcb", pcb, d, [{
            "op": "add-track", "points": [[50, 120], [60, 120]],
            "width": 0.25, "layer": "F.Cu", "net": "T2",
            "shove": [{"uuid": seg["uuid"], "dx": 0, "dy": 1}],
            "force": True}])


def test_shove_schema_is_single_entry_and_track_only():
    d, pcb = project()
    before = doc(pcb)
    t = before["tracks"][0]
    with pytest.raises(vc.CommandError, match="at most one"):
        vc.apply("pcb", pcb, d, [{
            "op": "add-track", "points": [[50, 120], [60, 120]],
            "width": 0.25, "layer": "F.Cu", "net": "T2",
            "shove": [{"uuid": t["uuid"], "dx": 0, "dy": 1},
                      {"uuid": t["uuid"], "dx": 0, "dy": 2}]}])
    v = before["vias"][0] if before["vias"] else None
    if v:
        with pytest.raises(vc.CommandError, match="shove target not"):
            vc.apply("pcb", pcb, d, [{
                "op": "add-track", "points": [[50, 120], [60, 120]],
                "width": 0.25, "layer": "F.Cu", "net": "T2",
                "shove": [{"uuid": v["uuid"], "dx": 0, "dy": 1}]}])


def test_shove_displacement_is_clamped_to_25mm():
    d, pcb = project()
    t = doc(pcb)["tracks"][0]
    with pytest.raises(vc.CommandError):
        vc.apply("pcb", pcb, d, [{
            "op": "add-track", "points": [[50, 120], [60, 120]],
            "width": 0.25, "layer": "F.Cu", "net": "T2",
            "shove": [{"uuid": t["uuid"], "dx": 40, "dy": 0}]}])


def test_shove_never_pushes_into_the_new_route_even_with_force():
    d, pcb = project()
    # free-standing obstacle at [60,120]-[70,120]; route runs alongside,
    # shove pushes the obstacle ONTO the route -> refused regardless of force
    vc.apply("pcb", pcb, d, [{"op": "add-track",
                              "points": [[60, 120], [70, 120]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1",
                              "force": True}])
    obs = next(t for t in doc(pcb)["tracks"]
               if abs(t["a"][0] - 60) < 0.01 and abs(t["a"][1] - 120) < 0.01)
    with pytest.raises(vc.CommandError, match="into the new route"):
        vc.apply("pcb", pcb, d, [{
            "op": "add-track", "points": [[60, 119], [70, 119]],
            "width": 0.25, "layer": "F.Cu", "net": "T2", "force": True,
            "shove": [{"uuid": obs["uuid"], "dx": 0, "dy": -1}]}])


def test_shove_undo_is_byte_exact():
    d, pcb = project()
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70], [80, 70]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1"}])
    obstacle = next(t for t in doc(pcb)["tracks"]
                    if abs(t["a"][1] - 70) < 0.01 and abs(t["a"][0] - 70) < 0.01)
    before_shove = open(pcb, encoding="utf-8").read()
    vc.apply("pcb", pcb, d, [{
        "op": "add-track", "points": [[70, 70], [80, 70]], "width": 0.25,
        "layer": "F.Cu", "net": "T2",
        "shove": [{"uuid": obstacle["uuid"], "dx": 0, "dy": 0.6}],
    }])
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    # byte-exact: one undo step restores the exact pre-shove file
    assert open(pcb, encoding="utf-8").read() == before_shove


def test_custom_dru_clearance_is_enforced():
    dru = """(version 1)
(rule "tight spot rule"
  (constraint clearance (min 0.5))
  (condition "A.NetName == 'T2'"))
"""
    d, pcb = project(dru=dru)
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70], [80, 70]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1"}])
    # 0.3 mm from the T1 track: fine for Default (0.2), refused for T2 (0.5)
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70.3], [80, 70.3]],
                              "width": 0.25, "layer": "F.Cu", "net": "T1"}])
    with pytest.raises(vc.CommandError, match="clearance violation"):
        vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[70, 70.3], [80, 70.3]],
                                  "width": 0.25, "layer": "F.Cu", "net": "T2"}])


def test_a_batch_from_the_editor_is_one_undo_and_one_redo_step():
    """A routed track with a second leg: one undo takes both, one redo brings both back."""
    d, pcb = project()
    before = len(doc(pcb)["tracks"])
    vc.apply("pcb", pcb, d, [
        {"op": "add-track", "points": [[70, 70], [80, 70]], "width": 0.25, "layer": "F.Cu", "net": "", "force": True},
        {"op": "add-track", "points": [[80, 70], [80, 80]], "width": 0.25, "layer": "F.Cu", "net": "", "force": True},
    ], actor="you")
    assert len(doc(pcb)["tracks"]) == before + 2
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert len(doc(pcb)["tracks"]) == before
    vc.apply("pcb", pcb, d, [{"op": "redo"}])
    assert len(doc(pcb)["tracks"]) == before + 2
    # two separate commands stay two steps
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": [[90, 70], [95, 70]], "width": 0.25,
                              "layer": "F.Cu", "net": "", "force": True}])
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert len(doc(pcb)["tracks"]) == before + 2

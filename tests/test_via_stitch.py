"""via_stitch: grid, edge and fence candidates on the stitch fixture.

The engine reads the board file itself (no pcbnew), so these tests run without
KiCad. Only the cross-check against pcbnew at the end needs KiCad's Python; it
skips with "KiCad Python not available" when that cannot be found.
"""
import hashlib
import json
import math
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import pcb_model as pm  # noqa: E402
import via_stitch as vs  # noqa: E402

def _kicad_python():
    try:
        return common.kicad_python()
    except SystemExit:
        return None


needs_kicad_python = pytest.mark.skipif(not _kicad_python(), reason="KiCad Python not available")

FIX = os.path.join(ROOT, "tests", "fixtures", "stitch")
SAMPLE = os.path.join(ROOT, "samples", "rc_led_zone")
BOARD = os.path.join(FIX, "rc_led_zone.kicad_pcb")
SAMPLE_BOARD = os.path.join(SAMPLE, "rc_led_zone.kicad_pcb")
KEEPOUT = (122.0, 110.0, 127.0, 115.0)     # x0, y0, x1, y1 of the fixture keepout
FENCED = "+3V3"
EXTRA_CLASS_KEYS = ("clearance", "via_diameter", "via_drill")


def _items(board=BOARD):
    return pm.PcbModel.load(board).items()


def _copy_fixture(tmp_path, classes=None, assign=None, extra_board=""):
    """Fixture copy with extra net classes / assignments / board text."""
    dest = tmp_path / "stitch"
    shutil.copytree(FIX, dest)
    pro = dest / "rc_led_zone.kicad_pro"
    data = json.loads(pro.read_text())
    data["net_settings"]["classes"].extend(classes or [])
    data["net_settings"]["netclass_assignments"] = assign or {}
    pro.write_text(json.dumps(data))
    board = dest / "rc_led_zone.kicad_pcb"
    if extra_board:
        text = board.read_text().rstrip()
        assert text.endswith(")")
        board.write_text(text[:-1] + extra_board + "\n)\n")
    return str(board)


def _cands(result):
    assert result["status"] == "ok", result
    return result["candidates"]


def _straight(net=FENCED):
    return [s for s in _items()["segments"] if s["net"] == net]


def _frame(seg, p):
    """(distance along the segment, signed distance from its centreline)."""
    (x1, y1), (x2, y2) = seg["start"], seg["end"]
    length = math.hypot(x2 - x1, y2 - y1)
    ux, uy = (x2 - x1) / length, (y2 - y1) / length
    dx, dy = p[0] - x1, p[1] - y1
    return dx * ux + dy * uy, -dx * uy + dy * ux


def test_notice_is_in_the_module():
    text = open(os.path.join(ROOT, "scripts", "netloom", "via_stitch.py"), encoding="utf-8").read()
    for line in ("MIT License",
                 "Permission is hereby granted, free of charge, to any person obtaining a copy",
                 'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR',
                 "SOFTWARE."):
        assert line in text
    assert "ViaStitcher" in text


def test_defaults():
    assert (vs.DEFAULT_MODE, vs.DEFAULT_PITCH, vs.DEFAULT_INSET, vs.DEFAULT_NET) == \
        ("grid", 2.5, 1.0, "GND")
    assert vs.stitch(BOARD) == vs.stitch(BOARD, net="GND", mode="grid", pitch=2.5, inset=1.0)


def test_pitch_and_inset_overrides_change_the_result():
    base = _cands(vs.stitch(BOARD))
    assert len(_cands(vs.stitch(BOARD, pitch=1.5))) > len(base)
    assert len(_cands(vs.stitch(BOARD, pitch=5.0))) < len(base)
    wide = _cands(vs.stitch(BOARD, inset=3.0))
    assert wide != base and len(wide) < len(base)


@pytest.mark.parametrize("mode,fence", [("grid", None), ("edge", None), ("fence", FENCED)])
def test_every_candidate_is_on_the_stitch_net(mode, fence):
    cands = _cands(vs.stitch(BOARD, mode=mode, fence_net=fence))
    assert cands
    assert {c["net"] for c in cands} == {"GND"}
    other = _cands(vs.stitch(BOARD, net="LED_A", mode="fence", fence_net=FENCED))
    assert other and {c["net"] for c in other} == {"LED_A"}


def test_fence_needs_a_fenced_net():
    for bad in (None, "GND", "NOPE"):
        r = vs.stitch(BOARD, mode="fence", fence_net=bad)
        assert r["status"] == "refused" and r["candidates"] == []
    assert vs.stitch(BOARD, mode="spiral")["status"] == "refused"
    assert vs.stitch(BOARD, net="NOPE")["status"] == "refused"


def test_size_and_drill_come_from_the_stitch_net_class(tmp_path):
    board = _copy_fixture(
        tmp_path,
        classes=[{"name": "Stitch", "via_diameter": 0.8, "via_drill": 0.4},
                 {"name": "Power", "via_diameter": 1.2, "via_drill": 0.6}],
        assign={"GND": "Stitch", FENCED: "Power"})
    for mode, fence in (("grid", None), ("edge", None), ("fence", FENCED)):
        cands = _cands(vs.stitch(board, mode=mode, fence_net=fence))
        assert cands
        assert {(c["size"], c["drill"]) for c in cands} == {(0.8, 0.4)}
    default = _cands(vs.stitch(BOARD))
    assert {(c["size"], c["drill"]) for c in default} == {(0.6, 0.3)}


def _fill_layers(items, p):
    return [f["layer"] for z in items["zones"] if z["net"] == "GND" and not z["keepout"]
            for f in z["fills"] if pm._point_in_poly(p, f["pts"])]


def _fill_edge_distance(items, p):
    best = math.inf
    for z in items["zones"]:
        if z["net"] != "GND" or z["keepout"]:
            continue
        for f in z["fills"]:
            pts = f["pts"]
            edges = [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]
            # zero-width fracture slits (edge walked in both directions) are
            # not copper boundary
            seen = {(round(a[0], 4), round(a[1], 4), round(b[0], 4), round(b[1], 4))
                    for a, b in edges}
            for a, b in edges:
                if (round(b[0], 4), round(b[1], 4), round(a[0], 4), round(a[1], 4)) in seen:
                    continue
                best = min(best, pm.seg_point_distance(p, a, b))
    return best


def test_grid_sits_on_two_layers_and_inside_the_inset():
    items = _items()
    cands = _cands(vs.stitch(BOARD))
    assert cands
    for c in cands:
        p = (c["x"], c["y"])
        assert len(set(_fill_layers(items, p))) >= 2, c
        assert _fill_edge_distance(items, p) >= 1.0 - 1e-6, c


def test_edge_follows_the_inset_line():
    items = _items()
    cands = _cands(vs.stitch(BOARD, mode="edge"))
    assert cands
    for c in cands:
        p = (c["x"], c["y"])
        assert len(set(_fill_layers(items, p))) >= 2
        assert abs(_fill_edge_distance(items, p) - 1.0) <= 1.0, c
    # the outline is walked, the interior is not: edge points hug the border
    assert max(_fill_edge_distance(items, (c["x"], c["y"])) for c in cands) < 1.01
    assert len(cands) != len(_cands(vs.stitch(BOARD)))


def test_fracture_slits_are_not_an_outline():
    # a row beside a zero-width slit in the middle of copper is no edge candidate
    items = _items()
    cands = _cands(vs.stitch(BOARD, mode="edge"))
    band = [c for c in cands if 113.5 < c["y"] < 116.5 and c["x"] < 121]
    for c in band:
        assert _fill_edge_distance(items, (c["x"], c["y"])) < 1.01, c
    # grid keeps the interior point that a slit used to suppress
    grid = _cands(vs.stitch(BOARD))
    assert any(abs(c["y"] - 114.0) < 0.01 and c["x"] < 109 for c in grid)


def test_fence_offsets_from_the_track_edge_on_both_sides():
    segs = _straight()
    cands = _cands(vs.stitch(BOARD, mode="fence", fence_net=FENCED))
    clearance, radius = 0.2, 0.3
    sides = {}
    for c in cands:
        hit = None
        for i, s in enumerate(segs):
            along, side = _frame(s, (c["x"], c["y"]))
            length = math.hypot(s["end"][0] - s["start"][0], s["end"][1] - s["start"][1])
            off = s["width"] / 2 + clearance + radius
            if -0.01 <= along <= length + 0.01 and abs(abs(side) - off) <= 0.01:
                hit = i
                sides.setdefault(i, set()).add(side > 0)
        assert hit is not None, c
    assert any(v == {True, False} for v in sides.values())


def test_fence_clearance_is_the_larger_class_clearance(tmp_path):
    board = _copy_fixture(tmp_path, classes=[{"name": "Power", "clearance": 0.4}],
                          assign={FENCED: "Power"})
    cands = _cands(vs.stitch(board, mode="fence", fence_net=FENCED))
    assert cands
    for c in cands:
        offsets = []
        for s in _straight():
            along, side = _frame(s, (c["x"], c["y"]))
            offsets.append(abs(abs(side) - (s["width"] / 2 + 0.4 + 0.3)))
        assert min(offsets) <= 0.01, c
    # the smaller class never lowers it: stitch net 0.5 beats fenced net 0.2
    board = _copy_fixture(tmp_path / "b", classes=[{"name": "Stitch", "clearance": 0.5}],
                          assign={"GND": "Stitch"})
    for c in _cands(vs.stitch(board, mode="fence", fence_net=FENCED)):
        assert min(abs(abs(_frame(s, (c["x"], c["y"]))[1]) - (s["width"] / 2 + 0.5 + 0.3))
                   for s in _straight()) <= 0.01


def test_design_rules_back_a_class_without_values(tmp_path):
    board = _copy_fixture(tmp_path)
    pro = os.path.splitext(board)[0] + ".kicad_pro"
    data = json.loads(open(pro).read())
    default = data["net_settings"]["classes"][0]
    for key in EXTRA_CLASS_KEYS:
        default.pop(key)
    data["board"] = {"design_settings": {"rules": {
        "min_clearance": 0.35, "min_via_diameter": 0.5, "min_through_hole_diameter": 0.25}}}
    open(pro, "w").write(json.dumps(data))
    cands = _cands(vs.stitch(board, mode="fence", fence_net=FENCED))
    assert cands and {(c["size"], c["drill"]) for c in cands} == {(0.5, 0.25)}
    seg = _straight()[0]
    assert any(abs(abs(_frame(seg, (c["x"], c["y"]))[1]) - (seg["width"] / 2 + 0.35 + 0.25)) <= 0.01
               for c in cands)


def test_arc_tracks_get_no_fence(tmp_path):
    arc = ('\n\t(arc\n\t\t(start 102 116)\n\t\t(mid 104 117)\n\t\t(end 106 116)\n'
           '\t\t(width 0.3)\n\t\t(layer "F.Cu")\n\t\t(net "%s")\n'
           '\t\t(uuid "11111111-2222-3333-4444-555555555555")\n\t)' % FENCED)
    plain = _cands(vs.stitch(BOARD, mode="fence", fence_net=FENCED))
    with_arc = _cands(vs.stitch(_copy_fixture(tmp_path, extra_board=arc),
                                mode="fence", fence_net=FENCED))
    assert with_arc == plain
    only_arc = _copy_fixture(tmp_path / "o", extra_board=arc.replace(FENCED, "LED_A"))
    assert _cands(vs.stitch(only_arc, mode="fence", fence_net=FENCED)) == plain


def test_arc_of_another_net_blocks_candidates(tmp_path):
    first = _cands(vs.stitch(BOARD, mode="fence", fence_net=FENCED))[0]
    arc = ('\n\t(arc\n\t\t(start %s %s)\n\t\t(mid %s %s)\n\t\t(end %s %s)\n'
           '\t\t(width 0.3)\n\t\t(layer "B.Cu")\n\t\t(net "LED_A")\n'
           '\t\t(uuid "11111111-2222-3333-4444-555555555556")\n\t)'
           % (first["x"] - 0.5, first["y"], first["x"], first["y"] + 0.3,
              first["x"] + 0.5, first["y"]))
    blocked = _cands(vs.stitch(_copy_fixture(tmp_path, extra_board=arc),
                               mode="fence", fence_net=FENCED))
    assert (first["x"], first["y"]) not in {(c["x"], c["y"]) for c in blocked}


@pytest.mark.parametrize("mode,fence", [("grid", None), ("edge", None), ("fence", FENCED)])
def test_no_candidate_in_the_keepout(mode, fence):
    x0, y0, x1, y1 = KEEPOUT
    for c in _cands(vs.stitch(BOARD, mode=mode, fence_net=fence)):
        assert not (x0 - 0.3 < c["x"] < x1 + 0.3 and y0 - 0.3 < c["y"] < y1 + 0.3), c


@pytest.mark.parametrize("mode,fence", [("grid", None), ("edge", None), ("fence", FENCED)])
def test_keepout_removes_candidates_it_covers(tmp_path, mode, fence):
    """The fixture's own keepout sits where the pour has a hole, so move it over
    the top-left of the board and compare against the board without it."""
    x0, y0, x1, y1 = 100.0, 100.0, 110.0, 108.0
    board = _copy_fixture(tmp_path)
    text = open(board, encoding="utf-8").read()
    old = "(xy 122 110) (xy 127 110) (xy 127 115) (xy 122 115)"
    assert old in text
    open(board, "w", encoding="utf-8").write(text.replace(
        old, "(xy %s %s) (xy %s %s) (xy %s %s) (xy %s %s)" % (x0, y0, x1, y0, x1, y1, x0, y1)))

    def inside(c):
        return x0 - 0.3 < c["x"] < x1 + 0.3 and y0 - 0.3 < c["y"] < y1 + 0.3

    free = _cands(vs.stitch(BOARD, mode=mode, fence_net=fence))
    kept = _cands(vs.stitch(board, mode=mode, fence_net=fence))
    assert any(inside(c) for c in free)            # the keepout has something to remove
    assert kept and not any(inside(c) for c in kept)
    assert [c for c in free if not inside(c)] == kept


def _pad_gap(p, pad):
    w, h = pad["size"]
    if round(pad["rot"]) % 180 == 90:
        w, h = h, w
    dx = max(abs(p[0] - pad["at"][0]) - w / 2, 0.0)
    dy = max(abs(p[1] - pad["at"][1]) - h / 2, 0.0)
    return math.hypot(dx, dy)


@pytest.mark.parametrize("mode,fence", [("grid", None), ("edge", None), ("fence", FENCED)])
def test_no_overlap_with_other_nets(mode, fence):
    items = _items()
    cands = _cands(vs.stitch(BOARD, mode=mode, fence_net=fence))
    assert cands
    for c in cands:
        p, r = (c["x"], c["y"]), c["size"] / 2
        for pad in items["pads"]:
            if pad["net"] != "GND":
                assert _pad_gap(p, pad) - r >= 0.2 - 1e-3, (c, pad["ref"])
        for s in items["segments"]:
            if s["net"] != "GND":
                gap = pm.seg_point_distance(p, s["start"], s["end"]) - s["width"] / 2 - r
                assert gap >= 0.2 - 1e-3, (c, s["net"])
        for v in items["vias"]:
            if v["net"] != "GND":
                assert math.hypot(p[0] - v["at"][0], p[1] - v["at"][1]) - v["size"] / 2 - r >= 0.2 - 1e-3


def test_one_layer_pour_is_refused():
    for mode in ("grid", "edge"):
        r = vs.stitch(SAMPLE_BOARD, mode=mode)
        assert r["status"] == "refused" and r["candidates"] == []
        assert "second layer" in r["message"]


def test_board_bytes_stay_the_same():
    digests = []
    for board in (BOARD, SAMPLE_BOARD):
        before = hashlib.sha256(open(board, "rb").read()).hexdigest()
        for mode, fence in (("grid", None), ("edge", None), ("fence", FENCED)):
            vs.stitch(board, mode=mode, fence_net=fence)
        digests.append(before == hashlib.sha256(open(board, "rb").read()).hexdigest())
    assert all(digests)


@needs_kicad_python
def test_grid_candidates_lie_in_pcbnew_gnd_fill_on_both_layers():
    """pcbnew itself agrees: each grid candidate is inside GND's filled copper on F.Cu and B.Cu."""
    cands = _cands(vs.stitch(BOARD, mode="grid"))
    assert cands
    snippet = (
        "import json, sys, pcbnew\n"
        "b = pcbnew.LoadBoard(sys.argv[1])\n"
        "pts = json.loads(sys.argv[2])\n"
        "out = []\n"
        "for x, y in pts:\n"
        "    p = pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))\n"
        "    n = 0\n"
        "    for z in b.Zones():\n"
        "        if z.GetNetname() != 'GND' or z.GetIsRuleArea():\n"
        "            continue\n"
        "        for layer in (pcbnew.F_Cu, pcbnew.B_Cu):\n"
        "            if z.IsOnLayer(layer) and z.HitTestFilledArea(layer, p):\n"
        "                n += 1\n"
        "    out.append(n)\n"
        "print(json.dumps(out))\n")
    pts = [[c["x"], c["y"]] for c in cands]
    proc = common.run_in(_kicad_python(), snippet, args=[BOARD, json.dumps(pts)])
    assert proc.returncode == 0, proc.stderr[-400:]
    assert all(n >= 2 for n in json.loads(proc.stdout.strip().splitlines()[-1]))

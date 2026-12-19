"""tests/test_agent_place_group.py - design.place-group (T1: region + cluster).

Boards are written by the test (no KiCad needed) and driven through the tool
layer the agent calls (agent_core.execute_tool).
"""
import hashlib
import math
import os
import sys
import tempfile
import uuid

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import agent_board  # noqa: E402
import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model  # noqa: E402

BOARD = "t.kicad_pcb"
NETS = ["A", "B", "C"]


def _fp(ref, x, y, locked=False, layer="F.Cu", pads=None, rot=0):
    """pads: [(number, dx, dy, net)] in footprint coordinates; default two pads."""
    pads = pads or [(1, -1.0, 0, None), (2, 1.0, 0, None)]
    pad_text = ""
    for n, dx, dy, net in pads:
        pad_text += ('(pad "%s" smd rect (at %s %s) (size 1 1.2) (layers "%s") %s(uuid "%s"))\n'
                     % (n, dx, dy, layer, '(net %d "%s") ' % (NETS.index(net) + 1, net)
                        if net else "", uuid.uuid4()))
    pads = pad_text
    return ('(footprint "X" (layer "%s") (uuid "%s") (at %s %s%s)%s\n'
            '(property "Reference" "%s" (at 0 -2 0) (layer "F.SilkS") (uuid "%s"))\n'
            '(property "Value" "v" (at 0 2 0) (layer "F.Fab") (uuid "%s"))\n%s)\n'
            % (layer, uuid.uuid4(), x, y, " %s" % rot if rot else "", " (locked yes)" if locked else "", ref,
               uuid.uuid4(), uuid.uuid4(), pads))


def _board(parts, outline=(100, 100, 160, 140)):
    text = ('(kicad_pcb (version 20240108) (generator "pcbnew")\n'
            '(general (thickness 1.6))\n(layers (0 "F.Cu" signal) (2 "B.Cu" signal) '
            '(25 "Edge.Cuts" user))\n(net 0 "")\n'
            + "".join('(net %d "%s")\n' % (i + 1, n) for i, n in enumerate(NETS)))
    if outline:
        text += ('(gr_rect (start %s %s) (end %s %s) (stroke (width 0.1) (type default)) '
                 '(fill no) (layer "Edge.Cuts") (uuid "%s"))\n' % (*outline, uuid.uuid4()))
    return text + "".join(_fp(p[0], p[1], p[2], **(p[3] if len(p) > 3 else {}))
                          for p in parts) + ")\n"


# R1..R3 lie outside the outline, U1 inside, K1 is locked
PARTS = [("R1", 100, 150), ("R2", 105, 150), ("R3", 110, 150),
         ("U1", 130, 120), ("K1", 150, 110, {"locked": True})]


def write(root, parts, **kw):
    with open(os.path.join(root, BOARD), "w") as fh:
        fh.write(_board(parts, **kw))


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    root = str(tmp_path)
    write(root, PARTS)
    return root


def call(root, _auto=False, **args):
    return ac.execute_tool(root, "design.place-group", args, auto_apply_small=_auto)


def digest(root):
    with open(os.path.join(root, BOARD), "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def fps(root):
    m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    return {f["reference"]: f for f in m.footprints()}


def boxes(root):
    m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    return {r: p["box"] for r, p in agent_board._part_boxes(m, m.items()).items()}


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def apply_all(root):
    return ac.execute_tool(root, "agent.ghosts", {"action": "apply", "id": "*"})


# ---- schema ------------------------------------------------------------------ #

def test_tool_is_offered_whitelisted_and_labelled():
    tools = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    fn = tools["design.place-group"]
    assert len(fn["description"]) > 30
    assert {"refs", "mode", "region", "edge", "side", "pitch", "angle", "file"} \
        <= set(fn["parameters"]["properties"])
    assert "design.place-group" in ac.EXTRA_TOOLS
    assert ac._LABELS["design.place-group"]


# ---- validation -------------------------------------------------------------- #

@pytest.mark.parametrize("args", [
    {"refs": ["R1"], "mode": "spiral"},
    {"refs": ["R1"]},
    {"refs": [], "mode": "cluster"},
    {"refs": ["ZZ9"], "mode": "cluster"},
    {"refs": ["R1"], "mode": "region", "region": [1, 2, 3]},
    {"refs": ["R1"], "mode": "region", "region": "middle"},
    {"refs": ["R1"], "mode": "region", "region": [5, 5, 1, 1]},
    {"refs": ["R1"], "mode": "region", "region": [0, 0, "a", 1]},
    {"refs": ["R1"], "mode": "cluster", "side": "In1.Cu"},
    {"refs": ["R1"], "mode": "cluster", "pitch": -1},
    {"refs": ["R1"], "mode": "cluster", "pitch": "wide"},
    {"refs": ["R1"], "mode": "cluster", "angle": "x"},
])
def test_bad_input_is_a_structured_error_and_stages_nothing(proj, args):
    before = digest(proj)
    out = call(proj, **args)
    assert out["ok"] is False and out["error"] and out["code"]
    assert ev.read_ghosts(proj) == [] and digest(proj) == before


def test_locked_refs_are_refused_by_name(proj):
    before = digest(proj)
    out = call(proj, refs=["R1", "K1"], mode="cluster")
    assert out["ok"] is False and out["refs"] == ["K1"] and out["error"] == "locked"
    assert "K1" in out["reason"]
    assert ev.read_ghosts(proj) == [] and digest(proj) == before


# ---- region ------------------------------------------------------------------ #

def test_region_rect_places_inside_without_overlap(proj):
    rect = [101, 101, 121, 111]
    group = ["R1", "R2", "R3"]
    out = call(proj, refs=group, mode="region", region=rect)
    assert out["ok"] and out["applied"] is False and out["pending"]
    apply_all(proj)
    b = boxes(proj)
    for r in group:
        assert rect[0] <= b[r][0] and b[r][2] <= rect[2]
        assert rect[1] <= b[r][1] and b[r][3] <= rect[3]
        assert not overlap(b[r], b["U1"]) and not overlap(b[r], b["K1"])
    for i, r in enumerate(group):
        for s in group[i + 1:]:
            assert not overlap(b[r], b[s])


def test_region_zone_uses_outer_third(proj):
    assert call(proj, refs=["R1", "R2"], mode="region", region="left")["ok"]
    apply_all(proj)
    b = boxes(proj)
    for r in ("R1", "R2"):
        assert 100 <= b[r][0] and b[r][2] <= 100 + 60 / 3.0 + 1e-6


def test_region_zone_needs_an_outline(proj):
    write(proj, PARTS, outline=None)
    out = call(proj, refs=["R1"], mode="region", region="top")
    assert out["ok"] is False and out["code"]
    assert ev.read_ghosts(proj) == []


def test_region_that_is_too_small_names_the_refs(proj):
    before = digest(proj)
    out = call(proj, refs=["R1", "R2", "R3"], mode="region", region=[101, 101, 106, 105])
    assert out["ok"] is False and out["refs"]
    assert set(out["refs"]) <= {"R1", "R2", "R3"}
    assert ev.read_ghosts(proj) == [] and digest(proj) == before


# ---- cluster ----------------------------------------------------------------- #

def test_cluster_equals_autoplace_for_the_same_parts(proj):
    assert call(proj, refs=["R1", "R2", "R3"], mode="cluster")["ok"]
    apply_all(proj)
    got = {r: (f["at"], f["rot"]) for r, f in fps(proj).items()}
    write(proj, PARTS)
    ref = ac.execute_tool(proj, "design.autoplace", {}, apply_mode="all")
    want = {r: (f["at"], f["rot"]) for r, f in fps(proj).items()}
    assert ref["placed"] and got == want


# ---- side, ghost, undo ------------------------------------------------------- #

def test_side_b_flips_and_undo_restores_everything(proj):
    old = fps(proj)
    before = digest(proj)
    out = call(proj, _auto=True, refs=["R1", "R2"], mode="cluster", side="B.Cu")
    assert out["ok"] and out["applied"] is False and isinstance(out["pending"], str)
    assert digest(proj) == before
    assert ac.execute_tool(proj, "agent.ghosts", {"action": "list"})["count"] == 1
    assert apply_all(proj)["ok"]
    new = fps(proj)
    assert new["R1"]["layer"] == "B.Cu" and new["R2"]["layer"] == "B.Cu"
    assert new["R3"]["layer"] == "F.Cu"
    ev.model_edit_apply(proj, {"kind": "pcb", "file": BOARD, "op": "undo", "args": {}})
    back = fps(proj)
    for r in ("R1", "R2"):
        assert (back[r]["at"], back[r]["rot"], back[r]["layer"]) == \
            (old[r]["at"], old[r]["rot"], old[r]["layer"])


def test_without_side_layers_stay(proj):
    write(proj, [("R1", 100, 150, {"layer": "B.Cu"}), ("U1", 130, 120)])
    assert call(proj, refs=["R1"], mode="cluster")["ok"]
    apply_all(proj)
    assert fps(proj)["R1"]["layer"] == "B.Cu"


def test_dismiss_leaves_board_untouched(proj):
    before = digest(proj)
    out = call(proj, refs=["R1"], mode="cluster")
    ac.execute_tool(proj, "agent.ghosts", {"action": "dismiss", "id": out["pending"]})
    assert digest(proj) == before and ev.read_ghosts(proj) == []


# ---- edge, row, ring (T2) ---------------------------------------------------- #

# a connector: its pad 1 (net A, shared with outside parts) lies on the +x side,
# pad 2 (net B, one outside part) on the -x side -> the connector side is +x
CONN = [(1, 4.0, 0, "A"), (2, -4.0, 0, "B")]
LED = [(1, -1.0, 0, "A"), (2, 1.0, 0, "C")]
SIDE_ROT = {"right": 0, "top": 90, "left": 180, "bottom": 270}
OUTLINE = (100, 100, 160, 140)


def conn_board(extra=()):
    return [("J1", 130, 150, {"pads": CONN}), ("J2", 140, 150, {"pads": CONN}),
            ("R1", 120, 120, {"pads": [(1, -1.0, 0, "A"), (2, 1.0, 0, "B")]}),
            ("R2", 125, 125, {"pads": [(1, -1.0, 0, "A"), (2, 1.0, 0, "C")]})] + list(extra)


@pytest.fixture
def cproj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    root = str(tmp_path)
    write(root, conn_board())
    return root


@pytest.mark.parametrize("edge", ["left", "right", "top", "bottom"])
def test_edge_touches_the_edge_and_connector_faces_out(cproj, edge):
    out = call(cproj, refs=["J1", "J2"], mode="edge", edge=edge)
    assert out["ok"] and out["applied"] is False and out["pending"]
    assert apply_all(cproj)["ok"]
    b, f = boxes(cproj), fps(cproj)
    idx = {"left": 0, "top": 1, "right": 2, "bottom": 3}[edge]
    for r in ("J1", "J2"):
        # the pads (no graphics here) keep the 1 mm copper-to-edge clearance: the body
        # box, BODY_PAD around them, sits that much closer
        assert abs(abs(b[r][idx] - OUTLINE[idx]) - (1.0 - agent_board.BODY_PAD)) < 0.01
        assert f[r]["rot"] % 360 == SIDE_ROT[edge]
        assert b[r][0] >= 100 - 0.01 and b[r][2] <= 160 + 0.01
        assert b[r][1] >= 100 - 0.01 and b[r][3] <= 140 + 0.01
        for o in ("R1", "R2"):
            assert not overlap(b[r], b[o])
    assert not overlap(b["J1"], b["J2"])


def test_edge_connector_side_follows_the_outside_connections(cproj):
    # swapped nets: now the -x pad has more outside connections
    write(cproj, [("J1", 130, 150, {"pads": [(1, 4.0, 0, "B"), (2, -4.0, 0, "A")]}),
                  ("R1", 120, 120, {"pads": [(1, -1.0, 0, "A"), (2, 1.0, 0, "B")]}),
                  ("R2", 125, 125, {"pads": [(1, -1.0, 0, "A"), (2, 1.0, 0, "C")]})])
    assert call(cproj, refs=["J1"], mode="edge", edge="left")["ok"]
    apply_all(cproj)
    assert fps(cproj)["J1"]["rot"] % 360 == 0         # the -x pad already faces left


@pytest.mark.parametrize("args", [{"mode": "edge"}, {"mode": "edge", "edge": "middle"}])
def test_edge_needs_a_known_edge(cproj, args):
    before = digest(cproj)
    out = call(cproj, refs=["J1"], **args)
    assert out["ok"] is False and out["code"]
    assert ev.read_ghosts(cproj) == [] and digest(cproj) == before


def test_edge_without_outline_is_a_structured_error(cproj):
    write(cproj, conn_board(), outline=None)
    before = digest(cproj)
    out = call(cproj, refs=["J1"], mode="edge", edge="left")
    assert out["ok"] is False and out["code"] == "no-outline"
    assert ev.read_ghosts(cproj) == [] and digest(cproj) == before


def test_edge_refuses_locked_and_stages_one_ghost(cproj):
    write(cproj, conn_board([("K1", 150, 110, {"locked": True})]))
    out = call(cproj, refs=["J1", "K1"], mode="edge", edge="left")
    assert out["ok"] is False and out["refs"] == ["K1"]
    out = call(cproj, _auto=True, refs=["J1", "J2"], mode="edge", edge="top")
    assert out["ok"] and out["applied"] is False
    assert len(ev.read_ghosts(cproj)) == 1


def centres(root, refs):
    f = fps(root)
    return [f[r]["at"] for r in refs]


def test_row_has_equal_pitch_in_the_given_order(cproj):
    refs = ["R2", "R1", "J2"]
    assert call(cproj, refs=refs, mode="row", pitch=8)["ok"]
    apply_all(cproj)
    pts = centres(cproj, refs)
    assert len({round(p[1], 3) for p in pts}) == 1
    assert [round(pts[i + 1][0] - pts[i][0], 3) for i in range(2)] == [8.0, 8.0]
    assert all(f["rot"] == 0 for f in fps(cproj).values() if f["reference"] in refs)


def test_row_default_pitch_is_largest_body_plus_spacing(cproj):
    refs = ["J1", "R1", "R2"]
    assert call(cproj, refs=refs, mode="row")["ok"]
    apply_all(cproj)
    b = boxes(cproj)
    want = 10.0 + agent_board.PLACE_SPACING        # J: pads at +-4, 1 wide, +0.5 padding
    pts = centres(cproj, refs)
    assert [round(pts[i + 1][0] - pts[i][0], 3) for i in range(2)] == [want, want]
    assert all(OUTLINE[0] <= b[r][0] and b[r][2] <= OUTLINE[2] for r in refs)


@pytest.mark.parametrize("edge,axis", [("top", 1), ("bottom", 1), ("left", 0), ("right", 0)])
def test_row_along_an_edge(cproj, edge, axis):
    refs = ["R1", "R2"]
    assert call(cproj, refs=refs, mode="row", edge=edge, pitch=6)["ok"]
    apply_all(cproj)
    pts = centres(cproj, refs)
    other = 1 - axis
    assert abs(pts[0][axis] - pts[1][axis]) < 1e-6          # one line
    assert abs(abs(pts[1][other] - pts[0][other]) - 6) < 1e-6
    third = (OUTLINE[axis + 2] - OUTLINE[axis]) / 3.0
    if edge in ("top", "left"):
        assert pts[0][axis] < OUTLINE[axis] + third
    else:
        assert pts[0][axis] > OUTLINE[axis + 2] - third


def test_row_in_a_region(cproj):
    rect = [105, 105, 125, 115]
    assert call(cproj, refs=["R1", "R2"], mode="row", region=rect, pitch=5)["ok"]
    apply_all(cproj)
    b = boxes(cproj)
    for r in ("R1", "R2"):
        assert rect[0] <= b[r][0] and b[r][2] <= rect[2]
        assert rect[1] <= b[r][1] and b[r][3] <= rect[3]


def test_row_with_angle(cproj):
    assert call(cproj, refs=["R1", "R2"], mode="row", angle=90)["ok"]
    apply_all(cproj)
    f = fps(cproj)
    assert f["R1"]["rot"] % 360 == 90 and f["R2"]["rot"] % 360 == 90


def test_row_avoids_parts_outside_the_group(cproj):
    write(cproj, conn_board([("U1", 130, 110, {"pads": [(1, -20, 0, None), (2, 20, 0, None)]})]))
    assert call(cproj, refs=["R1", "R2"], mode="row", pitch=6)["ok"]
    apply_all(cproj)
    b = boxes(cproj)
    assert not overlap(b["R1"], b["U1"]) and not overlap(b["R2"], b["U1"])
    assert b["R1"][0] >= 100 and b["R2"][2] <= 160


def test_row_without_room_stages_nothing(cproj):
    before = digest(cproj)
    out = call(cproj, refs=["R1", "R2"], mode="row", pitch=100)
    assert out["ok"] is False and out["code"] == "no-room"
    assert ev.read_ghosts(cproj) == [] and digest(cproj) == before


@pytest.mark.parametrize("mode", ["row", "ring"])
@pytest.mark.parametrize("extra", [{"pitch": 0}, {"pitch": -2}, {"angle": "x"}, {"angle": True}])
def test_row_and_ring_validate_pitch_and_angle(cproj, mode, extra):
    out = call(cproj, refs=["R1", "R2"], mode=mode, **extra)
    assert out["ok"] is False and out["code"]
    assert ev.read_ghosts(cproj) == []


def test_row_and_ring_need_an_outline_or_region(cproj):
    write(cproj, conn_board(), outline=None)
    for mode in ("row", "ring"):
        out = call(cproj, refs=["R1", "R2"], mode=mode)
        assert out["ok"] is False and out["code"] == "no-outline"


def test_ring_is_evenly_spaced_around_the_outline_centre(cproj):
    refs = ["R1", "R2", "J2", "J1"]
    assert call(cproj, refs=refs, mode="ring", pitch=12)["ok"]
    apply_all(cproj)
    pts = centres(cproj, refs)
    cx = sum(p[0] for p in pts) / 4.0
    cy = sum(p[1] for p in pts) / 4.0
    assert abs(cx - 130) < 0.01 and abs(cy - 120) < 0.01
    d = [math.dist(pts[i], pts[(i + 1) % 4]) for i in range(4)]
    assert all(abs(v - 12) < 0.01 for v in d)
    assert all(abs(math.dist(p, (cx, cy)) - 12 / math.sqrt(2)) < 0.01 for p in pts)


def test_ring_centres_in_the_region_and_avoids_others(cproj):
    refs = ["R1", "R2", "J2"]
    assert call(cproj, refs=refs, mode="ring", region=[110, 105, 150, 135], pitch=12)["ok"]
    apply_all(cproj)
    pts = centres(cproj, refs)
    assert abs(sum(p[0] for p in pts) / 3 - 130) < 0.01
    b = boxes(cproj)
    assert not overlap(b["J2"], b["R1"]) and not overlap(b["R1"], b["R2"])


# ---- the target scenario ----------------------------------------------------- #

def test_connectors_on_the_left_edge_and_leds_in_a_row_along_the_top(cproj):
    leds = ["D%d" % i for i in range(1, 6)]
    write(cproj, conn_board([(d, 105 + 3 * i, 150, {"pads": LED}) for i, d in enumerate(leds)]
                            + [("U1", 145, 125, {"pads": [(1, -3, 0, "A"), (2, 3, 0, "C")]})]))
    assert call(cproj, refs=["J1", "J2"], mode="edge", edge="left")["ok"]
    assert call(cproj, refs=leds, mode="row", edge="top")["ok"]    # planned with the first ghost
    assert len(ev.read_ghosts(cproj)) == 2
    assert apply_all(cproj)["ok"]
    f, b = fps(cproj), boxes(cproj)
    for r in ("J1", "J2"):
        assert abs(b[r][0] - (100 + 1.0 - agent_board.BODY_PAD)) < 0.01 and f[r]["rot"] % 360 == 180
    ys = {round(f[d]["at"][1], 3) for d in leds}
    xs = [f[d]["at"][0] for d in leds]
    assert len(ys) == 1 and 100 <= ys.pop() <= 100 + 40 / 3.0
    steps = {round(xs[i + 1] - xs[i], 3) for i in range(4)}
    assert len(steps) == 1 and steps.pop() > 0
    names = sorted(b)
    for i, r in enumerate(names):
        for s in names[i + 1:]:
            assert not overlap(b[r], b[s]), (r, s)


# ---- documentation ----------------------------------------------------------- #

def test_description_and_prompt_name_every_mode():
    tools = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    desc = tools["design.place-group"]["description"]
    for mode in ("region", "edge", "row", "ring", "cluster"):
        assert mode in desc
    assert "not available" not in desc
    prompt = ac.system_prompt(tempfile.gettempdir())
    assert "design.place-group" in prompt
    for mode in ("edge", "row", "ring"):
        assert mode in prompt

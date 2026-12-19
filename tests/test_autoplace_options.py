"""design.autoplace options: only, side, effort, decoupling, connectors, overflow."""

import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import agent_board  # noqa: E402
import agent_core as ac  # noqa: E402
import pcb_model  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_commands  # noqa: E402
import view_outline  # noqa: E402

BOARD = "t.kicad_pcb"
NETS = ["+3V3", "GND", "SIG1", "SIG2", "+5V", "VIN"]


def fp(ref, x, y, pads, lib="X", layer="F.Cu", locked=False, through=False):
    """pads: [(number, dx, dy, net, pintype)]"""
    text = ""
    for n, dx, dy, net, pintype in pads:
        text += ('(pad "%s" %s rect (at %s %s) (size 0.8 0.9) (layers %s) %s%s(uuid "%s"))\n'
                 % (n, "thru_hole" if through else "smd", dx, dy,
                    '"*.Cu" "*.Mask"' if through else '"%s"' % layer,
                    '(net %d "%s") ' % (NETS.index(net) + 1, net) if net else "",
                    '(pintype "%s") ' % pintype if pintype else "", uuid.uuid4()))
    return ('(footprint "%s" (layer "%s") (uuid "%s") (at %s %s)%s\n'
            '(property "Reference" "%s" (at 0 -2 0) (layer "F.SilkS") (uuid "%s"))\n'
            '(property "Value" "v" (at 0 2 0) (layer "F.Fab") (uuid "%s"))\n%s)\n'
            % (lib, layer, uuid.uuid4(), x, y, " (locked yes)" if locked else "", ref,
               uuid.uuid4(), uuid.uuid4(), text))


def ic(ref, x, y, vcc="+3V3", pintype="power_in", extra=()):
    """8 pads, 1.27 pitch: pad 8 = supply, 4 = GND, 1 and 2 = signals."""
    nets = {1: "SIG1", 2: "SIG2", 4: "GND", 8: vcc}
    nets.update(dict(extra))
    pads = []
    for i in range(4):
        pads.append((i + 1, -2.7, -1.905 + 1.27 * i, nets.get(i + 1),
                     "power_in" if i + 1 == 4 else "input"))
        pads.append((8 - i, 2.7, -1.905 + 1.27 * i, nets.get(8 - i),
                     pintype if 8 - i == 8 else "input"))
    return fp(ref, x, y, pads, lib="Package_SO:SOIC-8")


def cap(ref, x, y, a="+3V3", b="GND"):
    return fp(ref, x, y, [(1, -0.95, 0, a, "passive"), (2, 0.95, 0, b, "passive")])


def res(ref, x, y, a="SIG1", b="SIG2", **kw):
    return fp(ref, x, y, [(1, -0.95, 0, a, "passive"), (2, 0.95, 0, b, "passive")], **kw)


def conn(ref, x, y, lib="Connector_PinHeader_2.54mm:PinHeader_1x02", nets=("VIN", "GND")):
    return fp(ref, x, y, [(1, 0, -1.27, nets[0], "passive"), (2, 0, 1.27, nets[1], "passive")],
              lib=lib, through=True)


def board(parts, outline=(100, 100, 150, 140)):
    text = ('(kicad_pcb (version 20240108) (generator "pcbnew")\n(general (thickness 1.6))\n'
            '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n(net 0 "")\n'
            + "".join('(net %d "%s")\n' % (i + 1, n) for i, n in enumerate(NETS)))
    if outline:
        text += ('(gr_rect (start %s %s) (end %s %s) (stroke (width 0.1) (type default)) '
                 '(fill no) (layer "Edge.Cuts") (uuid "%s"))\n' % (*outline, uuid.uuid4()))
    return text + "".join(parts) + ")\n"


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    return str(tmp_path)


def write(root, parts, **kw):
    with open(os.path.join(root, BOARD), "w") as fh:
        fh.write(board(parts, **kw))


def run(root, **args):
    return ac.execute_tool(root, "design.autoplace", dict(args, file=BOARD),
                           apply_mode="all")


def state(root):
    m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    items = m.items()
    return ({f["reference"]: f for f in m.footprints()},
            {r: p["box"] for r, p in agent_board._part_boxes(m, items).items()},
            {(p["ref"], p["pad"]): p for p in items["pads"]})


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


ROW = [ic("U1", 100, 160), cap("C1", 110, 160), cap("C2", 115, 160), res("R1", 120, 160),
       res("R2", 125, 160), conn("J1", 130, 160)]


# ---- decoupling ---------------------------------------------------------------- #

def test_a_decoupling_cap_lands_within_3mm_of_its_ic_power_pin(root):
    write(root, ROW)
    out = run(root)
    assert out["ok"] and not out.get("not_placed"), out
    assert [d["cap"] for d in out["decoupled"]] == ["C1", "C2"]
    assert all(d["ic"] == "U1" and d["pin"] == "8" and d["gap_mm"] <= 3.0 for d in out["decoupled"])
    assert "decoupling_far" not in out
    _fps, boxes, pads = state(root)
    pin = pads[("U1", "8")]["bbox"]
    for ref in ("C1", "C2"):
        assert agent_board._box_gap(pads[(ref, "1")]["bbox"], pin) <= 3.0
    refs = sorted(boxes)
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            assert not overlap(boxes[a], boxes[b]), (a, b)


def test_a_rail_shared_by_two_ics_pairs_no_capacitor(root):
    write(root, [ic("U1", 100, 160), ic("U2", 112, 160), cap("C1", 122, 160)])
    out = run(root)
    assert out["ok"] and "decoupled" not in out and len(out["placed"]) == 3


def test_decoupling_can_be_switched_off(root):
    write(root, ROW)
    out = run(root, decoupling=False)
    assert out["ok"] and "decoupled" not in out


def test_without_pin_types_a_rail_name_and_ground_decide(root):
    write(root, [ic("U1", 100, 160, pintype=None), cap("C1", 110, 160),
                 fp("C2", 115, 160, [(1, -0.95, 0, "SIG1", None), (2, 0.95, 0, "GND", None)])])
    # no pad of the board carries a pin type at all
    text = open(os.path.join(root, BOARD)).read().replace('(pintype "power_in") ', "") \
        .replace('(pintype "input") ', "").replace('(pintype "passive") ', "")
    open(os.path.join(root, BOARD), "w").write(text)
    out = run(root)
    assert [d["cap"] for d in out.get("decoupled", [])] == ["C1"]


def test_a_cap_whose_ic_is_already_placed_goes_to_it(root):
    write(root, [ic("U1", 125, 120), cap("C1", 110, 160)])
    out = run(root)
    assert [p["ref"] for p in out["placed"]] == ["C1"]
    assert out["decoupled"][0]["gap_mm"] <= 3.0


# ---- connectors ---------------------------------------------------------------- #

def test_connectors_go_onto_the_nearest_edge(root):
    write(root, ROW)
    out = run(root)
    assert out["connectors"] == [{"ref": "J1", "edge": "bottom"}]
    _fps, boxes, _pads = state(root)
    # its pads keep the 1 mm clearance, the body (BODY_PAD around them) sits that much closer
    assert abs(boxes["J1"][3] - (140 - (1.0 - agent_board.BODY_PAD))) < 1e-6
    assert 100 <= boxes["J1"][0] and boxes["J1"][2] <= 150


def test_a_connector_footprint_counts_whatever_its_reference(root):
    write(root, [conn("K7", 90, 120)])
    out = run(root)
    assert out["connectors"] == [{"ref": "K7", "edge": "left"}]
    write(root, [conn("K7", 90, 120)])
    assert "connectors" not in run(root, connectors=False)


# ---- only / locked ------------------------------------------------------------- #

def test_only_places_just_the_named_parts_even_from_inside(root):
    write(root, [res("R1", 110, 160), res("R2", 115, 160), res("R3", 125, 120)])
    before = state(root)[0]
    out = run(root, only=["R3", "R1"])
    assert sorted(p["ref"] for p in out["placed"]) == ["R1", "R3"]
    after = state(root)[0]
    assert after["R2"]["at"] == before["R2"]["at"]


def test_only_refuses_unknown_and_locked_parts(root):
    write(root, [res("R1", 110, 160), res("R2", 115, 160, locked=True)])
    digest = open(os.path.join(root, BOARD)).read()
    assert "not on the board: R9" in run(root, only=["R9"])["error"]
    out = run(root, only=["R1", "R2"])
    assert not out["ok"] and out["refs"] == ["R2"] and out["error"] == "locked"
    assert open(os.path.join(root, BOARD)).read() == digest


def test_a_locked_part_outside_is_left_and_named(root):
    write(root, [res("R1", 110, 160), res("R2", 115, 160, locked=True)])
    out = run(root)
    assert [p["ref"] for p in out["placed"]] == ["R1"] and out["skipped_locked"] == ["R2"]


# ---- side ---------------------------------------------------------------------- #

def test_side_back_flips_the_placed_parts(root):
    write(root, [res("R1", 110, 160), res("R2", 115, 160), res("R3", 125, 120)])
    out = run(root, side="back")
    assert {p["layer"] for p in out["placed"]} == {"B.Cu"}
    fps = state(root)[0]
    assert fps["R1"]["layer"] == "B.Cu" and fps["R3"]["layer"] == "F.Cu"


def test_side_both_uses_the_back_for_what_does_not_fit(root):
    parts = [res("R%d" % i, 100 + 4 * i, 160) for i in range(1, 9)]
    write(root, parts, outline=(100, 100, 112, 109))
    front = run(root, side="front", margin=0.5, spacing=0.5)
    assert front["not_placed"]
    write(root, parts, outline=(100, 100, 112, 109))
    both = run(root, side="both", margin=0.5, spacing=0.5)
    layers = {p["layer"] for p in both["placed"]}
    assert layers == {"F.Cu", "B.Cu"} and len(both["placed"]) > len(front["placed"])


def test_through_hole_parts_block_both_sides(root):
    write(root, [conn("J1", 106, 104.5), res("R1", 110, 160)], outline=(100, 100, 112, 109))
    out = run(root, side="back", margin=0.5, spacing=0.5, connectors=False)
    _fps, boxes, _pads = state(root)
    assert out["placed"] and not overlap(boxes["J1"], boxes["R1"])


# ---- effort -------------------------------------------------------------------- #

def test_effort_is_repeatable_and_never_worse_than_one_pass(root):
    parts = [ic("U1", 100, 160), ic("U2", 112, 160, vcc="+5V")] + \
        [res("R%d" % i, 100 + 4 * i, 170, a="SIG%d" % (1 + i % 2), b="GND") for i in range(1, 7)]

    def total(**kw):
        write(root, parts)
        out = run(root, decoupling=False, **kw)
        m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
        items = m.items()
        boxes = agent_board._part_boxes(m, items)
        centres = {r: ((b["box"][0] + b["box"][2]) / 2, (b["box"][1] + b["box"][3]) / 2)
                   for r, b in boxes.items()}
        return agent_board._ratsnest(centres, agent_board._links(items)), out

    one, _ = total()
    many, out = total(effort=6)
    again, _ = total(effort=6)
    assert many <= one + 1e-9 and many == again and not out.get("not_placed")


@pytest.mark.parametrize("args,word", [
    ({"effort": 0}, "effort"), ({"effort": 99}, "effort"), ({"effort": 1.5}, "effort"),
    ({"side": "top"}, "side"), ({"decoupling": "yes"}, "decoupling"),
    ({"only": []}, "only"), ({"only": "R1"}, "only"), ({"connectors": 1}, "connectors"),
])
def test_bad_options_are_refused(root, args, word):
    write(root, ROW)
    before = open(os.path.join(root, BOARD)).read()
    out = run(root, **args)
    assert not out.get("ok") and word in str(out.get("error"))
    assert open(os.path.join(root, BOARD)).read() == before


# ---- overflow, grow ------------------------------------------------------------- #

def test_overflow_names_the_parts_and_suggests_a_size_that_works(root):
    parts = [ic("U1", 100, 160), ic("U2", 112, 160, vcc="+5V"), res("R1", 122, 160)]
    write(root, parts, outline=(100, 100, 110, 110))
    out = run(root)
    assert out["not_placed"] and out["suggested_size"][0] > 10
    w, h = out["suggested_size"]
    grown = view_outline.post(view_outline.PREFIX + "grow", {"file": BOARD, "width": w, "height": h}, root)
    assert grown["result"]["outline"] == [100.0, 100.0, 100 + w, 100 + h]
    assert grown["result"]["was"] == [10.0, 10.0]
    again = run(root)
    assert not again.get("not_placed")


def test_grow_is_one_undo_step_and_keeps_the_rect_uuid(root):
    write(root, [res("R1", 110, 105)], outline=(100, 100, 120, 110))
    path = os.path.join(root, BOARD)

    def rect():
        g = [g for g in pcb_model.PcbModel.load(path).items()["graphics"] if g["layer"] == "Edge.Cuts"]
        assert len(g) == 1
        return g[0]["uuid"], g[0]["pts"]

    before = rect()
    out = agent_board.grow_board(root, BOARD, {"width": 30, "height": 20})
    assert out["ok"] and out["size"] == [30.0, 20.0]
    assert rect() == (before[0], [[100.0, 100.0], [130.0, 120.0]])
    view_commands.apply("pcb", path, root, [{"op": "undo"}])
    assert rect() == before


@pytest.mark.parametrize("args,word", [
    ({"width": 10, "height": 30}, "never makes a side smaller"),
    ({"width": 20, "height": 10}, "already is"),
])
def test_grow_refusals(root, args, word):
    write(root, [res("R1", 110, 105)], outline=(100, 100, 120, 110))
    out = agent_board.grow_board(root, BOARD, args)
    assert not out["ok"] and word in out["error"]


def test_grow_refuses_other_outlines_and_bad_numbers(root):
    write(root, [res("R1", 110, 105)], outline=None)
    assert "no outline" in agent_board.grow_board(root, BOARD, {"width": 30, "height": 20})["error"]
    with pytest.raises(api.ApiError) as exc:
        view_outline.post(view_outline.PREFIX + "grow", {"file": BOARD, "width": "x", "height": 2}, root)
    assert exc.value.code == 400


# ---- the route ------------------------------------------------------------------ #

def test_the_route_runs_autoplace_and_returns_the_document(root):
    write(root, ROW)
    out = view_outline.autoplace({"file": BOARD, "only": ["R1", "R2"], "effort": 2}, root)
    assert sorted(p["ref"] for p in out["result"]["placed"]) == ["R1", "R2"]
    assert out["document"]["file"] == BOARD
    with pytest.raises(api.ApiError) as exc:
        view_outline.autoplace({"file": BOARD, "side": "top"}, root)
    assert exc.value.code == 400
    write(root, ROW, outline=None)
    with pytest.raises(api.ApiError) as exc:
        view_outline.autoplace({"file": BOARD}, root)
    assert exc.value.code == 409 and "no outline" in exc.value.reason


def test_the_tool_offers_the_options():
    spec = next(t["function"] for t in ac.tool_schemas()
                if t["function"]["name"] == "design.autoplace")
    props = spec["parameters"]["properties"]
    assert {"only", "side", "effort", "decoupling", "connectors", "spacing", "margin"} <= set(props)
    assert props["side"]["enum"] == ["front", "back", "both"]

"""Boards with 4 and 6 copper layers: tracks, vias, zones and checks on the inner layers."""

import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_core  # noqa: E402
import board_rules  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model  # noqa: E402
import view_commands as vc  # noqa: E402
import view_outline  # noqa: E402
import view_pcb  # noqa: E402
from netloomcore.board import document as board_document  # noqa: E402
from test_agent_new_project import needs_cli  # noqa: E402

PCB = "rc_led.kicad_pcb"
SIX = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
J1_GND = [105, 108.54]          # J1 pad 2: a through-hole pad on GND


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), path,
                    ignore=shutil.ignore_patterns(".netloom", "*.kicad_prl"))
    return path, os.path.join(path, PCB)


def layers(proj, count):
    path, _pcb = proj
    view_outline.setup_post({"file": PCB, "patch": {"layers": count}}, path)


def run(proj, *ops):
    path, pcb = proj
    return vc.apply("pcb", pcb, path, list(ops))


def items(proj):
    return pcb_model.PcbModel.load(proj[1]).items()


def test_the_model_knows_the_copper_of_the_board(proj):
    assert items(proj)["copper"] == ["F.Cu", "B.Cu"]
    layers(proj, 6)
    got = items(proj)
    assert got["copper"] == SIX
    assert {"In3.Cu", "In4.Cu"} <= pcb_model.known_layers(got)


def test_a_through_hole_pad_reaches_every_inner_layer(proj):
    layers(proj, 6)
    before = {s["uuid"] for s in items(proj)["segments"]}
    run(proj, {"op": "add-track", "points": [J1_GND, [112, 108.54]], "layer": "In3.Cu"})
    added = [s for s in items(proj)["segments"] if s["uuid"] not in before]
    assert [(s["layer"], s["net"]) for s in added] == [("In3.Cu", "GND")]
    pad = next(p for p in items(proj)["pads"] if p["net"] == "GND" and len(p["layers"]) > 2)
    assert pcb_model.layer_match("In4.Cu", pad["layers"])


@pytest.mark.parametrize("count", [2, 4])
def test_a_track_on_a_layer_the_board_lacks_is_refused(proj, count):
    if count != 2:
        layers(proj, count)
    with pytest.raises(vc.CommandError, match="the board has no copper layer In3.Cu"):
        run(proj, {"op": "add-track", "points": [[110, 112], [115, 112]], "layer": "In3.Cu",
                   "net": "GND"})


def test_a_through_via_is_checked_against_inner_copper(proj):
    layers(proj, 6)
    run(proj, {"op": "add-track", "points": [[110, 112], [120, 112]], "layer": "In2.Cu",
               "net": "GND", "width": 0.3})
    with pytest.raises(vc.CommandError, match="clearance violation.*In2.Cu"):
        run(proj, {"op": "add-via", "at": [115, 112], "net": "+3V3"})
    run(proj, {"op": "add-via", "at": [115, 112], "net": "GND"})          # same net: fine


def test_a_keepout_on_an_inner_layer_refuses_a_via(proj):
    layers(proj, 6)
    run(proj, {"op": "add-zone", "layers": ["In3.Cu"], "name": "KO-IN3",
               "points": [[120, 110], [126, 110], [126, 115], [120, 115]],
               "keepout": {"tracks": True, "vias": True}})
    with pytest.raises(vc.CommandError, match="keep-out KO-IN3 forbids via"):
        run(proj, {"op": "add-via", "at": [123, 112], "net": "GND"})
    run(proj, {"op": "add-track", "points": [[121, 112], [125, 112]], "layer": "F.Cu",
               "net": "GND"})                                            # F.Cu is not kept out


def test_a_zone_can_cover_several_inner_layers(proj):
    layers(proj, 6)
    run(proj, {"op": "add-zone", "net": "GND", "layers": ["In4.Cu", "In1.Cu"], "name": "PLANE",
               "points": [[101, 101], [129, 101], [129, 117], [101, 117]]})
    text = open(proj[1], encoding="utf-8").read()
    assert '(layers "In1.Cu" "In4.Cu")' in text                 # front to back, both kept
    zone = next(z for z in board_document.load_document(proj[1])[0]["zones"]
                if z["name"] == "PLANE")
    assert zone["layers"] == ["In1.Cu", "In4.Cu"] and zone["net"] == "GND"
    with pytest.raises(vc.CommandError, match="layers must be 1 to 6"):
        run(proj, {"op": "add-zone", "net": "GND", "layers": SIX + ["F.Cu"],
                   "points": [[101, 101], [129, 101], [129, 117]]})


def test_a_zone_on_a_missing_layer_is_refused(proj):
    with pytest.raises(vc.CommandError, match="no copper layer In1.Cu"):
        run(proj, {"op": "add-zone", "net": "GND", "layers": ["In1.Cu"],
                   "points": [[101, 101], [129, 101], [129, 117]]})


def test_the_rules_table_has_every_copper_layer(proj):
    layers(proj, 6)
    doc = board_document.load_document(proj[1])[0]
    board_rules.attach(proj[0], doc)
    assert doc["copper"] == SIX
    assert sorted(doc["rules"]["by_net_layer"]["GND"]) == sorted(SIX)


def test_view_pcb_names_the_inner_copper(proj):
    doc = board_document.load_document(proj[1])[0]
    with pytest.raises(view_pcb.ViewError, match="no inner copper"):
        view_pcb.resolve_layers(["inner copper"], doc)
    layers(proj, 6)
    doc = board_document.load_document(proj[1])[0]
    got = view_pcb.resolve_layers(["inner copper"], doc)
    assert sorted(got) == sorted(SIX[1:-1])
    assert sorted(view_pcb.resolve_layers(["all copper"], doc)) == sorted(SIX)


def test_ground_plane_refuses_a_layer_the_board_lacks(proj):
    out = agent_core.execute_tool(proj[0], "design.ground-plane",
                                  {"file": PCB, "layers": ["In1.Cu"]})
    assert not out["ok"] and "no copper layer In1.Cu" in out["error"], out


@needs_cli
def test_ground_plane_on_an_inner_layer_is_filled_by_kicad(proj):
    layers(proj, 6)
    out = agent_core.execute_tool(proj[0], "design.ground-plane",
                                  {"file": PCB, "layers": ["In1.Cu"]})
    assert out["ok"] and out["pending"], out                 # staged, the user applies it
    report, err = ev.ghost_resolve(proj[0], out["pending"], "apply")
    assert err is None and report["status"] == "applied", report
    zone = board_document.load_document(proj[1])[0]["zones"][0]
    assert zone["layers"] == ["In1.Cu"] and zone["fills"]


@needs_cli
def test_kicad_fills_one_zone_on_two_inner_layers(proj):
    import view_api_v1
    layers(proj, 6)
    run(proj, {"op": "add-zone", "net": "GND", "layers": ["In1.Cu", "In4.Cu"], "name": "PLANE",
               "points": [[101, 101], [129, 101], [129, 117], [101, 117]]})
    view_api_v1.refill_board(proj[0], {"file": PCB})
    zone = next(z for z in board_document.load_document(proj[1])[0]["zones"]
                if z["name"] == "PLANE")
    assert zone["layers"] == ["In1.Cu", "In4.Cu"]
    assert {f.get("layer") for f in zone["fills"]} >= {"In1.Cu", "In4.Cu"}, zone["fills"][:1]


# ---- 8 copper layers ---------------------------------------------------------- #

EIGHT = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu", "B.Cu"]


def test_the_model_knows_the_copper_of_an_eight_layer_board(proj):
    layers(proj, 8)
    got = items(proj)
    assert got["copper"] == EIGHT
    assert {"In5.Cu", "In6.Cu"} <= pcb_model.known_layers(got)
    assert board_document.load_document(proj[1])[0]["copper"] == EIGHT


def test_a_track_on_in6_takes_the_net_of_a_through_hole_pad(proj):
    layers(proj, 8)
    before = {s["uuid"] for s in items(proj)["segments"]}
    run(proj, {"op": "add-track", "points": [J1_GND, [112, 108.54]], "layer": "In6.Cu"})
    added = [s for s in items(proj)["segments"] if s["uuid"] not in before]
    assert [(s["layer"], s["net"]) for s in added] == [("In6.Cu", "GND")]


def test_in6_is_missing_on_a_six_layer_board(proj):
    layers(proj, 6)
    with pytest.raises(vc.CommandError, match="the board has no copper layer In6.Cu"):
        run(proj, {"op": "add-track", "points": [[110, 112], [115, 112]], "layer": "In6.Cu",
                   "net": "GND"})


def test_ground_plane_takes_up_to_eight_layer_names_and_no_more(proj):
    layers(proj, 8)
    out = agent_core.execute_tool(proj[0], "design.ground-plane",
                                  {"file": PCB, "layers": EIGHT + ["F.Cu"]})
    assert not out["ok"] and "1 to 8 copper layer names" in out["error"], out


@needs_cli
@pytest.mark.parametrize("layer", ["In5.Cu", "In6.Cu"])
def test_ground_plane_on_in5_or_in6_of_an_eight_layer_board_is_filled(proj, layer):
    layers(proj, 8)
    out = agent_core.execute_tool(proj[0], "design.ground-plane",
                                  {"file": PCB, "layers": [layer]})
    assert out["ok"] and out["pending"], out
    report, err = ev.ghost_resolve(proj[0], out["pending"], "apply")
    assert err is None and report["status"] == "applied", report
    zone = board_document.load_document(proj[1])[0]["zones"][0]
    assert zone["layers"] == [layer] and zone["net"] == "GND" and zone["fills"]

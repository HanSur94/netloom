"""A track added without a net takes the net of the copper at its ends."""

import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import pytest

import agent_core  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model  # noqa: E402
import view_commands as vc  # noqa: E402
from netloomcore.board import document as board_document  # noqa: E402

GND_LINE = [[105, 115.5], [110.0625, 115.5], [113.95, 115.5]]


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), path)
    return path, os.path.join(path, "rc_led.kicad_pcb")


def doc(pcb):
    return board_document.load_document(pcb)[0]


def agent_add(path, points):
    return ev.model_edit_apply(path, {"kind": "pcb", "file": "rc_led.kicad_pcb",
                                      "op": "add-track", "args": {"points": points}})


def new_segments(pcb, before):
    old = {s["uuid"] for s in before}
    return [s for s in pcb_model.PcbModel.load(pcb).items()["segments"]
            if s["uuid"] not in old]


def segments(pcb):
    return pcb_model.PcbModel.load(pcb).items()["segments"]


def pad_nets(pcb):
    return {(p["ref"], p["pad"]): p for p in pcb_model.PcbModel.load(pcb).items()["pads"]}


def test_agent_add_track_takes_gnd_and_clears_ratsnest(proj):
    path, pcb = proj
    before = segments(pcb)
    agent_add(path, GND_LINE)
    added = new_segments(pcb, before)
    assert len(added) == 2
    assert {s["net"] for s in added} == {"GND"} and all(s["netcode"] for s in added)
    assert doc(pcb)["unrouted"] == 0   # read back from the file on disk


def test_one_end_on_copper_is_enough(proj):
    path, pcb = proj
    before = segments(pcb)
    agent_add(path, [[105, 115.5], [107, 115.5]])
    assert {s["net"] for s in new_segments(pcb, before)} == {"GND"}


def test_ends_on_no_copper_stay_netless(proj):
    path, pcb = proj
    before = segments(pcb)
    agent_add(path, [[70, 70], [75, 70]])
    added = new_segments(pcb, before)
    assert len(added) == 1 and added[0]["net"] == "" and added[0]["width"] == 0.25


def test_two_different_nets_are_refused_and_file_unchanged(proj):
    path, pcb = proj
    pads = [p for p in pad_nets(pcb).values() if p["net"]]
    a = pads[0]
    b = next(p for p in pads if p["net"] != a["net"] and "F.Cu" in p["layers"])
    with open(pcb, "rb") as fh:
        raw = fh.read()
    with pytest.raises(ValueError) as exc:
        agent_add(path, [a["at"], b["at"]])
    assert a["net"] in str(exc.value) and b["net"] in str(exc.value)
    with open(pcb, "rb") as fh:
        assert fh.read() == raw
    cmd = {"op": "add-track", "points": [a["at"], b["at"]], "layer": "F.Cu"}
    with pytest.raises(vc.CommandError) as exc:
        vc.apply("pcb", pcb, path, [cmd])
    assert a["net"] in str(exc.value) and b["net"] in str(exc.value)
    with open(pcb, "rb") as fh:
        assert fh.read() == raw


def test_force_takes_the_first_touched_end(proj):
    path, pcb = proj
    pads = [p for p in pad_nets(pcb).values() if p["net"]]
    a = pads[0]
    b = next(p for p in pads if p["net"] != a["net"] and "F.Cu" in p["layers"])
    before = segments(pcb)
    vc.apply("pcb", pcb, path, [{"op": "add-track", "points": [a["at"], b["at"]],
                                 "layer": "F.Cu", "force": True}])
    assert {s["net"] for s in new_segments(pcb, before)} == {a["net"]}


def test_ui_command_infers_net_with_none_or_empty_net(proj):
    path, pcb = proj
    for extra in ({}, {"net": ""}):
        before = segments(pcb)
        vc.apply("pcb", pcb, path, [dict({"op": "add-track", "points": GND_LINE,
                                          "layer": "F.Cu"}, **extra)])
        assert {s["net"] for s in new_segments(pcb, before)} == {"GND"}


def test_explicit_net_wins_and_is_clearance_checked(proj):
    path, pcb = proj
    with pytest.raises(vc.CommandError, match="clearance violation"):
        vc.apply("pcb", pcb, path, [{"op": "add-track", "points": GND_LINE,
                                     "layer": "F.Cu", "net": "T9"}])


def test_inferred_net_uses_its_rule_width(proj):
    path, pcb = proj
    with open(os.path.join(path, "rc_led.kicad_dru"), "w", encoding="utf-8") as fh:
        fh.write('(version 1)\n(rule "gnd wide"\n  (condition "A.NetName == \'GND\'")\n'
                 '  (constraint track_width (min 0.4)))\n')
    import board_rules
    want = board_rules.rules_for(path).for_net("GND", "F.Cu", "track")["track_width"]
    before = segments(pcb)
    agent_add(path, GND_LINE)
    assert {s["width"] for s in new_segments(pcb, before)} == {want}
    before = segments(pcb)
    vc.apply("pcb", pcb, path, [{"op": "add-track", "points": [[105, 115.5], [107, 115.5]],
                                 "layer": "F.Cu", "width": 0.3}])
    assert {s["width"] for s in new_segments(pcb, before)} == {0.3}


def test_kicad_drc_agrees(proj):
    if not shutil.which("kicad-cli"):
        pytest.skip("kicad-cli missing")
    path, pcb = proj
    agent_add(path, GND_LINE)
    status = agent_core.board_status(path)
    assert status["ran"] and status["unrouted_nets"] == 0
    assert doc(pcb)["unrouted"] == 0

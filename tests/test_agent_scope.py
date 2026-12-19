"""tests/test_agent_scope.py - the scope of an agent turn and the touched set of
an edit (rc_led: parts R1 C1 D1 J1, nets +3V3 /LED_A GND)."""
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
import agent_scope  # noqa: E402
import netloom as ev  # noqa: E402


@pytest.fixture
def proj(tmp_path):
    dst = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), dst)
    return dst


def ids(proj, kind="sch"):
    name = "rc_led.kicad_sch" if kind == "sch" else "rc_led.kicad_pcb"
    model = ev.model_edit_model(kind, os.path.join(proj, name))
    return model, model.items()


def req(kind, op, **args):
    return ev.model_edit_request({"kind": kind, "op": op, "args": args,
                                  "file": "rc_led.kicad_sch" if kind == "sch"
                                  else "rc_led.kicad_pcb"})


def names(scope):
    return {agent_scope.key(n) for n in scope}


def test_prompt_refs_and_nets_that_exist_make_the_scope(proj):
    assert names(agent_scope.build_scope(proj, "Change R1 to 10k")) == {"R1"}
    assert names(agent_scope.build_scope(proj, "tie R1 to GND")) == {"R1", "GND"}
    assert names(agent_scope.build_scope(proj, "please move c1, then stop")) == {"C1"}


def test_a_resumed_run_is_not_narrowed_by_the_names_in_its_handoff_notes(proj):
    notes = "\n\n## Handoff (paused after 400 tool calls)\nR1 has its power symbols, GND is routed."
    assert names(agent_scope.build_scope(proj, "Continue: " + notes)) == {"R1", "GND"}
    assert agent_scope.build_scope(proj, agent_scope.RESUME_LEAD + " Continue the work" + notes) == set()


def test_at_mentions_count(proj):
    assert "C1" in names(agent_scope.build_scope(proj, "@C1 looks wrong"))
    assert names(agent_scope.build_scope(proj, "check @GND")) == {"GND"}


def test_slash_prefixed_nets_match_with_or_without_the_slash(proj):
    assert len(agent_scope.build_scope(proj, "rename LED_A")) == 1
    assert len(agent_scope.build_scope(proj, "rename /LED_A")) == 1


def test_words_that_are_not_in_the_design_add_nothing(proj):
    assert not agent_scope.build_scope(proj, "build me a voltage divider")
    assert not agent_scope.build_scope(proj, "change R99 to 10k")


def test_selected_ids_contribute_part_or_net(proj):
    model, sch = ids(proj)
    sym = next(s for s in sch["symbols"] if s["reference"] == "C1")["uuid"]
    wire = sch["wires"][0]["uuid"]
    label = sch["labels"][0]["uuid"]
    assert names(agent_scope.build_scope(proj, "", [sym])) == {"C1"}
    assert names(agent_scope.build_scope(proj, "", [wire])) == {"+3V3"}
    assert names(agent_scope.build_scope(proj, "", [label])) == {"LED_A"}
    pmodel, pcb = ids(proj, "pcb")
    fp = next(f for f in pmodel.footprints() if f["reference"] == "R1")["uuid"]
    pad = next(p for p in pcb["pads"] if p["ref"] == "D1")["uuid"]
    seg = pcb["segments"][0]
    assert names(agent_scope.build_scope(proj, "", [fp, pad])) == {"R1", "D1"}
    assert names(agent_scope.build_scope(proj, "", [seg["uuid"]])) == {agent_scope.key(seg["net"])}


def test_scope_is_the_union_of_all_sources(proj):
    model, sch = ids(proj)
    sym = next(s for s in sch["symbols"] if s["reference"] == "C1")["uuid"]
    assert names(agent_scope.build_scope(proj, "set R1 to 1k @GND", [sym])) \
        == {"R1", "GND", "C1"}


def test_touched_maps_ids_to_their_part_or_net(proj):
    model, sch = ids(proj)
    sym = next(s for s in sch["symbols"] if s["reference"] == "C1")["uuid"]
    assert names(agent_scope.touched(proj, req("sch", "move-items", ids=[sym], dx=1, dy=0))) == {"C1"}
    assert names(agent_scope.touched(proj, req("sch", "rotate-items", ids=[sym], angle=90))) == {"C1"}
    assert names(agent_scope.touched(proj, req("sch", "delete-items", ids=[sch["wires"][0]["uuid"]]))) == {"+3V3"}
    assert names(agent_scope.touched(proj, req("sch", "set-value", id="R1", value="10k"))) == {"R1"}
    assert names(agent_scope.touched(proj, req("sch", "set-footprint", id=sym, footprint="X:Y"))) == {"C1"}
    pmodel, pcb = ids(proj, "pcb")
    seg = pcb["segments"][0]
    net = agent_scope.key(seg["net"])
    fp = next(f for f in pmodel.footprints() if f["reference"] == "D1")["uuid"]
    assert names(agent_scope.touched(proj, req("pcb", "move-items", ids=[fp], dx=1, dy=0))) == {"D1"}
    assert names(agent_scope.touched(proj, req("pcb", "set-track-width", ids=[seg["uuid"]], width=0.4))) == {net}
    assert names(agent_scope.touched(
        proj, req("pcb", "move-track-endpoint", segment=seg["uuid"], end="start", to=[1, 1]))) == {net}


def test_touched_new_items_use_the_net_they_join_or_are_given(proj):
    assert names(agent_scope.touched(proj, req("sch", "add-power", name="GND", at=[1, 1]))) == {"GND"}
    assert names(agent_scope.touched(proj, req("sch", "add-label", text="LED_A", at=[1, 1]))) == {"LED_A"}
    assert not agent_scope.touched(proj, req("sch", "add-label", text="BRAND_NEW", at=[1, 1]))
    pmodel, pcb = ids(proj, "pcb")
    pad = pcb["pads"][0]
    x, y = pad["at"]
    assert names(agent_scope.touched(proj, req("pcb", "add-track", points=[[x, y], [x + 50, y + 50]]))) \
        == {agent_scope.key(pad["net"])}
    assert names(agent_scope.touched(proj, req("pcb", "add-via", at=[x, y]))) == {agent_scope.key(pad["net"])}
    assert not agent_scope.touched(proj, req("pcb", "add-via", at=[400, 400]))


def test_violation_needs_a_scope_and_an_outsider(proj):
    model, sch = ids(proj)
    syms = {s["reference"]: s["uuid"] for s in sch["symbols"]}
    move_c1 = req("sch", "move-items", ids=[syms["C1"]], dx=1, dy=0)
    both = req("sch", "move-items", ids=[syms["C1"], syms["R1"]], dx=1, dy=0)
    set_r1 = req("sch", "set-value", id="R1", value="10k")
    assert agent_scope.violation(proj, set_r1, {"R1"}) is None
    reason = agent_scope.violation(proj, move_c1, {"R1"})
    assert reason and "C1" in reason and "\n" not in reason
    assert "C1" in agent_scope.violation(proj, both, {"R1"})     # whole edit
    assert agent_scope.violation(proj, move_c1, set()) is None   # empty scope
    assert agent_scope.violation(proj, move_c1, None) is None

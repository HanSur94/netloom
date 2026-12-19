"""The apply mode reaches the prompts and the viewer's change attribution."""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import activity  # noqa: E402
import agent_core  # noqa: E402
import view_api_v1  # noqa: E402


def test_native_prompt_states_the_mode_truthfully(tmp_path):
    d = str(tmp_path)
    assert "needs the user's Apply" in agent_core.system_prompt(d)
    review = agent_core.system_prompt(d, "review")
    small = agent_core.system_prompt(d, "small")
    full = agent_core.system_prompt(d, "all")
    assert "unless it is small" not in review and "unless it is small" in small
    assert "applied directly" in full and "locked" in full
    assert "unless it is small" not in full


def test_an_unregistered_write_during_an_all_turn_is_external(tmp_path):
    root = str(tmp_path)
    with open(os.path.join(root, ".netloom-activity.jsonl"), "w") as fh:
        fh.write('{"agent": "agent", "tool": "model.pcb.add-track"}\n')
    activity.begin_turn("all")
    try:
        assert view_api_v1.change_actor(root, "a.kicad_pcb")["actor"] == "external"
    finally:
        activity.end_turn()
    assert view_api_v1.change_actor(root, "a.kicad_pcb")["actor"] == "external"


def test_review_turns_leave_the_attribution_alone(tmp_path):
    activity.begin_turn("small")
    try:
        assert view_api_v1.change_actor(str(tmp_path), "a.kicad_pcb")["actor"] == "external"
    finally:
        activity.end_turn()

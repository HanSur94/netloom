"""Harness-neutral handoff (agent_handoff.py): prompt, storage in the plan's
notes and the paused result, with a harness that is not Claude."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_handoff  # noqa: E402
import agent_plan  # noqa: E402


def test_heading_constant():
    assert agent_handoff.HANDOFF_HEADING == "## Handoff (paused"


def test_prompt_names_the_given_limit_and_differs_for_usage():
    capped = agent_handoff.handoff_prompt("do it", ["a"], 123, capped=True)
    usage = agent_handoff.handoff_prompt("do it", ["a"], 123)
    assert "limit of 123 tool calls" in capped
    assert "123" not in usage and "usage limit" in usage
    assert "do it" in capped and "\na" in capped


def test_store_replaces_an_earlier_handoff_and_keeps_other_notes(tmp_path):
    d = str(tmp_path)
    assert agent_handoff.store_handoff(d, "first", 7)
    assert agent_handoff.store_handoff(d, "second", 7, capped=True)
    notes = agent_plan.load_notes(d)
    assert notes.count(agent_handoff.HANDOFF_HEADING) == 1
    assert "after 7 tool calls)" in notes and "second" in notes
    assert "first" not in notes
    assert agent_handoff.store_handoff(d, "third", 7)
    notes = agent_plan.load_notes(d)
    assert notes.count(agent_handoff.HANDOFF_HEADING) == 1
    assert "at the usage limit)" in notes and "second" not in notes


def test_store_keeps_the_other_plan_notes(tmp_path):
    import agent_core
    d = str(tmp_path)
    agent_core.execute_tool(d, "plan.update", {"notes": "keep me"})
    assert agent_handoff.store_handoff(d, "n", 7)
    notes = agent_plan.load_notes(d)
    assert notes.startswith("keep me") and "n" in notes.split("keep me", 1)[1]


def test_pause_result_for_another_harness(tmp_path):
    said, prompts = [], []
    def turn(prompt):
        prompts.append(prompt)
        return "notes here"
    out = agent_handoff.pause(str(tmp_path), "req", ["t"], 9, said.append,
                              "codex", 50, turn, capped=True, product="Codex")
    assert out == {"ok": True, "status": "paused_limit", "harness": "codex",
                   "paused": "calls", "tool_calls": 9, "handoff": "notes here"}
    assert "limit of 50 tool calls" in prompts[0]
    assert said and "after 50 tool calls" in said[0]
    out = agent_handoff.pause(str(tmp_path), "req", [], 1, said.append,
                              "native", 50, lambda p: "")
    assert out["paused"] == "limit" and out["handoff"] == "" and out["harness"] == "native"

"""tests/test_agent_locked_refusal.py - every agent footprint edit answers a
locked target with one structured refusal: nothing written, no ghost."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))
from test_agent_apply_mode import (  # noqa: E402,F401
    PCB, digest, footprint, lock, move, proj)
import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402
from test_agent_core import _FakeResp, _tool_call  # noqa: E402

MODES = ["review", "small", "all"]


def assert_refused(proj, out, refs, before):
    assert out["ok"] is False and out["error"] == "locked", out
    assert out["refs"] == refs
    assert all(r in out["reason"] for r in refs)
    assert digest(proj) == before and ev.read_ghosts(proj) == []


@pytest.mark.parametrize("mode", MODES)
def test_move_of_locked_part_is_refused(proj, mode):
    lock(proj, "C1")
    before = digest(proj)
    assert_refused(proj, move(proj, ["C1"], mode), ["C1"], before)


@pytest.mark.parametrize("mode", MODES)
def test_mixed_request_is_refused_as_a_whole(proj, mode):
    lock(proj, "C1")
    before = digest(proj)
    out = move(proj, ["R1", "C1"], mode)
    assert_refused(proj, out, ["C1"], before)
    assert "nothing was changed" in out["reason"].lower()
    assert "R1" not in out["refs"]


@pytest.mark.parametrize("mode", MODES)
def test_delete_of_locked_part_is_refused(proj, mode):
    lock(proj, "C1")
    before = digest(proj)
    out = ac.execute_tool(proj, "model.pcb.delete-items",
                          {"ids": [footprint(proj, "C1")["uuid"]]}, apply_mode=mode)
    assert_refused(proj, out, ["C1"], before)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("change", [{"at": [150, 150]}, {"rot": 90}, {"layer": "B.Cu"}])
def test_place_footprints_of_locked_part_is_refused(proj, mode, change):
    lock(proj, "C1")
    fp = footprint(proj, "C1")
    mv = {"id": fp["uuid"], "at": fp["at"], "rot": fp.get("rot", 0) or 0,
          "layer": fp.get("layer", "F.Cu")}
    mv.update(change)
    before = digest(proj)
    out = ac.execute_tool(proj, "model.pcb.place-footprints", {"moves": [mv]},
                          apply_mode=mode)
    assert_refused(proj, out, ["C1"], before)


@pytest.mark.parametrize("mode", MODES)
def test_place_group_and_autoplace_refuse_locked(proj, mode):
    lock(proj, "C1")
    before = digest(proj)
    out = ac.execute_tool(proj, "design.place-group",
                          {"refs": ["R1", "C1"], "mode": "cluster"}, apply_mode=mode)
    assert_refused(proj, out, ["C1"], before)
    out = ac.execute_tool(proj, "design.autoplace", {"only": ["C1"]}, apply_mode=mode)
    assert_refused(proj, out, ["C1"], before)


def test_unlocked_move_still_works(proj):
    assert move(proj, ["C1"], "all")["applied"] is True


def test_prompts_carry_the_rule(proj):
    for mode in MODES:
        for text in (ac.system_prompt(proj, mode), ac.short_system_prompt(proj)):
            low = text.lower()
            assert 'error "locked"' in low and "nothing was changed" in low
            assert "unlock" in low and "question" in low
            start = low.index('error "locked"')
            rule = low[start:low.index("leave it.", start)]
            assert "agent.ask" not in rule
    assert "staged as a ghost and waits" not in ac.system_prompt(proj, "all")


def test_scripted_turn_gets_locked_result_and_asks(proj, monkeypatch):
    lock(proj, "C1")
    before = digest(proj)
    reply = "C1 is locked, nothing was changed. Unlock and move it, or leave it?"
    sent = []
    payloads = [
        {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
            _tool_call("model.pcb.move-items",
                       {"ids": [footprint(proj, "C1")["uuid"]], "dx": 1, "dy": 0})]}}]},
        {"choices": [{"message": {"role": "assistant", "content": reply}}]},
    ]

    def fake_urlopen(req, timeout=None):
        sent.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp(payloads.pop(0))
    monkeypatch.setattr(ac, "_urlopen", fake_urlopen)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    result = ac.run_agent(proj, "move C1", apply_mode="all")
    tool = [m for m in sent[1]["messages"] if m["role"] == "tool"][0]
    body = json.loads(tool["content"])
    assert body["error"] == "locked" and body["refs"] == ["C1"]
    assert result["text"].rstrip().endswith("leave it?")
    assert digest(proj) == before and ev.read_ghosts(proj) == []

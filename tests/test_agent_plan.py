"""plan.read / plan.update: the design plan and notes stored under .netloom/."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import agent_plan  # noqa: E402

FULL = {
    "blocks": [{"name": "power", "note": "3v3 rail"}],
    "parts": [{"role": "ldo", "candidates": ["AP2112K-3.3"], "chosen": "AP2112K-3.3",
               "ruled_out": [{"mpn": "LM1117", "why": "too big", "extra": 1}],
               "stock": "ok"}],
    "decisions": ["use 3v3"],
    "next": ["place ldo"],
    "revision": 3,
}


def run(project, name, args=None):
    return agent_core.execute_tool(str(project), name, args or {})


def plan_file(project):
    return project / ".netloom" / "plan.json"


def test_round_trip_keeps_extra_fields(tmp_path):
    out = run(tmp_path, "plan.update", {"patch": FULL})
    assert out["ok"] is True
    assert json.loads(plan_file(tmp_path).read_text()) == FULL
    assert run(tmp_path, "plan.read")["plan"] == FULL


def test_read_on_empty_project_is_empty_and_writes_nothing(tmp_path):
    out = run(tmp_path, "plan.read")
    assert out["ok"] is True and out["notes"] == ""
    assert out["plan"] == {"blocks": [], "parts": [], "decisions": [], "next": []}
    assert not (tmp_path / ".netloom").exists()


def test_read_returns_notes(tmp_path):
    (tmp_path / ".netloom").mkdir()
    (tmp_path / ".netloom" / "notes.md").write_text("hello äö", encoding="utf-8")
    assert run(tmp_path, "plan.read")["notes"] == "hello äö"


def test_patch_is_rfc7386(tmp_path):
    run(tmp_path, "plan.update", {"patch": {"meta": {"a": 1, "b": 2}, "next": ["x", "y"]}})
    out = run(tmp_path, "plan.update",
              {"patch": {"meta": {"a": None, "c": 3}, "next": ["z"]}})
    assert out["ok"] is True
    assert out["plan"]["meta"] == {"b": 2, "c": 3}
    assert out["plan"]["next"] == ["z"]
    assert json.loads(plan_file(tmp_path).read_text()) == out["plan"]


def test_null_on_a_list_gives_the_empty_list(tmp_path):
    run(tmp_path, "plan.update", {"patch": {"decisions": ["a"]}})
    out = run(tmp_path, "plan.update", {"patch": {"decisions": None}})
    assert out["ok"] is True and out["plan"]["decisions"] == []


@pytest.mark.parametrize("patch,word", [
    ({"parts": {"role": "x"}}, "parts"),
    ({"parts": [{"candidates": []}]}, "role"),
    ({"parts": [{"role": "x", "ruled_out": [{"why": "w"}]}]}, "mpn"),
    ({"parts": [{"role": "x", "ruled_out": [{"mpn": "m"}]}]}, "why"),
    ({"next": ["ok", 5]}, "next"),
    ([1, 2], "object"),
])
def test_invalid_patch_is_refused_and_changes_nothing(tmp_path, patch, word):
    out = run(tmp_path, "plan.update", {"patch": patch})
    assert out["ok"] is False and word in out["error"]
    assert not plan_file(tmp_path).exists()
    run(tmp_path, "plan.update", {"patch": FULL})
    before = plan_file(tmp_path).read_bytes()
    assert run(tmp_path, "plan.update", {"patch": patch})["ok"] is False
    assert plan_file(tmp_path).read_bytes() == before


@pytest.mark.parametrize("content", ["{not json", '{"parts": 3}', "[]"])
def test_broken_stored_plan_is_an_error_and_untouched(tmp_path, content):
    (tmp_path / ".netloom").mkdir()
    plan_file(tmp_path).write_text(content)
    assert run(tmp_path, "plan.read")["ok"] is False
    assert run(tmp_path, "plan.update", {"patch": {"next": ["a"]}})["ok"] is False
    assert plan_file(tmp_path).read_text() == content


def test_notes_are_written_and_patch_only_keeps_them(tmp_path):
    assert run(tmp_path, "plan.update", {"notes": "first"})["ok"] is True
    notes = tmp_path / ".netloom" / "notes.md"
    assert notes.read_text() == "first"
    before = notes.read_bytes()
    run(tmp_path, "plan.update", {"patch": {"next": ["a"]}})
    assert notes.read_bytes() == before


def test_oversized_notes_are_refused(tmp_path):
    run(tmp_path, "plan.update", {"patch": {"next": ["a"]}, "notes": "old"})
    plan_before = plan_file(tmp_path).read_bytes()
    out = run(tmp_path, "plan.update",
              {"patch": {"next": ["b"]}, "notes": "ä" * (32 * 1024 + 1)})
    assert out["ok"] is False and "64" in out["error"]
    assert (tmp_path / ".netloom" / "notes.md").read_text() == "old"
    assert plan_file(tmp_path).read_bytes() == plan_before
    assert run(tmp_path, "plan.update", {"notes": "a" * 65536})["ok"] is True


def test_update_needs_patch_or_notes(tmp_path):
    assert run(tmp_path, "plan.update", {})["ok"] is False


def test_schemas_list_both_tools():
    by = {t["function"]["name"]: t["function"] for t in agent_core.tool_schemas()}
    for name in ("plan.read", "plan.update"):
        assert by[name]["description"]
        assert by[name]["parameters"]["type"] == "object"


# ---- the plan in the system prompt ---------------------------------------- #

PLAN = {"blocks": ["power", "mcu"],
        "parts": [{"role": "3V3 regulator", "candidates": ["AMS1117-3.3", "AP2112K-3.3"],
                   "chosen": "AP2112K-3.3",
                   "ruled_out": [{"mpn": "AMS1117-3.3", "why": "dropout too high"}]},
                  {"role": "USB connector", "candidates": ["TYPE-C-31-M-12"]}],
        "decisions": ["2 layers"], "next": ["place the regulator"]}


def test_summary_names_chosen_parts_next_steps_and_the_rest():
    text = agent_plan.summary(agent_plan.validate(dict(PLAN)))
    assert "3V3 regulator: AP2112K-3.3 (chosen)" in text
    assert "next: place the regulator" in text
    assert "not AMS1117-3.3 (dropout too high)" in text
    assert "decided: 2 layers" in text and "block: power" in text
    assert "USB connector: open, candidates TYPE-C-31-M-12" in text
    assert "shortened" not in text


def test_a_huge_plan_gives_a_bounded_summary_that_says_so():
    plan = {"parts": [{"role": "r%d" % i, "chosen": "P%d" % i,
                       "ruled_out": [{"mpn": "X%d" % i, "why": "w" * 90}]}
                      for i in range(400)], "next": ["n" * 150] * 50}
    text = agent_plan.summary(agent_plan.validate(plan))
    assert len(text) <= agent_plan.SUMMARY_CAP
    assert "shortened" in text and "plan.read" in text
    assert "r0: P0 (chosen)" in text


def test_prompt_block_without_a_plan_and_with_a_broken_one(tmp_path):
    proj = str(tmp_path)
    assert "none yet" in agent_plan.prompt_block(proj)
    assert "plan.update" not in agent_plan.prompt_block(proj, read_only=True)
    (tmp_path / ".netloom").mkdir()
    (tmp_path / ".netloom" / "plan.json").write_text("{not json")
    block = agent_plan.prompt_block(proj)
    assert "cannot be read" in block and "do not overwrite" in block


def test_system_prompt_carries_the_plan_whatever_the_model(tmp_path, monkeypatch):
    import agent_claude
    import agent_core
    import settings_store
    proj = str(tmp_path)
    before = agent_core.system_prompt(proj)
    assert "Design plan: none yet." in before
    agent_plan.update(proj, PLAN)
    prompts = []
    for model in ("deepseek-chat", "qwen2.5-coder"):
        monkeypatch.setattr(settings_store, "agent", lambda m=model: {"model": m})
        prompts.append(agent_core.system_prompt(proj))
    assert prompts[0] == prompts[1]
    for text in (prompts[0], agent_claude.system_prompt(proj)):
        assert "3V3 regulator: AP2112K-3.3 (chosen)" in text
        assert "instead of searching for one again" in text
        assert "never re-propose a ruled-out part" in text and "plan.update" in text
    ask = agent_core.system_prompt(proj, ask=True)
    assert "AP2112K-3.3 (chosen)" in ask and "plan.update" not in ask


def test_a_fresh_thread_on_another_model_continues_from_the_plan(tmp_path, monkeypatch):
    import agent_core
    proj = str(tmp_path)
    agent_plan.update(proj, PLAN)
    seen = []

    def complete(messages, tools):
        seen.append(list(messages))
        if len(seen) == 1:
            return {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "plan_read", "arguments": "{}"}}]}
        return {"role": "assistant", "content": "done"}
    monkeypatch.setattr(agent_core, "chat_complete", complete)
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("https://x/v1", "k", "other-model"))
    out = agent_core.run_agent(proj, "wire the regulator", channel="0a1b2c3d",
                               emit=lambda line: None)
    assert out["ok"]
    system = seen[0][0]
    assert system["role"] == "system" and len(seen[0]) == 2          # empty transcript
    assert "AP2112K-3.3 (chosen)" in system["content"]
    assert "instead of searching for one again" in system["content"]
    tool = [m for m in seen[1] if m["role"] == "tool"][0]
    assert "AP2112K-3.3" in tool["content"]


def test_steps_carry_a_state_the_user_can_follow(tmp_path):
    project = str(tmp_path)
    steps = [{"text": "pick parts", "status": "done"}, {"text": "draw schematic", "status": "doing"},
             {"text": "route", "status": "waiting"}]
    plan, _notes = agent_plan.update(project, {"steps": steps})
    assert plan["steps"] == steps and agent_plan.load_plan(project)["steps"] == steps
    text = agent_plan.summary(plan)
    assert "- step (doing): draw schematic" in text and "- step (done): pick parts" in text
    # a plan without steps stays valid; the agent is told to write and keep them
    assert "steps" not in agent_plan.empty_plan()
    assert "status waiting, doing or done" in agent_plan.prompt_block(project)
    assert "status waiting" not in agent_plan.prompt_block(project, read_only=True)
    for bad, why in (({"steps": "x"}, "steps must be a list"),
                     ({"steps": ["x"]}, "steps[0] must be an object"),
                     ({"steps": [{"text": " ", "status": "done"}]}, "steps[0] needs text"),
                     ({"steps": [{"text": "a", "status": "later"}]}, "steps[0].status must be one of")):
        with pytest.raises(ValueError) as err:
            agent_plan.update(project, bad)
        assert why in str(err.value)
    assert agent_plan.load_plan(project)["steps"] == steps      # a refused change wrote nothing


# ---- plan.propose-parts and the per-block merge ---------------------------- #

def parts_file(project, block):
    return project / ".netloom" / "workflow" / ("parts-%s.json" % block)


def propose(project, block, parts):
    return run(project, "plan.propose-parts", {"block": block, "parts": parts})


def test_propose_writes_the_block_file_and_leaves_plan_alone(tmp_path):
    run(tmp_path, "plan.update", {"patch": {"next": ["a"]}})
    before = plan_file(tmp_path).read_text()
    out = propose(tmp_path, "power", [{"role": "ldo", "chosen": "AP2112K",
                                       "alternatives": ["LM1117"]}])
    assert out["ok"] is True
    data = json.loads(parts_file(tmp_path, "power").read_text())
    assert data["block"] == "power"
    assert data["parts"][0]["role"] == "ldo" and data["parts"][0]["alternatives"] == ["LM1117"]
    assert plan_file(tmp_path).read_text() == before


def test_propose_without_plan_file_creates_none(tmp_path):
    assert propose(tmp_path, "power", [{"role": "ldo", "chosen": "X"}])["ok"] is True
    assert not plan_file(tmp_path).exists()


def test_propose_keeps_an_open_role_with_its_note(tmp_path):
    propose(tmp_path, "mcu", [{"role": "crystal", "note": "8 or 16 MHz? ask the user"}])
    part = json.loads(parts_file(tmp_path, "mcu").read_text())["parts"][0]
    assert part["role"] == "crystal" and part["note"] == "8 or 16 MHz? ask the user"
    assert not part.get("chosen")


@pytest.mark.parametrize("args,word", [
    ({"parts": [{"role": "a"}]}, "block"),
    ({"block": "  ", "parts": [{"role": "a"}]}, "block"),
    ({"block": "p", "parts": [{"chosen": "X"}]}, "role"),
    ({"block": "p", "parts": [{"role": ""}]}, "role"),
    ({"block": "p"}, "parts"),
    ({"block": "p", "parts": [{"role": "a", "alternatives": "X"}]}, "alternatives"),
])
def test_propose_rejects_bad_calls_and_says_why(tmp_path, args, word):
    out = run(tmp_path, "plan.propose-parts", args)
    assert out["ok"] is False and word in out["error"]
    assert not (tmp_path / ".netloom" / "workflow").exists()


def test_propose_is_a_registered_tool_next_to_plan_update():
    by = {t["function"]["name"]: t["function"] for t in agent_core.tool_schemas()}
    assert by["plan.propose-parts"]["parameters"]["required"] == ["block", "parts"]
    assert "plan.propose-parts" in agent_core.EXTRA_TOOLS


def test_merge_gives_every_role_once_and_deletes_files(tmp_path):
    propose(tmp_path, "power", [{"role": "ldo", "chosen": "AP2112K", "alternatives": ["LM1117"]}])
    propose(tmp_path, "mcu", [{"role": "mcu", "chosen": "STM32"},
                              {"role": "crystal", "note": "ask"}])
    res = agent_plan.merge_parts(str(tmp_path))
    assert res["conflicts"] == []
    parts = {p["role"]: p for p in json.loads(plan_file(tmp_path).read_text())["parts"]}
    assert sorted(parts) == ["crystal", "ldo", "mcu"]
    assert parts["ldo"]["block"] == "power" and parts["ldo"]["chosen"] == "AP2112K"
    assert parts["ldo"]["alternatives"] == ["LM1117"]
    assert parts["mcu"]["block"] == "mcu"
    assert parts["crystal"]["note"] == "ask" and not parts["crystal"].get("chosen")
    assert not list((tmp_path / ".netloom" / "workflow").glob("parts-*.json"))


def test_merge_same_mpn_ignoring_case_and_space_is_one_entry(tmp_path):
    propose(tmp_path, "common", [{"role": "decoupling cap", "chosen": "GRM155"}])
    propose(tmp_path, "power", [{"role": "decoupling cap", "chosen": "  grm155 "}])
    res = agent_plan.merge_parts(str(tmp_path))
    assert res["conflicts"] == []
    parts = json.loads(plan_file(tmp_path).read_text())["parts"]
    assert len(parts) == 1 and parts[0]["chosen"] == "GRM155"


def test_merge_reports_different_mpns_as_one_conflict(tmp_path):
    propose(tmp_path, "common", [{"role": "cap", "chosen": "GRM155"}])
    propose(tmp_path, "power", [{"role": "cap", "chosen": "CL05"}])
    res = agent_plan.merge_parts(str(tmp_path))
    assert len(res["conflicts"]) == 1
    conflict = res["conflicts"][0]
    assert conflict["role"] == "cap" and sorted(conflict["mpns"]) == ["CL05", "GRM155"]
    assert len(json.loads(plan_file(tmp_path).read_text())["parts"]) == 1


def test_resolving_a_conflict_chooses_one_and_keeps_the_other(tmp_path):
    propose(tmp_path, "common", [{"role": "cap", "chosen": "GRM155"}])
    propose(tmp_path, "power", [{"role": "cap", "chosen": "CL05"}])
    agent_plan.merge_parts(str(tmp_path))
    plan = agent_plan.resolve_conflict(str(tmp_path), "cap", "cl05")
    part = plan["parts"][0]
    assert part["chosen"] == "CL05" and part["alternatives"] == ["GRM155"]
    assert json.loads(plan_file(tmp_path).read_text())["parts"][0]["chosen"] == "CL05"


def test_resolve_with_unknown_role_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="cap"):
        agent_plan.resolve_conflict(str(tmp_path), "cap", "X")


def test_merge_keeps_existing_parts_and_their_fields(tmp_path):
    agent_plan.update(str(tmp_path), PLAN)
    propose(tmp_path, "power", [{"role": "3V3 regulator", "chosen": "AP2112K-3.3"},
                                {"role": "fuse", "chosen": "F1"}])
    agent_plan.merge_parts(str(tmp_path))
    parts = {p["role"]: p for p in json.loads(plan_file(tmp_path).read_text())["parts"]}
    assert sorted(parts) == ["3V3 regulator", "USB connector", "fuse"]
    assert parts["3V3 regulator"]["ruled_out"][0]["mpn"] == "AMS1117-3.3"
    assert parts["3V3 regulator"]["block"] == "power"


def test_merge_without_files_changes_nothing(tmp_path):
    res = agent_plan.merge_parts(str(tmp_path))
    assert res["conflicts"] == [] and res["plan"] == agent_plan.empty_plan()
    assert not plan_file(tmp_path).exists()


def test_merge_with_a_broken_file_is_an_error_and_keeps_files(tmp_path):
    propose(tmp_path, "power", [{"role": "ldo", "chosen": "X"}])
    parts_file(tmp_path, "mcu").write_text("not json")
    with pytest.raises(ValueError, match="parts-mcu"):
        agent_plan.merge_parts(str(tmp_path))
    assert parts_file(tmp_path, "power").exists() and not plan_file(tmp_path).exists()


def test_block_and_alternatives_survive_plan_update(tmp_path):
    part = {"role": "ldo", "block": "power", "chosen": "A", "alternatives": ["B", "C"]}
    assert run(tmp_path, "plan.update", {"patch": {"parts": [part]}})["ok"] is True
    assert run(tmp_path, "plan.read")["plan"]["parts"] == [part]
    bad = dict(part, alternatives="B")
    assert run(tmp_path, "plan.update", {"patch": {"parts": [bad]}})["ok"] is False

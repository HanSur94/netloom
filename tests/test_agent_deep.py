"""DeepAgents adapter: what is checkable outside the isolated venv.

The adapter itself needs langchain-core 1.x, which only .venv-deepagents has;
its behaviour is covered by tests/check_agent_deep.py (run with that venv).
Here: the availability contract and the error taxonomy the worker relies on.
"""

import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import agent_deep  # noqa: E402
import netloom as ev  # noqa: E402


def test_partial_error_is_distinct_so_the_worker_never_re_runs_a_turn():
    assert issubclass(agent_deep.DeepAgentsPartialError, agent_deep.DeepAgentsError)
    assert not issubclass(agent_deep.DeepAgentsError, agent_deep.DeepAgentsPartialError)


def test_run_refuses_cleanly_when_the_harness_is_not_installed():
    if agent_deep.available():
        pytest.skip("running inside .venv-deepagents")
    with pytest.raises(agent_deep.DeepAgentsError) as exc:
        agent_deep.run("/tmp", "hi", "main", emit=lambda line: None)
    assert "deepagents" in str(exc.value)


def test_caps_are_documented_and_sane():
    assert agent_deep.RESULT_CAP == 4000
    assert 10 <= agent_deep.MAX_STEPS <= 60


def test_run_hands_the_shared_system_prompt_to_deepagents(monkeypatch, tmp_path):
    import types
    import agent_core
    seen = {}
    fake = types.ModuleType("deepagents")

    def create_deep_agent(**kw):
        seen.update(kw)
        raise RuntimeError("stop after construction")
    fake.create_deep_agent = create_deep_agent
    msgs = types.ModuleType("langchain_core.messages")
    msgs.AIMessage = msgs.HumanMessage = object
    monkeypatch.setitem(sys.modules, "deepagents", fake)
    monkeypatch.setitem(sys.modules, "langchain_core", types.ModuleType("langchain_core"))
    monkeypatch.setitem(sys.modules, "langchain_core.messages", msgs)
    monkeypatch.setattr(agent_deep, "available", lambda: True)
    monkeypatch.setattr(agent_deep, "_model", lambda: object())
    monkeypatch.setattr(agent_deep, "_tools", lambda *a, **k: [])
    with pytest.raises(RuntimeError):
        agent_deep.run(str(tmp_path), "hi", "main", lambda *_: None)
    assert seen["system_prompt"] == agent_core.system_prompt(
        str(tmp_path), agent_core.normalize_apply_mode(False))
    assert "```mermaid" in seen["system_prompt"]


def _ask_args():
    return {"question": "Which 3V3 regulator?", "recommended": "ldo",
            "options": [{"id": "ldo", "label": "LDO", "why": "cheap"},
                        {"id": "buck", "label": "Buck", "why": "efficient"}]}


@pytest.fixture
def box(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings" / "s.json"))
    (tmp_path / "deep").mkdir()
    return str(tmp_path / "deep")


def _call(box, name, args, state, lines):
    return agent_deep.call_tool(box, name, args, lines.append, None, False, "main", state)


def test_no_tool_runs_after_a_waiting_question(box):
    import json
    state, lines = {"calls": 0, "waiting": None}, []
    first = json.loads(_call(box, "agent.ask", _ask_args(), state, lines))
    assert first["status"] == "waiting" and state["waiting"] == first["gate_id"]
    assert any("Which 3V3 regulator?" in x and not x.startswith(("→", "  ")) for x in lines)
    before = list(lines)
    later = json.loads(_call(box, "run.bom", {}, state, lines))
    assert later["ok"] is False and "question" in later["error"]
    assert lines == before and state["calls"] == 1


def test_auto_mode_leaves_the_turn_running(box):
    import settings_store
    settings_store.write({"questions": "auto"})
    state, lines = {"calls": 0, "waiting": None}, []
    _call(box, "agent.ask", _ask_args(), state, lines)
    assert state["waiting"] is None
    _call(box, "run.bom", {}, state, lines)
    assert state["calls"] == 2


# --- ask mode: checked without langchain, through the harness's own path ---

def _entries(ask, project="/tmp/none"):
    return agent_deep._tool_entries(project, lambda line: None, None, False,
                                    {"calls": 0}, ask=ask)


def test_ask_mode_builds_exactly_the_ask_tool_set():
    names = {e["real"] for e in _entries(True)}
    assert names == set(agent_core.ASK_TOOLS)
    assert not [n for n in names if n.startswith("model.") and n != "model.list-items"]
    assert "design.place-symbol" not in names and "design.update-pcb" not in names


def test_normal_mode_builds_one_tool_per_full_schema_entry():
    entries = _entries(False)
    assert [e["real"] for e in entries] == [
        t["function"]["name"] for t in agent_core.tool_schemas()]
    assert all("." not in e["name"] for e in entries)


def test_ask_mode_forced_write_call_is_refused_and_stages_nothing(tmp_path):
    project = str(tmp_path / "rc_led")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), project)
    pcb = os.path.join(project, "rc_led.kicad_pcb")
    before = open(pcb, "rb").read()
    call = agent_deep._caller(project, lambda line: None, None, True,
                              {"calls": 0}, ask=True)
    out = json.loads(call("model.pcb.add-track", file="rc_led.kicad_pcb",
                          points=[[100, 100], [105, 100]]))
    assert out["ok"] is False and out["error"]
    assert ev.read_ghosts(project) == []
    assert open(pcb, "rb").read() == before


# --- structured tool rows: call_tool without langchain, execute_tool stubbed ---

def _rows(box, name, args, state, execute):
    rows = []
    orig = agent_core.execute_tool
    agent_core.execute_tool = execute
    try:
        agent_deep.call_tool(box, name, args,
                             lambda line, tool=None: rows.append((line, tool)),
                             None, False, "main", state)
    finally:
        agent_core.execute_tool = orig
    return rows


def test_call_tool_writes_a_call_and_a_result_row_with_the_tool_object(box):
    state = {"calls": 0}
    rows = _rows(box, "run.bom", {"a": 1}, state,
                 lambda *a, **k: {"ok": True, "n": 2, "_path": "x"})
    (ctext, call), (rtext, res) = rows
    assert ctext == '→ run.bom {"a": 1}' and rtext.startswith("  {")
    assert call["phase"] == "call" and call["name"] == "run.bom"
    assert call["arguments"] == {"a": 1} and call["status"] == "running"
    assert isinstance(call["started"], float) and call["id"]
    assert res["phase"] == "result" and res["id"] == call["id"]
    assert res["name"] == "run.bom"
    assert res["result"] == {"ok": True, "n": 2} and res["status"] == "ok"
    assert isinstance(res["duration_ms"], int)


def test_two_calls_of_one_tool_get_different_ids(box):
    state = {"calls": 0}

    def ok(*a, **k):
        return {"ok": True}
    first = _rows(box, "run.bom", {}, state, ok)[0][1]["id"]
    second = _rows(box, "run.bom", {}, state, ok)[0][1]["id"]
    assert first != second


def test_a_raising_tool_and_an_ok_false_result_are_errors(box):
    def boom(*a, **k):
        raise RuntimeError("kaputt")

    def refuse(*a, **k):
        return {"ok": False}
    res = _rows(box, "run.bom", {}, {"calls": 0}, boom)[1][1]
    assert res["status"] == "error" and res["result"] == "kaputt"
    res = _rows(box, "run.bom", {}, {"calls": 0}, refuse)[1][1]
    assert res["status"] == "error"

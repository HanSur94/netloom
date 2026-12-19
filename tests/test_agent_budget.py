"""Native agent turn: pause at the token or cost budget (agent_core.run_agent
+ agent_handoff.budget_passed). chat_complete is faked, no network."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import agent_handoff  # noqa: E402
import agent_plan  # noqa: E402

HEADING = "## Handoff (paused at the usage limit)"
NOTES = "done: step A; next: step B"


def _setup(monkeypatch, tokens=600, cost=None, tool_responses=2):
    """fake model: `tool_responses` responses with a tool call, then a final one;
    the handoff request (no tools) answers NOTES. Returns (calls, executed)."""
    calls, executed = [], []
    real = ac.execute_tool

    def fake(messages, tools, turn=None):
        calls.append({"messages": list(messages), "tools": tools})
        if not tools:
            return {"role": "assistant", "content": NOTES}
        usage = {"prompt_tokens": tokens // 2, "completion_tokens": tokens - tokens // 2}
        if cost is not None:
            usage["cost"] = cost
        n = sum(1 for c in calls if c["tools"])
        if n <= tool_responses:
            return {"role": "assistant", "content": "",
                    "tool_calls": [{"id": "c%d" % n, "type": "function",
                                    "function": {"name": "agent_ghosts", "arguments": "{}"}}],
                    "_usage": usage}
        return {"role": "assistant", "content": "all done", "_usage": usage}

    def fake_tool(project_dir, name, arguments, **kw):
        if name == "plan.update":            # the handoff storage stays real
            return real(project_dir, name, arguments, **kw)
        executed.append(name)
        return {"ok": True}

    monkeypatch.setattr(ac, "chat_complete", fake)
    monkeypatch.setattr(ac, "execute_tool", fake_tool)
    return calls, executed


def _run(tmp_path, **kw):
    lines = []
    out = ac.run_agent(str(tmp_path), "route it",
                       emit=lambda line, **k: lines.append(line), **kw)
    return out, lines


def _notes(tmp_path):
    return agent_plan.load_notes(str(tmp_path))


def test_token_budget_pauses_after_the_second_response(monkeypatch, tmp_path):
    calls, executed = _setup(monkeypatch)
    out, lines = _run(tmp_path, token_budget=1000, cost_budget=0)
    assert out["status"] == "paused_limit" and out["paused"] == "limit"
    assert len([c for c in calls if c["tools"]]) == 2        # no third call with tools
    assert executed == ["agent.ghosts", "agent.ghosts"]       # 2nd response's call ran first
    handoffs = [c for c in calls if not c["tools"]]
    assert len(handoffs) == 1 and not handoffs[0]["tools"]
    assert _notes(tmp_path).rstrip().endswith(HEADING + "\n\n" + NOTES)
    assert any("paused at the usage limit" in line for line in lines)


def test_paused_turn_row_carries_the_turn_usage(monkeypatch, tmp_path):
    _setup(monkeypatch, tokens=600, cost=0.03)
    rows = []
    out = ac.run_agent(str(tmp_path), "route it",
                       emit=lambda line, **k: rows.append((line, k)),
                       token_budget=1000, cost_budget=0)
    assert out["status"] == "paused_limit"
    paused = [k for line, k in rows if "paused at the usage limit" in line]
    assert len(paused) == 1 and paused[0]["usage"]["input_tokens"] \
        + paused[0]["usage"]["output_tokens"] >= 1200       # 2 responses (+ handoff)


def test_cost_budget_pauses(monkeypatch, tmp_path):
    calls, _ = _setup(monkeypatch, tokens=10, cost=0.03)
    out, _ = _run(tmp_path, token_budget=0, cost_budget=0.05)
    assert out["status"] == "paused_limit"
    assert len([c for c in calls if c["tools"]]) == 2
    assert HEADING in _notes(tmp_path)


def test_no_limits_never_pause(monkeypatch, tmp_path):
    calls, _ = _setup(monkeypatch, tokens=10 ** 6, cost=100, tool_responses=5)
    out, _ = _run(tmp_path, token_budget=0, cost_budget=0)
    assert out["ok"] and out["text"] == "all done" and "status" not in out
    assert all(c["tools"] for c in calls) and len(calls) == 6
    assert _notes(tmp_path) == ""


@pytest.mark.parametrize("cost", [None, 0])
def test_missing_or_zero_cost_never_pauses(monkeypatch, tmp_path, cost):
    calls, _ = _setup(monkeypatch, tokens=10, cost=cost, tool_responses=3)
    out, _ = _run(tmp_path, token_budget=0, cost_budget=0.01)
    assert out["text"] == "all done" and len(calls) == 4


def test_under_budget_is_unchanged(monkeypatch, tmp_path):
    calls, _ = _setup(monkeypatch, tokens=100, cost=0.001)
    out, _ = _run(tmp_path, token_budget=1000, cost_budget=1)
    assert out["ok"] and out["text"] == "all done" and out["steps"] == 3
    assert len(calls) == 3 and all(c["tools"] for c in calls)
    assert _notes(tmp_path) == ""


def test_budget_rule():
    p = agent_handoff.budget_passed
    assert p(1000, 0, 1000, 0) and not p(999, 0, 1000, 0)
    assert not p(10 ** 9, 10 ** 9, 0, 0)
    assert p(0, 0.5, 0, 0.5) and not p(0, 0, 0, 0.5) and not p(0, None, 0, 0.5)


def test_resume_of_a_native_pause_carries_the_handoff(monkeypatch, tmp_path):
    import netloom
    import view_chat
    _setup(monkeypatch)
    root = str(tmp_path)
    netloom.chat_append(root, "route it", "u1", channel="main", role="user")
    out = ac.run_agent(root, "route it", token_budget=1000, emit=lambda line, **k: None)
    assert out["status"] == "paused_limit"
    netloom.chat_append(root, "paused at limit", "p1", channel="main", role="agent",
                        extra={"paused": "limit"})
    started = []
    monkeypatch.setattr(netloom, "start_agent_turn", lambda *a, **k: started.append(a))
    monkeypatch.setattr(ac, "llm_config", lambda: ("http://x", "k", "m"))
    view_chat.post("/api/v1/chat/resume", {"channel": "main"}, root)
    assert len(started) == 1 and HEADING in started[0][1] and NOTES in started[0][1]

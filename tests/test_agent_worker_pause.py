"""The chat worker writes the pause line for any harness that reports paused_limit."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts", "netloom"))

import agent_claude  # noqa: E402
import agent_codex  # noqa: E402
import agent_core  # noqa: E402
import agent_deep  # noqa: E402
import netloom  # noqa: E402
import settings_store  # noqa: E402
import view_chat  # noqa: E402

TAIL = "the handoff notes are in the plan; resume to continue from them"
HARNESSES = ["claude", "codex", "deepagents", "native"]
LIMITS = {"claude": agent_claude.MAX_TOOL_CALLS, "codex": agent_codex.MAX_TOOL_CALLS,
          "deepagents": agent_deep.MAX_STEPS, "native": agent_core.AGENT_MAX_STEPS}


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: None)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "s" / "settings.json"))
    d = tmp_path / "proj"
    d.mkdir()
    return str(d)


def _mock(monkeypatch, harness, result):
    def fn(*a, **k):
        return dict(result)
    if harness == "native":
        monkeypatch.setattr(agent_core, "run_agent", fn)
        return
    mod = {"claude": agent_claude, "codex": agent_codex, "deepagents": agent_deep}[harness]
    monkeypatch.setattr(mod, "available", lambda: True)
    monkeypatch.setattr(mod, "run", fn)


def _paused_rows(proj):
    return [r for r in view_chat.state(proj)["rows"] if r.get("paused")]


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_limit_pause_is_written_once(proj, monkeypatch, harness):
    settings_store.write({"harness": harness})
    _mock(monkeypatch, harness, {"ok": True, "text": "x", "status": "paused_limit",
                                 "paused": "limit"})
    netloom._agent_worker(proj, "go", "m1", "main", [], "review")
    rows = _paused_rows(proj)
    assert len(rows) == 1
    assert rows[0]["text"] == "paused at limit — " + TAIL
    assert rows[0]["paused"] == "limit"


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_call_cap_pause_names_that_harnesses_limit(proj, monkeypatch, harness):
    settings_store.write({"harness": harness})
    _mock(monkeypatch, harness, {"ok": True, "text": "x", "status": "paused_limit",
                                 "paused": "calls"})
    netloom._agent_worker(proj, "go", "m1", "main", [], "review")
    rows = _paused_rows(proj)
    assert len(rows) == 1
    assert rows[0]["text"] == "paused after %d tool calls — %s" % (LIMITS[harness], TAIL)
    assert rows[0]["paused"] == "calls"


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_normal_result_writes_no_pause(proj, monkeypatch, harness):
    settings_store.write({"harness": harness})
    _mock(monkeypatch, harness, {"ok": True, "text": "x"})
    netloom._agent_worker(proj, "go", "m1", "main", [], "review")
    assert not _paused_rows(proj)


# --- the real Codex harness, with the fake codex --------------------------------

from test_agent_codex import fake_codex, limited, rates, turn  # noqa: E402,F401


def _codex_worker(turn, text="go"):
    settings_store.write({"harness": "codex"})
    return netloom._agent_worker(turn.dir, text, "m1", "main", [], "review")


def _no_stopped_row(project_dir):
    assert not any(r["text"].startswith("agent stopped")
                   for r in view_chat.state(project_dir)["rows"])


def test_a_codex_turn_at_the_usage_limit_writes_the_pause_row(limited, turn):
    limited("high")
    result = _codex_worker(turn)
    assert result["status"] == "paused_limit"
    rows = _paused_rows(turn.dir)
    assert [r["text"] for r in rows] == ["paused at limit — " + TAIL]
    assert rows[0]["paused"] == "limit"
    _no_stopped_row(turn.dir)


def test_a_codex_turn_at_the_cap_writes_the_cap_row(limited, turn):
    limited("low")
    turn.mode("runaway-done")
    result = _codex_worker(turn)
    assert result["paused"] == "calls"
    rows = _paused_rows(turn.dir)
    assert [r["text"] for r in rows] == ["paused after %d tool calls — %s"
                                         % (agent_codex.MAX_TOOL_CALLS, TAIL)]
    _no_stopped_row(turn.dir)


def test_resuming_a_paused_codex_thread_gives_the_handoff_to_a_new_codex_turn(
        limited, turn, monkeypatch):
    limited("high")
    _codex_worker(turn)
    limited("low")                        # the quota is back: the resumed turn runs to its end
    turn.mode("ok")
    started = []
    monkeypatch.setattr(
        netloom, "start_agent_turn",
        lambda root, prompt, msg_id, channel, items, apply_mode, **kw: started.append(
            netloom._agent_worker(root, prompt, msg_id, channel, items, apply_mode)))
    assert view_chat.post("/api/v1/chat/resume", {"channel": "main"}, turn.dir)["ok"]
    assert len(started) == 1 and started[0]["ok"] and "status" not in started[0]
    prompt = turn.call()["prompt"]
    assert "## Handoff (paused at the usage limit)" in prompt
    assert "HANDOFF NOTES: next is VCC" in prompt
    assert "paused" not in view_chat.state(turn.dir)

"""A chat turn run with a skill carries the skill's instructions to the model
in all four harnesses; the next turn without one does not."""

import json
import os
import stat
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_claude  # noqa: E402
import agent_codex  # noqa: E402
import agent_core  # noqa: E402
import agent_deep  # noqa: E402
import netloom  # noqa: E402
import skills  # noqa: E402

MARK = "Review the design read-only. Do not edit anything."


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings" / "s.json"))
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: None)
    proj = tmp_path / "proj"
    proj.mkdir()
    return str(proj)


def review(text="power"):
    got, reason = skills.resolve(None, "review", text, "agent", None)
    assert got and not reason
    return got


def test_resolve_review_carries_the_body_and_the_message():
    got = review("power")
    assert MARK in got and "power" in got


def test_resolve_substitutes_arguments_placeholder(tmp_path, monkeypatch):
    (tmp_path / "echo.md").write_text("---\nname: echo\ndescription: d\n---\nFocus: $ARGUMENTS!\n")
    monkeypatch.setattr(skills, "BUILTIN_DIR", str(tmp_path))
    got, _ = skills.resolve(None, "echo", "usb", "agent", None)
    assert "Focus: usb!" in got and "$ARGUMENTS" not in got


@pytest.mark.parametrize("name,mode,harness", [
    ("nope", "agent", None), ("Bad Name!", "agent", None), ("", "agent", None),
    ("review", "hermes", None), ("review", "agent", "bogus")])
def test_resolve_refuses_with_a_reason(name, mode, harness):
    got, reason = skills.resolve(None, name, "x", mode, harness)
    assert got == "" and reason


def test_native_loop(isolated, monkeypatch):
    sent = []

    def complete(messages, tools):
        sent.append(messages[0]["content"])
        return {"content": "ok"}
    monkeypatch.setattr(agent_core, "chat_complete", complete)
    agent_core.run_agent(isolated, "go", emit=lambda *a, **k: None, skill=review())
    agent_core.run_agent(isolated, "go", emit=lambda *a, **k: None)
    assert MARK in sent[0] and sent[0].startswith(agent_core.system_prompt(
        isolated, agent_core.normalize_apply_mode(False)))
    assert MARK not in sent[1]


FAKE = """#!%(python)s
import json, os, sys
args = sys.argv[1:]
if "--help" in args or "login" in args:
    print("--effort"); sys.exit(0)
data = sys.stdin.read()
with open(os.environ["FAKE_LOG"], "a") as fh:
    fh.write(json.dumps({"argv": args, "stdin": data}) + "\\n")
def say(o): print(json.dumps(o), flush=True)
say({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "result": "done"})
say({"type": "item.completed", "item": {"id": "m", "type": "agent_message", "text": "done"}})
say({"type": "turn.completed", "usage": {}})
"""


def fake_cli(tmp_path, monkeypatch, env):
    exe = tmp_path / "bin" / "cli"
    exe.parent.mkdir()
    exe.write_text(FAKE % {"python": sys.executable})
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "log.jsonl"
    monkeypatch.setenv(env, str(exe))
    monkeypatch.setenv("FAKE_LOG", str(log))
    agent_codex._LOGIN.update(at=0.0, exe=None, value=None)

    def seen():
        return [json.loads(line) for line in log.read_text().splitlines()]
    return seen


def test_claude_code(isolated, tmp_path, monkeypatch):
    seen = fake_cli(tmp_path, monkeypatch, "NETLOOM_CLAUDE_CLI")
    agent_claude.run(isolated, "go", "main", lambda *a, **k: None, skill=review())
    agent_claude.run(isolated, "go", "main", lambda *a, **k: None)
    first, second = [c["argv"][c["argv"].index("--system-prompt") + 1] + c["stdin"]
                     for c in seen()]
    assert MARK in first and MARK not in second


def test_codex(isolated, tmp_path, monkeypatch):
    seen = fake_cli(tmp_path, monkeypatch, "NETLOOM_CODEX_CLI")
    agent_codex.run_turn(isolated, "go", "main", lambda *a, **k: None, skill=review())
    agent_codex.run_turn(isolated, "go", "main", lambda *a, **k: None)
    first, second = [c["stdin"] for c in seen()]
    assert MARK in first and MARK not in second


def test_deep(isolated, monkeypatch):
    prompts = []
    fake = types.ModuleType("deepagents")

    def create_deep_agent(**kw):
        prompts.append(kw["system_prompt"])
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
    for kw in ({"skill": review()}, {}):
        with pytest.raises(RuntimeError):
            agent_deep.run(isolated, "go", "main", lambda *a: None, **kw)
    assert MARK in prompts[0] and MARK not in prompts[1]

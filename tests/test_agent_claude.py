"""Claude Code harness (agent_claude.py): the command line it builds, how it
replays the CLI's stream-json into transcript and activity, and how failures
are told apart. A fake `claude` executable stands in for the real one - no
login, no usage."""

import json
import os
import shutil
import stat
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_claude  # noqa: E402
import agent_core  # noqa: E402
import netloom  # noqa: E402
import settings_store  # noqa: E402
import view_chat  # noqa: E402

FAKE = r'''#!%(python)s
import json, os, sys, time
if "--version" in sys.argv:
    print("9.9.9 (Claude Code)")
    sys.exit(0)
if "--help" in sys.argv:
    if os.environ.get("FAKE_CLAUDE_HELP_LOG"):
        with open(os.environ["FAKE_CLAUDE_HELP_LOG"], "a") as fh:
            fh.write("help\n")
    how = os.environ.get("FAKE_CLAUDE_HELP", "effort")
    if how == "fail":
        sys.exit(3)
    if how == "hang":
        time.sleep(30)
    print("Usage: claude [options]\n  --model <model>  Model")
    if how == "effort":
        print("  --effort <level>  Effort level (low, medium, high)")
    sys.exit(0)
if sys.argv[1:3] == ["auth", "status"]:
    state = os.environ.get("FAKE_CLAUDE_LOGIN", "old")
    if state == "old":                     # a CLI without `auth status`
        sys.exit(2)
    info = {"loggedIn": state == "in", "authMethod": "claude.ai",
            "email": "someone@example.com", "orgName": "Example Org",
            "subscriptionType": "max"}
    info.update(json.loads(os.environ.get("FAKE_CLAUDE_AUTH", "{}")))
    print(json.dumps({k: v for k, v in info.items() if v is not None}))
    sys.exit(0)
prompt = sys.stdin.read()
with open(os.environ["FAKE_CLAUDE_LOG"], "w") as fh:
    json.dump({"argv": sys.argv[1:], "prompt": prompt, "cwd": os.getcwd()}, fh)
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
def say(event):
    print(json.dumps(event), flush=True)
with open(os.environ["FAKE_CLAUDE_LOG"] + ".all", "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "prompt": prompt}) + "\n")
if ("usage limit is nearly reached" in prompt      # the hand-off turn, after a limit
        or "reached its limit of" in prompt):     # or after the tool-call cap
    say({"type": "result", "subtype": "success", "is_error": False,
         "result": os.environ.get("FAKE_HANDOFF", "Placed R1. Next: wire C1.")})
    sys.exit(0)
if mode == "crash":
    sys.stderr.write("Invalid API key - please run /login\n")
    sys.exit(1)
say({"type": "system", "subtype": "init",
     "model": os.environ.get("FAKE_CLAUDE_INIT_MODEL", "claude-test") or None,
     "mcp_servers": [{"name": "netloom",
                      "status": "failed" if mode == "mcp-failed" else "connected"}],
     "tools": ["mcp__netloom__model_list-items"]})
if mode == "mcp-failed":
    time.sleep(30)
if os.environ.get("FAKE_CLAUDE_SLEEP"):
    time.sleep(float(os.environ["FAKE_CLAUDE_SLEEP"]))
print("not json at all", flush=True)
say({"type": "assistant", "message": {"content": [
    {"type": "thinking", "thinking": ""},
    {"type": "tool_use", "id": "t1", "name": "mcp__netloom__model_list-items",
     "input": {"kind": "pcb"}}]}})
info = {"status": "allowed"}
if os.environ.get("FAKE_UTIL"):
    info["utilization"] = float(os.environ["FAKE_UTIL"])
if os.environ.get("FAKE_RATE_INFO"):
    info.update(json.loads(os.environ["FAKE_RATE_INFO"]))
say({"type": "rate_limit_event", "rate_limit_info": info})
say({"type": "user", "message": {"content": [
    {"type": "tool_result", "tool_use_id": "t1",
     "content": [{"type": "text", "text": "{\"ok\": true,\n \"counts\": {\"pads\": 8}}"}]}]}})
if mode in ("bad-json", "bad-json-forever"):
    for i in range(3 if mode == "bad-json" else 20):
        say({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "b%%d" %% i, "name": "mcp__netloom__design_place-symbol",
             "input": {"__unparsedToolInput": {"raw": "{\"at\": [100.33, solid]}", "len": 24}}}]}})
        say({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "b%%d" %% i, "is_error": True,
             "content": "<tool_use_error>InputValidationError: could not be parsed as JSON"}]}})
    if mode == "bad-json-forever":
        time.sleep(30)
if mode in ("ask", "ask-auto"):
    reply = {"ok": True, "status": "waiting", "gate_id": os.environ["FAKE_GATE"]}
    if mode == "ask-auto":
        reply = {"ok": True, "auto": True, "chosen": {"id": "ldo", "label": "LDO"}}
    say({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "q1", "name": "mcp__netloom__agent_ask", "input": {}},
        {"type": "tool_use", "id": "q2", "name": "mcp__netloom__run_bom", "input": {}}]}})
    say({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "q1",
         "content": [{"type": "text", "text": json.dumps(reply)}]}]}})
    time.sleep(1 if mode == "ask-auto" else 30)
if mode in ("limit", "budget"):
    usage = {"input_tokens": 60, "output_tokens": 50}
    for i in range(2, 6):
        say({"type": "assistant", "message": {"id": "m%%d" %% i, "usage": usage, "content": [
            {"type": "tool_use", "id": "t%%d" %% i, "name": "mcp__netloom__run_bom", "input": {}}]}})
        say({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t%%d" %% i, "content": "ok %%d" %% i}]}})
    say({"type": "result", "subtype": "success", "is_error": False,
         "result": "all done", "usage": usage})
    sys.exit(0)
if mode.startswith("stop-"):
    import signal
    def note(word):
        with open(os.environ["FAKE_SIGNAL_LOG"], "a") as fh:
            fh.write(word + "\n")
    def on_term(*_):
        note("TERM")
        if mode != "stop-stubborn":
            sys.exit(0)
    signal.signal(signal.SIGTERM, on_term)
    if mode == "stop-tool":
        say({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "s1", "name": "mcp__netloom__model_list-items",
             "input": {}}]}})
        time.sleep(1)
        note("result")
        say({"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "s1", "content": "ok"}]}})
    time.sleep(30)
if mode == "hang":
    time.sleep(30)
if mode == "error-after-tool":
    say({"type": "result", "subtype": "error_during_execution", "is_error": True,
         "result": "overloaded"})
    sys.exit(1)
if mode == "runaway":
    for i in range(460):
        say({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "r%%d" %% i, "name": "mcp__netloom__run_kicad_drc",
             "input": {}}]}})
    time.sleep(30)
if mode.startswith("pcb"):
    edit = {"ok": mode != "pcb-failed", "applied": False, "pending": "g1"}
    say({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "e1", "name": "mcp__netloom__model_pcb_add-track",
         "input": {"points": [[0, 0], [5, 0]]}}]}})
    say({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "e1",
         "content": [{"type": "text", "text": json.dumps(edit)}]}]}})
    reply = "track staged."
    if mode == "pcb-final-tool":
        say({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "f1", "name": "mcp__netloom__agent_board_status",
             "input": {}}]}})
        reply += "\n\n" + os.environ["FAKE_BLOCK"]
    say({"type": "result", "subtype": "success", "is_error": False, "num_turns": 3,
         "result": reply})
    sys.exit(0)
say({"type": "assistant", "message": {"content": [{"type": "text", "text": "4 footprints."}]}})
result = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
          "result": "4 footprints."}
result.update(json.loads(os.environ.get("FAKE_CLAUDE_RESULT", "{}")))
say(result)
'''


@pytest.fixture
def claude(monkeypatch, tmp_path):
    """A project, a fake CLI and an isolated settings file."""
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: None)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings" / "settings.json"))
    settings_store.write({"web": {"enabled": True, "search_provider": "brave",
                                  "search_key": "k"}})
    box = str(tmp_path / "box")
    os.makedirs(box)
    proj = os.path.join(box, "proj")
    os.makedirs(proj)
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    exe = os.path.join(box, "claude")
    with open(exe, "w", encoding="utf-8") as fh:
        fh.write(FAKE % {"python": sys.executable})
    os.chmod(exe, os.stat(exe).st_mode | stat.S_IXUSR)
    log = os.path.join(box, "call.json")
    monkeypatch.setenv("NETLOOM_CLAUDE_CLI", exe)
    monkeypatch.setenv("FAKE_CLAUDE_LOG", log)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")

    def call():
        with open(log, encoding="utf-8") as fh:
            return json.load(fh)

    return type("C", (), {"dir": proj, "exe": exe, "call": staticmethod(call),
                          "call_path": log,
                          "mode": staticmethod(lambda m: monkeypatch.setenv("FAKE_CLAUDE_MODE", m))})


@pytest.fixture
def help_log(claude, monkeypatch):
    """Counts the --help calls of the fake CLI; starts with an empty cache."""
    log = os.path.join(os.path.dirname(claude.exe), "help.log")
    monkeypatch.setenv("FAKE_CLAUDE_HELP_LOG", log)
    agent_claude._EFFORT.clear()

    def count():
        if not os.path.exists(log):
            return 0
        with open(log, encoding="utf-8") as fh:
            return len(fh.read().split())
    return count


def test_effort_levels_follow_the_help_output(claude, monkeypatch):
    agent_claude._EFFORT.clear()
    assert agent_claude.effort_levels() == ["low", "medium", "high"]
    monkeypatch.setenv("FAKE_CLAUDE_HELP", "plain")
    assert agent_claude.effort_levels(fresh=True) == []


def test_effort_levels_are_empty_when_the_help_call_goes_wrong(claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_HELP", "fail")
    assert agent_claude.effort_levels(fresh=True) == []
    monkeypatch.setenv("FAKE_CLAUDE_HELP", "hang")
    monkeypatch.setattr(agent_claude, "HELP_TIMEOUT", 0.5)
    assert agent_claude.effort_levels(fresh=True) == []
    monkeypatch.setenv("NETLOOM_CLAUDE_CLI", os.path.join(claude.dir, "nope"))
    assert agent_claude.effort_levels(fresh=True) == []
    bad = os.path.join(claude.dir, "notexec")
    with open(bad, "w", encoding="utf-8") as fh:
        fh.write("x")
    os.chmod(bad, 0o755)                   # exists, cannot be started
    monkeypatch.setenv("NETLOOM_CLAUDE_CLI", bad)
    assert agent_claude.effort_levels(fresh=True) == []


def test_effort_levels_are_asked_once_per_cli(claude, help_log, monkeypatch):
    assert agent_claude.effort_levels() == ["low", "medium", "high"]
    assert agent_claude.effort_levels() == ["low", "medium", "high"]
    assert help_log() == 1
    other = os.path.join(claude.dir, "claude2")
    shutil.copy(claude.exe, other)
    monkeypatch.setenv("NETLOOM_CLAUDE_CLI", other)
    agent_claude.effort_levels()
    assert help_log() == 2
    agent_claude.effort_levels(fresh=True)
    assert help_log() == 3


def _run(claude, text="how many footprints?", **kw):
    lines, acts = [], []
    out = agent_claude.run(claude.dir, text, "main", lambda line, **_kw: lines.append(line),
                           on_activity=acts.append, **kw)
    return out, lines, acts


def test_a_turn_is_replayed_into_transcript_and_activity(claude):
    out, lines, acts = _run(claude, items=["u1"])
    assert out == {"ok": True, "text": "4 footprints.", "harness": "claude", "tool_calls": 1}
    assert not any(line.startswith("agent (") for line in lines)     # no line that only names the model
    assert lines[0] == '→ model.list-items {"kind": "pcb"}'          # the real tool name
    assert lines[1] == '  {"ok": true,  "counts": {"pads": 8}}'      # one line, newline -> space
    assert lines[-1] == "4 footprints." and lines.count("4 footprints.") == 1
    assert acts == [agent_core.activity_of("model.list-items", {"kind": "pcb"})]
    assert "Selected item ids: u1" in claude.call()["prompt"]
    assert os.path.realpath(claude.call()["cwd"]) == os.path.realpath(claude.dir)


def test_mentions_reach_the_claude_code_prompt(claude):
    _run(claude, mentions=[{"kind": "part", "name": "R3"}, {"kind": "net", "name": "+3V3"}])
    prompt = claude.call()["prompt"]
    assert "R3" in prompt and "+3V3" in prompt


def test_the_command_line_confines_claude_to_the_eda_tools(claude, monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", "/some/roots")
    monkeypatch.setenv("SECRET_TOKEN", "do-not-forward")
    _run(claude)
    argv = claude.call()["argv"]

    def value(flag):
        return argv[argv.index(flag) + 1]

    assert argv[0] == "-p" and value("--output-format") == "stream-json"
    assert value("--tools") == ""                                    # no Bash, no file tools
    assert "--strict-mcp-config" in argv and "--no-session-persistence" in argv
    assert value("--allowedTools") == "mcp__netloom"
    assert value("--setting-sources") == ""
    settings = json.loads(value("--settings"))
    assert "disableAllHooks" not in settings and list(settings["hooks"]) == ["Stop"]
    (group,) = settings["hooks"]["Stop"]
    (hook,) = group["hooks"]
    assert hook["type"] == "command"
    assert "board_gate.py" in hook["command"] and claude.dir in hook["command"]
    assert "--model" not in argv and "--bare" not in argv            # --bare ignores the login
    assert "bypassPermissions" not in " ".join(argv)
    server = json.loads(value("--mcp-config"))["mcpServers"]
    assert list(server) == ["netloom"]
    spec = server["netloom"]
    assert spec["command"] == sys.executable
    assert spec["args"] == [os.path.join(ROOT, "scripts", "netloom", "mcp_server.py"),
                            "--project", claude.dir, "--no-apply"]
    # the configured roots stay, and the open project rides along as an extra root
    assert spec["env"]["NETLOOM_ROOTS"].split(":") == ["/some/roots", os.path.realpath(claude.dir)]
    assert "SECRET_TOKEN" not in spec["env"]
    prompt = value("--system-prompt")
    assert "rc_led.kicad_pcb" in prompt and "Every edit is staged" in prompt
    assert "```mermaid" in prompt and "power tree" in prompt
    assert prompt == agent_claude.system_prompt(claude.dir)


def test_the_claude_system_prompt_carries_the_mermaid_hint(tmp_path):
    prompt = agent_claude.system_prompt(str(tmp_path))
    assert "```mermaid" in prompt and "architecture" in prompt
    assert "power tree" in prompt


def test_model_and_auto_apply_are_passed_on_only_when_set(claude):
    settings_store.write({"harness": "claude", "claude_model": "opus"})
    _run(claude, auto_apply_small=True)
    argv = claude.call()["argv"]
    assert argv[argv.index("--model") + 1] == "opus"
    server = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["netloom"]
    assert server["args"][-2:] == ["--no-apply", "--auto-apply-small"]
    assert "Small edits are applied directly" in argv[argv.index("--system-prompt") + 1]


def test_earlier_turns_of_the_channel_come_along(claude):
    netloom.chat_append(claude.dir, "what is R1?", "m0", role="user")
    netloom.chat_append(claude.dir, "→ model.list-items {}", "m0", role="agent")   # narration
    netloom.chat_append(claude.dir, "R1 is 1k.", "m0", role="agent")
    netloom.chat_append(claude.dir, "and C1?", "m1", role="user")
    _run(claude, text="and C1?")
    prompt = claude.call()["prompt"]
    assert prompt == ("Conversation so far:\nUser: what is R1?\n\nYou: R1 is 1k."
                      "\n\nCurrent message:\nand C1?")


def test_failures_before_any_tool_call_may_fall_back(claude):
    claude.mode("crash")
    with pytest.raises(agent_claude.ClaudeCodeError) as exc:
        _run(claude)
    assert not isinstance(exc.value, agent_claude.ClaudeCodePartialError)
    assert "please run /login" in str(exc.value)                     # the CLI's own words
    claude.mode("mcp-failed")
    with pytest.raises(agent_claude.ClaudeCodeError) as exc:
        _run(claude)
    assert "tool server did not start" in str(exc.value)
    assert not isinstance(exc.value, agent_claude.ClaudeCodePartialError)


def test_failures_after_a_tool_call_are_partial(claude):
    claude.mode("error-after-tool")
    with pytest.raises(agent_claude.ClaudeCodePartialError) as exc:
        _run(claude)
    assert "after 1 tool call" in str(exc.value) and "overloaded" in str(exc.value)
    claude.mode("hang")
    with pytest.raises(agent_claude.ClaudeCodePartialError) as exc:
        _run(claude, timeout=1.5)
    assert "no answer within" in str(exc.value)
    claude.mode("runaway")      # the cap pauses the turn with handoff notes, it does not fail
    out = _run(claude)[0]
    assert out["status"] == "paused_limit" and out["tool_calls"] > agent_claude.MAX_TOOL_CALLS


def test_a_missing_cli_is_reported_not_guessed(claude, monkeypatch):
    monkeypatch.setenv("NETLOOM_CLAUDE_CLI", os.path.join(claude.dir, "nope"))
    assert agent_claude.available() is False
    assert agent_claude.probe()["ok"] is False
    with pytest.raises(agent_claude.ClaudeCodeError):
        agent_claude.run(claude.dir, "hi", "main", lambda line: None)


def test_settings_know_the_harness_and_need_no_key_for_it(claude):
    assert view_chat.agent_available() == (False, None)             # native: no key
    out = settings_store.write({"harness": "claude"})
    assert out["harness"] == "claude" and out["agent_ready"] is True and out["key_set"] is False
    assert view_chat.agent_available() == (True, "claude code")
    assert agent_core.probe()["reply"] == "9.9.9 (Claude Code)"     # Test spends nothing
    assert settings_store.write({"claude_model": "claude-opus-5-5"})["claude_model"] == "claude-opus-5-5"
    assert view_chat.agent_available() == (True, "claude-opus-5-5")
    with pytest.raises(ValueError):
        settings_store.write({"claude_model": "bad model!"})
    with pytest.raises(ValueError):
        settings_store.write({"harness": "gpt"})


def test_the_claude_provider_is_the_subscription_login(claude, monkeypatch):
    out = settings_store.write({"base_url": "https://api.deepseek.com/v1",
                                "key": "sk-test-abcdefgh", "model": "deepseek-chat"})
    assert out["provider"] == "deepseek" and out["harness"] == "native"
    out = settings_store.write({"provider": "claude", "claude_model": "opus"})
    assert out["provider"] == "claude" and out["harness"] == "claude"
    assert out["key_set"] is True and out["base_url"]        # kept for the way back
    assert view_chat.agent_available() == (True, "opus")
    out = settings_store.write({"provider": "deepseek", "harness": "deepagents"})
    assert out["provider"] == "deepseek" and out["harness"] == "deepagents"
    assert settings_store.write({"provider": "claude"})["harness"] == "claude"
    assert settings_store.write({"provider": "deepseek"})["harness"] == "native"
    with pytest.raises(ValueError):
        settings_store.write({"provider": "gpt"})


def test_login_status_names_the_plan_and_nothing_personal(claude, monkeypatch):
    import view_api_v1
    assert agent_claude.login(fresh=True) == {"logged_in": None, "method": "", "plan": ""}
    monkeypatch.setenv("FAKE_CLAUDE_LOGIN", "in")
    who = agent_claude.login(fresh=True)
    assert who == {"logged_in": True, "method": "claude.ai", "plan": "max"}
    shown = json.dumps(view_api_v1.get_settings())
    assert '"plan": "max"' in shown
    assert "someone@example.com" not in shown and "Example Org" not in shown
    settings_store.write({"provider": "claude"})
    assert agent_core.probe()["reply"] == "9.9.9 (Claude Code), signed in (max)"
    monkeypatch.setenv("FAKE_CLAUDE_LOGIN", "out")
    probe = agent_core.probe()
    assert probe["ok"] is False and "claude auth login" in probe["error"]


def _worker(project_dir, text="check R1", auto=False):
    t = threading.Thread(target=netloom._agent_worker,
                         args=(project_dir, text, "m1", "main", [], auto))
    t.start()
    t.join(timeout=20)
    assert not t.is_alive()
    rows, _skipped = netloom.read_chat_tail(project_dir)
    return [str(r.get("text") or "") for r in rows]


def test_the_chat_worker_runs_the_claude_harness(claude, monkeypatch):
    settings_store.write({"harness": "claude"})
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda *a, **k: pytest.fail("the native loop must not run"))
    out = view_chat.send(claude.dir, {"text": "check R1", "mode": "agent"})   # no key, no 503
    assert out["ok"]
    for t in threading.enumerate():
        if t.name == "netloom-agent":
            t.join(timeout=20)
    rows, _skipped = netloom.read_chat_tail(claude.dir)
    texts = [str(r.get("text") or "") for r in rows]
    assert "agent (claude code, claude-test)" not in texts and texts[-1] == "4 footprints."


def test_the_chat_worker_stops_instead_of_guessing(claude, monkeypatch):
    settings_store.write({"harness": "claude"})
    native = []
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda *a, **k: native.append(1) or {"ok": True, "text": "native"})
    claude.mode("error-after-tool")                    # ran a tool: never re-run natively
    texts = _worker(claude.dir)
    assert any("check the ghosts before retrying" in t for t in texts) and not native
    claude.mode("crash")                               # ran nothing, but there is no key
    texts = _worker(claude.dir)
    assert any("nothing was changed" in t for t in texts) and not native
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    texts = _worker(claude.dir)                        # with a key the native loop answers
    assert any("falling back to the native loop" in t for t in texts) and native == [1]
    monkeypatch.setenv("NETLOOM_CLAUDE_CLI", os.path.join(claude.dir, "nope"))
    texts = _worker(claude.dir)
    assert any("claude code is not installed" in t for t in texts) and native == [1, 1]


def test_the_mcp_server_leaves_apply_to_the_user_when_told(tmp_path):
    pytest.importorskip("fastmcp")
    import mcp_server
    proj = str(tmp_path / "claude-mcp")
    os.makedirs(proj)
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb"), proj)
    staged = json.loads(mcp_server._call(proj, "model.pcb.add-track",
                                         {"points": [[120, 140], [124, 140]]}, no_apply=True))
    assert staged["ok"] and staged["applied"] is False
    for action in ("apply", "dismiss"):
        out = json.loads(mcp_server._call(proj, "agent.ghosts",
                                          {"action": action, "id": "*"}, no_apply=True))
        assert out["ok"] is False and "user's click" in out["error"]
    listed = json.loads(mcp_server._call(proj, "agent.ghosts", {"action": "list"}, no_apply=True))
    assert listed["ok"] and listed["count"] == 1                     # still pending
    assert json.loads(mcp_server._call(proj, "agent.ghosts", {}, no_apply=True))["ok"]
    # without the flag a headless client still applies its own ghosts (as before)
    applied = json.loads(mcp_server._call(proj, "agent.ghosts", {"action": "apply", "id": "*"}))
    assert applied["ok"], applied
    assert mcp_server.build(proj, no_apply=True, auto_apply_small=True) is not None


def test_the_turn_scope_reaches_the_mcp_server(claude):
    _run(claude, "change R1 to 10k @GND")
    argv = claude.call()["argv"]
    spec = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["netloom"]
    assert json.loads(spec["args"][spec["args"].index("--scope-json") + 1]) == ["GND", "R1"]


def test_an_empty_scope_adds_no_server_flag(claude):
    _run(claude, "build me a voltage divider")
    argv = claude.call()["argv"]
    spec = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["netloom"]
    assert "--scope-json" not in spec["args"]


def test_the_mcp_server_flags_out_of_scope_edits(tmp_path):
    pytest.importorskip("fastmcp")
    import mcp_server
    proj = str(tmp_path / "claude-mcp")
    os.makedirs(proj)
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_sch"), proj)
    model = netloom.model_edit_model("sch", os.path.join(proj, "rc_led.kicad_sch"))
    c1 = next(s["uuid"] for s in model.items()["symbols"] if s["reference"] == "C1")
    move = {"ids": [c1], "dx": 1, "dy": 0}
    out = json.loads(mcp_server._call(proj, "model.sch.move-items", move,
                                      auto_apply_small=True, scope=["R1"]))
    assert out["applied"] is False and out["out_of_scope"] is True and "C1" in out["scope_reason"]
    out = json.loads(mcp_server._call(proj, "model.sch.move-items", move, auto_apply_small=True))
    assert out["applied"] is True and "out_of_scope" not in out      # no scope: as before


def test_the_mcp_server_passes_auto_apply_on(monkeypatch):
    pytest.importorskip("fastmcp")
    import mcp_server
    seen = {}
    monkeypatch.setattr(agent_core, "execute_tool",
                        lambda project, name, args, auto_apply_small=False:
                        seen.update(auto=auto_apply_small) or {"ok": True})
    mcp_server._call("/p", "model.sch.add-label", {"text": "X"})
    assert seen["auto"] is False                                     # the default: stage all
    mcp_server._call("/p", "model.sch.add-label", {"text": "X"}, auto_apply_small=True)
    assert seen["auto"] is True


def test_unreadable_tool_arguments_are_one_short_line_and_not_a_tool_call(claude):
    claude.mode("bad-json")
    out, lines, _ = _run(claude)
    assert out["ok"] and out["tool_calls"] == 1          # the three slips do not count
    slips = [line for line in lines if "unreadable arguments" in line]
    assert len(slips) == 3 and "design.place-symbol" in slips[0]
    assert not any("__unparsedToolInput" in line or "InputValidationError" in line
                   for line in lines)


def test_a_model_stuck_on_unreadable_arguments_is_stopped(claude):
    claude.mode("bad-json-forever")
    with pytest.raises(agent_claude.ClaudeCodeError) as exc:
        _run(claude)
    assert "unreadable tool arguments %d times" % agent_claude.MAX_BAD_CALLS in str(exc.value)
    assert "another model" in str(exc.value)


def test_a_turn_has_room_for_a_real_schematic():
    """A 15-part schematic took 66 tool calls; the old cap of 40 cut it in half."""
    assert agent_claude.MAX_TOOL_CALLS >= 150
    assert agent_claude.TURN_TIMEOUT >= 900


API = {"authMethod": "api_key", "subscriptionType": None}
USAGE = {"input_tokens": 10, "cache_creation_input_tokens": 5,
         "cache_read_input_tokens": 100, "output_tokens": 7}


def _usage_run(claude, monkeypatch, result=None, auth=None, login="in"):
    """One turn whose result event / login the fake CLI reports; returns the
    usage the harness handed to emit (None when it gave none)."""
    monkeypatch.setenv("FAKE_CLAUDE_LOGIN", login)
    monkeypatch.setenv("FAKE_CLAUDE_RESULT", json.dumps(result or {}))
    monkeypatch.setenv("FAKE_CLAUDE_AUTH", json.dumps(auth or {}))
    agent_claude._LOGIN.update(at=0.0, exe=None, value=None)
    rows = []
    agent_claude.run(claude.dir, "hi", "main",
                     lambda line, **kw: rows.append((line, kw.get("usage"))))
    assert [r for r in rows if r[1] is not None] in ([], [rows[-1]])   # closing row only
    return rows[-1][1]


def test_the_closing_row_carries_the_result_events_tokens(claude, monkeypatch):
    got = _usage_run(claude, monkeypatch, {"usage": USAGE})
    assert got == {"input_tokens": 115, "output_tokens": 7}


def test_an_api_billed_turn_also_stores_the_reported_cost(claude, monkeypatch):
    got = _usage_run(claude, monkeypatch, {"usage": USAGE, "total_cost_usd": 0.0123}, API)
    assert got == {"input_tokens": 115, "output_tokens": 7, "cost": 0.0123, "currency": "USD"}


def test_a_subscription_turn_stores_no_cost(claude, monkeypatch):
    got = _usage_run(claude, monkeypatch, {"usage": USAGE, "total_cost_usd": 0.5})
    assert got == {"input_tokens": 115, "output_tokens": 7}


def test_an_unknown_billing_type_stores_no_cost(claude, monkeypatch):
    got = _usage_run(claude, monkeypatch, {"usage": USAGE, "total_cost_usd": 0.5},
                     login="old")
    assert got == {"input_tokens": 115, "output_tokens": 7}


def test_a_result_without_usage_leaves_the_row_bare(claude, monkeypatch):
    assert _usage_run(claude, monkeypatch, {"total_cost_usd": 0.5}, API) is None


def test_the_worker_stores_usage_on_the_final_row_only(claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_RESULT", json.dumps({"usage": USAGE}))
    settings_store.write({"harness": "claude"})
    netloom._agent_worker(claude.dir, "hi", "m1", "main", [], False)
    rows, _ = netloom.read_chat_tail(claude.dir, channel="main")
    assert [r["text"] for r in rows if "usage" in r] == ["4 footprints."]
    assert rows[-1]["usage"] == {"input_tokens": 115, "output_tokens": 7}


def _asked(claude, monkeypatch):
    out = agent_core.execute_tool(claude.dir, "agent.ask", {
        "question": "Which 3V3 regulator?", "recommended": "ldo",
        "options": [{"id": "ldo", "label": "LDO", "why": "cheap"},
                    {"id": "buck", "label": "Buck", "why": "efficient"}]})
    monkeypatch.setenv("FAKE_GATE", out["gate_id"])
    return out["gate_id"]


def test_a_question_ends_the_turn_waiting(claude, monkeypatch):
    gate_id = _asked(claude, monkeypatch)
    claude.mode("ask")
    out, lines, _acts = _run(claude, auto_apply_small=True)
    assert out["ok"] is True and out["status"] == "waiting" and out["gate_id"] == gate_id
    assert any("Which 3V3 regulator?" in x and "cheap" in x and not x.startswith(("→", "  "))
               for x in lines)
    assert "4 footprints." not in lines
    gate = netloom.read_json(os.path.join(claude.dir, ".netloom", "workflow", "gate.json"))
    assert gate["channel"] == "main" and gate["auto_apply"] is True


def test_an_auto_answer_does_not_end_the_turn(claude, monkeypatch):
    _asked(claude, monkeypatch)
    claude.mode("ask-auto")
    out, _lines, _acts = _run(claude)
    assert out.get("status") != "waiting" and out["text"] == "4 footprints."


def _mode_server_args(claude):
    argv = claude.call()["argv"]
    spec = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["netloom"]
    return spec["args"][3:], argv[argv.index("--system-prompt") + 1]


def test_all_mode_starts_the_server_in_all_mode_and_still_no_apply(claude):
    _run(claude, apply_mode="all")
    args, prompt = _mode_server_args(claude)
    assert args == ["--no-apply", "--apply-mode", "all"]
    assert "applied directly" in prompt and "locked" in prompt
    assert "Every edit is staged" not in prompt


def test_review_and_small_mode_keep_the_server_arguments(claude):
    _run(claude, apply_mode="review")
    assert _mode_server_args(claude)[0] == ["--no-apply"]
    assert "Every edit is staged" in _mode_server_args(claude)[1]
    _run(claude, apply_mode="small")
    assert _mode_server_args(claude)[0] == ["--no-apply", "--auto-apply-small"]


def test_the_mcp_server_passes_the_apply_mode_on(monkeypatch):
    pytest.importorskip("fastmcp")
    import mcp_server
    seen = {}
    monkeypatch.setattr(agent_core, "execute_tool",
                        lambda project, name, args, auto_apply_small=False, apply_mode=None:
                        seen.update(mode=apply_mode) or {"ok": True})
    mcp_server._call("/p", "model.sch.add-label", {"text": "X"}, apply_mode="all")
    assert seen["mode"] == "all"


def _server_args(claude):
    argv = claude.call()["argv"]
    cfg = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["netloom"]
    return argv, cfg


def test_an_ask_turn_starts_the_mcp_server_read_only(claude):
    _run(claude, ask=True, auto_apply_small=True)
    argv, cfg = _server_args(claude)
    assert "--read-only" in cfg["args"] and "--auto-apply-small" not in cfg["args"]
    prompt = argv[argv.index("--system-prompt") + 1]
    assert "read-only" in prompt and "Small edits are applied" not in prompt
    _run(claude)
    argv, cfg = _server_args(claude)
    assert "--read-only" not in cfg["args"]
    assert "read-only" not in argv[argv.index("--system-prompt") + 1]


def test_the_server_of_an_ask_turn_lists_no_write_tool(claude):
    pytest.importorskip("fastmcp")
    import asyncio
    import mcp_server
    from fastmcp import Client
    _run(claude, ask=True)
    _, cfg = _server_args(claude)
    args = cfg["args"]
    project = args[args.index("--project") + 1]

    async def listed():
        async with Client(mcp_server.build(project, read_only="--read-only" in args)) as c:
            return {t.name for t in await c.list_tools()}
    assert asyncio.run(listed()) == set(agent_core.ASK_TOOLS)


BLOCK = "Board status (DRC on the board on disk): clean - 0 unrouted nets, no errors, no warnings."


def _status_stub(monkeypatch):
    seen = []

    def board_status(project_dir, board=None):
        seen.append((project_dir, board))
        return {"ran": True, "text": BLOCK}
    monkeypatch.setattr(agent_core, "board_status", board_status)
    return seen


def test_a_pcb_edit_turn_ends_with_the_status_block(claude, monkeypatch):
    seen = _status_stub(monkeypatch)
    claude.mode("pcb")
    out, lines, _ = _run(claude)
    assert out["text"] == "track staged.\n\n" + BLOCK
    assert lines[-1] == out["text"] and len(seen) == 1


def test_a_turn_without_a_successful_pcb_edit_runs_no_check(claude, monkeypatch):
    seen = _status_stub(monkeypatch)
    claude.mode("pcb-failed")
    assert _run(claude)[0]["text"] == "track staged." and seen == []
    claude.mode("ok")
    assert _run(claude)[0]["text"] == "4 footprints." and seen == []


def test_the_status_block_is_not_doubled_when_the_model_called_the_final_tool(
        claude, monkeypatch):
    _status_stub(monkeypatch)
    monkeypatch.setenv("FAKE_BLOCK", BLOCK)
    claude.mode("pcb-final-tool")
    out, lines, _ = _run(claude)
    assert out["text"].count(BLOCK) == 1 and lines[-1].count(BLOCK) == 1


def test_a_failed_turn_gets_no_status_block(claude, monkeypatch):
    seen = _status_stub(monkeypatch)
    claude.mode("error-after-tool")
    with pytest.raises(agent_claude.ClaudeCodePartialError):
        _run(claude)
    assert seen == []


def test_the_system_prompt_carries_the_rule_and_names_the_final_tool():
    text = agent_claude.system_prompt(ROOT)
    assert "empty ratsnest" in text
    assert agent_claude.TOOL_PREFIX + "agent_board_status" in text


# ---- wrap-up at the usage limit ------------------------------------------- #

def _tool_lines(lines):
    return [line for line in lines if line.startswith("→ ")]


def _handoff_requests(claude):
    log = claude.call_path + ".all"
    if not os.path.exists(log):
        return []
    with open(log, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh]
    return [r for r in rows if "usage limit is nearly reached" in r["prompt"]]


def test_a_limit_event_at_the_threshold_wraps_the_turn_up(claude, monkeypatch):
    monkeypatch.setenv("FAKE_UTIL", "0.95")
    claude.mode("limit")
    out, lines, _ = _run(claude)
    assert out["status"] == "paused_limit" and out["ok"] is True
    calls = _tool_lines(lines)
    # t1 was in flight when the event came, plus at most one more pair
    assert len(calls) == 2 and "run.bom" in calls[1]
    assert "all done" not in lines and out["tool_calls"] == 2
    requests = _handoff_requests(claude)
    assert len(requests) == 1 and "how many footprints?" in requests[0]["prompt"]


def test_the_handoff_notes_reach_the_plan_through_plan_update(claude, monkeypatch):
    import agent_plan
    agent_plan.update(claude.dir, {"next": ["route"]}, "Earlier notes.")
    before = agent_plan.load_plan(claude.dir)
    monkeypatch.setenv("FAKE_UTIL", "0.95")
    claude.mode("limit")
    seen, real = [], agent_core.execute_tool

    def spy(project_dir, name, args, *a, **k):
        seen.append(name)
        return real(project_dir, name, args, *a, **k)
    monkeypatch.setattr(agent_core, "execute_tool", spy)
    _run(claude)
    assert seen == ["plan.update"]
    assert agent_plan.load_plan(claude.dir) == before            # only the notes changed
    notes = agent_plan.load_notes(claude.dir)
    assert notes.startswith("Earlier notes.") and "Placed R1. Next: wire C1." in notes
    _run(claude)                                                   # a second pause replaces its section
    assert agent_plan.load_notes(claude.dir).count(agent_claude.HANDOFF_HEADING) == 1


def test_the_token_budget_stands_in_when_the_cli_reports_no_limit(claude):
    settings_store.write({"token_budget": 200})
    claude.mode("budget")
    out, lines, _ = _run(claude)
    assert out["status"] == "paused_limit"
    assert len(_handoff_requests(claude)) == 1
    assert len(_tool_lines(lines)) < 5


def test_the_token_budget_is_ignored_while_the_cli_reports_utilization(claude, monkeypatch):
    settings_store.write({"token_budget": 200})
    monkeypatch.setenv("FAKE_UTIL", "0.1")
    claude.mode("budget")
    out, _, _ = _run(claude)
    assert out["text"] == "all done" and "status" not in out
    assert _handoff_requests(claude) == []


def test_below_the_threshold_and_budget_the_turn_is_unchanged(claude, monkeypatch):
    monkeypatch.setenv("FAKE_UTIL", "0.5")
    claude.mode("limit")
    out, lines, _ = _run(claude)
    assert out == {"ok": True, "text": "all done", "harness": "claude", "tool_calls": 5}
    assert len(_tool_lines(lines)) == 5 and lines[-1] == "all done"
    assert _handoff_requests(claude) == []
    claude.mode("budget")                                         # default budget is far away
    out, _, _ = _run(claude)
    assert out["text"] == "all done" and "status" not in out


def test_a_limit_event_does_not_end_a_turn_that_finishes_anyway(claude, monkeypatch):
    monkeypatch.setenv("FAKE_UTIL", "0.95")
    out, _, _ = _run(claude)                                      # one tool call, then the answer
    assert out == {"ok": True, "text": "4 footprints.", "harness": "claude", "tool_calls": 1}


def test_threshold_and_budget_settings_have_defaults_and_are_validated(claude):
    a = settings_store.agent()
    assert a["limit_threshold"] == 90 and a["token_budget"] > 0
    settings_store.write({"limit_threshold": 75, "token_budget": 0})
    assert settings_store.agent()["limit_threshold"] == 75
    assert settings_store.agent()["token_budget"] == 0
    for bad in ({"limit_threshold": 0}, {"limit_threshold": 101}, {"limit_threshold": "90"},
                {"limit_threshold": True}, {"token_budget": -1}, {"token_budget": "x"},
                {"token_budget": 1.5}):
        with pytest.raises(ValueError):
            settings_store.write(bad)
    assert settings_store.agent()["limit_threshold"] == 75


def test_the_worker_records_the_pause_on_the_thread(claude, monkeypatch):
    settings_store.write({"harness": "claude"})
    monkeypatch.setenv("FAKE_UTIL", "0.95")
    claude.mode("limit")
    out = netloom._agent_worker(claude.dir, "go", "m1", "main", [], "review")
    assert out["status"] == "paused_limit"
    rows = view_chat.state(claude.dir)["rows"]
    paused = [r for r in rows if r.get("paused") == "limit"]
    assert len(paused) == 1 and "paused at limit" in paused[0]["text"]
    assert not [r for r in rows if "agent stopped" in r["text"] or "stopping;" in r["text"]]


# ---- per-thread model and effort --------------------------------------------

def _all_calls(claude):
    with open(claude.call_path + ".all", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _arg(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


def _turn(claude, channel="main", text="how many?"):
    t = threading.Thread(target=netloom._agent_worker,
                         args=(claude.dir, text, "m-" + channel, channel, [], False))
    t.start()
    return t


def _rows(claude, channel="main"):
    return netloom.read_chat_tail(claude.dir, channel=channel)[0]


def test_the_thread_model_and_effort_reach_the_command_line(claude):
    import chat_threads
    settings_store.write({"harness": "claude", "claude_model": "opus", "effort": "low"})
    chat_threads.write(claude.dir, "main", model="sonnet", effort="high")
    agent_claude._EFFORT.clear()
    _turn(claude).join(timeout=20)
    argv = claude.call()["argv"]
    assert _arg(argv, "--model") == "sonnet" and _arg(argv, "--effort") == "high"


def test_a_thread_without_values_uses_the_global_ones(claude):
    settings_store.write({"harness": "claude", "claude_model": "opus", "effort": "medium"})
    agent_claude._EFFORT.clear()
    _turn(claude).join(timeout=20)
    argv = claude.call()["argv"]
    assert _arg(argv, "--model") == "opus" and _arg(argv, "--effort") == "medium"


def test_no_model_and_no_effort_means_no_arguments(claude):
    settings_store.write({"harness": "claude", "claude_model": ""})
    agent_claude._EFFORT.clear()
    _turn(claude).join(timeout=20)
    argv = claude.call()["argv"]
    assert "--model" not in argv and "--effort" not in argv


def test_effort_is_left_out_when_the_cli_has_no_such_flag(claude, monkeypatch):
    import chat_threads
    monkeypatch.setenv("FAKE_CLAUDE_HELP", "plain")
    agent_claude._EFFORT.clear()
    settings_store.write({"harness": "claude"})
    chat_threads.write(claude.dir, "main", effort="high")
    _turn(claude).join(timeout=20)
    assert "--effort" not in claude.call()["argv"]
    assert _rows(claude)[-1]["text"] == "4 footprints."


def test_agent_rows_carry_the_model_the_cli_reports(claude):
    import chat_threads
    settings_store.write({"harness": "claude"})
    chat_threads.write(claude.dir, "main", model="sonnet")
    _turn(claude).join(timeout=20)
    rows = _rows(claude)
    assert rows and all(r.get("model") == "claude-test" for r in rows if r["role"] == "agent")


def test_agent_rows_fall_back_to_the_requested_model(claude, monkeypatch):
    import chat_threads
    monkeypatch.setenv("FAKE_CLAUDE_INIT_MODEL", "")
    settings_store.write({"harness": "claude"})
    chat_threads.write(claude.dir, "main", model="sonnet")
    netloom.chat_append(claude.dir, "hello", "u1", role="user")
    _turn(claude).join(timeout=20)
    rows = _rows(claude)
    assert all(r["model"] == "sonnet" for r in rows if r["role"] == "agent")
    assert all("model" not in r for r in rows if r["role"] == "user")


def test_two_threads_run_with_their_own_models(claude, monkeypatch):
    import chat_threads
    monkeypatch.setenv("FAKE_CLAUDE_SLEEP", "1.5")
    settings_store.write({"harness": "claude", "claude_model": "opus"})
    chat_threads.write(claude.dir, "main", model="sonnet")
    chat_threads.write(claude.dir, "abcd1234", model="haiku")
    first, second = _turn(claude, "main"), _turn(claude, "abcd1234")
    for _ in range(100):                                      # until both CLIs run
        if os.path.exists(claude.call_path + ".all") and len(_all_calls(claude)) == 2:
            break
        time.sleep(0.1)
    settings_store.write({"claude_model": "changed"})
    chat_threads.write(claude.dir, "abcd1234", model="other")
    first.join(timeout=30)
    second.join(timeout=30)
    models = sorted(_arg(c["argv"], "--model") for c in _all_calls(claude))
    assert models == ["haiku", "sonnet"]


def test_the_native_fallback_uses_the_global_native_model(claude, monkeypatch):
    import chat_threads
    claude.mode("crash")
    seen = []

    class Resp:
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "native says hi"}}]}).encode()

        def close(self):
            pass
    monkeypatch.setattr(agent_core, "_urlopen",
                        lambda req, timeout=None: seen.append(json.loads(req.data)) or Resp())
    settings_store.write({"harness": "claude", "claude_model": "opus", "key": "k",
                          "base_url": "https://api.openai.com/v1", "model": "gpt-native"})
    chat_threads.write(claude.dir, "main", model="sonnet")
    _turn(claude).join(timeout=20)
    assert seen and all(b["model"] == "gpt-native" for b in seen)
    agent_rows = [r for r in _rows(claude) if r["role"] == "agent"]
    assert agent_rows[-1]["text"] == "native says hi"
    assert agent_rows[-1]["model"] == "gpt-native"


def _stop_when(cancel, lines, marker):
    """an emit callback that sets `cancel` once a line starting with `marker` is seen"""
    def emit(line):
        lines.append(line)
        if line.startswith(marker):
            cancel.set()
    return emit


def _stop_run(claude, tmp_path, monkeypatch, mode, marker, grace=0.3):
    log = str(tmp_path / "signals.log")
    monkeypatch.setenv("FAKE_SIGNAL_LOG", log)
    monkeypatch.setattr(agent_claude, "STOP_GRACE", grace)
    claude.mode(mode)
    cancel, lines = threading.Event(), []
    out = agent_claude.run(claude.dir, "go", "main", _stop_when(cancel, lines, marker),
                           cancel=cancel, timeout=20)
    signals = open(log).read().split() if os.path.exists(log) else []
    return out, lines, signals


def test_a_stop_ends_a_silent_cli_with_sigterm_only(claude, tmp_path, monkeypatch):
    import time
    t0 = time.time()
    out, lines, signals = _stop_run(claude, tmp_path, monkeypatch, "stop-idle", "  {")
    assert time.time() - t0 < 10
    assert out == {"ok": False, "stopped": True, "reason": "stopped",
                   "harness": "claude", "tool_calls": 1}
    assert signals == ["TERM"]
    assert lines.count("agent turn stopped") == 1 and lines[-1] == "agent turn stopped"


def test_a_cli_that_ignores_sigterm_is_killed_after_the_grace(claude, tmp_path, monkeypatch):
    out, lines, signals = _stop_run(claude, tmp_path, monkeypatch, "stop-stubborn", "  {")
    assert out["stopped"] is True and signals == ["TERM"]   # it never exits on its own


def test_a_stop_waits_for_the_open_tool_call(claude, tmp_path, monkeypatch):
    out, lines, signals = _stop_run(claude, tmp_path, monkeypatch, "stop-tool", "→ model.list-items {}")
    assert signals == ["result", "TERM"]
    assert out["stopped"] is True and out["tool_calls"] == 2 and not out["ok"]
    assert lines[-3] == "→ model.list-items {}" and lines[-2] == "  ok"
    assert lines[-1] == "agent turn stopped" and lines.count("agent turn stopped") == 1


def test_without_cancel_a_run_is_unchanged(claude):
    out, _lines, _ = _run(claude)
    assert out["ok"] and "stopped" not in out


def test_the_worker_treats_a_stopped_claude_turn_as_a_normal_end(claude, monkeypatch, tmp_path):
    settings_store.write({"harness": "claude"})
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda *a, **k: pytest.fail("the native loop must not run"))
    monkeypatch.setenv("FAKE_SIGNAL_LOG", str(tmp_path / "signals.log"))
    monkeypatch.setattr(agent_claude, "STOP_GRACE", 0.3)
    claude.mode("stop-idle")
    done = threading.Event()
    result = []
    netloom.start_agent_turn(claude.dir, "go", "m1", "main", [], "review",
                             done=lambda r: (result.append(r), done.set()))
    import time
    deadline = time.time() + 20
    while time.time() < deadline and not any(      # the tool call is answered: the turn is idle
            '"pads": 8' in str(r.get("text")) for r in netloom.read_chat_tail(claude.dir)[0]):
        time.sleep(0.05)
    netloom.agent_turn_stop(claude.dir, "main")
    assert done.wait(20)
    assert result[0]["stopped"] is True
    assert not netloom.agent_turn_busy(claude.dir, "main")
    texts = [str(r.get("text") or "") for r in netloom.read_chat_tail(claude.dir)[0]]
    assert texts.count("agent turn stopped") == 1
    assert not any("check the ghosts" in t or "falling back" in t or "agent stopped:" in t
                   for t in texts)


def _run_rows(claude):
    rows = []
    agent_claude.run(claude.dir, "x", "main",
                     lambda line, tool=None, **_kw: rows.append((line, tool)))
    return rows


def test_tool_rows_carry_a_structured_tool_object(claude):
    rows = [t for _l, t in _run_rows(claude) if t]
    call, result = rows[0], rows[1]
    assert call["phase"] == "call" and call["name"] == "model.list-items"
    assert call["arguments"] == {"kind": "pcb"} and call["status"] == "running"
    assert call["id"] and call["started"]
    assert result["phase"] == "result" and result["id"] == call["id"]
    assert result["status"] == "ok" and isinstance(result["duration_ms"], int)


def test_unreadable_slip_rows_carry_an_error_tool_object(claude):
    claude.mode("bad-json")
    slips = [t for l, t in _run_rows(claude) if "unreadable arguments" in l]
    assert len(slips) == 3
    assert all(t and t["status"] == "error" and t["phase"] == "call" for t in slips)


def test_a_pause_at_the_tool_call_cap_says_so_and_not_usage_limit(claude):
    claude.mode("runaway")
    out, lines, _acts = _run(claude)
    assert out["status"] == "paused_limit" and out["paused"] == "calls"
    assert any("paused after %d tool calls" % agent_claude.MAX_TOOL_CALLS in line for line in lines)
    assert not any("usage limit" in line for line in lines)
    import agent_codex
    assert agent_codex.MAX_TOOL_CALLS == 400 and agent_codex.TURN_TIMEOUT == 1200


def test_cost_budget_is_stored_returned_and_validated(claude):
    assert settings_store.agent()["cost_budget"] == 0
    settings_store.write({"provider": "deepseek", "harness": "native", "cost_budget": 2.5,
                          "token_budget": 100000})
    assert settings_store.read()["agent"]["cost_budget"] == 2.5
    state = settings_store.public()
    assert state["cost_budget"] == 2.5 and state["token_budget"] == 100000
    for bad in (-1, "x", True, None, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            settings_store.write({"cost_budget": bad})
    assert settings_store.agent()["cost_budget"] == 2.5


# --- subscription quota readings ---------------------------------------

@pytest.fixture
def quota(claude, monkeypatch):
    agent_claude.QUOTA.clear()
    settings_store.write({"harness": "claude"})
    monkeypatch.delenv("FAKE_UTIL", raising=False)
    yield agent_claude.QUOTA
    agent_claude.QUOTA.clear()


def _rate(monkeypatch, **info):
    monkeypatch.setenv("FAKE_RATE_INFO", json.dumps(info))


def test_quota_of_normalises_fraction_and_percentage():
    a = agent_claude.quota_of({"utilization": 0.63, "resetsAt": 2000000000},
                              "five_hour", now=1000)
    assert a == {"window": "five_hour", "used": 63, "resets_at": 2000000000, "read_at": 1000}
    b = agent_claude.quota_of({"utilization": 21}, "seven_day", now=5)
    assert b["used"] == 21 and b["resets_at"] is None and b["window"] == "seven_day"
    assert agent_claude.quota_of({"status": "allowed"}, "five_hour") is None
    assert agent_claude.quota_of({"utilization": 0.5}, "month") is None


def test_a_rate_limit_event_is_kept_as_the_five_hour_reading(claude, quota, monkeypatch):
    monkeypatch.setenv("FAKE_UTIL", "0.63")
    _rate(monkeypatch, rateLimitType="five_hour", resetsAt=int(time.time()) + 3600)
    _run(claude)
    assert list(quota) == ["five_hour"] and quota["five_hour"]["used"] == 63
    q = view_chat.thread_info(claude.dir, "main")["quota"]
    assert [(r["window"], r["used"]) for r in q] == [("five_hour", 63)]


def test_a_newer_reading_replaces_the_older_one(claude, quota, monkeypatch):
    _rate(monkeypatch, rateLimitType="five_hour", utilization=0.63,
          resetsAt=int(time.time()) + 3600)
    _run(claude)
    _rate(monkeypatch, rateLimitType="five_hour", utilization=0.71,
          resetsAt=int(time.time()) + 3600)
    _run(claude)
    read_at = quota["five_hour"]["read_at"]
    assert quota["five_hour"]["used"] == 71
    q = view_chat.thread_info(claude.dir, "main")["quota"]
    assert q[0]["used"] == 71 and q[0]["read_at"] == read_at


def test_unified_windows_give_both_readings(claude, quota, monkeypatch):
    soon = int(time.time()) + 3600
    _rate(monkeypatch, rateLimitType="five_hour", utilization=0.1, unifiedWindows={
        "five_hour": {"utilization": 0.4, "resetsAt": soon},
        "seven_day": {"utilization": 0.21, "resetsAt": soon + 99}})
    _run(claude)
    assert quota["five_hour"]["used"] == 40 and quota["seven_day"]["used"] == 21
    q = view_chat.thread_info(claude.dir, "main")["quota"]
    assert [r["window"] for r in q] == ["five_hour", "seven_day"]


def test_an_event_without_utilization_stores_nothing(claude, quota, monkeypatch):
    _rate(monkeypatch, rateLimitType="five_hour")
    out, _l, _a = _run(claude)
    assert out["ok"] and quota == {}
    assert "quota" not in view_chat.thread_info(claude.dir, "main")


def test_an_expired_reading_is_left_out(claude, quota, monkeypatch):
    _rate(monkeypatch, rateLimitType="five_hour", utilization=0.9,
          resetsAt=int(time.time()) - 10)
    _run(claude)
    assert quota["five_hour"]["used"] == 90
    assert "quota" not in view_chat.thread_info(claude.dir, "main")


def test_other_harnesses_have_no_quota(claude, quota, monkeypatch):
    _rate(monkeypatch, rateLimitType="five_hour", utilization=0.5,
          resetsAt=int(time.time()) + 3600)
    _run(claude)
    for harness in ("native", "deepagents"):
        settings_store.write({"harness": harness})
        assert "quota" not in view_chat.thread_info(claude.dir, "main")

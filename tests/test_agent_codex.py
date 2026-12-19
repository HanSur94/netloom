"""Codex CLI harness (agent_codex.py): CLI lookup, login state, the
token-free probe, and one chat turn through `codex exec` (command line, event
mapping, failure classes). A fake `codex` executable stands in for the real
one - no login, no usage."""

import json
import os
import shutil
import stat
import sys
import threading
import time
import tomllib

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_claude  # noqa: E402
import agent_codex  # noqa: E402
import agent_core  # noqa: E402
import agent_plan  # noqa: E402
import netloom  # noqa: E402

SECRETS = ("someone@example.com", "acct-1234-secret", "sk-secret-token")

FAKE = r'''#!%(python)s
import json, os, sys, time
log = os.environ.get("FAKE_CODEX_LOG")
if log:
    with open(log, "a") as fh:
        fh.write(" ".join(sys.argv[1:]) + "\n")
if "--version" in sys.argv:
    print("codex-cli 9.9.9")
    sys.exit(0)
if sys.argv[1:3] == ["login", "status"]:
    state = os.environ.get("FAKE_CODEX_LOGIN", "in")
    if state == "old":                     # a CLI without `login status`
        sys.stderr.write("error: unrecognized subcommand\n")
        sys.exit(2)
    if state == "hang":
        import time
        time.sleep(30)
    if state == "out":
        sys.stderr.write("Not logged in\n")
        sys.exit(1)
    sys.stderr.write("Logged in using ChatGPT as someone@example.com "
                     "(account acct-1234-secret, token sk-secret-token)\n")
    sys.exit(0)
if sys.argv[1:2] == ["app-server"]:
    am = os.environ.get("FAKE_CODEX_APPSERVER", "ok")
    if am == "crash" or os.environ.get("FAKE_CODEX_APP") == "fail":
        sys.stderr.write("app-server failed\n")
        sys.exit(1)
    if am == "garbage":
        print("this is not json", flush=True)
        sys.stdin.read()
        sys.exit(0)
    if am == "hang" or os.environ.get("FAKE_CODEX_APP") == "hang":
        time.sleep(30)
    if os.environ.get("FAKE_CODEX_APP") == "garbage":
        print("this is not json", flush=True)
        print(json.dumps(["not", "an", "object"]), flush=True)
        sys.exit(0)
    applog = os.environ.get("FAKE_CODEX_APP_LOG")
    def note(what):
        if applog:
            with open(applog, "a") as fh:
                fh.write(what + "\n")
    for raw in sys.stdin:
        msg = json.loads(raw)
        note(msg.get("method", "?"))
        if msg.get("method") == "initialize":
            print(json.dumps({"id": msg["id"], "result": {"userAgent": "fake"}}), flush=True)
        elif msg.get("method") == "model/list":
            with open(os.environ["FAKE_CODEX_MODELS"]) as fh:
                print(json.dumps({"id": msg["id"], "result": json.load(fh)}), flush=True)
        elif msg.get("method") == "account/rateLimits/read":
            if os.environ.get("FAKE_CODEX_APP") == "shape":
                print(json.dumps({"id": msg["id"], "result": ["nope"]}), flush=True)
                continue
            with open(os.environ["FAKE_CODEX_RATES"]) as fh:
                print(json.dumps({"id": msg["id"], "result": json.load(fh)}), flush=True)
    note("close")                          # stdin reached EOF: the client closed the session
    sys.exit(0)
if sys.argv[1:2] != ["exec"]:
    sys.exit(3)                           # anything but a turn: spends tokens
prompt = sys.stdin.read()
with open(os.environ["FAKE_CODEX_CALL"], "w") as fh:
    json.dump({"argv": sys.argv[1:], "prompt": prompt, "cwd": os.getcwd(),
               "env": {k: v for k, v in os.environ.items()
                       if k.startswith(("CODEX", "FAKE_CODEX_MODE")) or k in ("HOME", "SECRET_TOKEN")}}, fh)
mode = os.environ.get("FAKE_CODEX_MODE", "ok")
if "Write handoff notes" in prompt:       # the read-only wrap-up run of a paused turn
    print(json.dumps({"type": "item.completed", "item": {
        "id": "h", "type": "agent_message", "text": "HANDOFF NOTES: next is VCC"}}), flush=True)
    print(json.dumps({"type": "turn.completed", "usage": {}}), flush=True)
    sys.exit(0)
def say(event):
    print(json.dumps(event), flush=True)
def tool(i, name="model_list-items", args=None, server="netloom"):
    return {"id": "t" + str(i), "type": "mcp_tool_call", "server": server, "tool": name,
            "arguments": {"kind": "pcb"} if args is None else args, "status": "in_progress"}
def finish(text="4 footprints."):
    say({"type": "item.completed", "item": {"id": "m", "type": "agent_message", "text": text}})
    say({"type": "turn.completed", "usage": {}})
if mode == "crash":
    sys.stderr.write("Not signed in - please run codex login\n")
    sys.exit(1)
if mode == "usage":
    sys.stderr.write("error: unexpected argument '--ephemeral' found\n")
    sys.exit(2)
# the real event carries the thread id only, never the model (codex-rs exec_events.rs);
# "model-in-event" sends one anyway, to show the harness does not read it
say({"type": "thread.started", "thread_id": "th", "model": "from-the-event"} if mode == "model-in-event"
    else {"type": "thread.started", "thread_id": "th"})
say({"type": "turn.started"})
if mode == "error-first":
    say({"type": "error", "message": "quota exceeded"})
    sys.exit(1)
print("not json at all", flush=True)
say({"type": "something.new", "x": 1})
if mode.startswith("foreign-"):
    if "-after" in mode:
        say({"type": "item.started", "item": tool(0)})
        say({"type": "item.completed", "item": dict(tool(0), status="completed")})
    kind = mode.split("-")[1]
    item = {"shell": {"id": "x", "type": "command_execution", "command": "ls", "status": "in_progress"},
            "file": {"id": "x", "type": "file_change", "changes": [{"path": "a", "kind": "add"}]},
            "web": {"id": "x", "type": "web_search", "query": "kicad"},
            "mcp": tool(9, server="other")}[kind]
    say({"type": "item.started", "item": item})
    finish("done anyway")
    time.sleep(30)
if mode == "hang-child":
    import subprocess
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(os.environ["FAKE_CODEX_PID"], "w") as fh:
        fh.write(str(child.pid))
if mode == "mcp":
    # act like the real CLI: start the MCP server named by the -c overrides, make
    # the one call the test chose (FAKE_CODEX_TOOL = name + arguments as JSON) and
    # report the server's real answer
    import subprocess, tomllib
    spec = {}
    for i, a in enumerate(sys.argv[:-1]):
        if a == "-c" and sys.argv[i + 1].startswith("mcp_servers.netloom."):
            key, _, value = sys.argv[i + 1].partition("=")
            spec[key.rsplit(".", 1)[1]] = tomllib.loads("v=" + value)["v"]
    call = json.loads(os.environ["FAKE_CODEX_TOOL"])
    server = subprocess.Popen([spec["command"]] + spec["args"], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                              env=dict(os.environ, **spec.get("env", {})))
    def rpc(method, params=None, rid=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if rid is not None:
            msg["id"] = rid
        server.stdin.write(json.dumps(msg) + "\n")
        server.stdin.flush()
        while rid is not None:
            reply = json.loads(server.stdout.readline())
            if reply.get("id") == rid:
                return reply
    try:
        rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": "fake-codex", "version": "0"}}, 1)
        rpc("notifications/initialized")
        item = {"id": "c1", "type": "mcp_tool_call", "server": "netloom",
                "tool": call["name"], "arguments": call["arguments"], "status": "in_progress"}
        say({"type": "item.started", "item": item})
        reply = rpc("tools/call", {"name": call["name"], "arguments": call["arguments"]}, 2)
        say({"type": "item.completed", "item": dict(item, status="completed",
             result=reply.get("result"))})
    finally:
        server.kill()
    finish()
    sys.exit(0)
say({"type": "item.started", "item": tool(1)})
if mode == "block":
    while not os.path.exists(os.environ["FAKE_CODEX_GO"]):
        time.sleep(0.05)
say({"type": "item.completed", "item": dict(tool(1), status="completed", result={
    "content": [{"type": "text", "text": "{\"ok\": true,\n \"counts\": {\"pads\": 8}}"}]})})
if mode == "long-result":
    say({"type": "item.started", "item": tool(2)})
    say({"type": "item.completed", "item": dict(tool(2), result={
        "content": [{"type": "text", "text": "x" * 300}]})})
if mode in ("bad-json", "bad-json-forever", "bad-json-then-good"):
    for i in range(3 if mode != "bad-json-forever" else 20):
        bad = "{\"at\": [100.33, solid]}"
        say({"type": "item.started", "item": tool(10 + i, "design_place-symbol", bad)})
        say({"type": "item.completed", "item": dict(tool(10 + i, "design_place-symbol", bad),
             status="failed", error={"message": "InputValidationError: not JSON"})})
    if mode == "bad-json-forever":
        time.sleep(30)
    if mode == "bad-json-then-good":
        say({"type": "item.started", "item": tool(30)})
        say({"type": "item.completed", "item": dict(tool(30), status="completed")})
if mode in ("hang", "hang-child"):
    time.sleep(30)
if mode == "error-after-tool":
    say({"type": "turn.failed", "error": {"message": "overloaded"}})
    sys.exit(1)
if mode == "runaway":
    for i in range(460):
        say({"type": "item.started", "item": tool(100 + i, "run_kicad_drc", {})})
    time.sleep(30)
if mode == "runaway-done":                 # every call gets its result, as far as the pause lets it
    for i in range(450):
        say({"type": "item.started", "item": tool(100 + i, "run_kicad_drc", {})})
        say({"type": "item.completed", "item": dict(tool(100 + i, "run_kicad_drc", {}),
                                                    status="completed")})
    time.sleep(30)
if mode == "quick":                        # several tool calls, one result right after the other
    for i in range(5):
        say({"type": "item.started", "item": tool(50 + i)})
        say({"type": "item.completed", "item": dict(tool(50 + i), status="completed")})
finish()
'''


@pytest.fixture
def fake_codex(tmp_path, monkeypatch):
    """A fake codex; calls() lists one line per invocation."""
    exe = tmp_path / "bin" / "codex"
    exe.parent.mkdir()
    exe.write_text(FAKE % {"python": sys.executable})
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("NETLOOM_CODEX_CLI", str(exe))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.delenv("FAKE_CODEX_LOGIN", raising=False)
    agent_codex._LOGIN.update(at=0.0, exe=None, value=None)
    agent_codex._STALLED.clear()

    def calls():
        return log.read_text().splitlines() if log.exists() else []
    return exe, calls


def test_limits():
    """Codex pauses at the same 400 calls as the Claude harness; its turn is not longer."""
    assert agent_codex.MAX_TOOL_CALLS == 400 == agent_claude.MAX_TOOL_CALLS
    assert agent_codex.TURN_TIMEOUT == 1200 <= agent_claude.TURN_TIMEOUT
    assert agent_codex.MAX_BAD_CALLS == agent_claude.MAX_BAD_CALLS


def test_cli_explicit_path(fake_codex):
    exe, _ = fake_codex
    assert agent_codex.cli() == str(exe)
    assert agent_codex.available()


def test_cli_explicit_non_file_has_no_path_fallback(fake_codex, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(fake_codex[0].parent))     # codex IS on PATH
    monkeypatch.setenv("NETLOOM_CODEX_CLI", str(tmp_path / "missing"))
    assert agent_codex.cli() is None
    assert not agent_codex.available()


def test_cli_found_on_path(fake_codex, monkeypatch):
    exe, _ = fake_codex
    monkeypatch.delenv("NETLOOM_CODEX_CLI")
    monkeypatch.setenv("PATH", str(exe.parent))
    assert agent_codex.cli() == str(exe)


def test_cli_nothing_found(monkeypatch, tmp_path):
    monkeypatch.delenv("NETLOOM_CODEX_CLI", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert agent_codex.cli() is None
    assert not agent_codex.available()


@pytest.mark.parametrize("state,expected", [("in", True), ("out", False),
                                            ("old", None), ("hang", None)])
def test_login_state(fake_codex, monkeypatch, state, expected):
    monkeypatch.setenv("FAKE_CODEX_LOGIN", state)
    monkeypatch.setattr(agent_codex, "LOGIN_TIMEOUT", 1)
    assert agent_codex.login(fresh=True)["logged_in"] is expected


def test_login_missing_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_CODEX_CLI", str(tmp_path / "missing"))
    assert agent_codex.login()["logged_in"] is None


def test_login_reports_method_but_no_identity(fake_codex):
    value = agent_codex.login(fresh=True)
    assert value["method"] == "chatgpt"
    flat = repr(value)
    for secret in SECRETS:
        assert secret not in flat


def test_login_is_cached(fake_codex, tmp_path, monkeypatch):
    _, calls = fake_codex
    agent_codex.login()
    agent_codex.login()
    assert len(calls()) == 1
    agent_codex.login(fresh=True)
    assert len(calls()) == 2
    other = tmp_path / "bin" / "codex2"                      # a changed CLI path
    other.write_bytes(fake_codex[0].read_bytes())
    other.chmod(other.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("NETLOOM_CODEX_CLI", str(other))
    agent_codex.login()
    assert len(calls()) == 3


def test_probe_spends_no_tokens(fake_codex):
    _, calls = fake_codex
    result = agent_codex.probe()
    assert result["ok"] is True
    assert "9.9.9" in result["reply"]
    assert not any(line.startswith("exec") for line in calls())


def test_probe_without_cli(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_CODEX_CLI", str(tmp_path / "missing"))
    result = agent_codex.probe()
    assert result["ok"] is False
    assert "not found" in result["error"]
    assert "NETLOOM_CODEX_CLI" in result["error"]


def test_probe_not_signed_in(fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "out")
    result = agent_codex.probe()
    assert result["ok"] is False
    assert "codex login" in result["error"]


def test_codex_tree_untouched(fake_codex, tmp_path, monkeypatch):
    home = tmp_path / "home"
    tree = home / ".codex"
    tree.mkdir(parents=True)
    (tree / "config.toml").write_text('model = "x"\n')
    (tree / "auth.json").write_text('{"token": "sk-secret-token"}')
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(tree))

    def snapshot():
        return {str(p.relative_to(home)): p.read_bytes()
                for p in sorted(home.rglob("*")) if p.is_file()}
    before = snapshot()
    agent_codex.login(fresh=True)
    agent_codex.probe()
    assert snapshot() == before


# --- one chat turn through `codex exec` ------------------------------------

@pytest.fixture
def turn(fake_codex, monkeypatch, tmp_path):
    """A project, the fake CLI in turn mode and an isolated settings file."""
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: None)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings" / "settings.json"))
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):   # no native loop unless a test says so
        monkeypatch.delenv(key, raising=False)
    proj = tmp_path / "proj"
    proj.mkdir()
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    call = tmp_path / "call.json"
    monkeypatch.setenv("FAKE_CODEX_CALL", str(call))
    monkeypatch.setenv("FAKE_CODEX_MODE", "ok")
    monkeypatch.setenv("FAKE_CODEX_PID", str(tmp_path / "child.pid"))
    monkeypatch.setenv("FAKE_CODEX_GO", str(tmp_path / "go"))
    return type("T", (), {
        "dir": str(proj), "tmp": tmp_path,
        "call": staticmethod(lambda: json.loads(call.read_text())),
        "mode": staticmethod(lambda m: monkeypatch.setenv("FAKE_CODEX_MODE", m))})


def _run(turn, text="how many footprints?", **kw):
    lines, acts = [], []
    out = agent_codex.run_turn(turn.dir, text, "main", lines.append,
                               on_activity=acts.append, **kw)
    return out, lines, acts


def _override(argv, key):
    """The parsed TOML of the one `-c key=value` override."""
    hits = [argv[i + 1] for i, a in enumerate(argv[:-1])
            if a in ("-c", "--config") and argv[i + 1].startswith(key + "=")]
    assert len(hits) == 1, (key, hits)
    return tomllib.loads(hits[0])


def _server(argv):
    spec = {}
    for field in ("command", "args", "env"):
        spec[field] = _override(argv, "mcp_servers.netloom." + field)["mcp_servers"]["netloom"][field]
    return spec["command"], spec["args"], spec["env"]


def test_a_turn_is_replayed_into_transcript_and_activity(turn):
    out, lines, acts = _run(turn, items=["u1"], model="codex-test")
    assert out == {"ok": True, "text": "4 footprints.", "harness": "codex", "tool_calls": 1}
    assert lines[0] == "agent (codex, codex-test)"
    assert lines[1] == '→ model.list-items {"kind": "pcb"}'          # the real tool name
    assert lines[2] == '  {"ok": true,  "counts": {"pads": 8}}'      # one line, newline -> space
    assert lines[-1] == "4 footprints." and lines.count("4 footprints.") == 1
    assert len(lines) == 4                    # junk and unknown events change nothing
    assert acts == [agent_core.activity_of("model.list-items", {"kind": "pcb"})]
    assert "Selected item ids: u1" in turn.call()["prompt"]
    assert os.path.realpath(turn.call()["cwd"]) == os.path.realpath(turn.dir)


def test_first_line_without_a_known_model(turn):
    _, lines, _ = _run(turn)
    assert lines[0] == "agent (codex, default model)"
    assert "-m" not in turn.call()["argv"] and "--model" not in turn.call()["argv"]


def test_the_model_comes_from_the_command_line_not_the_event_stream(turn):
    """`thread.started` names no model (#471): the header shows the model passed with -m."""
    turn.mode("model-in-event")
    _, lines, _ = _run(turn)
    assert lines[0] == "agent (codex, default model)"
    _, lines, _ = _run(turn, model="gpt-5-codex")
    assert lines[0] == "agent (codex, gpt-5-codex)"
    argv = turn.call()["argv"]
    assert argv[argv.index("-m") + 1] == "gpt-5-codex"


def test_auto_apply_argument_is_tolerated(turn):
    out, _, _ = _run(turn, auto_apply_small=True)
    assert out["ok"]


def test_no_cli_is_a_plain_error(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_CODEX_CLI", str(tmp_path / "missing"))
    with pytest.raises(agent_codex.CodexError) as exc:
        agent_codex.run_turn(str(tmp_path), "hi", "main", lambda line: None)
    assert not isinstance(exc.value, agent_codex.CodexPartialError)
    assert "not found" in str(exc.value) and "NETLOOM_CODEX_CLI" in str(exc.value)
    assert issubclass(agent_codex.CodexPartialError, agent_codex.CodexError)


def test_the_mcp_server_is_a_per_run_override_with_a_minimal_env(turn, monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", "/some/roots")
    monkeypatch.setenv("SECRET_TOKEN", "do-not-forward")
    _run(turn)
    argv = turn.call()["argv"]
    command, args, env = _server(argv)
    assert command == sys.executable
    assert args == [os.path.join(ROOT, "scripts", "netloom", "mcp_server.py"),
                    "--project", turn.dir, "--no-apply"]         # review: no apply flag
    assert env["NETLOOM_ROOTS"].split(":") == ["/some/roots", os.path.realpath(turn.dir)]
    assert env["PATH"] == os.environ["PATH"]
    assert set(env) == {k for k in os.environ if k.startswith("NETLOOM_")} | {"PATH"}
    assert "do-not-forward" not in " ".join(argv) and "SECRET_TOKEN" not in " ".join(argv)
    assert not any(a.startswith("mcp_servers.") and not a.startswith("mcp_servers.netloom.")
                   for a in argv)


def test_the_command_line_confines_codex(turn):
    _run(turn)
    argv = turn.call()["argv"]
    assert argv[0] == "exec" and "--json" in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert argv[argv.index("-C") + 1] == turn.dir
    assert "--ephemeral" in argv                                     # no session on disk
    assert "--ignore-user-config" in argv                            # no MCP servers from config.toml
    assert _override(argv, "features.shell_tool") == {"features": {"shell_tool": False}}
    assert _override(argv, "features.apply_patch_freeform") == {"features": {"apply_patch_freeform": False}}
    assert _override(argv, "web_search") == {"web_search": "disabled"}
    assert _override(argv, "approval_policy") == {"approval_policy": "never"}
    joined = " ".join(argv)
    assert "danger" not in joined and "full-auto" not in joined and "bypass" not in joined


def test_the_prompt_carries_everything_the_model_needs(turn):
    netloom.chat_append(turn.dir, "what is R1?", "m0", role="user")
    netloom.chat_append(turn.dir, "R1 is 1k.", "m0", role="agent")
    netloom.chat_append(turn.dir, "and C1?", "m1", role="user")
    _run(turn, text="and C1?", items=["a", "b"])
    prompt = turn.call()["prompt"] + " ".join(turn.call()["argv"])
    assert agent_core.system_prompt(turn.dir, "review") in prompt
    assert "netloom" in prompt and "dots written as underscores" in prompt
    assert "Every edit is staged" in prompt and "cannot apply or dismiss a ghost" in prompt
    assert "User: what is R1?" in prompt and "You: R1 is 1k." in prompt
    assert "and C1?" in prompt and "Selected item ids: a, b" in prompt


def test_activity_arrives_while_the_turn_still_runs(turn):
    turn.mode("block")
    seen = threading.Event()
    result = {}

    def worker():
        result["out"] = agent_codex.run_turn(turn.dir, "x", "main", lambda line: None,
                                             on_activity=lambda act: seen.set())
    thread = threading.Thread(target=worker)
    thread.start()
    assert seen.wait(10), "no activity while the fake is blocked"
    assert thread.is_alive()
    (turn.tmp / "go").write_text("")
    thread.join(10)
    assert result["out"]["ok"]


def test_a_broken_activity_callback_does_not_break_the_turn(turn):
    def boom(act):
        raise RuntimeError("ui gone")
    out = agent_codex.run_turn(turn.dir, "x", "main", lambda line: None, on_activity=boom)
    assert out["ok"] and out["tool_calls"] == 1


def test_results_are_cut_at_160_characters(turn):
    turn.mode("long-result")
    _, lines, _ = _run(turn)
    assert "  " + "x" * 160 in lines


@pytest.mark.parametrize("mode", ["crash", "usage", "error-first"])
def test_failures_before_any_tool_call_are_plain_errors(turn, mode):
    turn.mode(mode)
    with pytest.raises(agent_codex.CodexError) as exc:
        _run(turn)
    assert not isinstance(exc.value, agent_codex.CodexPartialError)
    words = {"crash": "please run codex login", "usage": "unexpected argument",
             "error-first": "quota exceeded"}[mode]
    assert words in str(exc.value) and str(exc.value).startswith("codex failed: ")


def test_failure_after_a_tool_call_is_partial(turn):
    turn.mode("error-after-tool")
    with pytest.raises(agent_codex.CodexPartialError) as exc:
        _run(turn)
    assert str(exc.value) == "codex failed after 1 tool call(s): overloaded"


def test_runaway_is_paused_with_its_open_calls_listed(turn):
    turn.mode("runaway")                      # no call ever gets a result
    out, lines, _ = _run(turn)
    assert out["status"] == "paused_limit" and out["paused"] == "calls"
    assert out["tool_calls"] == agent_codex.MAX_TOOL_CALLS + 20
    assert len(out["paused_calls"]) == out["tool_calls"] - 1      # all but the answered first one
    assert out["paused_calls"][0] == {"name": "run.kicad_drc", "arguments": {}}
    assert agent_plan.load_notes(turn.dir).endswith("HANDOFF NOTES: next is VCC\n")


def test_the_cap_waits_for_the_open_call_then_pauses_with_a_handoff(turn):
    turn.mode("runaway-done")
    out, lines, _ = _run(turn)
    assert out["status"] == "paused_limit" and out["paused"] == "calls"
    assert out["tool_calls"] == agent_codex.MAX_TOOL_CALLS and out["paused_calls"] == []
    assert out["handoff"] == "HANDOFF NOTES: next is VCC"
    notes = agent_plan.load_notes(turn.dir)
    assert "## Handoff (paused after 400 tool calls)\n\nHANDOFF NOTES: next is VCC" in notes
    assert sum(l.startswith("→ run.kicad_drc") for l in lines) == agent_codex.MAX_TOOL_CALLS - 1


def test_timeout_stops_the_turn_and_its_process_group(turn):
    turn.mode("hang-child")
    with pytest.raises(agent_codex.CodexPartialError) as exc:
        _run(turn, timeout=2)
    assert "no answer within 2 s" in str(exc.value)
    pid = int((turn.tmp / "child.pid").read_text())
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the fake's child is still alive")


def test_unreadable_tool_arguments_are_one_short_line_and_not_a_tool_call(turn):
    turn.mode("bad-json")
    out, lines, acts = _run(turn)
    assert out["ok"] and out["tool_calls"] == 1
    slips = [line for line in lines if "unreadable arguments" in line]
    assert len(slips) == 3 and "design.place-symbol" in slips[0]
    assert len(acts) == 1
    assert not any("InputValidationError" in line or "solid" in line for line in lines)


def test_unreadable_slips_followed_by_a_good_call_finish(turn):
    turn.mode("bad-json-then-good")
    out, _, _ = _run(turn)
    assert out["ok"] and out["tool_calls"] == 2


def test_a_model_stuck_on_unreadable_arguments_is_stopped(turn):
    turn.mode("bad-json-forever")
    with pytest.raises(agent_codex.CodexPartialError) as exc:
        _run(turn)
    assert ("the model sent unreadable tool arguments %d times in a row - ask again, "
            "or pick another model in the settings" % agent_codex.MAX_BAD_CALLS) in str(exc.value)


@pytest.mark.parametrize("kind", ["shell", "file", "web", "mcp"])
def test_any_tool_outside_the_eda_tools_stops_the_turn(turn, kind):
    turn.mode("foreign-" + kind)
    started = time.time()
    with pytest.raises(agent_codex.CodexError) as exc:
        _run(turn)
    assert "outside the EDA tools" in str(exc.value)
    assert not isinstance(exc.value, agent_codex.CodexPartialError)
    assert time.time() - started < 10                               # killed, not awaited
    turn.mode("foreign-%s-after" % kind)
    with pytest.raises(agent_codex.CodexPartialError) as exc:
        _run(turn)
    assert "after 1 tool call(s)" in str(exc.value) and "outside the EDA tools" in str(exc.value)


def test_a_turn_leaves_the_codex_tree_and_the_project_alone(turn, monkeypatch):
    home = turn.tmp / "home"
    tree = home / ".codex"
    tree.mkdir(parents=True)
    (tree / "config.toml").write_text('model = "x"\n')
    (tree / "auth.json").write_text('{"token": "sk-secret-token"}')
    monkeypatch.setenv("HOME", str(home))

    def snapshot(root):
        return {str(p.relative_to(root)): p.read_bytes()
                for p in sorted(root.rglob("*")) if p.is_file()}
    codex_before, proj_before = snapshot(home), snapshot(turn.tmp / "proj")
    _run(turn)
    assert snapshot(home) == codex_before
    assert snapshot(turn.tmp / "proj") == proj_before


def test_the_server_from_the_recorded_command_line_only_stages(turn, tmp_path):
    pytest.importorskip("fastmcp")
    import mcp_server
    _run(turn)
    _, args, _ = _server(turn.call()["argv"])
    assert "--no-apply" in args and "--auto-apply-small" not in args
    proj = str(tmp_path / "codex-mcp")
    os.makedirs(proj)
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb"), proj)
    staged = json.loads(mcp_server._call(proj, "model.pcb.add-track",
                                         {"points": [[120, 140], [124, 140]]},
                                         no_apply="--no-apply" in args))
    assert staged["ok"] and staged["applied"] is False
    for action in ("apply", "dismiss"):
        out = json.loads(mcp_server._call(proj, "agent.ghosts", {"action": action, "id": "*"},
                                          no_apply=True))
        assert out["ok"] is False
    listed = json.loads(mcp_server._call(proj, "agent.ghosts", {"action": "list"}, no_apply=True))
    assert listed["count"] == 1


# ---- registration: settings, API, probe and the chat worker ----------------

def _worker(project_dir, text="check R1", auto=False):
    t = threading.Thread(target=netloom._agent_worker,
                         args=(project_dir, text, "m1", "main", [], auto))
    t.start()
    t.join(timeout=20)
    assert not t.is_alive()
    rows, _skipped = netloom.read_chat_tail(project_dir)
    return [str(r.get("text") or "") for r in rows]


def test_readiness_follows_the_cli_and_its_login(turn, monkeypatch):
    import settings_store
    import view_api_v1
    import view_chat
    settings_store.write({"provider": "codex"})
    agent_codex._LOGIN.update(at=0.0, value=None)
    assert settings_store.public()["agent_ready"] is True
    assert view_chat.agent_available() == (True, "codex")
    shown = view_api_v1.get_settings()
    assert shown["harnesses"]["codex"] is True
    assert set(shown["codex_login"]) == {"logged_in", "method"}
    assert agent_core.probe()["ok"] is True
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "out")
    agent_codex._LOGIN.update(at=0.0, value=None)
    assert settings_store.public()["agent_ready"] is False
    assert view_chat.agent_available()[0] is False
    probe = agent_core.probe()
    assert probe["ok"] is False and "codex login" in probe["error"]
    monkeypatch.setenv("NETLOOM_CODEX_CLI", os.path.join(turn.dir, "nope"))
    assert settings_store.public()["agent_ready"] is False
    assert view_api_v1.get_settings()["harnesses"]["codex"] is False
    assert "NETLOOM_CODEX_CLI" in agent_core.probe()["error"]


def test_the_chat_worker_runs_the_codex_harness(turn, monkeypatch):
    import settings_store
    import view_chat
    settings_store.write({"harness": "codex"})
    agent_codex._LOGIN.update(at=0.0, value=None)
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda *a, **k: pytest.fail("the native loop must not run"))
    out = view_chat.send(turn.dir, {"text": "check R1", "mode": "agent",
                                    "auto_apply_small": True})     # no key, no 503
    assert out["ok"]
    for t in threading.enumerate():
        if t.name == "netloom-agent":
            t.join(timeout=20)
    rows, _skipped = netloom.read_chat_tail(turn.dir)
    texts = [str(r.get("text") or "") for r in rows]
    assert any(t.startswith("agent (codex, ") for t in texts)
    assert any(t.startswith("→ ") for t in texts)
    _command, args, _env = _server(turn.call()["argv"])
    assert "--auto-apply-small" not in args and "--apply-mode" not in args
    assert "--no-apply" in args


def test_the_chat_worker_stops_instead_of_guessing(turn, monkeypatch):
    import settings_store
    settings_store.write({"harness": "codex"})
    native = []
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda *a, **k: native.append(1) or {"ok": True, "text": "native"})
    turn.mode("error-after-tool")                      # ran a tool: never re-run natively
    texts = _worker(turn.dir)
    assert any("check the ghosts before retrying" in t for t in texts) and not native
    turn.mode("crash")                                 # ran nothing, but there is no key
    texts = _worker(turn.dir)
    assert any("nothing was changed" in t for t in texts) and not native
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    texts = _worker(turn.dir)                          # with a key the native loop answers
    assert any("falling back to the native loop" in t for t in texts) and native == [1]
    monkeypatch.setenv("NETLOOM_CODEX_CLI", os.path.join(turn.dir, "nope"))
    texts = _worker(turn.dir)
    assert any("Codex is not installed" in t for t in texts) and native == [1, 1]


def test_an_ask_turn_starts_a_read_only_server(turn):
    _run(turn, ask=True)
    _command, args, _env = _server(turn.call()["argv"])
    assert "--read-only" in args and "--no-apply" in args


def _rows(turn):
    rows = []
    agent_codex.run_turn(turn.dir, "x", "main",
                         lambda line, tool=None, **_kw: rows.append((line, tool)))
    return rows


def test_tool_rows_carry_a_structured_tool_object(turn):
    rows = [t for _l, t in _rows(turn) if t]
    call, result = rows[0], rows[1]
    assert call["phase"] == "call" and call["name"] == "model.list-items"
    assert call["arguments"] == {"kind": "pcb"} and call["status"] == "running"
    assert call["id"] and call["started"]
    assert result["phase"] == "result" and result["id"] == call["id"]
    assert result["status"] == "ok" and isinstance(result["duration_ms"], int)


def test_unreadable_slip_rows_carry_an_error_tool_object(turn):
    turn.mode("bad-json")
    slips = [t for l, t in _rows(turn) if "unreadable arguments" in l]
    assert len(slips) == 3
    assert all(t and t["status"] == "error" and t["phase"] == "call" for t in slips)


def test_the_suite_never_runs_the_real_claude_cli(monkeypatch):
    # `claude auth status` rewrites ~/.claude.json; the conftest keeps the real CLI out of every test.
    import view_api_v1
    assert agent_claude.cli() is None
    assert view_api_v1.get_settings()["claude_login"]["logged_in"] is None


# --- the apply mode reaches the MCP server (#471) --------------------------

def _args_of_turn(turn, **kw):
    _run(turn, **kw)
    return _server(turn.call()["argv"])[1]


def test_apply_mode_small_starts_the_server_with_auto_apply_small(turn):
    assert "--auto-apply-small" in _args_of_turn(turn, apply_mode="small")
    assert "--auto-apply-small" in _args_of_turn(turn, auto_apply_small=True)


def test_apply_mode_all_and_review_flags(turn):
    args = _args_of_turn(turn, apply_mode="all")
    assert args[args.index("--apply-mode") + 1] == "all"
    args = _args_of_turn(turn, apply_mode="review")
    assert "--apply-mode" not in args and "--auto-apply-small" not in args


@pytest.mark.parametrize("mode", ["review", "small", "all"])
def test_an_ask_turn_is_read_only_whatever_the_apply_mode(turn, mode):
    args = _args_of_turn(turn, ask=True, apply_mode=mode)
    assert "--read-only" in args
    assert "--apply-mode" not in args and "--auto-apply-small" not in args
    assert agent_claude._CLAUDE_MODE_TEXT["review"] in turn.call()["prompt"]


@pytest.mark.parametrize("mode", ["review", "small", "all"])
def test_the_prompt_states_the_apply_mode_and_the_sandbox_stays_read_only(turn, mode):
    _run(turn, apply_mode=mode)
    assert agent_claude._CLAUDE_MODE_TEXT[mode] in turn.call()["prompt"]
    argv = turn.call()["argv"]
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert "--ephemeral" in argv and "--ignore-user-config" in argv


def test_the_chat_worker_hands_the_apply_mode_to_codex():
    import inspect
    src = inspect.getsource(netloom)
    start = src.index("agent_codex.run(project_dir")
    assert "apply_mode=apply_mode" in src[start:start + 900]


def _mcp_edit(turn, monkeypatch, apply_mode):
    pytest.importorskip("fastmcp")
    turn.mode("mcp")
    sch = os.path.join(turn.dir, "rc_led.kicad_sch")
    model = netloom.model_edit_model("sch", sch)
    c1 = next(s["uuid"] for s in model.items()["symbols"] if s["reference"] == "C1")
    monkeypatch.setenv("FAKE_CODEX_TOOL", json.dumps({
        "name": "model.sch.move-items",
        "arguments": {"ids": [c1], "dx": 1, "dy": 0}}))
    before = open(sch, "rb").read()
    out, lines, _ = _run(turn, apply_mode=apply_mode)
    assert out["ok"] and out["tool_calls"] == 1
    return sch, before, lines


def test_codex_applies_an_edit_in_apply_mode_all(turn, monkeypatch):
    sch, before, lines = _mcp_edit(turn, monkeypatch, "all")
    assert open(sch, "rb").read() != before
    assert agent_core.ev.read_ghosts(turn.dir) == []


def test_codex_only_stages_an_edit_in_apply_mode_review(turn, monkeypatch):
    sch, before, _ = _mcp_edit(turn, monkeypatch, "review")
    assert open(sch, "rb").read() == before
    assert len(agent_core.ev.read_ghosts(turn.dir)) == 1


# --- model list, per-thread model and effort (#471) -------------------------

MODEL_FIXTURE = os.path.join(ROOT, "tests", "fixtures", "codex", "model_list.json")


@pytest.fixture
def models_cli(turn, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_MODELS", MODEL_FIXTURE)
    monkeypatch.delenv("FAKE_CODEX_APPSERVER", raising=False)
    agent_codex._MODELS.clear()
    return turn


def test_models_come_from_app_server_and_are_cached(models_cli, fake_codex):
    _, calls = fake_codex
    with open(MODEL_FIXTURE) as fh:
        expected = json.load(fh)["data"]
    assert agent_codex.models() == expected
    assert agent_codex.models() == expected
    assert len([c for c in calls() if c.startswith("app-server")]) == 1


@pytest.mark.parametrize("mode", ["crash", "garbage"])
def test_models_failures_are_an_empty_list(models_cli, monkeypatch, mode):
    monkeypatch.setenv("FAKE_CODEX_APPSERVER", mode)
    assert agent_codex.models() == []


def test_models_timeout_is_an_empty_list(models_cli, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_APPSERVER", "hang")
    monkeypatch.setattr(agent_codex, "MODELS_TIMEOUT", 1)
    started = time.time()
    assert agent_codex.models() == []
    assert time.time() - started < 10


def test_a_stalled_app_server_is_not_asked_twice(models_cli, monkeypatch):
    """models() timing out must not make limits() wait for a second app-server."""
    monkeypatch.setenv("FAKE_CODEX_APPSERVER", "hang")
    monkeypatch.setattr(agent_codex, "MODELS_TIMEOUT", 1)
    monkeypatch.setattr(agent_codex, "LIMITS_TIMEOUT", 30)
    monkeypatch.setattr(agent_codex, "login", lambda fresh=False: {"logged_in": True,
                                                                   "method": "chatgpt"})
    agent_codex._LIMITS.update(at=0.0, exe=None, value=None)
    assert agent_codex.models() == []
    started = time.time()
    assert agent_codex.limits() == []
    assert time.time() - started < 5
    agent_codex._STALLED.clear()


def test_models_without_cli_is_empty(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_CODEX_CLI", str(tmp_path / "nope"))
    agent_codex._MODELS.clear()
    assert agent_codex.models() == []


def test_a_turn_survives_a_broken_app_server(models_cli, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_APPSERVER", "crash")
    out, lines, _ = _run(models_cli)
    assert out["ok"] and "-m" not in models_cli.call()["argv"]
    assert not any("error" in l.lower() for l in lines)
    assert lines[0] == "agent (codex, default model)"


def test_the_model_goes_on_the_command_line_and_into_the_header(models_cli):
    _, lines, _ = _run(models_cli, model="gpt-5.1-codex")
    argv = models_cli.call()["argv"]
    assert argv[argv.index("-m") + 1] == "gpt-5.1-codex"
    assert lines[0] == "agent (codex, gpt-5.1-codex)"


def test_no_model_means_no_flag(models_cli):
    _run(models_cli)
    argv = models_cli.call()["argv"]
    assert "-m" not in argv
    assert not any(a.startswith("model_reasoning_effort") for a in argv)


@pytest.mark.parametrize("model,effort,sent", [
    ("gpt-5.1-codex", "xhigh", "xhigh"),
    ("gpt-5-mini", "minimal", "minimal"),
    ("gpt-5-mini", "high", None),            # not listed for that model
    ("codex-plain", "low", None),            # model lists no efforts
    ("unknown-model", "low", None),
])
def test_effort_is_sent_only_when_the_model_lists_it(models_cli, model, effort, sent):
    _run(models_cli, model=model, effort=effort)
    argv = models_cli.call()["argv"]
    flags = [argv[i + 1] for i, a in enumerate(argv[:-1])
             if a == "-c" and argv[i + 1].startswith("model_reasoning_effort=")]
    assert flags == ([] if sent is None else ['model_reasoning_effort="%s"' % sent])


def test_effort_without_model_uses_the_default_models_efforts(models_cli):
    _run(models_cli, effort="high")
    argv = models_cli.call()["argv"]
    assert "-m" not in argv
    assert 'model_reasoning_effort="high"' in argv


def test_effort_without_model_not_listed_by_default_model_is_dropped(models_cli):
    _run(models_cli, effort="minimal")      # only gpt-5-mini lists it
    argv = models_cli.call()["argv"]
    assert "-m" not in argv
    assert not any(a.startswith("model_reasoning_effort") for a in argv)


def test_thread_info_for_codex(models_cli):
    import chat_threads
    import settings_store
    import view_chat
    settings_store.write({"harness": "codex"})
    t = view_chat.thread_info(models_cli.dir, "main")
    assert t["models"] == ["gpt-5.1-codex", "gpt-5-mini", "codex-plain"]
    assert t["efforts"] == ["low", "medium", "high", "xhigh"]      # the default model's
    chat_threads.write(models_cli.dir, "main", model="gpt-5-mini", effort="minimal")
    t = view_chat.thread_info(models_cli.dir, "main")
    assert t["efforts"] == ["minimal", "low"] and t["effort"] == "minimal"
    chat_threads.write(models_cli.dir, "main", model="codex-plain")
    assert view_chat.thread_info(models_cli.dir, "main")["efforts"] == []


def test_thread_info_for_codex_without_a_list(models_cli, monkeypatch):
    import settings_store
    import view_chat
    settings_store.write({"harness": "codex"})
    monkeypatch.setenv("FAKE_CODEX_APPSERVER", "crash")
    t = view_chat.thread_info(models_cli.dir, "main")
    assert t["models"] == [] and t["efforts"] == []
    assert t["model"] == "default model"


def test_extended_efforts_can_be_stored_for_codex_only(models_cli):
    import chat_threads
    import settings_store
    with pytest.raises(ValueError):
        chat_threads.write(models_cli.dir, "main", effort="xhigh")
    settings_store.write({"harness": "codex"})
    chat_threads.write(models_cli.dir, "main", effort="xhigh")
    assert chat_threads.read(models_cli.dir, "main")["effort"] == "xhigh"
    with pytest.raises(ValueError):
        chat_threads.write(models_cli.dir, "main", effort="bogus value")


def test_the_chat_worker_passes_model_and_effort_to_codex(models_cli):
    import chat_threads
    import settings_store
    settings_store.write({"harness": "codex"})
    chat_threads.write(models_cli.dir, "main", model="gpt-5.1-codex", effort="high")
    rows = _worker(models_cli.dir)
    argv = models_cli.call()["argv"]
    assert argv[argv.index("-m") + 1] == "gpt-5.1-codex"
    assert 'model_reasoning_effort="high"' in argv
    assert "agent (codex, gpt-5.1-codex)" in rows
# --- subscription quota -------------------------------------------------

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "codex")
RATES = os.path.join(FIXTURES, "rate_limits_low.json")


@pytest.fixture
def rates(fake_codex, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_RATES", RATES)
    monkeypatch.delenv("FAKE_CODEX_APP", raising=False)
    agent_codex._LIMITS.update(at=0.0, exe=None, value=None)
    _exe, calls = fake_codex
    return lambda: [c for c in calls() if c.startswith("app-server")]


def test_limits_map_primary_and_secondary_to_the_two_windows(rates):
    got = agent_codex.limits()
    assert [(r["window"], r["used"], r["resets_at"]) for r in got] == [
        ("five_hour", 40, 4102444800), ("seven_day", 34, 4102444800)]
    assert all(isinstance(r["read_at"], int) for r in got)


def test_limits_are_cached_for_a_minute(rates, monkeypatch):
    agent_codex.limits()
    agent_codex.limits()
    assert len(rates()) == 1
    real = time.time()
    monkeypatch.setattr(agent_codex.time, "time", lambda: real + 61)
    agent_codex.limits()
    assert len(rates()) == 2


def test_a_turn_drops_the_cached_limits(rates, turn):
    agent_codex.limits()
    _run(turn)
    agent_codex.limits()
    assert len(rates()) == 2


def test_limits_are_empty_for_an_api_key_login(rates, monkeypatch):
    monkeypatch.setattr(agent_codex, "login",
                        lambda fresh=False: {"logged_in": True, "method": "api key"})
    assert agent_codex.limits() == [] and rates() == []


@pytest.mark.parametrize("how", ["fail", "hang"])
def test_a_failing_app_server_gives_no_limits(rates, monkeypatch, how):
    monkeypatch.setenv("FAKE_CODEX_APP", how)
    monkeypatch.setattr(agent_codex, "LIMITS_TIMEOUT", 1)
    assert agent_codex.limits() == []


def test_a_missing_cli_gives_no_limits(monkeypatch):
    monkeypatch.setenv("NETLOOM_CODEX_CLI", "/nonexistent/codex")
    agent_codex._LIMITS.update(at=0.0, exe=None, value=None)
    assert agent_codex.limits() == []


def test_no_windows_gives_no_limits(rates, monkeypatch, tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text('{"rateLimits": {"primary": null, "secondary": null}}')
    monkeypatch.setenv("FAKE_CODEX_RATES", str(empty))
    assert agent_codex.limits() == []


def _rates_file(tmp_path, monkeypatch, body):
    path = tmp_path / "rates.json"
    path.write_text(body if isinstance(body, str) else json.dumps(body))
    monkeypatch.setenv("FAKE_CODEX_RATES", str(path))


@pytest.mark.parametrize("name,expected", [("high", [95, 34]), ("low", [40, 34]), ("none", [])])
def test_the_three_fixtures_give_their_readings(rates, monkeypatch, name, expected):
    monkeypatch.setenv("FAKE_CODEX_RATES", os.path.join(FIXTURES, "rate_limits_%s.json" % name))
    assert [r["used"] for r in agent_codex.limits(fresh=True)] == expected


def test_the_exchange_is_initialize_read_close_in_that_order(rates, monkeypatch, tmp_path):
    log = tmp_path / "app.log"
    monkeypatch.setenv("FAKE_CODEX_APP_LOG", str(log))
    agent_codex.limits(fresh=True)
    assert log.read_text().split() == ["initialize", "initialized",
                                       "account/rateLimits/read", "close"]


@pytest.mark.parametrize("body", [
    {"rateLimits": {"primary": {"windowDurationMins": 300, "resetsAt": 1}}},     # no usedPercent
    {"rateLimits": {"primary": {}, "secondary": None}},                          # empty / absent
    {"rateLimits": {"primary": "x", "secondary": 5}},                            # not windows
    {"rateLimits": {"primary": {"usedPercent": "lots"}}},                        # not a number
    {"rateLimits": ["x"]},
    {"rateLimits": None},
    {"usageUnavailable": True,
     "rateLimits": {"primary": {"usedPercent": 95, "windowDurationMins": 300, "resetsAt": 1}}},
    {"rateLimits": {"usageUnavailable": True,
                    "primary": {"usedPercent": 95, "windowDurationMins": 300, "resetsAt": 1}}},
    {}, [], "text", 7,
])
def test_an_unusable_answer_gives_no_limits(rates, monkeypatch, tmp_path, body):
    _rates_file(tmp_path, monkeypatch, body)
    assert agent_codex.limits(fresh=True) == []


@pytest.mark.parametrize("how", ["garbage", "shape"])
def test_output_that_is_not_the_expected_shape_gives_no_limits(rates, monkeypatch, how):
    monkeypatch.setenv("FAKE_CODEX_APP", how)
    assert agent_codex.limits(fresh=True) == []


def test_a_window_missing_a_field_does_not_hide_the_other(rates, monkeypatch, tmp_path):
    _rates_file(tmp_path, monkeypatch, {"rateLimits": {
        "primary": {"windowDurationMins": 300},
        "secondary": {"usedPercent": 34, "windowDurationMins": 10080, "resetsAt": 1}}})
    assert [(r["window"], r["used"]) for r in agent_codex.limits(fresh=True)] == [("seven_day", 34)]


# --- pause at the usage limit ---------------------------------------------

@pytest.fixture
def limited(turn, rates, monkeypatch):
    """A turn whose app-server answers with the named fixture."""
    def use(name):
        monkeypatch.setenv("FAKE_CODEX_RATES",
                           os.path.join(FIXTURES, "rate_limits_%s.json" % name))
        agent_codex._LIMITS.update(at=0.0, exe=None, value=None)
    return use


def test_a_turn_at_the_usage_limit_pauses_after_the_open_call(limited, turn, fake_codex):
    limited("high")
    turn.mode("long-result")                  # a second call would follow the first
    out, lines, _ = _run(turn)
    assert out["ok"] is True and out["status"] == "paused_limit" and out["paused"] == "limit"
    assert out["tool_calls"] == 1 and out["handoff"] == "HANDOFF NOTES: next is VCC"
    assert sum(l.startswith("→ ") for l in lines) == 1        # no tool call after the result
    assert agent_plan.load_notes(turn.dir).rstrip().endswith(
        "## Handoff (paused at the usage limit)\n\nHANDOFF NOTES: next is VCC")
    assert lines[-1].startswith("paused at the usage limit")


def test_the_handoff_run_is_a_read_only_exec_with_plan_read_only(limited, turn, fake_codex):
    limited("high")
    _run(turn)
    _, calls = fake_codex
    execs = [c for c in calls() if c.startswith("exec")]
    assert len(execs) == 2                    # the turn, then the handoff run
    first, second = execs
    assert "--read-only" not in first and "--tools" not in first
    assert '"--read-only"' in second and '"--tools", "plan.read"' in second
    assert "--sandbox read-only" in second


@pytest.mark.parametrize("name", ["low", "none"])
def test_a_turn_below_the_threshold_finishes_normally(limited, turn, name):
    limited(name)
    out, lines, _ = _run(turn)
    assert out["ok"] is True and "status" not in out and out["text"] == "4 footprints."
    assert "## Handoff" not in agent_plan.load_notes(turn.dir)


def test_a_failing_app_server_does_not_pause(limited, turn, monkeypatch):
    limited("high")
    monkeypatch.setenv("FAKE_CODEX_APP", "fail")
    out, _, _ = _run(turn)
    assert out["ok"] is True and "status" not in out
    assert "## Handoff" not in agent_plan.load_notes(turn.dir)


def test_the_threshold_comes_from_the_settings(limited, turn):
    import settings_store
    limited("high")
    settings_store.write({"limit_threshold": 99})
    out, _, _ = _run(turn)
    assert "status" not in out


def test_app_server_is_asked_once_for_several_quick_tool_results(limited, turn, rates):
    limited("low")
    turn.mode("quick")
    out, _, _ = _run(turn)
    assert out["ok"] is True and out["tool_calls"] == 6
    assert len(rates()) == 1

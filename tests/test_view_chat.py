"""v6 agent chat (view_chat.py): the same files and contracts as the v5 /
legacy pages, so Hermes' dispatcher and the in-process agent see no
difference. No real dispatch (ssh to the NAS) and no LLM call here."""

import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom  # noqa: E402
import view_chat  # noqa: E402


@pytest.fixture
def project(monkeypatch, tmp_path_factory):
    dispatched = []
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: dispatched.append(a))
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    # the in-app agent also reads ~/.netloom/settings.json: never the real one
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       str(tmp_path_factory.mktemp("chat-settings-") / "settings.json"))
    d = str(tmp_path_factory.mktemp("chat-"))
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_sch"), d)
    d_obj = type("P", (), {"dir": d, "dispatched": dispatched})
    return d_obj


def test_hermes_message_lands_in_transcript_and_inbox(project):
    out = view_chat.send(project.dir, {"text": "  route LED_A  ", "mode": "hermes",
                                       "scope": ["rc_led.kicad_sch", "../etc/passwd", ".git/x"]})
    assert out["ok"] and out["mode"] == "hermes" and len(out["id"]) == 8
    row = json.loads(open(os.path.join(project.dir, ".netloom", "chat.jsonl")).read().splitlines()[-1])
    assert row["role"] == "user" and row["text"] == "route LED_A"
    assert row["scope"] == ["rc_led.kicad_sch"]                 # traversal / hidden paths dropped
    inbox = json.load(open(os.path.join(project.dir, ".netloom", "inbox", out["id"] + ".json")))
    # the dispatcher cron contract
    assert {"id", "ts", "project", "message", "status"} <= set(inbox) and inbox["status"] == "new"
    assert len(project.dispatched) == 1
    st = view_chat.state(project.dir)
    assert st["dispatch"] == {out["id"]: "new"} and st["rows"][-1]["id"] == out["id"]


def test_threads_gate_and_validation(project):
    view_chat.send(project.dir, {"text": "in a thread", "channel": "0a1b2c3d"})
    st = view_chat.state(project.dir, "0a1b2c3d")
    assert [r["text"] for r in st["rows"]] == ["in a thread"]
    assert {c["id"] for c in st["channels"]} == {"main", "0a1b2c3d"}
    wf = os.path.join(project.dir, ".netloom", "workflow")
    os.makedirs(wf)
    with open(os.path.join(wf, "gate.json"), "w") as fh:
        json.dump({"id": "g1", "question": "270R?", "choices": ["yes", "no"]}, fh)
    assert view_chat.state(project.dir)["gate"]["answered"] is False
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(project.dir, {"id": "g1", "choice": "maybe"})
    assert e.value.code == 400
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(project.dir, {"id": "old", "choice": "yes"})
    assert e.value.code == 409
    view_chat.answer(project.dir, {"id": "g1", "choice": "yes"})
    assert view_chat.state(project.dir)["gate"]["answered"] is True
    for body in ({"text": ""}, {"text": "x", "channel": "../../x"}, {"text": "x", "mode": "shell"},
                 {"text": "x" * 9000}):
        with pytest.raises(view_chat.ChatError):
            view_chat.send(project.dir, body)


def test_in_app_agent_needs_a_key_and_runs_in_the_background(project, monkeypatch):
    assert view_chat.state(project.dir)["modes"]["agent"] is False
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.send(project.dir, {"text": "hi", "mode": "agent"})
    assert e.value.code == 503
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: calls.append(a))
    out = view_chat.send(project.dir, {"text": "check R1", "mode": "agent", "items": ["abc-1", "bad id!"],
                                       "auto_apply": True})
    assert out["mode"] == "agent"
    import time
    for _ in range(50):
        if calls:
            break
        time.sleep(0.02)
    assert calls and calls[0][1] == "check R1" and calls[0][4] == ["abc-1"] and calls[0][5] == "small"
    assert project.dispatched == []                                  # never to Hermes
    assert view_chat.state(project.dir)["modes"] == {"hermes": True, "agent": True, "agent_model": "test-model",
                                                      "backend": "agent"}


def _send_agent(project, monkeypatch, body):
    import agent_core
    import time
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: calls.append(a))
    view_chat.send(project.dir, dict({"text": "check R3", "mode": "agent"}, **body))
    for _ in range(50):
        if calls:
            break
        time.sleep(0.02)
    rows, _ = netloom.read_chat_tail(project.dir)
    return calls, [r for r in rows if r.get("role") == "user"][-1]


def test_agent_send_hands_mentions_to_the_worker_and_stores_them(project, monkeypatch):
    mentions = [{"kind": "part", "name": "R3"}, {"kind": "net", "name": "VCC"}]
    calls, row = _send_agent(project, monkeypatch, {"items": ["u1"], "mentions": mentions})
    assert calls[0][4] == ["u1"] and calls[0][7] == mentions
    assert row["mentions"] == mentions


def test_agent_send_without_mentions_is_unchanged(project, monkeypatch):
    calls, row = _send_agent(project, monkeypatch, {"items": ["u1"]})
    assert calls[0][7] == [] and "mentions" not in row


def test_malformed_mentions_are_dropped_and_odd_net_names_kept(project, monkeypatch):
    good = [{"kind": "net", "name": n} for n in ("/CLK", "+3V3", "Net-(R1-Pad1)")]
    raw = ([{"kind": "part", "name": "R3"}, {"kind": "part", "name": "R3"}, "R4", None,
            {"kind": "pin", "name": "U1"}, {"kind": "part", "name": ""},
            {"kind": "part", "name": "a\nb"}, {"kind": "part", "name": "x" * 500},
            {"kind": "part"}] + good)
    calls, row = _send_agent(project, monkeypatch, {"mentions": raw})
    assert calls[0][7] == [{"kind": "part", "name": "R3"}] + good
    calls, row = _send_agent(project, monkeypatch, {"mentions": "R3"})
    assert calls[0][7] == [] and "mentions" not in row
    many = [{"kind": "part", "name": "R%d" % i} for i in range(500)]
    calls, row = _send_agent(project, monkeypatch, {"mentions": many})
    assert 0 < len(calls[0][7]) < 500


def test_hermes_mode_ignores_mentions(project):
    view_chat.send(project.dir, {"text": "x", "mentions": [{"kind": "part", "name": "R3"}]})
    rows, _ = netloom.read_chat_tail(project.dir)
    assert all("mentions" not in r for r in rows)


def test_push_signature_follows_transcript_inbox_and_gate(project):
    s0 = view_chat.signature(project.dir)
    view_chat.send(project.dir, {"text": "x"})
    s1 = view_chat.signature(project.dir)
    assert s1 != s0
    os.makedirs(os.path.join(project.dir, ".netloom"), exist_ok=True)
    with open(os.path.join(project.dir, ".netloom", "chat.jsonl"), "a") as fh:
        fh.write(json.dumps({"role": "agent", "text": "done"}) + "\n")
    assert view_chat.signature(project.dir) != s1


def test_deepagents_harness_falls_back_to_the_native_loop(project, monkeypatch):
    """Selecting the deepagents harness without the venv must narrate the
    reason and answer through the native loop — never 500, never silence."""
    import agent_core
    import settings_store
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    settings_store.write({"harness": "deepagents"})
    seen = {}

    def fake_native(project_dir, text, **kw):
        seen["native"] = text
        seen["activity_hook"] = kw.get("on_activity") is not None
        return {"ok": True, "text": "native answered"}

    monkeypatch.setattr(agent_core, "run_agent", fake_native)
    import threading
    t = threading.Thread(target=netloom._agent_worker,
                         args=(project.dir, "check R1", "m1", "main", [], False))
    t.start()
    t.join(timeout=5)
    assert seen.get("native") == "check R1" and seen.get("activity_hook") is True
    rows, _skipped = netloom.read_chat_tail(project.dir)
    texts = [str(r.get("text") or "") for r in rows]
    assert any(t.startswith("deepagents") and "native loop" in t for t in texts), texts
    settings_store.write({"harness": "native"})


def test_settings_reject_an_unknown_harness():
    import settings_store
    with pytest.raises(ValueError):
        settings_store.write({"harness": "langgraph"})


def _usage_row(project, usage, text="r"):
    row = {"ts": "2026-01-01 00:00:00", "role": "agent", "text": text, "id": text}
    if usage is not None:
        row["usage"] = usage
    os.makedirs(os.path.join(project.dir, ".netloom"), exist_ok=True)
    with open(os.path.join(project.dir, ".netloom", "chat.jsonl"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def test_the_thread_total_sums_stored_turns_beyond_the_tail(project):
    for i in range(250):                       # more than the 200 rows the API returns
        _usage_row(project, {"input_tokens": 10, "output_tokens": 5,
                             "cost": 0.5, "currency": "USD"}, text="t%d" % i)
    st = view_chat.state(project.dir)
    assert len(st["rows"]) == 200 and st["rows"][-1]["usage"]["input_tokens"] == 10
    assert st["usage_total"] == {"input_tokens": 2500, "output_tokens": 1250, "tokens": 3750,
                                 "turns": 250, "cost": 125.0, "currency": "USD"}


def test_the_total_cost_has_no_float_noise(project):
    _usage_row(project, {"input_tokens": 1, "output_tokens": 1, "cost": 0.1, "currency": "USD"}, "a")
    _usage_row(project, {"input_tokens": 1, "output_tokens": 1, "cost": 0.2, "currency": "USD"}, "b")
    assert view_chat.state(project.dir)["usage_total"]["cost"] == 0.3     # not 0.30000000000000004
    _usage_row(project, {"input_tokens": 1, "output_tokens": 1, "cost": 4e-7, "currency": "USD"}, "c")
    assert view_chat.state(project.dir)["usage_total"]["cost"] == 0.3000004


def test_one_turn_without_cost_drops_the_total_cost(project):
    _usage_row(project, {"input_tokens": 1, "output_tokens": 2, "cost": 0.5, "currency": "USD"}, "a")
    _usage_row(project, {"input_tokens": 3, "output_tokens": 4}, "b")
    total = view_chat.state(project.dir)["usage_total"]
    assert total == {"input_tokens": 4, "output_tokens": 6, "tokens": 10, "turns": 2}


def test_rows_without_usable_usage_are_not_counted(project):
    _usage_row(project, None, "a")
    assert view_chat.state(project.dir)["usage_total"] is None       # not zero tokens
    os.makedirs(os.path.join(project.dir, ".netloom"), exist_ok=True)
    with open(os.path.join(project.dir, ".netloom", "chat.jsonl"), "a", encoding="utf-8") as fh:
        fh.write("not json\n")
    for bad in ("x", 5, [1], {"input_tokens": "a"}, {"input_tokens": True, "output_tokens": 1}):
        _usage_row(project, bad, "b")
    _usage_row(project, {"input_tokens": 2, "output_tokens": 3}, "c")
    st = view_chat.state(project.dir)
    assert st["usage_total"] == {"input_tokens": 2, "output_tokens": 3, "tokens": 5, "turns": 1}
    assert st["skipped"] == 1


def _send_mode(project, monkeypatch, **extra):
    import agent_core
    import time
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: calls.append(a))
    out = view_chat.send(project.dir, dict({"text": "go", "mode": "agent"}, **extra))
    for _ in range(50):
        if calls:
            break
        time.sleep(0.02)
    return out, calls


@pytest.mark.parametrize("body,expected", [
    ({"apply_mode": "review"}, "review"), ({"apply_mode": "small"}, "small"),
    ({"apply_mode": "all"}, "all"),
    ({"auto_apply": True}, "small"), ({"auto_apply": False}, "review"), ({}, "review"),
    ({"apply_mode": "all", "auto_apply": False}, "all"),
])
def test_chat_send_carries_the_apply_mode(project, monkeypatch, body, expected):
    _out, calls = _send_mode(project, monkeypatch, **body)
    assert calls and calls[0][5] == expected


@pytest.mark.parametrize("bad", ["everything", "ALL", "", True, 1, ["all"]])
def test_chat_send_refuses_an_unknown_apply_mode(project, monkeypatch, bad):
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: calls.append(a))
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.send(project.dir, {"text": "go", "mode": "agent", "apply_mode": bad})
    assert e.value.code == 400
    assert calls == [] and not os.path.exists(os.path.join(project.dir, ".netloom", "chat.jsonl"))


def test_the_worker_hands_the_mode_to_every_harness(project, monkeypatch):
    import agent_core
    import agent_claude
    import settings_store
    import threading
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    seen = []
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda project_dir, text, **kw: seen.append(("native", kw.get("apply_mode")))
                        or {"ok": True, "text": "n"})
    monkeypatch.setattr(agent_claude, "available", lambda: True)
    monkeypatch.setattr(agent_claude, "run",
                        lambda project_dir, text, **kw: seen.append(("claude", kw.get("apply_mode")))
                        or {"ok": True, "text": "c"})

    def go(harness):
        settings_store.write({"harness": harness})
        t = threading.Thread(target=netloom._agent_worker,
                             args=(project.dir, "x", "m1", "main", [], "all"))
        t.start()
        t.join(timeout=5)

    go("native")
    go("claude")
    go("deepagents")            # not installed here: falls back to the native loop
    assert seen[:2] == [("native", "all"), ("claude", "all")]
    assert seen[-1] == ("native", "all")
    monkeypatch.setattr(agent_claude, "run", lambda *a, **k: (_ for _ in ()).throw(
        agent_claude.ClaudeCodeError("boom")))
    seen.clear()
    go("claude")                # claude fails before any tool: native fallback keeps the mode
    assert seen == [("native", "all")]


def test_the_old_page_send_follows_the_same_rule(project, monkeypatch):
    import agent_core
    assert agent_core.apply_mode_of({"auto_apply": True}) == "small"
    assert agent_core.apply_mode_of({"auto_apply": False}) == "review"
    assert agent_core.apply_mode_of({}) == "review"
    assert agent_core.apply_mode_of({"apply_mode": "all"}) == "all"
    with pytest.raises(ValueError):
        agent_core.apply_mode_of({"apply_mode": "most"})


def _wait_for(calls):
    import time
    for _ in range(100):
        if calls:
            return
        time.sleep(0.02)


def test_ask_mode_is_refused_without_an_agent_and_names_ask_for_unknown_modes(project):
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.send(project.dir, {"text": "hi", "mode": "ask"})
    assert e.value.code == 503
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.send(project.dir, {"text": "hi", "mode": "bogus"})
    assert e.value.code == 400 and "ask" in e.value.args[-1]


def test_ask_mode_starts_a_read_only_turn_in_the_background(project, monkeypatch):
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: calls.append(a))
    out = view_chat.send(project.dir, {"text": "check R1", "mode": "ask", "auto_apply": True})
    assert out["mode"] == "ask"
    _wait_for(calls)
    assert calls and calls[0][1] == "check R1" and calls[0][6] is True
    assert calls[0][5] == "review"                                   # the apply mode has no effect
    assert project.dispatched == []
    rows, _ = netloom.read_chat_tail(project.dir)
    assert any(r.get("role") == "user" and r.get("text") == "check R1" for r in rows)


def test_agent_mode_worker_arguments_are_unchanged(project, monkeypatch):
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: calls.append(a))
    view_chat.send(project.dir, {"text": "x", "mode": "agent"})
    _wait_for(calls)
    assert len(calls[0]) == 8 and calls[0][6] is False and calls[0][7] == []


@pytest.mark.parametrize("harness", ["native", "deepagents", "claude"])
def test_ask_turn_calls_the_selected_harness_in_ask_mode(project, monkeypatch, harness):
    import agent_core
    import settings_store
    import agent_deep
    import agent_claude
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    settings_store.write({"harness": harness})
    seen = {}

    def fake(name):
        def run(project_dir, text, **kw):
            seen[name] = kw
            return {"ok": True, "text": "ok"}
        return run

    monkeypatch.setattr(agent_core, "run_agent", fake("native"))
    monkeypatch.setattr(agent_deep, "available", lambda: True)
    monkeypatch.setattr(agent_deep, "run", fake("deepagents"))
    monkeypatch.setattr(agent_claude, "available", lambda: True)
    monkeypatch.setattr(agent_claude, "run", fake("claude"))
    netloom._agent_worker(project.dir, "q", "m1", "main", [], False, True)
    assert list(seen) == [harness] and seen[harness].get("ask") is True
    settings_store.write({"harness": "native"})


@pytest.mark.parametrize("harness", ["deepagents", "claude"])
@pytest.mark.parametrize("failure", ["missing", "raises"])
def test_ask_fallback_to_the_native_loop_stays_read_only(project, monkeypatch, harness, failure):
    import agent_core
    import settings_store
    import agent_deep
    import agent_claude
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    settings_store.write({"harness": harness})
    mod = agent_deep if harness == "deepagents" else agent_claude

    def boom(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(mod, "available", lambda: failure == "raises")
    monkeypatch.setattr(mod, "run", boom)
    seen = {}
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda project_dir, text, **kw: seen.update(kw) or {"ok": True})
    netloom._agent_worker(project.dir, "q", "m1", "main", [], False, True)
    assert seen.get("ask") is True
    settings_store.write({"harness": "native"})


def test_ask_turn_with_a_forced_write_leaves_an_error_and_no_ghost(project, monkeypatch):
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb"), project.dir)
    track = {"file": "rc_led.kicad_pcb", "points": [[100, 100], [105, 100]]}
    script = [
        {"content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "model_pcb_add-track", "arguments": json.dumps(track)}}]},
        {"content": "read only"},
    ]
    results = []

    def complete(messages, tools):
        results.extend(m for m in messages if m["role"] == "tool")
        return script.pop(0)

    monkeypatch.setattr(agent_core, "chat_complete", complete)
    view_chat.send(project.dir, {"text": "add a track", "mode": "ask"})
    import time
    for _ in range(200):
        rows, _ = netloom.read_chat_tail(project.dir)
        if any(r.get("text") == "read only" for r in rows):
            break
        time.sleep(0.05)
    assert results and json.loads(results[0]["content"])["ok"] is False
    assert view_chat.state(project.dir)["ghosts"] == []


# ---- running turns: busy flag, push signature, stop ----------------------- #

def _rig(monkeypatch, tool_calls=2):
    """native loop with a fake LLM; the first tool blocks until released."""
    import threading
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    entered, release = threading.Event(), threading.Event()
    executed = []
    n = {"llm": 0}

    def complete(messages, tools):
        n["llm"] += 1
        if n["llm"] > 1 and tool_calls != 0:
            return {"content": "all done"}
        calls = [{"id": "c%d" % i, "type": "function",
                  "function": {"name": "model_pcb_add-via",
                               "arguments": json.dumps({"at": [i, i]})}}
                 for i in range(1, tool_calls + 1)]
        return {"content": "", "tool_calls": calls}

    def execute(project_dir, name, arguments, auto_apply_small=False, **_mode):
        executed.append(arguments["at"][0])
        if arguments["at"][0] == 1:
            entered.set()
            assert release.wait(10)
        return {"ok": True}

    monkeypatch.setattr(agent_core, "chat_complete", complete)
    monkeypatch.setattr(agent_core, "execute_tool", execute)
    return type("R", (), {"entered": entered, "release": release, "executed": executed})


def _wait_idle(project, channel="main"):
    import time
    for _ in range(500):
        if not view_chat.state(project.dir, channel)["busy"]:
            return
        time.sleep(0.01)
    raise AssertionError("turn never released")


def _agent_texts(project, channel="main"):
    rows, _ = netloom.read_chat_tail(project.dir, channel=channel)
    return [r["text"] for r in rows if r.get("role") == "agent"]


def test_busy_signature_and_stop_of_a_native_turn(project, monkeypatch):
    rig = _rig(monkeypatch)
    assert view_chat.state(project.dir)["busy"] is False
    s0 = view_chat.signature(project.dir)
    view_chat.send(project.dir, {"text": "go", "mode": "agent"})
    assert view_chat.state(project.dir)["busy"] is True
    s1 = view_chat.signature(project.dir)
    assert s1 != s0
    assert rig.entered.wait(10)
    assert view_chat.post("/api/v1/chat/stop", {"channel": "main"}, project.dir) == {"ok": True}
    assert view_chat.state(project.dir)["busy"] is True      # tool still running
    rig.release.set()
    _wait_idle(project)
    assert view_chat.signature(project.dir) not in (s0, s1)
    agent = _agent_texts(project)
    assert rig.executed == [1]
    assert sum("stopped" in t for t in agent) == 1 and "stopped" in agent[-1]
    assert not any(t.startswith("agent error") or t.startswith("agent stopped") for t in agent)


def test_signature_changes_when_released_without_transcript_write(project, monkeypatch):
    import threading
    import agent_core
    gate = threading.Event()
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: gate.wait(10))
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    view_chat.send(project.dir, {"text": "go", "mode": "agent"})
    busy_sig = view_chat.signature(project.dir)
    gate.set()
    _wait_idle(project)
    assert view_chat.signature(project.dir) != busy_sig


def test_busy_is_released_after_an_exception_and_a_fallback_return(project, monkeypatch):
    import types
    import agent_core
    import settings_store
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(agent_core, "run_agent", boom)
    view_chat.send(project.dir, {"text": "go", "mode": "agent"})
    _wait_idle(project)
    assert any(t.startswith("agent error") for t in _agent_texts(project))
    # the harness-fallback branch that returns early (partial deepagents failure)
    deep = types.ModuleType("agent_deep")
    deep.available = lambda: True

    class DeepAgentsPartialError(Exception):
        pass

    def run(*a, **k):
        raise DeepAgentsPartialError("x")

    deep.run = run
    monkeypatch.setitem(sys.modules, "agent_deep", deep)
    settings_store.write({"harness": "deepagents"})
    try:
        view_chat.send(project.dir, {"text": "again", "mode": "agent"})
        _wait_idle(project)
    finally:
        settings_store.write({"harness": "native"})
    assert any("already ran tools" in t for t in _agent_texts(project))


def test_stop_without_a_running_turn_is_a_noop_and_validates_channel(project):
    view_chat.send(project.dir, {"text": "x"})
    sig = view_chat.signature(project.dir)
    size = os.path.getsize(os.path.join(project.dir, ".netloom", "chat.jsonl"))
    assert view_chat.post("/api/v1/chat/stop", {"channel": "main"}, project.dir) == {"ok": True}
    assert view_chat.post("/api/v1/chat/stop", {}, project.dir) == {"ok": True}
    assert view_chat.signature(project.dir) == sig
    assert os.path.getsize(os.path.join(project.dir, ".netloom", "chat.jsonl")) == size
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/stop", {"channel": "../x"}, project.dir)
    assert e.value.code == 400


def test_stop_ends_only_the_named_channel_and_keeps_ghosts(project, monkeypatch):
    import threading
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    ghosts = [{"id": "g1", "text": "keep me"}]
    monkeypatch.setattr(netloom, "read_ghosts", lambda root: ghosts)
    release = threading.Event()
    seq = {}

    def complete(messages, tools):
        me = threading.get_ident()
        seq[me] = seq.get(me, 0) + 1
        if seq[me] > 1:
            return {"content": "all done"}
        return {"content": "", "tool_calls": [
            {"id": "c%d" % i, "type": "function",
             "function": {"name": "model_pcb_add-via",
                          "arguments": json.dumps({"at": [i, i]})}} for i in (1, 2)]}

    def execute(project_dir, name, arguments, auto_apply_small=False, **_mode):
        if arguments["at"][0] == 1:
            counts["n"] += 1
            if counts["n"] == 2:
                both.set()
            assert release.wait(10)
        return {"ok": True}

    counts, both = {"n": 0}, threading.Event()
    monkeypatch.setattr(agent_core, "chat_complete", complete)
    monkeypatch.setattr(agent_core, "execute_tool", execute)
    view_chat.send(project.dir, {"text": "a", "mode": "agent", "channel": "0a1b2c3d"})
    view_chat.send(project.dir, {"text": "b", "mode": "agent", "channel": "1a1b2c3d"})
    assert both.wait(10)
    view_chat.post("/api/v1/chat/stop", {"channel": "0a1b2c3d"}, project.dir)
    release.set()
    _wait_idle(project, "0a1b2c3d")
    _wait_idle(project, "1a1b2c3d")
    assert any("stopped" in t for t in _agent_texts(project, "0a1b2c3d"))
    assert view_chat.state(project.dir, "0a1b2c3d")["ghosts"] == ghosts
    other = _agent_texts(project, "1a1b2c3d")
    assert other and "all done" in other[-1] and not any("stopped" in t for t in other)


def test_other_channel_stays_busy_while_one_is_stopped(project, monkeypatch):
    import threading
    import agent_core
    gate = threading.Event()
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: gate.wait(10))
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    view_chat.send(project.dir, {"text": "a", "mode": "agent", "channel": "0a1b2c3d"})
    view_chat.send(project.dir, {"text": "b", "mode": "agent", "channel": "1a1b2c3d"})
    view_chat.post("/api/v1/chat/stop", {"channel": "0a1b2c3d"}, project.dir)
    assert view_chat.state(project.dir, "1a1b2c3d")["busy"] is True
    gate.set()
    _wait_idle(project, "0a1b2c3d")
    _wait_idle(project, "1a1b2c3d")


# ---- per-thread model and effort -------------------------------------------

def _set_agent(**kw):
    import settings_store
    settings_store.write(dict(kw))


def test_thread_defaults_and_unchanged_fields(project, monkeypatch):
    import agent_claude
    import settings_store
    monkeypatch.setattr(agent_claude, "effort_levels", lambda fresh=False: ["low", "medium", "high"])
    st = view_chat.state(project.dir)
    assert {"rows", "channels", "dispatch", "gate", "ghosts", "modes"} <= set(st)
    assert st["thread"] == {"model": "", "model_source": "default", "effort": "",
                            "effort_source": "default",
                            "model_default": "", "effort_default": "",
                            "models": ["deepseek-chat", "deepseek-reasoner"], "efforts": []}
    _set_agent(harness="claude", claude_model="opus", effort="high")
    t = view_chat.state(project.dir)["thread"]
    assert (t["model"], t["effort"], t["efforts"]) == ("opus", "high", ["low", "medium", "high"])
    assert t["models"] == list(dict((p[0], p[3]) for p in settings_store.PROVIDERS)["claude"])


def test_thread_efforts_by_provider(project):
    _set_agent(harness="native", base_url="https://api.openai.com/v1", key="k" * 10, model="gpt-4o")
    t = view_chat.state(project.dir)["thread"]
    assert t["efforts"] == ["low", "medium", "high"] and t["model"] == "gpt-4o"
    _set_agent(base_url="https://api.deepseek.com/v1")
    assert view_chat.state(project.dir)["thread"]["efforts"] == []
    _set_agent(base_url="https://example.org/v1")
    t = view_chat.state(project.dir)["thread"]
    assert t["efforts"] == [] and t["models"] == []


def test_thread_post_sets_clears_and_isolates(project):
    import settings_store
    _set_agent(harness="claude", claude_model="opus", effort="low")
    before_pub = settings_store.public()
    other = view_chat.state(project.dir, "0a1b2c3d")["thread"]
    out = view_chat.post("/api/v1/chat/thread", {"model": "sonnet", "effort": "high"}, project.dir)
    assert out["ok"] and out["channel"] == "main"
    assert out["thread"] == view_chat.state(project.dir)["thread"]
    assert out["thread"]["model"] == "sonnet" and out["thread"]["model_source"] == "thread"
    assert out["thread"]["effort_source"] == "thread"
    assert out["thread"]["model_default"] == "opus" and out["thread"]["effort_default"] == "low"
    assert view_chat.state(project.dir, "0a1b2c3d")["thread"] == other
    assert settings_store.public() == before_pub
    _set_agent(claude_model="haiku")
    assert view_chat.state(project.dir)["thread"]["model"] == "sonnet"
    out = view_chat.post("/api/v1/chat/thread", {"model": "", "effort": ""}, project.dir)
    assert out["thread"]["model"] == "haiku" and out["thread"]["model_source"] == "default"
    assert out["thread"]["effort"] == "low" and out["thread"]["effort_source"] == "default"


def test_thread_post_channel_and_partial(project):
    view_chat.post("/api/v1/chat/thread", {"channel": "0a1b2c3d", "effort": "medium"}, project.dir)
    view_chat.post("/api/v1/chat/thread", {"channel": "0a1b2c3d", "model": "m1"}, project.dir)
    t = view_chat.state(project.dir, "0a1b2c3d")["thread"]
    assert (t["model"], t["effort"], t["efforts"]) == ("m1", "medium", [])   # stored although not offered
    assert view_chat.state(project.dir)["thread"]["model_source"] == "default"


@pytest.mark.parametrize("body", [{"channel": "../x"}, {"model": 5}, {"model": "a b"},
                                  {"model": "x" * 65}, {"effort": "max"}, {"effort": 3},
                                  {"model": "ok", "effort": "bogus"}])
def test_thread_post_rejects_bad_input(project, body):
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/thread", body, project.dir)
    assert e.value.code == 400
    assert view_chat.state(project.dir)["thread"]["model_source"] == "default"
    assert not os.path.exists(os.path.join(project.dir, ".netloom", "chat-thread.json"))


@pytest.mark.parametrize("junk", ["", "{not json", "[1]"])
def test_thread_corrupt_sidecar_reads_as_default(project, junk):
    view_chat.send(project.dir, {"text": "hi", "mode": "hermes"})
    with open(os.path.join(project.dir, ".netloom", "chat-thread.json"), "w") as fh:
        fh.write(junk)
    st = view_chat.state(project.dir)
    assert st["thread"]["model_source"] == "default" and len(st["rows"]) == 1


def test_signature_follows_thread_sidecars(project):
    s0 = view_chat.signature(project.dir)
    assert view_chat.signature(project.dir) == s0
    view_chat.post("/api/v1/chat/thread", {"effort": "low"}, project.dir)
    s1 = view_chat.signature(project.dir)
    assert s1 != s0
    view_chat.post("/api/v1/chat/thread", {"channel": "0a1b2c3d", "effort": "low"}, project.dir)
    s2 = view_chat.signature(project.dir)
    assert s2 != s1
    view_chat.post("/api/v1/chat/thread", {"effort": "high"}, project.dir)
    assert view_chat.signature(project.dir) != s2


# ---- the design plan in the chat state ------------------------------------ #

def _plan_file(project):
    return os.path.join(project, ".netloom", "plan.json")


def test_chat_state_carries_an_empty_plan_then_the_saved_one(project):
    project = project.dir
    state = view_chat.state(project)
    assert state["plan"] == {"blocks": [], "parts": [], "decisions": [], "next": []}
    assert state["notes"] == "" and "plan_error" not in state
    out = view_chat.post("/api/v1/chat/plan", {
        "patch": {"parts": [{"role": "ldo", "chosen": "AP2112K"}], "next": ["route"]},
        "notes": "5 V in"}, project)
    assert out["ok"] and out["plan"]["parts"][0]["chosen"] == "AP2112K"
    assert json.load(open(_plan_file(project)))["next"] == ["route"]
    state = view_chat.state(project)
    assert state["plan"]["parts"][0]["role"] == "ldo" and state["notes"] == "5 V in"


def test_the_card_save_replaces_the_plan_whole(project):
    project = project.dir
    view_chat.plan(project, {"patch": {"next": ["a", "b"], "decisions": ["x"]}})
    out = view_chat.plan(project, {"plan": {"next": ["b"]}})
    assert out["plan"]["next"] == ["b"] and out["plan"]["decisions"] == []


def test_an_invalid_plan_edit_is_a_400_and_changes_nothing(project):
    project = project.dir
    view_chat.plan(project, {"patch": {"next": ["a"]}})
    before = open(_plan_file(project)).read()
    for body in ({"patch": {"parts": [{"chosen": "x"}]}}, {"plan": {"next": [1]}},
                 {"plan": "nope"}, {}):
        with pytest.raises(view_chat.ChatError) as err:
            view_chat.plan(project, body)
        assert err.value.code == 400 and str(err.value)
    assert open(_plan_file(project)).read() == before


def test_a_corrupt_plan_does_not_break_the_chat_state(project):
    project = project.dir
    os.makedirs(os.path.dirname(_plan_file(project)))
    with open(_plan_file(project), "w") as fh:
        fh.write("{broken")
    view_chat.send(project, {"text": "hello", "mode": "hermes"})
    state = view_chat.state(project)
    assert state["rows"] and state["plan"]["parts"] == [] and "unreadable" in state["plan_error"]
    with pytest.raises(view_chat.ChatError):                 # a patch needs a readable plan
        view_chat.plan(project, {"patch": {"next": ["a"]}})
    view_chat.plan(project, {"plan": {"next": ["a"]}})       # the card's save replaces it
    assert os.path.exists(_plan_file(project) + ".broken")
    assert "plan_error" not in view_chat.state(project)


def test_push_signature_follows_the_plan_and_the_notes(project):
    project = project.dir
    import agent_core
    sig = view_chat.signature(project)
    agent_core.execute_tool(project, "plan.update", {"patch": {"next": ["a"]}})
    sig2 = view_chat.signature(project)
    assert sig2 != sig
    agent_core.execute_tool(project, "plan.update", {"notes": "n"})
    assert view_chat.signature(project) != sig2


# --- resume of a run paused at the usage limit -------------------------------

def _pause(project, channel="main", notes="## Handoff (paused at the usage limit)\nrouted GND, next: VCC\n"):
    netloom.chat_append(project.dir, "route it", "u1", channel=channel, role="user")
    netloom.chat_append(project.dir, "paused at limit", "p1", channel=channel, role="agent",
                        extra={"paused": "limit"})
    os.makedirs(os.path.join(project.dir, ".netloom"), exist_ok=True)
    with open(os.path.join(project.dir, ".netloom", "notes.md"), "w") as fh:
        fh.write(notes)


def _capture_turns(monkeypatch):
    started = []
    monkeypatch.setattr(netloom, "start_agent_turn",
                        lambda *a, **k: started.append((a, k)))
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    return started


def test_state_reports_a_paused_thread_and_only_that(project):
    view_chat.send(project.dir, {"text": "plain", "mode": "hermes"})
    assert "paused" not in view_chat.state(project.dir)
    _pause(project, "0a1b2c3d")
    assert view_chat.state(project.dir, "0a1b2c3d")["paused"] == "limit"
    assert "paused" not in view_chat.state(project.dir)


def test_resume_starts_a_turn_with_the_handoff_notes_and_clears_the_pause(project, monkeypatch):
    started = _capture_turns(monkeypatch)
    _pause(project)
    out = view_chat.post("/api/v1/chat/resume", {"channel": "main"}, project.dir)
    assert out["ok"] and len(started) == 1
    args = started[0][0]
    assert "routed GND, next: VCC" in args[1] and "continue" in args[1].lower()
    import agent_scope
    assert args[1].startswith(agent_scope.RESUME_LEAD)      # so the notes set no scope
    assert args[3] == "main"
    assert "paused" not in view_chat.state(project.dir)
    with pytest.raises(view_chat.ChatError) as e:        # already resumed
        view_chat.post("/api/v1/chat/resume", {"channel": "main"}, project.dir)
    assert 400 <= e.value.code < 500 and len(started) == 1


def test_resume_keeps_the_edit_permission_of_the_panel(project, monkeypatch):
    started = _capture_turns(monkeypatch)
    _pause(project)
    view_chat.post("/api/v1/chat/resume", {"channel": "main", "apply_mode": "small"}, project.dir)
    assert started[0][0][5] == "small"


def test_resume_refused_when_not_paused_or_busy(project, monkeypatch):
    started = _capture_turns(monkeypatch)
    view_chat.send(project.dir, {"text": "hello", "mode": "hermes"})
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/resume", {"channel": "main"}, project.dir)
    assert 400 <= e.value.code < 500
    _pause(project)
    monkeypatch.setattr(netloom, "agent_turn_busy", lambda *a: True)
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/resume", {"channel": "main"}, project.dir)
    assert 400 <= e.value.code < 500 and started == []
    assert view_chat.state(project.dir)["paused"] == "limit"


# ---- queued sends on a busy channel ---------------------------------------- #

def _queue_rig(project, monkeypatch):
    """real start_agent_turn; the worker blocks per call until released."""
    import threading
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    calls, gates = [], []
    lock = threading.Lock()

    def worker(project_dir, text, msg_id, channel, items, apply_mode, ask=False, mentions=None, **kw):
        gate = threading.Event()
        with lock:
            calls.append({"text": text, "id": msg_id, "items": items, "apply": apply_mode,
                          "history": agent_core.chat_history(project_dir, channel, text)})
            gates.append(gate)
        gate.wait(10)
        if text.startswith("boom"):
            raise RuntimeError("boom")
    monkeypatch.setattr(netloom, "_agent_worker", worker)
    return calls, gates


def _until(cond):
    import time
    for _ in range(500):
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition never became true")


def _agent_send(project, text, **extra):
    return view_chat.send(project.dir, dict({"text": text, "mode": "agent"}, **extra))


def _queued(project, channel="main"):
    return view_chat.state(project.dir, channel)["queue"]


def test_busy_send_is_queued_not_started(project, monkeypatch):
    import agent_core
    calls, gates = _queue_rig(project, monkeypatch)
    first = _agent_send(project, "one")
    assert not first.get("queued")
    _until(lambda: len(calls) == 1)
    out = _agent_send(project, "two", items=["abc-1"], scope=["rc_led.kicad_sch"], apply_mode="all")
    assert out["ok"] and out["queued"] is True and len(out["id"]) == 8
    assert len(calls) == 1
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r["status"] for r in rows if r.get("status")] == ["queued"]
    assert [q["text"] for q in _queued(project)] == ["two"] and _queued(project)[0]["id"] == out["id"]
    assert all("two" not in m["content"] for m in agent_core.chat_history(project.dir, "main", ""))
    gates[0].set()
    _until(lambda: len(calls) == 2)
    gates[1].set()
    _wait_idle(project)


def test_queue_drains_in_order_with_stored_options_and_history_once(project, monkeypatch):
    calls, gates = _queue_rig(project, monkeypatch)
    _agent_send(project, "one")
    _until(lambda: len(calls) == 1)
    b = _agent_send(project, "two", items=["abc-1"], apply_mode="all")
    _agent_send(project, "three")
    assert [q["text"] for q in _queued(project)] == ["two", "three"]
    gates[0].set()
    _until(lambda: len(calls) == 2)
    assert calls[1]["text"] == "two" and calls[1]["id"] == b["id"]
    assert calls[1]["items"] == ["abc-1"] and calls[1]["apply"] == "all"
    assert [m["content"] for m in calls[1]["history"]].count("two") == 0   # current message, not history
    assert [q["text"] for q in _queued(project)] == ["three"]
    assert len(calls) == 2                                  # one at a time
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r["text"] for r in rows if r["role"] == "user" and not r.get("status")] == ["one", "two"]
    assert [r["text"] for r in rows if r.get("status") == "queued"] == ["three"]
    gates[1].set()
    _until(lambda: len(calls) == 3)
    assert "three" not in [m["content"] for m in calls[2]["history"]]
    assert "two" in [m["content"] for m in calls[2]["history"]]
    gates[2].set()
    _wait_idle(project)
    assert _queued(project) == []


def test_queue_drains_after_stop_and_after_failure(project, monkeypatch):
    calls, gates = _queue_rig(project, monkeypatch)
    _agent_send(project, "boom now")
    _until(lambda: len(calls) == 1)
    _agent_send(project, "after failure")
    gates[0].set()                                          # raises RuntimeError
    _until(lambda: len(calls) == 2)
    assert calls[1]["text"] == "after failure"
    _agent_send(project, "after stop")
    view_chat.post("/api/v1/chat/stop", {"channel": "main"}, project.dir)
    gates[1].set()
    _until(lambda: len(calls) == 3)
    assert calls[2]["text"] == "after stop"
    gates[2].set()
    _wait_idle(project)


def test_cancel_removes_a_queued_message(project, monkeypatch):
    calls, gates = _queue_rig(project, monkeypatch)
    _agent_send(project, "one")
    _until(lambda: len(calls) == 1)
    a = _agent_send(project, "gone")
    _agent_send(project, "kept")
    out = view_chat.post("/api/v1/chat/dequeue", {"channel": "main", "id": a["id"]}, project.dir)
    assert out["ok"]
    assert [q["text"] for q in _queued(project)] == ["kept"]
    rows, _ = netloom.read_chat_tail(project.dir)
    assert "gone" not in [r["text"] for r in rows]
    gates[0].set()
    _until(lambda: len(calls) == 2)
    assert calls[1]["text"] == "kept"
    assert "gone" not in [m["content"] for m in calls[1]["history"]]
    gates[1].set()
    _wait_idle(project)


def test_cancel_of_a_message_that_is_not_queued_is_a_4xx_and_changes_nothing(project, monkeypatch):
    calls, gates = _queue_rig(project, monkeypatch)
    first = _agent_send(project, "one")
    _until(lambda: len(calls) == 1)
    q = _agent_send(project, "two")
    before = open(os.path.join(project.dir, ".netloom", "chat.jsonl")).read()
    for ident in (first["id"], "deadbeef"):
        with pytest.raises(view_chat.ChatError) as e:
            view_chat.post("/api/v1/chat/dequeue", {"channel": "main", "id": ident}, project.dir)
        assert 400 <= e.value.code < 500
    assert open(os.path.join(project.dir, ".netloom", "chat.jsonl")).read() == before
    view_chat.post("/api/v1/chat/dequeue", {"channel": "main", "id": q["id"]}, project.dir)
    with pytest.raises(view_chat.ChatError) as e:           # already cancelled
        view_chat.post("/api/v1/chat/dequeue", {"channel": "main", "id": q["id"]}, project.dir)
    assert 400 <= e.value.code < 500
    gates[0].set()
    _wait_idle(project)


def test_queue_works_in_a_thread_channel(project, monkeypatch):
    calls, gates = _queue_rig(project, monkeypatch)
    _agent_send(project, "one", channel="0a1b2c3d")
    _until(lambda: len(calls) == 1)
    _agent_send(project, "two", channel="0a1b2c3d")
    assert [q["text"] for q in _queued(project, "0a1b2c3d")] == ["two"]
    assert _queued(project) == []
    gates[0].set()
    _until(lambda: len(calls) == 2)
    gates[1].set()
    _wait_idle(project, "0a1b2c3d")


def test_turn_end_racing_with_sends_never_strands_a_queued_message(project, monkeypatch):
    import threading
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    ran = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda p, text, *a, **k: ran.append(text))
    n = 40
    threads = [threading.Thread(target=_agent_send, args=(project, "m%d" % i)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    _until(lambda: len(ran) == n and not view_chat.state(project.dir)["busy"])
    assert _queued(project) == [] and sorted(ran) == sorted("m%d" % i for i in range(n))


def test_idle_agent_send_is_unchanged_and_hermes_ignores_busy(project, monkeypatch):
    started = _capture_turns(monkeypatch)
    out = _agent_send(project, "idle")
    assert not out.get("queued") and len(started) == 1
    rows, _ = netloom.read_chat_tail(project.dir)
    assert "status" not in rows[-1] and _queued(project) == []
    monkeypatch.setattr(netloom, "agent_turn_busy", lambda *a: True)
    view_chat.send(project.dir, {"text": "to hermes", "mode": "hermes"})
    assert len(project.dispatched) == 1 and len(started) == 1 and _queued(project) == []


# ---- steer: a send that stops the running turn and goes next ---------------- #

def test_steer_on_a_busy_channel_stops_the_turn_and_runs_next(project, monkeypatch):
    calls, gates = _queue_rig(project, monkeypatch)
    stops = []
    real_stop = netloom.agent_turn_stop
    monkeypatch.setattr(netloom, "agent_turn_stop", lambda *a: (stops.append(a), real_stop(*a)))
    _agent_send(project, "one")
    _until(lambda: len(calls) == 1)
    netloom.chat_append(project.dir, "partial work", None, channel="main", role="agent")
    out = _agent_send(project, "go left", steer=True)
    assert out["ok"] and len(stops) == 1 and stops[0][1] == "main"
    assert len(calls) == 1
    gates[0].set()
    _until(lambda: len(calls) == 2)
    assert calls[1]["text"] == "go left" and calls[1]["id"] == out["id"]
    assert [m["content"] for m in calls[1]["history"]].count("go left") == 0
    assert "partial work" in [m["content"] for m in calls[1]["history"]]
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r["text"] for r in rows if r["role"] in ("user", "agent")] == ["one", "partial work", "go left"]
    assert all("steer" not in r and not r.get("status") for r in rows)
    gates[1].set()
    _wait_idle(project)


def test_steer_goes_before_queued_messages_which_keep_their_order(project, monkeypatch):
    calls, gates = _queue_rig(project, monkeypatch)
    _agent_send(project, "one")
    _until(lambda: len(calls) == 1)
    _agent_send(project, "two")
    _agent_send(project, "three")
    _agent_send(project, "steer me", steer=True)
    assert [q["text"] for q in _queued(project)] == ["steer me", "two", "three"]
    for n, expect in enumerate(["steer me", "two", "three"], start=2):
        gates[n - 2].set()
        _until(lambda: len(calls) == n)
        assert calls[n - 1]["text"] == expect
    gates[3].set()
    _wait_idle(project)
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r["text"] for r in rows if r["role"] == "user"] == ["one", "steer me", "two", "three"]
    assert _queued(project) == []


def test_steer_on_an_idle_channel_is_a_normal_send(project, monkeypatch):
    started = _capture_turns(monkeypatch)
    stops = []
    monkeypatch.setattr(netloom, "agent_turn_stop", lambda *a: stops.append(a))
    out = _agent_send(project, "idle steer", steer=True)
    assert out["ok"] and not out.get("queued") and len(started) == 1 and not stops
    rows, _ = netloom.read_chat_tail(project.dir)
    assert "status" not in rows[-1] and "steer" not in rows[-1] and _queued(project) == []


def _chan(root, cid):
    return {c["id"]: c for c in netloom.list_channels(root)}[cid]


def _put(root, cid, rows):
    os.makedirs(os.path.dirname(netloom.chat_path(root, cid)), exist_ok=True)
    with open(netloom.chat_path(root, cid), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def test_channel_name_fallbacks(tmp_path):
    import chat_threads
    root = str(tmp_path)
    _put(root, "0a1b2c3d", [{"role": "user", "text": "  one two three four five six seven eight", "ts": 5}])
    _put(root, "0a1b2c3e", [{"role": "user", "text": "short ask", "ts": 5}])
    _put(root, "0a1b2c3f", [{"role": "user", "text": "  \n ", "ts": 5}])
    _put(root, "0a1b2c40", [{"role": "assistant", "text": "hello", "ts": 5}])
    _put(root, "0a1b2c41", [])
    _put(root, "0a1b2c42", [{"role": "user", "text": "derived", "ts": 5}])
    chat_threads.write(root, "0a1b2c42", name="Stored")
    long_name = _chan(root, "0a1b2c3d")["name"]
    assert long_name.startswith("one two three four five six") and "seven" not in long_name
    assert long_name != "one two three four five six"
    assert _chan(root, "0a1b2c3e")["name"] == "short ask"
    for cid in ("0a1b2c3f", "0a1b2c40", "0a1b2c41"):
        assert _chan(root, cid)["name"] == "New chat"
    assert _chan(root, "0a1b2c42")["name"] == "Stored"
    assert _chan(root, "main")["name"] == "Main chat"
    chat_threads.write(root, "main", name="Home")
    assert _chan(root, "main")["name"] == "Home"


def test_channel_new_fields_and_no_rewrite(tmp_path):
    import chat_threads
    root = str(tmp_path)
    rows = [{"role": "user", "text": "q", "ts": 1},
            {"role": "assistant", "text": "a", "ts": 9,
             "usage": {"input_tokens": 10, "output_tokens": 5}}]
    rows += [{"role": "user", "text": "m%d" % i, "ts": 10 + i} for i in range(250)]
    _put(root, "0a1b2c3d", rows)
    _put(root, "0a1b2c3e", [])
    chat_threads.write(root, "0a1b2c3d", archived=True)
    paths = (netloom.chat_path(root, "0a1b2c3d"), netloom.chat_path(root, "0a1b2c3e"),
             chat_threads.sidecar_path(root, "0a1b2c3d"))

    def snap():
        return {p: (open(p).read(), os.stat(p).st_mtime_ns) for p in paths}
    before = snap()
    c = _chan(root, "0a1b2c3d")
    assert c["messages"] == 252 and c["count"] == 200
    assert c["last_activity"] == c["updated"] and str(c["last_activity"]) == "259"
    assert c["tokens"] == 15 and c["archived"] is True
    assert {"id", "label", "scope", "last"} <= set(c)
    e = _chan(root, "0a1b2c3e")
    assert (e["messages"], e["tokens"], e["last_activity"], e["archived"]) == (0, 0, None, False)
    assert _chan(root, "main")["archived"] is False
    assert snap() == before


# ---- rename / archive / delete of a thread ----------------------------------

def _thread_files(root, cid):
    import chat_threads
    return (netloom.chat_path(root, cid), chat_threads.sidecar_path(root, cid),
            view_chat._attach_dir(root, cid))


def _make_thread(root, cid="0a1b2c3d"):
    _put(root, cid, [{"role": "user", "text": "first words of the ask", "ts": 1}])
    paths = _thread_files(root, cid)
    with open(paths[1], "w") as fh:
        fh.write("{}")
    os.makedirs(paths[2])
    with open(os.path.join(paths[2], "a.png"), "wb") as fh:
        fh.write(b"x")
    return paths


def _listed(root, cid):
    return next((c for c in view_chat.state(root)["channels"] if c["id"] == cid), None)


def test_rename_persists_trims_cuts_and_clears(project):
    _make_thread(project.dir)
    out = view_chat.post("/api/v1/chat/rename", {"channel": "0a1b2c3d", "name": "  Power stage  "}, project.dir)
    assert out["ok"] and out["name"] == "Power stage"
    assert _listed(project.dir, "0a1b2c3d")["name"] == "Power stage"
    out = view_chat.post("/api/v1/chat/rename", {"channel": "0a1b2c3d", "name": "x" * 200}, project.dir)
    assert out["name"] == "x" * 80
    out = view_chat.post("/api/v1/chat/rename", {"channel": "0a1b2c3d", "name": "  \n "}, project.dir)
    assert out["name"] == "first words of the ask"
    assert _listed(project.dir, "0a1b2c3d")["name"] == "first words of the ask"


def test_rename_main_and_bad_name(project):
    out = view_chat.post("/api/v1/chat/rename", {"channel": "main", "name": "Home"}, project.dir)
    assert out["name"] == "Home" and _listed(project.dir, "main")["name"] == "Home"
    _make_thread(project.dir)
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/rename", {"channel": "0a1b2c3d", "name": 5}, project.dir)
    assert e.value.code == 400


def test_archive_and_unarchive_keep_the_transcript(project):
    paths = _make_thread(project.dir)
    before = open(paths[0]).read()
    out = view_chat.post("/api/v1/chat/archive", {"channel": "0a1b2c3d", "archived": True}, project.dir)
    assert out["ok"] and out["archived"] is True
    assert _listed(project.dir, "0a1b2c3d")["archived"] is True
    assert open(paths[0]).read() == before
    view_chat.post("/api/v1/chat/archive", {"channel": "0a1b2c3d", "archived": False}, project.dir)
    assert _listed(project.dir, "0a1b2c3d")["archived"] is False


@pytest.mark.parametrize("bad", ["yes", 1, None, "true"])
def test_archive_needs_a_boolean_and_refuses_main(project, bad):
    _make_thread(project.dir)
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/archive", {"channel": "0a1b2c3d", "archived": bad}, project.dir)
    assert e.value.code == 400
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/archive", {"channel": "main", "archived": True}, project.dir)
    assert e.value.code == 400


def test_delete_removes_transcript_sidecar_and_attachments(project):
    paths = _make_thread(project.dir)
    assert view_chat.post("/api/v1/chat/delete", {"channel": "0a1b2c3d"}, project.dir)["ok"]
    assert not any(os.path.exists(p) for p in paths)
    assert _listed(project.dir, "0a1b2c3d") is None


def test_delete_refuses_main(project):
    netloom.chat_append(project.dir, "hi", "m1", channel="main", role="user")
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/delete", {"channel": "main"}, project.dir)
    assert e.value.code == 400
    assert os.path.exists(netloom.chat_path(project.dir, "main"))


def _busy_refusal(project):
    paths = _make_thread(project.dir)
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/delete", {"channel": "0a1b2c3d"}, project.dir)
    assert e.value.code == 409
    assert all(os.path.exists(p) for p in paths)


def test_delete_refuses_a_running_turn(project, monkeypatch):
    monkeypatch.setattr(netloom, "agent_turn_busy", lambda root, ch: ch == "0a1b2c3d")
    _busy_refusal(project)


@pytest.mark.parametrize("state", ["running", "queued"])
def test_delete_refuses_a_scheduler_slot(project, monkeypatch, state):
    monkeypatch.setattr(netloom, "agent_turn_states", lambda root: {"0a1b2c3d": state})
    _busy_refusal(project)


def test_delete_refuses_queued_rows(project):
    paths = _make_thread(project.dir)
    with open(paths[0], "a") as fh:
        fh.write(json.dumps({"role": "user", "text": "later", "id": "q1", "status": "queued", "ts": 2}) + "\n")
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.post("/api/v1/chat/delete", {"channel": "0a1b2c3d"}, project.dir)
    assert e.value.code == 409
    assert all(os.path.exists(p) for p in paths)


@pytest.mark.parametrize("route,body", [("rename", {"name": "n"}), ("archive", {"archived": True}),
                                         ("delete", {})])
def test_thread_routes_reject_bad_and_unknown_ids(project, route, body):
    for cid, code in (("zz", 400), ("../x", 400), ("0a1b2c3d", 404)):
        with pytest.raises(view_chat.ChatError) as e:
            view_chat.post("/api/v1/chat/" + route, dict(body, channel=cid), project.dir)
        assert e.value.code == code
    assert not os.path.exists(os.path.join(project.dir, "chats"))
    assert not os.path.exists(os.path.join(project.dir, ".netloom"))


# ---- a skill on a chat message ------------------------------------------------ #

def _skill_rig(project, monkeypatch, worker=None):
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker",
                        worker or (lambda *a, **k: calls.append((a, k))))
    return calls


def _poll(check):
    import time
    for _ in range(100):
        if check():
            return True
        time.sleep(0.02)
    return False


def test_send_with_a_skill_stores_it_and_starts_the_turn_with_it(project, monkeypatch):
    calls = _skill_rig(project, monkeypatch)
    view_chat.send(project.dir, {"text": "power only", "mode": "agent", "skill": "review"})
    assert _poll(lambda: calls)
    assert calls[0][1] == {"skill": "review"}
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r.get("skill") for r in rows if r["role"] == "user"] == ["review"]


def test_a_queued_message_keeps_its_skill_until_the_turn_starts(project, monkeypatch):
    import threading
    gate = threading.Event()
    calls = []

    def worker(*a, **k):
        calls.append((a, k))
        if len(calls) == 1:
            gate.wait(10)
    _skill_rig(project, monkeypatch, worker)
    view_chat.send(project.dir, {"text": "first", "mode": "agent"})
    assert _poll(lambda: calls)
    out = view_chat.send(project.dir, {"text": "second", "mode": "agent", "skill": "review"})
    assert out["queued"] is True
    queued = netloom.chat_queue(project.dir, "main")
    assert [(r["text"], r["skill"]) for r in queued] == [("second", "review")]
    gate.set()
    assert _poll(lambda: len(calls) == 2)
    assert calls[0][1] == {} and calls[1][1] == {"skill": "review"}
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r.get("skill") for r in rows if r["role"] == "user"] == [None, "review"]
    assert all(r.get("status") != "queued" for r in rows)


@pytest.mark.parametrize("body,reason", [
    ({"skill": "no-such-skill", "mode": "agent"}, "unknown skill"),
    ({"skill": "../x", "mode": "agent"}, "invalid skill name"),
    ({"skill": "route", "mode": "ask"}, "not available"),
    ({"skill": "review", "mode": "run"}, "in-app agent"),
])
def test_an_unusable_skill_is_refused_before_anything_starts(project, monkeypatch, body, reason):
    calls = _skill_rig(project, monkeypatch)
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.send(project.dir, dict({"text": "go"}, **body))
    assert e.value.code == 400 and reason in str(e.value)
    assert calls == []
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r["role"] for r in rows] == ["agent"]
    assert reason in rows[0]["text"] and not netloom.chat_queue(project.dir, "main")


def test_the_refusal_note_is_not_fed_back_to_the_model(project, monkeypatch):
    import agent_core
    _skill_rig(project, monkeypatch)
    with pytest.raises(view_chat.ChatError):
        view_chat.send(project.dir, {"text": "go", "mode": "agent", "skill": "nope"})
    netloom.chat_append(project.dir, "earlier answer", "a1", role="agent")
    history = agent_core.chat_history(project.dir, "main")
    assert [m["content"] for m in history] == ["earlier answer"]


@pytest.mark.parametrize("text,skill", [
    ("1/2 W", None), ("a/b", ""), ("/review", None), ("go", "")])
def test_without_a_skill_a_send_is_as_before(project, monkeypatch, text, skill):
    calls = _skill_rig(project, monkeypatch)
    body = {"text": text, "mode": "agent"}
    if skill is not None:
        body["skill"] = skill
    view_chat.send(project.dir, body)
    assert _poll(lambda: calls)
    assert calls[0][1] == {}
    rows, _ = netloom.read_chat_tail(project.dir)
    assert [r["role"] for r in rows] == ["user"] and "skill" not in rows[0]


def test_the_worker_puts_the_skill_instructions_into_the_turn(project, monkeypatch):
    import agent_core
    seen = []
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    monkeypatch.setattr(agent_core, "run_agent",
                        lambda project_dir, text, **kw: seen.append(kw.get("skill"))
                        or {"ok": True, "text": "n"})
    netloom._agent_worker(project.dir, "power", "m1", "main", [], "review", True, [],
                          skill="review")
    netloom._agent_worker(project.dir, "power", "m2", "main", [], "review", True, [])
    assert "Review the design read-only" in seen[0] and "Arguments: power" in seen[0]
    assert seen[1] is None


# ---- POST /api/v1/chat/summarize: read-only summary of a thread -----------------

def _thread_with_rows(project, texts):
    channel = "5a5a5a5a"
    for i, text in enumerate(texts):
        netloom.chat_append(project.dir, text, "m%d" % i, channel=channel,
                            role="user" if i % 2 == 0 else "agent")
    return channel


def _fake_model(monkeypatch, reply="- decided X\n- open: Y\n- files: a.kicad_sch", fail=None):
    import agent_core
    seen = []
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))

    def fake(messages, tools, turn=None):
        seen.append(messages)
        if fail:
            raise agent_core.AgentError(fail)
        return {"role": "assistant", "content": reply}
    monkeypatch.setattr(agent_core, "chat_complete", fake)
    return seen


def _snapshot(root):
    out = dict()
    for base, _dirs, files in os.walk(root):
        for name in files:
            p = os.path.join(base, name)
            with open(p, "rb") as fh:
                out[p] = (fh.read(), os.stat(p).st_mtime_ns)
    return out


def test_summarize_returns_the_model_reply_and_prompts_for_the_three_topics(project, monkeypatch):
    channel = _thread_with_rows(project, ["please route LED_A on rc_led.kicad_sch", "done, routed"])
    seen = _fake_model(monkeypatch)
    out = view_chat.post("/api/v1/chat/summarize", dict(channel=channel), project.dir)
    assert out == dict(ok=True, summary="- decided X\n- open: Y\n- files: a.kicad_sch")
    prompt = " ".join(str(m["content"]) for m in seen[0]).lower()
    assert "decisions" in prompt and "open points" in prompt and "files touched" in prompt
    assert "please route led_a on rc_led.kicad_sch" in prompt and "done, routed" in prompt


def test_summarize_leaves_every_file_untouched(project, monkeypatch):
    channel = _thread_with_rows(project, ["hello", "hi there"])
    _fake_model(monkeypatch)
    before = _snapshot(project.dir)
    view_chat.summarize(project.dir, dict(channel=channel))
    assert _snapshot(project.dir) == before


def test_summarize_without_an_agent_is_503(project):
    channel = _thread_with_rows(project, ["hello"])
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.summarize(project.dir, dict(channel=channel))
    assert err.value.code == 503 and "not available" in str(err.value)


def test_summarize_model_failure_is_502(project, monkeypatch):
    channel = _thread_with_rows(project, ["hello"])
    _fake_model(monkeypatch, fail="boom")
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.summarize(project.dir, dict(channel=channel))
    assert err.value.code == 502 and "boom" in str(err.value)


def test_summarize_blank_model_reply_is_502(project, monkeypatch):
    channel = _thread_with_rows(project, ["hello"])
    _fake_model(monkeypatch, reply="  ")
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.summarize(project.dir, dict(channel=channel))
    assert err.value.code == 502


def test_summarize_unknown_thread_is_404_and_creates_nothing(project, monkeypatch):
    seen = _fake_model(monkeypatch)
    before = _snapshot(project.dir)
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.summarize(project.dir, dict(channel="deadbeef"))
    assert err.value.code == 404 and not seen
    assert _snapshot(project.dir) == before


def test_summarize_empty_thread_does_not_call_the_model(project, monkeypatch):
    seen = _fake_model(monkeypatch)
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.summarize(project.dir, dict(channel="main"))
    assert err.value.code == 400 and "empty" in str(err.value) and not seen


def test_summarize_bounds_a_very_long_thread_to_its_recent_part(project, monkeypatch):
    channel = _thread_with_rows(project, ["OLDEST-MARK " + "x" * 50000, "NEWEST-MARK"])
    seen = _fake_model(monkeypatch)
    view_chat.summarize(project.dir, dict(channel=channel))
    prompt = " ".join(str(m["content"]) for m in seen[0])
    assert "NEWEST-MARK" in prompt and len(prompt) < 40000


# ---- the view the user sees (view.current) ---------------------------------- #

VIEW = {"file": "rc_led.kicad_sch", "kind": "schematic", "area": [10, 20, 110, 90],
        "zoom": 1.5, "selection": ["R1"]}


def test_agent_send_stores_the_view_on_the_turns_message(project, monkeypatch):
    for mode in ("agent", "ask"):
        _, row = _send_agent(project, monkeypatch, {"mode": mode, "view": VIEW})
        assert row["view"] == {"file": "rc_led.kicad_sch", "kind": "schematic",
                               "area": [10.0, 20.0, 110.0, 90.0], "zoom": 1.5,
                               "selection": ["R1"]}


@pytest.mark.parametrize("view", [None, "x", {"kind": "pcb"}, dict(VIEW, kind="foo"),
                                  dict(VIEW, file="../x.kicad_sch"), dict(VIEW, zoom=-1),
                                  dict(VIEW, area=[1, 2])])
def test_a_missing_or_malformed_view_is_dropped_and_the_send_succeeds(project, monkeypatch, view):
    body = {} if view is None else {"view": view}
    calls, row = _send_agent(project, monkeypatch, body)
    assert calls and "view" not in row


def test_a_queued_message_keeps_its_own_view_and_a_later_one_has_none(project, monkeypatch):
    import edit_session
    import view_current
    calls, gates = _queue_rig(project, monkeypatch)
    _agent_send(project, "one")
    _until(lambda: len(calls) == 1)
    two = _agent_send(project, "two", view=VIEW)
    three = _agent_send(project, "three")
    gates[0].set()
    _until(lambda: len(calls) == 2)
    assert calls[1]["id"] == two["id"]
    with edit_session.turn_context("main", two["id"]):
        assert view_current.stored_view(project.dir)["selection"] == ["R1"]
    gates[1].set()
    _until(lambda: len(calls) == 3)
    with edit_session.turn_context("main", three["id"]):
        assert view_current.stored_view(project.dir) is None
    gates[2].set()
    _wait_idle(project)


# ---- plan mode, and Hermes by the settings ---------------------------------- #

def test_plan_mode_starts_a_read_only_turn_and_stores_the_steps_of_its_answer(project, monkeypatch):
    import agent_core
    import agent_plan
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    answer = ("I would route it in two passes.\n\n## Plan steps\n"
              "1. **Check** the board state\n2. Route the power nets\n3) Run DRC\n\nSay go.")

    def worker(*a, **kw):
        calls.append(a)
        return {"ok": True, "text": answer}
    monkeypatch.setattr(netloom, "_agent_worker", worker)
    out = view_chat.send(project.dir, {"text": "route the board", "mode": "plan", "apply_mode": "all"})
    assert out["mode"] == "plan"
    _wait_for(calls)
    assert calls[0][1].startswith("[Plan mode]") and calls[0][1].endswith("Request: route the board")
    assert calls[0][6] is True and calls[0][5] == "review"            # read-only, nothing applied
    assert "plan.update" in calls[0][1] and "blocks" in calls[0][1]   # the brief asks for blocks and part roles
    rows, _ = netloom.read_chat_tail(project.dir)                     # the transcript keeps the user's words
    assert any(r.get("role") == "user" and r.get("text") == "route the board" and r.get("plan_mode") is True
               for r in rows)
    assert any(r.get("plan_mode") for r in view_chat.state(project.dir)["rows"])   # the chat shows the plan on this run
    import time
    for _ in range(300):                                              # the steps are stored at the turn's end
        if agent_plan.load_plan(project.dir).get("steps"):
            break
        time.sleep(0.01)
    assert agent_plan.load_plan(project.dir)["steps"] == [
        {"text": "Check the board state", "status": "waiting"},
        {"text": "Route the power nets", "status": "waiting"},
        {"text": "Run DRC", "status": "waiting"}]


def test_plan_steps_reads_only_the_list_under_the_last_heading():
    assert view_chat.plan_steps("no list here") == []
    assert view_chat.plan_steps("1. not a plan\n2. either") == []
    text = "Plan steps\n- a\n\n**Plan steps:**\n- one\n- two\nDone.\n- not a step"
    assert view_chat.plan_steps(text) == ["one", "two"]
    assert len(view_chat.plan_steps("Plan steps\n" + "\n".join("%d. s" % i for i in range(1, 60)))) == view_chat.PLAN_STEPS_MAX


def test_hermes_takes_every_message_when_the_settings_name_it(project, monkeypatch):
    import agent_core
    import settings_store
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "test-model"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a, **kw: calls.append(a))
    assert view_chat.state(project.dir)["modes"]["backend"] == "agent"
    settings_store.write({"backend": "hermes"})
    assert view_chat.state(project.dir)["modes"]["backend"] == "hermes"
    for mode in ("agent", "ask", "plan"):
        assert view_chat.send(project.dir, {"text": "for hermes", "mode": mode})["mode"] == "hermes"
    assert calls == [] and len(project.dispatched) == 3


# --- subscription quota in the thread -----------------------------------

FAR = 4102444800


def _quota_rig(monkeypatch, harness, readings):
    import agent_claude
    import agent_codex
    import settings_store
    settings_store.write({"harness": harness})
    monkeypatch.setattr(agent_codex, "login",
                        lambda fresh=False: {"logged_in": True, "method": "chatgpt"})
    monkeypatch.setattr(agent_codex, "limits", lambda: list(readings))
    monkeypatch.setattr(agent_claude, "QUOTA", {r["window"]: r for r in readings})


def test_state_carries_codex_limits_before_any_turn(project, monkeypatch):
    readings = [{"window": "five_hour", "used": 12, "resets_at": FAR, "read_at": 5},
                {"window": "seven_day", "used": 34, "resets_at": FAR, "read_at": 5}]
    _quota_rig(monkeypatch, "codex", readings)
    assert view_chat.state(project.dir)["thread"]["quota"] == readings


def test_codex_without_windows_has_no_quota_key(project, monkeypatch):
    _quota_rig(monkeypatch, "codex", [])
    assert "quota" not in view_chat.state(project.dir)["thread"]


def test_a_failing_codex_limits_call_does_not_break_the_state(project, monkeypatch):
    import agent_codex
    _quota_rig(monkeypatch, "codex", [])

    def boom():
        raise RuntimeError("app-server fell over")
    monkeypatch.setattr(agent_codex, "limits", boom)
    assert "quota" not in view_chat.state(project.dir)["thread"]


def test_native_harness_shows_no_quota_even_with_readings(project, monkeypatch):
    _quota_rig(monkeypatch, "native",
               [{"window": "five_hour", "used": 12, "resets_at": FAR, "read_at": 5}])
    assert "quota" not in view_chat.state(project.dir)["thread"]

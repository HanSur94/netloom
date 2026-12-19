"""agent.ask: a question with options and a recommendation, as a workflow gate."""

import asyncio
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import netloom  # noqa: E402
import settings_store  # noqa: E402
import view_chat  # noqa: E402

OPTIONS = [{"id": "ldo", "label": "LDO AMS1117", "why": "cheap, simple"},
           {"id": "buck", "label": "Buck TPS62130", "why": "efficient, bigger"}]
ARGS = {"question": "Which 3V3 regulator?", "options": OPTIONS, "recommended": "ldo"}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings" / "s.json"))


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "ask"
    p.mkdir()
    return str(p)


def gate_path(p):
    return os.path.join(p, ".netloom", "workflow", "gate.json")


def log_lines(p):
    try:
        with open(os.path.join(p, ".netloom", "activity.jsonl"), encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]
    except OSError:
        return []


def test_schema_has_required_params():
    fn = next(t["function"] for t in ac.tool_schemas()
              if t["function"]["name"] == "agent.ask")
    assert set(fn["parameters"]["required"]) == {"question", "options", "recommended"}
    item = fn["parameters"]["properties"]["options"]["items"]
    assert set(item["required"]) == {"id", "label", "why"}


@pytest.mark.parametrize("patch", [
    {"question": " "},
    {"options": OPTIONS[:1]},
    {"options": [OPTIONS[0], dict(OPTIONS[1], id="ldo")]},
    {"options": [OPTIONS[0], dict(OPTIONS[1], id="")]},
    {"recommended": "nope"},
    {"options": "x"},
])
def test_invalid_calls_are_errors_and_write_nothing(proj, patch):
    out = ac.execute_tool(proj, "agent.ask", dict(ARGS, **patch))
    assert out["ok"] is False
    assert not os.path.exists(gate_path(proj))
    assert log_lines(proj) == []


def test_ask_mode_writes_gate_and_waits(proj):
    out = ac.execute_tool(proj, "agent.ask", ARGS)
    assert out["ok"] is True and out["status"] == "waiting"
    with open(gate_path(proj), encoding="utf-8") as fh:
        gate = json.load(fh)
    assert gate["id"] == out["gate_id"]
    assert gate["kind"] == "agent_question"
    assert gate["options"] == OPTIONS and gate["recommended"] == "ldo"
    assert gate["choices"] == ["ldo", "buck"]
    second = ac.execute_tool(proj, "agent.ask", ARGS)
    assert second["gate_id"] != out["gate_id"]


def test_gate_shows_in_chat_state_with_readable_question(proj):
    ac.execute_tool(proj, "agent.ask", ARGS)
    gate = view_chat.state(proj)["gate"]
    assert gate["answered"] is False and gate["choices"] == ["ldo", "buck"]
    q = gate["question"]
    assert "Which 3V3 regulator?" in q
    assert "LDO AMS1117" in q and "cheap, simple" in q and "TPS62130" in q
    rec = [ln for ln in q.splitlines() if "recommended" in ln.lower()]
    assert len(rec) == 1 and "ldo" in rec[0].lower()


def test_chat_state_gate_carries_structured_question_and_answer(proj):
    ac.execute_tool(proj, "agent.ask", ARGS)
    gate = view_chat.state(proj)["gate"]
    assert gate["asked"] == "Which 3V3 regulator?"
    assert gate["options"] == OPTIONS and gate["recommended"] == "ldo"
    assert "answer" not in gate
    view_chat.answer(proj, {"id": gate["id"], "choice": "buck", "comment": "need 2A"})
    done = view_chat.state(proj)["gate"]
    assert done["answered"] is True
    assert done["answer"] == {"choice": "buck", "comment": "need 2A"}


def test_board_run_gate_gets_no_option_fields(proj):
    os.makedirs(os.path.dirname(gate_path(proj)))
    with open(gate_path(proj), "w") as fh:
        json.dump({"id": "g1", "kind": "plan_approval", "question": "ok?",
                   "choices": ["approve", "revise"], "stage": "plan"}, fh)
    gate = view_chat.state(proj)["gate"]
    assert not {"asked", "options", "recommended", "answer"} & set(gate)
    assert gate["choices"] == ["approve", "revise"] and gate["stage"] == "plan"


def test_overwriting_an_open_gate_is_logged(proj):
    os.makedirs(os.path.dirname(gate_path(proj)))
    with open(gate_path(proj), "w") as fh:
        json.dump({"id": "old1", "kind": "plan_approval", "question": "ok?",
                   "choices": ["approve"]}, fh)
    ac.execute_tool(proj, "agent.ask", ARGS)
    lines = log_lines(proj)
    assert len(lines) == 1 and "old1" in json.dumps(lines[0])


def test_answered_gate_is_not_logged_as_overwritten(proj):
    out = ac.execute_tool(proj, "agent.ask", ARGS)
    with open(os.path.join(proj, ".netloom", "workflow", "answer.json"), "w") as fh:
        json.dump({"id": out["gate_id"], "choice": "ldo"}, fh)
    ac.execute_tool(proj, "agent.ask", ARGS)
    assert log_lines(proj) == []


def test_auto_mode_returns_recommendation_without_gate(proj):
    settings_store.write({"questions": "auto"})
    os.makedirs(os.path.dirname(gate_path(proj)))
    with open(gate_path(proj), "w") as fh:
        fh.write('{"id": "keep"}')
    out = ac.execute_tool(proj, "agent.ask", ARGS)
    assert out["ok"] is True and out.get("status") != "waiting"
    assert out["auto"] is True
    assert out["chosen"] == {"id": "ldo", "label": "LDO AMS1117"}
    with open(gate_path(proj)) as fh:
        assert fh.read() == '{"id": "keep"}'
    lines = log_lines(proj)
    assert len(lines) == 1
    text = json.dumps(lines[0])
    assert "Which 3V3 regulator?" in text and "LDO AMS1117" in text


def test_settings_questions():
    assert settings_store.public()["questions"] == "ask"
    assert settings_store.write({"questions": "auto"})["questions"] == "auto"
    with pytest.raises(ValueError):
        settings_store.write({"questions": "sometimes"})
    assert settings_store.public()["questions"] == "auto"


def test_prompt_rule(proj):
    p = ac.system_prompt(proj)
    assert "agent.ask" in p and "recommended" in p
    assert "layers" in p and "style" in p


def test_mcp_server_exposes_and_runs_ask(proj):
    pytest.importorskip("fastmcp")
    import mcp_server
    from fastmcp import Client

    async def run(**kw):
        async with Client(mcp_server.build(proj, **kw)) as client:
            names = {t.name for t in await client.list_tools()}
            out = await client.call_tool("agent.ask", ARGS)
            return names, json.loads(out.content[0].text)
    names, out = asyncio.run(run(no_apply=True))
    assert "agent.ask" in names and out["status"] == "waiting"
    assert os.path.exists(gate_path(proj))
    settings_store.write({"questions": "auto"})
    _, out = asyncio.run(run(no_apply=True))
    assert out["auto"] is True


# --- the turn stops on a question and continues after the answer ------------

def ask_call(call_id="c1", args=ARGS):
    return {"id": call_id, "type": "function",
            "function": {"name": "agent_ask", "arguments": json.dumps(args)}}


def scripted(monkeypatch, replies):
    """chat_complete returns the given messages in turn and records what it saw."""
    seen = []

    def fake(messages, tools, turn=None):     # the worker passes its turn snapshot
        seen.append([dict(m) for m in messages])
        return replies[len(seen) - 1]
    monkeypatch.setattr(ac, "chat_complete", fake)
    return seen


def transcript(p, channel="main"):
    rows, _ = netloom.read_chat_tail(p, channel=channel)
    return rows


def agent_rows(p):
    return [r["text"] for r in transcript(p) if r["role"] == "agent"]


def wait_for(cond, tries=250):
    for _ in range(tries):
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


def answer_json(p):
    try:
        with open(os.path.join(p, ".netloom", "workflow", "answer.json"), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def test_native_loop_ends_waiting_and_runs_nothing_after_the_question(proj, monkeypatch):
    seen = scripted(monkeypatch, [{"content": "", "tool_calls": [
        ask_call(), {"id": "c2", "type": "function",
                     "function": {"name": "run_bom", "arguments": "{}"}}]}])
    ran = []
    real = ac.execute_tool
    monkeypatch.setattr(ac, "execute_tool",
                        lambda p, n, a, **k: ran.append(n) or real(p, n, a, **k))
    lines = []
    out = ac.run_agent(proj, "power this from USB-C", emit=lines.append,
                       auto_apply_small=True)
    assert out["ok"] is True and out["status"] == "waiting"
    assert out["gate_id"] == view_chat.state(proj)["gate"]["id"]
    assert len(seen) == 1 and ran == ["agent.ask"]
    assert not any("agent stopped" in x or "step budget" in x for x in lines)
    question = [x for x in lines if "Which 3V3 regulator?" in x
                and not x.startswith(("→", "  {"))]
    assert len(question) == 1 and "LDO AMS1117" in question[0]
    assert "cheap, simple" in question[0] and "recommended" in question[0]
    with open(gate_path(proj), encoding="utf-8") as fh:
        gate = json.load(fh)
    assert gate["channel"] == "main" and gate["auto_apply"] is True


def test_the_question_reaches_the_next_round_as_history(proj):
    netloom.chat_append(proj, "power this from USB-C", "m1", role="user")
    out = ac.execute_tool(proj, "agent.ask", ARGS)
    ac.announce_question(proj, out["gate_id"], "main", False,
                         lambda line: netloom.chat_append(proj, line, "m2", role="agent"))
    hist = ac.chat_history(proj, "main", "buck")
    assert hist[-1]["role"] == "assistant" and "Which 3V3 regulator?" in hist[-1]["content"]


def test_the_gate_is_open_when_the_question_row_is_emitted(proj):
    out = ac.execute_tool(proj, "agent.ask", ARGS)
    seen = []

    def emit(line):
        seen.append((line, view_chat.state(proj)["gate"]))
        netloom.chat_append(proj, line, "m2", role="agent")
    ac.announce_question(proj, out["gate_id"], "main", False, emit)
    (line, gate), = seen
    assert "Which 3V3 regulator?" in line
    assert gate["id"] == out["gate_id"] and gate["kind"] == "agent_question"
    assert gate["answered"] is False


def test_auto_mode_keeps_going_after_the_question(proj, monkeypatch):
    settings_store.write({"questions": "auto"})
    seen = scripted(monkeypatch, [{"content": "", "tool_calls": [ask_call()]},
                                  {"content": "done"}])
    out = ac.run_agent(proj, "power this from USB-C", emit=lambda line: None)
    assert out["ok"] is True and out.get("status") != "waiting" and out["text"] == "done"
    assert len(seen) == 2 and not os.path.exists(gate_path(proj))


def test_end_to_end_answer_starts_round_two(proj, monkeypatch):
    monkeypatch.setattr(ac, "llm_config", lambda: ("http://x", "k", "m"))
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: None)
    seen = scripted(monkeypatch, [{"content": "", "tool_calls": [ask_call()]},
                                  {"content": "ok, buck it is"}])
    view_chat.send(proj, {"text": "power this from USB-C", "mode": "agent"})
    def open_question():
        g = view_chat.state(proj)["gate"]
        return g if g and g["kind"] == "agent_question" and not g["answered"] else None
    wait_for(open_question)       # the "→ agent.ask" step row can precede the gate
    gate = open_question()
    assert view_chat.answer(proj, {"id": gate["id"], "choice": "buck"}) == {"ok": True}
    wait_for(lambda: len(seen) == 2 and "ok, buck it is" in agent_rows(proj))
    msgs = seen[1]
    assert msgs[-1] == {"role": "user", "content": "Buck TPS62130"}
    assert any("Which 3V3 regulator?" in str(m["content"]) for m in msgs[:-1])
    users = [r["text"] for r in transcript(proj) if r["role"] == "user"]
    assert users == ["power this from USB-C", "Buck TPS62130"]


@pytest.fixture
def asked(proj, monkeypatch):
    """A project with an open question asked in channel 0a1b2c3d."""
    monkeypatch.setattr(ac, "llm_config", lambda: ("http://x", "k", "m"))
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: None)
    rounds = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: rounds.append(a))
    out = ac.execute_tool(proj, "agent.ask", ARGS)
    ac.announce_question(proj, out["gate_id"], "0a1b2c3d", True,
                         lambda line: netloom.chat_append(
                             proj, line, "q1", channel="0a1b2c3d", role="agent"))
    return type("A", (), {"dir": proj, "id": out["gate_id"], "rounds": rounds})


def test_answer_adds_user_line_and_one_round_in_the_asking_channel(asked):
    out = view_chat.answer(asked.dir, {"id": asked.id, "choice": "buck", "comment": "need 2A"})
    assert out == {"ok": True}
    assert json.loads(answer_json(asked.dir))["choice"] == "buck"
    wait_for(lambda: asked.rounds)
    assert len(asked.rounds) == 1
    _root, text, _mid, channel, items, mode = asked.rounds[0][:6]
    assert channel == "0a1b2c3d" and mode == "small" and items == []
    assert text.startswith("Buck TPS62130") and "need 2A" in text
    last = transcript(asked.dir, "0a1b2c3d")[-1]
    assert last["role"] == "user" and last["text"] == text
    assert transcript(asked.dir, "main") == []


def test_own_free_text_answer_is_the_user_line_and_the_new_turn(asked):
    out = view_chat.answer(asked.dir, {"id": asked.id, "choice": "",
                                       "comment": "use a battery instead"})
    assert out == {"ok": True}
    ans = json.loads(answer_json(asked.dir))
    assert ans["choice"] == "" and ans["comment"] == "use a battery instead"
    wait_for(lambda: asked.rounds)
    assert asked.rounds[0][1] == "use a battery instead"
    assert transcript(asked.dir, "0a1b2c3d")[-1]["text"] == "use a battery instead"


def test_empty_choice_and_empty_comment_is_a_400(asked):
    for comment in ("", "   "):
        with pytest.raises(view_chat.ChatError) as e:
            view_chat.answer(asked.dir, {"id": asked.id, "choice": "", "comment": comment})
        assert e.value.code == 400
    assert answer_json(asked.dir) is None and asked.rounds == []


def test_empty_choice_is_still_rejected_for_other_gate_kinds(proj):
    os.makedirs(os.path.dirname(gate_path(proj)))
    with open(gate_path(proj), "w") as fh:
        json.dump({"id": "g1", "kind": "plan_approval", "question": "ok?",
                   "choices": ["approve", "revise"]}, fh)
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(proj, {"id": "g1", "choice": "", "comment": "my own"})
    assert e.value.code == 400 and answer_json(proj) is None


def test_stale_or_repeated_answers_change_nothing(asked):
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(asked.dir, {"id": "stale", "choice": "ldo"})
    assert e.value.code == 409 and answer_json(asked.dir) is None
    view_chat.answer(asked.dir, {"id": asked.id, "choice": "ldo"})
    before, rows = answer_json(asked.dir), transcript(asked.dir, "0a1b2c3d")
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(asked.dir, {"id": asked.id, "choice": "buck"})
    assert e.value.code == 409
    assert answer_json(asked.dir) == before and transcript(asked.dir, "0a1b2c3d") == rows
    wait_for(lambda: asked.rounds)
    assert len(asked.rounds) == 1


def test_answer_without_gate_is_rejected_without_a_round(proj, monkeypatch):
    rounds = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: rounds.append(a))
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(proj, {"id": "g1", "choice": "ldo"})
    assert e.value.code == 409 and rounds == []


def test_a_choice_that_is_no_option_is_a_400_without_a_round(asked):
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(asked.dir, {"id": asked.id, "choice": "nuclear"})
    assert e.value.code == 400
    assert answer_json(asked.dir) is None and asked.rounds == []


def test_a_new_message_withdraws_the_open_question(asked):
    view_chat.send(asked.dir, {"text": "never mind, use a battery", "channel": "0a1b2c3d"})
    assert view_chat.state(asked.dir)["gate"] is None
    with pytest.raises(view_chat.ChatError) as e:
        view_chat.answer(asked.dir, {"id": asked.id, "choice": "ldo"})
    assert e.value.code == 409 and asked.rounds == []


def test_other_gate_kinds_only_write_answer_json(proj, monkeypatch):
    rounds = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: rounds.append(a))
    os.makedirs(os.path.dirname(gate_path(proj)))
    with open(gate_path(proj), "w") as fh:
        json.dump({"id": "g1", "kind": "plan_approval", "question": "ok?",
                   "choices": ["approve", "revise"]}, fh)
    view_chat.answer(proj, {"id": "g1", "choice": "approve"})
    assert answer_json(proj) and rounds == [] and transcript(proj) == []


def test_answer_without_an_agent_is_kept_and_explained(asked, monkeypatch):
    monkeypatch.setattr(ac, "llm_config", lambda: None)
    assert view_chat.answer(asked.dir, {"id": asked.id, "choice": "ldo"}) == {"ok": True}
    rows = transcript(asked.dir, "0a1b2c3d")
    assert rows[-2]["role"] == "user" and rows[-2]["text"] == "LDO AMS1117"
    assert rows[-1]["role"] == "agent" and "no agent" in rows[-1]["text"].lower()
    assert asked.rounds == [] and answer_json(asked.dir)


# ---- view.current in an ask turn ------------------------------------------- #

def _ask_turn_with_view(proj, monkeypatch, view):
    import shutil
    import view_pcb
    shutil.copy(os.path.join(ROOT, "tests", "fixtures", "view", "two_resistors.kicad_pcb"), proj)
    netloom.chat_append(proj, "what is this?", "m1", channel="main", role="user",
                        extra={"view": view} if view else None)
    monkeypatch.setattr(view_pcb, "render", lambda doc, doc_plan: b"\x89PNG fake")
    call = {"id": "v1", "type": "function",
            "function": {"name": "view_current", "arguments": "{}"}}
    seen = scripted(monkeypatch, [{"content": "", "tool_calls": [call]},
                                  {"content": "that is R1"}])
    out = ac.run_agent(proj, "what is this?", msg_id="m1", ask=True, emit=lambda line: None)
    assert out["ok"] is True
    return seen


def test_ask_turn_may_call_view_current_and_gets_the_image(proj, monkeypatch):
    view = {"file": "two_resistors.kicad_pcb", "kind": "pcb", "area": [0, 0, 20, 20],
            "zoom": 2, "selection": ["R1"]}
    seen = _ask_turn_with_view(proj, monkeypatch, view)
    result = json.loads([m for m in seen[1] if m["role"] == "tool"][0]["content"])
    assert result["ok"] is True and "R1" in result["caption"]
    assert any(isinstance(m.get("content"), list)
               and any(p.get("type") == "image_url" for p in m["content"])
               for m in seen[1] if m["role"] == "user")


def test_ask_turn_without_view_state_gets_the_text_error(proj, monkeypatch):
    seen = _ask_turn_with_view(proj, monkeypatch, None)
    result = json.loads([m for m in seen[1] if m["role"] == "tool"][0]["content"])
    assert result["ok"] is False and "view.pcb" in result["error"]
    assert not any(isinstance(m.get("content"), list) for m in seen[1])

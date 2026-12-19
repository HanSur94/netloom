"""Parallel agent turns: 3 per project, a queue, one per thread, re-run, tagging."""
import json
import os
import shutil
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import activity  # noqa: E402
import agent_core as ac  # noqa: E402
import agent_turns  # noqa: E402
import edit_session as es  # noqa: E402
import netloom as ev  # noqa: E402
import view_chat  # noqa: E402

SCH = "rc_led.kicad_sch"
R1 = "8aec24ce-166b-56bd-b0f7-01f51b80fd87"
THREADS = ["main", "0000000a", "0000000b", "0000000c"]


@pytest.fixture
def proj(tmp_path):
    folder = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    return folder


def wait(check, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def rig(monkeypatch):
    """a fake agent run that blocks until released, per channel."""
    started, release = [], {}

    def worker(project_dir, text, msg_id, channel, items, apply_mode, ask=False, mentions=None):
        started.append((os.path.basename(project_dir), channel, text))
        release.setdefault((project_dir, channel, text), threading.Event()).wait(5)
        if text == "boom":
            raise RuntimeError("agent run failed")
    monkeypatch.setattr(ev, "_agent_worker", worker)

    def go(project_dir, channel, text="hi"):
        return ev.start_agent_turn(project_dir, text, "aaaa0001", channel, [], "review")

    def free(project_dir, channel, text="hi"):
        release.setdefault((project_dir, channel, text), threading.Event()).set()
    yield type("Rig", (), {"started": started, "go": staticmethod(go), "free": staticmethod(free)})
    for event in release.values():
        event.set()


def test_three_run_the_fourth_waits_and_starts_by_itself(proj, rig):
    assert agent_turns.LIMIT == 3
    gen = ev.agent_turns_generation(proj)
    assert [rig.go(proj, c) for c in THREADS] == ["running"] * 3 + ["queued"]
    assert wait(lambda: len(rig.started) == 3)
    assert ev.agent_turn_states(proj) == {"main": "running", "0000000a": "running",
                                          "0000000b": "running", "0000000c": "queued"}
    assert view_chat.state(proj, "0000000c")["turns"]["0000000c"] == "queued"
    queued_gen = ev.agent_turns_generation(proj)
    assert queued_gen > gen
    time.sleep(0.05)
    assert len(rig.started) == 3                       # the 4th did not begin its run
    rig.free(proj, "0000000a")
    assert wait(lambda: len(rig.started) == 4) and rig.started[3][1] == "0000000c"
    assert wait(lambda: ev.agent_turn_states(proj).get("0000000c") == "running")
    assert ev.agent_turns_generation(proj) > queued_gen
    for channel in THREADS:
        rig.free(proj, channel)
    assert wait(lambda: ev.agent_turn_states(proj) == {})
    assert "turns" in view_chat.state(proj) and view_chat.state(proj)["turns"] == {}


def test_another_project_has_its_own_limit(proj, rig, tmp_path):
    other = str(tmp_path / "other")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), other)
    try:
        for channel in THREADS[:3]:
            rig.go(proj, channel)
        assert rig.go(other, "main") == "running"
        assert wait(lambda: len(rig.started) == 4)
    finally:
        for channel in THREADS:
            rig.free(proj, channel)
        rig.free(other, "main")
        wait(lambda: not ev.agent_turn_states(other))


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_thread_runs_one_turn_at_a_time_and_recovers_from_a_failed_run(proj, rig):
    assert rig.go(proj, "main", "boom") == "running"
    assert rig.go(proj, "main", "second") == "queued"
    assert wait(lambda: len(rig.started) == 1)
    time.sleep(0.05)
    assert len(rig.started) == 1
    rig.free(proj, "main", "boom")                      # the first run raises
    assert wait(lambda: len(rig.started) == 2) and rig.started[1][2] == "second"
    rig.free(proj, "main", "second")
    assert wait(lambda: ev.agent_turn_states(proj) == {})
    assert not ev.agent_turn_busy(proj, "main")


def test_activity_of_one_turn_survives_the_end_of_another():
    activity.publish({"tool": "run.kicad_drc", "label": "running DRC", "channel": "0000000a"})
    activity.clear_row(channel="main")
    assert not activity.latest().get("idle")
    activity.clear_row(channel="0000000a")
    assert activity.latest().get("idle")


# ---- auto-apply holds the lock per edit, and edits are tagged ---------------- #

def script(calls):
    replies = [{"content": "", "tool_calls": [{"id": str(i), "function": {
        "name": name.replace(".", "_"), "arguments": json.dumps(args)}}]}
        for i, (name, args) in enumerate(calls)] + [{"content": "done"}]
    return replies


def test_the_lock_is_free_between_two_auto_applied_edits_and_they_are_tagged(proj, monkeypatch):
    replies = script([("model.sch.add-label", {"file": SCH, "text": "ONE", "at": [50, 50]}),
                      ("model.sch.add-label", {"file": SCH, "text": "TWO", "at": [55, 50]})])
    got = []

    def complete(messages, tools):
        if len(replies) == 2:                 # between the two edits: another thread takes the lock
            def grab():
                with es.project_lock(proj):
                    got.append(True)
            t = threading.Thread(target=grab)
            t.start()
            t.join(3)
        return replies.pop(0)
    monkeypatch.setattr(ac, "chat_complete", complete)
    out = ac.run_agent(proj, "two labels", channel="0000000a", msg_id="cccc0001",
                       apply_mode="all", emit=lambda line: None)
    assert out["ok"] and got == [True]
    rows = es.read_ledger(es.ledger_path(proj))
    assert [(r["thread"], r["turn_id"]) for r in rows] == [("0000000a", "cccc0001")] * 2
    ev.model_edit_apply(proj, ev.model_edit_request(
        {"kind": "sch", "file": SCH, "op": "add-label", "args": {"text": "UI", "at": [60, 50]}}))
    assert "turn_id" not in es.read_ledger(es.ledger_path(proj))[-1]      # no leak


def test_two_threads_editing_different_parts_both_land(proj, monkeypatch):
    replies = {"0000000a": script([("model.sch.add-label", {"file": SCH, "text": "LEFT", "at": [50, 50]})]),
               "0000000b": script([("model.sch.add-label", {"file": SCH, "text": "RIGHT", "at": [90, 50]})])}
    who = threading.local()
    monkeypatch.setattr(ac, "chat_complete", lambda messages, tools: replies[who.channel].pop(0))

    def work(channel, msg):
        who.channel = channel
        ac.run_agent(proj, "label", channel=channel, msg_id=msg, apply_mode="all",
                     emit=lambda line: None)
    workers = [threading.Thread(target=work, args=pair)
               for pair in (("0000000a", "dddd0001"), ("0000000b", "dddd0002"))]
    for w in workers:
        w.start()
    for w in workers:
        w.join(10)
    with open(os.path.join(proj, SCH), encoding="utf-8") as fh:
        text = fh.read()
    assert "LEFT" in text and "RIGHT" in text
    assert {r["thread"] for r in es.read_ledger(es.ledger_path(proj))} == {"0000000a", "0000000b"}


def test_mcp_server_tags_edits_with_the_turn_from_the_environment(proj, monkeypatch):
    pytest.importorskip("fastmcp")
    import mcp_server
    monkeypatch.setenv("NETLOOM_TURN", "0000000a:eeee0001")
    args = {"file": SCH, "text": "MCP", "at": [50, 50]}
    out = json.loads(mcp_server._call(proj, "model.sch.add-label", args, apply_mode="all"))
    assert out["ok"]
    assert es.read_ledger(es.ledger_path(proj))[-1]["turn_id"] == "eeee0001"
    monkeypatch.delenv("NETLOOM_TURN")
    mcp_server._call(proj, "model.sch.add-label", dict(args, text="PLAIN"), apply_mode="all")
    assert "turn_id" not in es.read_ledger(es.ledger_path(proj))[-1]


# ---- re-run of a stale ghost ------------------------------------------------- #

def test_rerun_drops_the_stale_ghost_and_asks_for_that_one_edit_in_its_thread(proj, rig, monkeypatch):
    monkeypatch.setattr(view_chat, "agent_available", lambda: (True, "m"))
    ev.chat_append(proj, "move R1 right", "ffff0001", channel="0000000a", role="user")

    def stage(dx, dy, turn="ffff0001"):
        req = ev.model_edit_request({"kind": "sch", "file": SCH, "op": "move-items",
                                     "args": {"ids": [R1], "dx": dx, "dy": dy}})
        with es.turn_context("0000000a", turn):
            return ev.ghost_add(proj, req, ev.model_edit_preview(proj, req), False, "move")
    first, second = stage(2.54, 0), stage(0, 2.54, "ffff0002")      # two turns, same part
    with pytest.raises(view_chat.ChatError, match="only a stale"):
        view_chat.ghost(proj, {"id": second["id"], "action": "rerun"})
    view_chat.ghost(proj, {"id": first["id"], "action": "apply"})
    assert view_chat.ghost(proj, {"id": second["id"], "action": "apply"})["status"] == "stale"
    listed = view_chat.state(proj, "0000000a")["ghosts"]
    assert [(g["status"], g["channel"]) for g in listed] == [("stale", "0000000a")]
    out = view_chat.ghost(proj, {"id": second["id"], "action": "rerun"})
    assert out["status"] == "rerun" and out["channel"] == "0000000a" and ev.read_ghosts(proj) == []
    assert wait(lambda: len(rig.started) == 1)
    asked = rig.started[0][2]
    # the one edit and why it went stale, not the whole message again
    assert "move-items" in asked and R1 in asked and "changed since" in asked
    assert "move R1 right" not in asked
    rows = ev.read_chat_tail(proj, channel="0000000a")[0]
    assert [r["text"] for r in rows if r["role"] == "user"] == ["move R1 right", asked]
    rig.free(proj, "0000000a", asked)

    # the message it came from is gone (or scrolled out of reach): still re-runs
    orphan = stage(5.08, 0)
    ghosts = ev.read_ghosts(proj)
    ghosts[0].update(status="stale", msg="00000000")
    ev._write_ghosts(proj, ghosts)
    assert view_chat.ghost(proj, {"id": orphan["id"], "action": "rerun"})["status"] == "rerun"
    assert ev.read_ghosts(proj) == []
    assert wait(lambda: len(rig.started) == 2)
    rig.free(proj, "0000000a", rig.started[1][2])


def test_rerun_keeps_the_skill_of_the_original_message(proj, monkeypatch):
    monkeypatch.setattr(view_chat, "agent_available", lambda: (True, "m"))
    calls = []
    monkeypatch.setattr(ev, "_agent_worker", lambda *a, **k: calls.append(k))
    ev.chat_append(proj, "move R1 right", "ffff0001", channel="0000000a", role="user",
                   extra={"skill": "review"})
    req = ev.model_edit_request({"kind": "sch", "file": SCH, "op": "move-items",
                                 "args": {"ids": [R1], "dx": 2.54, "dy": 0}})
    with es.turn_context("0000000a", "ffff0001"):
        ghost = ev.ghost_add(proj, req, ev.model_edit_preview(proj, req), False, "move")
    ghosts = ev.read_ghosts(proj)
    ghosts[0]["status"] = "stale"
    ev._write_ghosts(proj, ghosts)
    view_chat.ghost(proj, {"id": ghost["id"], "action": "rerun"})
    assert wait(lambda: calls)
    assert calls == [{"skill": "review"}]
    rows = ev.read_chat_tail(proj, channel="0000000a")[0]
    assert [r.get("skill") for r in rows if r["role"] == "user"] == ["review", "review"]

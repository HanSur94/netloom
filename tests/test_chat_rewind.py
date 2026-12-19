"""Rewind to a message, resend as a new version, switch between versions."""
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import edit_session as es  # noqa: E402
import netloom as ev  # noqa: E402
import view_chat  # noqa: E402

SCH, PCB = "rc_led.kicad_sch", "rc_led.kicad_pcb"
R1 = "8aec24ce-166b-56bd-b0f7-01f51b80fd87"


@pytest.fixture
def proj(monkeypatch, tmp_path):
    folder = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    monkeypatch.setattr(view_chat, "agent_available", lambda: (True, "m"))
    monkeypatch.setattr(ev, "start_agent_turn", lambda *a, **k: "running")
    yield folder


def edit(proj, kind, op, **args):
    return ev.model_edit_apply(proj, ev.model_edit_request(
        {"kind": kind, "file": SCH if kind == "sch" else PCB, "op": op, "args": args}))


def files(proj):
    out = {}
    for name in (SCH, PCB):
        with open(os.path.join(proj, name), "rb") as fh:
            out[name] = fh.read()
    return out


def turn(proj, msg, text, label, channel="main", n=0, send=False):
    """a user message and the AI edits it caused (schematic and board)."""
    if not send:
        ev.chat_append(proj, text, msg, channel=channel, role="user")
    with es.turn_context(channel, msg):
        edit(proj, "sch", "add-label", text=label, at=[50 + 5 * n, 50])
        edit(proj, "pcb", "add-track", points=[[100, 100 + n], [105, 100 + n]])
    ev.chat_append(proj, "added %s" % label, msg, channel=channel, role="agent")


def rows(proj, channel="main"):
    return view_chat.state(proj, channel)["rows"]


def test_rewind_takes_the_design_back_and_keeps_every_row(proj):
    start = files(proj)
    turn(proj, "aaaa0001", "first", "ONE")
    one = files(proj)
    turn(proj, "aaaa0002", "second", "TWO", n=1)
    turn(proj, "aaaa0003", "third", "THREE", n=2)
    before = rows(proj)
    out = view_chat.rewind(proj, {"id": "aaaa0002"})
    assert out["done"] and out["text"] == "second" and out["id"] == "aaaa0002"
    assert files(proj) == one
    after = rows(proj)
    assert len(after) == len(before) and [r["text"] for r in after] == [r["text"] for r in before]
    assert [r.get("status") for r in after] == [None, None] + ["superseded"] * 4
    assert after[2]["active"] is False and after[2]["version"] == 1
    assert "version" not in after[0]                       # never resent: serialised as before
    assert view_chat.rewind(proj, {"id": "aaaa0001"})["done"] and files(proj) == start
    history = ac.chat_history(proj, "main")
    assert history == []                                    # the agent no longer sees rewound turns


def test_rewind_refusals_change_nothing(proj, monkeypatch):
    turn(proj, "aaaa0001", "first", "ONE")
    turn(proj, "bbbb0001", "other thread", "OTHER", channel="0000000a", n=3)
    before, ledger = files(proj), es.read_ledger(es.ledger_path(proj))
    for body, word in (({"id": "nope0000"}, "not a message"), ({"id": "bbbb0001"}, "not a message"),
                       ({"id": "aaaa0001", "interleaved": "maybe"}, "keep or include")):
        with pytest.raises(view_chat.ChatError, match=word):
            view_chat.rewind(proj, body)
    monkeypatch.setattr(ev, "agent_turn_busy", lambda root, channel: True)
    with pytest.raises(view_chat.ChatError, match="still working"):
        view_chat.rewind(proj, {"id": "aaaa0001"})
    assert files(proj) == before and es.read_ledger(es.ledger_path(proj)) == ledger


def test_other_threads_edits_are_a_conflict_the_user_resolves(proj):
    turn(proj, "aaaa0001", "first", "ONE")
    edit(proj, "sch", "add-label", text="MINE", at=[90, 90])
    before, shown = files(proj), rows(proj)
    out = view_chat.rewind(proj, {"id": "aaaa0001"})
    assert out["done"] is False and out["conflict"]["kind"] == "interleaved"
    assert [c["id"] for c in out["conflict"]["choices"]] == ["keep", "include"]
    assert out["conflict"]["edits"][0]["file"] == SCH
    assert files(proj) == before and rows(proj) == shown
    assert view_chat.rewind(proj, {"id": "aaaa0001", "interleaved": "keep"})["done"]
    assert b"MINE" in files(proj)[SCH] and b"ONE" not in files(proj)[SCH]


def test_a_refill_barrier_rejects_the_rewind(proj):
    turn(proj, "aaaa0001", "first", "ONE")
    ledger = es.read_ledger(es.ledger_path(proj))
    ledger.append({"seq": 99, "op": "refill-barrier", "barrier": True, "forward": [],
                   "inverse": [], "undone": False, "target": PCB})
    es.write_ledger(es.ledger_path(proj), ledger)
    before = files(proj)
    with pytest.raises(view_chat.ChatError, match="no undo across the refill barrier"):
        view_chat.rewind(proj, {"id": "aaaa0001"})
    assert files(proj) == before and not rows(proj)[0].get("status")


def test_resend_makes_version_two_and_switching_moves_the_design(proj):
    base = files(proj)
    turn(proj, "aaaa0001", "make it red", "V1")
    turn(proj, "aaaa0002", "and a second step", "V1B", n=1)
    v1 = files(proj)
    view_chat.rewind(proj, {"id": "aaaa0001"})
    assert files(proj) == base
    sent = view_chat.send(proj, {"text": "make it blue", "mode": "agent", "resend_of": "aaaa0001"})
    turn(proj, sent["id"], "make it blue", "V2", n=2, send=True)
    v2 = files(proj)
    shown = rows(proj)
    first = next(r for r in shown if r["id"] == "aaaa0001" and r["role"] == "user")
    second = next(r for r in shown if r["id"] == sent["id"] and r["role"] == "user")
    assert (first["version"], first["versions"], first["active"], first["text"]) == (1, 2, False, "make it red")
    assert (second["version"], second["versions"], second["active"]) == (2, 2, True)
    assert second["group"] == first["group"] == "aaaa0001"

    out = view_chat.switch_version(proj, {"message": sent["id"], "version": 1})
    assert out["done"] and out["switched"] and files(proj) == v1
    shown = rows(proj)
    assert [r.get("status") for r in shown] == [None] * 4 + ["superseded"] * 2
    out = view_chat.switch_version(proj, {"message": "aaaa0001", "version": 2})
    assert out["done"] and files(proj) == v2
    assert [r.get("status") for r in rows(proj)] == ["superseded"] * 4 + [None] * 2
    assert view_chat.switch_version(proj, {"message": "aaaa0001", "version": 2})["switched"] is False
    for bad in (0, 3, "1", True):
        with pytest.raises(view_chat.ChatError, match="no such version"):
            view_chat.switch_version(proj, {"message": "aaaa0001", "version": bad})


def test_a_rewound_message_without_a_resend_can_be_restored(proj):
    turn(proj, "aaaa0001", "first", "ONE")
    done = files(proj)
    view_chat.rewind(proj, {"id": "aaaa0001"})
    assert files(proj) != done
    out = view_chat.switch_version(proj, {"message": "aaaa0001", "version": 1})
    assert out["switched"] and files(proj) == done
    assert not any(r.get("status") for r in rows(proj))


def test_resend_rules(proj):
    turn(proj, "aaaa0001", "first", "ONE")
    with pytest.raises(view_chat.ChatError, match="rewound message"):
        view_chat.send(proj, {"text": "again", "mode": "agent", "resend_of": "aaaa0001"})
    view_chat.rewind(proj, {"id": "aaaa0001"})
    with pytest.raises(view_chat.ChatError, match="in-app agent"):
        view_chat.send(proj, {"text": "again", "mode": "hermes", "resend_of": "aaaa0001"})
    sent = view_chat.send(proj, {"text": "again", "mode": "agent", "resend_of": "aaaa0001"})
    with pytest.raises(view_chat.ChatError, match="already has an active version"):
        view_chat.send(proj, {"text": "third", "mode": "agent", "resend_of": "aaaa0001"})
    plain = view_chat.send(proj, {"text": "a normal message", "mode": "agent"})
    by_id = {r["id"]: r for r in rows(proj) if r["role"] == "user"}
    assert by_id[sent["id"]]["version"] == 2 and "version" not in by_id[plain["id"]]


def test_pending_ghosts_of_a_rewound_turn_are_dismissed(proj):
    turn(proj, "aaaa0001", "first", "ONE")
    req = ev.model_edit_request({"kind": "sch", "file": SCH, "op": "move-items",
                                 "args": {"ids": [R1], "dx": 2.54, "dy": 0}})
    with es.turn_context("main", "aaaa0001"):
        ev.ghost_add(proj, req, ev.model_edit_preview(proj, req), False, "move")
    with es.turn_context("0000000a", "bbbb0001"):
        other = ev.ghost_add(proj, req, ev.model_edit_preview(proj, req), False, "move")
    view_chat.rewind(proj, {"id": "aaaa0001"})
    assert [g["id"] for g in ev.read_ghosts(proj)] == [other["id"]]


def test_old_transcripts_load_unchanged(proj):
    ev.chat_append(proj, "hello", "aaaa0001", role="user")
    ev.chat_append(proj, "hi", "aaaa0001", role="agent")
    shown = rows(proj)
    assert all("status" not in r and "version" not in r for r in shown)
    assert not os.path.exists(os.path.join(proj, ".netloom", "chat-versions"))


def test_a_rewound_message_can_be_sent_again_in_plan_mode(proj):
    turn(proj, "aaaa0001", "first", "ONE")
    view_chat.rewind(proj, {"id": "aaaa0001"})
    sent = view_chat.send(proj, {"text": "plan it instead", "mode": "plan", "resend_of": "aaaa0001"})
    row = next(r for r in rows(proj) if r["id"] == sent["id"] and r["role"] == "user")
    assert sent["mode"] == "plan" and row["version"] == 2 and row["plan_mode"] is True

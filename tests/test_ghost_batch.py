"""Batch Apply / Dismiss of staged edits: same path as single clicks, queue order, a failed edit stays and the run goes on."""
import os
import re
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import edit_session  # noqa: E402
import netloom as ev  # noqa: E402
import view_chat  # noqa: E402

SCH = "rc_led.kicad_sch"
PCB = "rc_led.kicad_pcb"
R1 = "8aec24ce-166b-56bd-b0f7-01f51b80fd87"
C1 = "fc6eb007-7e13-539a-888b-af08190b3b05"
TRACK = [[26.0, 26.0], [36.0, 26.0]]


def fresh():
    folder = os.path.join(tempfile.mkdtemp(), "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    return folder


@pytest.fixture
def proj():
    folder = fresh()
    yield folder
    shutil.rmtree(os.path.dirname(folder))


def stage(proj, kind, file, op, destructive=False, **args):
    req = ev.model_edit_request({"kind": kind, "file": file, "op": op, "args": args})
    return ev.ghost_add(proj, req, ev.model_edit_preview(proj, req), destructive=destructive,
                        reason=op)


def stage_three(proj):
    with edit_session.turn_context("main", "deadbeef"):
        a = stage(proj, "sch", SCH, "move-items", ids=[R1], dx=2.54, dy=0)
        b = stage(proj, "pcb", PCB, "add-track", points=TRACK)
        c = stage(proj, "sch", SCH, "move-items", ids=[C1], dx=0, dy=2.54)
    return [a["id"], b["id"], c["id"]]


def files(proj):
    return {n: ev.file_hash(os.path.join(proj, n)) for n in (SCH, PCB)}


def normalised(proj):
    """design files with the uuids new items get at random blanked out"""
    out = {}
    for n in (SCH, PCB):
        with open(os.path.join(proj, n), encoding="utf-8") as fh:
            out[n] = re.sub(r'\(uuid "[0-9a-f-]{36}"\)', "(uuid)", fh.read())
    return out


def test_batch_apply_equals_single_applies_in_staged_order(proj):
    other = fresh()
    try:
        ids = stage_three(proj)
        stage_three(other)
        for g in ev.read_ghosts(other):
            assert ev.ghost_resolve(other, g["id"], "apply")[1] is None
        rep, err = ev.ghost_batch(proj, "apply", ids=list(reversed(ids)))   # sent in any order
        assert err is None and rep["applied"] == ids and rep["failed"] is None and rep["left"] == []
        assert normalised(proj) == normalised(other)
        assert ev.read_ghosts(proj) == []
        ledger = edit_session.read_ledger(edit_session.ledger_path(proj))
        assert len(ledger) == 3
        assert {(e.get("thread"), e.get("turn_id")) for e in ledger} == {("main", "deadbeef")}
    finally:
        shutil.rmtree(os.path.dirname(other))


def test_batch_goes_on_past_a_stale_edit(proj):
    # b and c (other turns) move the same item as a: both go stale once a landed, d still lands
    a, b, c = [stage(proj, "sch", SCH, "move-items", ids=[R1], dx=2.54 * n, dy=0)["id"]
               for n in (1, 2, 3)]
    d = stage(proj, "sch", SCH, "move-items", ids=[C1], dx=0, dy=2.54)["id"]
    rep, err = ev.ghost_batch(proj, "apply")
    assert err is None and rep["applied"] == [a, d]
    assert rep["failed"]["id"] == b and "changed since" in rep["failed"]["reason"]
    assert rep["left"] == [c]
    left = {g["id"]: g for g in ev.read_ghosts(proj)}
    assert list(left) == [b, c]
    assert all(left[i]["status"] == "stale" and left[i]["stale_reason"] for i in (b, c))


def test_edits_of_one_turn_on_the_same_item_all_land(proj):
    # an agent stages a turn's edits one after the other on the unchanged file
    with edit_session.turn_context("main", "deadbeef"):
        ids = [stage(proj, "sch", SCH, "move-items", ids=[R1], dx=2.54, dy=0)["id"],
               stage(proj, "sch", SCH, "set-value", id="R1", value="4k7")["id"],
               stage(proj, "sch", SCH, "move-items", ids=[R1], dx=0, dy=2.54)["id"]]
    rep, err = ev.ghost_batch(proj, "apply")
    assert err is None and rep["applied"] == ids and rep["failed"] is None and rep["left"] == []
    assert ev.read_ghosts(proj) == []


def test_single_applies_of_one_turn_follow_each_other(proj):
    with edit_session.turn_context("main", "deadbeef"):
        a = stage(proj, "sch", SCH, "move-items", ids=[R1], dx=2.54, dy=0)["id"]
        b = stage(proj, "sch", SCH, "move-items", ids=[R1], dx=0, dy=2.54)["id"]
    with edit_session.turn_context("main", "0ther000"):
        c = stage(proj, "sch", SCH, "move-items", ids=[R1], dx=5.08, dy=0)["id"]
    assert ev.ghost_resolve(proj, a, "apply")[0]["status"] == "applied"
    assert ev.ghost_resolve(proj, b, "apply")[0]["status"] == "applied"
    assert ev.ghost_resolve(proj, c, "apply")[0]["status"] == "stale"     # another turn: checked


def test_a_change_from_outside_is_still_checked_for_the_whole_turn(proj):
    with edit_session.turn_context("main", "deadbeef"):
        a = stage(proj, "sch", SCH, "move-items", ids=[C1], dx=0, dy=2.54)["id"]
        b = stage(proj, "sch", SCH, "move-items", ids=[R1], dx=2.54, dy=0)["id"]
        c = stage(proj, "sch", SCH, "move-items", ids=[C1], dx=2.54, dy=0)["id"]
    # the user moves R1 by hand: a and c (C1) still fit, b (R1) does not
    ev.model_edit_apply(proj, ev.model_edit_request(
        {"kind": "sch", "file": SCH, "op": "move-items", "args": {"ids": [R1], "dx": 0, "dy": 5.08}}))
    rep, err = ev.ghost_batch(proj, "apply")
    # b failed: c is of the same turn and comes after it, it waits (it still fits)
    assert err is None and rep["applied"] == [a] and rep["failed"]["id"] == b
    assert rep["left"] == [c] and rep["held"] == [c]
    assert [(g["id"], g["status"]) for g in ev.read_ghosts(proj)] == [(b, "stale"), (c, "pending")]
    # the second click knows about b and goes on
    rep, err = ev.ghost_batch(proj, "apply")
    assert rep["applied"] == [c] and rep["failed"] is None and rep["left"] == [b] and rep["held"] == []


def test_a_refused_edit_stays_staged_and_holds_back_the_rest_of_its_turn(proj, monkeypatch):
    ids = stage_three(proj)
    with edit_session.turn_context("main", "0ther000"):
        other = stage(proj, "sch", SCH, "add-label", text="X", at=[60, 60])["id"]
    real = ev.model_edit_apply

    def boom(project_dir, request):
        if request["kind"] == "pcb":
            raise ValueError("part is locked")
        return real(project_dir, request)

    monkeypatch.setattr(ev, "model_edit_apply", boom)
    rep, err = ev.ghost_batch(proj, "apply")
    assert err is None and rep["applied"] == [ids[0], other]        # the other turn went on
    assert rep["failed"] == {"id": ids[1], "reason": "part is locked"}
    assert rep["left"] == ids[2:] and rep["held"] == ids[2:]
    queue = ev.read_ghosts(proj)
    assert [g["id"] for g in queue] == ids[1:]
    assert queue[0]["error_reason"] == "part is locked" and queue[0]["status"] == "pending"
    assert "error_reason" not in queue[1]
    # a single Apply of it is refused the same way and keeps it too
    rep, err = ev.ghost_resolve(proj, ids[1], "apply")
    assert err is None and rep == {"id": ids[1], "status": "error", "reason": "part is locked"}
    assert [g["id"] for g in ev.read_ghosts(proj)] == ids[1:]
    # clicked again, knowing it is refused: the rest lands, it stays
    rep, err = ev.ghost_batch(proj, "apply")
    assert rep["applied"] == ids[2:] and rep["failed"]["id"] == ids[1] and rep["left"] == []
    assert [g["id"] for g in ev.read_ghosts(proj)] == ids[1:2]


def test_only_small_and_id_list_keep_the_rest_staged(proj):
    with edit_session.turn_context("main", "deadbeef"):
        a = stage(proj, "sch", SCH, "move-items", ids=[R1], dx=2.54, dy=0)
        b = stage(proj, "sch", SCH, "delete-items", destructive=True, ids=[C1])
        c = stage(proj, "pcb", PCB, "add-track", points=TRACK)
    assert ev.ghost_batch(proj, "apply", ids=["00000000"])[0]["applied"] == []
    rep, _ = ev.ghost_batch(proj, "apply", only_small=True)
    assert rep["applied"] == [a["id"], c["id"]]
    assert [g["id"] for g in ev.read_ghosts(proj)] == [b["id"]]


def test_batch_dismiss_changes_no_file(proj):
    ids = stage_three(proj)
    before = files(proj)
    rep, err = ev.ghost_batch(proj, "dismiss", ids=ids[:2])
    assert err is None and rep["dismissed"] == ids[:2]
    assert [g["id"] for g in ev.read_ghosts(proj)] == ids[2:]
    assert files(proj) == before


def test_stale_edit_marked_before_the_run_is_skipped(proj):
    ids = stage_three(proj)
    ghosts = ev.read_ghosts(proj)
    ghosts[0].update(status="stale", stale_reason="old")
    ev._write_ghosts(proj, ghosts)
    rep, _ = ev.ghost_batch(proj, "apply")
    assert rep["applied"] == ids[1:] and rep["left"] == ids[:1] and rep["failed"] is None


def test_the_chat_endpoint(proj):
    ids = stage_three(proj)
    out = view_chat.post("/api/v1/chat/ghost-batch", {"action": "apply-all"}, proj)
    assert out["ok"] and out["applied"] == ids
    for body in ({"action": "bogus"}, {"action": "apply-all", "ids": ["zz"]}):
        with pytest.raises(view_chat.ChatError):
            view_chat.post("/api/v1/chat/ghost-batch", body, proj)

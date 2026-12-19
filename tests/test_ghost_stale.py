"""A ghost records what it was built on; Apply on a changed file checks again."""
import os
import shutil
import sys
import tempfile
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402
import netloom as ev  # noqa: E402

SCH = "rc_led.kicad_sch"
R1 = "8aec24ce-166b-56bd-b0f7-01f51b80fd87"
C1 = "fc6eb007-7e13-539a-888b-af08190b3b05"


@pytest.fixture
def proj():
    folder = os.path.join(tempfile.mkdtemp(), "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    yield folder
    shutil.rmtree(os.path.dirname(folder))


def stage(proj, op="move-items", **args):
    req = ev.model_edit_request({"kind": "sch", "file": SCH, "op": op, "args": args})
    return ev.ghost_add(proj, req, ev.model_edit_preview(proj, req), destructive=False,
                        reason=op)


def text(proj):
    with open(os.path.join(proj, SCH), encoding="utf-8") as fh:
        return fh.read()


def test_a_ghost_knows_its_turn_and_its_file_state(proj):
    with edit_session.turn_context("0a1b2c3d", "deadbeef"):
        entry = stage(proj, ids=[R1], dx=2.54, dy=0)
    assert (entry["channel"], entry["msg"]) == ("0a1b2c3d", "deadbeef")
    assert entry["base"] == ev.file_hash(os.path.join(proj, SCH))
    listed = ev.read_ghosts(proj)[0]
    assert listed["channel"] == "0a1b2c3d" and listed["base"] == entry["base"]
    assert "channel" not in stage(proj, ids=[C1], dx=0, dy=2.54)       # outside a turn


def test_unchanged_file_applies_as_before_and_tags_the_edit(proj):
    with edit_session.turn_context("main", "deadbeef"):
        entry = stage(proj, ids=[R1], dx=2.54, dy=0)
    rep, err = ev.ghost_resolve(proj, entry["id"], "apply")
    assert err is None and rep["status"] == "applied" and ev.read_ghosts(proj) == []
    last = edit_session.read_ledger(edit_session.ledger_path(proj))[-1]
    assert (last.get("thread"), last.get("turn_id")) == ("main", "deadbeef")


def test_different_items_both_land_same_item_goes_stale(proj):
    a = stage(proj, ids=[R1], dx=2.54, dy=0)
    b = stage(proj, ids=[C1], dx=0, dy=2.54)
    c = stage(proj, ids=[R1], dx=0, dy=5.08)
    assert ev.ghost_resolve(proj, a["id"], "apply")[0]["status"] == "applied"
    assert ev.ghost_resolve(proj, b["id"], "apply")[0]["status"] == "applied"
    both = text(proj)
    rep, err = ev.ghost_resolve(proj, c["id"], "apply")
    assert err is None and rep["status"] == "stale" and "changed since" in rep["reason"]
    assert text(proj) == both                                   # nothing written
    left = ev.read_ghosts(proj)
    assert [(g["id"], g["status"]) for g in left] == [(c["id"], "stale")]
    assert ev.ghost_resolve(proj, c["id"], "apply")[0]["status"] == "stale"
    assert text(proj) == both
    assert ev.ghost_resolve(proj, c["id"], "dismiss")[0]["status"] == "dismissed"
    assert ev.read_ghosts(proj) == []


def test_a_vanished_item_makes_the_ghost_stale(proj):
    move = stage(proj, ids=[R1], dx=2.54, dy=0)
    gone = stage(proj, op="delete-items", ids=[R1])
    assert ev.ghost_resolve(proj, gone["id"], "apply")[0]["status"] == "applied"
    rep, err = ev.ghost_resolve(proj, move["id"], "apply")
    assert err is None and rep["status"] == "stale"


def test_an_old_ghost_record_still_applies(proj):
    entry = stage(proj, op="add-label", text="OLD", at=[60, 60])
    ghosts = ev.read_ghosts(proj)
    for key in ("base", "channel", "msg"):
        ghosts[0].pop(key, None)
    ev._write_ghosts(proj, ghosts)
    stage(proj, op="add-label", text="OTHER", at=[70, 70])
    assert ev.ghost_resolve(proj, ev.read_ghosts(proj)[1]["id"], "apply")[0]["status"] == "applied"
    assert ev.ghost_resolve(proj, entry["id"], "apply")[0]["status"] == "applied"
    assert "OLD" in text(proj)


def test_two_threads_applying_overlapping_ghosts(proj):
    a = stage(proj, ids=[R1], dx=2.54, dy=0)
    b = stage(proj, ids=[R1], dx=0, dy=2.54)
    out = {}
    threads = [threading.Thread(target=lambda g=g: out.update(
        {g["id"]: ev.ghost_resolve(proj, g["id"], "apply")[0]["status"]})) for g in (a, b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(out.values()) == ["applied", "stale"]
    ev.model_edit_preview(proj, ev.model_edit_request(
        {"kind": "sch", "file": SCH, "op": "add-label", "args": {"text": "OK", "at": [50, 50]}}))


def test_the_agents_ghost_tool_reports_stale_instead_of_failing(proj):
    a = stage(proj, ids=[R1], dx=2.54, dy=0)
    b = stage(proj, ids=[R1], dx=0, dy=2.54)
    out = ac.execute_tool(proj, "agent.ghosts", {"action": "apply", "id": "*"})
    assert out["ok"] and out["applied"] == [a["id"]] and out["stale"] == [b["id"]]
    listed = ac.execute_tool(proj, "agent.ghosts", {"action": "list"})
    assert [(g["id"], g["status"]) for g in listed["pending"]] == [(b["id"], "stale")]

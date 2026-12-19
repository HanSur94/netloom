"""Turn-tagged ledger: rewind and re-apply whole agent turns across files."""
import os
import shutil
import sys
import tempfile
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import edit_session as es  # noqa: E402
import netloom as ev  # noqa: E402

SCH, PCB = "rc_led.kicad_sch", "rc_led.kicad_pcb"
R1 = "8aec24ce-166b-56bd-b0f7-01f51b80fd87"
C1 = "fc6eb007-7e13-539a-888b-af08190b3b05"


@pytest.fixture
def proj():
    folder = os.path.join(tempfile.mkdtemp(), "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    yield folder
    shutil.rmtree(os.path.dirname(folder))


def edit(proj, kind, op, **args):
    req = ev.model_edit_request({"kind": kind, "file": SCH if kind == "sch" else PCB,
                                 "op": op, "args": args})
    return ev.model_edit_apply(proj, req)


def files(proj):
    out = {}
    for name in (SCH, PCB):
        with open(os.path.join(proj, name), "rb") as fh:
            out[name] = fh.read()
    return out


def ledger(proj):
    return es.read_ledger(es.ledger_path(proj))


def turn(proj, turn_id, thread="main", n=0):
    """one AI turn: a label and a part move in the schematic, a track on the board."""
    with es.turn_context(thread, turn_id):
        edit(proj, "sch", "add-label", text="T%s" % turn_id, at=[50 + 5 * n, 50])
        edit(proj, "sch", "move-items", ids=[R1], dx=2.54, dy=0)
        edit(proj, "pcb", "add-track", points=[[100, 100 + n], [105, 100 + n]])


def test_entries_carry_the_turn_only_inside_one(proj):
    edit(proj, "sch", "add-label", text="USER", at=[40, 40])
    with es.turn_context("0a1b2c3d", "aaaa0001"):
        edit(proj, "sch", "add-label", text="AI", at=[45, 45])
    plain, tagged = ledger(proj)
    assert "turn_id" not in plain and "thread" not in plain and "pre" not in plain
    assert (tagged["thread"], tagged["turn_id"], tagged["path"]) == ("0a1b2c3d", "aaaa0001", SCH)
    assert tagged["forward"] and tagged["inverse"]

    seen = []
    worker = threading.Thread(target=lambda: seen.append(es.current_turn()))
    with es.turn_context("main", "aaaa0002"):
        worker.start()
        worker.join()
    assert seen == [None] and es.current_turn() is None       # no leak across threads


def test_three_turns_rewind_byte_identical_and_reapply(proj):
    start = files(proj)
    ids = ["aaaa0001", "aaaa0002", "aaaa0003"]
    for n, turn_id in enumerate(ids):
        turn(proj, turn_id, n=n)
    after = files(proj)
    assert after != start
    out = es.rewind(proj, "main", ids)
    assert out == {"rewound": 9, "files": [PCB, SCH]} and files(proj) == start
    assert all(e["undone"] and e["rewound"] and e["forward"] and e["inverse"] for e in ledger(proj))
    assert es.reapply(proj, "main", ids)["reapplied"] == 9
    assert files(proj) == after and not any(e["undone"] or e.get("rewound") for e in ledger(proj))


def test_rewinding_the_last_two_turns_keeps_the_first(proj):
    turn(proj, "aaaa0001")
    one = files(proj)
    turn(proj, "aaaa0002", n=1)
    turn(proj, "aaaa0003", n=2)
    es.rewind(proj, "main", ["aaaa0002", "aaaa0003"])
    assert files(proj) == one


def test_rewound_entries_survive_later_edits_and_plain_redo(proj):
    turn(proj, "aaaa0001")
    es.rewind(proj, "main", ["aaaa0001"])
    base = files(proj)
    assert edit(proj, "sch", "redo") == {"redone": False, "ghost": {"added": [], "removed": [],
                                                                      "changed": []}}
    assert files(proj) == base
    edit(proj, "sch", "add-label", text="LATER", at=[80, 80])
    kept = [e for e in ledger(proj) if e.get("rewound")]
    assert len(kept) == 3 and all(e["forward"] and e["inverse"] for e in kept)
    assert es.reapply(proj, "main", ["aaaa0001"])["reapplied"] == 3
    text = files(proj)[SCH].decode()
    assert "LATER" in text and "Taaaa0001" in text


def test_plain_undo_redo_is_unchanged(proj):
    start = files(proj)
    edit(proj, "sch", "add-label", text="USER", at=[40, 40])
    assert edit(proj, "sch", "undo")["undone"] and files(proj) == start
    assert edit(proj, "sch", "redo")["redone"] and b"USER" in files(proj)[SCH]


def test_interleaved_edits_need_a_choice(proj):
    turn(proj, "aaaa0001")
    edit(proj, "sch", "add-label", text="MINE", at=[90, 90])
    with es.turn_context("0a1b2c3d", "bbbb0001"):
        edit(proj, "sch", "move-items", ids=[C1], dx=0, dy=2.54)
    before, rows = files(proj), ledger(proj)
    with pytest.raises(es.InterleavedError) as err:
        es.rewind(proj, "main", ["aaaa0001"])
    assert [e["file"] for e in err.value.entries] == [SCH, SCH]
    assert [e["op"] for e in err.value.entries] == [r["op"] for r in rows[-2:]]
    assert all(e["seq"] for e in err.value.entries)
    assert files(proj) == before and ledger(proj) == rows


def test_keep_leaves_the_other_edits_in_the_file(proj):
    start = files(proj)
    turn(proj, "aaaa0001")
    edit(proj, "sch", "add-label", text="MINE", at=[90, 90])
    es.rewind(proj, "main", ["aaaa0001"], interleaved="keep")
    now = files(proj)
    assert b"MINE" in now[SCH] and b"Taaaa0001" not in now[SCH] and now[PCB] == start[PCB]
    assert [e["undone"] for e in ledger(proj)] == [True, True, True, False]


def test_keep_that_cannot_work_changes_nothing(proj):
    with es.turn_context("main", "aaaa0001"):
        edit(proj, "sch", "add-label", text="AI", at=[45, 45])
    edit(proj, "sch", "delete-items", ids=ledger(proj)[0]["inverse"][0]["uuids"])   # the user deletes it
    before, rows = files(proj), ledger(proj)
    with pytest.raises(es.RewindError, match="nothing was changed"):
        es.rewind(proj, "main", ["aaaa0001"], interleaved="keep")
    assert files(proj) == before and ledger(proj) == rows


def test_include_undoes_the_other_edits_too(proj):
    start = files(proj)
    turn(proj, "aaaa0001")
    edit(proj, "sch", "add-label", text="MINE", at=[90, 90])
    out = es.rewind(proj, "main", ["aaaa0001"], interleaved="include")
    assert out["rewound"] == 4 and files(proj) == start
    assert [bool(e.get("rewound")) for e in ledger(proj)] == [True, True, True, False]


def test_a_refill_barrier_stops_the_rewind(proj):
    turn(proj, "aaaa0001")
    rows = ledger(proj)
    rows.append({"seq": 99, "ts": "", "session": "s", "op": "refill-barrier", "kind": "barrier",
                 "barrier": True, "forward": [], "inverse": [], "undone": False, "target": PCB})
    es.write_ledger(es.ledger_path(proj), rows)
    before = files(proj)
    with pytest.raises(es.BarrierError, match="no undo across the refill barrier — restore "
                                              ".netloom/rc_led.kicad_pcb.bak to go back"):
        es.rewind(proj, "main", ["aaaa0001"])
    assert files(proj) == before and ledger(proj) == rows


def test_old_entries_without_a_turn_read_fine_and_other_threads_stay(proj):
    turn(proj, "aaaa0001", thread="0a1b2c3d")
    assert es.rewind(proj, "main", ["aaaa0001"]) == {"rewound": 0, "files": []}
    assert es.reapply(proj, "main", ["aaaa0001"]) == {"reapplied": 0, "files": []}
    assert not any(e["undone"] for e in ledger(proj))

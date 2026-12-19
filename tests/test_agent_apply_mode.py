"""tests/test_agent_apply_mode.py - the agent's three apply modes.

review stages every edit, small is today's auto-apply, all writes every
validated edit straight away (own undo entry, the agent as actor); an edit
that touches a locked part is refused in every mode.
"""
import hashlib
import json
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import netloom as ev  # noqa: E402
import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")

PCB = "rc_led_zone.kicad_pcb"
SCH = "rc_led_zone.kicad_sch"


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..",
                                       "samples", "rc_led_zone"))
    path = str(tmp_path / "proj")
    shutil.copytree(src, path)
    return path


def digest(proj, name=PCB):
    with open(os.path.join(proj, name), "rb") as fh:
        return hashlib.md5(fh.read()).hexdigest()


def items(proj):
    return ac.execute_tool(proj, "model.list-items", {"kind": "pcb"})["items"]


def segs(proj):
    return items(proj)["segments"]


def footprint(proj, ref):
    return next(p for p in items(proj)["footprints"] if p["reference"] == ref)


def lock(proj, ref):
    """set the KiCad lock flag on one footprint of the board file."""
    path = os.path.join(proj, PCB)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    anchor = '(uuid "%s")' % footprint(proj, ref)["uuid"]
    start = text.rindex("(footprint ", 0, text.index(anchor))
    eol = text.index("\n", start)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text[:eol] + " locked" + text[eol:])


def move(proj, refs, mode):
    return ac.execute_tool(
        proj, "model.pcb.move-items",
        {"ids": [footprint(proj, r)["uuid"] for r in refs], "dx": 1, "dy": 0},
        apply_mode=mode)


def delete_seg(proj, mode, index=0):
    return ac.execute_tool(proj, "model.pcb.delete-items",
                           {"ids": [segs(proj)[index]["uuid"]]}, apply_mode=mode)


def test_review_stages_everything(proj):
    before = digest(proj)
    out = move(proj, ["C1"], "review")
    assert out["ok"] and out["applied"] is False and out["pending"], out
    assert digest(proj) == before and len(ev.read_ghosts(proj)) == 1


def test_small_applies_small_and_stages_destructive(proj):
    assert move(proj, ["C1"], "small")["applied"] is True
    out = delete_seg(proj, "small")
    assert out["applied"] is False and out["class"] == "destructive"


def test_old_bool_switch_maps_to_review_and_small(proj):
    assert ac.normalize_apply_mode(False) == "review"
    assert ac.normalize_apply_mode(None) == "review"
    assert ac.normalize_apply_mode(True) == "small"
    for mode in ac.APPLY_MODES:
        assert ac.normalize_apply_mode(mode) == mode
    assert move(proj, ["C1"], None)["applied"] is False
    out = ac.execute_tool(proj, "model.pcb.move-items",
                          {"ids": [footprint(proj, "C1")["uuid"]], "dx": 1, "dy": 0},
                          auto_apply_small=True)
    assert out["applied"] is True


def test_all_applies_what_small_would_stage(proj):
    before = digest(proj)
    out = delete_seg(proj, "all")
    assert out["ok"] and out["applied"] is True and "pending" not in out, out
    assert digest(proj) != before and ev.read_ghosts(proj) == []
    out = ac.execute_tool(proj, "model.pcb.set-track-width",
                          {"ids": [s["uuid"] for s in segs(proj)[:2]], "width": 0.5},
                          apply_mode="all")
    assert out["applied"] is True and ev.read_ghosts(proj) == []
    out = move(proj, ["C1", "R1"], "all")
    assert out["applied"] is True and ev.read_ghosts(proj) == []


def test_all_refuses_locked_footprint_and_stages_nothing(proj):
    lock(proj, "C1")
    before = digest(proj)
    out = move(proj, ["R1", "C1"], "all")
    assert out["ok"] is False and out["error"] == "locked" and out["refs"] == ["C1"], out
    assert digest(proj) == before and ev.read_ghosts(proj) == []


def test_all_validation_errors_match_review_and_write_nothing(proj):
    before = digest(proj)
    pad = items(proj)["pads"][0]["uuid"]
    cases = [
        ("model.pcb.move-items", {"ids": ["nope"], "dx": 1, "dy": 0}),
        ("model.pcb.move-items", {"ids": [segs(proj)[0]["uuid"]], "dx": "x", "dy": 0}),
        ("model.pcb.move-items", {"ids": [pad], "dx": 1, "dy": 0}),
        ("model.sch.add-label", {"text": 'a"(b', "at": [100, 100]}),
    ]
    for name, args in cases:
        out = ac.execute_tool(proj, name, args, apply_mode="all")
        assert out["ok"] is False, (name, out)
        assert out == ac.execute_tool(proj, name, args, apply_mode="review")
    assert digest(proj) == before and ev.read_ghosts(proj) == []


def test_all_undo_reverts_edits_in_reverse_with_agent_actor(proj):
    states = [digest(proj)]
    for _ in range(3):
        assert delete_seg(proj, "all")["applied"] is True
        states.append(digest(proj))
    ledger = edit_session.read_ledger(edit_session.ledger_path(proj))
    assert len(ledger) == 3
    assert {e["session"] for e in ledger} == {ac.AGENT_ACTOR}
    assert ac.AGENT_ACTOR and ac.AGENT_ACTOR != "you"
    for expect in reversed(states[:-1]):
        rep = ev.model_edit_apply(proj, {"kind": "pcb", "file": PCB, "op": "undo",
                                         "args": {}})
        assert rep["undone"] is True
        assert digest(proj) == expect


def test_unknown_mode_is_refused(proj):
    before = digest(proj)
    out = delete_seg(proj, "everything")
    assert out["ok"] is False and "apply mode" in out["error"]
    assert digest(proj) == before and ev.read_ghosts(proj) == []
    with pytest.raises(ValueError):
        ac.normalize_apply_mode("ALL")


class _Resp:
    def __init__(self, data):
        self.data = data

    def read(self):
        return json.dumps(self.data).encode()

    def close(self):
        pass


@needs_cli
def test_native_turn_in_all_mode_leaves_empty_queue(proj, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    uids = [s["uuid"] for s in segs(proj)][:2]
    calls = [("model.pcb.delete-items", {"ids": [uids[0]]}),
             ("model.pcb.set-track-width", {"ids": [uids[1]], "width": 0.5}),
             ("model.sch.add-label", {"text": "NETX", "at": [100, 100]})]
    payloads = [{"choices": [{"message": {"role": "assistant", "content": "",
                 "tool_calls": [{"id": "c%d" % i, "type": "function",
                                 "function": {"name": name.replace(".", "_"),
                                              "arguments": json.dumps(args)}}]}}]}
                for i, (name, args) in enumerate(calls)]
    payloads.append({"choices": [{"message": {"role": "assistant",
                                              "content": "done"}}]})
    # the board may still have open nets: the done gate asks for one extra round
    payloads.append(payloads[-1])
    monkeypatch.setattr(ac, "_urlopen",
                        lambda req, timeout=None: _Resp(payloads.pop(0)))
    result = ac.run_agent(proj, "tidy up", apply_mode="all")
    # the turn edited the board, so the answer ends with the done contract's status block
    assert result["ok"] and "done\n\nBoard status" in result["text"], result
    assert result["board_status"]["ran"] is True
    assert ev.read_ghosts(proj) == []
    with open(os.path.join(proj, SCH), encoding="utf-8") as fh:
        assert "NETX" in fh.read()
    with open(os.path.join(proj, PCB), encoding="utf-8") as fh:
        assert uids[0] not in fh.read()

"""tests/test_agent_edit_ops.py - what a live Claude Code turn could not do.

Found by driving the agent on samples/rc_led_zone (2026-11):

  1. "move C1 2 mm left" failed: model.list-items listed pads only, so the
     agent had no footprint uuid to hand to move-items.
  2. "change R1 to 470" and "widen the +3V3 tracks to 0.5 mm" had no tool.

Pinned here: the board listing carries footprints, the two new ops
(sch set-value, pcb set-track-width) validate, classify, stage as ghosts,
apply and undo byte for byte.
"""
import hashlib
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import netloom as ev  # noqa: E402
import agent_core as ac  # noqa: E402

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


def digest(proj, name):
    with open(os.path.join(proj, name), "rb") as fh:
        return hashlib.md5(fh.read()).hexdigest()


def board(proj):
    out = ac.execute_tool(proj, "model.list-items", {"kind": "pcb"})
    assert out["ok"], out
    return out


def apply_all(proj):
    for ghost in ev.read_ghosts(proj):
        report, error = ev.ghost_resolve(proj, ghost["id"], "apply")
        assert error is None, error


def undo(proj, kind, name):
    return ev.model_edit_apply(proj, {"kind": kind, "file": name,
                                      "op": "undo", "args": {}})["undone"]


# ---- 1. a part can be found and moved ------------------------------------- #

def test_board_listing_carries_footprints(proj):
    out = board(proj)
    fps = {f["reference"]: f for f in out["items"]["footprints"]}
    assert set(fps) == {"C1", "D1", "J1", "R1"}
    assert out["counts"]["footprints"] == 4
    assert fps["R1"]["value"] == "1k" and fps["C1"]["value"] == "100n"
    for fp in fps.values():
        assert ev.MODEL_EDIT_ITEM_ID_RE.fullmatch(fp["uuid"])
        assert len(fp["at"]) == 2 and fp["layer"] == "F.Cu"


def test_footprint_moves_by_its_listed_uuid(proj):
    c1 = next(f for f in board(proj)["items"]["footprints"] if f["reference"] == "C1")
    before = digest(proj, PCB)
    out = ac.execute_tool(proj, "model.pcb.move-items",
                          {"ids": [c1["uuid"]], "dx": -2, "dy": 0})
    assert out["ok"] and out["applied"] is False, out
    assert out["ghost"]["changed"][0]["kind"] == "footprint"
    assert digest(proj, PCB) == before          # staged, not written
    apply_all(proj)
    moved = next(f for f in board(proj)["items"]["footprints"] if f["reference"] == "C1")
    assert moved["at"] == [c1["at"][0] - 2, c1["at"][1]]
    assert undo(proj, "pcb", PCB) and digest(proj, PCB) == before


def test_moving_a_pad_says_what_is_movable_and_a_reference_names_its_footprint(proj):
    pad = next(p for p in board(proj)["items"]["pads"] if p["ref"] == "C1")
    for bad in (pad["uuid"], "ZZ9"):
        out = ac.execute_tool(proj, "model.pcb.move-items",
                              {"ids": [bad], "dx": 1, "dy": 0})
        assert out["ok"] is False
        assert "footprint" in out["error"] and "not a pad" in out["error"], out
    out = ac.execute_tool(proj, "model.pcb.move-items", {"ids": ["C1"], "dx": 1, "dy": 0})
    assert out["ok"], out


# ---- 2. track width ------------------------------------------------------- #

def test_set_track_width_gates_applies_and_undoes(proj):
    segs = [s for s in board(proj)["items"]["segments"] if s["net"] == "+3V3"]
    assert len(segs) == 3 and {s["width"] for s in segs} == {0.3}
    before = digest(proj, PCB)
    out = ac.execute_tool(proj, "model.pcb.set-track-width",
                          {"ids": [s["uuid"] for s in segs], "width": 0.5},
                          auto_apply_small=True)
    # routed copper: gated even with auto-apply on
    assert out["ok"] and out["applied"] is False and out["class"] == "destructive", out
    changed = out["ghost"]["changed"]
    assert len(changed) == 3
    assert all(c["old"]["width"] == 0.3 and c["new"]["width"] == 0.5 for c in changed)
    assert digest(proj, PCB) == before
    apply_all(proj)
    after = board(proj)["items"]["segments"]
    assert {s["width"] for s in after if s["net"] == "+3V3"} == {0.5}
    assert {s["width"] for s in after if s["net"] != "+3V3"} == {0.3}   # others untouched
    assert undo(proj, "pcb", PCB) and digest(proj, PCB) == before


def test_set_track_width_undo_restores_differing_widths(proj):
    segs = board(proj)["items"]["segments"]
    a, b = segs[0]["uuid"], segs[1]["uuid"]
    path = os.path.join(proj, PCB)
    model = ev.model_edit_model("pcb", path)
    model.set_track_width([a], 0.8)
    mixed = digest(proj, PCB)
    model.set_track_width([a, b], 0.4)
    assert model.undo() and digest(proj, PCB) == mixed
    widths = {s["uuid"]: s["width"] for s in model.items()["segments"]}
    assert widths[a] == 0.8 and widths[b] == 0.3


@pytest.mark.parametrize("width", [0, -1, 0.01, 10.5, "0.5", None, float("nan")])
def test_set_track_width_refuses_bad_widths(proj, width):
    seg = board(proj)["items"]["segments"][0]["uuid"]
    out = ac.execute_tool(proj, "model.pcb.set-track-width",
                          {"ids": [seg], "width": width})
    assert out["ok"] is False, out
    assert ev.read_ghosts(proj) == []


def test_set_track_width_on_pending_track_says_apply_first(proj):
    staged = ac.execute_tool(proj, "model.pcb.add-track",
                             {"points": [[100, 100], [101, 100]]})
    assert staged["ok"] and staged["applied"] is False, staged
    ghost_uuid = staged["ghost"]["added"][0]["uuid"]
    before = ev.read_ghosts(proj)
    out = ac.execute_tool(proj, "model.pcb.set-track-width",
                          {"ids": [ghost_uuid], "width": 0.5})
    assert out["ok"] is False and "applied first" in out["error"], out
    assert ghost_uuid in out["error"] and staged["pending"] in out["error"], out
    assert "not a track segment" not in out["error"]
    assert ev.read_ghosts(proj) == before


def test_set_track_width_unknown_uuid_still_not_a_segment(proj):
    ac.execute_tool(proj, "model.pcb.add-track", {"points": [[100, 100], [101, 100]]})
    out = ac.execute_tool(proj, "model.pcb.set-track-width",
                          {"ids": ["00000000-0000-0000-0000-000000000000"], "width": 0.5})
    assert out["ok"] is False and "not a track segment" in out["error"], out


def test_set_track_width_refuses_non_segments(proj):
    fp = board(proj)["items"]["footprints"][0]["uuid"]
    out = ac.execute_tool(proj, "model.pcb.set-track-width", {"ids": [fp], "width": 0.5})
    assert out["ok"] is False and "not a track segment" in out["error"]
    assert ev.read_ghosts(proj) == []


def test_width_schema_carries_the_bounds():
    fn = next(t["function"] for t in ac.tool_schemas()
              if t["function"]["name"] == "model.pcb.set-track-width")
    width = fn["parameters"]["properties"]["width"]
    assert (width["minimum"], width["maximum"]) == ev.MODEL_EDIT_TRACK_WIDTH
    assert "segment uuids" in fn["description"]


# ---- 3. symbol value ------------------------------------------------------ #

def r1(proj):
    out = ac.execute_tool(proj, "model.list-items", {"kind": "sch"})
    return next(s for s in out["items"]["symbols"] if s["reference"] == "R1")


@pytest.mark.parametrize("by", ["reference", "uuid"])
def test_set_value_stages_applies_and_undoes(proj, by):
    before = digest(proj, SCH)
    target = "R1" if by == "reference" else r1(proj)["uuid"]
    out = ac.execute_tool(proj, "model.sch.set-value", {"id": target, "value": "470"})
    assert out["ok"] and out["applied"] is False and out["class"] == "small", out
    assert digest(proj, SCH) == before
    apply_all(proj)
    assert r1(proj)["value"] == "470"
    assert undo(proj, "sch", SCH) and digest(proj, SCH) == before


def test_set_value_auto_applies_when_small_edits_may(proj):
    out = ac.execute_tool(proj, "model.sch.set-value", {"id": "R1", "value": "2k2"},
                          auto_apply_small=True)
    assert out["ok"] and out["applied"] is True, out
    assert r1(proj)["value"] == "2k2" and ev.read_ghosts(proj) == []


@pytest.mark.parametrize("tool,args", [
    ("model.sch.set-value", {"id": "R1", "value": 'a "b"'}),
    ("model.sch.set-value", {"id": "R1", "value": "a\\b"}),
    ("model.sch.add-label", {"text": 'N"1', "at": [45.72, 58.42]}),
])
def test_text_that_would_break_the_file_is_refused(proj, tool, args):
    """The models write quoted atoms verbatim; a quote or backslash produced a
    schematic kicad-cli could not load (exit 3). Refuse it at the boundary."""
    before = digest(proj, SCH)
    out = ac.execute_tool(proj, tool, args, auto_apply_small=True)
    assert out["ok"] is False and "cannot contain" in out["error"], out
    assert digest(proj, SCH) == before and ev.read_ghosts(proj) == []


def test_set_value_refuses_unknown_and_power_symbols(proj):
    out = ac.execute_tool(proj, "model.sch.set-value", {"id": "R9", "value": "1k"})
    assert out["ok"] is False and "not a symbol" in out["error"]
    listing = ac.execute_tool(proj, "model.list-items", {"kind": "sch"})
    power = next(s for s in listing["items"]["symbols"] if s["reference"].startswith("#PWR"))
    out = ac.execute_tool(proj, "model.sch.set-value", {"id": power["uuid"], "value": "VBUS"})
    assert out["ok"] is False and "power symbol" in out["error"]
    for bad in ("", "x" * 200, "a\nb"):
        out = ac.execute_tool(proj, "model.sch.set-value", {"id": "R1", "value": bad})
        assert out["ok"] is False, bad
    assert ev.read_ghosts(proj) == []


# ---- 4. policy and plumbing ----------------------------------------------- #

def test_new_ops_are_classified_explicitly():
    width = {"kind": "pcb", "op": "set-track-width", "args": {"ids": ["a"], "width": 0.5}}
    value = {"kind": "sch", "op": "set-value", "args": {"id": "R1", "value": "1k"}}
    assert ev.classify_request(width) == (True, "change of routed copper always gates")
    assert ev.classify_request(value) == (False, "single field edit")


def test_every_edit_tool_says_what_it_does():
    for tool in ac.tool_schemas():
        fn = tool["function"]
        if fn["name"].startswith("model.") and fn["name"] != "model.list-items":
            assert ": " in fn["description"] and len(fn["description"]) > 40, fn["name"]


def test_staged_width_change_is_seen_by_the_ghost_replay(proj, tmp_path):
    """pending_ghosts replays the queue in a sandbox: the new ops must replay."""
    segs = [s["uuid"] for s in board(proj)["items"]["segments"] if s["net"] == "+3V3"]
    ac.execute_tool(proj, "model.pcb.set-track-width", {"ids": segs, "width": 0.5})
    ac.execute_tool(proj, "model.sch.set-value", {"id": "R1", "value": "470"})
    sandbox = str(tmp_path / "sandbox")
    os.mkdir(sandbox)
    ac._copy_skeleton(proj, sandbox)
    for ghost in ev.read_ghosts(proj):
        ev.model_edit_apply(sandbox, {"kind": ghost["kind"], "file": ghost["file"],
                                      "op": ghost["op"], "args": ghost["args"]})
    with open(os.path.join(sandbox, PCB), encoding="utf-8") as fh:
        assert fh.read().count("(width 0.5)") == 3
    with open(os.path.join(sandbox, SCH), encoding="utf-8") as fh:
        assert '"Value" "470"' in fh.read()

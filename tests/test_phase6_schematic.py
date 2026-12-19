"""Schematic helpers of phase 6: cleanup with a review list, named sections
from the editor, quick-place keys and the agent's comment tools."""

import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core as ac  # noqa: E402
import sch_model  # noqa: E402
import settings_store  # noqa: E402
import view_cleanup  # noqa: E402
import view_commands as vc  # noqa: E402
from netloomcore.schematic import document as sch_document  # noqa: E402
from netloomcore import library  # noqa: E402

needs_libs = pytest.mark.skipif(library.find_symbol("Device:R") is None,
                                reason="KiCad symbol libraries not installed")

CLEANUP = os.path.join(ROOT, "samples", "cleanup")
MANIFEST = json.load(open(os.path.join(CLEANUP, "manifest.json")))
PLANTED = {item["uuid"] for items in MANIFEST["junk"].values() for item in items}
CONNECTED = {item["uuid"] for item in MANIFEST["look_alikes"]}


@pytest.fixture()
def junk():
    proj = tempfile.mkdtemp(prefix="cleanup-")
    shutil.copy(os.path.join(CLEANUP, "cleanup.kicad_sch"), proj)
    yield proj, os.path.join(proj, "cleanup.kicad_sch")
    shutil.rmtree(proj, ignore_errors=True)


@pytest.fixture()
def led():
    proj = tempfile.mkdtemp(prefix="p6-sch-")
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    yield proj, os.path.join(proj, "rc_led.kicad_sch")
    shutil.rmtree(proj, ignore_errors=True)


def doc_of(path):
    return sch_document.load_document(path)[0]


def partition(path):
    """Which part pins share a net, without net ids (power symbols are not parts)."""
    nets = [sorted(tuple(p) for p in n["pins"] if not p[0].startswith("#")) for n in doc_of(path)["nets"]]
    return sorted(n for n in nets if n)


# ---- cleanup ---------------------------------------------------------------- #

def test_the_review_list_finds_every_planted_item_and_nothing_connected(junk):
    proj, path = junk
    before = open(path, "rb").read()
    found = vc.preview_cleanup(path, proj)
    listed = {it["uuid"] for g in found["groups"] for it in g["items"]}
    assert listed == PLANTED
    assert not listed & CONNECTED
    assert found["count"] == len(PLANTED)
    assert [g["category"] for g in found["groups"]] == list(MANIFEST["junk"])
    for g in found["groups"]:
        assert g["label"] and len(g["items"]) == len(MANIFEST["junk"][g["category"]])
        assert all(it["at"] for it in g["items"])
    assert len(found["merges"]) == len(MANIFEST["merge"]["mergeable"])
    assert open(path, "rb").read() == before            # a preview writes nothing


def test_remove_is_one_undo_step_and_keeps_every_connection(junk):
    proj, path = junk
    ids = lambda: {x["uuid"]: json.dumps(x, sort_keys=True) for kind in ("wires", "labels", "no_connects", "symbols")
                   for x in doc_of(path)[kind]}
    before_items = ids()        # the generated fixture is hand-formatted, so compare items, not bytes
    before = partition(path)
    out = vc.apply("sch", path, proj, [{"op": "cleanup", "uuids": sorted(PLANTED), "merge": True}])
    assert out[0]["removed"] == len(PLANTED) and out[0]["merged"] == len(MANIFEST["merge"]["mergeable"])
    doc = doc_of(path)
    left = {x["uuid"] for kind in ("wires", "labels", "no_connects", "symbols") for x in doc[kind]}
    assert not left & PLANTED
    assert CONNECTED <= left | {u for run in MANIFEST["merge"]["mergeable"] for u in run["uuids"]}
    assert partition(path) == before
    # one pass, no cascade: what was only held by junk shows up in the next pass
    held_by_junk = {i["uuid"] for i in MANIFEST["look_alikes"] if "held by" in i.get("note", "")}
    again = {it["uuid"] for g in vc.preview_cleanup(path, proj)["groups"] for it in g["items"]}
    assert again <= held_by_junk
    vc.apply("sch", path, proj, [{"op": "undo"}])
    assert ids() == before_items


def test_only_ticked_items_go_and_a_merge_run_keeps_its_survivor(junk):
    proj, path = junk
    one = MANIFEST["junk"]["stray_no_connects"][0]["uuid"]
    out = vc.apply("sch", path, proj, [{"op": "cleanup", "uuids": [one], "merge": False}])
    assert out[0] == {"seq": out[0]["seq"], "removed": 1, "merged": 0}
    still = {it["uuid"] for g in vc.preview_cleanup(path, proj)["groups"] for it in g["items"]}
    assert still == PLANTED - {one}
    out = vc.apply("sch", path, proj, [{"op": "cleanup", "uuids": [], "merge": True}])
    assert out[0]["removed"] == 0 and out[0]["merged"] == len(MANIFEST["merge"]["mergeable"])
    wires = {w["uuid"] for w in doc_of(path)["wires"]}
    for run in MANIFEST["merge"]["mergeable"]:
        assert len(wires & set(run["uuids"])) == 1
    for pair in MANIFEST["merge"]["keep_apart"]:
        assert set(pair["uuids"]) <= wires


def test_cleanup_refuses_what_is_not_junk_or_nothing_at_all(junk):
    proj, path = junk
    before = open(path, "rb").read()
    connected = sorted(CONNECTED)[0]
    for cmd, word in (({"op": "cleanup", "uuids": [connected]}, "no longer removable"),
                      ({"op": "cleanup", "uuids": ["not-an-id"]}, "no longer removable"),
                      ({"op": "cleanup", "uuids": "x"}, "list"),
                      ({"op": "cleanup", "uuids": [], "merge": False}, "nothing chosen"),
                      ({"op": "cleanup", "uuids": [], "merge": "yes"}, "merge")):
        with pytest.raises(vc.CommandError, match=word):
            vc.apply("sch", path, proj, [cmd])
    assert open(path, "rb").read() == before


def test_the_agent_op_uses_the_same_finder(junk):
    proj, path = junk
    out = ac.execute_tool(proj, "model.sch.cleanup-dangling", {"file": "cleanup.kicad_sch"}, apply_mode="all")
    assert out.get("ok") and out.get("applied"), out
    left = view_cleanup.find(sch_model.SchModel.load(path, project=proj))
    assert {g["category"]: len(g["items"]) for g in left["groups"]} == {
        "dangling_wires": 0, "single_use_labels": 0, "stray_no_connects": 0,
        "unconnected_power_symbols": len(MANIFEST["junk"]["unconnected_power_symbols"])}
    assert partition(path) == partition(os.path.join(CLEANUP, "cleanup.kicad_sch"))


# ---- sections --------------------------------------------------------------- #

def test_a_section_from_the_selection_lists_its_members_in_the_document(led):
    proj, path = led
    doc = doc_of(path)
    assert doc["sections"] == []
    parts = [s for s in doc["symbols"] if s["ref"] in ("R1", "D1")]
    vc.apply("sch", path, proj, [{"op": "add-section", "name": "Output", "uuids": [s["uuid"] for s in parts]}])
    (sec,) = doc_of(path)["sections"]
    assert sec["name"] == "Output" and set(sec["members"]) >= {"R1", "D1"}
    x0, y0, x1, y1 = sec["rect"]
    for s in parts:
        b = s["bbox"]
        assert x0 <= b[0] and y0 <= b[1] and b[2] <= x1 and b[3] <= y1
    report = sch_model.validate_file(path)
    assert not (report["kicad_cli"] or "").startswith("rejected"), report


@pytest.mark.parametrize("title", list(sch_model.SECTION_TITLES))
def test_the_title_sits_where_it_was_asked_to(led, title):
    proj, path = led
    doc = doc_of(path)
    uuids = [s["uuid"] for s in doc["symbols"] if s["ref"] == "R1"]
    vc.apply("sch", path, proj, [{"op": "add-section", "name": "T", "uuids": uuids, "title": title}])
    doc = doc_of(path)
    (sec,) = doc["sections"]
    text = next(t for t in doc["texts"] if t["uuid"] == sec["title_id"])
    x0, y0, x1, y1 = sec["rect"]
    edge, side = title.split("-")
    assert (abs(text["at"][1] - y0) < 3) if edge == "top" else (abs(text["at"][1] - y1) < 3)
    want = {"left": x0, "center": (x0 + x1) / 2, "right": x1}[side]
    assert abs(text["at"][0] - want) < 3
    report = sch_model.validate_file(path)
    assert not (report["kicad_cli"] or "").startswith("rejected"), report


def test_moving_the_box_moves_its_parts_and_bad_requests_change_nothing(led):
    proj, path = led
    doc = doc_of(path)
    r1 = next(s for s in doc["symbols"] if s["ref"] == "R1")
    vc.apply("sch", path, proj, [{"op": "add-section", "name": "A", "refs": ["R1"]}])
    (sec,) = doc_of(path)["sections"]
    vc.apply("sch", path, proj, [{"op": "move-items", "uuids": [sec["id"]], "dx": 25.4, "dy": 0}])
    moved = next(s for s in doc_of(path)["symbols"] if s["ref"] == "R1")
    assert round(moved["at"][0] - r1["at"][0], 3) == 25.4
    before = open(path, "rb").read()
    for cmd, word in (({"op": "add-section", "name": "", "refs": ["R1"]}, "name"),
                      ({"op": "add-section", "name": "X", "refs": ["R99"]}, "R99"),
                      ({"op": "add-section", "name": "X", "uuids": ["nope"]}, "select"),
                      ({"op": "add-section", "name": "X", "refs": ["R1"], "title": "middle"}, "title")):
        with pytest.raises(vc.CommandError, match=word):
            vc.apply("sch", path, proj, [cmd])
    assert open(path, "rb").read() == before


# ---- quick-place keys ------------------------------------------------------- #

def test_quick_place_keys_default_validate_and_reset(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings.json"))
    rows = settings_store.public()["quick_place"]
    by_key = {r["key"]: r["lib_id"] for r in rows}
    assert by_key["r"] == "Device:R" and by_key["C"] == "Device:C" and by_key["D"] == "Device:LED"
    assert by_key["n"] == "power:GND" and by_key["v"] == "power:+3V3"
    assert not set(by_key) & set(settings_store.QUICK_PLACE_RESERVED)
    out = settings_store.write({"quick_place": [{"key": "z", "lib_id": "Device:R", "value": "10k"}]})
    assert out["quick_place"] == [{"key": "z", "lib_id": "Device:R", "value": "10k"}]
    for bad, word in (([{"key": "w", "lib_id": "Device:R"}], "already used"),
                      ([{"key": "c", "lib_id": "Device:C"}], "already used"),
                      ([{"key": "zz", "lib_id": "Device:R"}], "one letter"),
                      ([{"key": "z", "lib_id": "Resistor"}], "Library:Symbol"),
                      ([{"key": "z", "lib_id": "Device:R"}, {"key": "z", "lib_id": "Device:C"}], "twice"),
                      ([{"key": "z", "lib_id": "Device:R", "value": "a\nb"}], "value"),
                      ("r", "list")):
        with pytest.raises(ValueError, match=word):
            settings_store.write({"quick_place": bad})
    assert settings_store.public()["quick_place"][0]["key"] == "z"       # a refused save changes nothing
    assert settings_store.write({"quick_place": None})["quick_place"] == rows


@needs_libs
def test_a_quick_placed_part_takes_its_default_value(led):
    proj, path = led
    out = vc.apply("sch", path, proj, [{"op": "place-symbol", "lib_id": "Device:R", "at": [150, 150], "value": "10k"}])
    placed = next(s for s in doc_of(path)["symbols"] if s["ref"] == out[0]["reference"])
    assert placed["value"] == "10k" and placed["at"] == [150.0, 150.0] or placed["at"] == [149.86, 149.86]


# ---- agent tools for comments ------------------------------------------------ #

def test_the_agent_reads_comments_and_answers_only_as_the_agent(led):
    proj, path = led
    r1 = next(s for s in doc_of(path)["symbols"] if s["ref"] == "R1")
    made = vc.apply("sch", path, proj, [{"op": "add-comment", "anchors": [r1["uuid"]], "text": "Is 330R right?"}])
    out = ac.execute_tool(proj, "design.comments", {})
    assert out["ok"] and out["open"] == 1
    (thread,) = out["threads"]
    assert thread["parts"] == ["R1"] and thread["messages"][0] == {
        "author": "user", "text": "Is 330R right?", "ts": thread["messages"][0]["ts"]}
    out = ac.execute_tool(proj, "design.comment-reply", {"id": made[0]["id"], "text": "Yes, 9 mA."})
    assert out["ok"] and [m["author"] for m in out["threads"][0]["messages"]] == ["user", "agent"]
    stored = doc_of(path)["comments"][0]
    assert stored["thread"][1]["author"] == "agent" and stored["resolved"] is False
    import file_history
    assert file_history.list_versions(proj, "rc_led.kicad_sch")[0]["author"] == "agent"
    # refused: unknown thread, empty text, and any reply in a read-only ask turn
    assert "no comment" in ac.execute_tool(proj, "design.comment-reply", {"id": "x", "text": "y"})["error"]
    assert not ac.execute_tool(proj, "design.comment-reply", {"id": made[0]["id"], "text": " "})["ok"]
    refused = ac.execute_tool(proj, "design.comment-reply", {"id": made[0]["id"], "text": "y"}, read_only=True)
    assert not refused["ok"] and "read-only" in refused["error"]
    assert ac.execute_tool(proj, "design.comments", {}, read_only=True)["ok"]
    vc.apply("sch", path, proj, [{"op": "comment-resolve", "id": made[0]["id"]}])
    assert ac.execute_tool(proj, "design.comments", {})["threads"] == []
    assert len(ac.execute_tool(proj, "design.comments", {"resolved": True})["threads"]) == 1


def test_comment_tools_are_in_the_schema_and_the_reply_is_not_an_ask_tool():
    names = [t["function"]["name"] for t in ac.tool_schemas()]
    assert "design.comments" in names and "design.comment-reply" in names
    ask = [t["function"]["name"] for t in ac.tool_schemas(ask=True)]
    assert "design.comments" in ask and "design.comment-reply" not in ask
    with pytest.raises(vc.CommandError, match="author"):
        vc._apply_sch(None, {"op": "comment-reply", "id": "x", "text": "y", "author": "root"}, "")

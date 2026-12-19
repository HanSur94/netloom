"""agent_core.activity_of + the activity feed: the real tool contract."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import pytest  # noqa: E402
import activity  # noqa: E402
import agent_core  # noqa: E402


def test_read_tools_and_checks_carry_no_geometry():
    row = agent_core.activity_of("model.list-items", {"kind": "pcb"})
    assert row["tool"] == "model.list-items" and row["label"] == "reading the board"
    assert "at" not in row and "ids" not in row
    assert "at" not in row["place"] and "ids" not in row["place"]
    for name, label in (("run.kicad_drc", "running DRC"),
                        ("run.kicad_erc", "running ERC")):
        assert agent_core.activity_of(name, {})["label"] == label


def test_add_track_names_the_first_point():
    row = agent_core.activity_of("model.pcb.add-track",
                                 {"points": [[10, 12], [15, 12]], "width": 0.25})
    assert row["at"] == [10, 12] and row["label"] == "adding a track"


def test_add_via_uses_at():
    row = agent_core.activity_of("model.pcb.add-via", {"at": [3, 4]})
    assert row["at"] == [3, 4] and row["label"] == "adding a via"


def test_endpoint_move_reports_the_target_and_the_segment():
    row = agent_core.activity_of("model.pcb.move-track-endpoint",
                                 {"segment": "abc", "end": "start", "to": [7, 8]})
    assert row["at"] == [7, 8] and row["ids"] == ["abc"]


def test_move_and_delete_report_ids_and_a_count():
    assert agent_core.activity_of("model.pcb.move-items",
                                  {"ids": ["a", "b"], "dx": 1, "dy": 0})["label"] == "moving 2 items"
    assert agent_core.activity_of("model.pcb.delete-items",
                                  {"ids": ["a"]})["label"] == "deleting 1 item"


def test_unknown_tools_stay_generic_and_never_raise():
    assert agent_core.activity_of("weird.tool", None)["label"] == "working"


def test_feed_publishes_latest_and_goes_idle():
    activity.publish({"tool": "model.pcb.add-track", "label": "adding a track", "at": [1, 2]})
    assert activity.latest()["at"] == [1, 2] and not activity.latest().get("idle")
    before = activity.signature()
    activity.clear_row()
    assert activity.latest().get("idle") is True
    assert activity.signature() != before


def _all_tool_names():
    names = set()
    for ask in (False, True):
        names |= {t["function"]["name"] for t in agent_core.tool_schemas(ask=ask)}
    return sorted(names)


def test_every_tool_has_an_explicit_place():
    for name in _all_tool_names():
        assert name in agent_core._PLACES, name
        place = agent_core.activity_of(name, {})["place"]
        assert isinstance(place["tag"], str) and place["tag"]


def test_coverage_fails_when_a_place_is_missing(monkeypatch):
    table = dict(agent_core._PLACES)
    table.pop("run.bom")
    monkeypatch.setattr(agent_core, "_PLACES", table)
    with pytest.raises(AssertionError):
        test_every_tool_has_an_explicit_place()


def test_doc_tools_keep_position_with_a_doc_tag():
    for name in ("doc.search", "doc.read", "doc.view-image"):
        place = agent_core.activity_of(name, {})["place"]
        assert place["keep"] is True and place["tag"] == "doc"


def test_canvas_edits_carry_view_file_at_and_ids():
    row = agent_core.activity_of("model.pcb.add-track",
                                 {"points": [[1, 2], [3, 4]], "file": "a.kicad_pcb"})
    assert row["place"]["view"] == "pcb" and row["place"]["at"] == [1, 2]
    assert row["place"]["file"] == "a.kicad_pcb"
    row = agent_core.activity_of("model.pcb.move-items", {"ids": ["a", 3, "b"]})
    assert row["place"]["ids"] == ["a", "b"] and "file" not in row["place"]
    for op in ("add-via", "move-track-endpoint", "rotate-items", "delete-items",
               "set-track-width"):
        name = "model.sch." + op if op == "rotate-items" else "model.pcb." + op
        assert agent_core.activity_of(name, {})["place"]["view"] in ("pcb", "sch")
    for op in agent_core._SCH_OP_LABELS:
        assert agent_core.activity_of("model.sch." + op, {})["place"]["view"] == "sch"
    assert agent_core.activity_of("model.sch.rename-net", {"net_at": [5, 6]})["place"]["at"] == [5, 6]


def test_place_invents_no_geometry():
    for name in ("model.pcb.add-track", "model.pcb.add-via", "model.pcb.move-items",
                 "model.pcb.move-track-endpoint", "model.sch.rename-net",
                 "model.list-items"):
        place = agent_core.activity_of(name, {"points": [], "ids": "x", "at": "y",
                                              "file": 3})["place"]
        assert "at" not in place and "ids" not in place and "file" not in place


def test_list_items_place_follows_kind():
    for kind, label in (("pcb", "reading the board"), ("sch", "reading the schematic")):
        row = agent_core.activity_of("model.list-items", {"kind": kind})
        assert row["place"]["view"] == kind and row["label"] == label


def test_pane_mapping():
    expect = {"run.kicad_drc": "checks", "run.kicad_erc": "checks",
              "design.search-parts": "parts", "parts.datasheet": "datasheet",
              "parts.show-datasheet": "datasheet", "run.bom": "bom",
              "run.export-fab": "fab", "design.run-spice": "sim",
              "design.run-firmware": "sim",
              "design.board-setup": "board-setup", "design.set-netclass": "board-setup",
              "design.set-layers": "board-setup", "design.set-rules": "board-setup",
              "design.set-diff-pairs": "board-setup", "design.set-stackup": "board-setup",
              "design.comments": "comments", "design.comment-reply": "comments",
              "design.import-part": "library", "design.search-footprints": "library",
              "agent.ask": "chat"}
    for name, pane in expect.items():
        assert agent_core.activity_of(name, {})["place"]["pane"] == pane
    place = agent_core.activity_of("parts.datasheet", {"lcsc": "C1"})["place"]
    assert place["part"] == "C1"


def test_keep_marker_tools_and_unknown_tools():
    for name in ("agent.ghosts", "plan.read", "plan.update", "run.render", "run.netlist",
                 "design.new-files", "agent.propose-project", "design.autoroute"):
        assert agent_core.activity_of(name, {})["place"]["keep"] is True
    row = agent_core.activity_of("weird.tool", None)
    assert row["label"] == "working" and row["place"]["keep"] is True


@pytest.mark.parametrize("args", [None, [], "x", {"ids": 5, "at": "q", "file": 1,
                                                 "points": [], "to": 3, "segment": 4}])
def test_activity_of_never_raises(args):
    for name in _all_tool_names() + ["weird.tool"]:
        row = agent_core.activity_of(name, args)
        assert "\u00b7" not in row["label"] and row["place"]["tag"]


def test_place_carries_position_and_ids_from_any_argument_shape():
    move = dict(id="fp-U1", at=[10, 20], rot=0, layer="F.Cu")
    p = agent_core.activity_of("model.pcb.place-footprints", dict(file="b.kicad_pcb", moves=[move]))["place"]
    assert p["at"] == [10, 20] and p["ids"] == ["fp-U1"] and p["file"] == "b.kicad_pcb"
    p = agent_core.activity_of("model.sch.add-wire", dict(points=[[1, 2], [3, 4]]))["place"]
    assert p["at"] == [1, 2] and p["view"] == "sch"
    p = agent_core.activity_of("model.sch.add-label", dict(text="N", at=[5, 6]))["place"]
    assert p["at"] == [5, 6]
    assert "at" not in agent_core.activity_of("model.sch.add-wire", {})["place"]


LONG_REF = "0123456789abcdef" * 3  # 48 chars, longer than the 40 shown


def test_partgen_row_takes_draft_and_page_from_the_result():
    result = {"ok": True, "draft_ref": LONG_REF, "pages": [5, 7]}
    for name in ("parts.generate", "parts.generate-revise"):
        info = agent_core.activity_of(name, {"part": "NE555", "source": "x.pdf"},
                                      result)["partgen"]
        assert info["draft"] == LONG_REF[:40] and len(info["draft"]) == 40
        assert info["page"] == 5
        # revision.pages counts as a pages argument
        info = agent_core.activity_of(name, {"revision": {"pages": [9]}}, result)["partgen"]
        assert info["page"] == 9
        # the requested page wins over the result's
        info = agent_core.activity_of(name, {"pages": [2], "draft": "abc123"}, result)["partgen"]
        assert info["page"] == 2
        # a new draft_ref in the result replaces the input draft (reference or inline)
        assert info["draft"] == LONG_REF[:40]
        info = agent_core.activity_of(name, {"draft": {"part": "NE555"}}, result)["partgen"]
        assert info["draft"] == LONG_REF[:40]
        # without a usable draft_ref the input draft stays
        info = agent_core.activity_of(name, {"draft": "abc123"}, {"ok": True})["partgen"]
        assert info["draft"] == "abc123"
        info = agent_core.activity_of(name, {"draft": {"part": "NE555"}}, {"draft_ref": ""})["partgen"]
        assert info["draft"] == "inline"


def test_partgen_row_ignores_unusable_results():
    for result in (None, "tool error", {"ok": True}, {"draft_ref": "", "pages": []},
                   {"draft_ref": 7, "pages": ["3"]}, {"pages": [True]}):
        for name in ("parts.generate", "parts.generate-revise"):
            info = agent_core.activity_of(name, {"part": "NE555"}, result)["partgen"]
            assert "draft" not in info and "page" not in info


def test_partgen_tools_have_a_label_and_a_line():
    for name in ("parts.generate", "parts.generate-revise"):
        row = agent_core.activity_of(name, {"part": "NE555", "source": "ne555.pdf",
                                            "pages": [3, 4], "draft": "0123456789ab"})
        assert row["label"] == "building a part from its datasheet"
        assert row["place"]["pane"]
        info = row["partgen"]
        assert info["part"] == "NE555" and info["source"] == "ne555.pdf"
        assert info["page"] == 3
    gen = agent_core.activity_of("parts.generate", {"part": "NE555", "source": "x.pdf"})
    assert "page" not in gen["partgen"] and "draft" not in gen["partgen"]
    rev = agent_core.activity_of("parts.generate-revise",
                                 {"draft": "0123456789ab", "revision": {}})
    assert rev["partgen"]["draft"] == "0123456789ab"
    inline = agent_core.activity_of("parts.generate-revise",
                                    {"draft": {"part": "NE555", "pins": []}, "revision": {}})
    assert inline["partgen"]["part"] == "NE555" and inline["partgen"]["draft"] == "inline"
    done = agent_core.activity_of("parts.generate", {"part": "NE555", "source": "x.pdf"},
                                  {"ok": True, "errors": ["e1"], "lib_id": "parts:NE555",
                                   "draft_ref": "aaaabbbbcccc"})
    assert done["partgen"]["errors"] == ["e1"] and done["partgen"]["lib_id"] == "parts:NE555"
    assert done["partgen"]["draft"] == "aaaabbbbcccc"
    redone = agent_core.activity_of("parts.generate-revise",
                                    {"draft": "0123456789ab", "revision": {}},
                                    {"ok": True, "draft_ref": "ddddeeeeffff"})
    assert redone["partgen"]["draft"] == "ddddeeeeffff"

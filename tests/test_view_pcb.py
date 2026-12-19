"""view.pcb: layers, region, highlight and ratsnest are checked on the planned
SVG (no kicad-cli); the rendered PNG is skipped without a rasteriser."""
import asyncio
import os
import re
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core as ac  # noqa: E402
import board_run  # noqa: E402
import view_common as vc  # noqa: E402
import view_pcb as vp  # noqa: E402
from netloomcore.board.document import load_document  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "view", "two_resistors.kicad_pcb")
needs_render = pytest.mark.skipif(not vp.can_render(), reason="needs a rasteriser")


@pytest.fixture(scope="module")
def doc():
    return load_document(FIXTURE)[0]


@pytest.fixture
def project(tmp_path):
    shutil.copy(FIXTURE, tmp_path / "board.kicad_pcb")
    return str(tmp_path)


def drawn(doc, args):
    return vp.svg(doc, vp.plan(doc, args))


def layers_in(svg):
    return set(re.findall(r'data-layer="([^"]+)"', svg))


def elements(svg, **attrs):
    """the element tags of `svg` that carry all the given data-* attributes"""
    out = []
    for tag in re.findall(r"<(?:circle|polygon|polyline|line|text)\b[^>]*>", svg):
        if all('data-%s="%s"' % (k, v) in tag for k, v in attrs.items()):
            out.append(tag)
    return out


# ---- arguments and errors --------------------------------------------------- #

def test_whole_board_is_the_default_region(doc):
    p = vp.plan(doc, {})
    assert p["region"].box == (-2.0, -2.0, 32.0, 32.0)
    assert p["args"]["zoom"] == "fit"


def test_size_is_capped_at_1600(doc):
    assert vp.plan(doc, {"size": 5000})["args"]["size"] == 1600


@pytest.mark.parametrize("region,box", [
    ("R1", (7.8, 8.8, 12.2, 11.2)),
    ([5, 6, 15, 16], (5, 6, 15, 16)),
    ("N2", None),
])
def test_region_forms(doc, region, box):
    p = vp.plan(doc, {"region": region})
    if box:
        assert p["region"].box == pytest.approx(box, abs=0.7)
    assert p["region"].box[2] > p["region"].box[0]


def test_pad_region_and_margin(doc):
    plain = vp.plan(doc, {"region": "R1.1"})["region"]
    wider = vp.plan(doc, {"region": "R1.1", "margin": 3})["region"]
    assert wider.box[2] - wider.box[0] == pytest.approx(plain.box[2] - plain.box[0] + 6)
    assert plain.box[0] < 9 < plain.box[2]


def test_selection_region(doc):
    p = vp.plan(doc, {"region": "selection"}, selection=["R2"])
    assert p["region"].label == "selection"
    assert p["region"].box[0] > 15


@pytest.mark.parametrize("region,name", [("U9", "U9"), ("R1.9", "R1.9"),
                                         ("U9.1", "U9"), ("NOPE", "NOPE")])
def test_unknown_region_names_are_errors(doc, region, name):
    with pytest.raises(vc.ViewError) as exc:
        vp.plan(doc, {"region": region})
    assert name in str(exc.value)


def test_same_error_texts_as_view_schematic(doc):
    for args in ({"margin": -1}, {"zoom": 0}, {"size": "big"}, {"region": [1, 2]}):
        with pytest.raises(vc.ViewError) as pcb:
            vp.plan(doc, args)
        with pytest.raises(vc.ViewError) as ref:
            vc.parse_view_args(args)
        assert str(pcb.value) == str(ref.value)


# ---- layers ----------------------------------------------------------------- #

def test_friendly_and_raw_layer_names(doc):
    assert vp.resolve_layers(["front copper"], doc) == ["F.Cu"]
    assert vp.resolve_layers(["back copper"], doc) == ["B.Cu"]
    assert vp.resolve_layers(["silkscreen front"], doc) == ["F.SilkS"]
    assert vp.resolve_layers(["silkscreen back"], doc) == ["B.SilkS"]
    assert vp.resolve_layers(["silkscreen"], doc) == ["B.SilkS", "F.SilkS"]
    assert vp.resolve_layers(["board outline"], doc) == ["Edge.Cuts"]
    assert vp.resolve_layers(["courtyard"], doc) == ["B.CrtYd", "F.CrtYd"]
    assert vp.resolve_layers(["F.Cu", "Edge.Cuts"], doc) == ["F.Cu", "Edge.Cuts"]
    assert vp.resolve_layers(["F.Silkscreen"], doc) == ["F.SilkS"]
    assert vp.resolve_layers(["Front  Copper"], doc) == ["F.Cu"]


def test_default_layers_are_documented_and_used(doc):
    assert layers_in(drawn(doc, {})) == {"F.Cu", "B.Cu", "F.SilkS", "B.SilkS", "Edge.Cuts"}


def test_unknown_layer_lists_the_friendly_names(doc):
    with pytest.raises(vc.ViewError) as exc:
        vp.plan(doc, {"layers": ["front copper", "unobtainium"]})
    text = str(exc.value)
    assert "unobtainium" in text and "raw KiCad layer names" in text
    for name in vp.FRIENDLY_LAYERS:
        assert name in text


def test_only_the_chosen_layers_appear(doc):
    svg = drawn(doc, {"layers": ["back copper"]})
    assert layers_in(svg) == {"B.Cu"}
    assert elements(svg, layer="B.Cu")
    assert not elements(svg, layer="F.Cu") and not elements(svg, layer="F.SilkS")
    front = drawn(doc, {"layers": ["front copper", "board outline"]})
    assert layers_in(front) == {"F.Cu", "Edge.Cuts"}
    assert elements(front, layer="Edge.Cuts") and elements(front, kind="pad")
    sil = drawn(doc, {"layers": ["silkscreen front"]})
    assert layers_in(sil) == {"F.SilkS"}
    assert elements(sil, kind="text") and not elements(sil, kind="pad")


def test_back_copper_holds_the_back_part_and_the_via(doc):
    svg = drawn(doc, {"layers": ["back copper"]})
    assert {t.split('data-pad="')[1].split('"')[0] for t in elements(svg, kind="pad")} \
        == {"R3.1", "R3.2"}
    assert len(elements(svg, kind="via")) == 1
    assert len(elements(drawn(doc, {"layers": ["front copper"]}), kind="via")) == 1


# ---- highlight -------------------------------------------------------------- #

def test_highlighted_net_is_accent_and_other_copper_is_muted(doc):
    svg = drawn(doc, {"layers": ["front copper", "back copper"], "highlight": "N1"})
    copper = [t for t in elements(svg) if "data-net" in t]
    assert copper
    for tag in copper:
        if 'data-net="N1"' in tag:
            assert ACCENT in tag and "data-highlight" in tag
        else:
            assert ACCENT not in tag and "data-muted" in tag and "opacity" in tag
    kinds = {re.search(r'data-kind="(\w+)"', t).group(1)
             for t in copper if 'data-net="N1"' in t}
    assert kinds == {"pad", "track"}


def test_highlight_covers_tracks_and_vias(doc):
    svg = drawn(doc, {"layers": ["front copper", "back copper"], "highlight": ["N2"]})
    lit = {re.search(r'data-kind="(\w+)"', t).group(1)
           for t in elements(svg, net="N2", highlight="1")}
    assert lit == {"pad", "track", "via"}


def test_without_highlight_nothing_is_muted(doc):
    svg = drawn(doc, {})
    assert ACCENT not in svg and "data-muted" not in svg


def test_highlight_a_reference_or_a_pad(doc):
    ref = drawn(doc, {"highlight": "R1"})
    assert {t.split('data-pad="')[1].split('"')[0]
            for t in elements(ref, kind="pad", highlight="1")} == {"R1.1", "R1.2"}
    pad = drawn(doc, {"highlight": "R2.1"})
    assert len(elements(pad, kind="pad", highlight="1")) == 1


def test_highlighting_an_unknown_name_is_an_error(doc):
    with pytest.raises(vc.ViewError) as exc:
        vp.plan(doc, {"highlight": ["N1", "GHOST"]})
    assert "GHOST" in str(exc.value)


# ---- ratsnest --------------------------------------------------------------- #

def test_ratsnest_draws_every_unrouted_connection(doc):
    assert doc["unrouted"] == 1
    lines = elements(drawn(doc, {"ratsnest": True}), kind="airwire")
    assert len(lines) == len(doc["ratsnest"]) == 1
    w = doc["ratsnest"][0]
    for key, val in (("x1", w["a"][0]), ("y1", w["a"][1]),
                     ("x2", w["b"][0]), ("y2", w["b"][1])):
        assert '%s="%.4f"' % (key, val) in lines[0]
    assert 'data-net="N3"' in lines[0]


@pytest.mark.parametrize("args", [{}, {"ratsnest": False}])
def test_no_airwires_unless_asked(doc, args):
    assert not elements(drawn(doc, args), kind="airwire")


def test_ratsnest_must_be_a_boolean(doc):
    with pytest.raises(vc.ViewError):
        vp.plan(doc, {"ratsnest": "yes"})


# ---- caption ---------------------------------------------------------------- #

def test_caption_names_file_layers_zoom_and_region(doc):
    cap = vp.plan(doc, {"layers": ["front copper", "board outline"], "zoom": 4,
                        "region": [5, 6, 15, 16]})["caption"]
    assert "two_resistors.kicad_pcb" in cap
    assert "F.Cu" in cap and "Edge.Cuts" in cap
    assert "zoom 4" in cap and "5,6–15,16 mm" in cap


# ---- tool wiring ------------------------------------------------------------ #

def test_view_pcb_is_an_ask_tool_without_the_project_lock():
    assert "view.pcb" in ac.ASK_TOOLS and "view.pcb" in ac.UNLOCKED_TOOLS
    assert "view.pcb" in {t["function"]["name"] for t in ac.tool_schemas(ask=True)}


def test_view_pcb_has_a_label_and_a_view_tag():
    assert ac._LABELS["view.pcb"] == "looking at the board"
    assert ac._PLACES["view.pcb"] == {"tag": "pcb", "view": "pcb"}


def test_view_pcb_is_in_the_board_and_drc_stages():
    by = {s["id"]: s["tools"] for s in board_run.STAGES}
    assert "view.pcb" in by["board"] and "view.pcb" in by["drc"]


def test_errors_come_back_as_ok_false(project):
    before = sorted(os.listdir(project))
    res = ac.execute_tool(project, "view.pcb", {"region": "U9"}, read_only=True)
    assert res["ok"] is False and "U9" in res["error"]
    res = ac.execute_tool(project, "view.pcb", {"layers": ["nope"]}, read_only=True)
    assert res["ok"] is False and "front copper" in res["error"]
    assert sorted(os.listdir(project)) == before


@needs_render
def test_rendered_image_changes_no_file(project):
    before = {n: os.path.getmtime(os.path.join(project, n)) for n in os.listdir(project)}
    res = ac.execute_tool(project, "view.pcb", {"ratsnest": True, "highlight": "N1"},
                          read_only=True)
    png, caption = vc.image_of(res)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert "board.kicad_pcb" in caption
    assert res["unrouted"] == 1
    assert {n: os.path.getmtime(os.path.join(project, n)) for n in os.listdir(project)} == before


@needs_render
def test_over_mcp_image_plus_caption(project):
    pytest.importorskip("fastmcp")
    import mcp_server
    from fastmcp import Client
    server = mcp_server.build(project, read_only=True)

    async def run():
        async with Client(server) as client:
            return await client.call_tool("view.pcb", {"region": "R1"})
    out = asyncio.run(run())
    assert [c.type for c in out.content] == ["image", "text"]


ACCENT = vp.ACCENT


# ---- DRC markers ------------------------------------------------------------ #

DRC_FIXTURE = os.path.join(ROOT, "tests", "fixtures", "view", "two_resistors.drc.json")


@pytest.fixture
def stored(project):
    """a project whose board has a stored DRC report (no kicad-cli needed)"""
    import json
    board = os.path.join(project, "board.kicad_pcb")
    with open(DRC_FIXTURE) as fh:
        vp.save_drc_report(project, board, json.load(fh))
    os.utime(board, (1, 1))                    # the report is newer than the board
    return project


def test_markers_sit_at_the_violation_positions_in_the_region(doc, stored):
    drc = vp.load_drc_report(stored, os.path.join(stored, "board.kicad_pcb"))
    doc_plan = vp.plan(doc, {"drc": True}, drc=drc)
    svg = vp.svg(doc, doc_plan)
    rings = elements(svg, kind="drc-marker")
    got = sorted(tuple(float(v) for v in re.findall(r'c[xy]="([-\d.]+)"', t)) for t in rings)
    assert got == [(10.5, 10.25), (20.0, 9.0)]       # (400,300) is far off the board
    assert "2 DRC markers" in doc_plan["caption"]
    assert "1 more outside the region" in doc_plan["caption"]
    assert "1 violations without a position" in doc_plan["caption"]
    assert doc_plan["drc"] == {"markers": 2, "outside_region": 1,
                               "without_position": 1, "stale": False}


def test_a_region_keeps_only_the_markers_inside_it(doc, stored):
    drc = vp.load_drc_report(stored, os.path.join(stored, "board.kicad_pcb"))
    doc_plan = vp.plan(doc, {"drc": True, "region": "R1"}, drc=drc)
    assert doc_plan["markers"] == [(10.5, 10.25)]
    assert "1 DRC markers" in doc_plan["caption"]


def test_no_markers_unless_asked(doc, stored):
    drc = vp.load_drc_report(stored, os.path.join(stored, "board.kicad_pcb"))
    doc_plan = vp.plan(doc, {}, drc=drc)
    assert not elements(vp.svg(doc, doc_plan), kind="drc-marker")
    assert "DRC" not in doc_plan["caption"]


def test_drc_without_a_stored_report_asks_for_run_kicad_drc(project):
    before = sorted(os.listdir(project))
    res = ac.execute_tool(project, "view.pcb", {"drc": True}, read_only=True)
    assert res["ok"] is False and "run.kicad_drc" in res["error"]
    assert sorted(os.listdir(project)) == before        # nothing was run or written


@needs_render
def test_view_pcb_reads_the_stored_report_through_the_tool(stored):
    res = ac.execute_tool(stored, "view.pcb", {"drc": True}, read_only=True)
    assert res["ok"] is True and res["drc"]["markers"] == 2
    assert "2 DRC markers" in res["caption"]


def test_an_old_report_is_flagged_as_stale(doc, stored):
    board = os.path.join(stored, "board.kicad_pcb")
    os.utime(board, None)                               # board now newer than report
    os.utime(vp.drc_report_path(stored, board), (1, 1))
    doc_plan = vp.plan(doc, {"drc": True}, drc=vp.load_drc_report(stored, board))
    assert "may be stale" in doc_plan["caption"]


def test_drc_must_be_a_boolean(doc):
    with pytest.raises(vc.ViewError, match="drc"):
        vp.plan(doc, {"drc": "yes"})

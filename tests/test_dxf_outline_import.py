"""DXF outline import: text -> plan -> Edge.Cuts on the board, and its routes."""

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
sys.path.insert(0, HERE)

import agent_board  # noqa: E402
import dxf_outline  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_commands  # noqa: E402
import view_outline  # noqa: E402
from test_agent_new_project import call, empty, needs_cli  # noqa: E402,F401
from test_board_outline_shapes import edge_text, heads, pcb, raw  # noqa: E402

FILE = "blink.kicad_pcb"


@pytest.fixture(autouse=True)
def plain_reader(monkeypatch):
    """These tests feed minimal hand-written DXF text, which the built-in reader reads.
    ezdxf (installed in CI, not everywhere) is strict and refuses such text, so hide it."""
    monkeypatch.setitem(sys.modules, "ezdxf", None)


def dxf(entities, layers=("OUTLINE",), units=4):
    """A minimal ASCII DXF: entities = [(type, layer, {code: value | [values]})]."""
    out = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", str(units), "0", "ENDSEC",
           "0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER"]
    for name in layers:
        out += ["0", "LAYER", "2", name, "70", "0"]
    out += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for kind, layer, groups in entities:
        if kind == "LWPOLYLINE":  # ezdxf (strict) wants the subclass markers; the built-in reader skips them
            out += ["0", kind, "5", "%X" % (0x100 + len(out)), "100", "AcDbEntity", "8", layer, "100", "AcDbPolyline"]
        else:
            out += ["0", kind, "8", layer]
        for code, value in groups:
            out += [str(code), str(value)]
    out += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out) + "\n"


def line(a, b, layer="OUTLINE"):
    return ("LINE", layer, [(10, a[0]), (20, a[1]), (11, b[0]), (21, b[1])])


def circle(c, r, layer="OUTLINE"):
    return ("CIRCLE", layer, [(10, c[0]), (20, c[1]), (40, r)])


def board_dxf(w=40, h=30, holes=True, extra=()):
    """w x h with a rounded top-right corner (an ARC), an LWPOLYLINE slot and two 3.2 mm circles."""
    r = 5
    ents = [line((0, 0), (w, 0)), line((w, 0), (w, h - r)),
            ("ARC", "OUTLINE", [(10, w - r), (20, h - r), (40, r), (50, 0), (51, 90)]),
            line((w - r, h), (0, h)), line((0, h), (0, 0)),
            ("LWPOLYLINE", "OUTLINE", [(90, 4), (70, 1), (10, 10), (20, 10), (10, 20), (20, 10),
                                       (10, 20), (20, 14), (10, 10), (20, 14)])]
    if holes:
        ents += [circle((4, 4), 1.6), circle((w - 4, 4), 1.6)]
    return dxf(ents + list(extra), layers=("0", "OUTLINE", "NOTES"))


@pytest.fixture(autouse=True)
def plain_reader(monkeypatch):
    """These tests feed hand-written ASCII DXF text, which is what the built-in reader reads.
    ezdxf, when installed (CI), is stricter (subclass markers) and adds a Defpoints layer, so
    keep it out and make the result the same on every machine."""
    monkeypatch.setitem(sys.modules, "ezdxf", None)


@pytest.fixture
def board(empty):
    assert call(empty, "design.new-files")["ok"]
    return empty


def post(root, action, **body):
    return view_outline.post(view_outline.PREFIX + action, body, root)


def refused(root, action, **body):
    with pytest.raises(api.ApiError) as exc:
        post(root, action, **body)
    return exc.value


# ---- the built-in reader ------------------------------------------------------ #

def test_plain_reader_finds_layers_and_joins_the_loops():
    text = board_dxf()
    assert dxf_outline.layers_of_text(text) == ["0", "OUTLINE", "NOTES"]
    plan = dxf_outline.plan_text(text, "OUTLINE")
    assert len(plan["loops"]) == 4 and plan["unit"] == "mm"
    assert round(plan["width_mm"], 6) == 40 and round(plan["height_mm"], 6) == 30
    assert [lp["hole_candidate"] for lp in plan["loops"]].count(True) == 2
    kinds = sorted(s["kind"] for lp in plan["loops"] for s in lp["segments"])
    assert kinds.count("arc") == 1 and kinds.count("circle") == 2


def test_plain_reader_scales_inches_and_reports_the_unit():
    plan = dxf_outline.plan_text(dxf([line((0, 0), (1, 0)), line((1, 0), (1, 1)),
                                      line((1, 1), (0, 1)), line((0, 1), (0, 0))], units=1),
                                 "OUTLINE")
    assert plan["unit"] == "in" and round(plan["width_mm"], 6) == 25.4


@pytest.mark.parametrize("text,word", [("", "empty"), ("hello\nworld\n", "not a valid DXF"),
                                       ("0\nEOF\n", "not a valid DXF")])
def test_text_that_is_no_dxf_is_refused(text, word):
    with pytest.raises(dxf_outline.DxfOutlineError) as exc:
        dxf_outline.layers_of_text(text)
    assert word in str(exc.value)


def test_oversized_text_is_refused():
    with pytest.raises(dxf_outline.DxfOutlineError) as exc:
        dxf_outline.layers_of_text("0\n" * (dxf_outline.MAX_DXF_BYTES // 2 + 1))
    assert "over" in str(exc.value)


# ---- preview ------------------------------------------------------------------ #

def test_preview_lists_layers_then_the_loops_of_a_layer_and_writes_nothing(board):
    before = raw(board)
    ledger = sorted(os.listdir(board))
    first = post(board, "dxf-preview", dxf=board_dxf())
    assert first["layers"] == ["0", "OUTLINE", "NOTES"] and first["plan"] is None
    plan = post(board, "dxf-preview", dxf=board_dxf(), layer="OUTLINE")["plan"]
    assert plan["width_mm"] == 40 and plan["height_mm"] == 30 and plan["loops"] == 4
    assert len(plan["holes"]) == 2 and plan["holes"][0]["diameter"] == 3.2
    xs = [p[0] for g in plan["graphics"] for p in g["points"]]
    assert min(xs) == 0                       # drawn from its own top-left corner
    assert raw(board) == before and sorted(os.listdir(board)) == ledger


def test_preview_and_import_use_the_same_loops(board):
    plan = post(board, "dxf-preview", dxf=board_dxf(), layer="OUTLINE")["plan"]
    out = post(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE")["result"]
    assert out["graphics"] == len(plan["graphics"]) + len(plan["holes"])
    assert out["size"] == [plan["width_mm"], plan["height_mm"]]


# ---- import ------------------------------------------------------------------- #

def test_import_writes_lines_arcs_and_circles_as_one_undoable_step(board):
    before = raw(board)
    out = post(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE")
    assert out["result"]["outline"] == [100.0, 100.0, 140.0, 130.0]
    assert out["result"]["holes"] == []
    got = heads(board)
    assert got.count("line") == 8 and got.count("arc") == 1 and got.count("circle") == 2
    assert out["document"]["file"] == FILE
    view_commands.apply("pcb", pcb(board), board, [{"op": "undo"}])
    assert raw(board) == before


def test_holes_option_turns_the_candidate_circles_into_npth_holes(board):
    out = post(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE", holes=True)["result"]
    assert [h["diameter"] for h in out["holes"]] == [3.2, 3.2]
    assert "circle" not in heads(board)
    text = raw(board).decode()
    assert text.count("np_thru_hole") == 2 and "(drill 3.2)" in text
    refs = {h["ref"] for h in out["holes"]}
    fps = {f["reference"] for f in view_commands._model("pcb", pcb(board), board).footprints()}
    assert refs <= fps and len(refs) == 2


def test_an_open_loop_is_refused_and_the_board_is_untouched(board):
    before = raw(board)
    text = dxf([line((0, 0), (40, 0)), line((40, 0), (40, 30)), line((40, 30), (0, 30))])
    err = refused(board, "dxf-import", dxf=text, layer="OUTLINE")
    assert err.code == 422 and "open" in err.reason.lower()
    assert refused(board, "dxf-preview", dxf=text, layer="OUTLINE").code == 422
    assert raw(board) == before


def test_a_board_with_an_outline_is_refused(board):
    assert call(board, "design.board-outline", width=30, height=20)["ok"]
    before = raw(board)
    err = refused(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE")
    assert err.code == 409 and "already has an outline" in err.reason
    assert raw(board) == before


@pytest.mark.parametrize("body,code", [
    ({"layer": "OUTLINE"}, 400),                                  # no dxf
    ({"dxf": 5, "layer": "OUTLINE"}, 400),
    ({"dxf": "x", "layer": "OUTLINE"}, 422),
    ({"dxf": None, "layer": "NOPE"}, 400),
])
def test_malformed_import_requests_are_4xx(board, body, code):
    before = raw(board)
    assert refused(board, "dxf-import", **body).code == code
    assert raw(board) == before


def test_unknown_layer_bad_options_and_missing_board_are_4xx(board):
    assert refused(board, "dxf-import", dxf=board_dxf(), layer="NOPE").code == 422
    assert refused(board, "dxf-import", dxf=board_dxf()).code == 400
    assert refused(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE", holes="yes").code == 400
    assert refused(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE", file="no.kicad_pcb").code == 404
    assert refused(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE", at="x").code == 400
    assert refused(board, "dxf-import", dxf=board_dxf(), layer="NOTES").code == 422   # nothing on it
    assert refused(board, "nope").code == 404


def test_a_dxf_in_the_wrong_unit_is_refused_with_the_size(board):
    big = dxf([line((0, 0), (40, 0)), line((40, 0), (40, 30)), line((40, 30), (0, 30)),
               line((0, 30), (0, 0))], units=6)                   # metres
    err = refused(board, "dxf-import", dxf=big, layer="OUTLINE")
    assert err.code == 400 and "units" in err.reason


# ---- presets ------------------------------------------------------------------ #

@pytest.mark.parametrize("args,shapes", [
    ({"shape": "rect", "width": 30, "height": 20}, ["rect"]),
    ({"shape": "rounded", "width": 50, "height": 30, "corner_radius": 5}, ["arc"] * 4 + ["line"] * 4),
    ({"shape": "circle", "diameter": 40}, ["circle"]),
    ({"shape": "polygon", "points": [[0, 0], [30, 0], [15, 20]]}, ["line"] * 3),
])
def test_presets_draw_what_the_agent_tool_draws(board, empty, args, shapes):
    out = post(board, "preset", **args)
    assert out["result"]["ok"] and heads(board) == sorted(shapes)
    via_api = edge_text(board)
    view_commands.apply("pcb", pcb(board), board, [{"op": "undo"}])
    assert call(board, "design.board-outline", **args)["ok"]
    strip = lambda forms: [f.split("(uuid")[0] for _h, f in forms]
    assert strip(edge_text(board)) == strip(via_api)


def test_preset_refusals_match_the_tool(board):
    assert refused(board, "preset", shape="star").code == 400
    err = refused(board, "preset", shape="rounded", width=50, height=30)
    assert err.code == 400 and "corner_radius" in err.reason
    assert refused(board, "preset", shape="rounded", width=50, height=30, corner_radius=99).code == 400
    post(board, "preset", shape="circle", diameter=40)
    err = refused(board, "preset", shape="rect", width=30, height=20)
    assert err.code == 409 and "already has an outline" in err.reason


# ---- KiCad -------------------------------------------------------------------- #

@needs_cli
@pytest.mark.parametrize("holes", [False, True])
def test_kicad_accepts_the_imported_outline(board, holes):
    post(board, "dxf-import", dxf=board_dxf(), layer="OUTLINE", holes=holes)
    report = str(call(board, "run.kicad_drc"))
    assert "invalid_outline" not in report and "malformed" not in report.lower()

"""design.board-outline: rounded, circle and polygon shapes next to the rectangle."""

import math
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
sys.path.insert(0, HERE)

import agent_core as ac  # noqa: E402
import view_commands  # noqa: E402
from test_agent_new_project import call, empty, needs_cli  # noqa: E402,F401


@pytest.fixture
def board(empty):
    assert call(empty, "design.new-files")["ok"]
    return empty


def pcb(path):
    return os.path.join(path, "blink.kicad_pcb")


def raw(path):
    with open(pcb(path), "rb") as fh:
        return fh.read()


def edge_text(path):
    """Every Edge.Cuts gr_* form of the board file, as (head, text)."""
    text = raw(path).decode()
    out = []
    for m in re.finditer(r"\(gr_(line|arc|circle|rect|poly)\b", text):
        depth, i = 0, m.start()
        while True:
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
            if depth == 0:
                break
        form = text[m.start():i]
        if '"Edge.Cuts"' in form:
            out.append((m.group(1), form))
    return out


def nums(form, key):
    m = re.search(r"\(%s ([-\d.]+) ([-\d.]+)\)" % key, form)
    return float(m.group(1)), float(m.group(2))


def heads(path):
    return sorted(h for h, _ in edge_text(path))


def test_rect_and_no_shape_are_as_before(board):
    out = call(board, "design.board-outline", width=30, height=20, at=[50, 60])
    assert out["ok"] and out["outline"] == [50.0, 60.0, 80.0, 80.0]
    assert out["size"] == [30.0, 20.0] and out["how"] == "given size"
    assert heads(board) == ["rect"]


def test_rect_shape_is_the_same_as_no_shape(board):
    out = call(board, "design.board-outline", shape="rect", width=30, height=20)
    assert out["ok"] and out["size"] == [30.0, 20.0] and heads(board) == ["rect"]


def test_rounded_outline_is_a_closed_chain_of_4_lines_and_4_arcs(board):
    out = call(board, "design.board-outline", shape="rounded", width=50, height=30,
               corner_radius=5)
    assert out["ok"] and out["size"] == [50, 30]
    assert out["outline"] == [100.0, 100.0, 150.0, 130.0]
    assert heads(board) == ["arc"] * 4 + ["line"] * 4
    ends, xs, ys = [], [], []
    for head, form in edge_text(board):
        a, b = nums(form, "start"), nums(form, "end")
        ends += [a, b]
        xs += [a[0], b[0]]
        ys += [a[1], b[1]]
        if head == "arc":
            m = nums(form, "mid")
            assert math.dist(a, b) / math.sqrt(2) == pytest.approx(5, abs=1e-3)
            # a quarter arc: mid is half way round, a chord of 2 r sin(pi / 8) from the start
            assert math.dist(a, m) == pytest.approx(2 * 5 * math.sin(math.pi / 8), abs=1e-3)
    for p in ends:
        assert sum(1 for q in ends if math.dist(p, q) < 1e-6) == 2
    assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((100, 100, 150, 130))


def test_circle_outline(board):
    out = call(board, "design.board-outline", shape="circle", diameter=40, at=[10, 20])
    assert out["ok"] and out["size"] == [40, 40] and out["outline"] == [10.0, 20.0, 50.0, 60.0]
    (head, form), = edge_text(board)
    assert head == "circle"
    c, e = nums(form, "center"), nums(form, "end")
    assert c == pytest.approx((30, 40)) and math.dist(c, e) == pytest.approx(20)


@pytest.mark.parametrize("pts", [[[0, 0], [10, 0], [5, 8]],
                                 [[0, 0], [20, 0], [25, 10], [10, 18], [-3, 9]]])
def test_polygon_outline_is_closed_lines(board, pts):
    out = call(board, "design.board-outline", shape="polygon", points=pts)
    assert out["ok"]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert out["outline"] == [min(xs), min(ys), max(xs), max(ys)]
    assert out["size"] == [max(xs) - min(xs), max(ys) - min(ys)]
    forms = edge_text(board)
    assert [h for h, _ in forms] == ["line"] * len(pts)
    for i, (_, form) in enumerate(forms):
        assert nums(form, "start") == tuple(pts[i])
        assert nums(form, "end") == tuple(pts[(i + 1) % len(pts)])


BAD = [
    ({"shape": "star", "width": 20, "height": 20}, "shape"),
    ({"shape": "rounded", "height": 20, "corner_radius": 2}, "width"),
    ({"shape": "rounded", "width": 20, "corner_radius": 2}, "height"),
    ({"shape": "rounded", "width": 20, "height": 20}, "corner_radius"),
    ({"shape": "circle"}, "diameter"),
    ({"shape": "polygon"}, "points"),
    ({"shape": "rounded", "width": "x", "height": 20, "corner_radius": 2}, "width"),
    ({"shape": "rounded", "width": 0, "height": 20, "corner_radius": 2}, "width"),
    ({"shape": "rounded", "width": 20, "height": 600, "corner_radius": 2}, "height"),
    ({"shape": "circle", "diameter": 2}, "diameter"),
    ({"shape": "circle", "diameter": "big"}, "diameter"),
    ({"shape": "circle", "diameter": 501}, "diameter"),
    ({"shape": "rounded", "width": 20, "height": 20, "corner_radius": 0}, "corner_radius"),
    ({"shape": "rounded", "width": 20, "height": 20, "corner_radius": -1}, "corner_radius"),
    ({"shape": "rounded", "width": 20, "height": 10, "corner_radius": 5.5}, "corner_radius"),
    ({"shape": "polygon", "points": [[0, 0], [5, 5]]}, "points"),
    ({"shape": "polygon", "points": "abc"}, "points"),
    ({"shape": "polygon", "points": [[0, 0], [5, 5], 7]}, "points"),
    ({"shape": "polygon", "points": [[0, 0], [5, 5], [1, 2, 3]]}, "points"),
    ({"shape": "polygon", "points": [[0, 0], [5, 5], ["a", 2]]}, "points"),
]


@pytest.mark.parametrize("args,word", BAD)
def test_bad_arguments_are_refused_and_leave_the_board_alone(board, args, word):
    before = raw(board)
    out = call(board, "design.board-outline", **args)
    assert not out["ok"] and word in out["error"]
    assert raw(board) == before


EXISTING = [
    {"width": 30, "height": 20},
    {"shape": "rounded", "width": 30, "height": 20, "corner_radius": 3},
    {"shape": "circle", "diameter": 30},
    {"shape": "polygon", "points": [[0, 0], [10, 0], [5, 8]]},
]
NEW = [
    {}, {"shape": "rect", "width": 40, "height": 40},
    {"shape": "rounded", "width": 40, "height": 40, "corner_radius": 3},
    {"shape": "circle", "diameter": 40},
    {"shape": "polygon", "points": [[0, 0], [10, 0], [5, 8]]},
]


@pytest.mark.parametrize("first", EXISTING)
@pytest.mark.parametrize("second", NEW)
def test_an_existing_outline_is_never_changed(board, first, second):
    assert call(board, "design.board-outline", **first)["ok"]
    before = raw(board)
    out = call(board, "design.board-outline", **second)
    assert not out["ok"] and "already has an outline" in out["error"]
    assert raw(board) == before


@pytest.mark.parametrize("args", EXISTING)
def test_one_undo_removes_the_whole_outline(board, args):
    assert call(board, "design.board-outline", **args)["ok"]
    view_commands.apply("pcb", pcb(board), board, [{"op": "undo"}])
    assert edge_text(board) == []


@needs_cli
@pytest.mark.parametrize("args", EXISTING[1:])
def test_kicad_finds_no_invalid_outline(board, args):
    assert call(board, "design.board-outline", **args)["ok"]
    report = call(board, "run.kicad_drc")
    assert "invalid_outline" not in str(report)


def test_the_tool_offers_the_shapes():
    spec = next(t["function"] for t in ac.tool_schemas()
                if t["function"]["name"] == "design.board-outline")
    props = spec["parameters"]["properties"]
    assert set(props["shape"]["enum"]) == {"rect", "rounded", "circle", "polygon"}
    assert {"corner_radius", "diameter", "points"} <= set(props)
    for word in ("rounded", "circle", "polygon"):
        assert word in spec["description"]


def test_the_readme_documents_the_shapes():
    with open(os.path.join(HERE, "..", "docs", "reference", "manual.md"), encoding="utf-8") as fh:
        text = fh.read()
    para = text[text.index("`design.board-outline`"):][:900]
    for word in ("shape", "corner_radius", "diameter", "points"):
        assert word in para

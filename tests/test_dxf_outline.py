"""dxf_outline: DXF layer -> closed board-outline loops (plain data)."""

import math
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import dxf_outline as dxo  # noqa: E402

try:
    import ezdxf
except ImportError:
    ezdxf = None

needs_ezdxf = pytest.mark.skipif(ezdxf is None, reason="ezdxf not installed")


def line(a, b):
    return {"kind": "line", "start": a, "end": b}


def close(p, q, tol=1e-6):
    return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol


def assert_closed_chain(segs):
    for i, s in enumerate(segs):
        assert close(s["end"], segs[(i + 1) % len(segs)]["start"])


# ---- pure joining ---------------------------------------------------------

def test_join_shuffled_lines_and_arc_into_one_loop():
    # rectangle 10x5 whose right side is a half-circle arc bulging outward
    arc = dxo.arc_from_bulge((10, 0), (10, 5), 1.0)
    segs = [
        line((10, 5), (0, 5)),      # reversed
        arc,
        line((0, 0), (0, 5)),       # reversed
        line((0, 0), (10, 0)),
    ]
    loops = dxo.join_loops(segs)
    assert len(loops) == 1
    assert len(loops[0]) == 4
    assert_closed_chain(loops[0])


def test_open_outline_names_problem_and_coordinates():
    segs = [line((10, 0), (10, 5)), line((0, 0), (10, 0)), line((0, 5), (0, 0))]
    with pytest.raises(dxo.DxfOutlineError) as e:
        dxo.join_loops(segs)
    msg = str(e.value)
    assert "open outline" in msg
    assert "(10.000, 5.000)" in msg


def test_branch_is_refused_with_coordinates():
    segs = [line((4, 0), (0, 3)), line((0, 3), (0, -3)), line((0, -3), (4, 0)),
            line((4, 0), (8, 3)), line((8, 3), (8, -3)), line((8, -3), (4, 0))]
    with pytest.raises(dxo.DxfOutlineError) as e:
        dxo.join_loops(segs)
    assert "branch" in str(e.value)
    assert "(4.000, 0.000)" in str(e.value)


def test_zero_length_segment_is_unjoinable():
    with pytest.raises(dxo.DxfOutlineError) as e:
        dxo.join_loops([line((2, 2), (2, 2))])
    assert "2.000" in str(e.value)


def test_arc_from_center_endpoints_and_mid():
    a = dxo.arc_from_center((0, 0), 2, 0, 90)
    assert close(a["start"], (2, 0)) and close(a["end"], (0, 2))
    assert close(a["mid"], (math.sqrt(2), math.sqrt(2)))


def test_bulge_arc_bulges_to_the_right_for_positive_bulge():
    a = dxo.arc_from_bulge((0, 0), (2, 0), 1.0)
    assert close(a["mid"], (1, -1)) and close(a["center"], (1, 0))
    b = dxo.arc_from_bulge((0, 0), (2, 0), -1.0)
    assert close(b["mid"], (1, 1))


def test_flip_y_keeps_x_and_arc_side():
    a = dxo.arc_from_bulge((0, 0), (2, 0), 1.0)
    [f] = dxo.flip_y([[a]])[0]
    assert close(f["start"], (0, 0)) and close(f["end"], (2, 0))
    assert close(f["mid"], (1, 1))
    assert close(f["center"], (1, 0))


def test_flip_y_l_shape_highest_point_gets_smallest_y():
    pts = [(0, 0), (4, 0), (4, 2), (2, 2), (2, 6), (0, 6)]
    loop = [line(pts[i], pts[(i + 1) % 6]) for i in range(6)]
    [flipped] = dxo.flip_y([loop])
    ys = [s["start"][1] for s in flipped]
    assert min(ys) == ys[4] == -6
    assert [s["start"][0] for s in flipped] == [p[0] for p in pts]


def test_hole_candidates_threshold_inclusive_and_outside():
    outer = [line((0, 0), (50, 0)), line((50, 0), (50, 50)),
             line((50, 50), (0, 50)), line((0, 50), (0, 0))]
    c = lambda x, y, d: {"kind": "circle", "center": (x, y), "radius": d / 2}
    loops = [outer, [c(5, 5, 6.5)], [c(25, 25, 6.6)], [c(80, 25, 3)]]
    flags = dxo.hole_candidates(loops)
    assert flags == [False, True, False, False]
    assert dxo.MOUNTING_HOLE_MAX_DIAMETER_MM == 6.5


# ---- plan from plain geometry --------------------------------------------

def test_circle_and_closed_polyline_are_own_loops():
    poly = [line((0, 0), (4, 0)), line((4, 0), (4, 4)), line((4, 4), (0, 4)),
            line((0, 4), (0, 0))]
    circ = {"kind": "circle", "center": (2, 2), "radius": 1}
    plan = dxo.build_plan([], [poly], [circ], layer="L", layers=["L"], skipped={})
    assert len(plan["loops"]) == 2
    assert plan["width_mm"] == pytest.approx(4)
    assert plan["height_mm"] == pytest.approx(4)
    assert plan["loops"][1]["hole_candidate"] is True
    assert plan["loops"][0]["hole_candidate"] is False


def test_empty_plan_says_no_supported_entity():
    with pytest.raises(dxo.DxfOutlineError) as e:
        dxo.build_plan([], [], [], layer="X", layers=["0"], skipped={"TEXT": 1})
    assert "no supported entity" in str(e.value)


def test_plan_error_adds_board_coordinates_of_open_end():
    segs = [line((10, 0), (10, 5)), line((0, 0), (10, 0))]
    with pytest.raises(dxo.DxfOutlineError) as e:
        dxo.build_plan(segs, [], [], layer="L", layers=["L"], skipped={})
    assert "(10.000, -5.000)" in str(e.value)


# ---- ezdxf missing --------------------------------------------------------

def test_missing_ezdxf_message(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "ezdxf", None)
    p = tmp_path / "a.dxf"
    p.write_text("0\nEOF\n")
    with pytest.raises(dxo.DxfOutlineError) as e:
        dxo.list_layers(str(p))
    assert "ezdxf" in str(e.value) and "requirements-dxf.txt" in str(e.value)


# ---- real DXF files -------------------------------------------------------

_TEMPS = []


@pytest.fixture(autouse=True)
def _remove_temps():
    yield
    while _TEMPS:
        path = _TEMPS.pop()
        if os.path.exists(path):
            os.remove(path)


def save(doc):
    fd, path = tempfile.mkstemp(suffix=".dxf")
    os.close(fd)
    _TEMPS.append(path)
    doc.saveas(path)
    return path


def new_doc(units=4):
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = units
    doc.layers.add("OUTLINE")
    doc.layers.add("OTHER")
    return doc


@needs_ezdxf
def test_lines_and_arc_on_layer_plus_other_layer_ignored():
    doc = new_doc()
    m = doc.modelspace()
    at = {"layer": "OUTLINE"}
    m.add_line((10, 5), (0, 5), dxfattribs=at)
    m.add_arc((10, 2.5), 2.5, -90, 90, dxfattribs=at)
    m.add_line((0, 0), (0, 5), dxfattribs=at)
    m.add_line((0, 0), (10, 0), dxfattribs=at)
    m.add_line((100, 100), (200, 200), dxfattribs={"layer": "OTHER"})
    path = save(doc)
    assert "OUTLINE" in dxo.list_layers(path)
    plan = dxo.plan_outline(path, "OUTLINE")
    assert len(plan["loops"]) == 1
    segs = plan["loops"][0]["segments"]
    assert len(segs) == 4
    assert_closed_chain(segs)
    assert "OTHER" in plan["layers"]
    assert plan["width_mm"] == pytest.approx(12.5)


@needs_ezdxf
def test_closed_lwpolyline_with_bulge_gives_arc():
    doc = new_doc()
    m = doc.modelspace()
    m.add_lwpolyline([(0, 0, 0), (10, 0, 1.0), (10, 5, 0), (0, 5, 0)],
                     format="xyb", close=True, dxfattribs={"layer": "OUTLINE"})
    plan = dxo.plan_outline(save(doc), "OUTLINE")
    [loop] = plan["loops"]
    segs = loop["segments"]
    assert sorted(s["kind"] for s in segs) == ["arc", "line", "line", "line"]
    arc = next(s for s in segs if s["kind"] == "arc")
    # (10,0)->(10,5) with bulge 1 swings to the right of travel (+x); board y is
    # negated, the arc keeps its drawn side
    assert arc["start"] == pytest.approx((10, 0)) and arc["end"] == pytest.approx((10, -5))
    assert arc["mid"] == pytest.approx((12.5, -2.5))
    assert_closed_chain(segs)


@needs_ezdxf
def test_circle_only_and_hole_candidate_and_skipped_types():
    doc = new_doc()
    m = doc.modelspace()
    at = {"layer": "OUTLINE"}
    m.add_lwpolyline([(0, 0), (40, 0), (40, 40), (0, 40)], close=True, dxfattribs=at)
    m.add_circle((5, 5), 1.6, dxfattribs=at)
    m.add_circle((20, 20), 4, dxfattribs=at)
    m.add_text("a", dxfattribs=at)
    m.add_text("b", dxfattribs=at)
    m.add_spline([(0, 0), (1, 1), (2, 0)], dxfattribs=at)
    plan = dxo.plan_outline(save(doc), "OUTLINE")
    assert [lp["hole_candidate"] for lp in plan["loops"]].count(True) == 1
    assert plan["skipped"] == {"TEXT": 2, "SPLINE": 1}


@needs_ezdxf
def test_inches_are_converted_and_unknown_unit_is_mm():
    doc = new_doc(units=1)
    doc.modelspace().add_lwpolyline([(0, 0), (1, 0), (1, 2), (0, 2)], close=True,
                                    dxfattribs={"layer": "OUTLINE"})
    plan = dxo.plan_outline(save(doc), "OUTLINE")
    assert plan["width_mm"] == pytest.approx(25.4)
    assert plan["height_mm"] == pytest.approx(50.8)
    doc = new_doc(units=0)
    doc.modelspace().add_lwpolyline([(0, 0), (1, 0), (1, 2), (0, 2)], close=True,
                                    dxfattribs={"layer": "OUTLINE"})
    assert dxo.plan_outline(save(doc), "OUTLINE")["width_mm"] == pytest.approx(1)


@needs_ezdxf
def test_unknown_layer_and_other_types_only_refused():
    doc = new_doc()
    doc.modelspace().add_text("x", dxfattribs={"layer": "OUTLINE"})
    path = save(doc)
    for layer in ("OUTLINE", "NOPE"):
        with pytest.raises(dxo.DxfOutlineError) as e:
            dxo.plan_outline(path, layer)
        assert "no supported entity" in str(e.value)


@needs_ezdxf
def test_file_errors_use_module_error(tmp_path):
    with pytest.raises(dxo.DxfOutlineError):
        dxo.list_layers(str(tmp_path / "missing.dxf"))
    bad = tmp_path / "bad.dxf"
    bad.write_text("this is not a dxf file\n")
    with pytest.raises(dxo.DxfOutlineError):
        dxo.plan_outline(str(bad), "0")
    with pytest.raises(dxo.DxfOutlineError):
        dxo.list_layers(str(tmp_path))  # a directory: unreadable

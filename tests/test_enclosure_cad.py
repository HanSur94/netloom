"""Enclosure solids (#576): build123d geometry of an enclosure plan, written as STEP/STL/GLB."""
import copy
import glob
import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import enclosure  # noqa: E402
import enclosure_cad  # noqa: E402
from test_enclosure import fixture_assembly, loader  # noqa: E402,F401


def fixture_plan():
    return enclosure.plan(fixture_assembly(), loader())


def stl_bounds(path):
    """(min, max) corner of a binary STL file."""
    with open(path, "rb") as fh:
        data = fh.read()
    n = struct.unpack("<I", data[80:84])[0]
    assert len(data) == 84 + 50 * n
    pts = [struct.unpack("<3f", data[84 + 50 * i + 12 + 12 * k:84 + 50 * i + 24 + 12 * k])
           for i in range(n) for k in range(3)]
    return [min(p[a] for p in pts) for a in range(3)], [max(p[a] for p in pts) for a in range(3)]


# --- without build123d (always runs) ---------------------------------------------------

@pytest.fixture
def no_build123d(monkeypatch):
    monkeypatch.setitem(sys.modules, "build123d", None)


def test_only_this_module_and_its_requirements_name_build123d():
    for path in glob.glob(os.path.join(ROOT, "scripts", "netloom", "*.py")):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        if os.path.basename(path) != "enclosure_cad.py":
            assert "import build123d" not in text and "from build123d" not in text, path
    for path in glob.glob(os.path.join(ROOT, "requirements*.txt")):
        with open(path, encoding="utf-8") as fh:
            has = "build123d" in fh.read()
        assert has == (os.path.basename(path) == "requirements-enclosure.txt"), path


def test_missing_build123d_is_reported_with_the_requirements_file(no_build123d, tmp_path):
    for call in (enclosure_cad.available, lambda: enclosure_cad.build(fixture_plan()),
                 lambda: enclosure_cad.write(fixture_plan(), str(tmp_path / "a.stl"), "stl")):
        with pytest.raises(enclosure_cad.EnclosureCadError) as err:
            call()
        assert "build123d" in str(err.value) and "requirements-enclosure.txt" in str(err.value)


@pytest.mark.parametrize("path", ["box", "lid", "standoffs", "openings", "floor", "params",
                                  "box.x1", "lid.holes", "lid.z0", "floor.z1", "params.wall"])
def test_missing_plan_field_is_named(path, no_build123d):
    plan = fixture_plan()
    target = plan
    *parents, last = path.split(".")
    for p in parents:
        target = target[p]
    del target[last]
    # the check comes before build123d is needed, so it also runs without it
    with pytest.raises(enclosure_cad.EnclosureCadError, match=path.replace(".", r"\.")):
        enclosure_cad.build(plan)


@pytest.mark.parametrize("group,key", [("standoffs", "hole_d"), ("openings", "center"),
                                       ("lid.holes", "d")])
def test_missing_item_field_is_named(group, key, no_build123d):
    plan = fixture_plan()
    items = plan["lid"]["holes"] if group == "lid.holes" else plan[group]
    assert items, group
    del items[0][key]
    with pytest.raises(enclosure_cad.EnclosureCadError, match=r"%s\[0\]\.%s" % (group.replace(".", r"\."), key)):
        enclosure_cad.build(plan)


def test_unknown_format_is_refused(tmp_path):
    with pytest.raises(enclosure_cad.EnclosureCadError, match="format"):
        enclosure_cad.write(fixture_plan(), str(tmp_path / "a.obj"), "obj")


def test_corner_radius_is_a_constant_below_the_wall():
    assert 0 < enclosure_cad.CORNER_RADIUS_MM < fixture_plan()["params"]["wall"]


# --- with build123d --------------------------------------------------------------------

@pytest.fixture(scope="module")
def b123():
    return pytest.importorskip("build123d")


@pytest.fixture(scope="module")
def solids(b123):
    return enclosure_cad.build(fixture_plan())


def inside(shape, x, y, z):
    return shape.is_inside((x, y, z))


def test_stl_bounding_box_is_the_outer_box_and_the_lid_sits_on_top(b123, tmp_path):
    plan = fixture_plan()
    path = enclosure_cad.write(plan, str(tmp_path / "e.stl"), "stl")
    lo, hi = stl_bounds(path)
    box = plan["box"]
    for got, want in zip(lo + hi, [box["x0"], box["y0"], box["z0"], box["x1"], box["y1"], box["z1"]]):
        assert abs(got - want) <= 0.01
    body, lid = enclosure_cad.build(plan)
    assert abs(lid.bounding_box().min.Z - plan["lid"]["z0"]) <= 0.01
    assert abs(lid.bounding_box().max.Z - box["z1"]) <= 0.01
    assert abs(body.bounding_box().max.Z - plan["lid"]["z0"]) <= 0.01


def test_step_reads_back_non_empty(b123, tmp_path):
    path = enclosure_cad.write(fixture_plan(), str(tmp_path / "e.step"), "step")
    shape = b123.import_step(path)
    assert shape.volume > 0


def test_glb_is_written_with_the_gltf_signature(b123, tmp_path):
    path = enclosure_cad.write(fixture_plan(), str(tmp_path / "e.glb"), "glb")
    with open(path, "rb") as fh:
        assert fh.read(4) == b"glTF"
    assert os.path.getsize(path) > 100


def test_body_is_hollow_with_floor_and_walls(solids):
    plan = fixture_plan()
    body, _ = solids
    box = plan["box"]
    full = ((box["x1"] - box["x0"]) * (box["y1"] - box["y0"]) * (plan["lid"]["z0"] - box["z0"]))
    assert 0 < body.volume < 0.5 * full
    cx, cy = (box["x0"] + box["x1"]) / 2, (box["y0"] + box["y1"]) / 2
    zmid = (plan["floor"]["z1"] + plan["lid"]["z0"]) / 2
    # a free point of the interior: not on a standoff, not at an opening
    free = [(x, y) for x, y in ((cx, cy), (cx + 1, cy), (cx, cy + 1), (cx - 1, cy - 1))
            if all((x - s["x"]) ** 2 + (y - s["y"]) ** 2 > s["d"] ** 2 for s in plan["standoffs"])]
    assert free and not inside(body, *free[0], zmid)
    assert inside(body, cx, cy, (box["z0"] + plan["floor"]["z1"]) / 2)               # floor
    assert inside(body, box["x0"] + plan["params"]["wall"] / 2, cy, zmid)           # wall (left)


def test_each_opening_goes_through_its_wall(solids):
    plan = fixture_plan()
    body, _ = solids
    box, wall = plan["box"], plan["params"]["wall"]
    assert plan["openings"]
    for o in plan["openings"]:
        mid = {"left": (box["x0"] + wall / 2, o["center"]), "right": (box["x1"] - wall / 2, o["center"]),
               "top": (o["center"], box["y0"] + wall / 2), "bottom": (o["center"], box["y1"] - wall / 2)}[o["wall"]]
        assert not inside(body, mid[0], mid[1], o["z"])
        # the same wall, well above the opening, is still material
        above = o["z"] + o["height"] / 2 + 0.5
        if above < plan["lid"]["z0"] - 0.1:
            assert inside(body, mid[0], mid[1], above)


def test_standoffs_are_material_with_a_screw_hole(solids):
    plan = fixture_plan()
    body, _ = solids
    assert plan["standoffs"]
    for s in plan["standoffs"]:
        z = (s["z0"] + s["z1"]) / 2
        assert not inside(body, s["x"], s["y"], z)
        assert inside(body, s["x"] + (s["d"] + s["hole_d"]) / 4, s["y"], z)


def test_lid_has_a_hole_at_each_position(solids):
    plan = fixture_plan()
    _, lid = solids
    zmid = (plan["lid"]["z0"] + plan["box"]["z1"]) / 2
    assert plan["lid"]["holes"]
    for h in plan["lid"]["holes"]:
        assert not inside(lid, h["x"], h["y"], zmid)
        assert inside(lid, h["x"] + h["d"], h["y"], zmid)


def test_vertical_outer_edges_are_rounded_before_the_cavity(solids):
    plan = fixture_plan()
    body, lid = solids
    box, wall = plan["box"], plan["params"]["wall"]
    zmid = (plan["floor"]["z1"] + plan["lid"]["z0"]) / 2
    assert not inside(body, box["x0"] + 0.01, box["y0"] + 0.01, zmid)
    assert not inside(lid, box["x0"] + 0.01, box["y0"] + 0.01, (plan["lid"]["z0"] + box["z1"]) / 2)
    # the wall keeps its thickness in the corner: a point just inside the rounded corner is material
    r = enclosure_cad.CORNER_RADIUS_MM
    k = r * (1 - 2 ** -0.5) + 0.3
    assert inside(body, box["x0"] + k, box["y0"] + k, zmid)
    assert wall > r

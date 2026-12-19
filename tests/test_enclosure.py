"""Enclosure parameters of an assembly (#575): validated, defaulted and saved."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import assembly  # noqa: E402
from test_view_api_v1 import post, server  # noqa: E402,F401

DEFAULTS = {"wall": 2, "clearance": 1, "floor": 2, "lid": 2, "screw": "M3",
            "standoff": 6, "opening_margin": 1, "connector_height": 5}


def base(**extra):
    return dict({"schema": assembly.SCHEMA, "name": "a", "boards": [], "cables": []}, **extra)


def test_no_enclosure_key_stays_absent():
    assert "enclosure" not in assembly.validate(base())


def test_empty_enclosure_gets_defaults():
    assert assembly.validate(base(enclosure={}))["enclosure"] == DEFAULTS


def test_given_values_are_kept_and_the_rest_defaults():
    enc = assembly.validate(base(enclosure={"wall": 3, "screw": "M2.5"}))["enclosure"]
    assert enc == dict(DEFAULTS, wall=3, screw="M2.5")


def test_bounds_are_inclusive():
    lo = {"wall": 0.5, "clearance": 0, "floor": 0.5, "lid": 0.5, "standoff": 3,
          "opening_margin": 0, "connector_height": 1}
    hi = {"wall": 10, "clearance": 5, "floor": 10, "lid": 10, "standoff": 15,
          "opening_margin": 5, "connector_height": 50}
    assert assembly.validate(base(enclosure=lo))["enclosure"]["wall"] == 0.5
    assert assembly.validate(base(enclosure=hi))["enclosure"]["connector_height"] == 50


@pytest.mark.parametrize("key,value", [
    ("wall", 0.4), ("wall", 10.1), ("floor", 0), ("lid", 11), ("clearance", -0.1),
    ("clearance", 5.1), ("standoff", 2.9), ("standoff", 15.1), ("opening_margin", 5.1),
    ("connector_height", 0.9), ("connector_height", 51),
    ("wall", "3"), ("wall", True), ("wall", None), ("clearance", False),
    ("wall", float("nan")), ("screw", "M5"), ("screw", 3), ("screw", None), ("screw", "m3"),
])
def test_bad_values_are_refused_with_the_field_name(key, value):
    with pytest.raises(assembly.AssemblyError) as err:
        assembly.validate(base(enclosure={key: value}))
    assert err.value.status == 400
    assert "enclosure.%s" % key in str(err.value)


@pytest.mark.parametrize("value", [[], "x", 3, None, True])
def test_enclosure_must_be_an_object(value):
    with pytest.raises(assembly.AssemblyError) as err:
        assembly.validate(base(enclosure=value))
    assert err.value.status == 400 and "enclosure" in str(err.value)


def test_validate_does_not_change_its_input():
    src = base(enclosure={"wall": 3})
    assembly.validate(src)
    assert src["enclosure"] == {"wall": 3}


def test_save_route_writes_and_load_returns_it(server):
    status, out = post(server, "/api/v1/assembly/new", {"name": "ws", "boards": []})
    assert status == 200, out
    a = out["assembly"]
    assert "enclosure" not in a
    path = os.path.join(server.proj, "ws.assembly.json")
    assert "enclosure" not in json.load(open(path))
    a["enclosure"] = {"wall": 3}
    status, out = post(server, "/api/v1/assembly/save", {"file": "ws.assembly.json", "assembly": a})
    assert status == 200, out
    assert json.load(open(path))["enclosure"]["wall"] == 3
    assert assembly.load(server.proj, "ws.assembly.json")["enclosure"]["wall"] == 3


def test_save_route_refuses_a_bad_enclosure_and_keeps_the_file(server):
    status, out = post(server, "/api/v1/assembly/new", {"name": "ws", "boards": []})
    a = out["assembly"]
    path = os.path.join(server.proj, "ws.assembly.json")
    before = open(path).read()
    a["enclosure"] = {"wall": 99}
    status, out = post(server, "/api/v1/assembly/save", {"file": "ws.assembly.json", "assembly": a})
    assert status == 400
    assert "enclosure.wall" in json.dumps(out)
    assert open(path).read() == before


# ---- the plan (#575) ------------------------------------------------------------ #

import builtins  # noqa: E402
import copy  # noqa: E402

import enclosure  # noqa: E402
import view_api_v1 as api  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "enclosure")


def fixture_assembly(**enc):
    with open(os.path.join(FIXTURE, "usb.assembly.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    if enc:
        data["enclosure"] = enc
    return assembly.validate(data)


def loader(edit=None):
    """load_board for the fixture; `edit(doc)` may change the document first."""
    def load(rel):
        doc = copy.deepcopy(api.document(FIXTURE, "pcb", rel))
        if edit:
            edit(doc)
        return doc, 1.6
    return load


def close(a, b, tol=1e-6):
    return abs(a - b) <= tol


def test_fixture_loads_through_the_document_path():
    doc = api.document(FIXTURE, "pcb", "usb.kicad_pcb")
    assert doc["outline_bbox"] == [100.0, 100.0, 140.0, 130.0]
    info = assembly.board_info(doc, 1.6)
    assert len(info["holes"]) == 2
    j1 = next(f for f in doc["footprints"] if f["ref"] == "J1")
    assert "USB_C_Receptacle" in j1["lib"] and j1["props"]["Height"]
    assert j1["courtyard"][1] <= 100.0 + 0.1
    assert [c["ref"] for c in info["connectors"]] == ["J1"]
    assembly.validate(json.load(open(os.path.join(FIXTURE, "usb.assembly.json"))))


def test_box_is_outline_plus_wall_and_clearance():
    box = enclosure.plan(fixture_assembly(), loader())["box"]
    assert [box["x0"], box["y0"], box["x1"], box["y1"]] == [-13, 2, 33, 38]
    box = enclosure.plan(fixture_assembly(wall=3), loader())["box"]
    assert [box["x0"], box["y0"], box["x1"], box["y1"]] == [-14, 1, 34, 39]


def test_one_opening_for_j1_on_the_nearest_wall():
    out = enclosure.plan(fixture_assembly(), loader())
    assert len(out["openings"]) == 1
    o = out["openings"][0]
    assert o["ref"] == "J1" and o["board"] == "main"
    assert o["wall"] == "top"                      # the courtyard touches the board's top edge
    assert abs(o["center"] - 10.0) <= 0.2          # courtyard centre x: 120 - 120 + 10
    assert close(o["width"], 9 + 2)                # courtyard 9 mm + opening_margin each side
    assert close(o["z"], 1.6 + 3.26 / 2)           # board top + Height / 2


def test_opening_width_follows_margin_and_height_falls_back():
    def no_height(doc):
        next(f for f in doc["footprints"] if f["ref"] == "J1")["props"]["Height"] = "tall"
    o = enclosure.plan(fixture_assembly(opening_margin=2, connector_height=8), loader(no_height))["openings"][0]
    assert close(o["width"], 9 + 4)
    assert close(o["z"], 1.6 + 4)

    def gone(doc):
        del next(f for f in doc["footprints"] if f["ref"] == "J1")["props"]["Height"]
    assert close(enclosure.plan(fixture_assembly(), loader(gone))["openings"][0]["z"], 1.6 + 2.5)


def test_opening_follows_board_placement():
    data = fixture_assembly()
    data["boards"][0]["place"].update(z=4, rot=90)
    out = enclosure.plan(data, loader())
    o = out["openings"][0]
    assert o["wall"] in ("left", "right")
    assert close(o["z"], 4 + 1.6 + 3.26 / 2)


def test_connector_off_the_edge_gets_no_opening():
    def move(doc):
        j1 = next(f for f in doc["footprints"] if f["ref"] == "J1")
        j1["courtyard"] = [115.5, 110.0, 124.5, 116.5]
    assert enclosure.plan(fixture_assembly(), loader(move))["openings"] == []


def test_standoffs_and_lid_holes_sit_over_the_mounting_holes():
    out = enclosure.plan(fixture_assembly(screw="M4", standoff=8), loader())
    assert sorted((s["x"], s["y"]) for s in out["standoffs"]) == [(-5, 30), (25, 30)]
    for s in out["standoffs"]:
        assert close(s["d"], 8) and close(s["hole_d"], 4.5)
        assert close(s["z0"], out["floor"]["z1"]) and close(s["z1"], 0.0)
    assert sorted((h["x"], h["y"]) for h in out["lid"]["holes"]) == [(-5, 30), (25, 30)]
    assert all(close(h["d"], 4.5) for h in out["lid"]["holes"])
    assert out["lid"]["z0"] > 1.6 + 3.26


def test_default_screw_is_m3_with_play():
    out = enclosure.plan(fixture_assembly(), loader())
    assert close(out["standoffs"][0]["hole_d"], 3.4)


def test_without_enclosure_uses_defaults():
    data = fixture_assembly()
    assert "enclosure" not in data
    out = enclosure.plan(data, loader())
    assert out["params"] == DEFAULTS


def test_no_readable_board_is_400():
    def broken(rel):
        raise ValueError("cannot read")
    with pytest.raises(assembly.AssemblyError) as err:
        enclosure.plan(fixture_assembly(), broken)
    assert err.value.status == 400 and "board" in str(err.value)
    with pytest.raises(assembly.AssemblyError) as err:
        enclosure.plan(base(), loader())
    assert err.value.status == 400


def test_tilted_board_is_400():
    data = fixture_assembly()
    data["boards"][0]["place"]["rx"] = 10
    with pytest.raises(assembly.AssemblyError) as err:
        enclosure.plan(data, loader())
    assert err.value.status == 400


def test_plan_needs_no_build123d(monkeypatch):
    real = builtins.__import__

    def blocked(name, *a, **k):
        if name.split(".")[0] == "build123d":
            raise ImportError("blocked")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", blocked)
    monkeypatch.delitem(sys.modules, "build123d", raising=False)
    assert enclosure.plan(fixture_assembly(), loader())["openings"]
    assert not [l for l in open(enclosure.__file__) if l.startswith(("import ", "from ")) and "build123d" in l]


# ---- POST /api/v1/assembly/enclosure ---------------------------------------- #

import shutil  # noqa: E402


def put_fixture(proj, pcb=True):
    for name in ("usb.assembly.json",) + (("usb.kicad_pcb",) if pcb else ()):
        shutil.copy(os.path.join(FIXTURE, name), proj)


def test_route_returns_the_plan(server):
    put_fixture(server.proj)
    status, out = post(server, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    assert status == 200
    want = enclosure.plan(fixture_assembly(), loader())
    assert out == json.loads(json.dumps(want))
    assert out["openings"] and out["standoffs"]


def test_route_follows_a_saved_wall_and_writes_nothing(server):
    put_fixture(server.proj)
    path = os.path.join(server.proj, "usb.assembly.json")
    _, before = post(server, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    data = json.load(open(path))
    data["enclosure"] = {"wall": 3}
    status, _ = post(server, "/api/v1/assembly/save", {"file": "usb.assembly.json", "assembly": data})
    assert status == 200
    saved = open(path).read()
    pcb = open(os.path.join(server.proj, "usb.kicad_pcb")).read()
    _, after = post(server, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    for k in ("x0", "y0"):
        assert close(before["box"][k] - after["box"][k], 1)
    for k in ("x1", "y1"):
        assert close(after["box"][k] - before["box"][k], 1)
    assert open(path).read() == saved
    assert open(os.path.join(server.proj, "usb.kicad_pcb")).read() == pcb


def test_route_errors(server):
    status, out = post(server, "/api/v1/assembly/enclosure", {"file": "nope.assembly.json"})
    assert status == 404
    status, out = post(server, "/api/v1/assembly/enclosure", {"file": "../x.assembly.json"})
    assert status == 400
    status, out = post(server, "/api/v1/assembly/enclosure", {})
    assert status == 400


def test_route_missing_board_is_400(server):
    put_fixture(server.proj, pcb=False)
    status, out = post(server, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    assert status == 400 and "board" in out["reason"]


def test_route_unreadable_board_is_400(server):
    put_fixture(server.proj)
    with open(os.path.join(server.proj, "usb.kicad_pcb"), "w") as fh:
        fh.write("not a pcb")
    status, out = post(server, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    assert status == 400 and "board" in out["reason"]


def test_route_works_without_build123d(server, monkeypatch):
    put_fixture(server.proj)
    real = builtins.__import__

    def blocked(name, *a, **k):
        if name.split(".")[0] == "build123d":
            raise ImportError("blocked")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", blocked)
    monkeypatch.delitem(sys.modules, "build123d", raising=False)
    status, out = post(server, "/api/v1/assembly/enclosure", {"file": "usb.assembly.json"})
    assert status == 200 and out["openings"]


def test_route_is_listed_in_the_docstrings():
    import view_assembly
    assert "/api/v1/assembly/enclosure" in view_assembly.__doc__
    assert "assembly/enclosure" in api.__doc__

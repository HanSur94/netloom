"""Assemblies (#426): several boards placed in 3D and joined by cables.

The model and its checks run on hand-made board documents (no KiCad); the routes
run against a live server whose project holds two copies of samples/rc_led in
folders of their own.
"""
import json
import os
import shutil
import stat
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import assembly  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_assembly  # noqa: E402
import view_export  # noqa: E402
from test_view_api_v1 import get, post, server  # noqa: E402,F401


# ---- hand-made boards ---------------------------------------------------------- #

def pad(number, net, at):
    return {"number": number, "net": net, "at": at, "type": "thru_hole", "drill": [1.0, 1.0]}


def fp(ref, lib, at, pads, value=""):
    return {"ref": ref, "lib": lib, "value": value, "at": at, "side": "F", "pads": pads}


def main_doc():
    j3 = fp("J3", "JST_SH_SM04B", [95, 60], [pad("1", "+3V3", [93, 60]), pad("2", "GND", [94, 60]),
                                             pad("3", "I2C_SDA", [95, 60]), pad("4", "I2C_SCL", [96, 60])])
    holes = [fp("H%d" % i, "MountingHole:MountingHole_2.2mm_M2", at,
                [{"number": "", "net": "", "at": at, "type": "np_thru_hole", "drill": [2.2, 2.2]}])
             for i, at in enumerate(([40, 30], [60, 30], [40, 50], [60, 50]), 1)]
    return {"outline_bbox": [0, 0, 100, 70], "rev": "r1",
            "footprints": [fp("U1", "QFN-32", [50, 40], [pad("1", "I2C_SDA", [50, 40])]), j3] + holes}


def sensor_doc(sda="SDA", scl="SCL"):
    j1 = fp("J1", "Connector_JST:JST_SH", [2, 12], [pad("1", "VCC", [2, 10]), pad("2", "GND", [2, 11]),
                                                    pad("3", sda, [2, 12]), pad("4", scl, [2, 13])])
    holes = [fp("H%d" % i, "MountingHole:MountingHole_2.2mm_M2", at,
                [{"number": "", "net": "", "at": at, "type": "np_thru_hole", "drill": [2.2, 2.2]}])
             for i, at in enumerate(([0, 0], [20, 0], [0, 20], [20, 20]), 1)]
    return {"outline_bbox": [-5, -5, 25, 25], "footprints": [j1] + holes}


def data(wires=None, sensor_place=None, power=False):
    d = {"name": "ws", "boards": [
        {"id": "main", "name": "Main board", "pcb": "main/main.kicad_pcb", "place": {"x": 0, "y": 0}},
        {"id": "sensor", "name": "Sensor board", "pcb": "sensor/sensor.kicad_pcb",
         "place": sensor_place or {"x": 80, "y": 0}}],
        "cables": [{"id": "W1", "from": {"board": "main", "ref": "J3"}, "to": {"board": "sensor", "ref": "J1"},
                    "length_mm": 150, "wires": wires if wires is not None else
                    [{"n": i, "from": str(i), "to": str(i)} for i in range(1, 5)]}]}
    if power:
        d["boards"][0]["power"] = {"supplies_ma": {"+3V3": 500}}
        d["boards"][1]["power"] = {"draws_ma": {"VCC": 12}}
    return d


def run(d, sensor=None):
    docs = {"main/main.kicad_pcb": main_doc(), "sensor/sensor.kicad_pcb": sensor or sensor_doc()}
    return assembly.resolve_data(assembly.validate(d), lambda rel: (docs[rel], 1.6))


def kinds(res):
    return [(f["kind"], f["severity"]) for f in res["checks"]]


# ---- model ----------------------------------------------------------------------- #

def test_validate_fills_defaults_and_refuses_bad_input():
    d = assembly.validate(data())
    assert d["schema"] == assembly.SCHEMA
    assert d["boards"][0]["place"] == {"x": 0.0, "y": 0.0, "z": 0.0, "rot": 0.0, "rx": 0.0, "ry": 0.0}
    bad = data()
    bad["cables"][0]["to"]["board"] = "nope"
    with pytest.raises(assembly.AssemblyError, match="must name a board"):
        assembly.validate(bad)
    bad = data()
    bad["boards"][1]["pcb"] = "../other/x.kicad_pcb"
    with pytest.raises(assembly.AssemblyError, match="project-relative"):
        assembly.validate(bad)
    bad = data()
    bad["boards"][1]["id"] = "main"
    with pytest.raises(assembly.AssemblyError, match="used twice"):
        assembly.validate(bad)
    bad = data(wires=[{"n": 1, "from": "1", "to": "1"}, {"n": 1, "from": "2", "to": "2"}])
    with pytest.raises(assembly.AssemblyError, match="wire number"):
        assembly.validate(bad)


def test_board_info_finds_connectors_holes_and_outline():
    info = assembly.board_info(main_doc(), 1.6)
    assert info["center"] == [50.0, 35.0]
    assert [c["ref"] for c in info["connectors"]] == ["J3"]
    assert [p["net"] for p in info["connectors"][0]["pads"]] == ["+3V3", "GND", "I2C_SDA", "I2C_SCL"]
    assert len(info["holes"]) == 4 and info["holes"][0]["d"] == 2.2


def test_placement_turns_about_the_outline_centre():
    info = assembly.board_info(main_doc(), 1.6)
    assert assembly.to_assembly(info, {"x": 10, "y": 5, "z": 2, "rot": 0}, 50, 35) == (10, 5, 2)
    x, y, _ = assembly.to_assembly(info, {"x": 0, "y": 0, "z": 0, "rot": 90}, 60, 35)
    # 10 mm to the right of the centre, turned counter-clockwise on screen (y down): up
    assert abs(x) < 1e-9 and abs(y + 10) < 1e-9


def test_placement_tilts_about_x_and_y_and_matches_freecad_order():
    info = assembly.board_info(main_doc(), 1.6)          # centre (50, 35)
    r = lambda p: tuple(round(v, 6) + 0.0 for v in p)
    # the top edge (above the centre on screen) lifts when tilted about x
    assert r(assembly.to_assembly(info, {"x": 0, "y": 0, "z": 0, "rot": 0, "rx": 90}, 50, 25)) == (0, 0, 10)
    # the right edge goes down when tilted about y
    assert r(assembly.to_assembly(info, {"x": 0, "y": 0, "z": 0, "rot": 0, "ry": 90}, 60, 35)) == (0, 0, -10)
    # yaw, then pitch, then roll: Rz(rot) Ry(ry) Rx(rx)
    m = assembly.rotation({"rot": 90, "ry": 90, "rx": 0})
    assert r(m[0]) == (0, -1, 0) and r(m[1]) == (0, 0, 1) and r(m[2]) == (-1, 0, 0)
    assert assembly.tilted({"rx": 0.0, "ry": 360.0}) is False and assembly.tilted({"rx": 5}) is True


def test_a_tilted_board_overlaps_by_its_box_and_skips_the_standoff_check():
    # stacked 12 mm up, but standing on its edge: it reaches down through the main board
    res = run(data(sensor_place={"x": 0, "y": 5, "z": 12, "rx": 90}))
    assert ("overlap", "error") in kinds(res)
    # tilted a little above the main board: no overlap, and no hole check for a tilted board
    res = run(data(sensor_place={"x": 3, "y": 5, "z": 12, "rx": 5}))
    assert not [k for k in kinds(res) if k[0] in ("overlap", "hole-misaligned")]


def test_cable_ends_take_an_exit_and_a_plug():
    d = data()
    d["cables"][0]["from"].update(exit="right", plug="female")
    v = assembly.validate(d)
    assert v["cables"][0]["from"] == {"board": "main", "ref": "J3", "exit": "right", "plug": "female"}
    assert v["cables"][0]["to"] == {"board": "sensor", "ref": "J1"}       # auto stays out of the file
    for bad in ({"exit": "sideways"}, {"plug": "both"}):
        d = data()
        d["cables"][0]["to"].update(bad)
        with pytest.raises(assembly.AssemblyError):
            assembly.validate(d)


def test_a_plug_of_the_same_gender_as_the_connector_is_a_warning_with_a_fix():
    info = assembly.board_info(main_doc(), 1.6)
    assert info["connectors"][0]["gender"] == "male"                     # a JST header on the board
    assert assembly.connector_gender("Connector_PinSocket_2.54mm:PinSocket_1x04_P2.54mm") == "female"
    assert assembly.connector_gender("Connector_Generic:Conn_01x04") is None
    assert assembly.plug_of({}, info["connectors"][0]) == "female"
    d = data()
    d["cables"][0]["from"]["plug"] = "male"
    found = [f for f in run(d)["checks"] if f["kind"] == "plug-gender"]
    assert len(found) == 1 and found[0]["severity"] == "warning"
    assert found[0]["message"] == ("W1: a male plug cannot mate with Main board J3, a male connector: "
                                   "it needs a female plug.")
    assert found[0]["fix"] == {"action": "set-plug", "cable": "W1", "end": "from", "plug": "female",
                               "label": "Use a female plug"}
    d["cables"][0]["from"]["plug"] = "female"
    assert not [f for f in run(d)["checks"] if f["kind"] == "plug-gender"]


@pytest.mark.parametrize("a,b,state", [
    ("I2C_SDA", "SDA", "ok"), ("SDA", "SCL", "mismatch"), ("+3V3", "VCC", "ok"),
    ("+3V3", "+5V", "mismatch"), ("GND", "VSS", "ok"), ("GND", "+3V3", "mismatch"),
    ("+3.3V", "3V3", "ok"), ("/sheet/I2C_SCL", "SCL", "ok"),
    ("unconnected-(J1-Pad4)", "SCL", "unconnected"), ("Net-(J1-Pad3)", "SDA", "unnamed"),
])
def test_nets_match(a, b, state):
    assert assembly.nets_match(a, b) == state


def test_a_matching_cable_is_clean():
    res = run(data(power=True))
    assert kinds(res) == [("supply", "ok")]
    assert "12 mA" in res["checks"][0]["message"] and "500 mA" in res["checks"][0]["message"]


def test_crossed_wires_are_one_finding_with_a_swap_fix():
    res = run(data(), sensor=sensor_doc(sda="SCL", scl="SDA"))
    crossed = [f for f in res["checks"] if f["kind"] == "crossed"]
    assert len(crossed) == 1 and crossed[0]["wires"] == [3, 4]
    assert crossed[0]["fix"] == {"action": "swap", "cable": "W1", "wires": [3, 4], "label": "Swap wires 3 and 4"}
    assert "I2C_SDA on Main board meets SCL on Sensor board" in crossed[0]["message"]
    assert not [f for f in res["checks"] if f["kind"] == "net-mismatch"]
    # swapping the pin map clears it
    fixed = run(data(wires=[{"n": 1, "from": "1", "to": "1"}, {"n": 2, "from": "2", "to": "2"},
                            {"n": 3, "from": "3", "to": "4"}, {"n": 4, "from": "4", "to": "3"}]),
                sensor=sensor_doc(sda="SCL", scl="SDA"))
    assert kinds(fixed) == []


def test_missing_parts_pins_and_unconnected_pins_are_named():
    res = run(data(wires=[{"n": 1, "from": "1", "to": "9"}]))
    assert ("pin-missing", "error") in kinds(res)
    d = data()
    d["cables"][0]["to"]["ref"] = "J9"
    assert ("connector-missing", "error") in kinds(run(d))
    res = run(data(), sensor=sensor_doc(scl=""))
    f = next(f for f in res["checks"] if f["kind"] == "pin-unconnected")
    assert "J1 pin 4 on Sensor board" in f["message"]


def test_overlapping_boards_and_stacked_holes():
    # same height, same spot: overlap
    res = run(data(sensor_place={"x": 0, "y": 0, "z": 0}))
    assert ("overlap", "error") in kinds(res)
    # stacked above the main board: the main board's holes (40..60, 30..50 on its own outline,
    # centre 50, 35) are at -10..10, -5..15 in the assembly; the sensor's square of holes centres on 0, 5
    res = run(data(sensor_place={"x": 0, "y": 5, "z": 12}))
    assert not [f for f in res["checks"] if f["kind"] in ("overlap", "hole-misaligned")]
    # shifted by 3 mm: every hole is off
    res = run(data(sensor_place={"x": 3, "y": 5, "z": 12}))
    off = [f for f in res["checks"] if f["kind"] == "hole-misaligned"]
    assert len(off) == 4 and "3.0 mm from the nearest hole below" in off[0]["message"]


def test_a_board_without_an_outline_is_a_small_square_and_never_overlaps():
    # a new board: no Edge.Cuts, so the document's bbox is a 100 x 100 default
    blank = {"outline_bbox": None, "bbox": [0, 0, 100, 100], "footprints": []}
    info = assembly.board_info(blank)
    assert info["outline_missing"] and info["size"] == [20.0, 20.0] and info["center"] == [0.0, 0.0]
    res = run(data(sensor_place={"x": 0, "y": 0}), sensor=blank)
    assert ("overlap", "error") not in kinds(res)
    assert ("outline-missing", "info") in kinds(res)


@pytest.mark.parametrize("lib, value, family, pitch", [
    ("Connector_JST:JST_SH_SM04B-SRSS-TB_1x04-1MP_P1.00mm_Horizontal", "", "jst-sh", 1.0),
    ("Connector_JST:JST_XH_B2B-XH-A_1x02_P2.50mm_Vertical", "", "jst-xh", 2.5),
    ("Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "", "dupont", 2.54),
    ("Connector_IDC:IDC-Header_2x05_P2.54mm_Vertical", "", "idc-ribbon", 2.54),
    ("Connector_Generic:Conn_01x04_P2.00mm", "Conn_01x04", None, 2.0),
    # pin rows at another pitch are not Dupont or IDC
    ("Connector_PinHeader_1.27mm:PinHeader_1x04_P1.27mm_Vertical", "", None, 1.27),
    ("Connector_PinHeader_2.00mm:PinHeader_2x05_P2.00mm_Vertical", "", None, 2.0),
    ("", "Qwiic", "jst-sh", None),
])
def test_connector_family(lib, value, family, pitch):
    assert assembly.connector_family({"lib": lib, "value": value}) == (family, pitch)


def test_a_cable_type_that_fits_both_connectors_is_clean_and_suggested():
    d = data()
    d["cables"][0]["type"] = "jst-sh"
    assert kinds(run(d)) == []
    sh = {"lib": "Connector_JST:JST_SH", "value": ""}
    assert assembly.suggest_type(sh, sh) == "jst-sh"
    hdr = {"lib": "Connector_Generic:Conn_01x02_P2.54mm", "value": ""}
    assert assembly.suggest_type(hdr, {"lib": "PinHeader_1x02_P2.54mm", "value": ""}) == "dupont"
    assert assembly.suggest_type(sh, {"lib": "JST_XH_1x04_P2.50mm", "value": ""}) is None


def test_a_cable_type_that_does_not_fit_is_a_warning_with_a_fix():
    d = data()
    d["cables"][0]["type"] = "jst-xh"
    found = [f for f in run(d)["checks"] if f["kind"] == "cable-type"]
    assert len(found) == 1 and found[0]["severity"] == "warning"
    assert found[0]["message"] == "W1 is JST-XH 2.5 mm, but Main board J3 is a JST-SH connector."
    assert found[0]["fix"] == {"action": "set-type", "cable": "W1", "type": "jst-sh", "label": "Use JST-SH 1.0 mm"}
    d["cables"][0]["type"] = "4-pin harness from the drawer"   # free text: not checked
    assert kinds(run(d)) == []
    d["cables"][0]["type"] = "wires"                           # loose wires fit anything
    assert kinds(run(d)) == []


def test_power_wires_over_the_type_rating_are_a_warning():
    d = data(power=True)
    d["cables"][0]["type"] = "jst-sh"
    d["boards"][0]["power"]["supplies_ma"]["+3V3"] = 3000
    d["boards"][1]["power"]["draws_ma"]["VCC"] = 1500
    res = run(d)
    hot = [f for f in res["checks"] if f["kind"] == "cable-current"]
    assert len(hot) == 1 and hot[0]["severity"] == "warning"
    assert hot[0]["message"] == "W1 carries about 1500 mA on +3V3 over 1 wire; a JST-SH 1.0 mm wire takes about 1000 mA."
    d["cables"][0]["type"] = "jst-xh"                  # rated 3 A (but does not fit the connectors)
    assert not [f for f in run(d)["checks"] if f["kind"] == "cable-current"]
    assert run(d)["cable_types"][0]["id"] == "jst-sh"


def test_supply_over_budget_is_an_error():
    d = data(power=True)
    d["boards"][1]["power"]["draws_ma"]["VCC"] = 800
    res = run(d)
    assert res["checks"][0]["kind"] == "supply" and res["checks"][0]["severity"] == "error"


def test_suggest_wires_matches_by_net_name():
    main = assembly.board_info(main_doc())["connectors"][0]["pads"]
    sensor = list(reversed(assembly.board_info(sensor_doc())["connectors"][0]["pads"]))
    out = assembly.suggest_wires(main, sensor)
    assert out["wires"] == [{"n": 1, "from": "1", "to": "1"}, {"n": 2, "from": "2", "to": "2"},
                            {"n": 3, "from": "3", "to": "3"}, {"n": 4, "from": "4", "to": "4"}]
    assert out["unmatched_from"] == [] and out["unmatched_to"] == []


def test_a_broken_board_is_reported_not_fatal():
    d = assembly.validate(data())

    def load(rel):
        if rel.startswith("sensor"):
            raise ValueError("cannot read sensor/sensor.kicad_pcb")
        return main_doc(), 1.6
    res = assembly.resolve_data(d, load)
    assert res["boards"]["sensor"] is None
    assert ("board-missing", "error") in kinds(res)


# ---- routes ---------------------------------------------------------------------- #

def two_boards(proj):
    src = os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb")
    for name in ("main-board", "sensor-board"):
        os.makedirs(os.path.join(proj, name))
        shutil.copy(src, os.path.join(proj, name, name + ".kicad_pcb"))


def test_routes_create_place_wire_and_check(server):
    two_boards(server.proj)
    status, out = post(server, "/api/v1/assembly/new", {
        "name": "ws", "boards": ["main-board/main-board.kicad_pcb", "sensor-board/sensor-board.kicad_pcb"]})
    assert status == 200, out
    assert out["file"] == "ws.assembly.json"
    a = out["assembly"]
    assert [b["id"] for b in a["boards"]] == ["main-board", "sensor-board"]
    # side by side: the second board starts 10 mm right of the first (30 mm wide outlines)
    assert a["boards"][1]["place"]["x"] == pytest.approx(40.0)
    assert out["boards"]["main-board"]["connectors"][0]["ref"] == "J1"
    assert not [f for f in out["checks"] if f["severity"] in ("error", "warning")]

    status, sug = post(server, "/api/v1/assembly/suggest", {
        "file": "ws.assembly.json", "from": {"board": "main-board", "ref": "J1"},
        "to": {"board": "sensor-board", "ref": "J1"}})
    assert status == 200 and sug["wires"] == [{"n": 1, "from": "1", "to": "1"}, {"n": 2, "from": "2", "to": "2"}]
    assert sug["type"] == "dupont"      # PinHeader_1x02_P2.54mm on both ends

    a["cables"] = [{"id": "W1", "from": {"board": "main-board", "ref": "J1"},
                    "to": {"board": "sensor-board", "ref": "J1"},
                    "wires": [{"n": 1, "from": "1", "to": "2"}, {"n": 2, "from": "2", "to": "1"}]}]
    before = open(os.path.join(server.proj, "main-board", "main-board.kicad_pcb")).read()
    status, out = post(server, "/api/v1/assembly/save", {"file": "ws.assembly.json", "assembly": a})
    assert status == 200, out
    assert [f["kind"] for f in out["checks"]] == ["crossed"]
    # moving a board or wiring a cable writes only the assembly file
    assert open(os.path.join(server.proj, "main-board", "main-board.kicad_pcb")).read() == before
    on_disk = json.load(open(os.path.join(server.proj, "ws.assembly.json")))
    assert on_disk["cables"][0]["wires"][0] == {"n": 1, "from": "1", "to": "2"}

    status, _, body = get(server, "/api/v1/assembly/file?file=ws.assembly.json")
    assert status == 200 and json.loads(body)["checks"][0]["kind"] == "crossed"
    status, _, body = get(server, "/api/v1/assembly")
    listing = json.loads(body)
    assert listing["files"] == ["ws.assembly.json"]
    assert "sensor-board/sensor-board.kicad_pcb" in listing["boards"]


def test_routes_add_a_new_board_stacked(server):
    two_boards(server.proj)
    post(server, "/api/v1/assembly/new", {"name": "ws", "boards": ["main-board/main-board.kicad_pcb"]})
    status, out = post(server, "/api/v1/assembly/add-board", {
        "file": "ws.assembly.json", "new": "button-board", "place": "stacked", "on": "main-board"})
    assert status == 200, out
    assert os.path.isfile(os.path.join(server.proj, "button-board", "button-board.kicad_pcb"))
    board = out["assembly"]["boards"][1]
    assert board["pcb"] == "button-board/button-board.kicad_pcb"
    assert board["place"]["z"] == pytest.approx(1.6 + 11.0)
    status, out = post(server, "/api/v1/assembly/add-board", {
        "file": "ws.assembly.json", "pcb": "main-board/main-board.kicad_pcb"})
    assert status == 409


def test_routes_refuse_bad_files(server):
    status, out = post(server, "/api/v1/assembly/save", {"file": "../x.assembly.json", "assembly": {}})
    assert status == 400
    status, out = post(server, "/api/v1/assembly/save", {"file": "nope.assembly.json", "assembly": {}})
    assert status == 404
    status, out = post(server, "/api/v1/assembly/new", {"name": "ws", "boards": ["../x.kicad_pcb"]})
    assert status == 400


# ---- STEP export ---------------------------------------------------------------- #

FAKE = """#!%(py)s
import json, os, sys
args = sys.argv[1:]
with open(%(log)r, "a") as fh:
    fh.write(json.dumps(args) + "\\n")
if "-o" in args:
    open(args[args.index("-o") + 1], "w").write("ISO-10303-21;")
else:
    spec = json.load(open(os.environ["NETLOOM_ASM_SPEC"]))
    with open(%(log)r, "a") as fh:
        fh.write(json.dumps(spec["boards"]) + "\\n")
    open(spec["out"], "w").write("ISO-10303-21; joined")
"""


def fake(tmp_path, name):
    log = str(tmp_path / (name + ".log"))
    path = tmp_path / name
    path.write_text(FAKE % {"py": sys.executable, "log": log})
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path), log


def wait(srv, jid):
    end = time.time() + 15
    while time.time() < end:
        _, _, body = get(srv, "/api/v1/assembly/export/" + jid)
        job = json.loads(body)["job"]
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("export did not finish")


@pytest.mark.parametrize("with_freecad", [True, False])
def test_step_export_places_each_board(server, tmp_path, monkeypatch, with_freecad):
    monkeypatch.setattr(view_export, "EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setattr(view_export, "JOBS", {})
    cli, cli_log = fake(tmp_path, "kicad-cli")
    monkeypatch.setattr(api, "find_tool", lambda name: cli)
    fc, fc_log = fake(tmp_path, "freecadcmd")
    monkeypatch.setattr(view_assembly, "find_freecad", lambda: fc if with_freecad else None)
    two_boards(server.proj)
    _, out = post(server, "/api/v1/assembly/new", {
        "name": "ws", "boards": ["main-board/main-board.kicad_pcb", "sensor-board/sensor-board.kicad_pcb"]})
    a = out["assembly"]
    a["boards"][1]["place"].update(y=5, z=12, rot=90, rx=10, ry=-20)
    post(server, "/api/v1/assembly/save", {"file": "ws.assembly.json", "assembly": a})
    status, out = post(server, "/api/v1/assembly/export", {"file": "ws.assembly.json", "format": "step"})
    assert status == 200, out
    job = wait(server, out["job"]["id"])
    assert job["state"] == "done", job
    calls = [json.loads(line) for line in open(cli_log)]
    assert len(calls) == 2
    # the outline centre of rc_led (100..130, 100..118) is each STEP's origin
    assert calls[0][calls[0].index("--user-origin") + 1] == "115.0000x109.0000mm"
    status, headers, body = get(server, job["download"])
    assert status == 200
    if with_freecad:
        placed = json.loads(open(fc_log).read().splitlines()[-1])
        assert [(b["name"], b["x"], b["y"], b["z"], b["rot"], b["rx"], b["ry"]) for b in placed] == [
            ("Main board", 0.0, -0.0, 0.0, 0.0, 0.0, 0.0), ("Sensor board", 40.0, -5.0, 12.0, 90.0, 10.0, -20.0)]
        assert job["filename"] == "ws.step" and body == b"ISO-10303-21; joined"
    else:
        assert job["filename"] == "ws-step.zip" and body[:2] == b"PK"


# ---- agent tools ------------------------------------------------------------------ #

def test_agent_reads_the_assembly_and_wires_a_cable(tmp_path):
    import agent_core as ac
    proj = str(tmp_path)
    two_boards(proj)
    out = ac._dispatch(proj, "design.assembly", {})
    assert out["ok"] is False and "no assembly" in out["error"]
    view_assembly.post("/api/v1/assembly/new", {"name": "ws", "boards": [
        "main-board/main-board.kicad_pcb", "sensor-board/sensor-board.kicad_pcb"]}, proj)
    before = open(os.path.join(proj, "main-board", "main-board.kicad_pcb")).read()

    out = ac._dispatch(proj, "design.assembly", {})
    assert out["ok"] and out["file"] == "ws.assembly.json"
    assert out["boards"]["main-board"]["connectors"][0]["ref"] == "J1"

    out = ac._dispatch(proj, "design.assembly-cable", {
        "from": {"board": "main-board", "ref": "J1"}, "to": {"board": "sensor-board", "ref": "J1"},
        "type": "JST-SH 2-pin"})
    assert out["ok"], out
    cable = out["assembly"]["cables"][0]
    assert cable["id"] == "W1" and [(w["from"], w["to"]) for w in cable["wires"]] == [("1", "1"), ("2", "2")]
    assert cable["type"] == "JST-SH 2-pin"     # given: kept as free text
    assert not [f for f in out["checks"] if f["severity"] in ("error", "warning")]
    assert open(os.path.join(proj, "main-board", "main-board.kicad_pcb")).read() == before

    out = ac._dispatch(proj, "design.assembly-cable", {
        "id": "W1", "from": {"board": "main-board", "ref": "J1"}, "to": {"board": "sensor-board", "ref": "J1"},
        "wires": [{"from": "1", "to": "2"}, {"from": "2", "to": "1"}]})
    assert len(out["assembly"]["cables"]) == 1 and [f["kind"] for f in out["checks"]] == ["crossed"]
    assert out["assembly"]["cables"][0]["type"] == "dupont"   # not given: the type that fits both ends
    assert out["cable_types"]["dupont"] == "Dupont jumpers 2.54 mm"

    out = ac._dispatch(proj, "design.assembly-cable", {
        "from": {"board": "main-board", "ref": "J9"}, "to": {"board": "sensor-board", "ref": "J1"}})
    assert out["ok"] is False and "J9" in out["error"]
    assert "design.assembly" in ac.READONLY_TOOLS and "design.assembly-cable" in ac.EXTRA_TOOLS


def test_stacked_on_follows_a_tilted_base():
    info = {"thickness": 1.6}
    flat = assembly.stacked_on({"x": 10, "y": 5, "z": 2, "rot": 30}, info, info)
    assert (flat["x"], flat["y"], flat["z"]) == (10, 5, 2 + 1.6 + 11)
    # tilted 90 degrees about x: the base's up points along assembly -y (KiCad's y is down)
    up = assembly.stacked_on({"x": 0, "y": 0, "z": 0, "rot": 0, "rx": 90, "ry": 0}, info, info)
    assert (up["x"], up["y"], up["z"], up["rx"]) == (0, 12.6, 0, 90)
    base = {"x": 0, "y": 0, "z": 0, "rot": 0, "rx": 90, "ry": 0}
    top = assembly.to_assembly({"center": (5, 5), "thickness": 1.6}, base, 5, 5, 12.6)
    assert [round(v, 6) + 0 for v in top] == [up["x"], up["y"], up["z"]]


@pytest.mark.parametrize("lib", ["Connector_PinHeader_1.27mm:PinHeader_1x04_P1.27mm_Vertical",
                                 "Connector_PinHeader_2.00mm:PinHeader_1x04_P2.00mm_Vertical"])
def test_fine_pitch_header_is_not_dupont(lib):
    head = {"lib": lib, "value": "Conn_01x04"}
    assert assembly._fits("dupont", head) is not None
    assert assembly._fits("idc-ribbon", head) is not None
    assert assembly.suggest_type(head, head) is None
    std = {"lib": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", "value": ""}
    assert assembly.suggest_type(std, std) == "dupont"


def test_agent_creates_the_assembly_and_adds_a_board(tmp_path):
    """The agent no longer sends the user to the Assembly view for this."""
    import agent_core as ac
    proj = str(tmp_path)
    two_boards(proj)
    main, sensor = "main-board/main-board.kicad_pcb", "sensor-board/sensor-board.kicad_pcb"
    assert "design.assembly-boards" in ac.EXTRA_TOOLS
    out = ac._dispatch(proj, "design.assembly", {})
    assert "design.assembly-boards" in out["error"]
    before = open(os.path.join(proj, main)).read()

    out = ac._dispatch(proj, "design.assembly-boards", {"name": "clock", "boards": [main]})
    assert out["ok"], out
    assert out["file"] == "clock.assembly.json" and list(out["boards"]) == ["main-board"]
    # a second call adds what is missing, and only that
    out = ac._dispatch(proj, "design.assembly-boards", {"boards": [main, sensor]})
    assert out["ok"], out
    assert [b["pcb"] for b in out["assembly"]["boards"]] == [main, sensor]
    assert out["boards"]["sensor-board"]["connectors"][0]["ref"] == "J1"
    a, b = (x["place"] for x in out["assembly"]["boards"])
    assert (a["x"], a["y"]) != (b["x"], b["y"])           # side by side, not on top of each other
    again = ac._dispatch(proj, "design.assembly-boards", {"boards": [sensor]})
    assert not again["ok"] and "already in clock.assembly.json" in again["error"]
    # the cable tool works on what was made
    out = ac._dispatch(proj, "design.assembly-cable", {
        "from": {"board": "main-board", "ref": "J1"}, "to": {"board": "sensor-board", "ref": "J1"}})
    assert out["ok"] and out["assembly"]["cables"][0]["id"] == "W1"
    assert open(os.path.join(proj, main)).read() == before     # boards are not written
    # refused input
    for bad in ({"boards": []}, {"boards": [main, main]}, {"boards": ["nope.kicad_pcb"], "name": "x"},
                {"boards": [main], "name": "../x"}):
        out = ac._dispatch(proj, "design.assembly-boards", bad)
        assert out["ok"] is False and out["error"], bad
    assert sorted(n for n in os.listdir(proj) if n.endswith(".assembly.json")) == ["clock.assembly.json"]
    # without a name the project's own
    os.remove(os.path.join(proj, "clock.assembly.json"))
    out = ac._dispatch(proj, "design.assembly-boards", {"boards": [main, sensor]})
    assert out["ok"] and out["file"] == os.path.basename(proj) + ".assembly.json"

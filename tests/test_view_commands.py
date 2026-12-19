"""v6 edit commands (view_commands.py): validation + effects on real files."""

import os
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_commands as vc  # noqa: E402
from netloomcore import library  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402
from netloomcore.board import document as bd  # noqa: E402
from netloomcore.schematic import document as sd  # noqa: E402

HAVE_LIBS = library.system_dir() is not None


_BASE = []


@pytest.fixture(autouse=True)
def _tmp_base(tmp_path):
    """project()/zoned_project() build their folders under the test's tmp_path."""
    _BASE[:] = [str(tmp_path)]
    yield
    _BASE.clear()


def project():
    d = tempfile.mkdtemp(prefix="v6-cmd-", dir=_BASE[0])
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d, os.path.join(d, "rc_led.kicad_sch"), os.path.join(d, "rc_led.kicad_pcb")


def zoned_project():
    d = tempfile.mkdtemp(prefix="v6-zone-", dir=_BASE[0])
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led_zone")):
        src = os.path.join(ROOT, "samples", "rc_led_zone", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d, os.path.join(d, "rc_led_zone.kicad_pcb")


@pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
def test_place_move_rotate_undo_symbol():
    d, sch, _ = project()
    out = vc.apply("sch", sch, d, [{"op": "place-symbol", "lib_id": "Device:R", "at": [100, 60], "angle": 90}])
    assert out[0]["reference"] == "R2"
    doc, _ = sd.load_document(sch)
    r2 = next(s for s in doc["symbols"] if s["ref"] == "R2")
    assert r2["rot"] == 90 and r2["value"] == "R"
    ref = next(f for f in r2["fields"] if f["name"] == "Reference")
    assert ref["at"] == [100, 57.968] and not ref["hidden"]  # library offset, turned
    vc.apply("sch", sch, d, [{"op": "move-symbol", "uuid": r2["uuid"], "at": [110, 60]},
                             {"op": "rotate-symbol", "uuid": r2["uuid"], "angle": 90}])
    doc, _ = sd.load_document(sch)
    r2 = next(s for s in doc["symbols"] if s["ref"] == "R2")
    assert r2["at"] == [110, 60] and r2["rot"] == 180
    res = vc.apply("sch", sch, d, [{"op": "undo"}])
    assert res[0]["undone"]["op"] == "rotate-symbol"
    if shutil.which("kicad-cli"):
        proc = subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o",
                               os.path.join(d, "n.net"), sch], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        assert '(ref "R2")' in open(os.path.join(d, "n.net")).read()


@pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
def test_place_power_symbol_and_wire_connect():
    d, sch, _ = project()
    vc.apply("sch", sch, d, [{"op": "place-symbol", "lib_id": "power:GND", "at": [120.65, 80.01]}])
    doc, _ = sd.load_document(sch)
    pwr = [s for s in doc["symbols"] if s["power"] and s["value"] == "GND"]
    new = max(pwr, key=lambda s: s["at"][0])
    assert new["ref"].startswith("#PWR")
    pin = new["pins"][0]["at"]
    vc.apply("sch", sch, d, [{"op": "add-wire", "points": [[pin[0], pin[1] - 5.08], pin]},
                             {"op": "add-label", "text": "TEST_NET", "at": [pin[0], pin[1] - 5.08]}])
    doc, _ = sd.load_document(sch)
    gnd = next(n for n in doc["nets"] if n["name"] == "GND")
    assert any(u in gnd["items"] for u in [w["uuid"] for w in doc["wires"]])


def test_label_kinds_no_connect_and_undo():
    d, sch, _ = project()
    original = open(sch, encoding="utf-8").read()
    cmds = [
        {"op": "add-label", "kind": "global", "shape": "input", "text": "BUS_A", "at": [200, 200]},
        {"op": "add-label", "kind": "global", "shape": "output", "text": "BUS_A", "at": [210, 200]},
        {"op": "add-label", "kind": "hier", "shape": "bidirectional", "text": "BUS_A", "at": [220, 200]},
        {"op": "add-no-connect", "at": [230, 200]},
    ]
    vc.apply("sch", sch, d, cmds)
    doc, _ = sd.load_document(sch)
    globals_ = [l for l in doc["labels"] if l["kind"] == "global" and l["text"] == "BUS_A"]
    hier = next(l for l in doc["labels"] if l["kind"] == "hier" and l["text"] == "BUS_A")
    assert len(globals_) == 2 and globals_[0]["net"] == globals_[1]["net"]
    assert globals_[0]["shape"] == "input" and globals_[1]["shape"] == "output"
    assert hier["shape"] == "bidirectional" and hier["net"] != globals_[0]["net"]
    assert doc["nets"][globals_[0]["net"]]["name"] == "BUS_A"
    assert doc["nets"][hier["net"]]["name"] == "/BUS_A"
    assert any(n["at"] == [230, 200] for n in doc["no_connects"])
    if shutil.which("kicad-cli"):
        proc = subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o",
                               os.path.join(d, "labels.net"), sch], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    for _ in cmds:
        vc.apply("sch", sch, d, [{"op": "undo"}])
    assert open(sch, encoding="utf-8").read() == original
    for cmd in (
        {"op": "add-label", "kind": "directed", "text": "X", "at": [1, 1]},
        {"op": "add-label", "kind": "global", "shape": "sideways", "text": "X", "at": [1, 1]},
        {"op": "add-label", "kind": "local", "shape": "input", "text": "X", "at": [1, 1]},
    ):
        with pytest.raises(vc.CommandError):
            vc.apply("sch", sch, d, [cmd])


@pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
def test_multi_unit_place_preview_and_annotate():
    d, sch, _ = project()
    one = vc.symbol_preview("Amplifier_Operational:LM358", d, unit=1)
    two = vc.symbol_preview("Amplifier_Operational:LM358", d, unit=2)
    assert one["units"] == 3 and two["unit"] == 2 and one["pins"] != two["pins"]
    out = vc.apply("sch", sch, d, [{"op": "place-symbol", "lib_id": "Amplifier_Operational:LM358", "at": [150, 150]}])[0]
    assert out["reference"] == "U1" and out["unit"] == 1 and out["next_unit"] == 2
    assert out["preview"]["unit"] == 2
    out2 = vc.apply("sch", sch, d, [{"op": "place-symbol", "lib_id": "Amplifier_Operational:LM358",
                                      "reference": out["reference"], "unit": out["next_unit"], "at": [170, 150]}])[0]
    assert out2["reference"] == "U1" and out2["unit"] == 2 and out2["next_unit"] == 3
    out3 = vc.apply("sch", sch, d, [{"op": "place-symbol", "lib_id": "Amplifier_Operational:LM358",
                                      "reference": "U1", "unit": 3, "at": [190, 150]}])[0]
    assert out3["next_unit"] is None
    doc, _ = sd.load_document(sch)
    units = [s for s in doc["symbols"] if s["lib_id"] == "Amplifier_Operational:LM358"]
    assert sorted(s["unit"] for s in units) == [1, 2, 3] and {s["ref"] for s in units} == {"U1"}
    with pytest.raises(vc.CommandError, match="all units|already placed"):
        vc.apply("sch", sch, d, [{"op": "place-symbol", "lib_id": "Amplifier_Operational:LM358",
                                  "reference": "U1", "unit": 2, "at": [200, 150]}])
    vc.apply("sch", sch, d, [{"op": "annotate", "all": True}])
    doc, _ = sd.load_document(sch)
    units = [s for s in doc["symbols"] if s["lib_id"] == "Amplifier_Operational:LM358"]
    assert len({s["ref"] for s in units}) == 1
    if shutil.which("kicad-cli"):
        proc = subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o",
                               os.path.join(d, "multi.net"), sch], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
def test_annotate_unannotated_only_and_undo():
    d, sch, _ = project()
    model = vc._model("sch", sch, d)
    model.place_symbol("Device:R", [150, 150], reference="R?",
                       lib_symbol=library.find_symbol("Device:R", d))
    before = open(sch, encoding="utf-8").read()
    out = vc.apply("sch", sch, d, [{"op": "annotate"}])[0]
    assert out["count"] == 1
    doc, _ = sd.load_document(sch)
    assert any(s["ref"] == "R2" and s["at"] == [150, 150] for s in doc["symbols"])
    assert any(s["ref"] == "R1" for s in doc["symbols"])
    vc.apply("sch", sch, d, [{"op": "undo"}])
    assert open(sch, encoding="utf-8").read() == before


def test_drawing_tools_bus_image_and_text_edit():
    d, sch, _ = project()
    original = open(sch, encoding="utf-8").read()
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    cmds = [
        {"op": "add-drawing", "kind": "text", "text": "note", "at": [200, 200]},
        {"op": "add-drawing", "kind": "text_box", "text": "boxed", "at": [210, 200], "size": [20, 10]},
        {"op": "add-drawing", "kind": "polyline", "points": [[200, 210], [210, 220], [220, 210]]},
        {"op": "add-drawing", "kind": "rectangle", "start": [200, 230], "end": [220, 240]},
        {"op": "add-drawing", "kind": "circle", "center": [240, 235], "radius": 5},
        {"op": "add-drawing", "kind": "arc", "start": [260, 240], "mid": [265, 230], "end": [270, 240]},
        {"op": "add-drawing", "kind": "bus", "points": [[200, 250], [220, 250]]},
        {"op": "add-drawing", "kind": "bus_entry", "at": [210, 250], "size": [2.54, 2.54]},
        {"op": "add-drawing", "kind": "image", "at": [250, 250], "data": png},
    ]
    vc.apply("sch", sch, d, cmds)
    doc, _ = sd.load_document(sch)
    assert {t["text"] for t in doc["texts"]} >= {"note", "boxed"}
    assert {g["t"] for g in doc["graphics"]} >= {"poly", "rect", "circle", "arc"}
    assert any(w["kind"] == "bus" for w in doc["wires"])
    assert any(w["kind"] == "bus_entry" for w in doc["wires"])
    assert len(doc["images"]) == 1 and doc["images"][0]["data"] == png
    text = next(t for t in doc["texts"] if t["text"] == "note")
    vc.apply("sch", sch, d, [{"op": "set-text", "uuid": text["uuid"], "text": "edited"}])
    assert any(t["text"] == "edited" for t in sd.load_document(sch)[0]["texts"])
    if shutil.which("kicad-cli"):
        proc = subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o",
                               os.path.join(d, "drawings.net"), sch], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    for _ in range(len(cmds) + 1):
        vc.apply("sch", sch, d, [{"op": "undo"}])
    assert open(sch, encoding="utf-8").read() == original


def test_page_settings_and_undo():
    d, sch, _ = project()
    original = open(sch, encoding="utf-8").read()
    vc.apply("sch", sch, d, [{"op": "set-page", "paper": {"size": "A3", "portrait": True},
                              "title": {"title": "Phase 2", "date": "2026-10-25", "rev": "B",
                                        "company": "ACME", "comment1": "hello"}}])
    doc, _ = sd.load_document(sch)
    assert doc["paper"] == {"size": "A3", "w": 297, "h": 420, "portrait": True}
    assert doc["title_block"] == {"title": "Phase 2", "date": "2026-10-25", "rev": "B",
                                  "company": "ACME", "comment1": "hello"}
    vc.apply("sch", sch, d, [{"op": "set-page", "paper": {"size": "User", "width": 320, "height": 240}}])
    assert sd.load_document(sch)[0]["paper"]["w"] == 320
    vc.apply("sch", sch, d, [{"op": "undo"}, {"op": "undo"}])
    assert open(sch, encoding="utf-8").read() == original
    with pytest.raises(vc.CommandError):
        vc.apply("sch", sch, d, [{"op": "set-page", "paper": {"size": "A9"}}])
    with pytest.raises(vc.CommandError):
        vc.apply("sch", sch, d, [{"op": "set-page", "paper": {"size": "User", "width": -1, "height": 20}}])


def test_board_commands():
    d, _, pcb = project()
    doc, _ = bd.load_document(pcb)
    pad = next(p for f in doc["footprints"] for p in f["pads"] if p["net"] == "GND")
    vc.apply("pcb", pcb, d, [
        {"op": "add-track", "points": [pad["at"], [pad["at"][0], pad["at"][1] + 2]], "width": 0.3, "layer": "F.Cu", "net": "GND", "force": True},
        {"op": "add-via", "at": [pad["at"][0], pad["at"][1] + 2], "net": "GND", "force": True},
    ])
    doc2, _ = bd.load_document(pcb)
    assert len(doc2["tracks"]) == len(doc["tracks"]) + 1 and len(doc2["vias"]) == 1
    new = next(t for t in doc2["tracks"] if t["uuid"] not in {x["uuid"] for x in doc["tracks"]})
    assert new["net"] == "GND" and new["w"] == 0.3
    fp = doc["footprints"][0]
    vc.apply("pcb", pcb, d, [{"op": "rotate-footprint", "uuid": fp["uuid"], "angle": 90},
                             {"op": "flip-footprint", "uuid": fp["uuid"]}])
    doc3, _ = bd.load_document(pcb)
    fp3 = next(f for f in doc3["footprints"] if f["uuid"] == fp["uuid"])
    assert fp3["side"] == ("B" if fp["side"] == "F" else "F")
    # footprints can be deleted too (parity phase 1); undo brings back the exact text
    text = open(pcb, encoding="utf-8").read()
    vc.apply("pcb", pcb, d, [{"op": "delete", "uuids": [fp["uuid"]]}])
    assert not any(f["uuid"] == fp["uuid"] for f in bd.load_document(pcb)[0]["footprints"])
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert open(pcb, encoding="utf-8").read() == text


def _drc_violations(board):
    import json
    if not shutil.which("kicad-cli"):
        pytest.skip("kicad-cli missing")
    out = os.path.join(os.path.dirname(board), "drc-count.json")
    proc = subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json",
                           "-o", out, board], capture_output=True, text=True)
    assert proc.returncode != 3, proc.stderr[-300:]
    return len(json.load(open(out, encoding="utf-8")).get("violations") or [])


def test_board_graphics_and_text():
    """Phase-5 S2: gr_line/rect/circle/arc/poly + gr_text land as valid KiCad
    nodes (kicad-cli parses the board; no new DRC violation) and undo is
    byte-exact."""
    d, _, pcb = project()
    doc, _ = bd.load_document(pcb)
    before = open(pcb, encoding="utf-8").read()
    base = _drc_violations(pcb)
    vc.apply("pcb", pcb, d, [
        {"op": "add-graphic", "kind": "line", "points": [[101, 116], [104, 116]], "layer": "Dwgs.User"},
        {"op": "add-graphic", "kind": "rect", "points": [[101, 116.5], [104, 117.5]], "layer": "Dwgs.User", "width": 0.12},
        {"op": "add-graphic", "kind": "circle", "points": [[108, 116.5], [110, 116.5]], "layer": "Dwgs.User"},
        {"op": "add-graphic", "kind": "arc", "points": [[111, 117], [112, 116], [113, 117]], "layer": "Dwgs.User"},
        {"op": "add-graphic", "kind": "poly", "points": [[115, 116], [117, 116], [116, 117.5]], "layer": "Dwgs.User"},
        {"op": "add-text", "text": "REV A", "at": [120, 116.5], "layer": "Dwgs.User", "size": 1.27},
    ])
    doc2, _ = bd.load_document(pcb)
    assert len(doc2["graphics"]) == len(doc["graphics"]) + 5
    assert len(doc2["texts"]) == len(doc["texts"]) + 1
    assert any(t["text"] == "REV A" and t["layer"] == "Dwgs.User" for t in doc2["texts"])
    # an unopenable board makes kicad-cli exit 3; user layers add no violation
    assert _drc_violations(pcb) == base
    for _ in range(6):
        vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert open(pcb, encoding="utf-8").read() == before


def test_drawn_edge_cuts_outline_is_as_valid_as_kicads():
    """Replacing rc_led's gr_rect outline with one our writer builds keeps the
    DRC result identical (acceptance: 'draw a closed outline -> no
    invalid_outline')."""
    d, _, pcb = project()
    outline = next(g for g in bd.load_document(pcb)[0]["graphics"] if g["layer"] == "Edge.Cuts")
    base = _drc_violations(pcb)
    vc.apply("pcb", pcb, d, [{"op": "delete", "uuids": [outline["uuid"]]},
                             {"op": "add-graphic", "kind": "rect",
                              "points": [[100, 100], [130, 118]],
                              "layer": "Edge.Cuts", "width": 0.1}])
    assert _drc_violations(pcb) == base
    g = [x for x in bd.load_document(pcb)[0]["graphics"] if x["layer"] == "Edge.Cuts"]
    assert len(g) == 1 and g[0]["t"] in ("poly", "polygon")


def test_zone_create_flags_and_outline_edit():
    """Phase-5 S3a: a pour and a keep-out land as valid KiCad zones (flags
    reach the document) and an outline edit keeps the filled polygons."""
    d, pcb = zoned_project()
    doc, _ = bd.load_document(pcb)
    pour = next(z for z in doc["zones"] if not z["keepout"])
    assert pour["flags"] == {} and pour["fills"]
    assert doc["zones"], doc["zones"][:1]
    ko = next(z for z in doc["zones"] if z["keepout"])
    assert ko["flags"] == {"tracks": True, "vias": True, "pads": False,
                           "copperpour": True, "footprints": False}
    base = _drc_violations(pcb)
    vc.apply("pcb", pcb, d, [
        {"op": "add-zone", "points": [[104, 112], [110, 112], [110, 117], [104, 117]],
         "net": "GND", "layers": ["B.Cu"], "name": "POUR2"},
        {"op": "add-zone", "points": [[118, 108], [121, 108], [121, 111], [118, 111]],
         "layers": ["F.Cu", "B.Cu"], "name": "KO2",
         "keepout": {"tracks": True, "pads": True}},
    ])
    doc2, _ = bd.load_document(pcb)
    assert len(doc2["zones"]) == len(doc["zones"]) + 2
    ko2 = next(z for z in doc2["zones"] if z["name"] == "KO2")
    assert ko2["keepout"] and ko2["flags"]["tracks"] and ko2["flags"]["pads"] \
        and not ko2["flags"]["vias"] and not ko2["flags"]["copperpour"]
    # no new violation: KO2 does not forbid copperpour, so the existing fill
    # inside it is legal (a copperpour flag there would, correctly, flag it)
    assert _drc_violations(pcb) == base
    # outline edit keeps the pour's filled polygons and undo is exact
    before = open(pcb, encoding="utf-8").read()
    vc.apply("pcb", pcb, d, [{"op": "set-zone-outline", "uuid": pour["uuid"],
                             "points": [[100.3, 100.3], [129.7, 100.3], [129.7, 116], [100.3, 116]]}])
    edited = next(z for z in bd.load_document(pcb)[0]["zones"] if z["uuid"] == pour["uuid"])
    assert len(edited["fills"]) == len(pour["fills"]) and len(edited["outline"]) == 4
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert open(pcb, encoding="utf-8").read() == before


def test_keepout_refuses_track_and_via():
    """A keep-out forbids what its flags name, absolutely, and force bypasses."""
    d, pcb = zoned_project()
    inside = [[123, 112.5], [126, 112.5]]     # the fixture keep-out spans 122-127 x 110-115
    with pytest.raises(vc.CommandError, match=r"refused: keep-out .* forbids track"):
        vc.apply("pcb", pcb, d, [{"op": "add-track", "points": inside,
                                 "layer": "F.Cu", "net": "GND"}])
    with pytest.raises(vc.CommandError, match=r"refused: keep-out .* forbids via"):
        vc.apply("pcb", pcb, d, [{"op": "add-via", "at": [123.5, 113], "net": "GND"}])
    vc.apply("pcb", pcb, d, [{"op": "add-track", "points": inside,
                              "layer": "F.Cu", "net": "GND", "force": True}])
    assert _drc_violations(pcb) >= 1        # kicad-cli agrees it is illegal


@pytest.mark.parametrize("cmd,msg", [
    ({"op": "nope"}, "unknown pcb op"),
    ({"op": "add-track", "points": [[0, 0]]}, "points must be"),
    ({"op": "add-track", "points": [[0, 0], [float("nan"), 0]]}, "finite"),
    ({"op": "add-track", "points": [[0, 0], [1, 0]], "layer": "F.SilkS"}, "copper"),
    ({"op": "add-via", "at": [0, 0], "size": 0.4, "drill": 1.0}, "drill"),
    ({"op": "add-graphic", "kind": "star", "points": [[0, 0], [1, 1]]}, "line|rect"),
    ({"op": "add-text", "text": "", "at": [0, 0]}, "text must be"),
    ({"op": "rotate-footprint", "uuid": "x", "angle": 45}, "multiple of 90"),
    ({"op": "move-footprint", "uuid": "nope", "at": [0, 0]}, "footprint"),
])
def test_board_command_validation(cmd, msg):
    d, _, pcb = project()
    with pytest.raises(vc.CommandError, match=msg):
        vc.apply("pcb", pcb, d, [cmd])


def test_batch_shape_is_checked():
    d, sch, _ = project()
    for bad in (None, [], [{}] * 100, ["x"]):
        with pytest.raises(vc.CommandError):
            vc.apply("sch", sch, d, bad)


@pytest.mark.skipif(not (HAVE_LIBS and shutil.which("kicad-cli")), reason="needs KiCad")
def test_erc_positions_land_on_pins():
    import view_api_v1
    d, sch, _ = project()
    vc.apply("sch", sch, d, [{"op": "place-symbol", "lib_id": "Device:R", "at": [101.6, 60.96]}])
    doc, _ = sd.load_document(sch)
    pins = {tuple(p["at"]) for s in doc["symbols"] if s["ref"] == "R2" for p in s["pins"]}
    report = view_api_v1.run_check(d, "sch", "rc_led.kicad_sch")
    spots = {tuple(i["pos"]) for v in report["violations"] for i in v["items"] if "R2" in i["description"]}
    assert spots and spots <= pins


@pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
def test_annotate_gives_every_part_its_own_reference_and_fills_unit_packages():
    d, sch, _ = project()
    model = vc._model("sch", sch, d)
    for x in (150, 170):
        model.place_symbol("Device:R", [x, 150], reference="R?", lib_symbol=library.find_symbol("Device:R", d))
    lm = library.find_symbol("Amplifier_Operational:LM358", d)
    for x, unit in ((150, 1), (170, 2), (190, 1)):
        model.place_symbol("Amplifier_Operational:LM358", [x, 180], reference="U?", unit=unit, value="LM358", lib_symbol=lm)
    vc.apply("sch", sch, d, [{"op": "annotate"}])
    doc, _ = sd.load_document(sch)
    refs = {(s["at"][0], s["at"][1]): (s["ref"], s["unit"]) for s in doc["symbols"] if not s["power"]}
    assert {refs[(150, 150)][0], refs[(170, 150)][0]} == {"R2", "R3"}          # never a shared number
    assert refs[(150, 180)][0] == refs[(170, 180)][0] != refs[(190, 180)][0]   # units 1 + 2 = one package
    resistors = [s["ref"] for s in doc["symbols"] if s["lib_id"] == "Device:R"]
    assert len(resistors) == len(set(resistors))


# ---- aux origin (set-aux-origin) -------------------------------------------- #

def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _entry_lines(text):
    return [l for l in text.splitlines() if "aux_axis_origin" in l]


def _without_entry(text):
    return "".join(l for l in text.splitlines(True) if "aux_axis_origin" not in l)


def _geometry(doc):
    return {k: doc[k] for k in ("footprints", "tracks", "vias", "zones", "graphics", "texts")}


def _no_setup_board():
    d, _, pcb = project()
    tree = ks.parse(_read(pcb))
    assert ks.remove_child(tree, "setup") == 1
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(ks.dumps(tree) + "\n")
    return d, pcb


def test_aux_origin_defaults_to_zero_on_samples():
    for rel in ("rc_led/rc_led", "rc_led_zone/rc_led_zone", "broken/drc_fail"):
        doc, _ = bd.load_document(os.path.join(ROOT, "samples", rel + ".kicad_pcb"))
        assert doc["aux_origin"] == [0, 0]


def test_set_aux_origin_roundtrip_and_nothing_else_changes():
    d, _, pcb = project()
    before, doc = _read(pcb), bd.load_document(pcb)[0]
    out = vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [12.5, -3]}])
    assert isinstance(out[0]["seq"], int)
    text = _read(pcb)
    assert _entry_lines(text) == ["\t\t(aux_axis_origin 12.5 -3)"]
    assert _without_entry(text) == before
    assert "grid_origin" not in text
    doc2, _ = bd.load_document(pcb)
    assert doc2["aux_origin"] == [12.5, -3]
    assert _geometry(doc2) == _geometry(doc)


def test_set_aux_origin_replaces_and_zero_or_null_clears():
    d, _, pcb = project()
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [1, 2]}])
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [3, 4]}])
    assert _entry_lines(_read(pcb)) == ["\t\t(aux_axis_origin 3 4)"]
    for clear in (None, [0, 0]):
        vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [5, 6]}])
        vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": clear}])
        assert "aux_axis_origin" not in _read(pcb)
        assert bd.load_document(pcb)[0]["aux_origin"] == [0, 0]


def test_set_aux_origin_without_setup_section_and_undo():
    d, pcb = _no_setup_board()
    before = _read(pcb)
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [7, 8]}])
    assert bd.load_document(pcb)[0]["aux_origin"] == [7, 8]
    assert "(setup" in _read(pcb)
    out = vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert out[0]["undone"]["op"] == "set-aux-origin"
    assert _read(pcb) == before
    vc.apply("pcb", pcb, d, [{"op": "redo"}])
    assert bd.load_document(pcb)[0]["aux_origin"] == [7, 8]


def test_aux_origin_undo_redo_with_existing_entry():
    d, _, pcb = project()
    original = _read(pcb)
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [1, 2]}])
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert _read(pcb) == original
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [1, 2]}])
    withentry = _read(pcb)
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [9, 9]}])
    out = vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert out[0]["undone"]["op"] == "set-aux-origin" and _read(pcb) == withentry
    vc.apply("pcb", pcb, d, [{"op": "redo"}])
    assert bd.load_document(pcb)[0]["aux_origin"] == [9, 9]
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": None}])
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert _entry_lines(_read(pcb)) == ["\t\t(aux_axis_origin 9 9)"]


def test_aux_origin_leaves_grid_origin_alone():
    d, _, pcb = project()
    text = _read(pcb).replace("\t\t(pcbplotparams", "\t\t(grid_origin 5 6)\n\t\t(pcbplotparams", 1)
    assert "grid_origin" in text
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(text)
    assert bd.load_document(pcb)[0]["aux_origin"] == [0, 0]
    vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [1, 2]}])
    assert _without_entry(_read(pcb)) == text


@pytest.mark.parametrize("at", [
    "missing", {"x": 1}, [1], [1, 2, 3], "ab", ["1", 2], [True, 2],
    [float("nan"), 0], [0, float("inf")], [10001, 0], [0, -10001],
])
def test_set_aux_origin_rejects_malformed(at):
    d, _, pcb = project()
    before = _read(pcb)
    cmd = {"op": "set-aux-origin"} if at == "missing" else {"op": "set-aux-origin", "at": at}
    with pytest.raises(vc.CommandError):
        vc.apply("pcb", pcb, d, [cmd])
    assert _read(pcb) == before


def test_set_aux_origin_batch_is_all_or_nothing():
    d, _, pcb = project()
    before = _read(pcb)
    with pytest.raises(vc.CommandError):
        vc.apply("pcb", pcb, d, [{"op": "set-aux-origin", "at": [1, 2]}, {"op": "nope"}])
    assert _read(pcb) == before

"""What the first full board runs of the agent were missing: one call for many
steps, editing an imported part, moving and hiding the texts on the board,
LCSC numbers in the BOM, receptacles facing the board edge, a ground plane
that says what it leaves open, and the datasheet pages of a part."""
import csv
import json
import os
import shutil

import pytest

import agent_board
import agent_core
import part_edit
import part_extract
import pcb_model

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "..", "samples", "rc_led")
HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")

SYMBOL = '''(kicad_symbol_lib (version 20231120) (generator "test")
  (symbol "SENS" (in_bom yes) (on_board yes)
    (property "Reference" "U" (at 0 6 0) (effects (font (size 1.27 1.27))))
    (property "Value" "SENS" (at 0 -6 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "parts:SENS" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (property "Datasheet" "" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (symbol "SENS_0_1"
      (rectangle (start -5.08 5.08) (end 5.08 -5.08) (stroke (width 0) (type default)) (fill (type background))))
    (symbol "SENS_1_1"
      (pin unspecified line (at -7.62 2.54 0) (length 2.54) (name "VCC" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
      (pin unspecified line (at -7.62 -2.54 0) (length 2.54) (name "GND" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27)))))
      (pin unspecified line (at 7.62 2.54 180) (length 2.54) (name "SDA" (effects (font (size 1.27 1.27)))) (number "3" (effects (font (size 1.27 1.27)))))
      (pin unspecified line (at 7.62 -2.54 180) (length 2.54) (name "EP" (effects (font (size 1.27 1.27)))) (number "4" (effects (font (size 1.27 1.27))))))))
'''
FOOTPRINT = '''(footprint "SENS" (version 20240108) (generator "test") (layer "F.Cu")
  (property "Reference" "REF**" (at 0 -2 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))
  (property "Value" "SENS" (at 0 2 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))
  (pad "1" smd rect (at -1 -0.5) (size 0.6 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd rect (at -1 0.5) (size 0.6 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "3" smd rect (at 1 -0.5) (size 0.6 0.4) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "4" smd rect (at 0 0) (size 0.8 0.8) (layers "F.Cu" "F.Paste" "F.Mask")))
'''


@pytest.fixture
def project(tmp_path, monkeypatch):
    dst = tmp_path / "rc_led"
    shutil.copytree(SAMPLE, dst, ignore=shutil.ignore_patterns(".netloom"))
    monkeypatch.setenv("NETLOOM_ROOTS", str(tmp_path))
    return str(dst)


@pytest.fixture
def with_part(project):
    """The sample project with a library of its own: one part, one footprint."""
    lib = os.path.join(project, "local-parts")
    os.makedirs(os.path.join(lib, "parts.pretty"))
    open(os.path.join(lib, "parts.kicad_sym"), "w").write(SYMBOL)
    open(os.path.join(lib, "parts.pretty", "SENS.kicad_mod"), "w").write(FOOTPRINT)
    for table, head, uri in (("sym-lib-table", "sym_lib_table", "parts.kicad_sym"),
                             ("fp-lib-table", "fp_lib_table", "parts.pretty")):
        open(os.path.join(project, table), "w").write(
            '(%s\n  (version 7)\n  (lib (name "parts")(type "KiCad")'
            '(uri "${KIPRJMOD}/local-parts/%s")(options "")(descr ""))\n)\n' % (head, uri))
    return project


def call(project, name, args, mode="all"):
    return agent_core.execute_tool(project, name, args, apply_mode=mode)


def footprints(project):
    out = call(project, "model.list-items", {"kind": "pcb"})
    return {f["reference"]: f for f in out["items"]["footprints"]}


# ---- texts on the board -------------------------------------------------------- #

def test_the_board_listing_says_where_each_text_sits(project):
    r1 = footprints(project)["R1"]
    assert set(r1["texts"]) == {"Reference", "Value"}
    assert all(len(at) == 2 for at in r1["texts"].values())


def test_move_text_puts_the_reference_at_a_board_position(project):
    before = footprints(project)
    out = call(project, "model.pcb.move-text", {"id": "R1", "field": "Reference", "at": [118.5, 97.25]})
    assert out.get("ok"), out
    after = footprints(project)
    assert after["R1"]["texts"]["Reference"] == [118.5, 97.25]
    assert after["R1"]["texts"]["Value"] == before["R1"]["texts"]["Value"]
    assert after["R1"]["at"] == before["R1"]["at"], "the part itself stays"
    assert after["C1"]["texts"] == before["C1"]["texts"]


def test_move_text_knows_only_reference_and_value(project):
    out = call(project, "model.pcb.move-text", {"id": "R1", "field": "Footprint", "at": [1, 1]})
    assert not out.get("ok") and "field" in out["error"]


def test_hide_texts_hides_and_shows_again(project):
    out = call(project, "model.pcb.hide-texts", {"ids": ["R1", "C1"], "field": "Value", "hidden": True})
    assert out.get("ok"), out
    fps = footprints(project)
    assert fps["R1"]["hidden_texts"] == ["Value"] and fps["C1"]["hidden_texts"] == ["Value"]
    assert "hidden_texts" not in fps["D1"]
    back = call(project, "model.pcb.hide-texts", {"ids": ["R1"], "field": "Value", "hidden": False})
    assert back.get("ok"), back
    fps = footprints(project)
    assert "hidden_texts" not in fps["R1"] and fps["C1"]["hidden_texts"] == ["Value"]
    pcb_model.PcbModel.load(os.path.join(project, "rc_led.kicad_pcb"))      # still a board


# ---- many steps in one call ---------------------------------------------------- #

def test_a_batch_runs_every_step_and_reports_the_ones_that_failed(project):
    out = call(project, "design.batch", {"kind": "sch", "steps": [
        {"op": "set-value", "id": "R1", "value": "4k7"},
        {"op": "no-such-op"},
        {"op": "set-value", "id": "R99", "value": "1"},
        {"op": "set-field", "id": "C1", "name": "LCSC", "value": "C49678"}]})
    assert out["steps"] == 4 and out["done"] == 2 and out["failed"] == 2
    assert "2 step(s) failed" in out["note"]
    rows = {r["step"]: r for r in out["results"]}
    assert rows[1]["ok"] and rows[4]["ok"] and not rows[2]["ok"] and not rows[3]["ok"]
    assert "R99" in rows[3]["error"]
    symbols = {s["reference"]: s for s in call(project, "model.list-items", {"kind": "sch"})["items"]["symbols"]}
    assert symbols["R1"]["value"] == "4k7", "a failed step does not stop the others"


def test_a_batch_takes_a_pin_where_a_single_tool_takes_a_position(project):
    out = call(project, "design.batch", {"kind": "sch", "steps": [
        {"op": "add-label", "text": "PROBE", "pin": "R1.1"},
        {"op": "add-label", "text": "NOPE", "pin": "R99.1"}]})
    rows = {r["step"]: r for r in out["results"]}
    assert rows[1]["ok"], rows
    assert not rows[2]["ok"] and "R99" in rows[2]["error"]
    at = agent_core._pin_at(project, "rc_led.kicad_sch", "R1.1")
    labels = [l for l in call(project, "model.list-items", {"kind": "sch"})["items"]["labels"]
              if l.get("text") == "PROBE"]
    assert len(labels) == 1 and [round(v, 2) for v in labels[0]["at"][:2]] == [round(v, 2) for v in at[:2]]


def test_a_batch_has_a_step_limit_and_needs_steps(project):
    many = [{"op": "set-value", "id": "R1", "value": str(i)} for i in range(agent_core.BATCH_MAX + 1)]
    out = call(project, "design.batch", {"kind": "sch", "steps": many})
    assert not out.get("ok") and str(agent_core.BATCH_MAX) in out["error"]
    assert not call(project, "design.batch", {"kind": "sch", "steps": []}).get("ok")
    assert not call(project, "design.batch", {"kind": "nope", "steps": [{"op": "x"}]}).get("ok")


def test_a_batch_in_review_mode_stages_like_the_single_tools(project):
    out = call(project, "design.batch", {"kind": "sch", "steps": [
        {"op": "set-value", "id": "R1", "value": "9k9"}]}, mode="review")
    symbols = {s["reference"]: s for s in call(project, "model.list-items", {"kind": "sch"})["items"]["symbols"]}
    assert symbols["R1"]["value"] != "9k9", out


def test_a_long_batch_lists_only_what_failed(project):
    steps = [{"op": "set-value", "id": "R1", "value": str(i)} for i in range(14)] + [{"op": "bad"}]
    out = call(project, "design.batch", {"kind": "sch", "steps": steps})
    assert out["done"] == 14 and out["failed"] == 1
    assert [r["step"] for r in out["results"]] == [15]


def test_a_batch_says_where_the_pins_of_a_placed_part_are(with_part):
    steps = [{"op": "place-symbol", "lib_id": "parts:SENS", "at": [150, 100], "reference": "U7"}]
    out = call(with_part, "design.batch", {"kind": "sch", "steps": steps})
    row = out["results"][0]
    assert row["ok"] and row["reference"] == "U7", out
    assert set(row["pins"]) == {"1", "2", "3", "4"} and len(row["pins"]["1"]) == 2
    # a long batch keeps that row although it lists no other step that worked
    more = [{"op": "set-value", "id": "R1", "value": str(i)} for i in range(13)]
    out = call(with_part, "design.batch", {"kind": "sch", "steps": more + [
        {"op": "place-symbol", "lib_id": "parts:SENS", "at": [180, 100], "reference": "U8"}]})
    assert [r["op"] for r in out["results"]] == ["place-symbol"] and out["results"][0]["pins"]


# ---- the board listing ----------------------------------------------------------- #

ZONED = os.path.join(HERE, "..", "samples", "rc_led_zone")


def test_the_board_listing_names_fills_without_their_points(tmp_path, monkeypatch):
    dst = str(tmp_path / "zoned")
    shutil.copytree(ZONED, dst, ignore=shutil.ignore_patterns(".netloom"))
    monkeypatch.setenv("NETLOOM_ROOTS", str(tmp_path))
    raw = pcb_model.PcbModel.load(os.path.join(dst, [n for n in os.listdir(dst)
                                                     if n.endswith(".kicad_pcb")][0])).items()
    assert any(f["pts"] for z in raw["zones"] for f in z["fills"]), "the sample has a filled zone"
    zones = call(dst, "model.list-items", {"kind": "pcb"})["items"]["zones"]
    fills = [f for z in zones for f in z["fills"]]
    assert fills and all(set(f) == {"layer", "points"} and f["points"] > 2 for f in fills)
    assert all(z["outline"] for z in zones), "the outline, which can be edited, stays"


def test_the_listing_narrows_to_kinds_and_to_one_net(project):
    out = call(project, "model.list-items", {"kind": "pcb", "only": ["segments", "vias"], "net": "GND"})
    assert set(out["items"]) == {"segments", "vias"} == set(out["counts"])
    assert out["items"]["segments"] and all(s["net"] == "GND" for s in out["items"]["segments"])
    everything = call(project, "model.list-items", {"kind": "pcb"})
    assert len(everything["items"]["segments"]) > len(out["items"]["segments"])
    sch = call(project, "model.list-items", {"kind": "sch", "only": ["wires"]})
    assert set(sch["items"]) == {"wires"} and sch["nets"]
    assert "segments" in call(project, "model.list-items", {"kind": "pcb", "only": ["nope"]})["error"]
    assert "NOPE" in call(project, "model.list-items", {"kind": "pcb", "net": "NOPE"})["error"]


# ---- an imported part ---------------------------------------------------------- #

def _pin_types(project):
    text = open(os.path.join(project, "local-parts", "parts.kicad_sym")).read()
    import re
    return dict((num, typ) for typ, num in re.findall(
        r'\(pin (\w+) line.*?\(number "(\w+)"', text, re.S))


def test_pin_types_are_the_ones_kicad_knows():
    assert agent_core.PIN_TYPES == part_edit.PIN_TYPES


def test_edit_part_sets_pin_types_by_number_or_name(with_part):
    out = call(with_part, "parts.edit-part", {
        "lib_id": "parts:SENS", "pin_types": {"1": "power_in", "GND": "power_in", "SDA": "bidirectional"}})
    assert out.get("ok"), out
    assert _pin_types(with_part) == {"1": "power_in", "2": "power_in", "3": "bidirectional",
                                     "4": "unspecified"}


def test_edit_part_removes_a_pin_and_its_pad(with_part):
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "remove_pins": ["EP"],
                                              "footprint": "parts:SENS"})
    assert out.get("ok"), out
    assert set(_pin_types(with_part)) == {"1", "2", "3"}
    mod = open(os.path.join(with_part, "local-parts", "parts.pretty", "SENS.kicad_mod")).read()
    assert '(pad "4"' not in mod and '(pad "3"' in mod


def test_edit_part_names_the_pins_when_one_is_unknown(with_part):
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"NOPE": "input"}})
    assert not out.get("ok") and "VCC" in out["error"]
    assert _pin_types(with_part)["1"] == "unspecified", "nothing is written"


def test_edit_part_refuses_a_type_kicad_does_not_know(with_part):
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"1": "power"}})
    assert not out.get("ok") and "power_in" in out["error"]


def test_edit_part_leaves_the_stock_libraries_alone(with_part):
    out = call(with_part, "parts.edit-part", {"lib_id": "Device:R", "pin_types": {"1": "input"}})
    assert not out.get("ok") and "project" in out["error"]


# ---- LCSC numbers in the BOM ---------------------------------------------------- #

def test_the_bom_takes_the_lcsc_number_a_part_carries_itself(project, tmp_path):
    for ref, name, value in (("R1", "LCSC", "C17414"), ("C1", "LCSC Part", "c49678")):
        assert call(project, "model.sch.set-field", {"id": ref, "name": name, "value": value}).get("ok")
    out = str(tmp_path / "bom.csv")
    rows = [{"Refs": "R1", "Value": "1k", "LCSC": ""}, {"Refs": "C1", "Value": "100n"},
            {"Refs": "D1, J1", "Value": "x", "LCSC": ""}, {"Refs": "R2", "Value": "y", "LCSC": "C1234"}]
    columns, missing = agent_core._bom_part_numbers(
        project, "rc_led.kicad_sch", out, ["Refs", "Value", "LCSC"], rows)
    assert columns == ["Refs", "Value", "LCSC"] and missing == ["D1", "J1"]
    read = {r["Refs"]: r["LCSC"] for r in csv.DictReader(open(out, encoding="utf-8"))}
    assert read == {"R1": "C17414", "C1": "C49678", "D1, J1": "", "R2": "C1234"}


def test_the_number_on_the_part_beats_the_one_the_library_guessed(project, tmp_path):
    assert call(project, "model.sch.set-field", {"id": "R1", "name": "LCSC", "value": "C17414"}).get("ok")
    out = str(tmp_path / "bom.csv")
    rows = [{"Refs": "R1", "LCSC": "C999999"}, {"Refs": "C1", "LCSC": "C1234"}]
    agent_core._bom_part_numbers(project, "rc_led.kicad_sch", out, ["Refs", "LCSC"], rows)
    assert [r["LCSC"] for r in rows] == ["C17414", "C1234"]


def _index(tmp_path, entries):
    import json
    path = str(tmp_path / "parts-index.json")
    json.dump(entries, open(path, "w"))
    return path


def test_the_library_join_goes_by_each_parts_own_symbol_and_footprint(tmp_path):
    import kicad_bom
    # as older imports wrote it: every part lists all names of the shared library
    both = {"footprints": ["SW", "MODULE"], "symbols": ["SWITCH", "ESP"]}
    index = _index(tmp_path, {
        "C111": dict(both, lcsc="C111", footprint="parts:MODULE", symbol="ESP"),
        "C222": dict(both, lcsc="C222", footprint="parts:SW", symbol="SWITCH")})
    rows = [["Reference", "Value", "Footprint"], ["U2", "ESP", "parts:MODULE"],
            ["SW1", "RESET", "parts:SW"], ["R1", "10k", "Resistor_SMD:R_0603"]]
    out = kicad_bom.join_lcsc(rows, index)
    assert out[0][-1] == "LCSC" and [r[-1] for r in out[1:]] == ["C111", "C222", ""]


def test_a_name_two_parts_share_decides_nothing(tmp_path):
    import kicad_bom
    index = _index(tmp_path, {"C111": {"lcsc": "C111", "footprints": ["SHARED"], "symbols": []},
                              "C222": {"lcsc": "C222", "footprints": ["SHARED", "OWN"], "symbols": []}})
    rows = [["Reference", "Footprint"], ["U1", "parts:SHARED"], ["U2", "parts:OWN"]]
    assert [r[-1] for r in kicad_bom.join_lcsc(rows, index)[1:]] == ["", "C222"]


def test_an_lcsc_field_asked_for_is_filled_not_doubled(tmp_path):
    import kicad_bom
    index = _index(tmp_path, {"C111": {"lcsc": "C111", "footprint": "parts:MODULE", "symbol": "ESP"}})
    rows = [["Reference", "Footprint", "LCSC"], ["U2", "parts:MODULE", ""], ["U3", "parts:MODULE", "C5"]]
    out = kicad_bom.join_lcsc(rows, index)
    assert out[0] == ["Reference", "Footprint", "LCSC"]
    assert [r[2] for r in out[1:]] == ["C111", "C5"]


def test_the_bom_gets_an_lcsc_column_when_it_has_none(project, tmp_path):
    out = str(tmp_path / "bom.csv")
    columns, missing = agent_core._bom_part_numbers(
        project, "rc_led.kicad_sch", out, ["Refs", "Value"], [{"Refs": "R1", "Value": "1k"}])
    assert columns == ["Refs", "Value", "LCSC"] and missing == ["R1"]


# ---- receptacles on the board edge ---------------------------------------------- #

def _pads(*points):
    return [{"pad": name, "at": [x, y]} for name, x, y in points]


def test_a_receptacle_opens_where_its_body_reaches_past_the_contacts():
    part = {"lib": "Connector_USB:USB_C_Receptacle", "court": [0.0, 0.0, 9.0, 8.0], "extent": [0, 0, 9, 8]}
    pads = _pads(("A1", 3.0, 7.0), ("B1", 6.0, 7.0), ("SH", 0.5, 2.0), ("SH", 8.5, 2.0))
    side = agent_board._mating_side(part, pads)
    assert side[0] == 0.0 and side[1] < 0          # towards smaller y: away from the contacts


def test_parts_without_an_opening_side_keep_the_old_rule():
    pads = _pads(("1", 0.0, -1.27), ("2", 0.0, 1.27))
    header = {"lib": "Connector_PinHeader_2.54mm:PinHeader_1x02", "court": [-1.8, -3.1, 1.8, 3.1],
              "extent": [-1.8, -3.1, 1.8, 3.1]}
    assert agent_board._mating_side(header, pads) is None          # symmetric
    assert agent_board._mating_side(dict(header, court=None), pads) is None   # no courtyard to go by
    resistor = {"lib": "Resistor_SMD:R_0805", "court": [0, 0, 9, 8], "extent": [0, 0, 9, 8]}
    assert agent_board._mating_side(resistor, _pads(("1", 3, 7), ("2", 6, 7))) is None
    edge = {"lib": "Connector_PCBEdge:BUS_PCIexpress", "court": [0, 0, 9, 8], "extent": [0, 0, 9, 8]}
    assert agent_board._mating_side(edge, _pads(("1", 3, 7), ("2", 6, 7))) is None


# ---- ground plane --------------------------------------------------------------- #

def _zone_text(project, **kwargs):
    path = os.path.join(project, "rc_led.kicad_pcb")
    model = pcb_model.PcbModel.load(path)
    model.add_zone([[100, 100], [120, 100], [120, 120], [100, 120]], net="GND",
                   layers=("F.Cu", "B.Cu"), **kwargs)
    text = open(path, encoding="utf-8").read()
    return text[text.index("(zone"):]


def test_a_zone_joins_pads_with_spokes_unless_told_solid(project):
    zone = " ".join(_zone_text(project).split())
    assert "(connect_pads (clearance 0.5)" in zone and "(thermal_gap 0.5)" in zone


def test_a_solid_zone_and_its_clearance(project):
    zone = " ".join(_zone_text(project, solid_pads=True, clearance=0.3).split())
    assert "(connect_pads yes (clearance 0.3)" in zone
    assert "(thermal_gap 0.3)" in zone


def test_open_connections_are_counted_for_the_plane_net_only():
    report = {"unconnected_items": [
        {"items": [{"description": "Pad 2 [GND] of R1"}, {"description": "Pad 2 [GND] of C1"}]},
        {"items": [{"description": "Pad 1 [VIN] of R1"}, {"description": "Pad 1 [VIN] of J1"}]}],
        "violations": [{"type": "starved_thermal", "items": [{"description": "Zone [GND] on F.Cu"}]},
                       {"type": "starved_thermal", "items": [{"description": "Zone [+3V3] on F.Cu"}]},
                       {"type": "clearance"}]}
    assert agent_board._open_on(report, "GND") == (1, 1)
    assert agent_board._open_on({}, "GND") == (0, 0)


def test_a_pad_the_fill_left_open_gets_a_via_beside_it(project):
    path = os.path.join(project, "rc_led.kicad_pcb")
    model = agent_board._model(path, project)
    items = model.items()
    pad = next(p for p in items["pads"] if p.get("net") == "GND" and len(p["layers"]) == 1)
    report = {"unconnected_items": [{"items": [
        {"description": "Pad [GND]", "pos": {"x": pad["at"][0], "y": pad["at"][1]}}]}]}
    tracks, vias = agent_board._stitch_plan(project, path, model, "GND", report, [])
    assert len(vias) == 1 and len(tracks) == 1
    via, track = vias[0], tracks[0]
    assert via["net"] == "GND" and via["layers"] == ["F.Cu", "B.Cu"]
    assert track["start"] == list(pad["at"]) and track["end"] == via["at"]
    assert track["layer"] == pad["layers"][0]
    code = next(n["code"] for n in items["nets"] if n["name"] == "GND")
    obstacles = pcb_model.obstacles_from(items)
    assert not pcb_model.via_collisions(via["at"], via["size"], code, obstacles, 0.2)
    # a second round keeps away from the via of the first
    again, more = agent_board._stitch_plan(project, path, model, "GND", report, [via["at"]])
    assert more and more[0]["at"] != via["at"]
    seq = agent_board._add_copper(model, tracks, vias, "stitch-ground")
    after = agent_board._model(path, project).items()
    assert seq and len(after["vias"]) == len(items["vias"]) + 1


def test_no_report_no_vias(project):
    path = os.path.join(project, "rc_led.kicad_pcb")
    model = agent_board._model(path, project)
    assert agent_board._stitch_plan(project, path, model, "GND", {}, []) == ([], [])
    assert agent_board._stitch_plan(project, path, model, "NOPE", {}, []) == ([], [])


def test_the_ground_plane_checks_its_options(project):
    for args in ({"pads": "round"}, {"clearance": 5}, {"clearance": True}, {"layers": ["F.SilkS"]}):
        out = call(project, "design.ground-plane", args)
        assert not out.get("ok"), args


@needs_cli
def test_the_ground_plane_reports_vias_and_what_stays_open(project):
    out = call(project, "design.ground-plane", {})
    assert out.get("ok") and out["filled"], out
    assert out["pads"] in ("thermal", "solid")
    assert isinstance(out["stitch_vias"], int) and out["open_connections"] == 0
    assert "starved_thermal" not in (out.get("drc") or {}).get("types", [])
    again = call(project, "design.ground-plane", {})     # its own pour: filled again
    assert again.get("ok") and again["refilled"] is True and again["open_connections"] == 0
    zones = call(project, "model.list-items", {"kind": "pcb", "only": ["zones"]})["items"]["zones"]
    assert len(zones) == 1
    other = call(project, "design.ground-plane", {"net": "+3V3"})
    assert not other.get("ok") and "other zone(s)" in other["error"]
    # a hand-drawn patch of the net is not the tool's pour: no silent "already there"
    path = os.path.join(project, "rc_led.kicad_pcb")
    text = open(path).read()
    assert text.count('(name "GND")') == 1
    open(path, "w").write(text.replace('(name "GND")', '(name "patch")'))
    patch = call(project, "design.ground-plane", {})
    assert not patch.get("ok") and "hand-drawn" in patch["error"]


# ---- the pages of a datasheet ---------------------------------------------------- #

def test_the_page_picker_knows_terminal_tables_and_drawings_in_mm():
    pages = ["intro text"] * 12 + [
        "Terminal Description PIN No. Terminal Name Function 1 VCC 2 ADDR 3 GND",
        "Package Outlines WSOF6I ( Unit : mm ) Lot No.",
        "nothing", "cautions on dimensions",
        "Ordering part number WSOF6I 1.6 ± 0.1 3.0 ±0.1 0.27 ±0.05 (Unit : mm)"]
    picked = part_extract.pick_pages(pages, "WSOF6I")
    assert {13, 14, 17} <= set(picked)
    assert len(picked) <= part_extract.MAX_PAGES


def test_a_package_name_in_the_hint_finds_its_page():
    pages = ["pin configuration pin 1 pin 2", "about the device", "SOT-563 see the last sheet"]
    assert 3 not in part_extract.pick_pages(pages)
    assert 3 in part_extract.pick_pages(pages, "SOT-563, no pad")
    assert part_extract._hint_words("small one, 6 pins") == ()


# ---- what the review of this change found ---------------------------------------- #

def _lib(project):
    return open(os.path.join(project, "local-parts", "parts.kicad_sym")).read()


def test_edit_part_checks_the_footprint_before_it_writes_anything(with_part):
    before = _lib(with_part)
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "remove_pins": ["EP"],
                                              "footprint": "Resistor_SMD:R_0603_1608Metric"})
    assert not out.get("ok") and "footprint" in out["error"]
    assert _lib(with_part) == before, "no half-done change"
    missing = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "remove_pins": ["EP"],
                                                  "footprint": "parts:NOPE"})
    assert not missing.get("ok") and _lib(with_part) == before
    # and the same request without the bad footprint still works afterwards
    assert call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "remove_pins": ["EP"]}).get("ok")


def test_edit_part_waits_as_one_card_in_review_mode(with_part):
    import netloom as ev
    before = _lib(with_part)
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"1": "power_in"}},
               mode="review")
    assert out.get("ok") and out["applied"] is False and out["pending"], out
    assert out["would_change"]["pin_types_set"] == ["1"]
    assert _lib(with_part) == before, "nothing is written before Apply"
    assert not [n for n in os.listdir(with_part) if n.startswith(agent_core.SANDBOX_PREFIX)]
    # a bad argument comes back at once, with no card
    bad = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "remove_pins": ["ZZ"]},
               mode="review")
    assert not bad.get("ok") and "ZZ" in bad["error"]
    # Apply replays the call
    assert ev.ghost_resolve(with_part, out["pending"], "apply")
    assert _lib(with_part) != before and "power_in" in _lib(with_part)
    # and a part that already is like that stages nothing
    again = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"1": "power_in"}},
                 mode="review")
    assert again.get("applied") is False and "pending" not in again


def test_a_batch_is_no_way_around_a_stages_tools(project):
    stage = ["design.batch", "model.sch.set-value", "model.list-items"]
    ok = agent_core.execute_tool(project, "design.batch", {"kind": "sch", "steps": [
        {"op": "set-value", "id": "R1", "value": "1k5"}]}, apply_mode="all", allowed=stage)
    assert ok.get("ok") and ok["done"] == 1, ok
    for args in ({"kind": "pcb", "steps": [{"op": "hide-texts", "ids": ["R1"], "field": "Value", "hidden": True}]},
                 {"kind": "sch", "steps": [{"op": "set-value", "id": "R1", "value": "2k"},
                                           {"op": "delete-part", "ref": "R1"}]}):
        out = agent_core.execute_tool(project, "design.batch", args, apply_mode="all", allowed=stage)
        assert not out.get("ok") and "not available in this stage" in out["error"], out
    symbols = {s["reference"]: s for s in call(project, "model.list-items", {"kind": "sch"})["items"]["symbols"]}
    assert symbols["R1"]["value"] == "1k5", "a refused batch runs none of its steps"


def test_a_pin_of_a_part_that_is_only_staged_gets_a_hint_in_review_mode(with_part):
    out = call(with_part, "design.batch", {"kind": "sch", "steps": [
        {"op": "place-symbol", "lib_id": "parts:SENS", "at": [150, 100], "reference": "U7"},
        {"op": "add-label", "text": "X", "pin": "U7.1"}]}, mode="review")
    rows = {r["step"]: r for r in out["results"]}
    assert not rows[2]["ok"] and "review mode" in rows[2]["error"] and "`at`" in rows[2]["error"]


def test_a_step_that_blows_up_does_not_end_the_batch(project, monkeypatch):
    real = agent_core._dispatch

    def dispatch(project_dir, name, args, *rest):
        if args.get("value") == "boom":
            raise RuntimeError("unexpected")
        return real(project_dir, name, args, *rest)
    monkeypatch.setattr(agent_core, "_dispatch", dispatch)
    out = agent_core._batch(project, {"kind": "sch", "steps": [
        {"op": "set-value", "id": "R1", "value": "boom"},
        {"op": "set-value", "id": "C1", "value": "47n"}]}, "all", None)
    assert out["done"] == 1 and out["failed"] == 1 and "unexpected" in out["results"][0]["error"]


def test_hide_texts_by_reference_counts_for_the_scope(project):
    import agent_scope
    request = {"kind": "pcb", "op": "hide-texts", "file": "rc_led.kicad_pcb",
               "args": {"ids": ["R1", "C1"], "field": "Value", "hidden": True}}
    assert agent_scope.touched(project, request) == {"R1", "C1"}
    assert agent_scope.violation(project, request, {"R1"}) and \
        "C1" in agent_scope.violation(project, request, {"R1"})
    assert agent_scope.violation(project, request, {"R1", "C1"}) is None


def test_a_plane_on_one_other_layer_is_stitched_too(project):
    path = os.path.join(project, "rc_led.kicad_pcb")
    model = agent_board._model(path, project)
    pad = next(p for p in model.items()["pads"] if p.get("net") == "GND" and p["layers"] == ["F.Cu"])
    report = {"unconnected_items": [{"items": [{"pos": {"x": pad["at"][0], "y": pad["at"][1]}}]}]}
    assert len(agent_board._stitch_plan(project, path, model, "GND", report, [], ["B.Cu"])[1]) == 1
    # a plane only on the pad's own layer: a via changes nothing for it
    assert agent_board._stitch_plan(project, path, model, "GND", report, [], ["F.Cu"]) == ([], [])


def test_the_bom_reads_the_numbers_on_the_sheets_of_its_own_design(project, tmp_path):
    root = os.path.join(project, "rc_led.kicad_sch")
    os.makedirs(os.path.join(project, "sub"))
    shutil.copy(root, os.path.join(project, "sub", "power.kicad_sch"))
    shutil.copy(root, os.path.join(project, "other_board.kicad_sch"))     # a second design
    assert call(project, "model.sch.set-field", {"file": "sub/power.kicad_sch", "id": "R1",
                                                 "name": "LCSC", "value": "C17414"}).get("ok")
    assert call(project, "model.sch.set-field", {"file": "other_board.kicad_sch", "id": "C1",
                                                 "name": "LCSC", "value": "C99999"}).get("ok")
    text = open(root).read().rstrip()
    assert text.endswith(")")
    open(root, "w").write(text[:-1] + '(sheet (at 200 20) (size 20 10) '
                          '(uuid "11111111-2222-3333-4444-555555555555") '
                          '(property "Sheetname" "power" (at 200 19 0)) '
                          '(property "Sheetfile" "sub/power.kicad_sch" (at 200 31 0)))\n)\n')
    rows = [{"Refs": "R1"}, {"Refs": "C1"}]
    _columns, missing = agent_core._bom_part_numbers(
        project, "rc_led.kicad_sch", str(tmp_path / "bom.csv"), ["Refs"], rows)
    assert rows[0]["LCSC"] == "C17414", "a child sheet's part keeps its number"
    assert missing == ["C1"], "another design in the folder lends no number"


def test_two_parts_that_call_one_footprint_their_own_share_no_number(tmp_path):
    import kicad_bom
    index = tmp_path / "index.json"
    index.write_text(json.dumps({
        "A": {"lcsc": "C1", "footprint": "parts:SOT-23", "symbol": "A"},
        "B": {"lcsc": "C2", "footprint": "parts:SOT-23", "symbol": "B"}}))
    rows = kicad_bom.join_lcsc([["Reference", "Value", "Footprint"],
                                ["U1", "A", "parts:SOT-23"], ["U2", "B", "parts:SOT-23"],
                                ["U3", "X", "parts:SOT-23"]], str(index))
    assert [r[-1] for r in rows[1:]] == ["C1", "C2", ""]


def test_a_lowercase_datasheet_field_is_emptied_not_removed(project):
    sch = os.path.join(project, "rc_led.kicad_sch")
    text = open(sch).read()
    assert '(property "Datasheet"' in text
    open(sch, "w").write(text.replace('(property "Datasheet"', '(property "datasheet"'))
    assert call(project, "model.sch.set-field", {"id": "R1", "name": "Datasheet", "value": ""}).get("ok")
    assert '(property "Datasheet"' not in open(sch).read() and '(property "datasheet"' in open(sch).read()


def test_a_stitch_via_stays_out_of_a_keepout(project):
    path = os.path.join(project, "rc_led.kicad_pcb")
    model = agent_board._model(path, project)
    pad = next(p for p in model.items()["pads"] if p.get("net") == "GND" and p["layers"] == ["F.Cu"])
    x, y = pad["at"]
    report = {"unconnected_items": [{"items": [{"pos": {"x": x, "y": y}}]}]}
    free = agent_board._stitch_plan(project, path, model, "GND", report, [], ["B.Cu"])[1]
    assert len(free) == 1
    assert call(project, "design.keepout", {"rect": [x - 6, y - 6, x + 6, y + 6]}).get("ok")
    model = agent_board._model(path, project)
    assert agent_board._stitch_plan(project, path, model, "GND", report, [], ["B.Cu"]) == ([], [])


# ---- the four points the second agent run left open -------------------------------- #

def test_a_query_the_catalogue_has_nothing_for_is_searched_word_by_word(monkeypatch):
    import view_parts
    rows = {"led": [{"lcsc": "C1", "mpn": "KT-0603G", "desc": "LED green", "package": "0603",
                     "stock": 50, "library_type": "base"},
                    {"lcsc": "C2", "mpn": "KT-0805R", "desc": "LED red", "package": "0805",
                     "stock": 900, "library_type": "base"}],
            "0603": [{"lcsc": "C3", "mpn": "0603WAF1002T5E", "desc": "resistor 10k",
                      "package": "0603", "stock": 10 ** 6, "library_type": "base"}]}
    asked = []

    def jlc(q, limit=30, basic=False):
        asked.append((q, basic))
        return {"total": 0, "results": [dict(r) for r in rows.get(q.lower(), [])]}
    monkeypatch.setattr(view_parts, "search_jlcpcb", jlc)
    out = agent_core._search_parts("/nowhere", {"query": "LED 0603 green", "source": "jlcpcb",
                                                "basic_only": True})
    assert [r["lcsc"] for r in out["results"]] == ["C1"], out      # all three words; one word is no match
    assert "3 of its words" in out["note"]
    assert asked[0] == ("LED 0603 green", True), "basic parts are asked of the catalogue itself"
    none = agent_core._search_parts("/nowhere", {"query": "nothing here", "source": "jlcpcb"})
    assert none["results"] == [] and "one thing per call" in none["note"]


def test_keepout_adds_a_rule_area_and_the_pour_still_runs(project):
    out = call(project, "design.keepout", {"rect": [120, 101, 128, 106], "name": "antenna"})
    assert out.get("ok") and out["forbids"] == ["tracks", "vias", "copperpour"], out
    zones = call(project, "model.list-items", {"kind": "pcb", "only": ["zones"]})["items"]["zones"]
    assert len(zones) == 1 and zones[0]["keepout"] and zones[0]["layers"] == ["F.Cu", "B.Cu"]
    for bad in ({}, {"rect": [1, 2, 3]}, {"rect": [1, 1, 5, 5], "forbid": ["silk"]},
                {"rect": [1, 1, 5, 5], "layers": ["In9.Cu"]}):
        assert not call(project, "design.keepout", bad).get("ok")
    # a track end that already lies inside is named
    hit = call(project, "design.keepout", {"rect": [104, 105, 106, 107]})
    assert hit.get("ok") and hit["inside"] and "already lie inside" in hit["note"]
    # review mode: one card, nothing written
    staged = call(project, "design.keepout", {"rect": [121, 110, 127, 116]}, mode="review")
    assert staged.get("pending") and staged["applied"] is False


def test_a_keepout_is_no_reason_to_refuse_the_ground_plane(project, monkeypatch):
    assert call(project, "design.keepout", {"rect": [120, 101, 128, 106]}).get("ok")
    import view_api_v1
    monkeypatch.setattr(view_api_v1, "refill_board", lambda *a, **k: {"ok": True, "report": {}})
    out = call(project, "design.ground-plane", {"stitch": False})
    assert "already has" not in str(out.get("error")), out


def test_a_necked_track_keeps_its_width_between_fine_pitch_pads(project, monkeypatch):
    path = os.path.join(project, "rc_led.kicad_pcb")
    model = agent_board._model(path, project)
    items = model.items()
    rules = agent_board.board_rules.rules_for(project)
    pad = next(p for p in items["pads"] if p.get("net") == "LED_A")
    x, y = pad["at"]
    other = dict(pad, net="GND", at=[x + 0.5, y], size=[0.3, 1.0], shape="rect",
                 bbox=[x + 0.35, y - 0.5, x + 0.65, y + 0.5])
    seg = {"start": [x, y - 2], "end": [x, y + 2], "layer": "F.Cu", "width": 0.15}
    assert not agent_board._wide_fits(seg, 0.4, "LED_A", [other], rules)
    far = dict(other, at=[x + 5, y], bbox=[x + 4.85, y - 0.5, x + 5.15, y + 0.5])
    assert agent_board._wide_fits(seg, 0.4, "LED_A", [far], rules)
    assert agent_board._wide_fits(seg, 0.4, "GND", [other], rules), "its own net is no obstacle"


# ---- what the third full run reported ---------------------------------------------- #

def test_a_widened_track_also_keeps_clear_of_vias_and_other_tracks(project):
    rules = agent_board.board_rules.rules_for(project)
    seg = {"start": [10, 10], "end": [14, 10], "layer": "F.Cu", "width": 0.15}
    via = {"at": [12, 10.55], "size": 0.6, "net": "B", "layers": ["F.Cu", "B.Cu"]}
    assert not agent_board._wide_fits(seg, 0.4, "A", [], rules, [via])
    assert agent_board._wide_fits(seg, 0.4, "A", [], rules, [dict(via, at=[12, 12])])
    assert agent_board._wide_fits(seg, 0.4, "A", [], rules, [dict(via, net="A")])
    other = {"start": [9, 10.42], "end": [15, 10.42], "layer": "F.Cu", "width": 0.2, "net": "B"}
    assert not agent_board._wide_fits(seg, 0.4, "A", [], rules, [], [other])
    assert agent_board._wide_fits(seg, 0.4, "A", [], rules, [], [dict(other, layer="B.Cu")])
    assert agent_board._wide_fits(seg, 0.15, "A", [], rules, [], [other])


def test_autoplace_puts_nothing_into_a_keepout(project):
    assert call(project, "design.clear-routing", {}).get("ok")
    # most of the board is a keep-out: only the right third stays free
    assert call(project, "design.keepout", {"rect": [100, 100, 120, 118]}).get("ok")
    refs = sorted(footprints(project))
    out = call(project, "design.autoplace", {"only": refs, "connectors": False, "decoupling": False})
    assert out.get("ok"), out
    for row in out.get("placed") or []:
        assert row["at"][0] > 120, row
    # a keep-out for the pour alone blocks no part
    items = {"copper": ["F.Cu", "B.Cu"], "zones": [
        {"uuid": "u", "keepout": True, "layers": ["F.Cu"], "outline": [[0, 0], [5, 0], [5, 5]],
         "flags": {"copperpour": True}}]}
    assert agent_board._no_go(items) == []
    items["zones"][0]["flags"] = {"tracks": True}
    assert agent_board._no_go(items) == [{"box": [0, 0, 5, 5], "layers": ["F.Cu"]}]


def test_an_imported_type_c_receptacle_has_a_mating_side():
    part = {"lib": "parts:TYPE-C-SMD_TYPE-C-6P_1", "court": [0, 0, 7, 9]}
    pads = [{"pad": n, "at": [0.2, y]} for n, y in (("A5", 4), ("A9", 3), ("B5", 5), ("B9", 6))]
    side = agent_board._mating_side(part, pads)
    assert side and side[0] > 0 and side[1] == 0


def test_the_board_view_reaches_parts_outside_the_outline():
    import view_common, view_pcb
    doc = {"outline_bbox": [100, 100, 145, 130], "bbox": [100, 100, 145, 130], "file": "b",
           "footprints": [{"ref": "U1", "bbox": [107, 171, 125, 191], "pads": []}],
           "tracks": [], "vias": [], "nets": []}
    geo = view_pcb.geometry(doc)
    got = view_common.resolve_region({"kind": "ref", "name": "U1"}, 0, geo)
    assert got.box == (107.0, 171.0, 125.0, 191.0)
    assert view_common.resolve_region({"kind": "sheet"}, 0, geo).box[3] < 140, "the whole board stays the outline"
    with pytest.raises(view_common.ViewError):
        view_common.resolve_region({"kind": "box", "box": [500, 500, 510, 510]}, 0, geo)


def test_a_via_that_joins_one_layer_only_is_left_out():
    via = {"at": [10, 10], "size": 0.6, "net": "A"}
    front = {"start": [8, 10], "end": [10, 10], "layer": "F.Cu", "net": "A"}
    back = {"start": [10, 10], "end": [10, 14], "layer": "B.Cu", "net": "A"}
    assert agent_board._one_sided(via, [front], [], [])
    assert not agent_board._one_sided(via, [front, back], [], [])
    assert agent_board._one_sided(via, [front, dict(back, net="B")], [], [])
    pad = {"net": "A", "bbox": [9.5, 9.5, 10.5, 10.5], "layers": ["B.Cu"]}
    assert not agent_board._one_sided(via, [front], [pad], [])
    pour = {"net": "A", "layers": ["F.Cu", "B.Cu"],
            "outline": [[0, 0], [20, 0], [20, 20], [0, 20]]}
    assert not agent_board._one_sided(via, [], [], [pour])


# ---- the third review ---------------------------------------------------------------- #

def test_hiding_an_old_format_footprint_text_keeps_the_file_readable(project):
    import re
    path = os.path.join(project, "rc_led.kicad_pcb")
    text = open(path).read()
    assert text.count('(property "Value" "1k"') == 1
    open(path, "w").write(text.replace('(property "Value" "1k"', '(fp_text value "1k"'))
    out = call(project, "model.pcb.hide-texts", {"ids": ["R1"], "field": "Value", "hidden": True})
    assert out.get("ok"), out
    got = re.sub(r"\s+", " ", open(path).read())
    node = got[got.index('(fp_text value "1k"'):][:160]
    # (at ...) still follows the string, the bare word comes after (layer ...)
    assert re.match(r'\(fp_text value "1k" \(at [^)]*\) \(layer "[^"]+"\) hide ', node), node
    back = call(project, "model.pcb.hide-texts", {"ids": ["R1"], "field": "Value", "hidden": False})
    assert back.get("ok") and " hide " not in re.sub(r"\s+", " ", open(path).read())[
        got.index('(fp_text value "1k"'):][:160]


def test_a_widened_track_on_an_inner_layer_sees_through_vias_and_wildcard_pads(project):
    rules = agent_board.board_rules.rules_for(project)
    seg = {"start": [10, 10], "end": [14, 10], "layer": "In1.Cu", "width": 0.15}
    via = {"at": [12, 10.55], "size": 0.6, "net": "B", "layers": ["F.Cu", "B.Cu"]}
    assert not agent_board._wide_fits(seg, 0.4, "A", [], rules, [via])
    pad = {"net": "B", "at": [12, 10.6], "size": [0.6, 0.6], "shape": "circle", "rot": 0,
           "layers": ["*.Cu", "*.Mask"], "bbox": [11.7, 10.3, 12.3, 10.9]}
    assert not agent_board._wide_fits(seg, 0.4, "A", [pad], rules)
    assert agent_board._wide_fits(seg, 0.4, "A", [dict(pad, layers=["F.Cu"])], rules)


def test_a_board_batch_is_shown_on_the_board():
    assert agent_core._place_of("design.batch", {"kind": "pcb", "steps": []}, {})["tag"] == "board"
    assert agent_core._place_of("design.batch", {"kind": "sch", "steps": []}, {})["tag"] == "sch"


# ---- the fourth full run --------------------------------------------------------------- #

def test_a_router_track_never_stays_under_the_boards_minimum_width(project, monkeypatch):
    path = os.path.join(project, "rc_led.kicad_pcb")
    model = agent_board._model(path, project)
    items = model.items()
    pad = next(p for p in items["pads"] if p.get("net") == "LED_A")
    x, y = pad["at"]
    thin = {"start": [x, y], "end": [x, y + 0.6], "layer": "F.Cu", "width": 0.1, "net": "LED_A"}

    class Copy:
        def items(self):
            return dict(items, segments=(items.get("segments") or []) + [thin], vias=[])
    monkeypatch.setattr(agent_board, "_load_copy", lambda *a: Copy())
    # the net's width does not fit, the board's minimum does
    monkeypatch.setattr(agent_board, "_wide_fits", lambda seg, width, *a, **k: width <= 0.127)
    necked = []
    tracks, _vias, widened = agent_board.new_copper(project, model, items, "x", necked, [], 0.127)
    assert widened == 0 and necked == ["LED_A"]
    assert [t["width"] for t in tracks] == [0.127]
    # where not even the minimum fits, the router's width stays (DRC names it)
    monkeypatch.setattr(agent_board, "_wide_fits", lambda *a, **k: False)
    tracks, _vias, _w = agent_board.new_copper(project, model, items, "x", [], [], 0.127)
    assert [t["width"] for t in tracks] == [0.1]
    tracks, _vias, _w = agent_board.new_copper(project, model, items, "x", [], [], 0.0)
    assert [t["width"] for t in tracks] == [0.1]


def test_the_board_minimum_width_comes_from_the_project_rules(project):
    path = os.path.join(project, "rc_led.kicad_pcb")
    assert call(project, "design.set-rules", {"rules": {"min_track_width": 0.127}}).get("ok")
    if call(project, "design.set-rules", {"rules": {"min_track_width": 0.127}}).get("pending"):
        pytest.skip("staged")
    assert agent_board._min_track(path) == 0.127


def test_a_capacitor_on_a_shared_rail_goes_to_the_ic_it_is_drawn_next_to():
    pads = [{"ref": "U1", "pad": "1", "net": "+3V3"}, {"ref": "U2", "pad": "5", "net": "+3V3"},
            {"ref": "C1", "pad": "1", "net": "+3V3"}, {"ref": "C1", "pad": "2", "net": "GND"},
            {"ref": "C2", "pad": "1", "net": "+3V3"}, {"ref": "C2", "pad": "2", "net": "GND"}]
    items = {"pads": pads}
    assert agent_board.decoupling_pairs(items, {}) == {}, "two ICs on the rail: no guess"
    spots = {"U1": [50, 50], "U2": [150, 50], "C1": [60, 55], "C2": [140, 60]}
    assert agent_board.decoupling_pairs(items, {}, spots) == {
        "C1": ("U1", "1", "1"), "C2": ("U2", "5", "1")}
    # a capacitor that is not on the sheet stays unpaired
    assert "C2" not in agent_board.decoupling_pairs(items, {}, {k: v for k, v in spots.items() if k != "C2"})


def test_sheet_spots_reads_the_boards_schematic(project):
    spots = agent_board.sheet_spots(os.path.join(project, "rc_led.kicad_pcb"))
    assert {"R1", "C1", "D1"} <= set(spots)
    assert len(spots["R1"]) == 1 and len(spots["R1"][0]) == 2      # one place per unit
    assert agent_board.sheet_spots(os.path.join(project, "none.kicad_pcb")) == {}


def _route_mocks(monkeypatch, rounds, ids):
    calls, deleted, undone = [], [], []
    monkeypatch.setattr(agent_board, "_route_once",
                        lambda *a: (calls.append(1), dict(rounds[len(calls) - 1]))[1])
    seq = iter(ids)
    monkeypatch.setattr(agent_board, "_copper_ids", lambda *a: dict(next(seq)))
    monkeypatch.setattr(agent_board.view_commands, "apply",
                        lambda kind, path, project, cmds: deleted.append(cmds[0]["uuids"]) or [{}])
    monkeypatch.setattr(agent_board, "_undo_steps", lambda path, project, n: undone.append(n))

    class Board:
        def items(self):
            return {"segments": [{"uuid": "s1"}, {"uuid": "s3"}, {"uuid": "old"}],
                    "vias": [{"uuid": "v9"}]}
    monkeypatch.setattr(agent_board, "_model", lambda *a: Board())
    return calls, deleted, undone


FIRST = {"ok": True, "applied": True, "tracks": 2, "vias": 0, "routed": 85, "unconnected": 4,
         "open_nets": ["A"], "widened": 3, "seq": 1}


def test_autoroute_takes_the_open_nets_up_again_from_scratch(monkeypatch, tmp_path):
    second = {"ok": True, "applied": True, "tracks": 2, "vias": 1, "routed": 4, "unconnected": 0,
              "open_nets": [], "widened": 1, "seq": 2}
    calls, deleted, undone = _route_mocks(monkeypatch, [FIRST, second], [
        {"old": "B"},                                  # before the run
        {"old": "B", "s1": "B", "s2": "A"},            # after pass 1: s2 is of the open net
        {"old": "B", "s1": "B", "s3": "A", "v9": "A"}])
    out = agent_board.autoroute(str(tmp_path), "b.kicad_pcb", {})
    assert len(calls) == 2 and deleted == [["s2"]] and undone == []
    assert out["passes"] == 2 and (out["tracks"], out["vias"]) == (2, 1)
    assert (out["routed"], out["unconnected"], out["widened"]) == (89, 0, 4)
    assert "2 passes" in out["note"] and "89 connection" in out["summary"]


def test_a_router_pass_that_closes_no_more_is_taken_back(monkeypatch, tmp_path):
    calls, deleted, undone = _route_mocks(monkeypatch, [FIRST, dict(FIRST, seq=2)], [
        {"old": "B"}, {"old": "B", "s2": "A"}])
    out = agent_board.autoroute(str(tmp_path), "b.kicad_pcb", {})
    assert len(calls) == 2 and deleted == [["s2"]] and undone == [2]   # the pass and the removal
    assert out["unconnected"] == 4 and "passes" not in out and out["seq"] == 1


def test_copper_from_before_the_run_is_never_redone(monkeypatch, tmp_path):
    calls, deleted, undone = _route_mocks(monkeypatch, [FIRST], [
        {"old": "A"}, {"old": "A", "s2": "A"}])           # the open net had copper before
    out = agent_board.autoroute(str(tmp_path), "b.kicad_pcb", {})
    assert len(calls) == 1 and deleted == [] and undone == [] and out["unconnected"] == 4


def test_a_preview_is_one_pass(monkeypatch, tmp_path):
    calls, deleted, _undone = _route_mocks(monkeypatch, [dict(FIRST, applied=False)], [{}])
    agent_board.autoroute(str(tmp_path), "b.kicad_pcb", {"preview": True})
    assert len(calls) == 1 and deleted == []


def test_new_copper_across_copper_the_board_has_is_found(project):
    rules = agent_board.board_rules.rules_for(project)
    new = {"start": [10, 10], "end": [20, 10], "layer": "F.Cu", "width": 0.2}
    crossing = {"start": [15, 5], "end": [15, 15], "layer": "F.Cu", "width": 0.2, "net": "B"}
    assert agent_board._clashing(new, "A", rules, [], [crossing]) == "B"
    assert agent_board._clashing(new, "A", rules, [], [dict(crossing, layer="B.Cu")]) is None
    assert agent_board._clashing(new, "A", rules, [], [dict(crossing, net="A")]) is None
    clear = {"start": [10, 12], "end": [20, 12], "layer": "F.Cu", "width": 0.2, "net": "B"}
    assert agent_board._clashing(new, "A", rules, [], [clear]) is None
    assert agent_board._clashing(new, "A", rules, [{"at": [15, 10.2], "size": 0.6, "net": "B"}], []) == "B"


def test_a_route_across_existing_copper_adds_nothing(project, monkeypatch):
    import subprocess as sp
    path = os.path.join(project, "rc_led.kicad_pcb")
    before = open(path).read()
    monkeypatch.setattr(agent_board, "route_refusal", lambda items: None)

    def fake_run(cmd, **kw):
        out = cmd[cmd.index("-o") + 1]
        open(out, "w").write(before)
        report = {"before": {"unconnected": 2, "unconnected_nets": ["LED_A"]},
                  "after": {"unconnected": 0, "unconnected_nets": []}, "routing_seconds": 1}
        return sp.CompletedProcess(cmd, 0, json.dumps(report), "")
    monkeypatch.setattr(agent_board.subprocess, "run", fake_run)

    def fake_copper(project_dir, model, items, routed, necked, dropped, least, clashes, edge, **kw):
        clashes.add(("LED_A", "GND"))
        return [{"start": [0, 0], "end": [1, 0], "width": 0.2, "layer": "F.Cu", "net": "LED_A"}], [], 0
    monkeypatch.setattr(agent_board, "new_copper", fake_copper)
    out = agent_board._route_once(project, "rc_led.kicad_pcb", {})
    assert not out["ok"] and out["clashing_nets"] == ["GND", "LED_A"]
    assert "design.clear-routing" in out["error"] and open(path).read() == before


def test_clear_routing_says_that_keep_out_areas_stay(project):
    made = call(project, "design.keepout", {"rect": [100, 100, 104, 104]})
    assert made.get("ok"), made
    out = call(project, "design.clear-routing", {})
    assert out.get("ok") and out["keepouts_kept"] == 1 and "1 keep-out area(s) stay" in out["note"]
    zones = call(project, "model.list-items", {"kind": "pcb", "only": ["zones"]})["items"]["zones"]
    assert len(zones) == 1 and zones[0].get("keepout")


def test_a_later_router_pass_that_fails_puts_the_removed_copper_back(monkeypatch, tmp_path):
    calls, deleted, undone = _route_mocks(monkeypatch, [FIRST], [
        {"old": "B"}, {"old": "B", "s2": "A"}])
    first = agent_board._route_once

    def route(*a):
        if calls:
            raise RuntimeError("router died")
        return first(*a)
    monkeypatch.setattr(agent_board, "_route_once", route)
    out = agent_board.autoroute(str(tmp_path), "b.kicad_pcb", {})
    assert deleted == [["s2"]] and undone == [1] and out["unconnected"] == 4 and out["seq"] == 1


# ---- the fifth review ------------------------------------------------------------------ #

def test_the_review_copy_of_the_part_tool_never_holds_itself(with_part, monkeypatch):
    placed = call(with_part, "design.place-symbol", {"lib_id": "parts:SENS", "at": [150, 60]})
    assert placed.get("ok"), placed
    seen = []
    real = agent_core._copy_skeleton

    def copy(src, dst):
        files = real(src, dst)
        seen.append((dst, files))
        return files
    monkeypatch.setattr(agent_core, "_copy_skeleton", copy)
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"1": "power_in"}},
               mode="review")
    assert out.get("ok") and out["pending"], out
    assert out["would_change"]["schematics_updated"] == ["rc_led.kicad_sch"]
    dst, files = seen[0]
    assert os.path.dirname(dst) == os.path.join(with_part, ".netloom")
    assert not [f for f in files if f.startswith(agent_core.SANDBOX_PREFIX) or "/.netloom/" in f]
    assert not os.path.exists(dst)


def test_the_part_tool_writes_its_library_through_the_callers_write(with_part):
    import part_edit
    wrote = []

    def write(rel, fn):
        wrote.append(rel)
        return fn()
    out = part_edit.edit(with_part, "parts:SENS", {"1": "power_in"}, ["3"], "parts:SENS",
                         model_of=None, write=write)
    assert out["ok"] and sorted(wrote) == sorted(out["files"]) and len(wrote) == 2
    assert "undo" in out["undo_note"] and "local-parts" in out["undo_note"]
    assert "power_in" in _lib(with_part)


def test_a_new_via_on_copper_of_another_net_is_found(project):
    rules = agent_board.board_rules.rules_for(project)
    via = {"at": [15, 10], "size": 0.6, "net": "A"}
    track = {"start": [10, 10.2], "end": [20, 10.2], "layer": "B.Cu", "width": 0.2, "net": "B"}
    assert agent_board._via_clashing(via, rules, [], [track]) == "B"
    assert agent_board._via_clashing(via, rules, [], [dict(track, net="A")]) is None
    far = {"start": [10, 12], "end": [20, 12], "layer": "B.Cu", "width": 0.2, "net": "B"}
    assert agent_board._via_clashing(via, rules, [], [far]) is None
    assert agent_board._via_clashing(via, rules, [{"at": [15.5, 10], "size": 0.6, "net": "B"}], []) == "B"
    assert agent_board._via_clashing(via, rules, [{"at": [18, 10], "size": 0.6, "net": "B"}], []) is None


def test_a_widened_track_stays_out_of_keepouts_and_inside_the_board(project):
    rules = agent_board.board_rules.rules_for(project)
    seg = {"start": [10, 10], "end": [14, 10], "layer": "F.Cu", "width": 0.15}
    import pcb_model
    area = pcb_model.keepouts_from({"zones": [{
        "keepout": True, "layers": ["F.Cu"], "flags": {"tracks": True, "vias": True},
        "outline": [[9, 10.15], [15, 10.15], [15, 12], [9, 12]], "uuid": "k"}]})
    assert pcb_model_keepouts_ok(area)
    assert agent_board._wide_fits(seg, 0.15, "A", [], rules, keepouts=area)
    assert not agent_board._wide_fits(seg, 0.4, "A", [], rules, keepouts=area)
    assert agent_board._wide_fits(seg, 0.4, "A", [], rules, keepouts=[dict(area[0], layers=["B.Cu"])])
    box = (0.0, 9.6, 30.0, 30.0)
    assert agent_board._wide_fits(seg, 0.15, "A", [], rules, edge=(box, 0.3))
    assert not agent_board._wide_fits(seg, 0.4, "A", [], rules, edge=(box, 0.3))
    assert agent_board._wide_fits(seg, 0.4, "A", [], rules, edge=(None, 0.3))


def pcb_model_keepouts_ok(area):
    import pcb_model
    return not pcb_model.keepout_hits((10, 10), (14, 10), "track", "F.Cu", area) \
        and pcb_model.keepout_hits((10, 10.2), (14, 10.2), "track", "F.Cu", area)


@needs_cli
def test_pads_solid_on_an_existing_pour_is_done_and_other_settings_are_named(project):
    first = call(project, "design.ground-plane", {"pads": "thermal"})
    assert first.get("ok") and first["pads"] == "thermal", first
    again = call(project, "design.ground-plane", {"pads": "solid", "clearance": 0.5})
    assert again.get("ok") and again["refilled"] and again["pads"] == "solid", again
    assert any("clearance of the existing pour" in h for h in again["next"])
    text = open(os.path.join(project, "rc_led.kicad_pcb")).read()
    import re
    assert re.search(r"\(connect_pads\s+yes", text)


@needs_cli
def test_a_refill_that_fails_after_stitching_is_said(project, monkeypatch):
    import view_api_v1
    real, calls = view_api_v1.refill_board, []

    def refill(project_dir, request):
        calls.append(1)
        if len(calls) == 2:
            raise view_api_v1.ApiError(500, "kicad-cli died")
        out = real(project_dir, request)
        if len(calls) == 1:                     # make the tool believe a pad stayed open
            out = dict(out, report=dict(out.get("report") or {}, unconnected_items=[
                {"items": [{"description": "Pad 2 [GND] of C1"}, {"description": "Zone [GND]"}]}]))
        return out
    monkeypatch.setattr(view_api_v1, "refill_board", refill)
    monkeypatch.setattr(agent_board, "_stitch_plan", lambda *a, **k: (
        [], [{"at": [140.0, 100.0], "size": 0.6, "drill": 0.3, "layers": ["F.Cu", "B.Cu"], "net": "GND"}]))
    monkeypatch.setattr(agent_board, "_add_copper", lambda *a, **k: None)
    out = call(project, "design.ground-plane", {})
    assert out.get("ok") and out["filled"] is False and out["stitch_vias"] == 1, out
    assert any("refill failed" in h and "design.refill-zones" in h for h in out["next"])


# ---- the sixth review ------------------------------------------------------------------ #

def test_a_zone_net_written_by_number_is_read_by_its_name():
    import kicad_sexpr as ks
    import pcb_model
    node = ks.parse('(zone (net 3) (net_name "GND") (layers "F.Cu") (uuid "z1") (name "GND") '
                    '(polygon (pts (xy 0 0) (xy 5 0) (xy 5 5))))')
    spec = pcb_model.PcbModel._zone_spec(pcb_model.PcbModel.__new__(pcb_model.PcbModel), node)
    assert spec["net"] == "GND" and spec["name"] == "GND"


def test_emptying_a_field_the_part_does_not_have_is_an_error_again(project):
    out = call(project, "model.sch.set-field", {"id": "R1", "name": "Nonexistent", "value": ""})
    assert not out.get("ok") and "no Nonexistent field to empty" in out["error"]
    assert call(project, "model.sch.set-field", {"id": "R1", "name": "datasheet", "value": ""}).get("ok")


def test_a_track_that_only_crosses_a_new_keepout_is_named(project):
    path = os.path.join(project, "rc_led.kicad_pcb")
    seg = next(s for s in agent_board._model(path, project).items()["segments"]
               if abs(s["start"][0] - s["end"][0]) + abs(s["start"][1] - s["end"][1]) > 2)
    mx, my = (seg["start"][0] + seg["end"][0]) / 2, (seg["start"][1] + seg["end"][1]) / 2
    out = call(project, "design.keepout", {"rect": [mx - 0.3, my - 0.3, mx + 0.3, my + 0.3]})
    assert out.get("ok") and any(i.startswith("track of") for i in out.get("inside") or []), out


def test_a_part_no_sheet_places_is_staged_in_a_folder_of_several_designs(with_part):
    import shutil
    for ext in (".kicad_sch", ".kicad_pro", ".kicad_pcb"):
        shutil.copy(os.path.join(with_part, "rc_led" + ext), os.path.join(with_part, "second" + ext))
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"1": "power_in"}},
               mode="review")
    assert out.get("ok") and out["pending"], out


# ---- the notes the last reviews left --------------------------------------------------- #

def test_a_pour_elsewhere_does_not_make_a_one_layer_via_whole():
    via = {"at": [10, 10], "size": 0.6, "net": "GND"}
    track = [{"start": [10, 10], "end": [12, 10], "layer": "F.Cu", "net": "GND"}]
    far = {"net": "GND", "layers": ["B.Cu"], "outline": [[50, 50], [60, 50], [60, 60], [50, 60]]}
    here = dict(far, outline=[[5, 5], [15, 5], [15, 15], [5, 15]])
    assert agent_board._one_sided(via, track, [], [far])
    assert not agent_board._one_sided(via, track, [], [here])
    # a filled pour counts where its fill is, not where its outline is
    filled = dict(here, fills=[{"layer": "B.Cu", "pts": [[50, 50], [60, 50], [60, 60]]}])
    assert agent_board._one_sided(via, track, [], [filled])


def test_only_a_side_entry_connector_has_a_mating_side():
    pads = [{"pad": "1", "at": [0, 0]}, {"pad": "2", "at": [2.5, 0]}]
    court = [-1.5, -6.0, 4.0, 1.0]                    # the body reaches far to one side

    def side(lib):
        return agent_board._mating_side({"lib": lib, "court": court}, pads)
    assert side("Connector_JST:JST_XH_S2B-XH-A_1x02_P2.50mm_Horizontal") is not None
    assert side("Connector_JST:JST_XH_B2B-XH-A_1x02_P2.50mm_Vertical") is None
    assert side("Connector_Molex:Molex_KK-254_AE-6410-02A_1x02_P2.54mm") is None   # latch only
    assert side("Connector_USB:USB_C_Receptacle_HRO_TYPE-C-31-M-12") is not None
    assert side("Connector_USB:USB_A_Vertical") is None


def test_a_capacitor_drawn_at_the_power_unit_goes_to_that_ic():
    pads = [{"ref": "U1", "pad": "8", "net": "+5V"}, {"ref": "U2", "pad": "5", "net": "+5V"},
            {"ref": "C1", "pad": "1", "net": "+5V"}, {"ref": "C1", "pad": "2", "net": "GND"}]
    # U1 is drawn as two gates far away and a power unit right at C1; U2 sits in between
    spots = {"U1": [[20, 20], [20, 60], [200, 100]], "U2": [[150, 100]], "C1": [[205, 105]]}
    assert agent_board.decoupling_pairs({"pads": pads}, {}, spots) == {"C1": ("U1", "8", "1")}


@needs_cli
def test_stitch_vias_that_close_nothing_are_taken_out(project, monkeypatch):
    import view_api_v1
    real = view_api_v1.refill_board

    def refill(project_dir, request):                  # one GND pad always stays open
        out = real(project_dir, request)
        return dict(out, report=dict(out.get("report") or {}, unconnected_items=[
            {"items": [{"description": "Pad 2 [GND] of C1"}, {"description": "Zone [GND]"}]}]))
    monkeypatch.setattr(view_api_v1, "refill_board", refill)
    spot = [140.0, 100.0]
    monkeypatch.setattr(agent_board, "_stitch_plan", lambda *a, **k: (
        [], [{"at": spot, "size": 0.6, "drill": 0.3, "layers": ["F.Cu", "B.Cu"], "net": "GND"}]))
    out = call(project, "design.ground-plane", {})
    assert out.get("ok") and out["stitch_vias"] == 0 and out["stitch_vias_taken_out"] == 1, out
    assert out["open_connections"] == 1
    vias = call(project, "model.list-items", {"kind": "pcb", "only": ["vias"]})["items"]["vias"]
    assert not [v for v in vias if [round(c, 3) for c in v["at"]] == spot]


def test_only_the_nets_that_clash_are_left_out_of_a_route(project, monkeypatch):
    import subprocess as sp
    path = os.path.join(project, "rc_led.kicad_pcb")
    before = open(path).read()
    monkeypatch.setattr(agent_board, "route_refusal", lambda items: None)

    def fake_run(cmd, **kw):
        open(cmd[cmd.index("-o") + 1], "w").write(before)
        report = {"before": {"unconnected": 3, "unconnected_nets": ["LED_A", "GND"]},
                  "after": {"unconnected": 0, "unconnected_nets": []}, "routing_seconds": 1}
        return sp.CompletedProcess(cmd, 0, json.dumps(report), "")
    monkeypatch.setattr(agent_board.subprocess, "run", fake_run)

    def fake_copper(project_dir, model, items, routed, necked, dropped, least, clashes, edge, **kw):
        clashes.add(("LED_A", "+3V3"))
        necked += ["LED_A", "GND"]
        kw["wide"] += ["LED_A", "LED_A", "GND"]
        return [{"start": [130, 90], "end": [131, 90], "width": 0.2, "layer": "F.Cu", "net": "LED_A"},
                {"start": [130, 95], "end": [131, 95], "width": 0.2, "layer": "F.Cu", "net": "GND"}], [], 3
    monkeypatch.setattr(agent_board, "new_copper", fake_copper)
    out = agent_board._route_once(project, "rc_led.kicad_pcb", {})
    assert out["ok"] and out["applied"] and out["tracks"] == 1, out
    assert out["nets_left_out"] == ["LED_A"] and out["open_nets"] == ["LED_A"]
    assert out["unconnected"] == 1 and out["routed"] == 2
    assert "design.clear-routing" in out["next"][0]
    # the counts tell of the copper that was added
    assert out["widened"] == 1 and out["necked"] == {"segments": 1, "nets": ["GND"]}
    segs = agent_board._model(path, project).items()["segments"]
    assert [s for s in segs if s["start"] == [130, 95]] and not [s for s in segs if s["start"] == [130, 90]]


def test_the_part_tool_keeps_to_the_turns_scope(with_part):
    placed = call(with_part, "design.place-symbol", {"lib_id": "parts:SENS", "at": [150, 60]})
    ref = placed.get("reference") or (placed.get("result") or {}).get("reference")
    assert placed.get("ok") and ref, placed
    before = _lib(with_part)
    args = {"lib_id": "parts:SENS", "pin_types": {"1": "power_in"}}
    out = agent_core.execute_tool(with_part, "parts.edit-part", args, apply_mode="all", scope=["R1"])
    assert out.get("ok") and out["applied"] is False and out["out_of_scope"] is True, out
    assert ref in out["scope_reason"] and _lib(with_part) == before
    inside = agent_core.execute_tool(with_part, "parts.edit-part", args, apply_mode="all",
                                     scope=["R1", ref])
    assert inside.get("ok") and "power_in" in _lib(with_part) and not inside.get("pending")


def _pad_numbers_of(text):
    import kicad_sexpr as ks
    return sorted(p[1].text for p in ks.children(ks.parse(text), "pad"))


def _pad_numbers(path):
    return _pad_numbers_of(open(path).read())


def _held_symbol(project, lib_id):
    """The copy of a library symbol the schematic holds, as text."""
    import kicad_sexpr as ks
    tree = ks.parse(open(os.path.join(project, "rc_led.kicad_sch")).read())
    libs = ks.child(tree, "lib_symbols")
    return next(ks.dumps(n) for n in ks.children(libs, "symbol") if n[1].text == lib_id)


OTHER = '''  (symbol "OTHER" (in_bom yes) (on_board yes)
    (property "Reference" "U" (at 0 0 0) (effects (font (size 1.27 1.27))))
    (symbol "OTHER_0_1" (pin unspecified line (at 0 0 0) (length 2.54)
      (name "X" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27))))))
  )
'''


def test_the_part_tool_takes_its_last_change_back(with_part):
    placed = call(with_part, "design.place-symbol", {"lib_id": "parts:SENS", "at": [150, 60]})
    assert placed.get("ok"), placed
    sym_path = os.path.join(with_part, "local-parts", "parts.kicad_sym")
    text = open(sym_path).read()                       # a second part in the same library
    open(sym_path, "w").write(text[:text.rstrip().rfind(")")] + OTHER + ")\n")
    held = _held_symbol(with_part, "parts:SENS")
    fp_path = os.path.join(with_part, "local-parts", "parts.pretty", "SENS.kicad_mod")
    fp = open(fp_path).read()
    out = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"1": "power_in"},
                                              "remove_pins": ["3"], "footprint": "parts:SENS"})
    assert out.get("ok") and "restore: true" in out["undo_note"], out
    assert _held_symbol(with_part, "parts:SENS") != held and open(fp_path).read() != fp
    # the other part of the library is changed after that: a restore must not undo it
    other = call(with_part, "parts.edit-part", {"lib_id": "parts:OTHER", "pin_types": {"1": "output"}})
    assert other.get("ok") and other["pin_types_set"] == ["1"], other
    # ... and the footprint loses another pad meanwhile (a part that shares it)
    import kicad_sexpr as ks
    tree = ks.parse(open(fp_path).read())
    tree.remove(next(p for p in ks.children(tree, "pad") if p[1].text == "4"))
    open(fp_path, "w").write(ks.dumps(tree))
    assert _pad_numbers(fp_path) == ["1", "2"]
    back = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "restore": True})
    assert back.get("ok") and len(back["restored"]) == 2, back
    assert back["schematics_updated"] == ["rc_led.kicad_sch"]
    assert _held_symbol(with_part, "parts:SENS") == held, "the schematic holds the part as before"
    assert _pad_numbers(fp_path) == ["1", "2", "3"], "pad 3 is back, pad 4 stays removed"
    assert '(at 1 -0.5)' in open(fp_path).read() and _pad_numbers_of(fp) == ["1", "2", "3", "4"]
    lib = _lib(with_part)
    assert "power_in" not in lib and lib.count("pin output") == 1, "OTHER keeps its later change"
    again = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "restore": True})
    assert not again.get("ok") and "nothing to take back" in again["error"]


def test_a_waiting_restore_card_does_not_take_back_a_newer_change(with_part):
    import netloom as ev
    args = {"lib_id": "parts:SENS", "pin_types": {"1": "power_in"}}
    assert call(with_part, "parts.edit-part", args).get("ok")
    card = call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "restore": True}, mode="review")
    assert card.get("ok") and card["pending"] and "power_in" in _lib(with_part)
    assert call(with_part, "parts.edit-part", {"lib_id": "parts:SENS", "pin_types": {"2": "output"}}).get("ok")
    done, _err = ev.ghost_resolve(with_part, card["pending"], "apply")
    assert done["result"]["ok"] is False and "changed again" in done["result"]["error"]
    assert "power_in" in _lib(with_part) and "output" in _lib(with_part)


def test_two_part_names_never_share_one_kept_change(tmp_path):
    import part_edit
    a = part_edit._backup_path(str(tmp_path), "parts:A B")
    b = part_edit._backup_path(str(tmp_path), "parts:A_B")
    assert a != b and os.path.dirname(a) == os.path.dirname(b)


@needs_cli
def test_only_the_stitch_vias_that_join_nothing_are_taken_out(project, monkeypatch):
    import view_api_v1
    real, calls = view_api_v1.refill_board, []
    good, idle = [140.0, 100.0], [142.0, 100.0]

    def refill(project_dir, request):
        calls.append(1)
        out = real(project_dir, request)
        report = dict(out.get("report") or {})
        if len(calls) == 1:                                  # two GND pads stay open
            report["unconnected_items"] = [
                {"items": [{"description": "Pad 2 [GND] of C1"}, {"description": "Zone [GND]"}]},
                {"items": [{"description": "Pad 2 [GND] of D1"}, {"description": "Zone [GND]"}]}]
        elif len(calls) == 2:                                # one via closed its pad, one dangles
            report["unconnected_items"] = [
                {"items": [{"description": "Pad 2 [GND] of D1"}, {"description": "Zone [GND]"}]}]
            # (on this small board the other via dangles too: the test decides which one does)
            report["violations"] = [v for v in report.get("violations") or []
                                    if v.get("type") != "via_dangling"] + [
                {"type": "via_dangling", "items": [{"description": "Via [GND]",
                                                    "pos": {"x": idle[0], "y": idle[1]}}]}]
        return dict(out, report=report)
    monkeypatch.setattr(view_api_v1, "refill_board", refill)
    plans = iter([([], [{"at": at, "size": 0.6, "drill": 0.3, "layers": ["F.Cu", "B.Cu"], "net": "GND"}
                        for at in (good, idle)]), ([], [])])
    monkeypatch.setattr(agent_board, "_stitch_plan", lambda *a, **k: next(plans))
    out = call(project, "design.ground-plane", {})
    assert out.get("ok") and out["stitch_vias"] == 1 and out["stitch_vias_taken_out"] == 1, out
    at = [[round(c, 3) for c in v["at"]] for v in
          call(project, "model.list-items", {"kind": "pcb", "only": ["vias"]})["items"]["vias"]]
    assert good in at and idle not in at


def test_naming_a_library_part_puts_the_parts_that_use_it_in_scope(with_part):
    import agent_scope
    placed = call(with_part, "design.place-symbol", {"lib_id": "parts:SENS", "at": [150, 60]})
    ref = placed.get("reference") or (placed.get("result") or {}).get("reference")
    # "SENS" is too short to count as a part name; give the part a real one
    sym = os.path.join(with_part, "local-parts", "parts.kicad_sym")
    sch = os.path.join(with_part, "rc_led.kicad_sch")
    for path in (sym, sch):
        text = open(path).read()
        open(path, "w").write(text.replace("SENS", "SENS1750-TR"))
    import netloom as ev
    ev._MODEL_CACHE.clear()
    scope = agent_scope.build_scope(with_part, "set pin 1 of parts:SENS1750-TR to power_in, GND stays")
    assert ref in scope and "GND" in scope
    out = agent_core.execute_tool(with_part, "parts.edit-part",
                                  {"lib_id": "parts:SENS1750-TR", "pin_types": {"1": "power_in"}},
                                  apply_mode="all", scope=sorted(scope))
    assert out.get("ok") and not out.get("pending") and "power_in" in _lib(with_part), out
    assert "R1" not in agent_scope.build_scope(with_part, "the R of the divider")   # Device:R is no name
    # an ordinary word is no type number, however long: "Sensor" names no part
    for path in (sym, sch):
        text = open(path).read()
        open(path, "w").write(text.replace("SENS1750-TR", "Sensor"))
    ev._MODEL_CACHE.clear()
    assert ref not in agent_scope.build_scope(with_part, "do not touch the sensor")


def test_a_part_change_that_fails_half_way_can_still_be_taken_back(with_part):
    import part_edit
    placed = call(with_part, "design.place-symbol", {"lib_id": "parts:SENS", "at": [150, 60]})
    assert placed.get("ok"), placed
    lib = _lib(with_part)

    def model_of(rel):
        import netloom as ev
        return ev.model_edit_model("sch", os.path.join(with_part, rel))

    def write(rel, fn):
        if rel.endswith(".kicad_sch"):
            raise RuntimeError("disk full")
        return fn()
    with pytest.raises(RuntimeError):
        part_edit.edit(with_part, "parts:SENS", {"1": "power_in"}, model_of=model_of, write=write)
    assert _lib(with_part) != lib and part_edit.has_backup(with_part, "parts:SENS")
    back = part_edit.restore(with_part, "parts:SENS", model_of=model_of, write=lambda rel, fn: fn())
    assert back["ok"] and _lib(with_part).count("power_in") == 0


def test_a_net_left_out_does_not_stop_the_other_open_nets_from_a_second_pass(monkeypatch, tmp_path):
    first = dict(FIRST, open_nets=["A", "X"], nets_left_out=["X"], unconnected=5)
    second = {"ok": True, "applied": True, "tracks": 2, "vias": 1, "routed": 4, "unconnected": 1,
              "open_nets": ["X"], "nets_left_out": ["X"], "next": ["again"], "seq": 2}
    calls, deleted, undone = _route_mocks(monkeypatch, [first, second], [
        {"old": "X"},                                  # X had copper before: it clashed
        {"old": "X", "s1": "B", "s2": "A"},
        {"old": "X", "s1": "B", "s3": "A", "v9": "A"}])
    out = agent_board.autoroute(str(tmp_path), "b.kicad_pcb", {})
    assert len(calls) == 2 and deleted == [["s2"]] and undone == []
    assert out["passes"] == 2 and out["unconnected"] == 1 and out["nets_left_out"] == ["X"]
    assert out["next"] == ["again"]
    # with nothing but left-out nets open, no further pass starts
    calls2, deleted2, _u = _route_mocks(monkeypatch, [dict(first, open_nets=["X"], unconnected=1)],
                                        [{"old": "X"}])
    agent_board.autoroute(str(tmp_path), "b.kicad_pcb", {})
    assert len(calls2) == 1 and deleted2 == []

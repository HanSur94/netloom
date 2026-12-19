"""tests/test_agent_new_project.py - what a live Claude Code run could not do.

Found by letting the in-app agent build a project from nothing (2026-11):

  1. A new project had no design files and no tool could create one.
  2. Two PWR_FLAGs from add-power tied +5V to GND: the symbol was made up
     with an input pin, so the flags named a net instead of driving one.
  3. The agent could not read the netlist it exported, nor where pins are,
     so it wired by guessing, off the grid.
  4. Nothing brought a schematic change (or a first part) onto the board.
  5. ngspice results came back as ok: false, an .op run with no values.

Pinned here against the tool layer the agent calls (agent_core.execute_tool).
"""
import json
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import agent_core as ac  # noqa: E402
import project_new  # noqa: E402
import sch_model  # noqa: E402
from netloomcore import library  # noqa: E402

HAVE_LIBS = bool(library.find_symbol("power:PWR_FLAG"))
HAVE_CLI = bool(shutil.which("kicad-cli") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_libs = pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
needs_cli = pytest.mark.skipif(not (HAVE_LIBS and HAVE_CLI), reason="kicad-cli not installed")


@pytest.fixture
def empty(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = tmp_path / "blink"
    path.mkdir()
    return str(path)


def call(path, tool, **args):
    return ac.execute_tool(path, tool, args, auto_apply_small=True)


def build_led(path):
    """R1 + D1 between +5V and GND, a PWR_FLAG on each rail."""
    assert call(path, "design.new-files")["ok"]
    r = call(path, "design.place-symbol", lib_id="Device:R", at=[100, 50], reference="R1")
    d = call(path, "design.place-symbol", lib_id="Device:LED", at=[100, 70], angle=90)
    r1 = {p["number"]: p["at"] for p in r["pins"]}
    d1 = {p["name"]: p["at"] for p in d["pins"]}
    top, bottom = [r1["1"][0], r1["1"][1] - 5.08], [d1["K"][0], d1["K"][1] + 5.08]
    for name, at in (("+5V", top), ("GND", bottom), ("PWR_FLAG", top), ("PWR_FLAG", bottom)):
        assert call(path, "model.sch.add-power", name=name, at=at)["ok"]
    for pts in ([top, r1["1"]], [r1["2"], d1["A"]], [d1["K"], bottom]):
        assert call(path, "model.sch.add-wire", points=pts)["ok"]
    return r, d


# ---- 1. empty project ------------------------------------------------------ #

def test_an_empty_project_says_which_tool_creates_the_files(empty):
    out = call(empty, "model.list-items", kind="sch")
    assert not out["ok"] and "design.new-files" in out["error"]


def test_new_files_creates_schematic_board_and_project_once(empty):
    out = call(empty, "design.new-files")
    assert sorted(out["created"]) == ["blink.kicad_pcb", "blink.kicad_pro", "blink.kicad_sch"]
    assert call(empty, "model.list-items", kind="sch")["counts"]["symbols"] == 0
    assert call(empty, "model.list-items", kind="pcb")["ok"]
    with open(os.path.join(empty, "blink.kicad_sch"), "a", encoding="utf-8") as fh:
        fh.write("\n")                                   # the user's own change
    before = open(os.path.join(empty, "blink.kicad_sch"), encoding="utf-8").read()
    again = call(empty, "design.new-files")
    assert again["created"] == []
    assert open(os.path.join(empty, "blink.kicad_sch"), encoding="utf-8").read() == before


def test_new_files_keeps_the_stem_of_an_existing_design(empty):
    project_new.create(empty, kinds=("sch",), name="amp")
    assert call(empty, "design.new-files", kinds=["pcb"])["created"] == ["amp.kicad_pcb"]


@pytest.mark.parametrize("name", ["../x", "a b", ""])
def test_project_names_cannot_leave_the_folder(empty, name):
    if name:
        with pytest.raises(ValueError):
            project_new.create(empty, name=name)
    else:
        assert project_new.create(empty) and project_new.default_name(empty) == "blink"


# ---- 3. grid and pins ------------------------------------------------------- #

@needs_libs
def test_placing_snaps_to_the_grid_and_says_where_the_pins_are(empty):
    call(empty, "design.new-files")
    out = call(empty, "design.place-symbol", lib_id="Device:R", at=[100, 50],
               reference="R1", value="330", footprint="Resistor_SMD:R_0805_2012Metric")
    assert out["at"] == [100.33, 49.53] and out["uuid"]
    assert [p["at"] for p in out["pins"]] == [[100.33, 45.72], [100.33, 53.34]]
    for pin in out["pins"]:
        assert all(abs(v / 1.27 - round(v / 1.27)) < 1e-6 for v in pin["at"])
    listed = call(empty, "model.list-items", kind="sch")
    sym = listed["items"]["symbols"][0]
    assert sym["uuid"] == out["uuid"] and sym["value"] == "330"
    assert [p["at"] for p in sym["pins"]] == [p["at"] for p in out["pins"]]
    assert listed["grid"] == 1.27


def test_snap_rounds_to_the_nearest_grid_point():
    assert sch_model.snap([100, 50]) == [100.33, 49.53]
    assert sch_model.snap([101.6, 40.64]) == [101.6, 40.64]


# ---- 2. power symbols ------------------------------------------------------- #

@needs_libs
def test_power_flags_drive_their_rails_and_do_not_join_them(empty):
    build_led(empty)
    listed = call(empty, "model.list-items", kind="sch")
    nets = {n["name"]: set(n["pins"]) for n in listed["nets"]}
    assert nets["+5V"] == {"#FLG01.1", "#PWR01.1", "R1.1"}
    assert nets["GND"] == {"#FLG02.1", "#PWR02.1", "D1.1"}
    refs = sorted(s["reference"] for s in listed["items"]["symbols"])
    assert refs == ["#FLG01", "#FLG02", "#PWR01", "#PWR02", "D1", "R1"]
    text = open(os.path.join(empty, "blink.kicad_sch"), encoding="utf-8").read()
    assert "power_out" in text                     # the library's flag, not a stand-in


@needs_libs
def test_power_references_are_hidden_and_values_shown(empty):
    """#PWR01 left visible sits on top of "+5V": every rail became a smear."""
    build_led(empty)
    from netloomcore.schematic import document as sch_document
    doc, _ = sch_document.load_document(os.path.join(empty, "blink.kicad_sch"))
    power = [s for s in doc["symbols"] if s["power"]]
    assert len(power) == 4
    for sym in power:
        fields = {f["name"]: f for f in sym["fields"]}
        assert fields["Reference"]["hidden"] is True, sym["ref"]
    rails = {s["value"]: {f["name"]: f for f in s["fields"]} for s in power}
    assert rails["+5V"]["Value"]["hidden"] is False
    assert rails["+5V"]["Value"]["at"] != rails["+5V"]["Reference"]["at"]


@needs_libs
def test_a_flag_cached_with_an_input_pin_is_replaced(empty):
    call(empty, "design.new-files")
    sch = os.path.join(empty, "blink.kicad_sch")
    model = sch_model.SchModel.load(sch, project=empty)
    stale = sch_model.ks.parse(
        '(symbol "power:PWR_FLAG" (power) (symbol "PWR_FLAG_1_1" (pin power_in line '
        '(at 0 0 270) (length 0) (name "PWR_FLAG") (number "1"))))')
    model.add_lib_symbol(stale)
    assert "power_out" not in sch_model.pin_types(model._lib_entry("power:PWR_FLAG"))
    model.place_power_symbol("PWR_FLAG", (50.8, 50.8))
    assert "power_out" in sch_model.pin_types(model._lib_entry("power:PWR_FLAG"))


def test_without_a_library_a_flag_is_still_an_output(monkeypatch):
    monkeypatch.setattr(library, "find_symbol", lambda *a, **k: None)
    assert sch_model.pin_types(sch_model.power_lib_symbol("PWR_FLAG")) == {"power_out"}
    assert sch_model.pin_types(sch_model.power_lib_symbol("GND")) == {"power_in"}


@needs_cli
def test_the_built_schematic_passes_erc_and_names_its_libraries(empty):
    build_led(empty)
    table = open(os.path.join(empty, "sym-lib-table"), encoding="utf-8").read()
    assert '(name "Device")' in table and '(name "power")' in table
    assert table.count('(name "power")') == 1          # added once, not per symbol
    report = call(empty, "run.kicad_erc")["report"]
    assert report["counts"] == {"error": 0, "warning": 0}, report["violations"]


@needs_cli
def test_a_wire_with_a_corner_is_written_as_two_segments(empty):
    call(empty, "design.new-files")
    out = call(empty, "model.sch.add-wire", points=[[96.52, 41.91], [100.33, 41.91], [100.33, 46.99]])
    assert len(out["result"]["ghost"]["added"]) == 2
    wires = call(empty, "model.list-items", kind="sch")["items"]["wires"]
    assert [len(w["points"]) for w in wires] == [2, 2]
    assert call(empty, "run.netlist", format="kicadsexpr")["ok"]     # KiCad loads it
    assert not call(empty, "model.sch.add-wire", points=[[1.27, 1.27], [1.27, 1.27]])["ok"]


# ---- 3. netlist -------------------------------------------------------------- #

@needs_cli
def test_the_netlist_comes_back_as_nets_the_agent_can_read(empty):
    build_led(empty)
    out = call(empty, "run.netlist", format="kicadsexpr")
    nets = {n["name"]: sorted(n["pins"]) for n in out["nets"]}
    assert nets == {"+5V": ["R1.1"], "GND": ["D1.1"], "Net-(D1-A)": ["D1.2", "R1.2"]}
    assert out["components"] == 2


# ---- 4. board ---------------------------------------------------------------- #

def test_footprints_can_be_found(empty):
    out = call(empty, "design.search-footprints", query="R 0805", limit=3)
    if not out["count"]:
        pytest.skip("KiCad footprint libraries not installed")
    assert out["results"][0]["lib_id"] == "Resistor_SMD:R_0805_2012Metric"


@needs_libs
def test_a_footprint_must_name_its_library(empty):
    build_led(empty)
    assert not call(empty, "model.sch.set-footprint", id="R1", footprint="R_0805")["ok"]
    assert not call(empty, "model.sch.set-footprint", id="#PWR01", footprint="a:b")["ok"]
    assert call(empty, "model.sch.set-footprint", id="R1",
                footprint="Resistor_SMD:R_0805_2012Metric")["ok"]


@needs_cli
def test_update_pcb_previews_then_puts_the_parts_on_the_board(empty):
    build_led(empty)
    plan = call(empty, "design.update-pcb", preview=True)
    assert plan["applied"] is False and len(plan["warnings"]) == 2    # no footprints yet
    call(empty, "model.sch.set-footprint", id="R1", footprint="Resistor_SMD:R_0805_2012Metric")
    call(empty, "model.sch.set-footprint", id="D1", footprint="LED_SMD:LED_0805_2012Metric")
    plan = call(empty, "design.update-pcb", preview=True)
    if plan["warnings"]:
        pytest.skip("KiCad footprint libraries not installed")
    assert sorted(c["ref"] for c in plan["changes"]) == ["D1", "R1"]
    assert call(empty, "model.list-items", kind="pcb")["counts"]["footprints"] == 0
    table = open(os.path.join(empty, "fp-lib-table"), encoding="utf-8").read()
    assert '(name "Resistor_SMD")' in table and '(name "LED_SMD")' in table
    assert call(empty, "run.kicad_erc")["report"]["counts"] == {"error": 0, "warning": 0}
    done = call(empty, "design.update-pcb")
    assert done["applied"] is True and done["seq"]
    board = call(empty, "model.list-items", kind="pcb")
    assert board["counts"]["footprints"] == 2 and board["counts"]["pads"] == 4
    assert {n["name"] for n in board["items"]["nets"]} >= {"+5V", "GND", "Net-(D1-A)"}
    # a value change in the schematic reaches the board the same way
    call(empty, "model.sch.set-value", id="R1", value="330")
    done = call(empty, "design.update-pcb")
    assert any("R1" in json.dumps(c) for c in done["changes"])


# ---- from the board to routed copper ---------------------------------------- #

def on_board(path):
    """The LED circuit with footprints, brought onto the (empty) board."""
    build_led(path)
    call(path, "model.sch.set-footprint", id="R1", footprint="Resistor_SMD:R_0805_2012Metric")
    call(path, "model.sch.set-footprint", id="D1", footprint="LED_SMD:LED_0805_2012Metric")
    done = call(path, "design.update-pcb")
    if done.get("warnings"):
        pytest.skip("KiCad footprint libraries not installed")
    return done


def outline_of(path):
    items = call(path, "model.list-items", kind="pcb")["items"]
    return [g for g in items["graphics"] if g["layer"] == "Edge.Cuts"]


def test_an_outline_is_drawn_once_and_never_changed(empty):
    call(empty, "design.new-files")
    assert not call(empty, "design.autoplace")["ok"]             # nothing to place into
    assert not call(empty, "design.board-outline")["ok"]         # nothing to fit around
    assert not call(empty, "design.board-outline", width=30)["ok"]
    assert not call(empty, "design.board-outline", width=1, height=20)["ok"]
    out = call(empty, "design.board-outline", width=30, height=20, at=[50, 60])
    assert out["outline"] == [50.0, 60.0, 80.0, 80.0] and out["size"] == [30.0, 20.0]
    assert [g["pts"] for g in outline_of(empty)] == [[[50.0, 60.0], [80.0, 80.0]]]
    again = call(empty, "design.board-outline", width=40, height=40)
    assert not again["ok"] and "already has an outline" in again["error"]
    assert len(outline_of(empty)) == 1


@needs_cli
def test_parts_are_packed_inside_a_fitted_outline_and_stay_there(empty):
    on_board(empty)
    fitted = call(empty, "design.board-outline")
    assert fitted["how"] == "fitted to the parts"
    x0, y0, x1, y1 = fitted["outline"]
    placed = call(empty, "design.autoplace")
    assert sorted(p["ref"] for p in placed["placed"]) == ["D1", "R1"]
    board = call(empty, "model.list-items", kind="pcb")["items"]
    for pad in board["pads"]:
        bx0, by0, bx1, by1 = pad["bbox"]
        assert x0 < bx0 and bx1 < x1 and y0 < by0 and by1 < y1, pad["ref"]
    boxes = {}
    for pad in board["pads"]:
        b = boxes.setdefault(pad["ref"], pad["bbox"][:])
        boxes[pad["ref"]] = [min(b[0], pad["bbox"][0]), min(b[1], pad["bbox"][1]),
                             max(b[2], pad["bbox"][2]), max(b[3], pad["bbox"][3])]
    r, d = boxes["R1"], boxes["D1"]
    assert r[2] < d[0] or d[2] < r[0] or r[3] < d[1] or d[3] < r[1]      # no overlap
    before = {f["reference"]: f["at"] for f in board["footprints"]}
    again = call(empty, "design.autoplace")
    assert again["applied"] is False and again["placed"] == []
    after = call(empty, "model.list-items", kind="pcb")["items"]["footprints"]
    assert {f["reference"]: f["at"] for f in after} == before


@needs_cli
def test_parts_that_do_not_fit_are_named_not_squeezed(empty):
    on_board(empty)
    call(empty, "design.board-outline", width=6, height=6)
    out = call(empty, "design.autoplace", margin=0.5)
    assert len(out["placed"]) + len(out["not_placed"]) == 2 and out["not_placed"]


def test_parts_go_next_to_what_they_connect_to():
    """Two ICs, each with its own resistor: the resistor lands at its IC."""
    import agent_board
    refs = ["U1", "U2", "R1", "R2", "C9"]
    sizes = [(6, 6), (6, 6), (2, 1), (2, 1), (2, 1)]
    links = {}
    for a, b, w in (("U1", "R1", 1.0), ("U2", "R2", 1.0), ("U1", "U2", 0.2)):
        links[(a, b)] = links[(b, a)] = w
    slots, overflow = agent_board.place_connected(refs, sizes, links, 40, 30, 1.0)
    assert overflow == []
    centre = {r: (slots[i][0] + sizes[i][0] / 2, slots[i][1] + sizes[i][1] / 2)
              for i, r in enumerate(refs)}

    def dist(a, b):
        return abs(centre[a][0] - centre[b][0]) + abs(centre[a][1] - centre[b][1])
    assert dist("R1", "U1") < dist("R1", "U2") and dist("R2", "U2") < dist("R2", "U1")
    assert dist("R1", "U1") < 7 and dist("R2", "U2") < 7
    boxes = [(slots[i][0], slots[i][1], sizes[i][0], sizes[i][1]) for i in range(len(refs))]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            assert (a[0] + a[2] + 1.0 <= b[0] + 1e-6 or b[0] + b[2] + 1.0 <= a[0] + 1e-6
                    or a[1] + a[3] + 1.0 <= b[1] + 1e-6 or b[1] + b[3] + 1.0 <= a[1] + 1e-6)
    # what is already on the board stays, and pulls its partner to it
    slots, _ = agent_board.place_connected(["R1"], [(2, 1)], links, 40, 30, 1.0,
                                           blocked=[(30, 20, 6, 6)], fixed={"U1": (33, 23)})
    assert slots[0][0] > 20 and slots[0][1] > 12
    # too small an area: named, not squeezed
    assert agent_board.place_connected(["U1"], [(6, 6)], {}, 4, 4, 1.0) == ([None], [0])


def test_a_ground_plane_needs_an_outline_and_the_net(empty):
    call(empty, "design.new-files")
    assert "no outline" in call(empty, "design.ground-plane")["error"]
    call(empty, "design.board-outline", width=30, height=20)
    assert "no net GND" in call(empty, "design.ground-plane")["error"]
    assert not call(empty, "design.ground-plane", layers=["F.SilkS"])["ok"]


@needs_cli
def test_a_ground_plane_is_poured_filled_and_not_added_twice(empty):
    on_board(empty)
    call(empty, "design.board-outline")
    call(empty, "design.autoplace")
    out = call(empty, "design.ground-plane")
    assert out["ok"] and out["filled"] is True and out["net"] == "GND"
    board = call(empty, "model.list-items", kind="pcb")
    assert board["counts"]["zones"] == 1
    text = open(os.path.join(empty, "blink.kicad_pcb"), encoding="utf-8").read()
    assert "(filled_polygon" in text
    again = call(empty, "design.ground-plane")       # its own pour: filled again, not added twice
    assert again["ok"] and again["refilled"] is True and again["filled"] is True
    assert call(empty, "model.list-items", kind="pcb")["counts"]["zones"] == 1
    nets = [n["name"] for n in call(empty, "model.list-items", kind="pcb")["items"]["nets"]
            if n["name"] and n["name"] != "GND"]
    other = call(empty, "design.ground-plane", net=nets[0])
    assert not other["ok"] and "other zone(s)" in other["error"]


HAVE_ROUTER = bool(os.environ.get("NETLOOM_FREEROUTING")) or any(
    os.path.isfile(os.path.expanduser(p)) for p in
    ("~/bin/freerouting/freerouting", "~/bin/freerouting/freerouting-cli"))
needs_router = pytest.mark.skipif(not (HAVE_LIBS and HAVE_CLI and HAVE_ROUTER),
                                  reason="Freerouting not installed")


def test_routing_needs_an_outline_and_parts(empty):
    call(empty, "design.new-files")
    assert "no outline" in call(empty, "design.autoroute")["error"]
    call(empty, "design.board-outline", width=30, height=20)
    assert "no parts" in call(empty, "design.autoroute")["error"]


@needs_router
def test_the_router_adds_copper_as_one_undoable_step(empty, monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", empty)       # as a viewer has it: the project only
    on_board(empty)
    call(empty, "design.board-outline")
    call(empty, "design.autoplace")
    plan = call(empty, "design.autoroute", preview=True)
    assert plan["ok"] and plan["applied"] is False and plan["tracks"] > 0
    assert call(empty, "model.list-items", kind="pcb")["counts"]["segments"] == 0
    done = call(empty, "design.autoroute")
    assert done["applied"] is True and done["unconnected"] == 0
    board = call(empty, "model.list-items", kind="pcb")
    assert board["counts"]["segments"] == done["tracks"]
    assert min(s["width"] for s in board["items"]["segments"]) >= 0.2    # the net's width
    assert {s["net"] for s in board["items"]["segments"]} == {"Net-(D1-A)"}
    report = call(empty, "run.kicad_drc", schematic_parity=True)["report"]
    assert report["counts"]["error"] == 0 and report["unconnected_count"] == 0, report
    # one ledger entry: the editor's undo takes all of it back
    import view_commands
    view_commands.apply("pcb", os.path.join(empty, "blink.kicad_pcb"), empty, [{"op": "undo"}])
    assert call(empty, "model.list-items", kind="pcb")["counts"]["segments"] == 0
    # a second run on the routed board adds nothing twice
    call(empty, "design.autoroute")
    again = call(empty, "design.autoroute")
    assert again["tracks"] == 0 and again["applied"] is False


# ---- 5. spice ---------------------------------------------------------------- #

DECK = ("led\nV1 a 0 DC 5\nR1 a b 330\nD1 b 0 DL\n"
        ".model DL D(IS=1e-18 N=1.8)\n")
needs_spice = pytest.mark.skipif(not shutil.which("ngspice"), reason="ngspice not installed")


@needs_spice
def test_an_operating_point_returns_its_voltages_and_currents(empty):
    out = call(empty, "design.run-spice", text=DECK + ".end\n", analysis="op")
    assert out["ok"] and out["op"]["v(a)"] == 5.0
    assert 0.005 < abs(out["op"]["i(v1)"]) < 0.015


@needs_spice
def test_a_deck_with_its_own_control_block_is_not_a_failure(empty):
    deck = DECK + (".control\nop\nlet iled = -i(v1)\nprint v(b) iled\n.endc\n.end\n")
    out = call(empty, "design.run-spice", text=deck, analysis="deck")
    assert out["ok"] and out["errors"] == []
    assert 0.005 < out["measures"]["iled"] < 0.015


ASTABLE = ("555 astable\nVcc vcc 0 5\nR2 vcc disch 47k\nR3 disch timing 330k\n"
           "C3 timing 0 1u ic=0\nC4 ctrl 0 10n\n"
           "X1 0 timing out vcc ctrl timing disch vcc NE555\n"
           ".meas tran t1 when v(out)=2 rise=2\n.meas tran t2 when v(out)=2 rise=3\n"
           ".meas tran period param='t2-t1'\n.end\n")


@needs_spice
def test_a_transient_run_takes_its_step_and_the_shipped_555(empty):
    """47k / 330k / 1u: 0.693 * (47k + 2 * 330k) * 1u = 0.490 s."""
    out = call(empty, "design.run-spice", text=ASTABLE, analysis="tran",
               step="1m", stop="3", models=["ne555"])
    assert out["ok"] and out["directive"] == ".tran 1m 3", out
    assert abs(out["measures"]["period"] - 0.490) < 0.01


def test_spice_arguments_are_checked_before_ngspice_runs(empty):
    out = call(empty, "design.run-spice", text=ASTABLE, analysis="tran", models=["ne555"])
    assert not out["ok"] and "step" in out["error"]
    out = call(empty, "design.run-spice", text=ASTABLE, analysis="tran", step="1m",
               stop="3", models=["lm741"])
    assert not out["ok"] and "ne555" in out["error"]            # says what exists
    out = call(empty, "design.run-spice", file="x.cir", models=["ne555"])
    assert not out["ok"] and "deck text" in out["error"]
    assert "ne555" in ac.spice_models()


@needs_cli
def test_schematic_and_board_renders_do_not_replace_each_other(empty):
    on_board(empty)
    call(empty, "design.board-outline")
    sch = call(empty, "run.render", target="sch", format="svg")
    pcb = call(empty, "run.render", target="pcb", format="svg")
    assert sch["ok"] and pcb["ok"]
    sch_files = {f["path"] for f in sch["files"]}
    assert sch_files and not sch_files & {f["path"] for f in pcb["files"]}
    assert all(os.path.isfile(os.path.join(empty, p)) for p in sch_files)
    assert all("/sch/" in p for p in sch_files)


@needs_spice
def test_a_broken_deck_still_fails(empty):
    deck = "bad\nV1 a 0 DC 5\nD1 a 0 NOPE\n.control\nop\nprint v(a)\n.endc\n.end\n"
    out = call(empty, "design.run-spice", text=deck, analysis="deck")   # unknown model
    assert not out["ok"] and out["errors"]


# ---- the tool list ----------------------------------------------------------- #

def test_the_new_tools_are_offered_and_described():
    tools = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    for name in ("design.new-files", "design.update-pcb", "design.search-footprints",
                 "model.sch.set-footprint", "design.board-outline", "design.autoplace",
                 "design.place-group", "design.autoroute", "design.ground-plane"):
        assert len(tools[name]["description"]) > 30
    assert "pin" in tools["design.place-symbol"]["description"]
    prompt = ac.system_prompt(tempfile.gettempdir())
    for name in ("design.new-files", "design.update-pcb", "design.place-group", "1.27"):
        assert name in prompt

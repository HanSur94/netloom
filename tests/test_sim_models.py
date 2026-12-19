"""Schematic simulation: a model for every part before ngspice starts.

Built-in models are wired in automatically, parts without one wait for a
choice per part (ideal stand-in / exclude), and the result says how each
part was handled. Circuits are built through the editor's own commands."""

import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import sim_models  # noqa: E402
import view_commands  # noqa: E402
import view_sim  # noqa: E402
from netloomcore.schematic import document  # noqa: E402

HAVE_TOOLS = bool(shutil.which("ngspice") or os.environ.get("NETLOOM_NGSPICE")) and bool(
    shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="ngspice / kicad-cli missing")
OP = {"type": "op"}


_TEMPS = []


@pytest.fixture(autouse=True)
def _remove_temps():
    yield
    while _TEMPS:
        shutil.rmtree(_TEMPS.pop(), ignore_errors=True)


def circuit(parts, wires):
    """parts: [(lib_id, value)], placed on a grid; wires: [("R1.2", "D1.2")] pin to pin."""
    d = tempfile.mkdtemp(prefix="sim-models-")
    _TEMPS.append(d)
    rel = view_sim.new_schematic(d, {"name": "c", "template": "empty"})["file"]
    path = os.path.join(d, rel)
    cmds = []
    for i, (lib_id, value) in enumerate(parts):
        cmd = {"op": "place-symbol", "lib_id": lib_id, "at": [50.8 + 38.1 * (i % 4), 50.8 + 50.8 * (i // 4)]}
        if value is not None:
            cmd["value"] = value
        cmds.append(cmd)
    view_commands.apply("sch", path, d, cmds)
    for a, b in wires:
        out = ac.execute_tool(d, "model.sch.connect-pins", {"file": rel, "a": a, "b": b},
                              auto_apply_small=True)
        assert out.get("applied"), (a, b, out)
    return d, rel, path


def run(d, rel, **body):
    return view_sim.run_schematic(d, dict({"file": rel, "analysis": OP}, **body))


def raw(path):
    with open(path, "rb") as fh:
        return fh.read()


def net_v(out, path, pin):
    """Operating-point voltage of the net a pin ("D1.2") sits on."""
    ref, number = pin.split(".")
    doc, _ = document.load_document(path)
    net = next(n for n in doc["nets"] if [ref, number] in n["pins"])
    return out["op_nets"][str(net["id"])]


SUPPLY = [("Simulation_SPICE:VDC", "5"), ("power:GND", None)]
DIODE = SUPPLY + [("Device:R", "4.3k"), ("Diode:1N4148", None)]
DIODE_WIRES = [("V1.1", "R1.1"), ("R1.2", "D1.2"), ("D1.1", "V1.2"), ("V1.2", "#PWR01.1")]


# ---- pure pieces ----------------------------------------------------------------- #

def sym(ref, lib_id, value, pins, **extra):
    return dict({"ref": ref, "lib_id": lib_id, "value": value, "unit": 1, "fields": [],
                 "pins": [{"number": n, "name": name, "type": t} for n, name, t in pins]}, **extra)


@pytest.mark.parametrize("lib_id,value,pins,fields,kind", [
    ("Diode:1N4007", "1N4007", [("1", "K", "passive"), ("2", "A", "passive")], {}, "diode"),
    ("Device:LED", "LED", [("1", "K", "passive"), ("2", "A", "passive")], {}, "diode"),
    ("Device:D_Zener", "5V1", [("1", "K", "passive"), ("2", "A", "passive")], {}, "diode"),
    ("Transistor_BJT:BC547", "BC547", [("1", "C", "passive"), ("2", "B", "input"), ("3", "E", "passive")], {}, "npn"),
    ("Transistor_BJT:BC557", "BC557", [], {"Sim.Device": "PNP"}, "pnp"),
    ("Device:Q_PNP", "Q_PNP", [("1", "C", "p"), ("2", "B", "p"), ("3", "E", "p")], {}, "pnp"),
    ("Transistor_FET:IRLML6402", "IRLML6402", [], {"Sim.Device": "PMOS"}, "pmos"),
    ("Transistor_FET:2N7002", "2N7002", [("1", "G", "i"), ("2", "S", "p"), ("3", "D", "p")], {}, "nmos"),
    ("Device:Q_PMOS", "Q_PMOS", [("1", "G", "i"), ("2", "S", "p"), ("3", "D", "p")], {}, "pmos"),
    ("Amplifier_Operational:TL072", "TL072", [("1", "", "output"), ("2", "-", "input"), ("3", "+", "input")], {}, "opamp"),
    ("Regulator_Linear:LM7805_TO220", "LM7805", [], {}, "regulator"),
    ("Isolator:EL817", "EL817", [("1", "", "p"), ("2", "", "p"), ("3", "", "p"), ("4", "", "p")], {}, "optocoupler"),
    ("Connector_Generic:Conn_01x02", "Conn", [("1", "Pin_1", "p"), ("2", "Pin_2", "p")], {}, None),
    ("Timer:NE555P", "NE555P", [("1", "GND", "p"), ("8", "VCC", "p")], {}, None),
])
def test_the_kind_of_a_part_comes_from_its_library_pins_and_sim_device(lib_id, value, pins, fields, kind):
    assert sim_models.kind_of(sym("X1", lib_id, value, pins), fields) == kind


@pytest.mark.parametrize("value,volts", [("AMS1117-3.3", 3.3), ("LM1117-5.0", 5.0), ("LM7805", 5.0),
                                         ("78L12", 12.0), ("MCP1700-3302E", None), ("LM317", None),
                                         ("", None)])
def test_a_regulators_output_voltage_is_read_from_its_value(value, volts):
    assert sim_models.regulator_volts(value) == volts


def test_plan_sorts_native_built_in_and_unmodelled_parts():
    doc = {"symbols": [
        sym("R1", "Device:R", "1k", []), sym("D1", "Diode:1N4148", "1N4148", []),
        sym("D2", "Device:D", "D", []), sym("D3", "Device:LED", "LED", []),
        sym("J1", "Connector_Generic:Conn_01x02", "Conn", []),
        sym("U9", "Timer:NE555P", "NE555P", [], exclude_from_sim=True),
        sym("#PWR01", "power:GND", "GND", []), sym("U1", "Amplifier_Operational:LM358", "LM358", []),
        sym("U1", "Amplifier_Operational:LM358", "LM358", [], unit=2),
        sym("X1", "My:Part", "mine", []), sym("TP1", "Test:Point", "TP", [])]}
    netlist = (".model __D2 D\n.subckt MINE a b\n.ends\nR1 a b 1k\nD1 a b __D1\nD2 a b __D2\n"
               "D3 k a LED\nJ1 __J1\nU1 __U1\nX1 a b MINE\n.end\n")
    got = {p["ref"]: p["status"] for p in sim_models.plan(doc, netlist)}
    assert got == {"R1": "native", "D1": "builtin", "D2": "native", "D3": "unmodelled",
                   "J1": "unmodelled", "U1": "builtin", "X1": "native"}   # TP1 is not in the netlist


def test_options_say_what_is_available_and_why_not():
    led = {"ref": "D3", "value": "LED", "kind": "diode"}
    conn = {"ref": "J1", "value": "Conn", "kind": None}
    reg, reg2 = {"ref": "U2", "value": "LM7805", "kind": "regulator"}, {"ref": "U3", "value": "LM317", "kind": "regulator"}
    by = lambda part: {o["id"]: o for o in sim_models.options(part)}
    assert [o["id"] for o in sim_models.options(led)] == ["standin", "exclude", "generate"]
    assert by(led)["standin"]["available"] and by(led)["exclude"]["available"]
    assert by(led)["generate"] == {"id": "generate", "label": "generate from datasheet",
                                   "available": False, "reason": "fetch the datasheet first"}
    assert not by(conn)["standin"]["available"] and "no ideal stand-in" in by(conn)["standin"]["reason"]
    assert by(reg)["standin"]["available"] and not by(reg2)["standin"]["available"]
    assert "output voltage" in by(reg2)["standin"]["reason"]


# ---- built-in models ---------------------------------------------------------------- #

@needs_tools
def test_a_mapped_diode_runs_with_its_real_model_and_no_extra_parameter():
    d, rel, path = circuit(DIODE, DIODE_WIRES)
    before = raw(path)
    out = run(d, rel, currents=["D1", "R1"])
    assert out["ok"], out["errors"]
    assert "needs_choice" not in out and not any("model" in e.lower() for e in out["errors"])
    assert 0.55 <= net_v(out, path, "D1.2") <= 0.75              # forward drop at about 1 mA (0.60 V here)
    assert out["models"] == {"D1": {"how": "builtin", "model": "D1N4148", "kind": "diode"}}
    assert out["op_refs"]["D1"] == pytest.approx(out["op_refs"]["R1"], rel=1e-6)
    assert 0.9e-3 < out["op_refs"]["R1"] < 1.1e-3
    assert raw(path) == before


@needs_tools
def test_a_mosfet_with_a_q_reference_is_wired_and_can_be_probed():
    d, rel, path = circuit(SUPPLY + [("Device:R", "1k"), ("Transistor_FET:BSS138", None)],
                           [("V1.1", "R1.1"), ("R1.2", "Q1.3"), ("Q1.1", "V1.1"), ("Q1.2", "V1.2"),
                            ("V1.2", "#PWR01.1")])
    out = run(d, rel, currents=["Q1"])
    assert out["ok"], out["errors"]
    assert out["models"]["Q1"] == {"how": "builtin", "model": "MBSS138", "kind": "nmos"}
    assert net_v(out, path, "Q1.3") < 0.5                         # switched on: the drain is low
    assert out["op_refs"]["Q1"] == pytest.approx(5e-3, rel=0.1)
    assert "MQ1 " in out["netlist"]


@needs_tools
def test_an_op_amp_follower_without_supply_pins_assumes_rails_and_says_so():
    d, rel, path = circuit([("Simulation_SPICE:VDC", "2"), ("power:GND", None),
                            ("Amplifier_Operational:LM358", None)],
                           [("V1.1", "U1.3"), ("U1.1", "U1.2"), ("V1.2", "#PWR01.1")])
    out = run(d, rel)
    assert out["ok"], out["errors"]
    assert out["models"]["U1"]["how"] == "builtin" and "15 V assumed" in out["models"]["U1"]["note"]
    assert net_v(out, path, "U1.1") == pytest.approx(2.0, abs=0.01)


# ---- parts without a model ----------------------------------------------------------- #

LED = SUPPLY + [("Device:R", "330"), ("Device:LED", None), ("Connector_Generic:Conn_01x02", None)]
LED_WIRES = [("V1.1", "R1.1"), ("R1.2", "D1.2"), ("D1.1", "V1.2"), ("V1.2", "#PWR01.1"),
             ("J1.1", "V1.1"), ("J1.2", "V1.2")]


@pytest.fixture
def no_ngspice(monkeypatch):
    def boom(*_args, **_kw):
        raise AssertionError("ngspice must not run before every part has a model")
    monkeypatch.setattr(view_sim, "_ngspice", boom)


@needs_tools
def test_parts_without_a_model_ask_for_a_choice_instead_of_running(no_ngspice):
    d, rel, path = circuit(LED, LED_WIRES)
    before = raw(path)
    out = run(d, rel)
    assert out["ran"] is False and out["needs_choice"] is True
    assert "errors" not in out and "log" not in out            # no raw ngspice text
    assert [p["ref"] for p in out["parts"]] == ["D1", "J1"]
    led, conn = out["parts"]
    assert (led["value"], led["lib_id"], led["kind"], led["kind_label"]) == ("LED", "Device:LED", "diode", "diode")
    assert conn["kind"] is None and conn["lib_id"] == "Connector_Generic:Conn_01x02"
    for part in out["parts"]:
        ids = {o["id"]: o for o in part["options"]}
        assert set(ids) == {"standin", "exclude", "generate"} and not ids["generate"]["available"]
    assert {o["id"]: o["available"] for o in led["options"]}["standin"] is True
    assert {o["id"]: o["available"] for o in conn["options"]}["standin"] is False
    assert raw(path) == before


@needs_tools
def test_a_choice_for_only_some_parts_still_does_not_run(no_ngspice):
    d, rel, path = circuit(LED, LED_WIRES)
    before = raw(path)
    out = run(d, rel, choices={"D1": "standin"})
    assert out["needs_choice"] and [p["ref"] for p in out["parts"]] == ["J1"]
    out = run(d, rel, choices={"J1": "exclude"})
    assert out["needs_choice"] and [p["ref"] for p in out["parts"]] == ["D1"]
    out = run(d, rel, choices={"D1": "exclude", "J1": "standin"})    # no stand-in for a connector
    assert out["needs_choice"] and [p["ref"] for p in out["parts"]] == ["J1"]
    assert raw(path) == before                                   # nothing was excluded yet


@needs_tools
@pytest.mark.parametrize("choices,word", [({"D1": "generate"}, "fetch the datasheet first"),
                                          ({"D1": "magic"}, "standin or exclude"),
                                          ("D1", "choices must be")])
def test_bad_choices_are_400_and_do_not_run(no_ngspice, choices, word):
    d, rel, _path = circuit(LED, LED_WIRES)
    with pytest.raises(view_sim.SimError) as exc:
        run(d, rel, choices=choices)
    assert exc.value.code == 400 and word in str(exc.value)


@needs_tools
def test_stand_in_and_exclude_run_and_the_result_says_how_each_part_was_handled():
    d, rel, path = circuit(LED, LED_WIRES)
    before = raw(path)
    out = run(d, rel, choices={"D1": "standin", "J1": "exclude"}, currents=["R1"])
    assert out["ok"], out["errors"]
    assert out["models"] == {"D1": {"how": "standin", "model": "NL_IDEAL_D", "kind": "diode"},
                             "J1": {"how": "excluded"}}
    assert 0.4 < net_v(out, path, "D1.2") < 0.9                  # an ideal diode conducts
    assert out["op_refs"]["R1"] > 5e-3
    # exclude wrote the flag on the part, and only that
    doc, _ = document.load_document(path)
    flags = {s["ref"]: bool(s.get("exclude_from_sim")) for s in doc["symbols"]}
    assert flags["J1"] is True and flags["D1"] is False and raw(path) != before
    # a later run asks only for what is still open; the stand-in was not stored
    again = run(d, rel)
    assert again["needs_choice"] and [p["ref"] for p in again["parts"]] == ["D1"]
    view_commands.apply("sch", path, d, [{"op": "undo"}])        # undoable like any edit
    assert raw(path) == before


@needs_tools
def test_a_stand_in_alone_leaves_the_schematic_untouched():
    d, rel, path = circuit(SUPPLY + [("Device:R", "330"), ("Device:LED", None)], LED_WIRES[:4])
    before = raw(path)
    out = run(d, rel, choices={"D1": "standin"})
    assert out["ok"] and out["models"]["D1"]["how"] == "standin" and raw(path) == before


@needs_tools
def test_a_regulator_stand_in_holds_its_output_voltage():
    d, rel, path = circuit([("Simulation_SPICE:VDC", "9"), ("power:GND", None), ("Device:R", "1k"),
                            ("Regulator_Linear:L7805", None)],
                           [("V1.1", "U1.1"), ("U1.3", "R1.1"), ("R1.2", "V1.2"), ("U1.2", "V1.2"),
                            ("V1.2", "#PWR01.1")])
    first = run(d, rel)
    assert first["needs_choice"] and first["parts"][0]["kind"] == "regulator"
    out = run(d, rel, choices={"U1": "standin"})
    assert out["ok"], out["errors"]
    assert net_v(out, path, "R1.1") == pytest.approx(5.0, abs=0.05)


# ---- circuits that need nothing -------------------------------------------------------- #

@needs_tools
def test_a_circuit_of_native_parts_runs_as_before_with_no_model_section():
    d = tempfile.mkdtemp(prefix="sim-models-")
    _TEMPS.append(d)
    rel = view_sim.new_schematic(d, {"name": "rc", "template": "rc"})["file"]
    out = view_sim.run_schematic(d, {"file": rel, "analysis": {"type": "ac", "fstart": 10, "fstop": 1e6}})
    assert out["ok"] and out["models"] == {} and "needs_choice" not in out
    assert "Netloom" not in out["netlist"]                       # the deck was not touched

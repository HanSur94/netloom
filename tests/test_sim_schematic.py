"""v6 simulation circuits: .kicad_sch -> kicad-cli SPICE netlist -> ngspice,
with probes mapped back to the schematic (view_sim.run_schematic) and the
set-fields edit the inspector uses to change values / source parameters.

Oracles: first-order RC low-pass physics (fc = 1/(2 pi R C), the divider
law, Kirchhoff: the same current through series parts) and byte-identical
files after undo.
"""

import math
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_commands  # noqa: E402
import view_sim  # noqa: E402
from netloomcore.schematic import document  # noqa: E402
from netloomcore import library  # noqa: E402

needs_libs = pytest.mark.skipif(library.find_symbol("Simulation_SPICE:VSIN") is None,
                                reason="KiCad symbol libraries not installed")

HAVE_TOOLS = bool(shutil.which("ngspice") or os.environ.get("NETLOOM_NGSPICE")) and bool(
    shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="ngspice / kicad-cli missing")
FC = 1 / (2 * math.pi * 1e3 * 100e-9)          # the RC template: 1k, 100n


_TEMPS = []


@pytest.fixture(autouse=True)
def _remove_temps():
    yield
    while _TEMPS:
        shutil.rmtree(_TEMPS.pop(), ignore_errors=True)


def project(template="rc"):
    d = tempfile.mkdtemp(prefix="v6-simsch-")
    _TEMPS.append(d)
    out = view_sim.new_schematic(d, {"name": "rc", "template": template})
    return d, out["file"]


def symbol(path, ref):
    doc, _ = document.load_document(path)
    return next(s for s in doc["symbols"] if s["ref"] == ref)


def fields(path, ref):
    return {f["name"]: f["text"] for f in symbol(path, ref)["fields"]}


# ---- pure helpers --------------------------------------------------------- #

def test_spice_net_names_follow_kicad_escaping():
    assert view_sim.spice_net("/out") == "/out"
    assert view_sim.spice_net("Net-(R1-Pad1)") == "net-_r1-pad1_"
    assert view_sim.spice_net("unconnected-(U1-+-Pad1)") == "unconnected-_u1-+-pad1_"


def test_ammeters_split_the_right_terminal():
    deck = ("R1 in out 1k\nC1 out 0 100n\nQ1 c b e __Q1\nV1 in 0 DC 1\n"
            "XU1 a b c opamp\n.end\n")
    out, vectors = view_sim.add_ammeters(deck, ["R1", "Q1", "V1", "XU1", "bad name"])
    lines = out.splitlines()
    # two-terminal parts: pin 2 goes through the probe (+ on the part side)
    assert "R1 in r1__probe 1k" in lines and "vprobe_r1 r1__probe out 0" in lines
    # transistors: the collector, current flowing into the part
    assert "Q1 q1__probe b e __Q1" in lines
    assert "vprobe_q1 c q1__probe 0" in lines
    assert "C1 out 0 100n" in lines and "XU1 a b c opamp" in lines   # untouched
    assert vectors == {"i(vprobe_r1)": "R1", "i(vprobe_q1)": "Q1", "i(v1)": "V1"}


# ---- set-fields ----------------------------------------------------------- #

@needs_libs
def test_set_fields_edit_add_remove_and_undo_is_byte_identical():
    d, rel = project()
    path = os.path.join(d, rel)
    before = open(path, encoding="utf-8").read()
    v1 = symbol(path, "V1")
    assert fields(path, "V1")["Sim.Params"] == "dc=0 ampl=1 f=1k ac=1"   # copied from the library
    view_commands.apply("sch", path, d, [{"op": "set-fields", "uuid": v1["uuid"], "fields": {
        "Sim.Params": "dc=0 ampl=2 f=3k ac=1", "Value": "SIN 2V", "Note": "x"}}])
    f = fields(path, "V1")
    assert f["Sim.Params"] == "dc=0 ampl=2 f=3k ac=1" and f["Value"] == "SIN 2V" and f["Note"] == "x"
    assert next(x for x in symbol(path, "V1")["fields"] if x["name"] == "Note")["hidden"]   # new fields stay hidden
    view_commands.apply("sch", path, d, [{"op": "set-fields", "uuid": v1["uuid"], "fields": {"Note": None}}])
    assert "Note" not in fields(path, "V1")
    view_commands.apply("sch", path, d, [{"op": "undo"}, {"op": "undo"}])
    assert open(path, encoding="utf-8").read() == before


@needs_libs
def test_set_fields_validation():
    d, rel = project()
    path = os.path.join(d, rel)
    uuid = symbol(path, "R1")["uuid"]
    for bad in ({"Reference": "R9"}, {"Value": None}, {}, {"Value": "a\nb"}):
        with pytest.raises(view_commands.CommandError):
            view_commands.apply("sch", path, d, [{"op": "set-fields", "uuid": uuid, "fields": bad}])


@needs_libs
def test_new_schematic_validation():
    d, _ = project()
    for body in ({"name": "../x"}, {"name": ""}, {"name": "ok", "template": "nope"}):
        with pytest.raises(view_sim.SimError):
            view_sim.new_schematic(d, body)
    with pytest.raises(view_sim.SimError) as exc:
        view_sim.new_schematic(d, {"name": "rc"})
    assert exc.value.code == 409
    empty = view_sim.new_schematic(d, {"name": "blank"})["file"]
    doc, _ = document.load_document(os.path.join(d, empty))
    assert doc["symbols"] == [] and doc["wires"] == []


# ---- simulation ------------------------------------------------------------ #

@needs_tools
def test_rc_ac_corner_and_probe_mapping():
    d, rel = project()
    out = view_sim.run_schematic(d, {"file": rel, "analysis": {"type": "ac", "fstart": "10", "fstop": "1Meg", "ppd": 40},
                                     "currents": ["R1"]})
    assert out["ok"], out["errors"]
    by = {t["label"]: t for t in out["traces"]}
    assert set(by) == {"V(in)", "V(out)", "I(R1)", "I(V1)"}          # no ammeter internals
    assert by["V(out)"]["net_name"] == "/out" and by["I(R1)"]["ref"] == "R1"
    xs = out["x"]["values"]
    i = min(range(len(xs)), key=lambda k: abs(math.log(xs[k] / FC)))
    assert by["V(out)"]["values"][i] == pytest.approx(-3.01, abs=0.15)
    # the AC current exists (ngspice alone reports 0 for @r1[i] in AC):
    # |I| = 2 pi f C at low f, 1/R at high f
    i_db = by["I(R1)"]["values"]
    assert i_db[0] == pytest.approx(20 * math.log10(2 * math.pi * xs[0] * 100e-9), abs=0.1)
    assert i_db[-1] == pytest.approx(20 * math.log10(1e-3), abs=0.1)


@needs_tools
def test_tran_series_current_and_live_edit():
    d, rel = project()
    path = os.path.join(d, rel)
    run = lambda: view_sim.run_schematic(d, {"file": rel, "analysis": {"type": "tran", "step": "10u", "stop": "2m"},
                                             "currents": ["R1", "C1", "V1"]})
    out = run()
    by = {t["label"]: t["values"] for t in out["traces"]}
    for a, b, v in zip(by["I(R1)"], by["I(C1)"], by["I(V1)"]):        # one series loop
        assert a == pytest.approx(b, abs=1e-9) and a == pytest.approx(-v, abs=1e-9)
    peak = max(abs(v) for v in by["V(out)"])
    # 3 kHz is past the corner: the output shrinks
    view_commands.apply("sch", path, d, [{"op": "set-fields", "uuid": symbol(path, "V1")["uuid"],
                                          "fields": {"Sim.Params": "dc=0 ampl=1 f=3k ac=1"}}])
    assert max(abs(v) for v in {t["label"]: t["values"] for t in run()["traces"]}["V(out)"]) < peak * 0.8


@needs_tools
def test_operating_point_divider_and_ground_check():
    d, rel = project("empty")
    path = os.path.join(d, rel)
    view_commands.apply("sch", path, d, [
        {"op": "place-symbol", "lib_id": "Simulation_SPICE:VDC", "at": [50.8, 63.5], "value": "5"},
        {"op": "place-symbol", "lib_id": "Device:R", "at": [76.2, 55.88], "value": "3k"},
        {"op": "place-symbol", "lib_id": "Device:R", "at": [76.2, 71.12], "value": "2k"},
        {"op": "add-wire", "points": [[50.8, 58.42], [50.8, 50.8], [76.2, 50.8], [76.2, 52.07]]},
        {"op": "add-wire", "points": [[76.2, 59.69], [76.2, 67.31]]},
        {"op": "add-label", "text": "mid", "at": [76.2, 63.5]},
        {"op": "add-wire", "points": [[76.2, 74.93], [76.2, 81.28], [50.8, 81.28], [50.8, 68.58]]},
    ])
    with pytest.raises(view_sim.SimError) as exc:
        view_sim.run_schematic(d, {"file": rel, "analysis": {"type": "op"}})
    assert "ground" in str(exc.value)
    view_commands.apply("sch", path, d, [{"op": "place-symbol", "lib_id": "power:GND", "at": [50.8, 81.28]}])
    out = view_sim.run_schematic(d, {"file": rel, "analysis": {"type": "op"}, "currents": ["R1", "R2"]})
    assert out["ok"] and out["x"] is None, out["errors"]
    doc, _ = document.load_document(path)
    mid = next(n["id"] for n in doc["nets"] if n["name"] == "/mid")
    assert out["op_nets"][str(mid)] == pytest.approx(2.0, rel=1e-6)    # 5 V * 2k / 5k
    assert out["op_refs"]["R1"] == pytest.approx(1e-3, rel=1e-6)
    assert out["op_refs"]["R2"] == pytest.approx(1e-3, rel=1e-6)

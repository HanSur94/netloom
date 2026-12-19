"""Automatic supplies, ground mapping and the plain-text rail summary of
schematic simulations (view_sim). Everything but the blinker555 run works on
netlist text and hand-made results, so no ngspice / kicad-cli is needed.
"""

import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_sim  # noqa: E402

HAVE_TOOLS = bool(shutil.which("ngspice") or os.environ.get("NETLOOM_NGSPICE")) and bool(
    shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="ngspice / kicad-cli missing")


@pytest.mark.parametrize("name,volts", [
    ("+3V3", 3.3), ("+5V", 5), ("+12V", 12), ("5V", 5), ("3V3", 3.3),
    ("VCC_3V3", 3.3), ("+3v3", 3.3), ("vcc_3v3", 3.3), ("VCC_5V", 5)])
def test_rail_voltage_reads_the_three_patterns(name, volts):
    assert view_sim.rail_voltage(name) == volts


@pytest.mark.parametrize("name", ["VDD", "+5VA", "VBUS", "VCC", "", "+5"])
def test_rail_voltage_does_not_guess(name):
    assert view_sim.rail_voltage(name) is None


NETLIST = "R1 +5V out 1k\nC1 out 0 100n\n.end\n"


def test_each_readable_power_net_gets_one_source_to_ground():
    deck, added, unreadable = view_sim.add_supplies(
        "R1 +5V out 1k\nR2 +3V3 out 1k\nR3 VDD out 1k\n.end\n", ["+5V", "+3V3", "VDD"])
    lines = deck.splitlines()
    assert lines.count("vsupply_1 +5V 0 DC 5") == 1
    assert lines.count("vsupply_2 +3V3 0 DC 3.3") == 1
    assert sum(1 for l in lines if l.lower().startswith("vsupply")) == 2
    assert added == [{"net": "+5V", "volts": 5, "source": "vsupply_1"},
                     {"net": "+3V3", "volts": 3.3, "source": "vsupply_2"}]
    assert unreadable == ["VDD"]
    assert lines[-1] == ".end"


def test_a_placed_source_wins_and_stays_byte_identical():
    text = "V1 +5V 0 DC 5 \nR1 +5V out 1k\n.end\n"
    assert view_sim.add_supplies(text, ["+5V"]) == (text, [], [])


def test_netlist_without_power_nets_is_unchanged():
    assert view_sim.add_supplies(NETLIST, []) == (NETLIST, [], [])


def test_dgnd_is_ground():
    assert "DGND" in view_sim.GROUND_NETS
    assert "AGND" in view_sim.GROUND_NETS and "GNDA" in view_sim.GROUND_NETS


RESULT = {"analysis": "tran", "traces": [
    {"name": "v(+5v)", "unit": "V", "values": [5.0, 5.0, 5.0], "net_name": "+5V", "ref": None},
    {"name": "v(/out)", "unit": "V", "values": [0.0, 1.0, 2.0], "net_name": "/out", "ref": None},
    {"name": "i(vsupply_1)", "unit": "A", "values": [-0.002, -0.004, -0.003], "ref": None},
    {"name": "i(v2)", "unit": "A", "values": [0.1, 0.1, 0.1], "ref": "V2"},
    {"name": "i(vprobe_r1)", "unit": "A", "values": [1, 1, 1], "ref": "R1"}]}
NETLIST_V = "vsupply_1 +5V 0 DC 5\nV2 /out 0 DC 1\nR1 +5V out 1k\n.end\n"


def test_summary_lists_rails_and_source_currents():
    text = view_sim.summarize(RESULT, NETLIST_V, [{"net": "+5V", "volts": 5, "source": "vsupply_1"}], [])
    lines = text.splitlines()
    rail = next(l for l in lines if "+5V" in l and "mean" in l)
    assert "5" in rail and "automatic" in rail
    assert any("/out" in l and "mean 1" in l and "min 0" in l and "max 2" in l for l in lines)
    # source delivering current is positive (ngspice reports the opposite sign)
    assert any("vsupply_1" in l and "0.003" in l and "-" not in l.split("vsupply_1")[1] and "automatic" in l
               for l in lines)
    assert not any("vprobe" in l for l in lines)


def test_summary_names_unreadable_power_nets():
    text = view_sim.summarize({"analysis": "op", "traces": [], "op": {}}, ".end\n", [], ["VDD"])
    assert "VDD" in text and "by hand" in text


def test_summary_of_operating_point():
    res = {"analysis": "op", "traces": [], "op": {"v(+5v)": 5.0, "i(vsupply_1)": -0.005}}
    text = view_sim.summarize(res, "vsupply_1 +5V 0 DC 5\n.end\n",
                              [{"net": "+5V", "volts": 5, "source": "vsupply_1"}], [])
    assert "mean 5" in text and "min 5" in text and "max 5" in text and "0.005" in text


@needs_tools
def test_blinker555_runs_with_the_automatic_supply():
    root = os.path.join(ROOT, "samples", "spice", "blinker555")
    out = view_sim.run_schematic(root, {"file": "blinker555.kicad_sch",
                                        "analysis": {"type": "tran", "step": "100u", "stop": "50m"}})
    assert out["ok"], out["errors"]
    assert "vsupply_1 +5V 0 DC 5" in out["netlist"]
    assert out["auto_sources"][0]["net"] == "+5V"
    line = next(l for l in out["summary"].splitlines() if "+5V" in l and "mean" in l)
    assert "5" in line
    cur = next(l for l in out["summary"].splitlines() if "vsupply_1" in l)
    assert " 0 A" not in cur and "A" in cur


@needs_tools
def test_a_circuit_whose_only_ground_is_dgnd_runs(tmp_path):
    import view_commands
    from netloomcore.schematic import document
    rel = view_sim.new_schematic(str(tmp_path), {"name": "rc", "template": "rc"})["file"]
    path = os.path.join(str(tmp_path), rel)
    doc, _ = document.load_document(path)
    for s in doc["symbols"]:
        if s["ref"].startswith("#PWR"):
            view_commands.apply("sch", path, str(tmp_path), [
                {"op": "set-fields", "uuid": s["uuid"], "fields": {"Value": "DGND"}}])
    out = view_sim.run_schematic(str(tmp_path), {"file": rel, "analysis": {"type": "op"}})
    assert out["ok"], out["errors"]
    assert out["auto_sources"] == [] and out["unreadable_power_nets"] == []

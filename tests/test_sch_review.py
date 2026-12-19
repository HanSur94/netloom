"""Tests for scripts/netloom/sch_review.py (deterministic schematic review).

Circuits for the checks are built in memory as netloomcore-style documents;
samples/rc_led is used for the read-only and CLI tests.

Run: python3 -m pytest tests/test_sch_review.py -q -p no:cacheprovider
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
import sch_review  # noqa: E402

SAMPLE = os.path.join(ROOT, "samples", "rc_led")
SCRIPT = os.path.join(ROOT, "scripts", "netloom", "sch_review.py")
FIELDS = {"check", "ref", "severity", "text", "fix_prompt", "datasheet_checked",
          "file", "items", "net"}


def sym(ref, lib_id, value, pins, power=False):
    """pins: list of (number, electrical type, net name or None)."""
    return {"uuid": "uuid-" + ref, "ref": ref, "lib_id": lib_id, "value": value,
            "power": power,
            "pins": [{"number": n, "name": "", "type": t, "net_name": net,
                      "at": [float(i) * 10, float(sum(map(ord, ref)))]}
                     for i, (n, t, net) in enumerate(pins)]}


def make_doc(symbols, no_connect_pins=()):
    """Assemble a document: nets are derived from the pins' net names."""
    ids = {}
    nets = []
    for s in symbols:
        for p in s["pins"]:
            name = p.pop("net_name")
            if name is None:
                p["net"] = None
                continue
            if name not in ids:
                ids[name] = len(nets)
                nets.append({"id": ids[name], "name": name, "pins": [], "items": []})
            n = nets[ids[name]]
            p["net"] = ids[name]
            n["pins"].append([s["ref"], p["number"]])
            if s["uuid"] not in n["items"]:
                n["items"].append(s["uuid"])
    ncs = []
    for ref, number in no_connect_pins:
        s = next(x for x in symbols if x["ref"] == ref)
        p = next(x for x in s["pins"] if x["number"] == number)
        ncs.append({"uuid": "nc-%s-%s" % (ref, number), "at": list(p["at"])})
    return {"file": "t.kicad_sch", "symbols": symbols, "nets": nets, "no_connects": ncs}


def gnd(n="1"):
    return sym("#PWR" + n, "power:GND", "GND", [("1", "power_in", "GND")], power=True)


def vcc(n="1"):
    return sym("#PWR" + n, "power:+3V3", "+3V3", [("1", "power_in", "+3V3")], power=True)


def flag(net, n="1"):
    return sym("#FLG" + n, "power:PWR_FLAG", "PWR_FLAG", [("1", "power_out", net)],
               power=True)


def cap(ref, a, b):
    return sym(ref, "Device:C", "100n", [("1", "passive", a), ("2", "passive", b)])


def res(ref, a, b):
    return sym(ref, "Device:R", "10k", [("1", "passive", a), ("2", "passive", b)])


def ic(ref="U1", extra=()):
    return sym(ref, "Chip:Foo", "Foo",
               [("1", "power_in", "+3V3"), ("2", "power_in", "GND"),
                ("3", "no_connect", None)] + list(extra))


def kinds(findings, check):
    return [f for f in findings if f["check"] == check]


def assert_shape(findings, file="t.kicad_sch"):
    for f in findings:
        assert FIELDS <= set(f), f
        assert f["severity"] in ("error", "warning")
        assert f["text"]
        assert f["fix_prompt"] and f["ref"] in f["fix_prompt"]
        assert f["datasheet_checked"] is False
        assert f["file"] == file
        assert f["items"] and all(isinstance(i, str) and i for i in f["items"])
        assert not f["ref"].startswith("#")


# --- 1 decoupling -----------------------------------------------------------

def test_decoupling_missing():
    f = sch_review.review_document(make_doc([ic(), vcc(), gnd(), res("R1", "OUT", "GND")]))
    hits = kinds(f, "decoupling")
    assert [h["ref"] for h in hits] == ["U1"]
    assert hits[0]["severity"] == "error"
    assert "uuid-U1" in hits[0]["items"]
    assert_shape(f)


def test_decoupling_present():
    f = sch_review.review_document(
        make_doc([ic(), vcc(), gnd(), cap("C1", "+3V3", "GND"), res("R1", "OUT", "GND")]))
    assert kinds(f, "decoupling") == []


# --- 2 pull-up --------------------------------------------------------------

def test_pullup_missing_on_i2c_net():
    u = ic("U1", [("4", "bidirectional", "SDA")])
    f = sch_review.review_document(make_doc([u, vcc(), gnd(), cap("C1", "+3V3", "GND")]))
    hits = kinds(f, "pullup")
    assert [h["ref"] for h in hits] == ["SDA"]
    assert hits[0]["severity"] == "warning"
    assert_shape(f)


def test_pullup_missing_on_open_drain_pin():
    u = ic("U1", [("4", "open_collector", "ALERT")])
    f = sch_review.review_document(make_doc([u, vcc(), gnd(), cap("C1", "+3V3", "GND")]))
    assert [h["ref"] for h in kinds(f, "pullup")] == ["ALERT"]


def test_pullup_present():
    u = ic("U1", [("4", "bidirectional", "SDA"), ("5", "open_collector", "ALERT")])
    f = sch_review.review_document(make_doc(
        [u, vcc(), gnd(), cap("C1", "+3V3", "GND"),
         res("R1", "SDA", "+3V3"), res("R2", "ALERT", "+3V3")]))
    assert kinds(f, "pullup") == []


# --- 3 floating input -------------------------------------------------------

def floating_ic(net):
    return ic("U1", [("4", "input", net)])


def test_floating_input_unconnected():
    f = sch_review.review_document(
        make_doc([floating_ic(None), vcc(), gnd(), cap("C1", "+3V3", "GND")]))
    hits = kinds(f, "floating_input")
    assert [h["ref"] for h in hits] == ["U1"]
    assert hits[0]["severity"] == "error"
    assert kinds(f, "single_pin_net") == []
    assert_shape(f)


def test_floating_input_alone_on_net_is_one_finding():
    f = sch_review.review_document(
        make_doc([floating_ic("STUB"), vcc(), gnd(), cap("C1", "+3V3", "GND")]))
    assert [h["ref"] for h in kinds(f, "floating_input")] == ["U1"]
    assert kinds(f, "single_pin_net") == []


def test_input_driven_or_tied_is_not_floating():
    u = ic("U1", [("4", "input", "IN"), ("5", "input", "GND")])
    f = sch_review.review_document(make_doc(
        [u, vcc(), gnd(), cap("C1", "+3V3", "GND"), res("R1", "IN", "GND")]))
    assert kinds(f, "floating_input") == []


def test_input_with_no_connect_is_not_floating():
    f = sch_review.review_document(make_doc(
        [floating_ic(None), vcc(), gnd(), cap("C1", "+3V3", "GND")],
        no_connect_pins=[("U1", "4")]))
    assert kinds(f, "floating_input") == []


# --- 4 LED ------------------------------------------------------------------

def led(net_a, net_k):
    return sym("D1", "Device:LED", "LED", [("1", "passive", net_k), ("2", "passive", net_a)])


def test_led_without_resistor():
    u = ic("U1", [("4", "output", "LEDA")])
    f = sch_review.review_document(make_doc(
        [u, vcc(), gnd(), cap("C1", "+3V3", "GND"), led("LEDA", "GND")]))
    hits = kinds(f, "led_resistor")
    assert [h["ref"] for h in hits] == ["D1"]
    assert hits[0]["severity"] == "warning"
    assert_shape(f)


def test_led_with_series_resistor():
    f = sch_review.review_document(make_doc(
        [vcc(), gnd(), res("R1", "+3V3", "LEDA"), led("LEDA", "GND")]))
    assert kinds(f, "led_resistor") == []


# --- 5 regulator caps -------------------------------------------------------

def regulator(ref="U2"):
    return sym(ref, "Regulator_Linear:AMS1117-3.3", "AMS1117-3.3",
               [("1", "power_in", "GND"), ("2", "power_out", "+3V3"),
                ("3", "power_in", "VIN")])


def test_regulator_missing_caps():
    f = sch_review.review_document(make_doc([regulator(), gnd(), res("R1", "VIN", "+3V3")]))
    hits = kinds(f, "regulator_caps")
    assert len(hits) == 2 and {h["ref"] for h in hits} == {"U2"}
    assert {h["severity"] for h in hits} == {"warning"}
    assert kinds(f, "decoupling") == []
    assert_shape(f)


def test_regulator_missing_only_output_cap():
    f = sch_review.review_document(make_doc(
        [regulator(), gnd(), cap("C1", "VIN", "GND"), res("R1", "+3V3", "GND")]))
    hits = kinds(f, "regulator_caps")
    assert len(hits) == 1 and "+3V3" in hits[0]["text"]


def test_regulator_with_caps():
    f = sch_review.review_document(make_doc(
        [regulator(), gnd(), cap("C1", "VIN", "GND"), cap("C2", "+3V3", "GND")]))
    assert kinds(f, "regulator_caps") == []


# --- 6 single-pin nets ------------------------------------------------------

def test_single_pin_net():
    f = sch_review.review_document(make_doc(
        [res("R1", "A", "B"), res("R2", "B", "GND"), gnd()]))
    hits = kinds(f, "single_pin_net")
    assert [h["ref"] for h in hits] == ["A"]
    assert hits[0]["severity"] == "warning"
    assert_shape(f)


def test_connected_nets_have_no_single_pin_finding():
    f = sch_review.review_document(make_doc(
        [res("R1", "A", "B"), res("R2", "B", "A")]))
    assert kinds(f, "single_pin_net") == []


def test_single_pin_net_with_no_connect_is_not_reported():
    f = sch_review.review_document(make_doc(
        [res("R1", "A", "B"), res("R2", "B", "A"), res("R3", "X", "A")],
        no_connect_pins=[("R3", "1")]))
    assert kinds(f, "single_pin_net") == []


# --- power symbols ----------------------------------------------------------

def test_power_symbols_and_flags_are_ignored():
    # a power symbol alone on a net, a PWR_FLAG on a net with one real pin
    doc = make_doc([ic(), vcc(), gnd(), cap("C1", "+3V3", "GND"),
                    sym("#PWR9", "power:+5V", "+5V", [("1", "power_in", "+5V")], power=True),
                    res("R1", "OUT", "FLAGGED"), res("R2", "OUT", "GND"),
                    flag("FLAGGED")])
    f = sch_review.review_document(doc)
    assert [x for x in f if x["ref"].startswith("#")] == []
    assert [x["ref"] for x in kinds(f, "single_pin_net")] == ["FLAGGED"]
    assert kinds(f, "decoupling") == []
    assert_shape(f)


# --- real files -------------------------------------------------------------

def tree_hashes(d):
    out = {}
    for base, _, names in os.walk(d):
        for n in names:
            p = os.path.join(base, n)
            with open(p, "rb") as fh:
                out[os.path.relpath(p, d)] = hashlib.sha256(fh.read()).hexdigest()
    return out


@pytest.mark.parametrize("copy", [False, True])
def test_review_is_read_only(tmp_path, copy):
    proj = SAMPLE
    if copy:
        proj = str(tmp_path / "rc_led")
        shutil.copytree(SAMPLE, proj)
    before = tree_hashes(proj)
    findings = sch_review.review_schematic(os.path.join(proj, "rc_led.kicad_sch"))
    assert isinstance(findings, list)
    assert tree_hashes(proj) == before


def run_cli(*args, tmp_path):
    env = dict(os.environ, NETLOOM_ROOTS=":".join([ROOT, str(tmp_path)]))
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True,
                          text=True, env=env)


@pytest.mark.parametrize("target", ["rc_led.kicad_sch", "rc_led.kicad_pro", ""])
def test_cli_json(tmp_path, target):
    proj = str(tmp_path / "rc_led")
    shutil.copytree(SAMPLE, proj)
    before = tree_hashes(proj)
    p = run_cli(os.path.join(proj, target) if target else proj, "--json", tmp_path=tmp_path)
    assert p.returncode in (0, 5), p.stderr
    data = json.loads(p.stdout)
    assert isinstance(data["findings"], list)
    assert (p.returncode == 5) == bool(data["findings"])
    assert tree_hashes(proj) == before


def test_cli_missing_path(tmp_path):
    p = run_cli(str(tmp_path / "nope.kicad_sch"), "--json", tmp_path=tmp_path)
    assert p.returncode == 2
    assert "Traceback" not in p.stderr
    assert p.stdout.strip() == ""


# --- demos/blinker555 -------------------------------------------------------

DEMO = os.path.join(ROOT, "demos", "blinker555")
DEMO_SCH = os.path.join(DEMO, "blinker555.kicad_sch")
# the defects documented in demos/blinker555/README.md
DEMO_EXPECTED = {("decoupling", "U1"), ("floating_input", "U1"), ("single_pin_net", "/CTRL")}


def test_demo_loads_with_555_timing_parts_and_led():
    from netloomcore.schematic.document import load_document
    doc, _ = load_document(DEMO_SCH)
    by_ref = {s["ref"]: s for s in doc["symbols"]}
    assert {"U1", "R1", "R2", "C1", "R3", "D1"} <= set(by_ref)
    assert "555" in by_ref["U1"]["lib_id"]
    assert "LED" in by_ref["D1"]["lib_id"]


def test_demo_findings_are_exactly_the_documented_defects():
    findings = sch_review.review_schematic(DEMO_SCH)
    assert {(f["check"], f["ref"]) for f in findings} == DEMO_EXPECTED
    assert len(findings) == len(DEMO_EXPECTED)
    assert kinds(findings, "led_resistor") == []
    assert [f for f in findings if f["ref"].startswith("#")] == []
    assert_shape(findings, file="blinker555.kicad_sch")


def test_demo_review_is_read_only(tmp_path):
    proj = str(tmp_path / "blinker555")
    shutil.copytree(DEMO, proj)
    before = tree_hashes(proj)
    sch_review.review_schematic(os.path.join(proj, "blinker555.kicad_sch"))
    assert tree_hashes(proj) == before


def test_demo_cli_json_on_project_directory(tmp_path):
    p = run_cli(DEMO, "--json", tmp_path=tmp_path)
    assert p.returncode == 5, p.stderr
    data = json.loads(p.stdout)
    assert {(f["check"], f["ref"]) for f in data["findings"]} == DEMO_EXPECTED

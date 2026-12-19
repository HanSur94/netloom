#!/usr/bin/env python3
"""Checks for the built-in SPICE models in scripts/netloom/spice_models/.

Every model file needs a licence note in its header; the behaviour checks run
the real ngspice on tiny decks and are skipped with a note without it."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "..", "scripts", "netloom", "spice_models")
MODEL_EXTS = (".lib", ".mod", ".sub")
# pre-existing model, shipped before the licence rule; its bytes must not change
LICENCE_EXEMPT = {"ne555.lib"}

ENGINE_NOTE = "ngspice not found (brew install ngspice); engine-dependent check skipped"

LICENCE_RE = re.compile(
    r"behavioural model written in-house for Netloom"
    r"|\b(MIT|BSD|Apache|GPL|LGPL|CC0|CC-BY|public domain)\b|\blicen[cs]e[: ]",
    re.I)


def have_engine():
    return shutil.which("ngspice") is not None


def header_comment(text):
    """The leading block of '*' comment lines."""
    lines = []
    for line in text.splitlines():
        if line.startswith("*"):
            lines.append(line)
        elif line.strip() or lines:
            break
    return "\n".join(lines)


def licence_problem(text):
    """None when the header carries a licence note, else a message."""
    head = header_comment(text)
    if not head:
        return "no leading comment block"
    if not LICENCE_RE.search(head):
        return "header has no licence note"
    return None


def model_files():
    return sorted(f for f in os.listdir(MODEL_DIR)
                  if f.lower().endswith(MODEL_EXTS))


def model_path(name):
    return os.path.join(MODEL_DIR, name)


class LicenceTest(unittest.TestCase):
    def test_every_model_file_has_a_licence_note(self):
        files = [f for f in model_files() if f not in LICENCE_EXEMPT]
        self.assertGreaterEqual(len(files), 8)
        for name in files:
            with open(model_path(name)) as fh:
                self.assertIsNone(licence_problem(fh.read()), name)

    def test_check_bites_on_header_without_note(self):
        self.assertIsNotNone(licence_problem("* a diode\n.model D1 D\n"))
        self.assertIsNotNone(licence_problem(".model D1 D\n"))
        self.assertIsNotNone(
            licence_problem("* a diode\n.model D1 D\n* written in-house\n"))
        self.assertIsNone(licence_problem(
            "* a diode\n* behavioural model written in-house for Netloom\n.model D1 D\n"))
        self.assertIsNone(licence_problem("* part\n* Licence: MIT\n.model D1 D\n"))

    def test_non_model_files_are_not_walked(self):
        self.assertNotIn("models.json", model_files())
        self.assertIn("ne555.lib", model_files())


def op(model_file, circuit, probes):
    """Run an .op deck with the model included; return ({probe: value}, output)."""
    control = ".control\nop\n%s\n.endc" % "\n".join("print %s" % p for p in probes)
    deck = "* t\n.include %s\n%s\n%s\n.end\n" % (model_path(model_file), circuit, control)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "t.cir")
        with open(path, "w") as fh:
            fh.write(deck)
        proc = subprocess.run(["ngspice", "-b", path], capture_output=True,
                              text=True, timeout=60)
    out = proc.stdout + proc.stderr
    vals = {}
    for m in re.finditer(r"^(\S+)\s*=\s*([-+0-9.eE]+)\s*$", out, re.M):
        vals[m.group(1).lower()] = float(m.group(2))
    return vals, out


def assert_clean(tc, out):
    tc.assertNotRegex(out, r"(?i)\berror\b|unknown model|no such")


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class DiodeTest(unittest.TestCase):
    CASES = {"1n4148.lib": "D1N4148", "1n5819.lib": "D1N5819",
             "led_red.lib": "DLED_RED", "led_green.lib": "DLED_GREEN"}

    def test_conduct_forward_block_reverse(self):
        for f, model in self.CASES.items():
            v, out = op(f, "V1 a 0 DC 5\nR1 a k 1000\nD1 k 0 %s" % model, ["v(k)"])
            assert_clean(self, out)
            forward = (5 - v["v(k)"]) / 1000
            self.assertTrue(1e-3 < forward < 10e-3, (f, forward))
            v, out = op(f, "V1 a 0 DC -5\nR1 a k 1000\nD1 k 0 %s" % model, ["v(k)"])
            assert_clean(self, out)
            reverse = abs(-5 - v["v(k)"]) / 1000
            self.assertLess(reverse, forward * 1e-3, f)

    def test_forward_voltage_ordering(self):
        vf = {}
        for f, model in self.CASES.items():
            v, out = op(f, "I1 0 k DC 2m\nD1 k 0 %s" % model, ["v(k)"])
            assert_clean(self, out)
            vf[f] = v["v(k)"]
        self.assertLess(vf["1n5819.lib"], vf["1n4148.lib"])
        self.assertLess(vf["1n4148.lib"], vf["led_red.lib"])
        self.assertLess(vf["led_red.lib"], vf["led_green.lib"])


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class TransistorTest(unittest.TestCase):
    def test_npn_amplifies(self):
        c = "V1 vcc 0 DC 5\nRc vcc c 1k\nIb 0 b DC 10u\nQ1 c b 0 Q2N3904"
        v, out = op("2n3904.lib", c, ["i(v1)"])
        assert_clean(self, out)
        ic = -v["i(v1)"]
        self.assertGreater(ic, 100 * 10e-6)
        c = "V1 vcc 0 DC 5\nRc vcc c 1k\nRb b 0 1Meg\nQ1 c b 0 Q2N3904"
        v, _ = op("2n3904.lib", c, ["i(v1)"])
        self.assertLess(abs(v["i(v1)"]), 1e-7)

    def test_pnp_amplifies(self):
        # emitter on +5 V, base current drawn out of the base, load to ground
        c = "V1 vcc 0 DC 5\nRc c 0 1k\nIb b 0 DC 10u\nQ1 c b vcc Q2N3906"
        v, out = op("2n3906.lib", c, ["v(c)"])
        assert_clean(self, out)
        self.assertGreater(v["v(c)"] / 1000, 100 * 10e-6)
        c = "V1 vcc 0 DC 5\nRc c 0 1k\nRb b vcc 1Meg\nQ1 c b vcc Q2N3906"
        v, _ = op("2n3906.lib", c, ["v(c)"])
        self.assertLess(abs(v["v(c)"]) / 1000, 1e-7)


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class MosfetTest(unittest.TestCase):
    def test_n_channel_switches(self):
        for f, model in (("bss138.lib", "MBSS138"), ("ao3400.lib", "MAO3400")):
            c = "V1 vdd 0 DC 5\nRl vdd d 1k\nVg g 0 DC %s\nM1 d g 0 0 " + model
            v, out = op(f, c % "5", ["v(d)"])
            assert_clean(self, out)
            self.assertLess(v["v(d)"], 0.5, f)
            v, _ = op(f, c % "0", ["v(d)"])
            self.assertGreater(v["v(d)"], 4.9, f)


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class OpAmpTest(unittest.TestCase):
    # subckt pins: in+ in- vcc vee out
    CASES = {"lm358.lib": "LM358", "opamp.lib": "OPAMP_IDEAL"}

    def test_unity_gain_buffer_follows_input(self):
        for f, sub in self.CASES.items():
            for vin in (0.5, 1.5, 3.0):
                c = ("V1 vcc 0 DC 5\nVin p 0 DC %s\nX1 p out vcc 0 out %s" % (vin, sub))
                v, out = op(f, c, ["v(out)"])
                assert_clean(self, out)
                self.assertAlmostEqual(v["v(out)"], vin, delta=0.03, msg=f)


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class RegulatorTest(unittest.TestCase):
    # subckt pins: vin vout gnd
    def deck(self, vin):
        return "Vin in 0 DC %s\nX1 in out 0 AMS1117_3V3\nRl out 0 100" % vin

    def test_holds_nominal_output(self):
        for vin in (5, 4.6):
            v, out = op("ams1117-3.3.lib", self.deck(vin), ["v(out)"])
            assert_clean(self, out)
            self.assertAlmostEqual(v["v(out)"], 3.3, delta=0.05, msg=vin)

    def test_drops_out_below_nominal(self):
        v, out = op("ams1117-3.3.lib", self.deck(3.0), ["v(out)"])
        assert_clean(self, out)
        self.assertLess(v["v(out)"], 3.0)
        self.assertGreater(v["v(out)"], 1.5)


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class OptocouplerTest(unittest.TestCase):
    # subckt pins: anode cathode collector emitter
    def test_passes_current_only_with_led_current(self):
        c = "V1 vcc 0 DC 5\nRp vcc c 1k\nIf 0 a DC %s\nX1 a 0 c 0 PC817"
        v, out = op("pc817.lib", c % "10m", ["v(c)"])
        assert_clean(self, out)
        self.assertLess(v["v(c)"], 1.0)
        v, out = op("pc817.lib", c % "0", ["v(c)"])
        assert_clean(self, out)
        self.assertGreater(v["v(c)"], 4.9)


def mosfet_entries(kind):
    import json
    with open(model_path("models.json")) as fh:
        entries = json.load(fh)["models"]
    return [e for e in entries if e.get("kind") == kind and e.get("check")]


def rds_on(entry):
    """Rds(on) in ohms at the entry's rated Vgs, from a 10 mV linear-region drop."""
    vgs, vds = float(entry["check"]["vgs"]), 0.01
    if entry["kind"] == "pmos":
        vds = -vds
    c = "Vg g 0 DC %s\nVd d 0 DC %s\nM1 d g 0 0 %s" % (vgs, vds, entry["name"])
    v, out = op(entry["file"], c, ["i(vd)"])
    assert_clean_text(out)
    return abs(vds / v["i(vd)"])


def assert_clean_text(out):
    assert not re.search(r"(?i)\berror\b|unknown model|no such", out), out


NEW_MOSFETS = {"2N7002": "nmos", "SI2302": "nmos", "AO3401": "pmos", "BSS84": "pmos"}
KICAD_HAPPY_MIT = "kicad-happy (MIT License)"


class NewMosfetModelTest(unittest.TestCase):
    def entries(self):
        import json
        with open(model_path("models.json")) as fh:
            by_value = {e["values"][0]: e for e in json.load(fh)["models"]}
        return {v: by_value[v] for v in NEW_MOSFETS}

    def test_entries_are_complete(self):
        for value, e in self.entries().items():
            self.assertEqual(e["kind"], NEW_MOSFETS[value])
            for key in ("values", "lib_ids", "file", "name", "source", "origin"):
                self.assertTrue(e[key], (value, key))
            c = e["check"]
            self.assertEqual(c["tolerance"], 0.2)
            self.assertIn("Rds(on)", c["figure"])
            self.assertGreater(c["value"], 0)

    def test_lib_defines_its_model_and_header(self):
        for value, e in self.entries().items():
            with open(model_path(e["file"])) as fh:
                text = fh.read()
            self.assertRegex(text, r"(?m)^\.model\s+%s\s" % re.escape(e["name"]))
            head = header_comment(text)
            self.assertIn(value, head)
            self.assertIn("behavioural model written in-house for Netloom", head)
            self.assertIn("DC and first-order AC only", head)
            self.assertEqual(KICAD_HAPPY_MIT in head, "kicad-happy" in e["origin"], value)
            if "kicad-happy" not in e["origin"]:
                self.assertIn("datasheet only", e["origin"])

    def test_find_entry_ao3401(self):
        import sys
        sys.path.insert(0, os.path.join(MODEL_DIR, ".."))
        import spice_library
        e = spice_library.find_entry("AO3401")
        self.assertEqual(e["name"], "MAO3401")
        self.assertEqual(e["kind"], "pmos")
        self.assertIn("check", e)


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class MosfetCheckCircuitTest(unittest.TestCase):
    def run_kind(self, kind):
        entries = mosfet_entries(kind)
        self.assertGreaterEqual(len(entries), 2)
        for e in entries:
            c = e["check"]
            measured = rds_on(e)
            self.assertLessEqual(abs(measured - c["value"]), c["tolerance"] * c["value"],
                                 (e["name"], measured, c["value"]))

    def test_nmos_rds_on_matches_datasheet(self):
        self.run_kind("nmos")

    def test_pmos_rds_on_matches_datasheet(self):
        self.run_kind("pmos")


if __name__ == "__main__":
    unittest.main()

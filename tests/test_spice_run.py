#!/usr/bin/env python3
"""Checks for scripts/netloom/spice_run.py (python3 tests/test_spice_run.py or pytest).

Engine-dependent checks run the real ngspice on a tiny RC fixture in a temp
dir; without ngspice they are skipped with a note (never faked)."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import spice_run as sr  # noqa: E402

RC_CIR = """* tiny rc fixture
V1 in 0 DC 0 AC 1 PULSE(0 5 0 1n 1n 10u 20u)
R1 in out 1k
C3 out 0 1n
.tran 100n 20u
.meas tran v_out MAX V(out)
.end
"""

ENGINE_NOTE = "ngspice not found (brew install ngspice); engine-dependent check skipped"


def have_engine():
    return shutil.which("ngspice") is not None


FIXDIR = FIXCIR = None
_SAVED_ROOTS = None
_SAVED_SCRATCH = None


def setUpModule():
    global FIXDIR, FIXCIR, _SAVED_ROOTS, _SAVED_SCRATCH
    _SAVED_ROOTS = os.environ.get("NETLOOM_ROOTS")
    _SAVED_SCRATCH = os.environ.get("NETLOOM_SCRATCH")
    FIXDIR = tempfile.mkdtemp(prefix="spice-run-test-")
    # --want-raw keeps its scratch dir; keep it inside FIXDIR so it goes away too
    os.environ["NETLOOM_SCRATCH"] = os.path.join(FIXDIR, "scratch")
    FIXCIR = os.path.join(FIXDIR, "rc_test.cir")
    with open(FIXCIR, "w") as fh:
        fh.write(RC_CIR)
    # FIXDIR sits under the default $TMPDIR root. Only extend an explicit
    # NETLOOM_ROOTS: setting it from empty would replace the defaults for every
    # test (and subprocess) that runs after this module is imported.
    if _SAVED_ROOTS:
        os.environ["NETLOOM_ROOTS"] = FIXDIR + ":" + _SAVED_ROOTS


def tearDownModule():
    if _SAVED_ROOTS is None:
        os.environ.pop("NETLOOM_ROOTS", None)
    else:
        os.environ["NETLOOM_ROOTS"] = _SAVED_ROOTS
    if _SAVED_SCRATCH is None:
        os.environ.pop("NETLOOM_SCRATCH", None)
    else:
        os.environ["NETLOOM_SCRATCH"] = _SAVED_SCRATCH
    shutil.rmtree(FIXDIR, ignore_errors=True)


def run_cli(*args):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = sr.main([FIXCIR, "--json"] + list(args))
    return rc, json.loads(buf.getvalue())


def run_cli_expect_exit(*args):
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            sr.main([FIXCIR, "--json"] + list(args))
    except SystemExit as exc:
        return exc.code
    raise AssertionError("expected SystemExit for %r" % (args,))


class TestParsing(unittest.TestCase):
    def test_parse_deck_nets_and_components(self):
        comps, nets = sr.parse_deck(RC_CIR)
        self.assertEqual([c["ref"] for c in comps], ["V1", "R1", "C3"])
        self.assertEqual(comps[1]["nodes"], ["in", "out"])
        self.assertEqual(comps[1]["value"], "1k")
        self.assertEqual(comps[2]["value"], "1n")
        self.assertEqual(comps[0]["value"], "DC 0 AC 1 PULSE(0 5 0 1n 1n 10u 20u)")
        self.assertEqual(nets, ["in", "0", "out"])

    def test_suffix_value(self):
        self.assertEqual(sr.suffix_value("2.2k"), 2200.0)
        self.assertAlmostEqual(sr.suffix_value("100n"), 1e-7)
        self.assertEqual(sr.suffix_value("1Meg"), 1e6)
        self.assertEqual(sr.suffix_value("4.7"), 4.7)
        self.assertIsNone(sr.suffix_value("banana"))

    def test_edit_value(self):
        lines = sr.edit_value(RC_CIR.splitlines(), "R1", "2.2k")
        self.assertIn("R1 in out 2.2k", "\n".join(lines))
        self.assertIn("1n", "\n".join(lines))             # other lines untouched
        self.assertIsNone(sr.edit_value(RC_CIR.splitlines(), "ZZ", "1"))

    def test_derive_deck_ac_drops_tran_and_meas(self):
        d = sr.derive_deck(RC_CIR.splitlines(), "ac", ".ac dec 10 1 1e6")
        text = "\n".join(d)
        self.assertNotIn(".tran", text)
        self.assertNotIn(".meas", text)
        self.assertIn(".ac dec 10 1 1e6", text)
        self.assertLess(text.index(".ac"), text.index(".end"))

    def test_derive_deck_tran_keeps_tran(self):
        d = sr.derive_deck(RC_CIR.splitlines(), "tran", None)
        self.assertIn(".tran 100n 20u", "\n".join(d))
        self.assertIn(".meas tran v_out MAX V(out)", "\n".join(d))

    def test_list_nets_needs_no_engine(self):
        rc, p = run_cli("--list-nets")
        self.assertEqual(rc, 0)
        self.assertEqual(p["nets"], ["in", "0", "out"])
        self.assertEqual([c["ref"] for c in p["components"]], ["V1", "R1", "C3"])

    def test_unknown_set_ref_exits_1(self):
        self.assertEqual(run_cli_expect_exit("--set", "ZZ=1"), 1)

    def test_bad_set_syntax_exits_2(self):
        self.assertEqual(run_cli_expect_exit("--set", "R1x2k"), 2)

    def test_sweep_over_cap_exits_2(self):
        self.assertEqual(run_cli_expect_exit("--sweep", "R1=1k:10k:13"), 2)

    def test_sweep_bad_spec_exits_2(self):
        self.assertEqual(run_cli_expect_exit("--sweep", "R1=1k:10k"), 2)


@unittest.skipUnless(have_engine(), ENGINE_NOTE)
class TestEngine(unittest.TestCase):
    def test_tran_run_backward_compatible(self):
        rc, p = run_cli()
        self.assertEqual(rc, 0)
        self.assertEqual(p["returncode"], 0)
        self.assertGreater(p["measures"]["v_out"], 4.0)   # pulsed to 5V
        for key in ("log_path", "errors", "analysis", "parameters",
                    "nets", "components"):
            self.assertIn(key, p)
        self.assertEqual(p["analysis"], "tran")
        self.assertNotIn("raw_path", p)                   # without --want-raw

    def test_set_run_writes_derived_deck(self):
        rc, p = run_cli("--set", "R1=2.2k", "--want-raw")
        self.assertEqual(rc, 0)
        self.assertEqual(p["parameters"], {"R1": "2.2k"})
        derived = os.path.join(FIXDIR, "derived", "rc_test_tran.cir")
        self.assertTrue(os.path.isfile(derived))
        with open(derived) as fh:
            self.assertIn("R1 in out 2.2k", fh.read())
        self.assertTrue(os.path.isfile(p["raw_path"]))
        with open(FIXCIR) as fh:
            self.assertIn("1k", fh.read())      # original untouched

    def test_ac_magnitude_and_phase_per_net(self):
        rc, p = run_cli("--analysis", "ac", "--fstart", "1", "--fstop", "1Meg")
        self.assertEqual(rc, 0)
        ac = p["ac"]
        self.assertEqual(len(ac["frequency"]), 61)        # 6 decades, 10/dec
        for name, series in ac["nets"].items():
            self.assertEqual(len(series["magnitude"]), len(ac["frequency"]))
            self.assertEqual(len(series["phase"]), len(ac["frequency"]))
        out = ac["nets"]["v(out)"]
        self.assertGreater(out["magnitude"][0], out["magnitude"][-1])  # lowpass
        self.assertAlmostEqual(ac["nets"]["v(in)"]["magnitude"][0], 1.0, places=6)

    def test_dc_sweep_reports_points_and_nets(self):
        rc, p = run_cli("--analysis", "dc", "--vsource", "V1",
                        "--vstart", "0", "--vstop", "5", "--vsteps", "6")
        self.assertEqual(rc, 0)
        dc = p["dc"]
        self.assertEqual(dc["sweep"], [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
        self.assertEqual(len(dc["nets"]["v(out)"]), 6)
        self.assertEqual(dc["nets"]["v(in)"], dc["sweep"])  # source follows sweep

    def test_op_reports_operating_point_table(self):
        rc, p = run_cli("--analysis", "op")
        self.assertEqual(rc, 0)
        self.assertIn("out", p["op"])
        self.assertIn("in", p["op"])

    def test_sweep_three_steps(self):
        rc, p = run_cli("--sweep", "R1=1k:3k:3")
        self.assertEqual(rc, 0)
        sw = p["sweep"]
        self.assertEqual(sw["ref"], "R1")
        self.assertEqual([r["value"] for r in sw["results"]],
                         [1000.0, 2000.0, 3000.0])
        for r in sw["results"]:
            self.assertTrue(os.path.isfile(r["raw_path"]), r)
            self.assertIn("measures", r)
        self.assertTrue(os.path.isfile(p["sweep_json_path"]))
        with open(p["sweep_json_path"]) as fh:
            combined = json.load(fh)
        self.assertEqual(combined["sweep"]["steps"], 3)
        self.assertIn("parameters", combined)


if __name__ == "__main__":
    unittest.main(verbosity=2)

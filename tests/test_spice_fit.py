#!/usr/bin/env python3
"""Checks for scripts/netloom/spice_fit.py (python3 tests/test_spice_fit.py or pytest)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "netloom", "spice_fit.py")
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
import spice_fit as sf  # noqa: E402

GOOD = os.path.join(HERE, "fixtures", "spice_fit", "1n4007_vf.json")
BAD = os.path.join(HERE, "fixtures", "spice_fit", "bad_points.json")
ENGINE_NOTE = "ngspice not found (brew install ngspice); engine-dependent check skipped"


def cli(*args):
    p = subprocess.run([sys.executable, SCRIPT] + list(args),
                       capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def load_points(path=GOOD):
    with open(path) as f:
        return json.load(f)["points"]


class FitTests(unittest.TestCase):
    def test_cli_good_fixture(self):
        rc, out, err = cli(GOOD, "--name", "D1N4007")
        self.assertEqual(rc, 0, err)
        res = json.loads(out)
        for k in ("Is", "N", "Rs"):
            self.assertGreater(res[k], 0)
        self.assertTrue(res["model"].startswith(".model D1N4007 D("))
        self.assertLess(res["max_error_v"], sf.MAX_ERROR_V)
        self.assertEqual(len(res["points"]), 6)
        for p in res["points"]:
            self.assertIn("current_a", p)
            self.assertIn("vf_datasheet_v", p)
            self.assertIn("vf_model_v", p)
            self.assertLess(abs(p["vf_model_v"] - p["vf_datasheet_v"]), sf.MAX_ERROR_V)

    def test_limit_is_30mv(self):
        self.assertAlmostEqual(sf.MAX_ERROR_V, 0.030)

    def test_bad_points_refused(self):
        rc, out, err = cli(BAD)
        self.assertNotEqual(rc, 0)
        res = json.loads(out)
        self.assertTrue(res["refused"])
        self.assertGreater(res["max_error_v"], sf.MAX_ERROR_V)
        self.assertIn("current_a", res["worst_point"])
        self.assertNotIn("Traceback", err)

    def test_python_api_matches_cli(self):
        res = sf.fit(load_points(), name="D1N4007", check_ngspice=False)
        _, out, _ = cli(GOOD, "--name", "D1N4007")
        cl = json.loads(out)
        for k in ("Is", "N", "Rs"):
            self.assertAlmostEqual(res[k], cl[k], delta=abs(cl[k]) * 1e-6)
        self.assertEqual(len(res["points"]), len(cl["points"]))
        for a, b in zip(res["points"], cl["points"]):
            self.assertAlmostEqual(a["vf_model_v"], b["vf_model_v"], places=6)

    def test_ngspice_missing_skips(self):
        orig = sf.find_ngspice
        sf.find_ngspice = lambda: None
        try:
            res = sf.fit(load_points(), name="D1N4007")
        finally:
            sf.find_ngspice = orig
        self.assertFalse(res["refused"])
        self.assertEqual(res["ngspice_check"]["status"], "skipped")
        self.assertIn("install ngspice", res["ngspice_check"]["message"])

    @unittest.skipUnless(shutil.which("ngspice"), ENGINE_NOTE)
    def test_ngspice_check_passes(self):
        res = sf.fit(load_points(), name="D1N4007")
        self.assertEqual(res["ngspice_check"]["status"], "passed", res["ngspice_check"])
        self.assertLess(res["ngspice_check"]["max_error_v"], sf.MAX_ERROR_V)


class InputErrorTests(unittest.TestCase):
    def run_payload(self, payload, raw=None):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "in.json")
            with open(p, "w") as f:
                f.write(raw if raw is not None else json.dumps(payload))
            return cli(p)

    def assert_clean_error(self, rc, out, err, word):
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", err)
        self.assertIn(word, (out + err).lower())

    def pts(self, n):
        return {"points": [{"current_a": 0.01 * (i + 1), "vf_v": 0.6 + 0.05 * i}
                           for i in range(n)]}

    def test_too_few(self):
        self.assert_clean_error(*self.run_payload(self.pts(2)), "3")

    def test_too_many(self):
        self.assert_clean_error(*self.run_payload(self.pts(9)), "8")

    def test_non_positive_current(self):
        d = self.pts(4)
        d["points"][1]["current_a"] = 0
        self.assert_clean_error(*self.run_payload(d), "current")

    def test_missing_field(self):
        d = self.pts(4)
        del d["points"][2]["vf_v"]
        self.assert_clean_error(*self.run_payload(d), "vf_v")

    def test_non_numeric(self):
        d = self.pts(4)
        d["points"][2]["vf_v"] = "abc"
        self.assert_clean_error(*self.run_payload(d), "vf_v")

    def test_bad_json(self):
        self.assert_clean_error(*self.run_payload(None, raw="{nope"), "json")

    def test_missing_file(self):
        rc, out, err = cli("/nonexistent/x.json")
        self.assert_clean_error(rc, out, err, "read")


class SeedTests(unittest.TestCase):
    def synth(self, is_a, n, rs, currents):
        import math
        return [{"current_a": i, "vf_v": sf.model_vf(i, math.log(is_a), n, rs)}
                for i in currents]

    def test_rs_estimated_from_top_points(self):
        pts = self.synth(1e-9, 1.8, 2.0, [0.01, 0.03, 0.1, 0.2, 0.3, 0.4])
        self.assertAlmostEqual(sf._estimate_rs(pts), 2.0, delta=0.5)

    def test_grid_seed_is_close_for_high_n(self):
        pts = self.synth(1e-12, 2.4, 1.0, [0.01, 0.03, 0.1, 0.3, 0.5])
        cost, x0 = sf._grid_seed(pts)
        self.assertGreater(x0[1], 1.5)
        self.assertLess(cost, 0.05)

    def test_fit_recovers_large_rs_and_high_n(self):
        for is_a, n, rs in ((1e-9, 1.8, 2.0), (1e-12, 2.4, 1.0)):
            res = sf.fit(self.synth(is_a, n, rs, [0.01, 0.03, 0.1, 0.3, 0.5]),
                         check_ngspice=False)
            self.assertFalse(res["refused"])
            self.assertLess(res["max_error_v"], 0.005)


if __name__ == "__main__":
    unittest.main()

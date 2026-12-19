#!/usr/bin/env python3
"""Checks for tools/gen_spice_models.py: it writes only its four models,
--check names stale files, and nothing under scripts/ depends on it."""
import filecmp
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
GEN = os.path.join(ROOT, "tools", "gen_spice_models.py")
MODEL_DIR = os.path.join(ROOT, "scripts", "netloom", "spice_models")
NEW = {"2n7002.lib", "si2302.lib", "ao3401.lib", "bss84.lib"}


def run(*args):
    return subprocess.run([sys.executable, GEN, *args], capture_output=True, text=True)


def existing_files():
    return sorted(f for f in os.listdir(MODEL_DIR) if f not in NEW)


class GeneratorTest(unittest.TestCase):
    def test_writes_exactly_four_files_and_leaves_others_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            for f in existing_files():
                with open(os.path.join(tmp, f), "w") as fh:
                    fh.write("SENTINEL " + f)
            p = run("--out", tmp)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(set(os.listdir(tmp)), NEW | set(existing_files()))
            for f in existing_files():
                with open(os.path.join(tmp, f)) as fh:
                    self.assertEqual(fh.read(), "SENTINEL " + f)
            for f in NEW:
                self.assertTrue(filecmp.cmp(os.path.join(tmp, f), os.path.join(MODEL_DIR, f),
                                            shallow=False), f)

    def test_check_passes_on_committed_tree(self):
        p = run("--check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_check_names_a_changed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for f in NEW:
                shutil.copy(os.path.join(MODEL_DIR, f), tmp)
            path = os.path.join(tmp, "ao3401.lib")
            with open(path) as fh:
                text = fh.read()
            self.assertIn("Kp=7.8", text)
            with open(path, "w") as fh:
                fh.write(text.replace("Kp=7.8", "Kp=9.9"))
            p = run("--check", "--out", tmp)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("ao3401.lib", p.stdout + p.stderr)
            self.assertNotIn("bss84.lib", p.stdout + p.stderr)

    def test_check_reports_missing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = run("--check", "--out", tmp)
            self.assertNotEqual(p.returncode, 0)
            for f in NEW:
                self.assertIn(f, p.stdout)

    def test_mit_notice_in_generator(self):
        with open(GEN) as fh:
            text = fh.read()
        self.assertIn("kicad-happy (MIT License)", text)
        self.assertIn("Permission is hereby granted", text)

    def test_scripts_do_not_reference_generator(self):
        for base, _, files in os.walk(os.path.join(ROOT, "scripts")):
            for f in files:
                if not f.endswith(".py"):
                    continue
                path = os.path.join(base, f)
                with open(path, encoding="utf-8", errors="replace") as fh:
                    self.assertNotIn("gen_spice_models", fh.read(), path)

    def test_generator_does_not_import_a_simulator(self):
        with open(GEN) as fh:
            text = fh.read()
        for word in ("ngspice", "subprocess", "sim_models"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()

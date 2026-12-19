#!/usr/bin/env python3
"""Checks for the part -> built-in SPICE model lookup (spice_library.py) and its
data file scripts/netloom/spice_models/models.json. No ngspice needed."""
import json
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import spice_library  # noqa: E402

MODEL_DIR = os.path.join(ROOT, "scripts", "netloom", "spice_models")

SHIPPED = [  # (value, lib_id)
    ("1N4148", "Diode:1N4148"),
    ("1N5819", "Diode:1N5819"),
    ("red LED", "Device:LED_Red"),
    ("green LED", "Device:LED_Green"),
    ("2N3904", "Transistor_BJT:2N3904"),
    ("2N3906", "Transistor_BJT:2N3906"),
    ("BSS138", "Transistor_FET:BSS138"),
    ("AO3400", "Transistor_FET:AO3400"),
    ("LM358", "Amplifier_Operational:LM358"),
    ("opamp", "Amplifier_Operational:Generic"),
    ("AMS1117-3.3", "Regulator_Linear:AMS1117-3.3"),
    ("PC817", "Isolator:PC817"),
]


def definitions(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return {m.group(2).lower() for m in
            re.finditer(r"^\s*\.(model|subckt)\s+(\S+)", text, re.I | re.M)}


class LookupTest(unittest.TestCase):
    def test_every_shipped_part_by_value_and_lib_id(self):
        for value, lib_id in SHIPPED:
            by_value = spice_library.find_model(value=value)
            by_lib = spice_library.find_model(lib_id=lib_id)
            self.assertIsNotNone(by_value, value)
            self.assertEqual(by_value, by_lib, value)
            self.assertTrue(os.path.isfile(by_value[0]), value)

    def test_case_and_whitespace(self):
        want = spice_library.find_model(value="2N3904")
        self.assertIsNotNone(want)
        self.assertEqual(spice_library.find_model(value="  2n3904 "), want)
        self.assertEqual(spice_library.find_model(lib_id="transistor_bjt:2n3904"), want)
        self.assertEqual(spice_library.find_model(lib_id=" TRANSISTOR_BJT:2N3904\t"), want)
        self.assertEqual(spice_library.find_model(value="lm358")[1].lower(), "lm358")

    def test_no_match(self):
        for kw in ({"value": "ATmega328P"}, {"lib_id": "ATmega328P"},
                   {"value": "1N4148W"}, {"value": ""}, {"lib_id": ""},
                   {"value": None, "lib_id": None}, {}):
            self.assertIsNone(spice_library.find_model(**kw), kw)

    def test_new_entry_needs_no_code_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "x.lib"), "w") as fh:
                fh.write(".model DXNEW D(Is=1e-14)\n")
            mapping = os.path.join(tmp, "models.json")
            with open(mapping, "w") as fh:
                json.dump({"models": [{"values": ["XNEW1"], "lib_ids": ["Diode:XNEW1"],
                                       "file": "x.lib", "name": "DXNEW"}]}, fh)
            path, name = spice_library.find_model(value="xnew1", mapping=mapping)
            self.assertEqual((path, name), (os.path.join(tmp, "x.lib"), "DXNEW"))
            self.assertEqual(spice_library.find_model(lib_id="diode:xnew1", mapping=mapping),
                             (path, name))
            self.assertIsNone(spice_library.find_model(value="1N4148", mapping=mapping))


class MappingFileTest(unittest.TestCase):
    def test_entries_point_at_real_definitions(self):
        with open(os.path.join(MODEL_DIR, "models.json"), encoding="utf-8") as fh:
            entries = json.load(fh)["models"]
        self.assertGreaterEqual(len(entries), len(SHIPPED))
        for e in entries:
            path = os.path.join(MODEL_DIR, e["file"])
            self.assertTrue(os.path.isfile(path), e["file"])
            self.assertIn(e["name"].lower(), definitions(path), e["name"])


if __name__ == "__main__":
    unittest.main()

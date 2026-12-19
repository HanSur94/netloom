"""board_rules: net classes (.kicad_pro) + the routing subset of .kicad_dru."""

import json
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import board_rules as br  # noqa: E402


_BASE = {}


@pytest.fixture(autouse=True)
def _tmp_base(tmp_path):
    """Helpers that are not fixtures create their folders under the test's tmp_path."""
    _BASE["dir"] = str(tmp_path)
    yield
    _BASE.clear()


def _mkdtemp(prefix="tmp"):
    return tempfile.mkdtemp(prefix=prefix, dir=_BASE["dir"])


def project(dru=""):
    d = _mkdtemp("rules-")
    pro = {
        "net_settings": {
            "classes": [
                {"name": "Default", "clearance": 0.2, "track_width": 0.2,
                 "via_diameter": 0.6, "via_drill": 0.3},
                {"name": "Power", "clearance": 0.35, "track_width": 0.4,
                 "via_diameter": 0.8, "via_drill": 0.4},
            ],
            "netclass_patterns": [
                {"pattern": "LED_*", "netclass": "Power"},
            ],
        }
    }
    with open(os.path.join(d, "x.kicad_pro"), "w", encoding="utf-8") as fh:
        json.dump(pro, fh)
    if dru:
        with open(os.path.join(d, "x.kicad_dru"), "w", encoding="utf-8") as fh:
            fh.write(dru)
    return d


def test_net_classes_and_patterns():
    d = project()
    rs = br.rules_for(d)
    assert rs.class_of("LED_A")["track_width"] == 0.4
    assert rs.class_of("GND")["clearance"] == 0.2
    assert rs.clearance("LED_A") == 0.35


def test_custom_rules_override_and_conditions():
    dru = """(version 1)
(rule "power clearance"
  (constraint clearance (min 0.6))
  (condition "A.NetClass == 'Power'"))
(rule "LED width"
  (constraint track_width (min 0.5))
  (condition "A.NetName == 'LED_A'"))
(rule "bottom outer"
  (constraint clearance (min 0.8))
  (condition "A.Layer == 'B.Cu'"))
(rule "via size"
  (constraint via_diameter (min 0.9))
  (condition "A.Type == 'via'"))
"""
    d = project(dru)
    rs = br.rules_for(d)
    vals = rs.for_net("LED_A")
    assert vals["clearance"] == 0.6          # Power class + override
    assert vals["track_width"] == 0.5        # NetName rule
    # A.Type == 'via' only applies when asking for a via
    vals_track = rs.for_net("LED_A", kind="track")
    vals_via = rs.for_net("LED_A", kind="via")
    assert vals_via["via_diameter"] == 0.9
    assert vals_track["via_diameter"] == 0.8
    assert rs.clearance("LED_A", layer="B.Cu") == 0.8
    assert rs.clearance("LED_A", layer="F.Cu") == 0.6
    assert rs.clearance("GND") == 0.2        # Default class untouched


def test_summary_shape_and_unparsable_rule():
    dru = """(version 1)
(rule "ok"
  (constraint clearance (min 0.5))
  (condition "A.NetName == 'GND'"))
(rule "junk"
  (constraint clearance (min 9))
  (condition "definitely not a condition"))
"""
    d = project(dru)
    doc = {"nets": ["GND", "LED_A", ""]}
    br.attach(d, doc)
    rules = doc["rules"]
    assert rules["defaults"]["class"] == "Default"
    # one per-(net,layer) table; clearance resolves per layer + pair-ready
    assert rules["by_net_layer"]["GND"]["F.Cu"]["clearance"] == 0.5
    assert rules["by_net_layer"]["GND"]["B.Cu"]["clearance"] == 0.5
    assert rules["by_net_layer"]["LED_A"]["F.Cu"]["clearance"] == 0.35
    assert rules["by_net_layer"][""]["F.Cu"]["class"] == "Default"
    assert rules["custom"][0]["name"] == "ok"
    assert rules["sources"] == {"pro": True, "dru": True}
    # dropped rules are recorded, not silent; approx marks the payload
    assert rules["approx"] is True
    assert rules["dropped"] == [{"name": "junk", "reason": "unparsable condition"}]


def test_pair_clearance_is_the_max_of_both_nets():
    d = project()
    # LED_A is class Power (clearance 0.35), GND is Default (0.2)
    assert br.clearance_for(d, "LED_A", "GND") == 0.35
    assert br.clearance_for(d, "GND", "LED_A") == 0.35
    assert br.clearance_for(d, "GND", "GND", kind="via") == 0.2


def test_no_pro_file_degrades_to_defaults():
    d = _mkdtemp("rules-nopro-")
    rs = br.rules_for(d)
    assert rs.class_of("GND")["name"] == "Default"
    assert rs.clearance("GND") == 0.2
    assert rs.dropped == [] and rs.sources == {"pro": False, "dru": False}


def test_unsupported_constraint_is_recorded_not_enforced():
    dru = """(version 1)
(rule "via drill weird"
  (constraint hole_clearance (min 0.1))
  (condition "A.NetName == 'GND'"))
(rule "fine"
  (constraint clearance (min 0.4))
  (condition "A.NetName == 'GND'"))
"""
    d = project(dru)
    rs = br.rules_for(d)
    assert rs.custom[0][0] == "fine"
    assert rs.dropped == [("via drill weird",
                           "unsupported constraints: hole_clearance")]
    assert br.rules_for(d).summary(["GND"])["dropped"] == [
        {"name": "via drill weird",
         "reason": "unsupported constraints: hole_clearance"}]


def test_boolean_conditions():
    t = br.parse_condition("A.NetClass == 'Power' && (A.Layer != 'F.Cu' || A.NetName == 'VCC')")
    assert br.eval_condition(t, {"NetClass": "Power", "Layer": "F.Cu", "NetName": "VCC"})
    assert not br.eval_condition(t, {"NetClass": "Power", "Layer": "F.Cu", "NetName": "X"})
    assert br.eval_condition(t, {"NetClass": "Power", "Layer": "B.Cu", "NetName": "X"})
    assert not br.eval_condition(t, {"NetClass": "Default", "Layer": "B.Cu"})


def test_netclass_assignments_dict():
    d = project()
    pro_path = os.path.join(d, "x.kicad_pro")
    with open(pro_path, encoding="utf-8") as fh:
        pro = json.load(fh)
    pro["net_settings"]["netclass_patterns"] = []
    pro["net_settings"]["netclass_assignments"] = {"VCC": "Power"}
    with open(pro_path, "w", encoding="utf-8") as fh:
        json.dump(pro, fh)
    br._CACHE.pop(os.path.realpath(d), None)
    assert br.rules_for(d).class_of("VCC")["clearance"] == 0.35
    assert br.rules_for(d).class_of("VCC")["track_width"] == 0.4

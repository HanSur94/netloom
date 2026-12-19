"""The stitch fixture: rc_led_zone with its GND pour on F.Cu and B.Cu.

Read as text only, so no KiCad is needed.
"""
import filecmp
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "stitch")
SAMPLE = os.path.join(HERE, "..", "samples", "rc_led_zone")
FILES = ["rc_led_zone.kicad_pcb", "rc_led_zone.kicad_pro",
         "rc_led_zone.kicad_sch", "fp-lib-table", "sym-lib-table"]


def _read(d):
    with open(os.path.join(d, "rc_led_zone.kicad_pcb"), encoding="utf-8") as f:
        return f.read()


def _zones(text):
    """Top-level (zone ...) blocks, by paren matching."""
    out = []
    for m in re.finditer(r"^\t\(zone\n", text, re.M):
        depth, i = 0, m.start() + 1  # skip the tab, start at "("
        while True:
            c = text[i]
            depth += c == "("
            depth -= c == ")"
            i += 1
            if depth == 0:
                break
        out.append(text[m.start():i])
    return out


def _gnd(text):
    return [z for z in _zones(text) if '(net "GND")' in z and "(keepout" not in z]


def _keepout(text):
    return [z for z in _zones(text) if "(keepout" in z]


def test_fixture_has_all_project_files():
    for name in FILES:
        assert os.path.isfile(os.path.join(FIX, name)), name


def test_gnd_zone_covers_both_layers_with_fill():
    gnd = _gnd(_read(FIX))
    assert len(gnd) == 1
    z = gnd[0]
    assert '(layers "F.Cu" "B.Cu")' in z
    fills = re.findall(r'\(filled_polygon\s+\(layer "([^"]+)"\)', z)
    assert set(fills) == {"F.Cu", "B.Cu"}


def test_keepout_matches_sample():
    fix, sam = _keepout(_read(FIX)), _keepout(_read(SAMPLE))
    assert len(fix) == 1 and fix == sam
    assert "(vias not_allowed)" in fix[0]


def test_sample_stays_single_layer():
    z = _gnd(_read(SAMPLE))[0]
    assert '(layer "F.Cu")' in z and "B.Cu" not in z


def test_non_pcb_files_are_copies_of_sample():
    for name in FILES:
        if name.endswith(".kicad_pcb"):
            continue
        assert filecmp.cmp(os.path.join(FIX, name), os.path.join(SAMPLE, name),
                           shallow=False), name

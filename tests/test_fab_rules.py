"""JLCPCB fab-minimum rules written into the project's .kicad_dru."""

import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import board_rules  # noqa: E402
import board_setup as bs  # noqa: E402
import fab_rules  # noqa: E402
import pcb_model  # noqa: E402
import view_api_v1  # noqa: E402

SAMPLE = os.path.join(ROOT, "samples", "rc_led")
PCB = "rc_led.kicad_pcb"
USER_RULE = '(rule "mine"\n  (constraint clearance (min 0.3))\n  (condition "A.NetClass == \'Power\'"))\n'


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    for name in os.listdir(SAMPLE):
        src = os.path.join(SAMPLE, name)
        if os.path.isfile(src) and not name.endswith(".kicad_prl"):
            shutil.copy(src, tmp_path)
    return str(tmp_path)


def dru(proj):
    path = os.path.join(proj, "rc_led.kicad_dru")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def setup(proj, preset, dry=False):
    model = pcb_model.PcbModel(os.path.join(proj, PCB))
    if dry:
        model._dry = True
    return bs.apply(model, {"preset": preset})


def test_text_covers_the_jlcpcb_presets_only():
    for preset in ("jlcpcb-2l", "jlcpcb-4l", "jlcpcb-6l"):
        text = fab_rules.rules_text(preset)
        assert "hole_size" in text and "annular_width" in text and "slot-width" in text
        assert fab_rules.URL in text and "read 20" in text
    assert fab_rules.rules_text("pcbway-2l") is None
    assert fab_rules.rules_text("nope") is None


def test_apply_creates_the_dru_with_a_version_header(proj):
    setup(proj, "jlcpcb-2l")
    text = dru(proj)
    assert text.startswith("(version 1)")
    assert text.count('(rule "netloom-fab-') == 3


def test_a_dry_apply_writes_nothing(proj):
    setup(proj, "jlcpcb-2l", dry=True)
    assert dru(proj) is None


def test_existing_rules_stay_and_reapplying_or_switching_does_not_duplicate(proj):
    original = "(version 1)\n" + USER_RULE
    with open(os.path.join(proj, "rc_led.kicad_dru"), "w", encoding="utf-8") as fh:
        fh.write(original)
    setup(proj, "jlcpcb-2l")
    first = dru(proj)
    assert first.startswith(original)
    setup(proj, "jlcpcb-2l")
    assert dru(proj) == first
    setup(proj, "jlcpcb-4l")
    after = dru(proj)
    assert after.startswith(original)
    assert after.count('(rule "netloom-fab-hole-size"') == 1
    assert "Preset jlcpcb-4l" in after and "Preset jlcpcb-2l" not in after


def test_a_non_jlcpcb_preset_leaves_the_dru_alone(proj):
    setup(proj, "pcbway-2l")
    assert dru(proj) is None


def test_the_merged_file_still_reads_in_board_rules(proj):
    with open(os.path.join(proj, "rc_led.kicad_dru"), "w", encoding="utf-8") as fh:
        fh.write("(version 1)\n" + USER_RULE)
    setup(proj, "jlcpcb-2l")
    rules = board_rules.RuleSet(proj)
    assert [c[0] for c in rules.custom] == ["mine"]
    assert rules.dropped == []


BOARD = """(kicad_pcb
\t(version 20260206)
\t(generator "pcbnew")
\t(generator_version "10.0")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal))
\t(net 0 "")
\t(via (at 100 100) (size 0.6) (drill 0.2) (layers "F.Cu" "B.Cu") (net "A")
\t\t(uuid "11111111-1111-1111-1111-111111111111"))
\t(gr_rect (start 90 90) (end 120 120) (stroke (width 0.05) (type default)) (fill no)
\t\t(layer "Edge.Cuts") (uuid "33333333-3333-3333-3333-333333333333"))
)
"""


def _hole_errors(d, with_rules):
    dru = os.path.join(d, "mini.kicad_dru")
    if with_rules:
        with open(dru, "w", encoding="utf-8") as fh:
            fh.write(fab_rules.merge("", fab_rules.rules_text("jlcpcb-2l")))
    elif os.path.exists(dru):
        os.remove(dru)
    rep = view_api_v1.run_check(d, "pcb", "mini.kicad_pcb")
    return rep, [v for v in rep["violations"] if v["severity"] == "error"]


@pytest.mark.skipif(not shutil.which("kicad-cli"), reason="needs kicad-cli")
def test_kicad_cli_flags_a_via_drill_below_the_fab_minimum(tmp_path):
    d = str(tmp_path)
    with open(os.path.join(d, "mini.kicad_pcb"), "w", encoding="utf-8") as fh:
        fh.write(BOARD)
    # the board's own minimum is lowered so that only the fab rule can object
    with open(os.path.join(d, "mini.kicad_pro"), "w", encoding="utf-8") as fh:
        fh.write('{"board": {"design_settings": {"rules": {"min_through_hole_diameter": 0.1}}}}')
    rep, errs = _hole_errors(d, False)
    assert not errs, rep                     # 0.2 mm drill is fine without the fab rules
    rep, errs = _hole_errors(d, True)
    assert any("netloom-fab-hole-size" in str(v) for v in errs), rep

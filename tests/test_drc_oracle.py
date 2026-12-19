"""kicad-cli DRC oracle for phase 4 routing: the editor's own checks mirror
the board authority. Skipped when kicad-cli is not installed."""

import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_api_v1  # noqa: E402
import view_commands as vc  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli"))
pytestmark = pytest.mark.skipif(not HAVE_CLI, reason="needs kicad-cli")


_TMP_DIRS = []


def _mkdtemp(prefix):
    """mkdtemp whose result is removed after the test, even when it fails."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TMP_DIRS.append(d)
    return d


@pytest.fixture(autouse=True)
def _remove_tmp_dirs():
    yield
    while _TMP_DIRS:
        shutil.rmtree(_TMP_DIRS.pop(), ignore_errors=True)


def project():
    d = _mkdtemp("drc-oracle-")
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d, os.path.join(d, "rc_led.kicad_pcb")


def errors(rep):
    return [v for v in rep["violations"] if v["severity"] == "error"]


def test_baseline_board_is_drc_clean():
    d, _pcb = project()
    rep = view_api_v1.run_check(d, "pcb", "rc_led.kicad_pcb")
    assert errors(rep) == []  # the sample is the compliant fixture


MINI_BOARD = """(kicad_pcb
\t(version 20260206)
\t(generator "pcbnew")
\t(generator_version "10.0")
\t(general
\t\t(thickness 1.6)
\t\t(legacy_teardrops no)
\t)
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t)
\t(net 0 "")
\t(segment
\t\t(start 100 100)
\t\t(end 110 100)
\t\t(width 0.3)
\t\t(layer "F.Cu")
\t\t(net "A")
\t\t(uuid "11111111-1111-1111-1111-111111111111")
\t)
\t(gr_rect
\t\t(start 90 90)
\t\t(end 120 120)
\t\t(stroke (width 0.05) (type default))
\t\t(fill no)
\t\t(layer "Edge.Cuts")
\t\t(uuid "33333333-3333-3333-3333-333333333333")
\t)
)
"""


def test_forced_clearance_violation_is_flagged_by_kicad_cli():
    """Server refusal and kicad-cli DRC agree on a 0.05 mm near-miss.

    Minimal fixture board, not rc_led: kicad-cli's loader merged added
    segments into a neighbour's net inside the rc_led geometry (empirical:
    a GND track parallel to +3V3 resolved as +3V3 up to ~1 mm away), which
    hid the violation from DRC. The minimal board flags a 0.05 mm gap as a
    clearance error, so server and DRC are compared there.
    """
    d = _mkdtemp("drc-mini-")
    pcb = os.path.join(d, "mini.kicad_pcb")
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(MINI_BOARD)
    # B track 0.05 mm from A (both 0.3 wide, default clearance 0.2):
    # refused without force, flagged by kicad-cli after a forced write
    with pytest.raises(vc.CommandError, match="clearance violation"):
        vc.apply("pcb", pcb, d, [{"op": "add-track",
                                  "points": [[100, 100.35], [110, 100.35]],
                                  "width": 0.3, "layer": "F.Cu", "net": "B"}])
    vc.apply("pcb", pcb, d, [{"op": "add-track",
                              "points": [[100, 100.35], [110, 100.35]],
                              "width": 0.3, "layer": "F.Cu", "net": "B",
                              "force": True}])
    rep = view_api_v1.run_check(d, "pcb", "mini.kicad_pcb")
    kinds = {v["type"] for v in errors(rep)}
    assert "clearance" in kinds, "kicad-cli must flag the forced violation"


def test_committed_detour_is_drc_clean():
    """A route that detours around the GND wall commits without clearance
    errors — the walkaround output must survive the board authority."""
    d, pcb = project()
    # detour corridor between the GND walls: down from D1 pad 2, then right
    vc.apply("pcb", pcb, d, [{"op": "add-track",
                              "points": [[111.9375, 113.0], [111.9375, 115.0],
                                         [112.5, 115.0]],
                              "width": 0.3, "layer": "F.Cu", "net": "LED_A"}])
    rep = view_api_v1.run_check(d, "pcb", "rc_led.kicad_pcb")
    kinds = {v["type"] for v in errors(rep)}
    assert "clearance" not in kinds

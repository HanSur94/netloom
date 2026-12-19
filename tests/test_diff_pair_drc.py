"""End to end: the pair rules Netloom writes into <board>.kicad_dru are understood by kicad-cli DRC."""

import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import view_outline  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "usb_pair")
PCB = "usb_pair.kicad_pcb"
WIDTH, GAP = 0.2, 0.15                 # the USB net class
HALF = (WIDTH + GAP) / 2               # pair centre line to track centre
PAD_OFF = 0.4                          # pad centre to pair centre line, on both footprints
PAIR_TYPES = ("diff_pair", "skew")     # matched as substrings: the names differ a little between versions
CENTRE = [(100, 100), (100, 98), (127, 98), (127, 102), (130, 102), (130, 100)]   # connector -> IC, y grows down


def unit_left(a, b):
    """Unit normal to the left of the axis-parallel direction a -> b (screen coordinates)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = abs(dx) + abs(dy)
    return dy / length, -dx / length


def track_path(side):
    """Corners of one track, `side` * HALF to the left of the travel direction (+1 = D+, -1 = D-), pad to pad."""
    pts = []
    for i, (x, y) in enumerate(CENTRE):
        normals = []
        if i > 0:
            normals.append(unit_left(CENTRE[i - 1], (x, y)))
        if i < len(CENTRE) - 1:
            normals.append(unit_left((x, y), CENTRE[i + 1]))
        pts.append((x + side * HALF * sum(n[0] for n in normals), y + side * HALF * sum(n[1] for n in normals)))
    flare = PAD_OFF - HALF             # the track runs 45 degrees from the pad onto the pair
    return ([(CENTRE[0][0] - side * PAD_OFF, CENTRE[0][1]), (pts[0][0], pts[0][1] - flare)] + pts[1:-1]
            + [(pts[-1][0], pts[-1][1] + flare), (CENTRE[-1][0] - side * PAD_OFF, CENTRE[-1][1])])


def segments(net, path, tag):
    """`net` is the number in the board's net table (KiCad 9 writes tracks by number)."""
    return "".join(
        '\t(segment (start %.4f %.4f) (end %.4f %.4f) (width %s) (layer "F.Cu") (net %d) '
        '(uuid "33333333-0000-4000-8000-%s%011d"))\n' % (a[0], a[1], b[0], b[1], WIDTH, net, tag, n)
        for n, (a, b) in enumerate(zip(path, path[1:])))


def routed_project(tmp_path, name, detour=0.0, nets=("USB_D+", "USB_D-")):
    """Copy of the fixture with USB_D confirmed through the setup patch and both nets routed pad to pad."""
    root = str(tmp_path / name)
    shutil.copytree(FIXTURE, root)
    path = os.path.join(root, PCB)
    if nets != ("USB_D+", "USB_D-"):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for old, new in zip(("USB_D+", "USB_D-"), nets):
            text = text.replace('"%s"' % old, '"%s"' % new)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
    view_outline.setup_post({"file": PCB, "patch": {"pairs": [{"base": "USB_D"}]}}, root)
    plus, minus = track_path(+1), track_path(-1)
    if detour:                         # D- bulges away from D+ and back: `detour` mm more copper
        x, y = minus[2]
        assert x > 100 and abs(y - (98 + HALF)) < 1e-9
        minus[3:3] = [(105, y), (105, y + detour / 2), (106, y + detour / 2), (106, y)]
    with open(path, encoding="utf-8") as fh:
        text = fh.read().rstrip()
    assert text.endswith(")")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text[:-1] + segments(1, plus, "a") + segments(2, minus, "b") + ")\n")
    return root


def pair_violations(root):
    """Types of the diff-pair gap / uncoupled / skew violations in the kicad-cli DRC JSON report."""
    report = os.path.join(root, "drc.json")
    proc = subprocess.run([common.kicad_cli(None), "pcb", "drc", "--format", "json", "--severity-all",
                           "--output", report, os.path.join(root, PCB)],
                          capture_output=True, text=True, timeout=180)
    assert os.path.isfile(report), proc.stdout + proc.stderr
    with open(report, encoding="utf-8") as fh:
        data = json.load(fh)
    return [v["type"] for v in data["violations"] if any(t in v["type"] for t in PAIR_TYPES)]


@needs_cli
def test_a_coupled_pair_passes_the_written_rule(tmp_path):
    root = routed_project(tmp_path, "good")
    with open(os.path.join(root, "usb_pair.kicad_dru"), encoding="utf-8") as fh:
        assert "A.inDiffPair('USB_D')" in fh.read()
    assert pair_violations(root) == []


@needs_cli
def test_a_pair_with_one_track_three_mm_longer_violates_the_skew_rule(tmp_path):
    root = routed_project(tmp_path, "skewed", detour=3.0)
    assert any("skew" in t for t in pair_violations(root))


@needs_cli
def test_p_n_named_nets_get_a_working_rule_too(tmp_path):
    nets = ("USB_D_P", "USB_D_N")
    assert pair_violations(routed_project(tmp_path, "good_pn", nets=nets)) == []
    skewed = routed_project(tmp_path, "skewed_pn", detour=3.0, nets=nets)
    with open(os.path.join(skewed, "usb_pair.kicad_dru"), encoding="utf-8") as fh:
        assert "A.inDiffPair('USB_D_')" in fh.read()
    assert any("skew" in t for t in pair_violations(skewed))

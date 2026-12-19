"""KiCad 5 footprints (easyeda2kicad output) get start/mid/end arcs on load.

A legacy `(fp_arc (start CENTRE) (end START) (angle DEG))` copied unchanged into a
board stops kicad-cli from loading it ("Expecting 'mid'"), which broke DRC, renders
and fab export for a whole project.
"""

import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import board_sync  # noqa: E402
from netloomcore import footprints  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402

# trimmed from easyeda2kicad's Kailh-style hot-swap socket (LCSC C49352235)
LEGACY = """(module easyeda2kicad:TH_L10.9-W5.9-CPG151101S11-2 (layer F.Cu) (tedit 5DC5F6A4)
	(attr smd)
	(fp_text reference REF** (at 0.000 -5.270) (layer F.SilkS)
		(effects (font (size 1 1) (thickness 0.15)))
	)
	(fp_arc (start 0.18 -2.94) (end 0.18 -1.05) (angle 90.00) (layer F.SilkS) (width 0.25))
	(fp_line (start -5.45 -2.95) (end -5.45 2.95) (layer F.CrtYd) (width 0.05))
	(pad 1 smd rect (at -3.17 -1.27) (size 2.5 2.5) (layers F.Cu F.Paste F.Mask))
	(pad 2 smd custom (at 3.17 1.27) (size 1 1) (layers F.Cu F.Paste F.Mask)
		(primitives (gr_arc (start 0 0) (end 1 0) (angle -90) (width 0.2)))
	)
)
"""


def _lib(tmp_path):
    proj = tmp_path / "proj"
    pretty = proj / "local-parts" / "parts.pretty"
    pretty.mkdir(parents=True)
    (pretty / "SOCKET.kicad_mod").write_text(LEGACY)
    (proj / "fp-lib-table").write_text(
        '(fp_lib_table\n\t(version 7)\n\t(lib (name "parts")(type "KiCad")'
        '(uri "${KIPRJMOD}/local-parts/parts.pretty")(options "")(descr ""))\n)\n')
    return str(proj)


def _arcs(node):
    out = []
    for kid in node:
        if isinstance(kid, ks.Node):
            if kid.head in ("fp_arc", "gr_arc"):
                out.append(kid)
            out += _arcs(kid)
    return out


def _xy(arc, head):
    return tuple(float(v) for v in ks.values(arc, head))


def test_arc_points_match_kicad_cli_fp_upgrade():
    # `kicad-cli fp upgrade` (KiCad 10) on the socket above writes exactly these
    start, mid, end = footprints._arc_points((0.18, -2.94), (0.18, -1.05), 90.0)
    assert start == pytest.approx((0.18, -1.05))
    assert mid == pytest.approx((-1.156432, -1.603568), abs=1e-6)
    assert end == pytest.approx((-1.71, -2.94), abs=1e-9)


def test_load_converts_legacy_arcs_including_pad_primitives(tmp_path):
    node = footprints.load("parts:SOCKET", _lib(tmp_path))
    arcs = _arcs(node)
    assert len(arcs) == 2
    for arc in arcs:
        assert ks.child(arc, "angle") is None
        assert len(ks.values(arc, "mid")) == 2
    fp_arc = next(a for a in arcs if a.head == "fp_arc")
    assert _xy(fp_arc, "start") == (0.18, -1.05)
    assert _xy(fp_arc, "mid") == pytest.approx((-1.156432, -1.603568))
    assert _xy(fp_arc, "end") == pytest.approx((-1.71, -2.94))
    assert ks.value(fp_arc, "layer") == "F.SilkS"          # the rest is kept
    pad_arc = next(a for a in arcs if a.head == "gr_arc")   # -90: the other way round
    assert _xy(pad_arc, "end") == pytest.approx((0, -1))


def test_modern_arcs_are_left_alone():
    node = ks.parse("(footprint x (fp_arc (start 1 0) (mid 0.7071 0.7071) (end 0 1)"
                    " (layer F.SilkS)))")
    before = ks.dumps(node)
    assert footprints.modern_arcs(node) == 0
    assert ks.dumps(node) == before


def test_footprint_placed_from_a_legacy_library_has_no_legacy_arcs(tmp_path):
    node = board_sync._from_library("parts:SOCKET", _lib(tmp_path),
                                    "00000000-0000-0000-0000-000000000001", (100, 100))
    text = ks.dumps(node)
    assert "(angle" not in text
    assert "(mid" in text


def test_drc_wrapper_keeps_kicad_cli_reason(tmp_path, monkeypatch):
    proj = os.path.realpath(tmp_path)
    stderr = ('{"error": {"code": "tool_error", "message": "DRC report was not produced",'
              ' "stderr_tail": "Failed to load board: Expecting \'mid\' in \'b.kicad_pcb\','
              ' line 4175, offset 5."}}')
    monkeypatch.setattr(agent_core.ev, "build_run_argv",
                        lambda tool, d, board=None: [sys.executable, os.path.join(d, "b.kicad_pcb")])
    monkeypatch.setattr(agent_core.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", stderr))
    res = agent_core._run_check(proj, "run.kicad_drc", {})
    assert res["ok"] is False
    assert res["error"] == "DRC report was not produced"
    assert "Expecting 'mid'" in res["detail"] and "line 4175" in res["detail"]

"""gerber_svg: fab output folder -> one SVG per layer in the outline's frame."""

import builtins
import importlib
import json
import os
import re
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import gerber_svg as gs  # noqa: E402

try:
    import gerbonara  # noqa: F401
except ImportError:
    gerbonara = None

needs_gerbonara = pytest.mark.skipif(
    gerbonara is None, reason="gerbonara not installed (pip install -r requirements-gerber.txt)")

FAB = os.path.join(ROOT, "demos", "rc_led-loop", "fab")
FAB_LAYERS = ["F.Cu", "B.Cu", "F.Mask", "B.Mask", "F.SilkS", "B.SilkS",
              "F.Paste", "B.Paste", "Edge.Cuts"]
HINT = ("Gerber view needs the optional gerbonara package: "
        "pip install -r requirements-gerber.txt")


def block_gerbonara(monkeypatch):
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "gerbonara" or name.startswith("gerbonara."):
            raise ImportError("No module named 'gerbonara'")
        return real(name, *a, **k)

    for mod in [m for m in sys.modules if m == "gerbonara" or m.startswith("gerbonara.")]:
        monkeypatch.delitem(sys.modules, mod)
    monkeypatch.setattr(builtins, "__import__", fake)


# ---- layer selection (no gerbonara needed) ---------------------------------

def test_select_layers_orders_inner_copper_and_drops_the_rest():
    names = ["p-B_Cu.gbl", "p-In10_Cu.g10", "p-In2_Cu.g3", "p-F_Cu.gtl", "p-Edge_Cuts.gm1",
             "p-F_Silkscreen.gto", "p-B_Paste.gbp", "p-F_Mask.gts",
             "p-User_1.gbr", "p-User_Comments.gbr", "p-User_Eco1.gbr", "p-User_Drawings.gbr",
             "p-Margin.gbr", "p-F_Adhesive.gta", "p-F_Courtyard.gbr", "p-B_Fab.gbr",
             "p-job.gbrjob", "p-In1_Cu.g2"]
    got = [layer for layer, _ in gs.select_layers(names)]
    assert got == ["F.Cu", "In1.Cu", "In2.Cu", "In10.Cu", "B.Cu",
                   "F.Mask", "F.SilkS", "B.Paste", "Edge.Cuts"]


def test_select_layers_handles_hyphens_in_project_name():
    assert gs.select_layers(["my-board-F_Cu.gtl"]) == [("F.Cu", "my-board-F_Cu.gtl")]


def test_demo_folder_selection():
    names = os.listdir(os.path.join(FAB, "gerbers"))
    assert [layer for layer, _ in gs.select_layers(names)] == FAB_LAYERS


# ---- missing package (always runs) ------------------------------------------

def test_import_and_selection_work_without_gerbonara(monkeypatch):
    block_gerbonara(monkeypatch)
    monkeypatch.delitem(sys.modules, "gerber_svg")
    mod = importlib.import_module("gerber_svg")
    assert mod.select_layers(["a-F_Cu.gtl"]) == [("F.Cu", "a-F_Cu.gtl")]


def test_cli_without_gerbonara_exits_nonzero_with_hint(monkeypatch, capsys, tmp_path):
    block_gerbonara(monkeypatch)
    with pytest.raises(SystemExit) as e:
        gs.main([FAB, "-o", str(tmp_path / "out"), "--json"])
    assert e.value.code != 0
    assert HINT in capsys.readouterr().err


# ---- rendering the demo fixture ---------------------------------------------

@needs_gerbonara
def test_cli_renders_demo_layers_in_one_frame(tmp_path, capsys):
    out = tmp_path / "out"
    assert gs.main([FAB, "-o", str(out), "--json"]) == 0
    entries = json.loads(capsys.readouterr().out)["layers"]
    assert [e["layer"] for e in entries] == FAB_LAYERS + ["Drill"]
    assert entries[-1]["source"] == "rc_led.drl"
    for e in entries:
        assert (out / e["file"]).is_file()
        assert e["bounds"] == entries[0]["bounds"]
    edge = next(e for e in entries if e["layer"] == "Edge.Cuts")
    for got, want in zip(edge["bounds"], (100, 100, 130, 118)):
        assert abs(got - want) <= 0.05


@needs_gerbonara
def test_every_svg_uses_the_outline_frame(tmp_path):
    out = tmp_path / "out"
    result = gs.render(FAB, str(out))
    frames = set()
    for e in result["layers"]:
        text = (out / e["file"]).read_text()
        frames.add(re.search(r'width="([^"]+)" height="([^"]+)" viewBox="([^"]+)"', text).groups())
    assert len(frames) == 1
    w, h, _ = next(iter(frames))
    assert (float(w[:-2]), float(h[:-2])) == pytest.approx((30, 18), abs=0.05)


@needs_gerbonara
def test_aux_origin_is_added_back(tmp_path):
    fab = tmp_path / "board" / "fab"
    os.makedirs(fab)
    shutil.copytree(os.path.join(FAB, "gerbers"), fab / "gerbers")
    (tmp_path / "board" / "b.kicad_pcb").write_text(
        "(kicad_pcb (setup (aux_axis_origin 100 118)))")
    x0, y0, x1, y1 = gs.render(str(fab), str(tmp_path / "out"))["frame"]
    # the copied Gerbers hold absolute coordinates; the point is the offset arithmetic
    assert (x0, x1) == pytest.approx((200, 230), abs=0.05)
    assert (y0, y1) == pytest.approx((218, 236), abs=0.05)


@needs_gerbonara
def test_folder_without_outline_fails(tmp_path, capsys):
    os.makedirs(tmp_path / "fab" / "gerbers")
    with pytest.raises(SystemExit) as e:
        gs.main([str(tmp_path / "fab"), "-o", str(tmp_path / "o")])
    assert e.value.code != 0
    assert "Edge.Cuts" in capsys.readouterr().err

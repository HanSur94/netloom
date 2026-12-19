"""fab_layers: the one definition of which Gerber layers a board gets."""

import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import common  # noqa: E402
import fab_layers  # noqa: E402
import kicad_fab  # noqa: E402

STD = ["F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]

# The board lists every layer, as KiCad does, including the ones a fab ignores.
LAYERS_2 = ['(0 "F.Cu" signal)', '(2 "B.Cu" signal)', '(9 "F.Adhes" user)',
            '(5 "F.SilkS" user)', '(1 "F.Mask" user)', '(25 "Edge.Cuts" user)',
            '(35 "F.Fab" user)', '(39 "User.1" user)', '(41 "Eco1.User" user)']
LAYERS_4 = LAYERS_2[:1] + ['(4 "In1.Cu" signal)', '(6 "In2.Cu" signal)'] + LAYERS_2[1:]


def write_board(tmp_path, layers):
    p = tmp_path / "b.kicad_pcb"
    p.write_text("(kicad_pcb (version 20240108)\n  (layers\n    %s\n  )\n)\n"
                 % "\n    ".join(layers))
    return str(p)


def test_two_layer_board(tmp_path):
    got = fab_layers.fab_layers(write_board(tmp_path, LAYERS_2))
    assert sorted(got.split(",")) == sorted(["F.Cu", "B.Cu"] + STD)


def test_four_layer_board(tmp_path):
    got = fab_layers.fab_layers(write_board(tmp_path, LAYERS_4))
    assert sorted(got.split(",")) == sorted(["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"] + STD)
    assert got.split(",")[:4] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]


def test_kicad_fab_passes_layers(monkeypatch, tmp_path):
    pcb = write_board(tmp_path, LAYERS_4)
    calls = []

    def fake_run(cmd, timeout=120, **_kw):
        calls.append(list(cmd))
        open(os.path.join(cmd[cmd.index("--output") + 1], "x.gbrjob"), "w").close()
        return types.SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr(common, "run", fake_run)
    monkeypatch.setattr(common, "kicad_cli", lambda explicit=None: "KCLI")
    monkeypatch.setenv("NETLOOM_ROOTS", str(tmp_path))
    kicad_fab.main([pcb, "-o", str(tmp_path / "out"), "--steps", "gerbers"])
    cmd = calls[0]
    assert cmd[cmd.index("--layers") + 1] == fab_layers.fab_layers(pcb)


def test_agent_export_matches_kicad_fab_and_honours_explicit(monkeypatch, tmp_path):
    pcb = write_board(tmp_path, LAYERS_4)
    calls = []

    def fake_run(cmd, *_a, **_k):
        calls.append(cmd)
        open(os.path.join(cmd[cmd.index("-o") + 1], "x.gtl"), "w").close()

    monkeypatch.setattr(agent_core, "_kicad_cli", lambda: "KCLI")
    monkeypatch.setattr(agent_core, "_run_cmd", fake_run)
    args = {"file": "b.kicad_pcb", "steps": ["gerbers"]}
    agent_core._export_fab(str(tmp_path), args)
    assert calls[-1][calls[-1].index("--layers") + 1] == fab_layers.fab_layers(pcb)
    agent_core._export_fab(str(tmp_path), dict(args, layers="F.Cu,Edge.Cuts"))
    assert calls[-1][calls[-1].index("--layers") + 1] == "F.Cu,Edge.Cuts"


LAYERS_6 = LAYERS_2[:1] + ['(4 "In1.Cu" signal)', '(6 "In2.Cu" signal)', '(8 "In3.Cu" signal)',
                           '(10 "In4.Cu" signal)'] + LAYERS_2[1:]


def test_six_layer_board(tmp_path):
    six = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    got = fab_layers.fab_layers(write_board(tmp_path, LAYERS_6))
    assert sorted(got.split(",")) == sorted(six + STD)
    assert got.split(",")[:6] == six

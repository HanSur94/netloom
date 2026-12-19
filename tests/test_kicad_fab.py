"""kicad_fab: Gerber/drill export aligns to the board's aux origin.
Argument tests intercept common.run (no kicad-cli needed); the export tests
are skipped when kicad-cli is not installed."""

import json
import os
import re
import shutil
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import fab_layers  # noqa: E402
import kicad_fab  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="needs kicad-cli")

BOARD = "(kicad_pcb (version 20240108)\n  (general (thickness 1.6))\n%s)\n"


def board(tmp_path, setup):
    p = tmp_path / "b.kicad_pcb"
    p.write_text(BOARD % setup)
    return str(p)


def capture(monkeypatch, tmp_path, pcb, extra=()):
    calls = []

    def fake_run(cmd, timeout=120, **_kw):
        calls.append(list(cmd))
        target = cmd[cmd.index("--output") + 1]
        if cmd[3] == "gerbers":
            open(os.path.join(target, "x.gbrjob"), "w").close()
        elif cmd[3] == "drill":
            open(os.path.join(target, "x.drl"), "w").close()
        else:
            open(target, "w").close()
        return types.SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr(common, "run", fake_run)
    monkeypatch.setattr(common, "kicad_cli", lambda explicit=None: "KCLI")
    monkeypatch.setenv("NETLOOM_ROOTS", str(tmp_path))
    out = str(tmp_path / "out")
    assert kicad_fab.main([pcb, "-o", out] + list(extra)) == 0
    return calls, out


def today(out, pcb):
    return [
        ["KCLI", "pcb", "export", "gerbers", "--output", os.path.join(out, "gerbers"),
         "--layers", fab_layers.fab_layers(pcb), pcb],
        ["KCLI", "pcb", "export", "drill", "--output", os.path.join(out, "drill"), pcb],
        ["KCLI", "pcb", "export", "pos", "--output", os.path.join(out, "pos.csv"),
         "--format", "csv", "--units", "mm", pcb],
        ["KCLI", "pcb", "export", "stats", "--output", os.path.join(out, "stats.json"),
         "--format", "json", pcb],
    ]


@pytest.mark.parametrize("setup", [
    "",
    "  (setup (pad_to_mask_clearance 0))\n",
    "  (setup (aux_axis_origin 0 0))\n",
    "  (setup (aux_axis_origin 0.0 -0))\n",
])
def test_unset_origin_keeps_todays_calls(monkeypatch, tmp_path, setup):
    pcb = board(tmp_path, setup)
    calls, out = capture(monkeypatch, tmp_path, pcb)
    assert calls == today(out, pcb)


@pytest.mark.parametrize("origin", ["10 20", "10 0", "0 -5.5", "1e-1 0"])
def test_set_origin_changes_only_gerber_and_drill(monkeypatch, tmp_path, origin):
    pcb = board(tmp_path, "  (setup (pad_to_mask_clearance 0)\n    (aux_axis_origin %s)\n"
                          "    (pcbplotparams (layerselection 0)))\n" % origin)
    calls, out = capture(monkeypatch, tmp_path, pcb)
    base = today(out, pcb)
    gerbers, drill = calls[0], calls[1]
    assert gerbers[-1] == pcb and drill[-1] == pcb
    assert "--use-drill-file-origin" in gerbers
    assert [a for a in gerbers if a != "--use-drill-file-origin"] == base[0]
    i = drill.index("--drill-origin")
    assert drill[i + 1] == "plot"
    assert drill[:i] + drill[i + 2:] == base[1]
    assert calls[2:] == base[2:]


def test_json_report_keys_and_board_untouched(monkeypatch, tmp_path, capsys):
    pcb = board(tmp_path, "  (setup (aux_axis_origin 3 4))\n")
    before = open(pcb).read()
    capture(monkeypatch, tmp_path, pcb, ["--json"])
    rep = json.loads(capsys.readouterr().out)
    assert set(rep) == {"files", "gerber_job_file", "drill_file"}
    assert open(pcb).read() == before


@needs_cli
@pytest.mark.parametrize("name", [
    "samples/rc_led/rc_led.kicad_pcb",
    "samples/rc_led_zone/rc_led_zone.kicad_pcb",
    "samples/broken/drc_fail/drc_fail.kicad_pcb",
    "demos/rc_led-loop/rc_led-loop.kicad_pcb",
    "demos/live-demo/live-demo.kicad_pcb",
])
def test_sample_boards_export(tmp_path, monkeypatch, name):
    src = os.path.join(ROOT, name)
    if not os.path.isfile(src):
        pytest.skip("board not present")
    monkeypatch.setenv("NETLOOM_ROOTS", str(tmp_path))
    dst = tmp_path / "b.kicad_pcb"
    shutil.copy(src, dst)
    assert kicad_fab.main([str(dst), "-o", str(tmp_path / "o")]) == 0


@needs_cli
def test_origin_shifts_drill_coordinates(tmp_path, monkeypatch):
    src = os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb")
    text = open(src).read()
    monkeypatch.setenv("NETLOOM_ROOTS", str(tmp_path))

    def drill_coords(content, tag):
        p = tmp_path / ("%s.kicad_pcb" % tag)
        p.write_text(content)
        o = tmp_path / tag
        assert kicad_fab.main([str(p), "-o", str(o), "--steps", "drill"]) == 0
        drl = [f for f in kicad_fab.collect(str(o)) if f.endswith(".drl")][0]
        return sorted((float(x), float(y)) for x, y in
                      re.findall(r"^X(-?[\d.]+)Y(-?[\d.]+)$", open(drl).read(), re.M))

    base = drill_coords(text, "plain")
    ox, oy = 5.0, 3.0
    aux = "(aux_axis_origin %s %s)" % (ox, oy)
    if "(setup" in text:
        shifted = text.replace("(setup", "(setup\n    " + aux, 1)
    else:
        shifted = text.rstrip()[:-1] + "(setup %s))\n" % aux
    moved = drill_coords(shifted, "moved")
    assert base and len(base) == len(moved)
    # drill files mirror Y: x shifts by -ox, y by +oy
    assert sorted((round(x - ox, 3), round(y + oy, 3)) for x, y in base) == \
        sorted((round(x, 3), round(y, 3)) for x, y in moved)

"""The open project is an extra NETLOOM_ROOTS entry for the viewer's helpers."""

import os
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import kicad_tools  # noqa: E402
import netloom as ev  # noqa: E402

SAMPLE = os.path.join(ROOT, "samples", "rc_led")


def _roots(env):
    return env["NETLOOM_ROOTS"].split(":")


def _dir(tmp_path, name):
    path = tmp_path / name
    path.mkdir()
    return os.path.realpath(path)


def test_env_has_configured_roots_plus_the_project(tmp_path, monkeypatch):
    cfg, proj = _dir(tmp_path, "cfg"), _dir(tmp_path, "proj")
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    assert _roots(ev.helper_env(proj)) == [cfg, proj]


def test_env_without_netloom_roots_has_the_defaults_plus_the_project(tmp_path, monkeypatch):
    monkeypatch.delenv("NETLOOM_ROOTS", raising=False)
    proj = _dir(tmp_path, "proj")
    roots = _roots(ev.helper_env(proj))
    assert roots[:3] == common.netloom_roots() and len(common.netloom_roots()) == 3
    assert roots[-1] == proj


def test_a_project_under_the_roots_leaves_them_unchanged(tmp_path, monkeypatch):
    base = _dir(tmp_path, "base")
    proj = os.path.join(base, "p")
    os.mkdir(proj)
    monkeypatch.setenv("NETLOOM_ROOTS", base)
    assert set(_roots(ev.helper_env(proj))) == {base, proj}
    assert _roots(ev.helper_env(base)) == [base]


def test_the_server_environment_is_not_modified(tmp_path, monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", _dir(tmp_path, "cfg"))
    before = dict(os.environ)
    ev.helper_env(_dir(tmp_path, "proj"))
    assert dict(os.environ) == before


def test_helpers_accept_the_open_project_and_refuse_others(tmp_path, monkeypatch):
    cfg, proj, other = (_dir(tmp_path, n) for n in ("cfg", "proj", "other"))
    for d in (proj, other):
        shutil.copy(os.path.join(SAMPLE, "rc_led.kicad_sch"), d)
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    monkeypatch.setattr(os, "environ", ev.helper_env(proj))
    sch = os.path.join(proj, "rc_led.kicad_sch")
    assert common.resolve_input(sch) == sch
    assert kicad_tools.resolve_project(proj) == proj
    with pytest.raises(SystemExit):
        common.resolve_input(os.path.join(other, "rc_led.kicad_sch"))
    with pytest.raises(SystemExit):
        kicad_tools.resolve_project(other)


def test_the_old_project_is_dropped_after_switching(tmp_path, monkeypatch):
    cfg, old, new = (_dir(tmp_path, n) for n in ("cfg", "old", "new"))
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    assert old in _roots(ev.helper_env(old))
    assert old not in _roots(ev.helper_env(new))


@pytest.mark.parametrize("name", ["a:b", "missing"])
def test_startup_refuses_a_project_that_cannot_be_a_root(tmp_path, name, capsys):
    path = str(tmp_path / name)
    if ":" in name:
        os.mkdir(path)
    with pytest.raises(SystemExit) as exc:
        ev.main([path])
    assert exc.value.code != 0
    assert path in capsys.readouterr().err


def test_startup_refuses_a_file_as_project(tmp_path, capsys):
    f = tmp_path / "f"
    f.write_text("x")
    with pytest.raises(SystemExit) as exc:
        ev.main([str(f)])
    assert exc.value.code != 0 and str(f) in capsys.readouterr().err


_FAKE_CLI = """#!/usr/bin/env python3
import os, sys
a = sys.argv[1:]
def opt(name):
    return a[a.index(name) + 1]
if a[:2] == ["pcb", "render"]:
    open(opt("--output"), "wb").write(b"\\x89PNG\\r\\n")
elif a[:3] == ["sch", "export", "svg"]:
    out = opt("--output")
    open(os.path.join(out, "rc_led.svg"), "w").write("<svg xmlns='http://www.w3.org/2000/svg'/>")
elif a[:3] == ["sch", "export", "bom"]:
    open(opt("--output"), "w").write("Reference,Value,Footprint,QUANTITY\\nR1,1k,R_0603,1\\n")
elif a[:3] == ["pcb", "export", "svg"]:
    open(os.path.join(opt("--output"), "rc_led-F_Cu.svg"), "w").write("<svg/>")
else:
    sys.exit(2)
"""

_FAKE_RSVG = """#!/usr/bin/env python3
import sys
a = sys.argv[1:]
open(a[a.index("-o") + 1], "wb").write(b"\\x89PNG\\r\\n")
"""


def _fake_tool(directory, name, body):
    path = os.path.join(directory, name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755)
    return path


def test_a_project_outside_the_roots_renders_and_builds_a_bom(tmp_path, monkeypatch):
    """Runs everywhere: kicad-cli and the SVG converter are stand-ins, so what is
    exercised is the viewer's own path (helper env, roots, files in view_dir)."""
    proj = _dir(tmp_path, "proj")
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(SAMPLE, name), proj)
    tools = _dir(tmp_path, "tools")
    monkeypatch.setenv("NETLOOM_KICAD_CLI", _fake_tool(tools, "kicad-cli", _FAKE_CLI))
    _fake_tool(tools, "rsvg-convert", _FAKE_RSVG)
    monkeypatch.setenv("PATH", tools + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("NETLOOM_ROOTS", _dir(tmp_path, "elsewhere"))
    view_dir = os.path.join(proj, "view")
    os.makedirs(view_dir)
    viewer = ev.Viewer(proj, 0, view_dir, os.path.join(view_dir, "viewer.log"))
    viewer.render("sch", os.path.join(proj, "rc_led.kicad_sch"))
    viewer.render("pcb", os.path.join(proj, "rc_led.kicad_pcb"))
    assert os.path.isfile(os.path.join(view_dir, "sch.png"))
    assert os.path.isfile(os.path.join(view_dir, "pcb.png"))
    assert viewer.build_bom(os.path.join(proj, "rc_led.kicad_sch")) is not None
    assert os.path.isfile(os.path.join(view_dir, "bom.csv"))

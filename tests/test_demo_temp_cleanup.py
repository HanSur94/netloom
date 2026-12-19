"""Temp folders and files of chat_threads, the demos and common.run_in are removed on
every exit path. The temp location is redirected into the test's own tmp_path."""

import builtins
import os
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))

import chat_threads  # noqa: E402
import common  # noqa: E402
import jlcpcb_audit  # noqa: E402
import kicad_tools  # noqa: E402


@pytest.fixture
def tmpdir_(tmp_path, monkeypatch):
    t = tmp_path / "tmp"
    t.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(t))
    return t


def _boom(*a, **k):
    raise RuntimeError("boom")


def _names(folder, prefix):
    return [n for n in os.listdir(str(folder)) if n.startswith(prefix)]


@pytest.mark.parametrize("target", ["fdopen", "replace"])
def test_chat_threads_write_failure(tmp_path, monkeypatch, target):
    proj = tmp_path / "proj"
    proj.mkdir()
    path = chat_threads.sidecar_path(str(proj), "main")
    monkeypatch.setattr(os, target, _boom)
    with pytest.raises(RuntimeError):
        chat_threads.write(str(proj), "main", model="m")
    assert _names(os.path.dirname(path), ".thread-") == []


def test_jlcpcb_demo_success(tmpdir_, capsys):
    jlcpcb_audit.demo()
    assert _names(tmpdir_, "jlcpcb-audit-demo-") == []


def test_jlcpcb_demo_failure(tmpdir_, monkeypatch):
    monkeypatch.setattr(jlcpcb_audit, "run_audit", _boom)
    with pytest.raises(RuntimeError):
        jlcpcb_audit.demo()
    assert _names(tmpdir_, "jlcpcb-audit-demo-") == []


@pytest.fixture
def kicad_stubs(monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", os.path.join(HERE, ".."))
    monkeypatch.setattr(kicad_tools, "h_list_components",
                        lambda p, a: ({"components": [{"ref": "R1"}]}, 0))
    monkeypatch.setattr(kicad_tools, "h_get_component_info",
                        lambda p, a: ({"ref": "R1", "pads": [1]}, 0))
    monkeypatch.setattr(kicad_tools, "h_run_drc",
                        lambda p, a: ({"counts": {}, "violations": []}, 0))


def test_kicad_demo_populate_failure(tmpdir_, kicad_stubs, monkeypatch):
    monkeypatch.setattr(kicad_tools.shutil, "copytree", _boom)
    with pytest.raises(RuntimeError):
        kicad_tools.demo()
    assert _names(tmpdir_, "kicad-tools-demo-") == []


def test_kicad_demo_error_in_body(tmpdir_, kicad_stubs, monkeypatch):
    monkeypatch.setattr(kicad_tools, "h_board_bbox", _boom)
    with pytest.raises(RuntimeError):
        kicad_tools.demo()
    assert _names(tmpdir_, "kicad-tools-demo-") == []


def test_run_in_success_and_error(tmpdir_):
    r = common.run_in(sys.executable, "print('hi')")
    assert r.stdout.strip() == "hi"
    r = common.run_in(sys.executable, "raise SystemExit(3)")
    assert r.returncode == 3
    assert _names(tmpdir_, "netloom-snippet-") == []


def test_run_in_timeout(tmpdir_):
    with pytest.raises(SystemExit):
        common.run_in(sys.executable, "import time; time.sleep(30)", timeout=1)
    assert _names(tmpdir_, "netloom-snippet-") == []


def test_run_in_write_failure(tmpdir_, monkeypatch):
    real = builtins.open

    def fake_open(path, *a, **k):
        if str(path).endswith("snippet.py"):
            raise OSError("disk full")
        return real(path, *a, **k)
    monkeypatch.setattr(common, "open", fake_open, raising=False)
    with pytest.raises(SystemExit):
        common.run_in(sys.executable, "print(1)")
    assert _names(tmpdir_, "netloom-snippet-") == []

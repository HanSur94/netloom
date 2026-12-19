"""--fixed-port: serve on exactly the requested port or fail with exit 1.

HOME is a temporary folder, so the real ~/.netloom is never touched."""
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "netloom", "netloom.py")
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom  # noqa: E402


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def busy(tmp_path, monkeypatch):
    """(home, project dir, port) with the port bound by another socket."""
    home = tmp_path / "home"
    home.mkdir()
    proj = tmp_path / "proj"
    proj.mkdir()
    monkeypatch.setenv("HOME", str(home))
    blocker = socket.socket()
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    yield home, proj, blocker.getsockname()[1]
    blocker.close()


def _run(home, proj, args, port):
    env = dict(os.environ, HOME=str(home))
    proc = subprocess.Popen([sys.executable, SCRIPT, str(proj), str(port)] + args,
                            env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)
    return proc


def _wait_for_last_port(home, proc, timeout=30):
    path = home / ".netloom" / "last-port"
    end = time.time() + timeout
    while time.time() < end:
        if path.exists() and path.read_text().strip():
            return path.read_text().strip()
        assert proc.poll() is None, proc.stderr.read()
        time.sleep(0.1)
    raise AssertionError("viewer did not start")


def _stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    proc.stderr.close()


def test_busy_port_fails_with_exit_1_and_tries_no_other_port(busy, capsys):
    home, proj, port = busy
    assert netloom.main([str(proj), str(port), "--fixed-port"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("netloom: ") and str(port) in err and "(exit 1)" in err
    assert not (home / ".netloom" / str(port + 1)).exists()
    assert not (home / ".netloom" / "last-port").exists()


def test_free_port_is_served_exactly(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    proj = tmp_path / "proj"
    proj.mkdir()
    port = _free_port()
    proc = _run(home, proj, ["--fixed-port"], port)
    try:
        assert _wait_for_last_port(home, proc) == str(port)
        try:    # any HTTP answer proves the server is there (503 while rendering)
            urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=10).close()
        except urllib.error.HTTPError as exc:
            assert exc.code in (200, 503)
    finally:
        _stop(proc)


def test_without_the_flag_a_busy_port_moves_up(busy):
    home, proj, port = busy
    proc = _run(home, proj, [], port)
    try:
        assert int(_wait_for_last_port(home, proc)) > port
    finally:
        _stop(proc)


def test_help_lists_the_flag():
    out = subprocess.run([sys.executable, SCRIPT, "--help"], capture_output=True,
                         text=True, timeout=30).stdout
    assert "--fixed-port" in out


def test_docstring_mentions_the_flag():
    assert "--fixed-port" in netloom.__doc__

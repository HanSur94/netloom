"""netloom.py --fixed-port: bind exactly PORT or fail, never auto-increment."""

import http.server
import os
import socket
import sys
import threading

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom  # noqa: E402


@pytest.fixture
def env(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "s" / "s.json"))
    proj = tmp_path / "proj"
    proj.mkdir()
    binds = []

    class FakeServer(http.server.ThreadingHTTPServer):
        def __init__(self, addr, handler):
            super().__init__(addr, handler)      # real bind: busy ports still fail
            binds.append(addr[1])

        def serve_forever(self, poll_interval=0.5):
            # stop at once instead of serving (shutdown() needs a running loop)
            threading.Thread(target=self.shutdown, daemon=True).start()
            super().serve_forever(poll_interval=0.05)

    monkeypatch.setattr(netloom.http.server, "ThreadingHTTPServer", FakeServer)
    return str(proj), binds, home


def busy_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s, s.getsockname()[1]


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_fixed_port_busy_fails_naming_port_and_binds_nothing(env, capsys):
    proj, binds, home = env
    s, port = busy_port()
    try:
        rc = netloom.main([proj, str(port), "--fixed-port"])
    finally:
        s.close()
    assert rc != 0
    assert str(port) in capsys.readouterr().err
    assert binds == []                           # port+1 was not tried


def test_without_flag_busy_port_still_increments(env):
    proj, binds, home = env
    s, port = busy_port()
    try:
        assert netloom.main([proj, str(port)]) == 0
    finally:
        s.close()
    assert binds and binds[0] > port


def test_fixed_port_free_binds_exactly_that_port(env):
    proj, binds, home = env
    port = free_port()
    assert netloom.main([proj, str(port), "--fixed-port"]) == 0
    assert binds == [port]
    assert (home / ".netloom" / "last-port").read_text().strip() == str(port)


def test_help_and_docstring_mention_flag(capsys):
    with pytest.raises(SystemExit):
        netloom.main(["--help"])
    assert "--fixed-port" in capsys.readouterr().out
    assert "--fixed-port" in netloom.__doc__

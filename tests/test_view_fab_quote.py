"""/api/v1/fab/*: report the fab ZIP + quote URL; reveal it in Finder and open the quote page."""

import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import view_fab_quote  # noqa: E402

QUOTE = "https://jlcpcb.com/quote"


@pytest.fixture()
def server(monkeypatch, tmp_path_factory):
    proj = str(tmp_path_factory.mktemp("fab-"))
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), proj)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       str(tmp_path_factory.mktemp("fab-settings-") / "settings.json"))
    launches = []
    monkeypatch.setattr(view_fab_quote, "launch", lambda argv: launches.append(list(argv)))
    monkeypatch.setattr(view_fab_quote, "_platform", lambda: "darwin")
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=srv.server_address[1], proj=proj, launches=launches)
    srv.shutdown()


def _req(srv, method, path, payload=None, ctype="application/json", origin=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    headers = {"Content-Type": ctype}
    if origin:
        headers["Origin"] = origin
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    conn.request(method, path, body=body, headers=headers)
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def _zip(srv, name="rc_led-fab.zip"):
    os.makedirs(os.path.join(srv.proj, "fab"), exist_ok=True)
    path = os.path.join(srv.proj, "fab", name)
    with open(path, "wb") as fh:
        fh.write(b"PK")
    return path


def _quote(srv, url=QUOTE):
    assert _req(srv, "POST", "/api/v1/settings", {"fab_quote_url": url})[0] == 200


def test_settings_endpoint_returns_and_rejects_quote_url(server):
    _quote(server)
    assert _req(server, "GET", "/api/v1/settings")[1]["fab_quote_url"] == QUOTE
    for bad in ("file:///x", "javascript:alert(1)", "word", "https://a b"):
        status, out = _req(server, "POST", "/api/v1/settings", {"fab_quote_url": bad})
        assert status == 400 and out["ok"] is False
    assert _req(server, "GET", "/api/v1/settings")[1]["fab_quote_url"] == QUOTE


def test_package_reports_zip_and_url(server):
    status, out = _req(server, "GET", "/api/v1/fab/package")
    assert status == 200 and out["zip"] is None and out["quote_url"] == ""
    _zip(server)
    _quote(server)
    status, out = _req(server, "GET", "/api/v1/fab/package?file=rc_led.kicad_pcb")
    assert out == {"ok": True, "board": "rc_led.kicad_pcb", "zip": "fab/rc_led-fab.zip",
                   "quote_url": QUOTE, "fab_choice": "other", "oshpark": None}
    assert _req(server, "GET", "/api/v1/fab/package?file=../x.kicad_pcb")[0] == 400
    assert _req(server, "GET", "/api/v1/fab/package?file=nope.kicad_pcb")[0] == 404
    assert server.launches == []


def test_send_launches_reveal_and_open_only(server):
    zpath = _zip(server)
    _quote(server)
    status, out = _req(server, "POST", "/api/v1/fab/send-to-quote",
                       {"file": "rc_led.kicad_pcb", "path": "/etc/passwd", "zip": "/etc/hosts",
                        "url": "https://evil.example", "quote_url": "https://evil.example"})
    assert status == 200 and out["ok"] is True
    assert out["revealed"] == "fab/rc_led-fab.zip" and out["opened"] == QUOTE
    assert server.launches == [["open", "-R", os.path.realpath(zpath)], ["open", QUOTE]]


def test_send_without_file_uses_default_board(server):
    _zip(server)
    _quote(server)
    status, out = _req(server, "POST", "/api/v1/fab/send-to-quote", {})
    assert status == 200 and len(server.launches) == 2


def test_send_errors_launch_nothing(server, monkeypatch):
    body = {"file": "rc_led.kicad_pcb"}
    status, out = _req(server, "POST", "/api/v1/fab/send-to-quote", body)
    assert status == 409 and "fab package" in out["reason"]
    _zip(server)
    status, out = _req(server, "POST", "/api/v1/fab/send-to-quote", body)
    assert status == 409 and "quote" in out["reason"]
    _quote(server)
    assert _req(server, "POST", "/api/v1/fab/send-to-quote", {"file": "../x.kicad_pcb"})[0] == 400
    monkeypatch.setattr(view_fab_quote, "_platform", lambda: "linux")
    status, out = _req(server, "POST", "/api/v1/fab/send-to-quote", body)
    assert status == 501 and "Finder" in out["reason"]
    assert server.launches == []


def test_send_refuses_foreign_origin_and_non_json(server):
    _zip(server)
    _quote(server)
    status, _ = _req(server, "POST", "/api/v1/fab/send-to-quote", {},
                     origin="https://evil.example")
    assert status == 403
    status, _ = _req(server, "POST", "/api/v1/fab/send-to-quote", {}, ctype="text/plain")
    assert status == 403
    assert server.launches == []
    status, _ = _req(server, "POST", "/api/v1/fab/send-to-quote", {},
                     origin="http://localhost:1234")
    assert status == 200 and len(server.launches) == 2


def test_readme_documents_fab_quote_handoff():
    import os
    t = open(os.path.join(os.path.dirname(__file__), "..", "docs", "reference", "manual.md")).read()
    assert "Send fab package to fab house quote" in t
    for w in ("JLCPCB", "PCBWay", "not an\n  upload", "/api/v1/fab/send-to-quote"):
        assert w in t


def test_package_found_from_the_fab_output_dialog_job(server, monkeypatch, tmp_path_factory):
    import view_fab
    jobdir = str(tmp_path_factory.mktemp("fab-job-"))
    zpath = os.path.join(jobdir, "package.zip")
    with open(zpath, "wb") as fh:
        fh.write(b"PK")
    job = {"id": "j1", "state": "done", "project": os.path.realpath(server.proj),
           "file": "rc_led.kicad_pcb", "zip_path": zpath, "started": 1.0}
    monkeypatch.setattr(view_fab, "JOBS", {"j1": job})
    _quote(server)
    status, out = _req(server, "GET", "/api/v1/fab/package")
    assert out["zip"] == "package.zip"
    status, out = _req(server, "POST", "/api/v1/fab/send-to-quote", {})
    assert status == 200 and out["revealed"] == "package.zip"
    assert server.launches[0] == ["open", "-R", zpath]
    job["state"] = "running"          # an unfinished job is never offered
    assert _req(server, "GET", "/api/v1/fab/package")[1]["zip"] is None

"""Legacy KiCad 5 .sch: project info field, SVG rendering, open-in-KiCad."""

import http.client
import json
import os
import shutil
import sys
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import share  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_legacy_sch as legacy  # noqa: E402

HEAD = "EESchema Schematic File Version 4\nEELAYER 30 0\nEELAYER END\n"
SHEET = '$Sheet\nS 1000 1000 500 500\nU 1\nF0 "Sub" 50\nF1 "%s" 50\n$EndSheet\n'
CLI = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"


def write(path, text="x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def make_server(proj):
    server = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=SimpleNamespace(project_dir=proj)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture()
def srv(tmp_path):
    proj = tmp_path / "old"
    proj.mkdir()
    p = str(proj)
    write(os.path.join(p, "old.pro"), "update=1\n")
    write(os.path.join(p, "old.sch"), HEAD + SHEET % "sub.sch" + "$EndSCHEMATC\n")
    write(os.path.join(p, "sub.sch"), HEAD)
    write(os.path.join(p, "notes.sch"), "not a schematic")
    write(os.path.join(p, "readme.txt"))
    outside = tmp_path / "outside"
    write(str(outside / "far.sch"), HEAD)
    os.symlink(str(outside), os.path.join(p, "evil"))
    os.symlink(str(outside / "far.sch"), os.path.join(p, "far.sch"))
    server = make_server(p)
    yield SimpleNamespace(port=server.server_address[1], proj=p, tmp=str(tmp_path))
    server.shutdown()


def req(srv, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=60)
    h = {"Content-Type": "application/json", **(headers or {})}
    conn.request(method, path, body=None if body is None else json.dumps(body), headers=h)
    res = conn.getresponse()
    return res.status, res, res.read()


def snapshot(proj):
    out = {}
    for d, _, names in os.walk(proj):
        for n in names:
            full = os.path.join(d, n)
            if not os.path.islink(full):
                with open(full, "rb") as fh:
                    out[os.path.relpath(full, proj)] = fh.read()
    return out


def info(srv):
    status, _, body = req(srv, "GET", "/api/v1/project")
    assert status == 200
    return json.loads(body)


# ---- project info -------------------------------------------------------- #

def test_project_names_the_legacy_root_sheet_not_sub_sheets(srv):
    out = info(srv)
    assert out["legacy_schematic"] == "old.sch"
    assert out["files"] == []


def test_root_sheet_found_by_inclusion_when_name_does_not_match(tmp_path):
    p = str(tmp_path / "proj")
    write(os.path.join(p, "a_sub.sch"), HEAD)
    write(os.path.join(p, "top.sch"), HEAD + SHEET % "a_sub.sch")
    assert legacy.find_legacy(p) == "top.sch"


def test_kicad_sch_present_means_no_legacy(srv):
    write(os.path.join(srv.proj, "old.kicad_sch"), "(kicad_sch)")
    out = info(srv)
    assert out["legacy_schematic"] is None
    assert [f["path"] for f in out["files"]] == ["old.kicad_sch"]


def test_non_legacy_sch_is_not_reported(tmp_path):
    p = str(tmp_path / "proj")
    write(os.path.join(p, "a.sch"), "<eagle/>")
    assert legacy.find_legacy(p) is None


# ---- svg ----------------------------------------------------------------- #

BAD = ["/etc/passwd.sch", "../outside/far.sch", "evil/far.sch", "far.sch", "readme.txt",
       "notes.sch", "old.pro", "", "nope.sch", "a\\b.sch"]


@pytest.mark.parametrize("rel", BAD)
def test_svg_rejects(srv, rel, monkeypatch):
    monkeypatch.setattr(api, "find_tool", lambda name: pytest.fail("cli must not be looked up"))
    status, _, body = req(srv, "GET", "/api/v1/legacy/sch/svg?path=" + rel)
    assert 400 <= status < 500, body


def test_svg_without_kicad_cli(srv, monkeypatch):
    monkeypatch.setattr(api, "find_tool", lambda name: None)
    status, _, body = req(srv, "GET", "/api/v1/legacy/sch/svg?path=old.sch")
    assert status >= 400 and "kicad-cli not found" in json.loads(body)["reason"]


@pytest.mark.skipif(not os.path.isfile(CLI), reason="kicad-cli missing")
def test_svg_is_rendered_outside_the_project(srv, monkeypatch):
    monkeypatch.setattr(api, "find_tool", lambda name: CLI)
    before = snapshot(srv.proj)
    status, res, body = req(srv, "GET", "/api/v1/legacy/sch/svg?path=old.sch")
    assert status == 200, body
    assert res.getheader("Content-Type").startswith("image/svg+xml")
    assert b"<svg" in body
    assert snapshot(srv.proj) == before
    assert sorted(os.listdir(srv.proj)) == sorted(
        ["old.pro", "old.sch", "sub.sch", "notes.sch", "readme.txt", "evil", "far.sch"])


def test_svg_runs_kicad_cli_on_a_copy(srv, monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        out = argv[argv.index("--output") + 1]
        write(os.path.join(out, "old.svg"), "<svg/>")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(api, "find_tool", lambda name: "/fake/kicad-cli")
    monkeypatch.setattr(legacy.subprocess, "run", fake_run)
    status, res, body = req(srv, "GET", "/api/v1/legacy/sch/svg?path=old.sch")
    assert status == 200 and body == b"<svg/>"
    assert res.getheader("Content-Type").startswith("image/svg+xml")
    assert seen["argv"][:4] == ["/fake/kicad-cli", "sch", "export", "svg"]
    assert not seen["argv"][-1].startswith(srv.proj) and seen["argv"][-1].endswith("old.sch")


# ---- open ---------------------------------------------------------------- #

@pytest.fixture()
def launched(monkeypatch):
    calls = []
    monkeypatch.setattr(legacy, "launch", calls.append)
    monkeypatch.setattr(legacy, "_platform", lambda: "darwin")
    monkeypatch.setattr(api, "find_tool", lambda name: None)
    return calls


def test_open_starts_the_editor_on_the_absolute_file(srv, launched, monkeypatch, tmp_path):
    app = tmp_path / "KiCad" / "KiCad.app"
    (app / "Contents" / "Applications" / "eeschema.app").mkdir(parents=True)
    cli = app / "Contents" / "MacOS" / "kicad-cli"
    monkeypatch.setattr(api, "find_tool", lambda name: str(cli))
    cli.parent.mkdir(parents=True)
    cli.write_text("")
    status, _, body = req(srv, "POST", "/api/v1/legacy/sch/open", {"path": "old.sch"})
    assert status == 200 and json.loads(body)["ok"] is True
    assert launched == [["open", "-a", os.path.realpath(str(app / "Contents/Applications/eeschema.app")),
                         os.path.realpath(os.path.join(srv.proj, "old.sch"))]]


def test_open_without_editor_says_so(srv, launched, monkeypatch):
    monkeypatch.setattr(legacy.common, "DEFAULT_KICAD_CLI", "/nowhere/KiCad.app/Contents/MacOS/kicad-cli")
    out = json.loads(req(srv, "POST", "/api/v1/legacy/sch/open", {"path": "old.sch"})[2])
    assert out["ok"] is False and "not found" in out["reason"] and launched == []


@pytest.mark.parametrize("rel", BAD)
def test_open_refuses_bad_paths(srv, launched, rel):
    status, _, _ = req(srv, "POST", "/api/v1/legacy/sch/open", {"path": rel})
    assert 400 <= status < 500 and launched == []


def test_open_refuses_outside_netloom_roots(srv, launched, monkeypatch, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("NETLOOM_ROOTS", str(other))
    status, _, _ = req(srv, "POST", "/api/v1/legacy/sch/open", {"path": "old.sch"})
    assert status == 403 and launched == []


def test_open_inside_netloom_roots_is_accepted(srv, launched, monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", srv.tmp)
    monkeypatch.setattr(legacy, "editor_argv", lambda real, find: ["x", real])
    assert req(srv, "POST", "/api/v1/legacy/sch/open", {"path": "old.sch"})[0] == 200
    assert launched == [["x", os.path.realpath(os.path.join(srv.proj, "old.sch"))]]


def test_open_is_local_only(srv, launched, monkeypatch):
    monkeypatch.setattr(legacy, "editor_argv", lambda real, find: ["x", real])
    status, _, _ = req(srv, "POST", "/api/v1/legacy/sch/open", {"path": "old.sch"},
                       {"Origin": "http://evil.example"})
    assert status == 403 and launched == []
    status, _, _ = req(srv, "POST", "/api/v1/legacy/sch/open", {"path": "old.sch"},
                       {"Content-Type": "text/plain"})
    assert status == 403 and launched == []


def test_guests_get_neither_endpoint():
    for p in ("/api/v1/legacy/sch/svg", "/api/v1/legacy/sch/open"):
        assert p not in share.GUEST_GET and p not in share.GUEST_POST

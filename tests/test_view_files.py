"""Project files tree / raw / reveal (view_files.py) over /api/v1/files."""

import http.client
import json
import os
import sys
import threading
import time
import urllib.parse
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_files  # noqa: E402


def touch(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


@pytest.fixture()
def srv(tmp_path):
    proj = tmp_path / "proj"
    outside = tmp_path / "outside"
    proj.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("secret")
    p = str(proj)
    for rel in ("a.kicad_sch", "A.KICAD_PCB", "a.kicad_pro", "sim/t.CIR", "doc/x.pdf", "doc/i.png",
                "fab/a.gtl", "fab/a.g2", "fab/a.drl", "fab/a.zip", "fab/a.gm1", "bom.csv",
                "fp-lib-table", "fp-info-cache", "m.step", "d.mmd", "n.txt", "a.kicad_sch-bak",
                "x.bak", "_autosave-a.kicad_sch", "~a.lck", "a-backups/a.kicad_sch",
                "backups/o.kicad_sch", "reports/r.txt", "derived/d.txt", "local-parts/p.txt",
                ".git/config", ".netloom/s.json", ".netloom-inbox/i", "node_modules/m.js",
                "cache/c.bin"):
        touch(os.path.join(p, rel))
    os.symlink(str(outside), os.path.join(p, "evil"))
    os.symlink(str(outside / "secret.txt"), os.path.join(p, "leak.txt"))
    os.symlink(os.path.join(p, "n.txt"), os.path.join(p, "ok.txt"))
    server = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=p, viewer=SimpleNamespace(project_dir=p)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=server.server_address[1], proj=p)
    server.shutdown()


def req(srv, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.request(method, path, body=None if body is None else json.dumps(body),
                 headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    return res.status, res, res.read()


def flat(node, out=None):
    out = {} if out is None else out
    for c in node.get("children", []):
        out[c["path"]] = c
        flat(c, out)
    return out


def listing(srv):
    status, _, body = req(srv, "GET", "/api/v1/files")
    assert status == 200
    return json.loads(body)


def test_tree_shape(srv):
    entries = flat(listing(srv))
    assert entries["sim"]["kind"] == "folder"
    assert entries["sim/t.CIR"]["size"] == 1
    assert "size" not in entries["sim"]
    assert [c["path"] for c in entries["sim"]["children"]] == ["sim/t.CIR"]
    for e in entries.values():
        assert "\\" not in e["path"] and isinstance(e["hidden"], bool)
        assert e["modified"].endswith("Z") and "T" in e["modified"]


def test_kinds(srv):
    e = flat(listing(srv))
    expect = {"a.kicad_sch": "schematic", "A.KICAD_PCB": "board", "a.kicad_pro": "kicad-project",
              "sim/t.CIR": "netlist", "doc/x.pdf": "pdf", "doc/i.png": "image",
              "fab/a.gtl": "fab", "fab/a.g2": "fab", "fab/a.drl": "fab", "fab/a.zip": "fab",
              "fab/a.gm1": "fab", "bom.csv": "bom-csv", "fp-lib-table": "library-table",
              "fp-info-cache": "library-table", "m.step": "model-3d", "d.mmd": "diagram",
              "n.txt": "other", "a.kicad_sch-bak": "backup", "x.bak": "backup",
              "_autosave-a.kicad_sch": "backup", "~a.lck": "backup",
              "a-backups/a.kicad_sch": "backup", "backups/o.kicad_sch": "backup"}
    for path, kind in expect.items():
        assert e[path]["kind"] == kind, path


def test_hidden_flags(srv):
    e = flat(listing(srv))
    for p in ("backups", "x.bak", "fp-info-cache", "cache", "a-backups", "a.kicad_sch-bak"):
        assert e[p]["hidden"] is True, p
    for p in ("fab", "reports", "derived", "local-parts", "sim", "a.kicad_sch"):
        assert e[p]["hidden"] is False, p


def test_never_listed(srv):
    e = flat(listing(srv))
    assert not [p for p in e if p.split("/")[0] in (".git", "node_modules")
                or p.startswith(".netloom")]


def test_symlinks(srv):
    e = flat(listing(srv))
    assert "evil" not in e and not any(p.startswith("evil/") for p in e)
    assert "leak.txt" not in e
    assert "ok.txt" in e


def test_folder_cap(tmp_path):
    for i in range(7):
        touch(str(tmp_path / "big" / ("f%d.txt" % i)))
    node = view_files.tree(str(tmp_path), 400, cap=3)
    big = node["children"][0]
    assert [c["name"] for c in big["children"]] == ["f0.txt", "f1.txt", "f2.txt"]
    assert big["omitted"] == 4


def test_scan_bound(tmp_path):
    for i in range(10):
        touch(str(tmp_path / ("f%d.txt" % i)))
    node = view_files.tree(str(tmp_path), 4)
    assert len(node["children"]) == 4 and node["truncated"] is True


def test_design_files_keeps_skips(srv):
    touch(os.path.join(srv.proj, "fab", "f.kicad_sch"))
    touch(os.path.join(srv.proj, "cache", "c.kicad_pcb"))
    assert api.design_files(srv.proj) == ["a.kicad_sch", "a-backups/a.kicad_sch", "cache/c.kicad_pcb"]


def test_raw(srv):
    status, res, body = req(srv, "GET", "/api/v1/files/raw?file=doc/x.pdf")
    assert status == 200 and body == b"x"
    assert res.getheader("Content-Type") == "application/pdf"
    assert res.getheader("X-Content-Type-Options") == "nosniff"
    assert req(srv, "GET", "/api/v1/files/raw?file=doc/i.png")[1].getheader("Content-Type") == "image/png"
    assert (req(srv, "GET", "/api/v1/files/raw?file=n.txt")[1].getheader("Content-Type")
            == "application/octet-stream")
    assert req(srv, "GET", "/api/v1/files/raw?file=ok.txt")[0] == 200
    assert req(srv, "GET", "/api/v1/files/raw?file=nope.pdf")[0] == 404


BAD = ["/etc/passwd", "../outside/secret.txt", "doc/../n.txt", "", ".", "doc//x.pdf",
       "evil/secret.txt", "leak.txt"]


@pytest.mark.parametrize("rel", BAD)
def test_raw_rejects(srv, rel):
    status, _, body = req(srv, "GET", "/api/v1/files/raw?file=" + urllib.parse.quote(rel))
    assert status == 400 and b"secret" not in body


@pytest.mark.parametrize("rel", BAD)
def test_reveal_rejects(srv, rel, monkeypatch):
    calls = []
    monkeypatch.setattr(view_files, "launch_reveal", calls.append)
    monkeypatch.setattr(view_files, "_platform", lambda: "darwin")
    assert req(srv, "POST", "/api/v1/files/reveal", {"file": rel})[0] == 400
    assert calls == []


def test_reveal(srv, monkeypatch):
    calls = []
    monkeypatch.setattr(view_files, "launch_reveal", calls.append)
    monkeypatch.setattr(view_files, "_platform", lambda: "darwin")
    status, _, body = req(srv, "POST", "/api/v1/files/reveal", {"file": "n.txt"})
    assert status == 200 and json.loads(body)["ok"] is True
    assert calls == [os.path.realpath(os.path.join(srv.proj, "n.txt"))]
    assert req(srv, "POST", "/api/v1/files/reveal", {"file": "gone.txt"})[0] == 404
    monkeypatch.setattr(view_files, "_platform", lambda: "linux")
    out = json.loads(req(srv, "POST", "/api/v1/files/reveal", {"file": "n.txt"})[2])
    assert out["ok"] is False and "unsupported" in out["reason"] and len(calls) == 1


def test_files_changed_event(srv, monkeypatch):
    monkeypatch.setattr(api, "EVENT_POLL_S", 0.05)
    monkeypatch.setattr(api, "FILES_POLL_S", 0.1)
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
    conn.request("GET", "/api/v1/events")
    res = conn.getresponse()

    deadline = time.monotonic() + 20

    def next_event():
        lines = []
        while True:
            assert time.monotonic() < deadline, "timed out waiting for an SSE event"
            raw = res.fp.readline()
            assert raw, "the event stream closed"
            line = raw.decode().rstrip("\n")
            if not line and lines:
                return lines
            if line and not line.startswith(":"):
                lines.append(line)

    def changed_files():
        while True:
            lines = next_event()
            if lines[0] == "event: files-changed":
                return json.loads(lines[1][len("data: "):])["files"]

    assert next_event()[0] == "event: hello"
    p = srv.proj
    touch(os.path.join(p, "renders", "new.png"))
    assert changed_files() == ["renders/new.png"]
    touch(os.path.join(p, "fab", "out.zip"))
    assert changed_files() == ["fab/out.zip"]
    touch(os.path.join(p, "n.txt"), b"longer than before")
    assert changed_files() == ["n.txt", "ok.txt"]   # ok.txt is an in-root symlink to it
    os.remove(os.path.join(p, "bom.csv"))
    assert changed_files() == ["bom.csv"]
    # excluded entries stay silent: the next event names only the visible file
    touch(os.path.join(p, ".git", "new"))
    touch(os.path.join(p, ".netloom", "new"))
    touch(os.path.join(p, "node_modules", "new.js"))
    touch(os.path.join(p, "evil", "new.txt"))
    time.sleep(0.4)
    touch(os.path.join(p, "last.txt"))
    assert changed_files() == ["last.txt"]
    conn.close()


def test_kicad_settings_files_are_design_files_not_docs():
    # every KiCad project carries a .kicad_prl; listed as "other" it showed under Docs
    assert view_files.KINDS[".kicad_prl"] == "kicad-project"
    assert view_files.KINDS[".kicad_dru"] == "kicad-project"

"""The installable web client: manifest, icons, and how the server hands them out."""

import http.client
import json
import os
import shutil
import struct
import sys
import tempfile
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import view_api_v1 as api  # noqa: E402

PUBLIC = os.path.join(ROOT, "web", "public")
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def manifest():
    with open(os.path.join(PUBLIC, "manifest.webmanifest"), encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture()
def server(monkeypatch, tmp_path):
    proj = tempfile.mkdtemp(prefix="manifest-", dir=str(tmp_path))
    dist = str(tmp_path / "dist")
    os.makedirs(os.path.join(dist, "assets"))
    with open(os.path.join(dist, "index.html"), "w") as fh:
        fh.write("<!doctype html><title>client</title>")
    with open(os.path.join(dist, "assets", "app.js"), "w") as fh:
        fh.write("console.log(1)")
    shutil.copy(os.path.join(PUBLIC, "manifest.webmanifest"), dist)
    for icon in manifest()["icons"]:
        shutil.copy(os.path.join(PUBLIC, os.path.basename(icon["src"])), dist)
    monkeypatch.setattr(api, "V6_DIST", dist)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings.json"))
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=srv.server_address[1], dist=dist)
    srv.shutdown()


def get(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    conn.request("GET", path)
    res = conn.getresponse()
    return res.status, res.getheader("Content-Type"), res.read()


def media(ctype):
    return (ctype or "").split(";")[0].strip()


def test_manifest_file_fields():
    m = manifest()
    assert m["name"] == "Netloom" and m["short_name"] == "Netloom"
    assert m["start_url"] == "/" and m["display"] == "standalone"
    assert m["background_color"] and m["theme_color"]
    sizes = {i["sizes"] for i in m["icons"]}
    assert {"192x192", "512x512"} <= sizes
    for icon in m["icons"]:
        assert icon["type"] == "image/png" and icon["purpose"] == "any"


def test_icons_are_pngs_of_the_declared_size():
    for icon in manifest()["icons"]:
        with open(os.path.join(PUBLIC, os.path.basename(icon["src"])), "rb") as fh:
            data = fh.read()
        assert data.startswith(PNG_SIG)
        width, height = struct.unpack(">II", data[16:24])
        assert "%dx%d" % (width, height) == icon["sizes"]


def test_index_links_the_manifest():
    with open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8") as fh:
        assert '<link rel="manifest" href="/manifest.webmanifest">' in fh.read()


def test_no_service_worker():
    for dirpath, dirs, files in os.walk(os.path.join(ROOT, "web")):
        dirs[:] = [d for d in dirs if d not in ("node_modules", "dist")]
        assert not [f for f in files if f.lower() in ("sw.js", "service-worker.js", "serviceworker.js")]
    for base in (os.path.join(ROOT, "web", "src"),):
        for dirpath, _, files in os.walk(base):
            for f in files:
                with open(os.path.join(dirpath, f), encoding="utf-8", errors="replace") as fh:
                    assert "navigator.serviceWorker" not in fh.read(), f
    with open(os.path.join(ROOT, "web", "index.html"), encoding="utf-8") as fh:
        assert "serviceWorker" not in fh.read()


def test_manifest_served_at_root(server):
    status, ctype, body = get(server, "/manifest.webmanifest")
    assert status == 200
    assert media(ctype) == "application/manifest+json"
    m = json.loads(body)
    assert m["name"] == "Netloom" and m["start_url"] == "/" and m["display"] == "standalone"


def test_icons_served_at_root(server):
    for icon in manifest()["icons"]:
        status, ctype, body = get(server, icon["src"])
        assert status == 200 and media(ctype) == "image/png"
        with open(os.path.join(PUBLIC, os.path.basename(icon["src"])), "rb") as fh:
            assert body == fh.read()


def test_missing_icon_is_404(server):
    for icon in manifest()["icons"]:
        os.remove(os.path.join(server.dist, os.path.basename(icon["src"])))
        assert get(server, icon["src"])[0] == 404


def test_unnamed_root_files_are_404(server):
    with open(os.path.join(server.dist, "nope.png"), "wb") as fh:
        fh.write(PNG_SIG)
    for path in ("/nope.png", "/other.json", "/index2.html"):
        assert get(server, path)[0] == 404


def test_routing_is_unchanged(server):
    for path in ("/v6/some/route", "/v6/", "/"):
        status, ctype, body = get(server, path)
        assert status == 200 and b"<title>client</title>" in body
    for path in ("/assets/app.js", "/v6/assets/app.js"):
        status, ctype, body = get(server, path)
        assert status == 200 and body == b"console.log(1)" and "javascript" in ctype

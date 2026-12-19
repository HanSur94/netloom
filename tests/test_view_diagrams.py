"""Mermaid diagram files under docs/diagrams (view_diagrams.py + /api/v1/diagrams)."""

import json
import os
import re
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_api_v1 as api  # noqa: E402
import view_diagrams as vd  # noqa: E402

SRC = "flowchart TD\n  A --> B\n"


def _tree(root):
    out = set()
    for d, _dirs, files in os.walk(root):
        out.add(os.path.relpath(d, root))
        out.update(os.path.relpath(os.path.join(d, f), root) for f in files)
    return out


def _err(fn, *args):
    with pytest.raises(vd.DiagramError) as ei:
        fn(*args)
    assert 400 <= ei.value.code < 500
    return ei.value


def _put(tmp_path, rel, text=SRC):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_create_writes_file_and_makes_folder(tmp_path):
    res = vd.create(str(tmp_path), "power-tree", SRC)
    assert res == {"ok": True, "file": "docs/diagrams/power-tree.mmd"}
    assert (tmp_path / "docs" / "diagrams" / "power-tree.mmd").read_text() == SRC


def test_name_is_sanitized(tmp_path):
    assert vd.create(str(tmp_path), "Power Tree ä/1", SRC)["file"] == "docs/diagrams/Power-Tree-1.mmd"


def test_name_with_mmd_suffix_not_doubled(tmp_path):
    assert vd.create(str(tmp_path), "x.mmd", SRC)["file"] == "docs/diagrams/x.mmd"


@pytest.mark.parametrize("name", ["..", "../x", "..\\x", "/etc/passwd"])
def test_name_cannot_escape(tmp_path, name):
    f = vd.create(str(tmp_path), name, SRC)["file"]
    parts = f.split("/")
    assert parts[:2] == ["docs", "diagrams"] and len(parts) == 3
    assert not parts[2].startswith(".")
    assert (tmp_path / f).read_text() == SRC


@pytest.mark.parametrize("name", [None, "", "   ", 5, "äöü", "...", ".mmd", ["a"]])
def test_bad_name_falls_back_to_timestamp(tmp_path, name):
    f = vd.create(str(tmp_path), name, SRC)["file"]
    assert re.fullmatch(r"docs/diagrams/diagram-\d{8}-\d{6}\.mmd", f)


def test_suffix_on_collision_keeps_old_content(tmp_path):
    old = _put(tmp_path, "docs/diagrams/a.mmd", "old")
    assert vd.create(str(tmp_path), "a", SRC)["file"] == "docs/diagrams/a-2.mmd"
    assert vd.create(str(tmp_path), "a", SRC)["file"] == "docs/diagrams/a-3.mmd"
    assert old.read_text() == "old"


def test_timestamp_collision_gets_suffix(tmp_path, monkeypatch):
    monkeypatch.setattr(vd.time, "strftime", lambda *_a: "diagram-20260101-000000")
    assert vd.create(str(tmp_path), None, SRC)["file"] == "docs/diagrams/diagram-20260101-000000.mmd"
    assert vd.create(str(tmp_path), None, SRC)["file"] == "docs/diagrams/diagram-20260101-000000-2.mmd"


def test_save_overwrites_and_read_returns_it(tmp_path):
    _put(tmp_path, "docs/diagrams/a.mmd", "old")
    vd.save(str(tmp_path), "docs/diagrams/a.mmd", "graph LR\n  X --> Y\n")
    assert vd.read(str(tmp_path), "docs/diagrams/a.mmd") == {
        "ok": True, "file": "docs/diagrams/a.mmd", "source": "graph LR\n  X --> Y\n"}
    assert os.listdir(tmp_path / "docs" / "diagrams") == ["a.mmd"]


def test_save_missing_is_404_and_creates_nothing(tmp_path):
    before = _tree(tmp_path)
    assert _err(vd.save, str(tmp_path), "docs/diagrams/none.mmd", SRC).code == 404
    assert _tree(tmp_path) == before


def test_read_missing_is_404(tmp_path):
    assert _err(vd.read, str(tmp_path), "docs/diagrams/none.mmd").code == 404


def test_listing(tmp_path):
    assert vd.listing(str(tmp_path)) == {"ok": True, "files": []}
    _put(tmp_path, "docs/diagrams/b.mmd")
    _put(tmp_path, "docs/diagrams/a.mmd")
    _put(tmp_path, "docs/diagrams/c.txt")
    _put(tmp_path, "docs/diagrams/sub/d.mmd")
    _put(tmp_path, "docs/e.mmd")
    assert vd.listing(str(tmp_path))["files"] == ["docs/diagrams/a.mmd", "docs/diagrams/b.mmd"]


BAD_PATHS = ["README.mmd", "docs/x.mmd", "sim/a.mmd", "docs/diagrams/../x.mmd",
             "docs/diagrams/../../x.mmd", "/docs/diagrams/a.mmd", "~/a.mmd",
             "docs\\diagrams\\a.mmd", "docs/diagrams/a.txt", "docs/diagrams/a",
             "docs/diagrams/sub/a.mmd", "docs/diagrams/.mmd", "docs/diagrams/", "",
             None, 3, ["docs/diagrams/a.mmd"]]


@pytest.mark.parametrize("rel", BAD_PATHS)
def test_read_and_save_reject_bad_paths(tmp_path, rel):
    _put(tmp_path, "README.mmd", "keep")
    _put(tmp_path, "docs/x.mmd", "keep")
    before = _tree(tmp_path)
    _err(vd.read, str(tmp_path), rel)
    _err(vd.save, str(tmp_path), rel, SRC)
    assert _tree(tmp_path) == before
    assert (tmp_path / "README.mmd").read_text() == "keep"
    assert (tmp_path / "docs" / "x.mmd").read_text() == "keep"


@pytest.mark.parametrize("src", ["", "  \n\t", None, 5, b"x", "é" * (128 * 1024 + 1), "a" * (256 * 1024 + 1)])
def test_bad_source_rejected_without_writing(tmp_path, src):
    _err(vd.create, str(tmp_path), "a", src)
    assert _tree(tmp_path) == {"."}
    p = _put(tmp_path, "docs/diagrams/a.mmd", "old")
    _err(vd.save, str(tmp_path), "docs/diagrams/a.mmd", src)
    assert p.read_text() == "old"
    assert os.listdir(p.parent) == ["a.mmd"]


def test_source_of_exactly_256_kib_is_accepted(tmp_path):
    vd.create(str(tmp_path), "big", "a" * (256 * 1024))


def test_symlinked_file_not_read_or_overwritten(tmp_path):
    proj, out = tmp_path / "proj", tmp_path / "out"
    out.mkdir()
    secret = out / "secret.txt"
    secret.write_text("TOPSECRET")
    (proj / "docs" / "diagrams").mkdir(parents=True)
    (proj / "docs" / "diagrams" / "x.mmd").symlink_to(secret)
    e = _err(vd.read, str(proj), "docs/diagrams/x.mmd")
    assert "TOPSECRET" not in e.args[0]
    _err(vd.save, str(proj), "docs/diagrams/x.mmd", SRC)
    assert secret.read_text() == "TOPSECRET"
    assert vd.listing(str(proj))["files"] == []


@pytest.mark.parametrize("link", ["docs", "docs/diagrams"])
def test_symlinked_folder_outside_project(tmp_path, link):
    proj, out = tmp_path / "proj", tmp_path / "out"
    (out / "diagrams").mkdir(parents=True)
    (out / "diagrams" / "a.mmd").write_text("OUTSIDE")
    (proj / "docs").mkdir(parents=True)
    if link == "docs":
        (proj / "docs").rmdir()
        (proj / "docs").symlink_to(out)
    else:
        (proj / "docs" / "diagrams").symlink_to(out / "diagrams")
    _err(vd.create, str(proj), "n", SRC)
    _err(vd.read, str(proj), "docs/diagrams/a.mmd")
    _err(vd.save, str(proj), "docs/diagrams/a.mmd", SRC)
    assert vd.listing(str(proj))["files"] == []
    assert os.listdir(out / "diagrams") == ["a.mmd"]
    assert (out / "diagrams" / "a.mmd").read_text() == "OUTSIDE"


# ---- dispatcher ---------------------------------------------------------- #

class FakeHandler:
    def __init__(self, path, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.path = path
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = SimpleNamespace(read=lambda n: raw[:n])
        self.sent = None

    def _json(self, code, obj):
        self.sent = (code, obj)


def _get(root, path):
    h = FakeHandler(path)
    api.handle(h, str(root))
    return h.sent


def _post(root, path, body):
    h = FakeHandler(path, body)
    api.handle_post(h, str(root))
    return h.sent


def test_routes_roundtrip(tmp_path):
    assert _get(tmp_path, "/api/v1/diagrams") == (200, {"ok": True, "files": []})
    code, res = _post(tmp_path, "/api/v1/diagrams", {"name": "a b", "source": SRC})
    assert (code, res) == (200, {"ok": True, "file": "docs/diagrams/a-b.mmd"})
    assert _get(tmp_path, "/api/v1/diagrams")[1]["files"] == ["docs/diagrams/a-b.mmd"]
    code, res = _post(tmp_path, "/api/v1/diagrams/save", {"file": res["file"], "source": "graph LR\n A-->B"})
    assert code == 200 and res["ok"] is True
    code, res = _get(tmp_path, "/api/v1/diagrams/file?file=docs/diagrams/a-b.mmd")
    assert code == 200 and res["source"] == "graph LR\n A-->B"


def test_routes_translate_errors(tmp_path):
    assert _get(tmp_path, "/api/v1/diagrams/file?file=docs/diagrams/no.mmd")[0] == 404
    code, res = _get(tmp_path, "/api/v1/diagrams/file?file=../x.mmd")
    assert code == 400 and res["ok"] is False and res["reason"]
    assert _post(tmp_path, "/api/v1/diagrams", {"name": "a", "source": " "})[0] == 400
    assert _post(tmp_path, "/api/v1/diagrams/save", {"file": "README.mmd", "source": SRC})[0] == 400
    assert _tree(tmp_path) == {"."}


def test_route_accepts_source_of_256_kib(tmp_path):
    code, _ = _post(tmp_path, "/api/v1/diagrams", {"name": "big", "source": "a" * (256 * 1024)})
    assert code == 200

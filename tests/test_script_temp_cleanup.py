"""Atomic writes outside edit_session: a failed write or rename leaves no .tmp- file
behind and the old target untouched; a good write produces the same bytes as before."""

import builtins
import contextlib
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))

import board_run  # noqa: E402
import board_setup  # noqa: E402
import chat_versions  # noqa: E402
import datasheet  # noqa: E402
import doc_tools  # noqa: E402
import netloom  # noqa: E402
import part_archive  # noqa: E402
import settings_store  # noqa: E402
import view_autosave  # noqa: E402
import view_git  # noqa: E402
import view_history  # noqa: E402
import view_prices  # noqa: E402
import view_review  # noqa: E402

OLD = b'{"old": "\xc3\xa4"}\n'
FINDING = {"ref": "R1", "severity": "warn", "text": "t"}


def _tmp_entries(folder):
    return [n for n in os.listdir(folder) if ".tmp" in n]


def _boom(*a, **k):
    raise RuntimeError("boom")


class _FailingFile:
    """the temp file as the code sees it: every write raises (not an OSError)."""

    def __init__(self, fh):
        self._fh = fh

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._fh.close()
        return False

    def write(self, _data):
        raise RuntimeError("boom")


def _failing_writes(monkeypatch, module):
    """make every write into a .tmp- file fail, for both open() and os.fdopen()."""
    real_fdopen = os.fdopen

    def fdopen(fd, *a, **k):
        return _FailingFile(real_fdopen(fd, *a, **k))

    def fake_open(path, *a, **k):
        fh = builtins.open(path, *a, **k)
        return _FailingFile(fh) if ".tmp" in str(path) else fh
    monkeypatch.setattr(os, "fdopen", fdopen)
    monkeypatch.setattr(module, "open", fake_open, raising=False)


def _chat(root):
    chat_versions._save(root, "main", {"superseded": ["a"]})


def _prices(root):
    view_prices.save(root, {"manual": {"C1": 1.5}})


def _pro(root):
    board_setup._write_pro(os.path.join(root, "b.kicad_pro"), {"a": 1})


def _index(root):
    datasheet._write_index(root, {"k": "ü"})


def _review(root):
    view_review.dismiss(root, {"finding": dict(FINDING)})


def _store(root):
    board_run._store(root, {"id": "x", "updated": ""})


def _gate(root):
    os.makedirs(netloom.state_path(root, "workflow"), exist_ok=True)
    board_run._write_gate(root, {"id": "r", "channel": "c"}, 0, "q?", ["a"])


def _archive(root):
    part_archive._write(os.path.join(root, "p.txt"), "hello\n")


def _settings(root):
    settings_store.write({"model": "m1"})


def _git(root):
    view_git.set_auto(root, True)


def _autosave(root):
    view_autosave.put(root, {"kind": "sim", "name": "a", "data": {"x": 1}})


# name -> (call, target path, module whose open() writes the temp file)
SITES = {
    "chat_versions": (_chat, lambda r: chat_versions._path(r, "main"), chat_versions),
    "view_prices": (_prices, lambda r: view_prices._path(r), view_prices),
    "board_setup": (_pro, lambda r: os.path.join(r, "b.kicad_pro"), board_setup),
    "datasheet_index": (_index, lambda r: os.path.join(r, datasheet.SHEET_DIR, datasheet.INDEX_FILE),
                        datasheet),
    "view_review": (_review, lambda r: os.path.join(r, view_review.REVIEW_FILE), view_review),
    "board_run_store": (_store, lambda r: board_run._path(r), board_run),
    "board_run_gate": (_gate, lambda r: os.path.join(netloom.state_path(r, "workflow"), "gate.json"), board_run),
    "part_archive": (_archive, lambda r: os.path.join(r, "p.txt"), part_archive),
    "settings_store": (_settings, lambda r: settings_store.path(), settings_store),
    "view_git": (_git, lambda r: os.path.join(r, view_git.MODE_FILE), view_git),
    "view_autosave": (_autosave, lambda r: view_autosave._path(r, "sim", "a"), view_autosave),
}


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "proj"
    r.mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "home" / "settings.json"))
    monkeypatch.setattr(view_git, "status", lambda root: {})
    os.makedirs(os.path.join(str(r), datasheet.SHEET_DIR))
    return str(r)


def _seed(target):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as fh:
        fh.write(OLD)


@pytest.mark.parametrize("name", sorted(SITES))
def test_write_failure_cleans_up(name, root, monkeypatch):
    call, target, module = SITES[name]
    t = target(root)
    _seed(t)
    _failing_writes(monkeypatch, module)
    with pytest.raises(RuntimeError):
        call(root)
    assert _tmp_entries(os.path.dirname(t)) == []
    with open(t, "rb") as fh:
        assert fh.read() == OLD


@pytest.mark.parametrize("name", sorted(SITES))
def test_rename_failure_cleans_up(name, root, monkeypatch):
    call, target, _module = SITES[name]
    t = target(root)
    _seed(t)
    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(RuntimeError):
        call(root)
    assert _tmp_entries(os.path.dirname(t)) == []
    with open(t, "rb") as fh:
        assert fh.read() == OLD


EXACT = {
    "chat_versions": b'{"superseded": ["a"]}',
    "view_prices": b'{\n "manual": {\n  "C1": 1.5\n }\n}\n',
    "board_setup": b'{\n  "a": 1\n}\n',
    "datasheet_index": '{"k": "ü"}'.encode("utf-8"),
    "part_archive": b"hello\n",
    # the seed's other key is kept; a folder without a repository gets the answer "yes"
    "view_git": b'{"old": "\\u00e4", "auto": true, "versions": "yes"}',
}


@pytest.mark.parametrize("name", sorted(SITES))
def test_success_bytes_unchanged(name, root):
    call, target, _module = SITES[name]
    t = target(root)
    _seed(t)
    call(root)
    assert _tmp_entries(os.path.dirname(t)) == []
    with open(t, "rb") as fh:
        got = fh.read()
    if name in EXACT:
        assert got == EXACT[name]
        return
    data = json.loads(got)
    if name == "view_review":
        assert got == (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
        assert data["dismissed"][view_review.finding_id(FINDING)]["ref"] == "R1"
    elif name == "board_run_store":
        assert got == (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
        assert data["id"] == "x"
    elif name == "board_run_gate":
        assert got == (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")
        assert data["stage"].startswith("Board run: ")
    elif name == "settings_store":
        assert got == json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8")
        assert data["agent"]["model"] == "m1"
        assert os.stat(t).st_mode & 0o777 == 0o600
    elif name == "view_autosave":
        assert got == json.dumps(data, ensure_ascii=False).encode("utf-8")
        assert data["data"] == {"x": 1}


# ---- doc_tools.document ----------------------------------------------------- #

@pytest.fixture
def pdf(tmp_path, monkeypatch):
    p = tmp_path / "d.pdf"
    p.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setattr(doc_tools, "extract", lambda path: (["page"], []))
    return str(p)


def test_document_cleans_up_non_oserror(pdf, monkeypatch):
    _failing_writes(monkeypatch, doc_tools)
    with pytest.raises(RuntimeError):
        doc_tools.document(pdf)
    assert _tmp_entries(os.path.dirname(pdf)) == []
    assert not os.path.exists(pdf + doc_tools.CACHE_SUFFIX)


def test_document_rename_failure_keeps_old_cache(pdf, monkeypatch):
    cache = pdf + doc_tools.CACHE_SUFFIX
    with open(cache, "wb") as fh:
        fh.write(OLD)
    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(RuntimeError):
        doc_tools.document(pdf)
    assert _tmp_entries(os.path.dirname(pdf)) == []
    with open(cache, "rb") as fh:
        assert fh.read() == OLD


def test_document_oserror_still_returns(pdf, monkeypatch):
    def fail(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(os, "replace", fail)
    assert doc_tools.document(pdf)["pages"] == ["page"]
    assert _tmp_entries(os.path.dirname(pdf)) == []


def test_document_success_bytes(pdf):
    doc_tools.document(pdf)
    with open(pdf + doc_tools.CACHE_SUFFIX, "rb") as fh:
        got = fh.read()
    data = json.loads(got)
    assert got == json.dumps(data, ensure_ascii=False).encode("utf-8")
    assert data["pages"] == ["page"]


# ---- view_history.restore ---------------------------------------------------- #

class FakeApi:
    _LOADERS = {"k": (None, lambda src: None)}

    def resolve_rel(self, root, rel, ext):
        return os.path.join(root, rel)

    def write_attributed(self, rel, dest, body, write):
        return write(), None

    def document(self, root, kind, rel):
        return {}


@pytest.fixture
def hist(root, monkeypatch):
    src = os.path.join(root, "src.bin")
    with open(src, "wb") as fh:
        fh.write(b"NEW")
    dest = os.path.join(root, "f.x")
    _seed(dest)
    es = view_history.edit_session
    monkeypatch.setattr(view_history, "_kind", lambda rel: (".x", "k"))
    monkeypatch.setattr(view_history, "_copy_path", lambda r, rel, s: src)
    monkeypatch.setattr(es, "project_lock", lambda r: contextlib.nullcontext())
    monkeypatch.setattr(es, "read_ledger", lambda p: [])
    monkeypatch.setattr(es, "write_ledger", lambda p, e: None)
    monkeypatch.setattr(es, "ledger_path", lambda r: "l")
    monkeypatch.setattr(view_history.file_history, "record_version", lambda *a, **k: "v")
    return root, dest


def test_history_restore_success(hist):
    root, dest = hist
    view_history.restore(root, "f.x", "s", FakeApi())
    with open(dest, "rb") as fh:
        assert fh.read() == b"NEW"
    assert _tmp_entries(root) == []


def test_history_restore_copy_failure(hist, monkeypatch):
    root, dest = hist
    real = view_history.shutil.copyfile

    def partial(src, tmp):
        real(src, tmp)
        raise RuntimeError("boom")
    monkeypatch.setattr(view_history.shutil, "copyfile", partial)
    with pytest.raises(RuntimeError):
        view_history.restore(root, "f.x", "s", FakeApi())
    assert _tmp_entries(root) == []
    with open(dest, "rb") as fh:
        assert fh.read() == OLD


def test_history_restore_rename_failure(hist, monkeypatch):
    root, dest = hist
    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(RuntimeError):
        view_history.restore(root, "f.x", "s", FakeApi())
    assert _tmp_entries(root) == []
    with open(dest, "rb") as fh:
        assert fh.read() == OLD

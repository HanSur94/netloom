"""edit_session atomic writes: a failed write or rename leaves no .tmp- file behind and
the old target untouched; a good write produces the same bytes as before."""

import builtins
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))

import edit_session  # noqa: E402
import sch_model  # noqa: E402

SAMPLE = os.path.join(HERE, "..", "samples", "rc_led", "rc_led.kicad_sch")
OLD = b'{"old": "\xc3\xa4"}\n'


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


def _failing_writes(monkeypatch):
    def fake_open(path, *a, **k):
        fh = builtins.open(path, *a, **k)
        return _FailingFile(fh) if ".tmp-" in str(path) else fh
    monkeypatch.setattr(edit_session, "open", fake_open, raising=False)


class _FakeModel:
    _saved_text = "old\n"

    def apply_ops(self, ops):
        return {"applied": ["x"]}

    def inverse_of(self, applied):
        return ["inv"]

    def rewrite_ops(self, ops, applied):
        return ops

    def dumps(self):
        return "new\n"


def _json(root):
    edit_session.write_json(os.path.join(root, "w", "t.out"), {"k": "ü"})


def _ledger(root):
    edit_session.write_ledger(os.path.join(root, "w", "t.out"), [{"a": "ü"}, {"b": 2}])


def _atomic(root):
    edit_session._write_atomic(os.path.join(root, "w", "t.out"), "hello\n")


def _backup(root):
    edit_session.backup_once(os.path.join(root, "w", "b.kicad_sch"), "s1", root)


def _save(root):
    m = sch_model.SchModel.load(os.path.join(root, "w", "t.out"), project=root)
    m.dumps = lambda: m.text + "; edited\n"
    m._history = lambda first=False: None
    m.save()


def _replay(root):
    edit_session._replay(root, [{"op": "o", "path": "t.out", "forward": [],
                                 "inverse": [], "seq": 1}], [0], True, set())


def _blob(root):
    edit_session.blob_put(root, "blob text\n")


# name -> (call, expected bytes after a good write)
SITES = {
    "write_json": (_json, b'{"k": "\xc3\xbc"}\n'),
    "write_ledger": (_ledger, b'{"a": "\xc3\xbc"}\n{"b": 2}\n'),
    "_write_atomic": (_atomic, b"hello\n"),
    "backup_once": (_backup, b"SRC"),
    "save": (_save, None),
    "replay": (_replay, b"new\n"),
}


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = tmp_path / "proj"
    (r / "w").mkdir(parents=True)
    (r / "w" / "b.kicad_sch").write_bytes(b"SRC")
    monkeypatch.setattr(edit_session, "_load_model", lambda p, rel: _FakeModel())
    return str(r)


def _target(root, name):
    if name == "backup_once":
        return edit_session.common.backup_path(root, os.path.join(root, "w", "b.kicad_sch"))
    if name == "replay":
        return os.path.join(root, "t.out")
    return os.path.join(root, "w", "t.out")


def _seed(root, name):
    t = _target(root, name)
    if name == "save":
        with open(SAMPLE, "rb") as fh:
            old = fh.read()
    else:
        old = OLD
    os.makedirs(os.path.dirname(t), exist_ok=True)
    with open(t, "wb") as fh:
        fh.write(old)
    return t, old


def _tmp_entries(root):
    return [n for _d, ds, fs in os.walk(root) for n in ds + fs if ".tmp-" in n]


@pytest.mark.parametrize("name", sorted(SITES))
def test_write_failure_cleans_up(name, root, monkeypatch):
    t, old = _seed(root, name)
    _failing_writes(monkeypatch)
    if name == "backup_once":
        monkeypatch.setattr(edit_session.shutil, "copyfile", _boom)
    with pytest.raises(RuntimeError):
        SITES[name][0](root)
    assert _tmp_entries(root) == []
    with open(t, "rb") as fh:
        assert fh.read() == old


@pytest.mark.parametrize("name", sorted(SITES))
def test_rename_failure_cleans_up(name, root, monkeypatch):
    t, old = _seed(root, name)
    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(RuntimeError):
        SITES[name][0](root)
    assert _tmp_entries(root) == []
    with open(t, "rb") as fh:
        assert fh.read() == old


@pytest.mark.parametrize("name", sorted(SITES))
def test_success_bytes_unchanged(name, root):
    t, old = _seed(root, name)
    SITES[name][0](root)
    assert _tmp_entries(root) == []
    with open(t, "rb") as fh:
        got = fh.read()
    assert got == (old + b"; edited\n" if name == "save" else SITES[name][1])


def test_blob_put_write_failure(root, monkeypatch):
    _failing_writes(monkeypatch)
    with pytest.raises(RuntimeError):
        _blob(root)
    assert _tmp_entries(root) == []


def test_blob_put_rename_failure(root, monkeypatch):
    monkeypatch.setattr(os, "replace", _boom)
    with pytest.raises(RuntimeError):
        _blob(root)
    assert _tmp_entries(root) == []


def test_blob_put_success_bytes(root):
    _blob(root)
    path = os.path.join(edit_session.workflow_dir(root), edit_session.BLOB_DIR,
                        edit_session._sha("blob text\n"))
    with open(path, "rb") as fh:
        assert fh.read() == b"blob text\n"
    assert _tmp_entries(root) == []

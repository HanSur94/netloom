"""per-thread model/effort sidecar (python3 -m pytest tests/test_chat_threads.py)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import chat_threads as ct  # noqa: E402
import netloom as ev  # noqa: E402

TID = "0123abcd"
NONE = {"model": "", "effort": ""}
ROW = '{"role":"user","text":"hi","ts":1}\n'


def tree(root):
    return sorted(os.path.relpath(os.path.join(d, f), root)
                  for d, _, fs in os.walk(root) for f in fs)


def test_roundtrip_and_paths(tmp_path):
    root = str(tmp_path)
    assert ct.read(root, TID) == NONE
    ct.write(root, TID, model="opus", effort="high")
    ct.write(root, "main", model="sonnet")
    assert ct.read(root, TID) == {"model": "opus", "effort": "high"}
    assert ct.read(root, "main") == {"model": "sonnet", "effort": ""}
    assert ct.read(root, "ffffffff") == NONE
    assert not ct.sidecar_path(root, TID).endswith(".jsonl")
    assert os.path.dirname(ct.sidecar_path(root, TID)) == os.path.join(root, ".netloom", "chats")
    assert os.path.dirname(ct.sidecar_path(root, "main")) == os.path.join(root, ".netloom")
    assert tree(root) == sorted(
        os.path.relpath(ct.sidecar_path(root, c), root) for c in (TID, "main"))


def test_transcript_untouched(tmp_path):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, ".netloom", "chats"))
    tp = ev.chat_path(root, TID)
    data = ROW.encode()
    with open(tp, "wb") as fh:
        fh.write(data)
    ct.write(root, TID, model="opus", effort="low")
    with open(tp, "rb") as fh:
        assert fh.read() == data
    ct.write(root, "aaaaaaaa", model="opus")
    assert not os.path.exists(ev.chat_path(root, "aaaaaaaa"))


def test_list_channels_unaffected(tmp_path):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, ".netloom", "chats"))
    with open(ev.chat_path(root, TID), "w") as fh:
        fh.write(ROW)
    before = ev.list_channels(root)
    ct.write(root, TID, model="opus")
    ct.write(root, "main", effort="low")
    ct.write(root, "aaaaaaaa", model="x")  # thread without transcript
    assert ev.list_channels(root) == before


@pytest.mark.parametrize("content", [b"", b"{nope", b"[1]", b'"s"',
                                     b'{"model": 5, "effort": ["x"]}',
                                     b'{"model": "bad model!", "effort": "max"}'])
def test_corrupt_sidecar_reads_as_none(tmp_path, content):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, ".netloom", "chats"))
    with open(ev.chat_path(root, TID), "w") as fh:
        fh.write(ROW)
    sp = ct.sidecar_path(root, TID)
    with open(sp, "wb") as fh:
        fh.write(content)
    assert ct.read(root, TID) == NONE
    with open(sp, "rb") as fh:
        assert fh.read() == content
    assert tree(root) == sorted([".netloom/chats/%s.jsonl" % TID, os.path.relpath(sp, root)])
    assert ev.read_chat_tail(root, TID)


def test_partial_valid_fields_survive(tmp_path):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, ".netloom", "chats"))
    with open(ct.sidecar_path(root, TID), "w") as fh:
        fh.write('{"model": "opus", "effort": 3}')
    assert ct.read(root, TID) == {"model": "opus", "effort": ""}


def test_partial_update_and_clear(tmp_path):
    root = str(tmp_path)
    ct.write(root, TID, model="opus", effort="high")
    ct.write(root, TID, model="sonnet")
    assert ct.read(root, TID) == {"model": "sonnet", "effort": "high"}
    ct.write(root, TID, effort="low")
    assert ct.read(root, TID) == {"model": "sonnet", "effort": "low"}
    ct.write(root, TID, model="")
    assert ct.read(root, TID) == {"model": "", "effort": "low"}
    ct.write(root, TID, effort="")
    assert ct.read(root, TID) == NONE


@pytest.mark.parametrize("cid", ["../x", "ABCDEF12", "", "chats/../x", "abc"])
def test_invalid_channel_refused(tmp_path, cid):
    root = str(tmp_path)
    with pytest.raises(ValueError):
        ct.read(root, cid)
    with pytest.raises(ValueError):
        ct.write(root, cid, model="opus")
    assert tree(root) == []


@pytest.mark.parametrize("kw", [dict(model="a b"), dict(model="x" * 65),
                                dict(model=5), dict(model=None, effort="max"),
                                dict(effort="HIGH"), dict(effort=1),
                                dict(model="ok", effort="max")])
def test_invalid_values_keep_previous(tmp_path, kw):
    root = str(tmp_path)
    ct.write(root, TID, model="opus", effort="high")
    sp = ct.sidecar_path(root, TID)
    with open(sp, "rb") as fh:
        before = fh.read()
    with pytest.raises(ValueError):
        ct.write(root, TID, **kw)
    with open(sp, "rb") as fh:
        assert fh.read() == before


def test_atomic_no_temp_left(tmp_path):
    root = str(tmp_path)
    ct.write(root, TID, model="opus")
    ct.write(root, TID, model="sonnet")
    assert os.listdir(os.path.join(root, ".netloom", "chats")) == [
        os.path.basename(ct.sidecar_path(root, TID))]


def test_name_archived_roundtrip_keeps_other_fields(tmp_path):
    root = str(tmp_path)
    assert ct.read_meta(root, TID) == {"name": "", "archived": False}
    ct.write(root, TID, model="opus")
    ct.write(root, TID, name="  Plan  ")
    ct.write(root, TID, archived=True)
    assert ct.read_meta(root, TID) == {"name": "Plan", "archived": True}
    assert ct.read(root, TID) == {"model": "opus", "effort": ""}
    ct.write(root, TID, effort="high")
    assert ct.read_meta(root, TID) == {"name": "Plan", "archived": True}
    ct.write(root, TID, name="", archived=False)
    assert ct.read_meta(root, TID) == {"name": "", "archived": False}
    assert ct.read(root, TID)["model"] == "opus"


def test_name_cut_to_80_and_bad_values(tmp_path):
    root = str(tmp_path)
    ct.write(root, TID, name="x" * 200)
    assert ct.read_meta(root, TID)["name"] == "x" * 80
    with pytest.raises(ValueError):
        ct.write(root, TID, name=5)
    with pytest.raises(ValueError):
        ct.write(root, TID, archived="yes")
    assert ct.read_meta(root, TID) == {"name": "x" * 80, "archived": False}


def test_meta_read_never_rewrites(tmp_path):
    root = str(tmp_path)
    path = ct.sidecar_path(root, "main")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write('{"model": "opus"}')
    os.utime(path, (1, 1))
    assert ct.read_meta(root, "main") == {"name": "", "archived": False}
    assert open(path).read() == '{"model": "opus"}'
    assert os.stat(path).st_mtime == 1

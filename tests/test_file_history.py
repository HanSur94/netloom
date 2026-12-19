"""pytest checks for file_history (record, prune, list)."""
import datetime
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import file_history  # noqa: E402

REL = "sub/dir/board.kicad_sch"
FIXED = datetime.datetime(2026, 3, 4, 5, 6, 7, 89000, tzinfo=datetime.timezone.utc)


def make_project(tmp_path, rel=REL, data=b"v1"):
    src = tmp_path / rel
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(data)
    return str(tmp_path)


def hist_dir(project, rel=REL):
    return os.path.join(project, ".netloom", "history", *rel.split("/"))


def record(project, rel=REL, **kw):
    kw.setdefault("author", "user")
    return file_history.record_version(project, rel, **kw)


def test_record_creates_copy_and_sidecar(tmp_path):
    project = make_project(tmp_path, data=b"\x00bytes\xff")
    version, warning = record(project, summary="hello", now=lambda: FIXED)
    assert warning is None
    names = sorted(os.listdir(hist_dir(project)))
    ts = version["timestamp"]
    assert names == sorted([ts + ".kicad_sch", ts + ".json"])
    with open(os.path.join(hist_dir(project), ts + ".kicad_sch"), "rb") as fh:
        assert fh.read() == b"\x00bytes\xff"
    with open(os.path.join(hist_dir(project), ts + ".json"), encoding="utf-8") as fh:
        meta = json.load(fh)
    assert meta["author"] == "user" and meta["thread"] is None
    assert meta["summary"] == "hello"


def test_timestamp_format_utc_ms(tmp_path):
    project = make_project(tmp_path)
    version, _ = record(project, now=lambda: FIXED)
    ts = version["timestamp"]
    assert re.fullmatch(r"[A-Za-z0-9_-]+", ts)
    assert ts.startswith("20260304") and "050607" in ts and "089" in ts


def test_agent_thread_kept_and_generated(tmp_path):
    project = make_project(tmp_path)
    v1, _ = record(project, author="agent", thread="t-1")
    assert v1["thread"] == "t-1"
    for bad in (None, "", "   "):
        v, _ = record(project, author="agent", thread=bad)
        assert isinstance(v["thread"], str) and v["thread"].strip()
    v, _ = record(project, author="user", thread="ignored")
    assert v["thread"] is None


def test_summary_normalised(tmp_path):
    project = make_project(tmp_path)
    v, _ = record(project, summary="a\nb\r\nc\x00d\te")
    assert "\n" not in v["summary"] and "\r" not in v["summary"]
    assert all(ord(c) >= 32 for c in v["summary"])
    v, _ = record(project, summary="x" * 5000)
    assert 0 < len(v["summary"]) <= file_history.MAX_SUMMARY_LEN
    for empty in ("", None, " \n "):
        v, _ = record(project, summary=empty)
        assert v["summary"]


def test_same_millisecond_distinct(tmp_path):
    project = make_project(tmp_path)
    vs = [record(project, summary=str(i), now=lambda: FIXED)[0] for i in range(3)]
    stamps = [v["timestamp"] for v in vs]
    assert len(set(stamps)) == 3 and stamps == sorted(stamps)
    assert len(os.listdir(hist_dir(project))) == 6
    listed = file_history.list_versions(project, REL)
    assert [v["summary"] for v in listed] == ["2", "1", "0"]


def test_prune_to_50_oldest_removed_other_file_untouched(tmp_path):
    project = make_project(tmp_path)
    other = "other.kicad_pcb"
    make_project(tmp_path, other)
    record(project, other)
    before = sorted(os.listdir(hist_dir(project, other)))
    first, _ = record(project, summary="first")
    for i in range(50):
        record(project, summary="n%d" % i)
    names = os.listdir(hist_dir(project))
    assert len([n for n in names if n.endswith(".kicad_sch")]) == 50
    assert len([n for n in names if n.endswith(".json")]) == 50
    assert not any(n.startswith(first["timestamp"]) for n in names)
    assert sorted(os.listdir(hist_dir(project, other))) == before


def test_failed_write_keeps_existing_versions(tmp_path, monkeypatch):
    project = make_project(tmp_path)
    for _ in range(file_history.MAX_VERSIONS):
        record(project)
    before = sorted(os.listdir(hist_dir(project)))

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(file_history, "_write_json", boom)
    version, warning = record(project)
    assert version is None and warning
    assert sorted(os.listdir(hist_dir(project))) == before


def test_list_empty_cases(tmp_path):
    project = make_project(tmp_path)
    assert file_history.list_versions(project, REL) == []
    record(project)
    assert file_history.list_versions(project, "nope.kicad_sch") == []


def test_list_newest_first_with_fields(tmp_path):
    project = make_project(tmp_path)
    record(project, summary="a")
    record(project, author="agent", thread="th", summary="b")
    listed = file_history.list_versions(project, REL)
    assert [v["summary"] for v in listed] == ["b", "a"]
    assert listed[0]["author"] == "agent" and listed[0]["thread"] == "th"
    assert listed[1]["author"] == "user" and listed[1]["thread"] is None
    assert all(v["timestamp"] for v in listed)


def test_list_ignores_junk(tmp_path):
    project = make_project(tmp_path)
    good, _ = record(project, summary="good")
    d = hist_dir(project)
    (open(os.path.join(d, "20200101T000000_000Z.kicad_sch"), "wb")).close()
    open(os.path.join(d, ".tmp-leftover"), "wb").close()
    with open(os.path.join(d, "20200102T000000_000Z.json"), "w") as fh:
        fh.write("{not json")
    with open(os.path.join(d, "20200103T000000_000Z.json"), "w") as fh:
        fh.write("[1]")
    os.mkdir(os.path.join(d, "20200104T000000_000Z.json"))
    listed = file_history.list_versions(project, REL)
    assert [v["timestamp"] for v in listed] == [good["timestamp"]]


def test_unwritable_history_returns_warning(tmp_path):
    project = make_project(tmp_path, data=b"keep")
    os.makedirs(os.path.join(project, ".netloom"))
    with open(os.path.join(project, ".netloom", "history"), "w") as fh:
        fh.write("occupied")
    src = os.path.join(project, REL)
    mtime = os.stat(src).st_mtime_ns
    version, warning = record(project)
    assert version is None and isinstance(warning, str) and warning
    with open(src, "rb") as fh:
        assert fh.read() == b"keep"
    assert os.stat(src).st_mtime_ns == mtime


def test_missing_source_and_bad_args_warn(tmp_path):
    project = str(tmp_path)
    assert record(project, "missing.txt")[1]
    make_project(tmp_path)
    assert record(project, "../escape.txt")[1]
    assert record(project, REL, author="robot")[1]


def test_source_untouched(tmp_path):
    project = make_project(tmp_path)
    src = os.path.join(project, REL)
    st = os.stat(src)
    record(project)
    st2 = os.stat(src)
    assert (st.st_mtime_ns, st.st_size) == (st2.st_mtime_ns, st2.st_size)


def test_json_source_extension(tmp_path):
    project = make_project(tmp_path, "cfg.json", b"{}")
    v, w = record(project, "cfg.json")
    assert w is None
    assert [x["timestamp"] for x in file_history.list_versions(project, "cfg.json")] == [v["timestamp"]]

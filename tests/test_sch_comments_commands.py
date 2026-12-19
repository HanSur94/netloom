"""Comment commands (view_commands + sch_model): create, append, resolve, undo."""

import glob
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import edit_session  # noqa: E402
import sch_model  # noqa: E402
import view_commands as vc  # noqa: E402
from netloomcore import geom  # noqa: E402
from netloomcore.schematic import comments, document, load  # noqa: E402

MSG = 'say "hi" ' + chr(92) + ' back\nline two ümlaut ✓ ' + chr(92) + 'n literal'


_TMP_DIRS = []


def _mkdtemp(prefix):
    """mkdtemp whose result is removed after the test, even when it fails."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TMP_DIRS.append(d)
    return d


@pytest.fixture(autouse=True)
def _remove_tmp_dirs():
    yield
    while _TMP_DIRS:
        shutil.rmtree(_TMP_DIRS.pop(), ignore_errors=True)


def project():
    d = _mkdtemp("sch-comment-")
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d, os.path.join(d, "rc_led.kicad_sch")


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def doc(path):
    return document.load_document(path)[0]


def ledger(d):
    return edit_session.read_ledger(edit_session.ledger_path(d))


def run(d, sch, *cmds):
    return vc.apply("sch", sch, d, list(cmds))


def create(d, sch, anchors, text="first"):
    return run(d, sch, {"op": "add-comment", "anchors": anchors, "text": text})[0]


def carriers(path):
    return load.load_text(read(path).decode()).carriers


def test_create_adds_one_hidden_text_outside_page():
    d, sch = project()
    before = read(sch).decode()
    anchor = doc(sch)["wires"][0]["uuid"]
    res = create(d, sch, [anchor], MSG)
    after = read(sch).decode()
    (carrier,) = carriers(sch)
    node = carrier.node
    block = sch_model.ks.dumps(node)
    assert "(hide yes)" in block and "junction" not in block
    # only the one new element differs: removing its lines gives the old file
    old = sch_model.ks.parse(before)
    new = sch_model.ks.parse(after)
    assert [sch_model.ks.dumps(n) for n in new[1:] if sch_model.ks.dumps(n) != block] \
        == [sch_model.ks.dumps(n) for n in old[1:]]
    d1 = doc(sch)
    assert d1["texts"] == [] and len(d1["comments"]) == 1
    c = d1["comments"][0]
    assert c["id"] == res["id"] and c["anchors"] == [anchor] and c["resolved"] is False
    assert len(c["thread"]) == 1 and c["thread"][0]["text"] == MSG
    ts = c["thread"][0]["ts"]
    assert len(ts) == 20 and ts[10] == "T" and ts.endswith("Z")
    at = [float(a.text) for a in sch_model.ks.child(node, "at")[1:3]]
    assert at[0] > d1["paper"]["w"] and at[1] > d1["paper"]["h"]


def test_bbox_equals_anchored_item_bounds():
    d, sch = project()
    dd = doc(sch)
    sym, wire = dd["symbols"][0], dd["wires"][0]
    box = geom.BBox()
    box.add((sym["bbox"][0], sym["bbox"][1])).add((sym["bbox"][2], sym["bbox"][3]))
    for f in sym["fields"]:
        if not f["hidden"]:
            box.add(tuple(f["at"]))
    wbox = geom.BBox()
    for p in wire["pts"]:
        wbox.add(p)
    both = geom.BBox().merge(box).merge(wbox)
    for anchors, expect in (([sym["uuid"]], box), ([wire["uuid"]], wbox),
                            ([sym["uuid"], wire["uuid"]], both)):
        create(d, sch, anchors)
        assert doc(sch)["comments"][-1]["bbox"] == expect.to_list()


def test_rejected_creates_leave_file_and_ledger_alone():
    d, sch = project()
    anchor = doc(sch)["wires"][0]["uuid"]
    create(d, sch, [anchor])
    carrier_uuid = carriers(sch)[0].uuid
    snap, entries = read(sch), ledger(d)
    bad = [{"anchors": ["nope"], "text": "x"}, {"anchors": [], "text": "x"},
           {"text": "x"}, {"anchors": [anchor], "text": ""},
           {"anchors": [anchor], "text": "  \n"}, {"anchors": [anchor]},
           {"anchors": [carrier_uuid], "text": "x"},
           {"anchors": [anchor, "nope"], "text": "x"}]
    for cmd in bad:
        with pytest.raises(vc.CommandError):
            run(d, sch, dict(cmd, op="add-comment"))
    assert read(sch) == snap and ledger(d) == entries


def test_append_keeps_thread_and_roundtrips_text():
    d, sch = project()
    anchor = doc(sch)["wires"][0]["uuid"]
    cid = create(d, sch, [anchor], MSG)["id"]
    first = doc(sch)["comments"][0]["thread"]
    run(d, sch, {"op": "comment-reply", "id": cid, "text": MSG + "2"})
    thread = doc(sch)["comments"][0]["thread"]
    assert thread[:1] == first and len(thread) == 2
    assert thread[1]["text"] == MSG + "2" and thread[1]["ts"]
    assert thread[0]["text"] == MSG
    snap, entries = read(sch), ledger(d)
    for cmd in ({"id": "nope", "text": "x"}, {"id": cid, "text": ""}):
        with pytest.raises(vc.CommandError):
            run(d, sch, dict(cmd, op="comment-reply"))
    assert read(sch) == snap and ledger(d) == entries


def test_resolve_reopen_change_only_resolved():
    d, sch = project()
    anchor = doc(sch)["wires"][0]["uuid"]
    cid = create(d, sch, [anchor])["id"]
    run(d, sch, {"op": "comment-reply", "id": cid, "text": "more"})
    base = doc(sch)["comments"][0]
    carrier = carriers(sch)[0]
    run(d, sch, {"op": "comment-resolve", "id": cid})
    got = doc(sch)["comments"][0]
    assert got["resolved"] is True
    assert {k: v for k, v in got.items() if k != "resolved"} == \
        {k: v for k, v in base.items() if k != "resolved"}
    after = carriers(sch)[0]
    assert after.uuid == carrier.uuid
    assert sch_model.ks.values(after.node, "at") == sch_model.ks.values(carrier.node, "at")
    run(d, sch, {"op": "comment-reopen", "id": cid})
    assert doc(sch)["comments"][0] == base
    for op in ("comment-resolve", "comment-reopen"):
        with pytest.raises(vc.CommandError):
            run(d, sch, {"op": op, "id": "nope"})


def test_undo_redo_restore_state():
    d, sch = project()
    orig = read(sch)
    anchor = doc(sch)["wires"][0]["uuid"]
    cid = create(d, sch, [anchor], MSG)["id"]
    created, c0 = read(sch), doc(sch)["comments"]
    run(d, sch, {"op": "undo"})
    assert read(sch) == orig
    run(d, sch, {"op": "redo"})
    assert read(sch) == created and doc(sch)["comments"] == c0
    run(d, sch, {"op": "comment-reply", "id": cid, "text": "r"})
    run(d, sch, {"op": "undo"})
    assert doc(sch)["comments"] == c0
    run(d, sch, {"op": "comment-resolve", "id": cid})
    run(d, sch, {"op": "undo"})
    assert doc(sch)["comments"] == c0
    run(d, sch, {"op": "redo"})
    assert doc(sch)["comments"][0]["resolved"] is True


def test_damaged_carrier_untouched_by_other_comment_commands():
    d, sch = project()
    anchor = doc(sch)["wires"][0]["uuid"]
    create(d, sch, [anchor])
    text = read(sch).decode()
    (good,) = carriers(sch)
    block = sch_model.ks.dumps(good.node)
    damaged = block.replace(comments.PREFIX, comments.PREFIX + "{not json ", 1)
    damaged = damaged.replace(good.uuid, "dead-1")
    indented = "".join("\t" + line + "\n" for line in damaged.split("\n"))
    with open(sch, "w", encoding="utf-8") as fh:
        fh.write(text.replace("\t(sheet_instances", indented + "\t(sheet_instances", 1))
    assert len(carriers(sch)) == 2
    cid = [c["id"] for c in doc(sch)["comments"]][0]
    run(d, sch, {"op": "comment-reply", "id": cid, "text": "x"})
    run(d, sch, {"op": "comment-resolve", "id": cid})
    assert any(c.uuid == "dead-1" and c.text.startswith(comments.PREFIX + "{not json")
               for c in carriers(sch))


def test_samples_roundtrip_byte_identical_and_no_comment_content():
    paths = glob.glob(os.path.join(ROOT, "samples", "**", "*.kicad_sch"), recursive=True)
    assert paths
    for path in paths:
        if os.path.basename(path) in ("orient.kicad_sch", "cleanup.kicad_sch"):
            continue    # hand-formatted / generated samples: the writer normalises them on first save
        assert sch_model.SchModel.load(path).dumps() == read(path).decode(), path
    d, sch = project()
    run(d, sch, {"op": "add-wire", "points": [[200, 20], [210, 20]]})
    assert carriers(sch) == [] and comments.PREFIX.encode() not in read(sch)

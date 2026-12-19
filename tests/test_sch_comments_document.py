"""Comment carriers in the read model: hidden text drawings with a JSON payload."""

import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

from netloomcore import sexpr  # noqa: E402
from netloomcore.schematic import comments, document, load  # noqa: E402
import view_search  # noqa: E402

HEAD = '(kicad_sch (version 20250114) (generator "eeschema") (uuid "root") (paper "A4")\n'
WIRE = '(wire (pts (xy 10 10) (xy 30 10)) (uuid "w1"))\n'


def payload(cid="c1", text="hello", **over):
    p = {"id": cid, "anchors": ["w1"], "bbox": [10, 10, 30, 10], "resolved": False,
         "thread": [{"text": text, "ts": "2026-01-02T03:04:05Z"}]}
    p.update(over)
    return p


def carrier_item(text, uuid, hidden="(hide yes)", at="500 500 0"):
    return ('(text "%s" (exclude_from_sim no) (at %s) (effects (font (size 1.27 1.27)) %s)'
            ' (uuid "%s"))\n' % (comments.sexpr_quote(text), at, hidden, uuid))


def doc_of(*items):
    text = HEAD + "".join(items) + ")\n"
    return document.build(load.load_text(text))


def test_two_carriers_listed_in_file_order():
    doc = doc_of(WIRE, carrier_item(comments.encode(payload("a", "one")), "u1"),
                 carrier_item(comments.encode(payload("b", "two", resolved=True)), "u2"))
    assert [c["id"] for c in doc["comments"]] == ["a", "b"]
    first = doc["comments"][0]
    assert set(first) == {"id", "anchors", "bbox", "resolved", "thread"}
    assert first["thread"] == [{"text": "one", "ts": "2026-01-02T03:04:05Z"}]
    assert doc["comments"][1]["resolved"] is True


def test_samples_have_empty_comments():
    paths = glob.glob(os.path.join(ROOT, "samples", "**", "*.kicad_sch"), recursive=True)
    assert paths
    for path in paths:
        doc, _ = document.load_document(path)
        assert doc["comments"] == [], path


def test_carriers_invisible_to_texts_bbox_nets():
    plain = doc_of(WIRE)
    with_c = doc_of(WIRE, carrier_item(comments.encode(payload()), "u1"))
    assert with_c["texts"] == [] and with_c["comments"]
    assert with_c["bbox"] == plain["bbox"]
    assert with_c["nets"] == plain["nets"]
    assert ({k: v for k, v in with_c.items() if k != "comments"}
            == {k: v for k, v in plain.items() if k != "comments"})


def test_search_ignores_comment_message_text():
    doc = doc_of(WIRE, carrier_item(comments.encode(payload(text="zebrafinkword")), "u1"))
    hits = []
    view_search._search_sch(doc, "a.kicad_sch", "zebrafinkword", hits)
    assert hits == []


def test_damaged_carriers_skipped_everywhere():
    good = comments.encode(payload("ok"))
    broken = [comments.PREFIX + "{not json",
              comments.encode({k: v for k, v in payload().items() if k != "thread"}),
              comments.encode({k: v for k, v in payload().items() if k != "resolved"})]
    items = [carrier_item(t, "b%d" % i) for i, t in enumerate(broken)]
    doc = doc_of(*items, carrier_item(good, "g"))
    assert [c["id"] for c in doc["comments"]] == ["ok"]
    assert doc["texts"] == []


def test_visible_text_stays_text():
    json_text = carrier_item('{"id": "x", "anchors": []}', "v2", hidden="")
    hidden_plain = carrier_item("just a note", "v3")
    doc = doc_of(json_text, hidden_plain)
    assert doc["comments"] == []
    assert [t["uuid"] for t in doc["texts"]] == ["v2", "v3"]


def test_carrier_detected_without_hide_flag():
    """KiCad drops the hide flag of schematic texts when it rewrites the file."""
    for hidden in ("", "hide"):
        doc = doc_of(carrier_item(comments.encode(payload()), "u1", hidden=hidden))
        assert len(doc["comments"]) == 1 and doc["texts"] == []


def test_encode_roundtrip_through_sexpr():
    msg = 'say "hi" ' + chr(92) + ' back\nslash and ümlaut ✓ ' + chr(92) + 'n literal'
    text = comments.encode(payload(text=msg))
    tree = sexpr.parse('(text "%s")' % comments.sexpr_quote(text))
    got = comments.decode(sexpr.unescape(tree[1].text))
    assert got["thread"][0]["text"] == msg
    assert json.loads(text[len(comments.PREFIX):])["thread"][0]["text"] == msg

#!/usr/bin/env python3
"""assert checks for G3b mermaid blocks (parse_mermaid_blocks, chat seg,
diagram store + page wiring)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
              "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PAGE = os.path.join(ROOT, "scripts", "netloom", "netloom_page.html")
SRC = os.path.join(ROOT, "scripts", "netloom", "netloom.py")


def check(d):
    # parser: one fence -> plain segments around one diagram segment
    text = "a\n```mermaid\nflowchart TD\n  A-->B\n```\nb"
    segs = ev.parse_mermaid_blocks(text, "k")
    assert segs[0] == {"text": "a\n"}
    assert segs[1]["id"] == ev.diagram_id("k", 0)
    assert segs[1]["src"] == "flowchart TD\n  A-->B\n"
    assert segs[2] == {"text": "\nb"}
    assert "".join(s.get("text", "") for s in segs) == "a\n\nb"  # fence removed

    # ids are stable per (key, index) and unique per block
    again = ev.parse_mermaid_blocks(text, "k")
    assert [s.get("id") for s in again] == [s.get("id") for s in segs]
    two = ev.parse_mermaid_blocks(
        "```mermaid\ngraph LR\n```\nx\n```mermaid\nsequenceDiagram\n```", "k")
    assert len(two) == 3
    assert two[0]["src"] == "graph LR\n" and two[2]["src"] == "sequenceDiagram\n"
    assert two[1] == {"text": "\nx\n"}
    assert two[0]["id"] != two[2]["id"]
    assert ev.parse_mermaid_blocks(text, "other")[1]["id"] != segs[1]["id"]

    # non-mermaid fences and unclosed mermaid fences stay plain text
    assert ev.parse_mermaid_blocks("```python\nx=1\n```", "k") == \
        [{"text": "```python\nx=1\n```"}]
    assert ev.parse_mermaid_blocks("```mermaid\ngraph LR", "k") == \
        [{"text": "```mermaid\ngraph LR"}]
    assert ev.parse_mermaid_blocks("", "k") == []
    assert ev.parse_mermaid_blocks(None, "k") == []

    # read_chat_tail attaches seg only where a mermaid fence exists
    os.makedirs(os.path.join(d, ".netloom"), exist_ok=True)
    with open(os.path.join(d, ".netloom", "chat.jsonl"), "w", encoding="utf-8") as fh:
        fh.write('{"ts":"2026-10-18T10:00:00Z","role":"agent",'
                 '"text":"```mermaid\\ngraph TD\\n```","id":"m1"}\n')
        fh.write('{"ts":"2026-10-18T10:00:01Z","role":"user","text":"plain"}\n')
    rows, skipped = ev.read_chat_tail(d)
    assert skipped == 0 and len(rows) == 2
    assert rows[0]["seg"][0]["id"] == ev.diagram_id("main/m1", 0)
    assert rows[0]["seg"][0]["src"] == "graph TD\n"
    assert "seg" not in rows[1]

    # diagram store: round-trip, upsert, on-disk layout, trust boundary
    assert ev.diagram_load_all(d) == {}
    did = ev.diagram_id("k", 0)
    assert ev.diagram_save(d, did, "graph TD\n") is True
    assert ev.diagram_load_all(d) == {did: "graph TD\n"}
    assert ev.diagram_save(d, did, "graph LR\n") is True                # upsert
    assert ev.diagram_load_all(d) == {did: "graph LR\n"}
    assert os.path.isfile(os.path.join(d, ".netloom", "diagrams", did + ".mmd"))
    assert ev.diagram_save(d, "../evil", "x") is False
    assert ev.diagram_save(d, "UPPER", "x") is False
    assert ev.diagram_save(d, "", "x") is False
    assert ev.diagram_save(d, did, "") is False
    assert ev.diagram_save(d, did, "x" * (ev.DIAGRAM_SRC_MAX + 1)) is False
    assert ev.diagram_load_all(d) == {did: "graph LR\n"}

    # page wiring: chip + tab plumbing sits outside render()'s write set
    with open(PAGE, encoding="utf-8") as fh:
        html = fh.read()
    for needle in ('<script src="/mermaid.min.js">', "dgchip", "function dgOpen",
                   "function dgShow", "function dgEdit", "function dgRender",
                   "function dgClose", "function dgLoadList", "dgTreePaint",
                   'data-g="diagrams"', '"/diagrams?id="', 'fmtChatText(m.text,m.seg)'):
        assert needle in html, needle

    with open(SRC, encoding="utf-8") as fh:
        src = fh.read()
    assert "def parse_mermaid_blocks" in src and "def diagram_id" in src
    assert "def diagram_save" in src and "def diagram_load_all" in src
    assert src.count('if path == "/diagrams":') == 2
    assert 'os.path.join(HERE, "mermaid.min.js")' in src
    print("PASS")


def main():
    with tempfile.TemporaryDirectory() as tmp:
        check(tmp)


if __name__ == "__main__":
    main()

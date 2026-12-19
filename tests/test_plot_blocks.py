#!/usr/bin/env python3
"""assert checks for ```netloom-plot blocks split into plot segments."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
              "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402

RID = "sr-0123456789ab"


def fence(body):
    return "```netloom-plot\n%s\n```" % body


def main():
    spec = {"result_id": RID, "traces": ["v(out)"], "x": [0, 1], "markers": [{"x": 0.5}]}
    block = fence(json.dumps(spec))
    segs = ev.parse_chat_blocks("a\n" + block + "\nb", "k")
    assert segs[0] == {"text": "a\n"} and segs[2] == {"text": "\nb"}
    assert segs[1]["plot"] == spec and segs[1]["text"] == block
    assert "src" not in segs[1] and "id" not in segs[1]

    # the key the agent prompt documents ("result") is accepted too
    alt = json.dumps({"result": RID, "traces": ["v(out)"], "x": [0, 1], "markers": [0.5]})
    s = ev.parse_chat_blocks(fence(alt), "k")[0]
    assert s["plot"]["result_id"] == RID and "plot_error" not in s

    # bad bodies: still a plot segment, with an error and no spec
    for body in ("{not json", "[1]", json.dumps({"traces": []}),
                 json.dumps({"result_id": "../x", "traces": []}),
                 json.dumps({"result_id": RID, "traces": "v(out)"})):
        s = ev.parse_chat_blocks(fence(body), "k")[0]
        assert "plot" not in s and s["plot_error"] and s["text"] == fence(body), body
        assert "src" not in s

    # mixed: document order, mermaid ids as without the plot block
    mm = "```mermaid\nflowchart TD\n  A-->B\n```"
    plain = ev.parse_mermaid_blocks("x\n" + mm + "\ny\n" + mm + "\nz", "k")
    mixed = ev.parse_chat_blocks("x\n" + mm + "\n" + block + "\ny\n" + mm + "\nz", "k")
    assert [g["id"] for g in mixed if "id" in g] == [g["id"] for g in plain if "id" in g]
    order = ["id" if "id" in g else "plot" if "plot" in g else "t" for g in mixed]
    assert order == ["t", "id", "t", "plot", "t", "id", "t"], order

    # mermaid-only text parses exactly as before
    t = "a\n" + mm + "\nb"
    assert ev.parse_chat_blocks(t, "k") == ev.parse_mermaid_blocks(t, "k")

    # read_chat_tail: seg only for closed plot fences
    d = tempfile.mkdtemp()
    texts = ["hi " + "\n" + block, "```netloom-plot\n{}", "```python\nx\n```", "plain"]
    os.makedirs(os.path.dirname(ev.chat_path(d, None)), exist_ok=True)
    with open(ev.chat_path(d, None), "w", encoding="utf-8") as fh:
        for i, text in enumerate(texts):
            fh.write(json.dumps({"ts": "2026-10-18T10:00:0%dZ" % i, "role": "agent",
                                 "text": text, "id": "m%d" % i}) + "\n")
    rows, _ = ev.read_chat_tail(d)
    assert rows[0]["seg"][1]["plot"] == spec
    assert ["seg" in r for r in rows] == [True, False, False, False]


def test_plot_blocks():
    main()


if __name__ == "__main__":
    main()
    print("ok")

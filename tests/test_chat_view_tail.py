"""The transcript view keeps the conversation in sight during a long agent turn."""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))

import netloom  # noqa: E402


def _write(path, rows):
    with open(path, "w", encoding="utf-8") as fh:
        for i, (role, text) in enumerate(rows):
            fh.write(json.dumps({"ts": "2026-01-01T00:00:%02dZ" % (i % 60), "role": role,
                                 "text": text, "id": "m%d" % i}) + "\n")


def _tools(n):
    out = []
    for i in range(n):
        out += [("agent", "→ model.list-items {\"n\": %d}" % i), ("agent", "  {\"ok\": true}")]
    return out


def test_a_long_turn_does_not_push_the_request_out_of_the_view(tmp_path):
    path = str(tmp_path / "chat.jsonl")
    rows = [("user", "old question"), ("agent", "old answer"), ("user", "build the board")] + _tools(300)
    _write(path, rows)
    plain, _ = netloom.read_chat_rows(path)                      # the plain tail: tool rows only
    assert len(plain) == netloom.CHAT_LIMIT and all(netloom.is_tool_row(r) for r in plain)
    view, skipped = netloom.read_chat_rows(path, talk=netloom.CHAT_TALK)
    texts = [r["text"] for r in view]
    assert skipped == 0 and texts[:3] == ["old question", "old answer", "build the board"]
    assert len(view) == len(rows)                                # nothing between is left out


def test_the_view_reaches_back_for_messages_but_not_without_end(tmp_path):
    path = str(tmp_path / "chat.jsonl")
    talk = []
    for i in range(30):
        talk += [("user", "q%d" % i), ("agent", "a%d" % i)]
    _write(path, talk + _tools(150))
    view, _ = netloom.read_chat_rows(path, talk=4)
    said = [r["text"] for r in view if not netloom.is_tool_row(r)]
    assert said == ["q28", "a28", "q29", "a29"]                  # as many messages as asked for
    # a turn longer than the cap: the view stops at the cap
    _write(path, [("user", "first")] + _tools(900))
    view, _ = netloom.read_chat_rows(path, talk=4, cap=1200)
    assert len(view) == 1200 and view[0]["text"] != "first"
    # a short transcript and the plain tail are as before
    _write(path, talk)
    assert len(netloom.read_chat_rows(path, talk=4)[0]) == len(talk)
    assert len(netloom.read_chat_rows(path, limit=10)[0]) == 10


def test_what_counts_as_a_tool_row():
    assert netloom.is_tool_row({"role": "agent", "text": "→ run.kicad_erc {}"})
    assert netloom.is_tool_row({"role": "agent", "text": "  {\"ok\": true}"})
    assert not netloom.is_tool_row({"role": "agent", "text": "Done: 0 errors."})
    assert not netloom.is_tool_row({"role": "user", "text": "  indented question"})


def test_rewind_and_resume_read_the_window_the_chat_shows():
    """A message the chat shows after a long turn can be rewound: same rows as state()."""
    import inspect
    import view_chat
    for fn in (view_chat._versioned, view_chat.state):
        assert "talk=ev.CHAT_TALK" in inspect.getsource(fn), fn.__name__

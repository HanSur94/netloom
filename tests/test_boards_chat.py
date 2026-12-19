#!/usr/bin/env python3
"""assert checks for G2 multi-board + parallel chats (python3 tests/test_boards_chat.py)."""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import netloom as ev  # noqa: E402

LAYERS = '(layers\n    (0 "F.Cu" signal)\n    (31 "B.Cu" signal)\n' \
         '    (36 "B.SilkS" user "b.silkscreen")\n  )'


def board_fixture():
    """two boards + decoys in excluded dirs -> (root, expected rel paths)."""
    root = tempfile.mkdtemp(prefix="netloom-boards-")
    os.makedirs(os.path.join(root, "sub"))
    os.makedirs(os.path.join(root, "fab"))
    os.makedirs(os.path.join(root, ".netloom", "inbox"))
    os.makedirs(os.path.join(root, ".git"))
    for rel in ("a.kicad_pcb", "sub/b.kicad_pcb", "fab/out.kicad_pcb",
                ".netloom-inbox/x.kicad_pcb", ".git/y.kicad_pcb"):
        with open(os.path.join(root, rel), "w", encoding="utf-8") as fh:
            fh.write(LAYERS)
    os.utime(os.path.join(root, "sub", "b.kicad_pcb"), (1000, 1000))
    os.utime(os.path.join(root, "a.kicad_pcb"), (2000, 2000))  # newest = default
    return root, ["a.kicad_pcb", "sub/b.kicad_pcb"]


def main():
    # item 1: board discovery — recursive, fab/ and hidden dirs excluded
    root, expect = board_fixture()
    assert ev.find_boards(root) == expect, ev.find_boards(root)
    assert ev.find_boards(os.path.join(root, "nope")) == []
    assert ev.count_cu_layers(LAYERS) == 2
    assert ev.count_cu_layers("") == 0
    boards = {b["file"]: b for b in ev.list_boards(root)}
    assert sorted(boards) == expect
    assert boards["sub/b.kicad_pcb"]["label"] == "b"       # labels stay unique
    assert boards["a.kicad_pcb"]["layer_count"] == 2

    # board validation (trust boundary)
    assert ev.validate_board(expect, "sub/b.kicad_pcb") == "sub/b.kicad_pcb"
    assert ev.validate_board(expect, "") is None           # auto selection
    assert ev.validate_board(expect, None) is None
    for bad in ("missing.kicad_pcb", "../a.kicad_pcb", "/etc/passwd",
                "..", "sub/../a.kicad_pcb", "C:/x.kicad_pcb"):
        assert ev.validate_board(expect, bad) is None, bad
    assert ev.default_board(root) == "a.kicad_pcb"          # newest of the two

    # /run board pinning (drc/route/fab follow the selection)
    d = tempfile.mkdtemp(prefix="netloom-run-board-")
    with open(os.path.join(d, "a.kicad_pcb"), "w") as fh:
        fh.write(LAYERS)
    os.makedirs(os.path.join(d, "sub"))
    with open(os.path.join(d, "sub", "b.kicad_pcb"), "w") as fh:
        fh.write(LAYERS)
    a = ev.build_run_argv("drc", d, board="sub/b.kicad_pcb")
    assert a[2] == os.path.join(d, "sub", "b.kicad_pcb"), a
    assert ev.build_run_argv("drc", d, board="../b.kicad_pcb") is None
    assert ev.build_run_argv("drc", d, board="nope.kicad_pcb") is None
    assert ev.build_run_argv("drc", d)[2] == os.path.join(d, "a.kicad_pcb")
    r = ev.build_run_argv("route", d, board="sub/b.kicad_pcb")
    assert r[-2:] == ["-o", os.path.join(d, "sub", "b.kicad_pcb")]

    # item 2: channel message parsing (pure)
    assert ev.valid_channel_id("main") and ev.valid_channel_id("deadbeef")
    for bad in ("", "x", "DEADBEEF", "..", "main/x", "deadbee"):
        assert not ev.valid_channel_id(bad), bad
    row = ev.parse_chat_line('{"ts": "2026-10-18T10:00:00", "role": "user",'
                             ' "text": "hi", "id": "deadbeef",'
                             ' "scope": ["a.kicad_pcb"]}')
    assert row["role"] == "user" and row["id"] == "deadbeef"
    assert row["scope"] == ["a.kicad_pcb"]                  # extra fields kept
    assert ev.parse_chat_line("{broken") is None
    assert ev.parse_chat_line("[1,2]") is None
    assert ev.parse_chat_line("   ") is None
    assert ev.clean_scope(["./a.kicad_pcb", "sub/b.kicad_sch", "../x",
                           "/abs", ".netloom-inbox/f", "a.kicad_pcb"]) == \
        ["a.kicad_pcb", "sub/b.kicad_sch"]                  # dedup + traversal cut

    # channels: isolated transcripts + shared inbox dispatch contract
    pdir = tempfile.mkdtemp(prefix="netloom-chat-")
    ev.dispatch_now = lambda *a, **k: None                  # no ssh in tests
    ev.chat_send(pdir, "board A question", "aaaaaaaa",
                 channel="main", scope=["a.kicad_pcb"])
    ev.chat_send(pdir, "board B question", "bbbbbbbb",
                 channel="deadbeef", scope=["sub/b.kicad_pcb"])
    main_rows, _ = ev.read_chat_tail(pdir, channel="main")
    other_rows, _ = ev.read_chat_tail(pdir, channel="deadbeef")
    assert [r["text"] for r in main_rows] == ["board A question"]
    assert [r["text"] for r in other_rows] == ["board B question"]
    assert main_rows[0]["scope"] == ["a.kicad_pcb"]         # per-message tags
    assert os.path.isfile(os.path.join(pdir, ".netloom", "chats", "deadbeef.jsonl"))
    inbox = {n: json.load(open(os.path.join(pdir, ".netloom", "inbox", n)))
             for n in ("aaaaaaaa.json", "bbbbbbbb.json")}
    for key in ("id", "ts", "project", "message", "status"):  # cron contract
        assert key in inbox["bbbbbbbb.json"], key
    assert inbox["bbbbbbbb.json"]["status"] == "new"
    assert inbox["bbbbbbbb.json"]["channel"] == "deadbeef"
    assert inbox["bbbbbbbb.json"]["scope"] == ["sub/b.kicad_pcb"]
    assert inbox["aaaaaaaa.json"]["channel"] == "main"       # no cross-talk
    chans = {c["id"]: c for c in ev.list_channels(pdir)}
    assert sorted(chans) == ["deadbeef", "main"]
    assert chans["main"]["count"] == 1 and chans["deadbeef"]["count"] == 1
    assert chans["deadbeef"]["scope"] == ["sub/b.kicad_pcb"]
    shutil.rmtree(root)
    shutil.rmtree(d)
    shutil.rmtree(pdir)
    print("PASS")


if __name__ == "__main__":
    main()

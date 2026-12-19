#!/usr/bin/env python3
"""Stop hook of the Claude Code harness: a board is not "done" with open nets.

Claude Code runs this when the model wants to end its turn, with the hook JSON
on stdin. If the turn touched the board (the MCP server leaves a marker file,
see `mark_touched`) and the board status shows open nets or DRC errors, it
prints {"decision": "block", "reason": <status text>} once, which gives the
model one more round. `stop_hook_active` (set by Claude Code when the stop was
already blocked by a hook) means: never block again.

Warnings never block, and neither does a DRC that could not run. Bad input or
any error means no block: this script must never crash a stop.

    board_gate.py --project DIR [--marker FILE]

Without --marker the turn counts as board-touching (the default board is
checked). With one, a missing marker file means the turn did not touch the board.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def mark_touched(marker, board):
    """Called by the MCP server after a PCB edit: this turn touched `board`."""
    with open(marker, "w", encoding="utf-8") as fh:
        json.dump({"board": board or ""}, fh)


def _touched(marker):
    """The board file of the turn's last PCB edit ("" = default board), or None."""
    try:
        with open(marker, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return str(data.get("board") or "") if isinstance(data, dict) else None


def decide(project, marker, hook_input):
    """The hook's JSON answer, or None to let the stop through."""
    if not isinstance(hook_input, dict) or hook_input.get("stop_hook_active"):
        return None
    if marker:
        board = _touched(marker)
        if board is None:
            return None
    else:                      # no marker given: nothing says "untouched", check the default board
        board = ""
    import agent_core
    status = agent_core.board_status(project, board or None)
    if not status.get("ran") or not (status.get("open_nets") or status.get("errors")):
        return None
    return {"decision": "block", "reason": str(status.get("text") or "")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--marker", default=None)
    try:
        args = ap.parse_args(argv)
        try:
            hook_input = json.loads(sys.stdin.read() or "null")
        except ValueError:
            return 0
        answer = decide(args.project, args.marker, hook_input)
    except (Exception, SystemExit):
        return 0
    if answer:
        print(json.dumps(answer, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

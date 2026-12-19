#!/usr/bin/env python3
"""All agent tools as a stdio MCP server.

One server = one project. External harnesses (Hermes, Claude Code, any MCP
client) get the same tools the in-app agent uses — same validation, same
ghost/Apply policy, no second code path. (The activity strip lives in the
viewer process; an MCP call shows up there only through agent_claude.py.)

    python3 scripts/netloom/mcp_server.py --project /path/to/project

Hermes config.yaml:
    mcp_servers:
      netloom:
        command: python3
        args: ["/abs/path/mcp_server.py", "--project", "/abs/path/project"]

Claude Code:
    claude mcp add netloom -- python3 /abs/path/mcp_server.py --project /abs/project
"""

import argparse
import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import agent_core  # noqa: E402
import doc_tools  # noqa: E402
import edit_session  # noqa: E402
import view_common  # noqa: E402
from fastmcp import FastMCP  # noqa: E402
from fastmcp.tools.function_tool import FunctionTool  # noqa: E402

# MCP clients are programs, not LLM contexts: 200 kB, and never mid-JSON.
# (The in-app agent keeps its own 4 000-char cap, which is a context concern.)
RESULT_CAP = 200_000


FINAL_DESCRIPTION = (
    "Call this as the last step after board edits (model.pcb.*, design.update-pcb, "
    "design.autoroute, ...): runs one full DRC on the board, staged edits "
    "included, and returns the status block (unrouted nets, errors and warnings "
    "by type, or that the check did not run). Include that block in your answer. "
    "On a server where no board edit was made it runs nothing.")


def turn_of(thread=None):
    """(thread, turn_id) this server works for: NETLOOM_TURN ("thread:turn_id",
    set by the viewer's Claude Code harness) and/or --thread."""
    raw = os.environ.get("NETLOOM_TURN") or ""
    env_thread, _, turn_id = raw.partition(":")
    thread = thread or env_thread or None
    if thread and not doc_tools.THREAD_RE.fullmatch(thread):
        thread = None
    return thread, (turn_id or None) if thread == env_thread else None


def _image(result):
    """a doc.view-image result as MCP image content."""
    from fastmcp.utilities.types import Image
    return Image(path=result["_path"]).to_image_content()


def _call(project, name, args, no_apply=False, auto_apply_small=False,
          apply_mode=None, read_only=False, touched=None, scope=None, thread=None,
          allowed=None):
    """One tool call: never raises, always JSON text.

    `no_apply` leaves Apply / Dismiss to a person (the viewer's chat panel
    shows the cards): agent.ghosts may only list. `apply_mode` (review | small |
    all) is the chat panel's choice, passed on by the viewer's Claude Code
    harness; `auto_apply_small` is its old on/off form.
    `read_only` (ask mode) makes the dispatcher refuse every tool outside the
    ask set, whatever the other switches say.
    `scope` (parts and nets the turn names) flags edits outside it.
    `touched` (a list) collects the board file of every PCB edit that went through.
    """
    args = args or {}
    try:
        if (no_apply and name == "agent.ghosts"
                and str(args.get("action") or "list") != "list"):
            result = {"ok": False, "error": "apply and dismiss are the user's "
                      "click in the viewer - say what you staged instead"}
        else:
            ghosts = agent_core.ev.read_ghosts(project) if name == "agent.ghosts" else ()
            with edit_session.turn_context(*turn_of(thread)):
                result = agent_core.execute_tool(
                    project, name, args, auto_apply_small=auto_apply_small,
                    **({"apply_mode": apply_mode} if apply_mode is not None else {}),
                    **({"read_only": read_only} if read_only else {}),
                    **({"allowed": allowed} if allowed is not None else {}),
                    **({"scope": set(scope)} if scope else {}))
            if (name in ("doc.view-image", "design.read-example") and result.get("ok")
                    and result.get("_path") and str(result.get("type", "")).startswith("image/")):
                return _image(result)
            seen = view_common.image_of(result)
            if seen:                      # a view tool: the picture, then its caption
                from fastmcp.utilities.types import Image
                return [Image(data=seen[0], format="png"), seen[1]]
            if isinstance(result, dict):
                result.pop("_path", None)
                result.pop(view_common.IMAGE_KEY, None)
            edited = agent_core.pcb_edit_file(name, args, result, ghosts)
            if edited is not None and touched is not None:
                touched[:] = [edited]
                marker = os.environ.get("NETLOOM_BOARD_MARKER")
                if marker:                # the Stop hook of the Claude harness reads it
                    import board_gate
                    board_gate.mark_touched(marker, edited)
    except Exception as exc:                 # the server must survive a bad call
        result = {"ok": False, "error": str(exc)[:300]}
    text = json.dumps(result, ensure_ascii=False)
    if len(text) > RESULT_CAP:
        # a shortened payload would be invalid JSON; say what to narrow instead
        return json.dumps({"ok": False, "bytes": len(text),
                           "error": "result over %d chars — narrow the request "
                                    "(kind/file, fewer items, a smaller limit)"
                                    % RESULT_CAP})
    return text


def build(project, no_apply=False, auto_apply_small=False, apply_mode=None,
          read_only=False, scope=None, thread=None, tools=None):
    """`tools` (names): serve only these (a staged turn's own tool set)."""
    mcp = FastMCP("netloom")
    touched = []                    # board file of the last PCB edit through this server
    only = None if tools is None else frozenset(tools)

    for spec in agent_core.tool_schemas(ask=read_only, only=only):
        fn = spec["function"]
        name = fn["name"]
        params = fn.get("parameters") or {"type": "object", "properties": {}}

        def handler(_name=name, **kwargs):
            return _call(project, _name, kwargs, no_apply=no_apply,
                         auto_apply_small=auto_apply_small, apply_mode=apply_mode,
                         read_only=read_only, touched=touched, scope=scope,
                         thread=thread, allowed=only)

        handler.__name__ = name.replace(".", "_").replace("-", "_")
        mcp.add_tool(FunctionTool(fn=handler, name=name,
                                  description=fn.get("description") or name,
                                  parameters=params))

    def board_status():
        if not touched:
            result = {"ok": True, "note": "the board was not touched through this "
                      "server, so no check ran"}
        else:
            try:
                status = agent_core.board_status(project, touched[0] or None)
                result = {"ok": True, "ran": status["ran"], "text": status["text"]}
            except Exception as exc:
                result = {"ok": False, "error": str(exc)[:300]}
        return json.dumps(result, ensure_ascii=False)

    if not read_only:               # an ask turn cannot touch the board: nothing to report
        mcp.add_tool(FunctionTool(fn=board_status, name=agent_core.FINAL_TOOL,
                                  description=FINAL_DESCRIPTION,
                                  parameters={"type": "object", "properties": {}}))
    return mcp


def _parser():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", default=os.environ.get("NETLOOM_MCP_PROJECT") or os.getcwd(),
                    help="project directory (default: $NETLOOM_MCP_PROJECT or cwd)")
    ap.add_argument("--no-apply", action="store_true",
                    help="agent.ghosts may list only; Apply/Dismiss stay with "
                         "the user in the viewer")
    ap.add_argument("--apply-mode", choices=agent_core.APPLY_MODES,
                    help="review: stage every edit; small: apply small edits "
                         "directly, stage the rest; all: apply every valid "
                         "edit directly (edits to locked parts are still "
                         "staged). Default: review")
    ap.add_argument("--auto-apply-small", action="store_true",
                    help="same as --apply-mode small (the viewer chat's old "
                         "checkbox). When both are given, --apply-mode wins")
    ap.add_argument("--read-only", action="store_true",
                    help="ask mode: list and serve only the read-only tool set "
                         "(inspect, check, search, simulate, render); nothing "
                         "can be edited, staged or applied")
    ap.add_argument("--plan-turn", action="store_true",
                    help="with --read-only: a Plan-mode turn, which may also fill "
                         "the blocks and parts of the plan with plan.update")
    ap.add_argument("--thread", default="",
                    help="chat thread this server works for (main or an 8-digit "
                         "hex id): the doc.* tools read that thread's attachments")
    ap.add_argument("--tools", default="",
                    help="comma-separated tool names: serve only these (the tool "
                         "set of one stage of a board run)")
    ap.add_argument("--scope-json", default="",
                    help="JSON list of the parts and nets this turn names; an "
                         "edit outside it is staged and flagged out of scope")
    return ap


def mode_from_args(argv):
    """--apply-mode, else small for --auto-apply-small, else review."""
    return _mode_of(_parser().parse_args(argv))


def _mode_of(args):
    return args.apply_mode or ("small" if args.auto_apply_small else "review")


def main(argv=None):
    args = _parser().parse_args(argv)
    project = os.path.abspath(os.path.expanduser(args.project))
    if not os.path.isdir(project):
        print("mcp_server: no such project: %s" % project, file=sys.stderr)
        return 2
    netloom_legacy.adopt_project(project)        # .eda-* files from before the rename
    server = build(project, no_apply=args.no_apply,
                   apply_mode=_mode_of(args),
                   read_only=(agent_core.PLAN_TURN if args.plan_turn else True) if args.read_only else False,
                   scope=json.loads(args.scope_json) if args.scope_json else None,
                   thread=turn_of(args.thread or None)[0],
                   tools=[t for t in args.tools.split(",") if t] if args.tools else None)
    try:
        server.run(show_banner=False)        # a banner on stderr is just noise
    except TypeError:                       # older fastmcp has no such kwarg
        server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

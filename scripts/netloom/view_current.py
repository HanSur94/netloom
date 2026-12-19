"""view.current: the agent looks at what the user is looking at.

The chat client sends the open file, view kind, visible area (mm), zoom and
selected references with a message (`view` of POST /api/v1/chat/send).
`clean_view` validates it; the message row of the transcript keeps it, so the
state belongs to the turn that message starts (a queued message keeps its own
row, a later message has its own) and is readable from the MCP server process
through the turn id of the harness. `call` renders it with the existing
view.schematic / view.pcb / view.3d paths.
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import edit_session  # noqa: E402

KINDS = {"schematic": "sch", "pcb": "pcb", "3d": "pcb"}      # kind -> design file kind
SELECTION_MAX = 64
NO_VIEW = ("no view state for this turn: the user's screen was not sent with "
           "this message. Use view.schematic or view.pcb to look at a region "
           "yourself")


def _num(v):
    return (not isinstance(v, bool) and isinstance(v, (int, float))
            and math.isfinite(v))


def clean_view(raw):
    """-> a clean {file, kind, area, zoom, selection} dict, or None for anything
    malformed (the turn then runs without view state)"""
    import netloom
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        return None
    kind = raw["kind"]
    try:
        file = netloom._model_file(raw.get("file"), KINDS[kind])
    except ValueError:
        return None
    area = raw.get("area")
    if not (isinstance(area, (list, tuple)) and len(area) == 4
            and all(_num(v) for v in area) and area[2] > area[0] and area[3] > area[1]):
        return None
    zoom = raw.get("zoom")
    if not _num(zoom) or zoom <= 0:
        return None
    selection = raw.get("selection", [])
    if not (isinstance(selection, list) and len(selection) <= SELECTION_MAX
            and all(isinstance(s, str) and s.strip() and len(s) <= 200 for s in selection)):
        return None
    return {"file": file, "kind": kind, "area": [float(v) for v in area],
            "zoom": float(zoom), "selection": [s.strip() for s in selection]}


def stored_view(project_dir):
    """the view state of the running turn (its user message row), or None"""
    import netloom
    turn = edit_session.current_turn()
    if not turn or not turn.get("turn_id"):
        return None
    rows, _ = netloom.read_chat_rows(netloom.chat_path(project_dir, turn["thread"]), None)
    for row in reversed(rows):
        if row.get("role") == "user" and str(row.get("id")) == turn["turn_id"]:
            return clean_view(row.get("view"))
    return None


def _g(v):
    return ("%.2f" % v).rstrip("0").rstrip(".")


def caption(view):
    x0, y0, x1, y1 = view["area"]
    sel = view["selection"]
    text = "Current view: %s (%s), visible area %s,%s–%s,%s mm, zoom %s; " % (
        view["file"], view["kind"], _g(x0), _g(y0), _g(x1), _g(y1), _g(view["zoom"]))
    if not sel:
        return text + "nothing is selected"
    text += "selected: %s" % ", ".join(sel)
    if view["kind"] == "3d":
        return text + "; highlighting is not available in 3D"
    return text + " (highlighted)"


def call(project_dir, arguments=None):
    """the tool: the stored view of this turn -> a view.* tool result"""
    view = stored_view(project_dir)
    if view is None:
        return {"ok": False, "error": NO_VIEW}
    path = os.path.join(project_dir, view["file"])
    if not os.path.isfile(path):
        return {"ok": False, "error": "the file of the current view, %s, is not in "
                "the project any more" % view["file"]}
    if view["kind"] == "3d":
        import view_3d
        sel = view["selection"]
        result = view_3d.view(path, {"reference": sel[0]} if len(sel) == 1 else {})
    else:
        args = {"region": view["area"], "zoom": view["zoom"], "highlight": view["selection"]}
        if view["kind"] == "schematic":
            import view_schematic
            result = view_schematic.view(path, args)
        else:
            import view_pcb
            result = view_pcb.view(path, args, project_dir=project_dir)
    if result.get("ok") and result.get("caption") is not None:
        result["caption"] = "%s\n%s" % (caption(view), result["caption"])
    return result

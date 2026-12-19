"""Board outline routes of the v1 API: presets and DXF import (agent_board).

  POST /api/v1/pcb/outline/preset       {file?, shape: rect|rounded|circle|polygon, width?, height?,
                                         corner_radius?, diameter?, points?, at?} -> draws it
  POST /api/v1/pcb/outline/dxf-preview  {dxf (text), layer?} -> layers, loops, holes, size (reads only)
  POST /api/v1/pcb/outline/dxf-import   {file?, dxf, layer, holes?, at?} -> writes the loops as Edge.Cuts
  POST /api/v1/pcb/outline/grow         {file?, width, height} -> enlarges a rectangular outline
  POST /api/v1/pcb/autoplace            {file?, only?, side?, effort?, spacing?, margin?, decoupling?,
                                         connectors?, by_sections?, section_order?} -> design.autoplace from the PCB workspace

The preset goes through design.board-outline's code, so its checks and its
draw-once rule are the same. The DXF text comes with the request (the file is
picked in the browser) and is never stored.
"""

import agent_board
import dxf_outline
import view_api_v1 as api

PREFIX = "/api/v1/pcb/outline/"
BODY_CAP = 6 * 1024 * 1024          # a DXF as JSON text; dxf_outline caps the DXF itself
PRESET_KEYS = ("shape", "width", "height", "corner_radius", "diameter", "points", "at", "margin")


def _plan(body):
    text = body.get("dxf")
    if not isinstance(text, str):
        raise api.ApiError(400, "dxf must be the text of a DXF file")
    try:
        layers = dxf_outline.layers_of_text(text)
        layer = body.get("layer")
        if layer is None:
            return layers, None
        if not isinstance(layer, str):
            raise api.ApiError(400, "layer must be a layer name")
        return layers, dxf_outline.plan_text(text, layer)
    except dxf_outline.DxfOutlineError as exc:
        raise api.ApiError(422, str(exc))


def _public(plan):
    """The plan for the browser: board millimetres, origin at the top-left corner."""
    graphics, holes, box = agent_board.dxf_graphics(plan, at=(0.0, 0.0), holes=True)
    return {"layer": plan["layer"], "unit": plan["unit"],
            "width_mm": round(plan["width_mm"], 4), "height_mm": round(plan["height_mm"], 4),
            "loops": len(plan["loops"]),
            "graphics": [{"kind": k, "points": p} for k, p in graphics],
            "holes": [{"at": c, "diameter": d} for c, d in holes],
            "skipped": plan["skipped"]}


def _write(root, body, run):
    rel = body.get("file") or api.default_file(root, ".kicad_pcb")
    path = api.resolve_rel(root, rel, ".kicad_pcb")
    try:
        out = api.write_attributed(rel, path, body, lambda: run(rel))
    except (ValueError, TypeError) as exc:
        raise api.ApiError(400, str(exc))
    if not out.get("ok"):
        raise api.ApiError(409, out.get("error") or "refused")
    return {"ok": True, "result": out, "document": api.document(root, "pcb", rel)}


def post(path, body, root):
    action = path[len(PREFIX):]
    if action == "dxf-preview":
        layers, plan = _plan(body)
        return {"ok": True, "layers": layers, "plan": _public(plan) if plan else None}
    if action == "dxf-import":
        if not isinstance(body.get("layer"), str):
            raise api.ApiError(400, "layer is required")
        holes = body.get("holes", False)
        if not isinstance(holes, bool):
            raise api.ApiError(400, "holes must be true or false")
        _layers, plan = _plan(body)
        return _write(root, body, lambda rel: agent_board.import_dxf(
            root, rel, plan, holes=holes, at=body.get("at")))
    if action == "preset":
        if body.get("shape") not in agent_board.SHAPES:
            raise api.ApiError(400, "shape must be one of %s" % ", ".join(agent_board.SHAPES))
        args = {k: body[k] for k in PRESET_KEYS if body.get(k) is not None}
        return _write(root, body, lambda rel: agent_board.outline(root, rel, args))
    if action == "grow":
        return _write(root, body, lambda rel: agent_board.grow_board(root, rel, body))
    raise api.ApiError(404, "unknown outline endpoint")


AUTOPLACE_KEYS = ("only", "side", "effort", "spacing", "margin", "decoupling", "connectors", "seed",
                  "by_sections", "section_order")


def autoplace(body, root):
    args = {k: body[k] for k in AUTOPLACE_KEYS if body.get(k) is not None}
    return _write(root, body, lambda rel: agent_board.autoplace(root, rel, args))


STITCH_KEYS = ("net", "mode", "pitch", "inset")


def stitch_vias(body, root):
    """design.stitch-vias from the PCB workspace: the tool's own result plus the updated board."""
    args = {k: body[k] for k in STITCH_KEYS if body.get(k) is not None}
    out = _write(root, body, lambda rel: agent_board.stitch_vias(root, rel, args))
    return {**out["result"], **out}


def setup_get(root, rel):
    import board_setup
    rel = rel or api.default_file(root, ".kicad_pcb")
    path = api.resolve_rel(root, rel, ".kicad_pcb")
    try:
        return {"ok": True, "file": rel, "setup": board_setup.read(path)}
    except board_setup.SetupError as exc:
        raise api.ApiError(422, str(exc))


def setup_post(body, root):
    """Write a setup patch at once (the dialog's Save); the agent's go through ghosts."""
    import board_setup
    import view_commands
    rel = body.get("file") or api.default_file(root, ".kicad_pcb")
    path = api.resolve_rel(root, rel, ".kicad_pcb")

    def run():
        with view_commands._LOCK:
            return board_setup.apply(view_commands._model("pcb", path, root), body.get("patch"))
    try:
        out = api.write_attributed(rel, path, body, run)
    except board_setup.SetupError as exc:
        raise api.ApiError(400, str(exc))
    return {"ok": True, "result": out, "setup": board_setup.read(path),
            "document": api.document(root, "pcb", rel)}

"""Enclosure plan of an assembly (#575): a box around its boards, in pure Python.

    plan(data, load_board)    the plan of a validated assembly

`data` is an assembly (see assembly.py; its optional `enclosure` holds the parameters,
missing ones take the defaults). `load_board(pcb_rel)` returns (document, thickness)
of one board like the assembly routes do, or raises. The courtyard and the `Height`
property of a footprint are read from that document. Nothing here needs build123d;
a CAD export can build the solids from the plan later.

All lengths are assembly millimetres (x right, y down, z up). The plan:

    {"ok": True,
     "params": {wall, clearance, floor, lid, screw, standoff, opening_margin, connector_height},
     "box":   {x0, y0, x1, y1, z0, z1}             outer box: floor and lid included; the
                                                   boards' outlines plus wall + clearance
     "floor": {z0, z1}                             z1 is the floor's top, 3 mm below the lowest board
     "lid":   {z0, z1, holes: [{x, y, d}]}         one hole of the screw's clearance over each standoff
     "standoffs": [{board, ref, x, y, d, hole_d, z0, z1}]   d is the outer diameter; z0 the
                                                   floor's top, z1 the board's underside there
     "openings": [{board, ref, wall, center, width, z, height}]}

An opening is cut for each connector whose courtyard touches the board's outline
(within EDGE_TOUCH_MM). `wall` is the box side nearest to it: left (x0), right (x1),
top (y0) or bottom (y1); `center` is the position along that wall (y for left/right,
x for top/bottom), `width` the courtyard's extent along it plus opening_margin on each
side, `z` the middle (board bottom + thickness + Height / 2, `connector_height` without
a readable Height) and `height` the connector's height plus opening_margin on each side.
The interior reaches `clearance` above the tallest connector (or the board top plus
`connector_height` where a board has none); the lid sits on top of it.
"""

import re

import assembly
from assembly import AssemblyError

SCREW_HOLE_MM = {"M2": 2.4, "M2.5": 2.9, "M3": 3.4, "M4": 4.5}   # with play
STANDOFF_BELOW_MM = 3.0           # floor top below the lowest board's underside
EDGE_TOUCH_MM = 0.1               # a courtyard this close to the outline touches it
HEIGHT_RE = re.compile(r"\s*([0-9]*\.?[0-9]+)\s*(?:mm)?\s*", re.I)


def _height(fp, default):
    """The footprint's `Height` property in mm, or `default` when absent or unreadable."""
    raw = (fp.get("props") or {}).get("Height")
    m = HEIGHT_RE.fullmatch(raw) if isinstance(raw, str) else None
    value = float(m.group(1)) if m else 0.0
    return value if value > 0 else default


def _r(v):
    return round(v, 3)


def _boards(data, load_board):
    """(board, document, info) of every readable board; 400 when there is none."""
    out, problems = [], []
    for b in data["boards"]:
        if assembly.tilted(b["place"]):
            raise AssemblyError(400, "board %s is tilted (rx/ry); the enclosure needs flat boards" % b["id"])
        try:
            doc, thickness = load_board(b["pcb"])
        except Exception as exc:
            problems.append("%s: %s" % (b["id"], str(exc)[:120]))
            continue
        info = assembly.board_info(doc, thickness)
        if info["outline_missing"]:
            problems.append("%s: no board outline (Edge.Cuts)" % b["id"])
            continue
        out.append((b, doc, info))
    if not out:
        raise AssemblyError(400, "no readable board to put in an enclosure" +
                            (" (%s)" % "; ".join(problems) if problems else ""))
    return out


def _touching(info, court):
    """The courtyard (board frame) lies within EDGE_TOUCH_MM of, or beyond, an outline edge."""
    x0, y0, x1, y1 = info["outline"]
    cx0, cy0, cx1, cy1 = court
    return min(cx0 - x0, x1 - cx1, cy0 - y0, y1 - cy1) <= EDGE_TOUCH_MM


def _opening(box, b, info, fp, params):
    court = fp.get("courtyard")
    if not court or not _touching(info, court):
        return None
    pts = [assembly.to_assembly(info, b["place"], x, y) for x in (court[0], court[2]) for y in (court[1], court[3])]
    ax0, ax1 = min(p[0] for p in pts), max(p[0] for p in pts)
    ay0, ay1 = min(p[1] for p in pts), max(p[1] for p in pts)
    gaps = {"left": ax0 - box["x0"], "right": box["x1"] - ax1,
            "top": ay0 - box["y0"], "bottom": box["y1"] - ay1}
    wall = min(gaps, key=gaps.get)
    along = (ay0, ay1) if wall in ("left", "right") else (ax0, ax1)
    h = _height(fp, params["connector_height"])
    return {"board": b["id"], "ref": fp["ref"], "wall": wall,
            "center": _r((along[0] + along[1]) / 2), "width": _r(along[1] - along[0] + 2 * params["opening_margin"]),
            "z": _r(b["place"]["z"] + info["thickness"] + h / 2), "height": _r(h + 2 * params["opening_margin"])}


def plan(data, load_board):
    data = assembly.validate(data)
    params = data.get("enclosure") or assembly._enclosure({})
    boards = _boards(data, load_board)
    pad = params["wall"] + params["clearance"]
    boxes = [assembly.footprint_box(info, b["place"]) for b, _, info in boards]
    bottom = min(assembly.board_box(info, b["place"])[2] for b, _, info in boards)
    floor_top = bottom - STANDOFF_BELOW_MM
    inner_top = max(
        b["place"]["z"] + info["thickness"] + max(
            [_height(fp, params["connector_height"]) for fp in doc.get("footprints", [])
             if fp.get("ref") in {c["ref"] for c in info["connectors"]}] or [params["connector_height"]])
        for b, doc, info in boards) + params["clearance"]
    box = {"x0": _r(min(x[0] for x in boxes) - pad), "y0": _r(min(x[1] for x in boxes) - pad),
           "x1": _r(max(x[2] for x in boxes) + pad), "y1": _r(max(x[3] for x in boxes) + pad),
           "z0": _r(floor_top - params["floor"]), "z1": _r(inner_top + params["lid"])}
    standoffs, openings = [], []
    for b, doc, info in boards:
        for hole in info["holes"]:
            x, y, z = assembly.to_assembly(info, b["place"], hole["at"][0], hole["at"][1])
            standoffs.append({"board": b["id"], "ref": hole["ref"], "x": _r(x), "y": _r(y),
                              "d": params["standoff"], "hole_d": SCREW_HOLE_MM[params["screw"]],
                              "z0": _r(floor_top), "z1": _r(z)})
        refs = {c["ref"] for c in info["connectors"]}
        for fp in doc.get("footprints", []):
            if fp.get("ref") in refs:
                o = _opening(box, b, info, fp, params)
                if o:
                    openings.append(o)
    lid = {"z0": _r(inner_top), "z1": box["z1"],
           "holes": [{"x": s["x"], "y": s["y"], "d": s["hole_d"]} for s in standoffs]}
    return {"ok": True, "params": params, "box": box, "floor": {"z0": box["z0"], "z1": _r(floor_top)},
            "lid": lid, "standoffs": standoffs, "openings": openings}

"""Board -> the v1 PCB API document (docs/design/netloom-v6-architecture.md)."""

from __future__ import annotations

import hashlib
import os

from .. import geom
from . import connectivity, load as loader

VERSION = 1

# KiCad's default layer colours (dark theme), used by clients as a fallback
LAYER_COLORS = {
    "F.Cu": "#c83434", "B.Cu": "#4d7fc4", "In1.Cu": "#7fc87f", "In2.Cu": "#ce7d2c",
    "In3.Cu": "#4fcbcb", "In4.Cu": "#db628b",
    "In5.Cu": "#a7a5c6", "In6.Cu": "#28ccd9",
    "F.SilkS": "#f2eda1", "B.SilkS": "#e8b2a7", "F.Silkscreen": "#f2eda1",
    "B.Silkscreen": "#e8b2a7", "F.Mask": "#d864ff", "B.Mask": "#02ffee",
    "F.Paste": "#b4a0a0", "B.Paste": "#00c2c2", "F.Fab": "#afafaf", "B.Fab": "#5858ff",
    "F.CrtYd": "#ff26e2", "B.CrtYd": "#26e9ff", "F.Courtyard": "#ff26e2",
    "B.Courtyard": "#26e9ff", "Edge.Cuts": "#d0d2cd", "Margin": "#ff26e2",
    "Dwgs.User": "#c2c2c2", "Cmts.User": "#5994dc", "Eco1.User": "#b4dbd2",
    "Eco2.User": "#d8c852", "User.1": "#c2c2c2",
}


def _p(p):
    return geom.pt(p)


def _pts(pts):
    return [geom.pt(p) for p in pts]


def _graphic(g):
    out = {"uuid": g["uuid"], "t": g["t"], "layer": g["layer"], "w": geom.r4(g["w"]),
           "filled": g["filled"]}
    if g["t"] == "circle":
        out.update(c=_p(g["c"]), r=geom.r4(g["r"]))
    else:
        out["pts"] = _pts(g["pts"])
    return out


def _text(t):
    return {"uuid": t["uuid"], "text": t["text"], "at": _p(t["at"]), "angle": geom.r4(t["angle"]),
            "layer": t["layer"], "size": geom.r4(t["size"]), "thick": geom.r4(t["thick"]),
            "jh": t["jh"], "jv": t["jv"], "mirror": t["mirror"],
            **({"field": t["field"]} if t.get("field") is not None else {})}


def _bbox_of_graphic(box, g):
    if g["t"] == "circle":
        box.add(g["c"], g["r"])
    else:
        for p in g["pts"]:
            box.add(p)


def build(board, rev=""):
    airwires, islands = connectivity.ratsnest(board)
    box = geom.BBox()
    outline = geom.BBox()
    footprints = []
    for fp in board.footprints:
        fbox = geom.BBox()
        court = geom.BBox()
        for g in fp["graphics"]:
            _bbox_of_graphic(fbox, g)
            if "CrtYd" in g["layer"] or "Courtyard" in g["layer"]:
                _bbox_of_graphic(court, g)
        pads = []
        for pad in fp["pads"]:
            if pad["circle"]:
                fbox.add(pad["circle"][0], pad["circle"][1])
            for poly in pad["polys"]:
                for p in poly:
                    fbox.add(p)
            pads.append({
                "uuid": pad["uuid"], "number": pad["number"], "type": pad["type"],
                "shape": pad["shape"], "at": _p(pad["at"]), "angle": geom.r4(pad["angle"]),
                "size": _p(pad["size"]), "layers": pad["layers"],
                "drill": _p(pad["drill"]) if pad["drill"] else None, "net": pad["net"],
                "polys": [_pts(poly) for poly in pad["polys"]],
                "circle": [_p(pad["circle"][0]), geom.r4(pad["circle"][1])] if pad["circle"] else None,
            })
        if fbox.empty:
            fbox.add(fp["at"], 0.5)
        box.merge(fbox)
        footprints.append({
            "uuid": fp["uuid"], "ref": fp["ref"], "value": fp["value"], "lib": fp["lib"],
            "props": fp["footprint_props"], "at": _p(fp["at"]), "rot": geom.r4(fp["rot"]),
            "side": fp["side"], "locked": fp["locked"], "attrs": fp["attrs"],
            "bbox": fbox.to_list(), "courtyard": court.to_list(),
            "graphics": [_graphic(g) for g in fp["graphics"]],
            "texts": [_text(t) for t in fp["texts"] if not t["hidden"] and t["text"]],
            "pads": pads, "model": fp["model"],
        })
    graphics = []
    for g in board.graphics:
        graphics.append(_graphic(g))
        _bbox_of_graphic(box, g)
        if g["layer"] == "Edge.Cuts":
            _bbox_of_graphic(outline, g)
    tracks = []
    for t in board.tracks:
        box.add(t["a"]).add(t["b"])
        item = {"uuid": t["uuid"], "t": t["t"], "a": _p(t["a"]), "b": _p(t["b"]),
                "w": geom.r4(t["w"]), "layer": t["layer"], "net": t["net"], "locked": t["locked"]}
        if t["t"] == "arc":
            item["m"] = _p(t["m"])
            item["pts"] = _pts(t["pts"])
        tracks.append(item)
    vias = []
    for v in board.vias:
        box.add(v["at"], v["d"] / 2)
        vias.append({"uuid": v["uuid"], "at": _p(v["at"]), "d": geom.r4(v["d"]),
                     "drill": geom.r4(v["drill"]), "layers": v["layers"], "net": v["net"]})
    zones = []
    for z in board.zones:
        for p in z["outline"]:
            box.add(p)
        zones.append({"uuid": z["uuid"], "net": z["net"], "layers": z["layers"],
                      "name": z["name"], "keepout": z["keepout"],
                      "flags": z.get("flags") or {},
                      "outline": _pts(z["outline"]),
                      "fills": [{"layer": f["layer"], "pts": _pts(f["pts"])} for f in z["fills"]]})
    layers = []
    for l in board.layers:
        layers.append(dict(l, color=LAYER_COLORS.get(l["name"]) or LAYER_COLORS.get(l["user"], "#9aa0a8")))
    return {
        "version": VERSION, "kind": "pcb",
        "file": os.path.basename(board.path) if board.path else "",
        "rev": rev, "layers": layers, "copper": connectivity._stack_order(board),
        "bbox": box.to_list() or [0, 0, 100, 100],
        "outline_bbox": outline.to_list(),
        "nets": board.nets,
        "aux_origin": _p(board.aux_origin),
        "footprints": footprints, "tracks": tracks, "vias": vias, "zones": zones,
        "graphics": graphics, "texts": [_text(t) for t in board.texts if not t["hidden"]],
        "ratsnest": [{"net": w["net"], "a": _p(w["a"]), "b": _p(w["b"])} for w in airwires],
        "unrouted": len(airwires),
    }


def load_document(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    board = loader.load_text(raw.decode("utf-8"), os.path.abspath(path))
    return build(board, hashlib.sha1(raw).hexdigest()), board

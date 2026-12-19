#!/usr/bin/env python3
"""via_stitch - headless via-stitching engine (grid, edge and fence modes).

Proposes via positions for a board without ever writing it. Adapted from the
KiCad plugin ViaStitcher (FillupArea -> fill points, CheckOverlap -> overlap
check, CheckClearance -> clearance check); the algorithms are re-implemented
over the board file (pcb_model's read-only items) instead of pcbnew, so the
engine runs without KiCad.

    result = stitch("board.kicad_pcb", net="GND", mode="grid")
    result["status"]      "ok" | "refused"
    result["message"]     why it was refused (or a summary)
    result["candidates"]  [{"x", "y", "size", "drill", "net"}, ...]

`net` is always the net the vias belong to (the stitch net). Fence mode takes
the routed net whose straight tracks are fenced as `fence_net`.

----------------------------------------------------------------------------
ViaStitcher licence notice (MIT):

MIT License

Copyright (c) ViaStitcher authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
----------------------------------------------------------------------------
"""

import fnmatch
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kicad_sexpr as ks
import pcb_model as pm

MODES = ("grid", "edge", "fence")
DEFAULT_NET = "GND"
DEFAULT_MODE = "grid"
DEFAULT_PITCH = 2.5      # mm
DEFAULT_INSET = 1.0      # mm
TOL = 1e-6
# last-resort values when neither the net class nor the design rules say
FALLBACK = {"clearance": 0.2, "via_diameter": 0.6, "via_drill": 0.3}


# --------------------------------------------------------------------------- #
# net classes
# --------------------------------------------------------------------------- #

def _read_project(board_path):
    path = os.path.splitext(board_path)[0] + ".kicad_pro"
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


class NetClasses:
    """Class values per net: assignment/pattern -> class, then Default, then
    the board's design rules, then built-in fallbacks."""

    def __init__(self, project):
        settings = project.get("net_settings") or {}
        self.classes = {c.get("name"): c for c in settings.get("classes") or []}
        self.assign = settings.get("netclass_assignments") or {}
        self.patterns = settings.get("netclass_patterns") or []
        self.rules = (project.get("board") or {}).get("design_settings", {}).get("rules") or {}

    def _class_of(self, net):
        wanted = self.assign.get(net)
        if isinstance(wanted, str):
            wanted = [wanted]
        for name in wanted or []:
            if name in self.classes:
                return self.classes[name]
        for pat in self.patterns:
            if fnmatch.fnmatchcase(net, pat.get("pattern", "")) and pat.get("netclass") in self.classes:
                return self.classes[pat["netclass"]]
        return self.classes.get("Default") or {}

    def value(self, net, key):
        got = self._class_of(net).get(key)
        if got is None:
            got = (self.classes.get("Default") or {}).get(key)
        if got is None:
            got = {"clearance": self.rules.get("min_clearance"),
                   "via_diameter": self.rules.get("min_via_diameter"),
                   "via_drill": self.rules.get("min_through_hole_diameter")}.get(key)
        return float(FALLBACK[key] if got is None else got)

    def clearance(self, net):
        return self.value(net, "clearance")

    def via(self, net):
        return self.value(net, "via_diameter"), self.value(net, "via_drill")


# --------------------------------------------------------------------------- #
# geometry
# --------------------------------------------------------------------------- #

def _poly_edges(pts):
    """Real outline edges. KiCad joins holes to the outer outline with
    zero-width slits: an edge that is also walked in the opposite direction
    is such a bridge and not copper boundary, so it is dropped."""
    edges = [(pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts))]

    def key(a, b):
        return (round(a[0], 4), round(a[1], 4), round(b[0], 4), round(b[1], 4))

    seen = {key(a, b) for a, b in edges}
    return [(a, b) for a, b in edges if key(b, a) not in seen]


def _in_polys(p, polys):
    return any(len(poly) >= 3 and pm._point_in_poly(p, poly) for poly in polys)


def _edge_dist(p, polys):
    best = math.inf
    for poly in polys:
        for a, b in _poly_edges(poly):
            best = min(best, pm.seg_point_distance(p, a, b))
    return best


def _obstacles(model, items):
    """pcb_model obstacles (pads, tracks, vias) plus arc tracks as polylines."""
    obs = pm.obstacles_from(items)
    # obstacles_from keys nets by code and lists segments, vias, pads in order;
    # the engine works with net names
    flat = items["segments"] + items["vias"] + items["pads"]
    for o, item in zip(obs, flat):
        o["net"] = item.get("net") or ""
    names = {n["code"]: n["name"] for n in items["nets"]}
    for node in model.tree[1:]:
        if isinstance(node, ks.Node) and node.head == "arc":
            pts = [pm._pt(ks.values(node, n)) for n in ("start", "mid", "end")]
            net = model._net_of(node, names, {})[1] or ""
            for a, b in zip(pts, pts[1:]):
                obs.append({"kind": "segment", "uuid": ks.value(node, "uuid"), "net": net,
                            "layers": [ks.value(node, "layer")], "start": a, "end": b,
                            "width": float(ks.value(node, "width") or 0.0)})
    return obs


# --------------------------------------------------------------------------- #
# engine
# --------------------------------------------------------------------------- #

def _refuse(mode, message):
    return {"status": "refused", "message": message, "mode": mode, "candidates": []}


def stitch(board, net=DEFAULT_NET, mode=DEFAULT_MODE, pitch=DEFAULT_PITCH,
           inset=DEFAULT_INSET, fence_net=None):
    """Candidate vias of net `net` for the board file, or a refusal. Read-only."""
    if mode not in MODES:
        return _refuse(mode, "unknown mode %r (use grid, edge or fence)" % (mode,))
    if not pitch or pitch <= 0 or inset < 0:
        return _refuse(mode, "pitch must be positive and inset must not be negative")
    model = pm.PcbModel.load(board)
    items = model.items()
    names = {n["name"] for n in items["nets"]}
    if net not in names:
        return _refuse(mode, "net %s is not on the board" % net)
    classes = NetClasses(_read_project(board))
    size, drill = classes.via(net)
    radius = size / 2.0

    if mode == "fence":
        if not fence_net:
            return _refuse(mode, "fence mode needs the routed net to fence")
        if fence_net not in names:
            return _refuse(mode, "net %s is not on the board" % fence_net)
        if fence_net == net:
            return _refuse(mode, "the fenced net must differ from the stitch net %s" % net)
        points = _fence_points(items, classes, net, fence_net, pitch, radius)
    else:
        fills = {}                       # layer -> filled polygons of the stitch net
        for z in items["zones"]:
            if z["net"] == net and not z["keepout"]:
                for f in z["fills"]:
                    fills.setdefault(f["layer"], []).append(f["pts"])
        if len(fills) < 2:
            have = ", ".join(sorted(fills)) or "no filled layer"
            return _refuse(mode, "Net %s has a pour on %s only; add a pour on a second layer "
                                 "so the vias can tie the layers together." % (net, have))
        points = _fill_points(fills, mode, pitch, inset)

    obstacles = _obstacles(model, items)
    keepouts = pm.keepouts_from(items)
    own_vias = [v["at"] for v in items["vias"] if v.get("net") == net]
    out, seen = [], set()
    for p in points:
        key = (round(p[0], 3), round(p[1], 3))
        if key in seen:
            continue
        seen.add(key)
        if _blocked(p, radius, net, obstacles, keepouts, own_vias, size, classes):
            continue
        out.append({"x": round(p[0], 6), "y": round(p[1], 6), "size": size,
                    "drill": drill, "net": net})
    if not out:
        return {"status": "ok", "message": "no free position found in %s mode" % mode,
                "mode": mode, "candidates": []}
    return {"status": "ok", "message": "%d candidate vias (%s mode)" % (len(out), mode),
            "mode": mode, "candidates": out}


def _blocked(p, radius, net, obstacles, keepouts, own_vias, size, classes):
    """Keep-out, other-net copper within clearance, or an existing stitch via."""
    if pm.keepout_hits(p, p, "via", None, keepouts):
        return True
    for ko in keepouts:
        if ko["flags"].get("vias") and _edge_dist(p, [ko["poly"]]) < radius - TOL:
            return True
    for v in own_vias:
        if math.hypot(p[0] - v[0], p[1] - v[1]) < size - TOL:
            return True
    for o in obstacles:
        if o["net"] == net:
            continue
        clearance = max(classes.clearance(net), classes.clearance(o["net"]))
        if pm.obstacle_gap(o, p, p) - radius < clearance - 1e-4:
            return True
    return False


def _fill_points(fills, mode, pitch, inset):
    """Grid points or edge-line points where the net has copper on 2+ layers."""
    polys = [pts for group in fills.values() for pts in group]
    layers = list(fills.values())

    def ok(p, margin):
        return (sum(_in_polys(p, g) for g in layers) >= 2
                and _edge_dist(p, polys) >= margin)

    if mode == "grid":
        xs = [x for poly in polys for x, _ in poly]
        ys = [y for poly in polys for _, y in poly]
        pts = []
        x = min(xs) + inset
        while x <= max(xs) - inset + TOL:
            y = min(ys) + inset
            while y <= max(ys) - inset + TOL:
                if ok((x, y), inset):
                    pts.append((x, y))
                y += pitch
            x += pitch
        return pts

    pts = []
    for poly in polys:
        if len(poly) < 3:
            continue
        carry = 0.0                      # distance still to walk before the next point
        for a, b in _poly_edges(poly):
            length = math.hypot(b[0] - a[0], b[1] - a[1])
            if length < TOL:
                continue
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            d = carry
            while d <= length + TOL:
                base = (a[0] + ux * d, a[1] + uy * d)
                for nx, ny in ((-uy, ux), (uy, -ux)):
                    q = (base[0] + nx * (inset + TOL), base[1] + ny * (inset + TOL))
                    if ok(q, inset):
                        pts.append(q)
                        break
                d += pitch
            carry = d - length
    return pts


def _fence_points(items, classes, net, fence_net, pitch, radius):
    """Both sides of every straight track of fence_net, via edge `clearance`
    from the track edge: centreline offset = half width + clearance + radius."""
    clearance = max(classes.clearance(net), classes.clearance(fence_net))
    pts = []
    for s in items["segments"]:
        if s["net"] != fence_net:
            continue
        (x1, y1), (x2, y2) = s["start"], s["end"]
        length = math.hypot(x2 - x1, y2 - y1)
        if length < TOL:
            continue
        ux, uy = (x2 - x1) / length, (y2 - y1) / length
        off = s["width"] / 2.0 + clearance + radius
        count = int(length // pitch)
        first = (length - count * pitch) / 2.0
        for k in range(count + 1):
            d = first + k * pitch
            for sign in (1, -1):
                pts.append((x1 + ux * d - uy * off * sign, y1 + uy * d + ux * off * sign))
    return pts


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Propose via-stitching positions (read-only)")
    ap.add_argument("board")
    ap.add_argument("--net", default=DEFAULT_NET)
    ap.add_argument("--mode", default=DEFAULT_MODE, choices=MODES)
    ap.add_argument("--pitch", type=float, default=DEFAULT_PITCH)
    ap.add_argument("--inset", type=float, default=DEFAULT_INSET)
    ap.add_argument("--fence-net")
    a = ap.parse_args(argv)
    print(json.dumps(stitch(a.board, a.net, a.mode, a.pitch, a.inset, a.fence_net), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

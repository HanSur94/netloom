"""Copper connectivity and ratsnest of a board (pure; checked against DRC).

Within each net, copper items connect when their copper overlaps on a
shared layer: tracks are capsules (centre line widened by half the width),
vias and round pads circles, other pads and zone fills polygons. Thermal
spokes therefore join a pad to its zone, crossing tracks join, and the
several pads of one footprint pin join. Each net's islands (tracks alone
do not count) are joined by a minimum spanning tree; every edge is one
airwire. KiCad's DRC reports exactly
one "unconnected items" violation per airwire, which the tests use as the
oracle.
"""

from __future__ import annotations

import math

from . import shapes

EPS = 1e-3            # mm; KiCad snaps to nm, files round to 1e-6


class _DSU:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, i):
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def _copper_of(layers, copper):
    out = set()
    for name in layers:
        if name in ("*.Cu", "F&B.Cu"):
            out.update(copper if name == "*.Cu" else ("F.Cu", "B.Cu"))
        elif name.endswith(".Cu"):
            out.add(name)
    return out


def _via_span(layers, copper):
    """Copper layers a via connects (through vias list just their ends)."""
    if len(layers) >= 2 and layers[0] in copper and layers[1] in copper:
        i, j = sorted((copper.index(layers[0]), copper.index(layers[1])))
        return set(copper[i:j + 1])
    return set(copper)


def _segs(t):
    pts = t.get("pts") or [t["a"], t["b"]]
    return list(zip(pts, pts[1:]))


class _Item:
    """One piece of copper: capsules (a, b, radius) and/or polygons."""

    __slots__ = ("kind", "ref", "net", "layers", "anchors", "caps", "polys", "box")

    def __init__(self, kind, ref, net, layers, anchors, caps=(), polys=()):
        self.kind, self.ref, self.net, self.layers = kind, ref, net, layers
        self.anchors, self.caps, self.polys = anchors, list(caps), list(polys)
        xs, ys = [], []
        for a, b, r in self.caps:
            xs += [a[0] - r, a[0] + r, b[0] - r, b[0] + r]
            ys += [a[1] - r, a[1] + r, b[1] - r, b[1] + r]
        for poly in self.polys:
            xs += [p[0] for p in poly]
            ys += [p[1] for p in poly]
        self.box = (min(xs), min(ys), max(xs), max(ys))


def _items(board, copper):
    out = []
    for fp in board.footprints:
        for pad in fp["pads"]:
            if not pad["net"] or pad["type"] == "np_thru_hole":
                continue
            caps = [(pad["circle"][0], pad["circle"][0], pad["circle"][1])] if pad["circle"] else []
            out.append(_Item("pad", pad, pad["net"], _copper_of(pad["layers"], copper),
                             [pad["at"]], caps, pad["polys"]))
    for v in board.vias:
        if v["net"]:
            out.append(_Item("via", v, v["net"], _via_span(v["layers"], copper), [v["at"]],
                             [(v["at"], v["at"], v["d"] / 2)]))
    for t in board.tracks:
        if t["net"]:
            out.append(_Item("track", t, t["net"], {t["layer"]}, [t["a"], t["b"]],
                             [(a, b, t["w"] / 2) for a, b in _segs(t)]))
    for z in board.zones:
        if z["net"] and not z["keepout"]:
            for f in z["fills"]:
                if len(f["pts"]) >= 3:
                    step = max(1, len(f["pts"]) // 24)
                    out.append(_Item("zone", z, z["net"], {f["layer"]},
                                     f["pts"][::step], (), [f["pts"]]))
    return out


def _boxes_touch(a, b):
    return a[0] <= b[2] + EPS and b[0] <= a[2] + EPS and a[1] <= b[3] + EPS and b[1] <= a[3] + EPS


def _seg_seg(a, b, c, d):
    if shapes.segments_cross(a, b, c, d):
        return 0.0
    return min(shapes.seg_dist(a, c, d), shapes.seg_dist(b, c, d),
               shapes.seg_dist(c, a, b), shapes.seg_dist(d, a, b))


class _EdgeGrid:
    """Edges of a big polygon (zone fill) bucketed on a grid, so overlap tests
    only look at edges near the other item."""

    CELL = 2.0

    def __init__(self, poly):
        self.cells = {}
        n = len(poly)
        for i in range(n):
            a, b = poly[i], poly[(i + 1) % n]
            for key in self._keys((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))):
                self.cells.setdefault(key, []).append((a, b))

    def _keys(self, box):
        c = self.CELL
        for gx in range(int(math.floor(box[0] / c)), int(math.floor(box[2] / c)) + 1):
            for gy in range(int(math.floor(box[1] / c)), int(math.floor(box[3] / c)) + 1):
                yield (gx, gy)

    def near(self, box):
        seen = set()
        for key in self._keys(box):
            for edge in self.cells.get(key, ()):
                if id(edge) not in seen:
                    seen.add(id(edge))
                    yield edge


_GRIDS = {}


def _edges(poly, box):
    """Edges of poly that may lie within box."""
    if len(poly) <= 64:
        n = len(poly)
        return [(poly[i], poly[(i + 1) % n]) for i in range(n)]
    grid = _GRIDS.get(id(poly))
    if grid is None:
        grid = _GRIDS[id(poly)] = _EdgeGrid(poly)
    return grid.near(box)


def _cap_poly(cap, poly):
    a, b, r = cap
    if shapes.point_in_poly(a, poly) or shapes.point_in_poly(b, poly):
        return True
    box = (min(a[0], b[0]) - r, min(a[1], b[1]) - r, max(a[0], b[0]) + r, max(a[1], b[1]) + r)
    return any(_seg_seg(a, b, c, d) <= r + EPS for c, d in _edges(poly, box))


def _poly_poly(p, q):
    if shapes.point_in_poly(p[0], q) or shapes.point_in_poly(q[0], p):
        return True
    small, big = (p, q) if len(p) <= len(q) else (q, p)
    xs = [v[0] for v in small]
    ys = [v[1] for v in small]
    box = (min(xs) - EPS, min(ys) - EPS, max(xs) + EPS, max(ys) + EPS)
    big_edges = list(_edges(big, box))
    n = len(small)
    return any(_seg_seg(small[i], small[(i + 1) % n], c, d) <= EPS
               for i in range(n) for c, d in big_edges)


def _touch(x, y):
    """Copper of x and y overlaps (KiCad joins same-net copper that touches)."""
    if not (x.layers & y.layers) or not _boxes_touch(x.box, y.box):
        return False
    for a, b, r in x.caps:
        for c, d, q in y.caps:
            if _seg_seg(a, b, c, d) <= r + q + EPS:
                return True
        if any(_cap_poly((a, b, r), poly) for poly in y.polys):
            return True
    for poly in x.polys:
        if any(_cap_poly(cap, poly) for cap in y.caps):
            return True
        if any(_poly_poly(poly, other) for other in y.polys):
            return True
    return False


def ratsnest(board):
    """-> (airwires [{"net", "a", "b"}], islands per net {net: count})."""
    copper = _stack_order(board)
    items = _items(board, copper)
    by_net = {}
    for i, it in enumerate(items):
        by_net.setdefault(it.net, []).append(i)
    dsu = _DSU(len(items))
    for idx in by_net.values():
        for k, i in enumerate(idx):
            for j in idx[k + 1:]:
                if dsu.find(i) != dsu.find(j) and _touch(items[i], items[j]):
                    dsu.union(i, j)
    _GRIDS.clear()
    airwires, islands = [], {}
    for net, idx in sorted(by_net.items()):
        groups = {}
        for i in idx:
            if items[i].kind != "track":          # bare tracks need no airwire
                groups.setdefault(dsu.find(i), []).append(i)
        clusters = list(groups.values())
        islands[net] = len(clusters)
        airwires.extend(_mst(net, clusters, items))
    return airwires, islands


def _mst(net, clusters, items):
    if len(clusters) < 2:
        return []
    pts = [[a for i in c for a in items[i].anchors] for c in clusters]
    n = len(clusters)
    in_tree = [False] * n
    best = [math.inf] * n
    link = [None] * n
    best[0] = 0.0
    edges = []
    for _ in range(n):
        u = min((k for k in range(n) if not in_tree[k]), key=lambda k: best[k])
        in_tree[u] = True
        if link[u] is not None:
            edges.append({"net": net, "a": link[u][0], "b": link[u][1]})
        for v in range(n):
            if in_tree[v]:
                continue
            d, pair = _closest(pts[u], pts[v])
            if d < best[v]:
                best[v] = d
                link[v] = pair
    return edges


def _closest(pa, pb):
    best, pair = math.inf, None
    for a in pa:
        for b in pb:
            d = (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
            if d < best:
                best, pair = d, (a, b)
    return math.sqrt(best), pair


def _stack_order(board):
    """Copper layers front to back (F.Cu, In1..InN, B.Cu)."""
    names = board.copper
    inner = sorted((n for n in names if n.startswith("In")),
                   key=lambda n: int("".join(ch for ch in n if ch.isdigit()) or 0))
    return [n for n in ("F.Cu",) if n in names] + inner + [n for n in ("B.Cu",) if n in names]

"""Geometry helpers shared by the schematic and board models.

Conventions: millimetres, sheet/board space is Y-down (KiCad screen space).
KiCad symbol libraries are written Y-up; `lib_to_local` flips them once at
resolve time so everything after that is Y-down.
"""

from __future__ import annotations

import math

# 2x2 integer matrices as (a, b, c, d): (x, y) -> (a*x + b*y, c*x + d*y)
IDENTITY = (1, 0, 0, 1)

# Y-down rotation of a symbol by its file angle (KiCad: positive = CCW on
# screen). Derived from eeschema's SYM_ORIENT_* transforms after the Y flip.
_ROT = {
    0: (1, 0, 0, 1),
    90: (0, 1, -1, 0),
    180: (-1, 0, 0, -1),
    270: (0, -1, 1, 0),
}
_MIRROR = {
    None: (1, 0, 0, 1),
    "x": (1, 0, 0, -1),      # mirror about the X axis: flips vertically
    "y": (-1, 0, 0, 1),      # mirror about the Y axis: flips horizontally
}


def matmul(m, n):
    """m · n (apply n first, then m)."""
    a, b, c, d = m
    e, f, g, h = n
    return (a * e + b * g, a * f + b * h, c * e + d * g, c * f + d * h)


def apply(m, p):
    a, b, c, d = m
    return (a * p[0] + b * p[1], c * p[0] + d * p[1])


def invert(m):
    """Inverse of an orthogonal ±1 matrix (its transpose)."""
    a, b, c, d = m
    return (a, c, b, d)


def swaps_axes(m):
    return m[0] == 0


def norm_angle(deg):
    """Snap to 0/90/180/270 (KiCad symbols only rotate in quarter turns)."""
    return int(round(float(deg) / 90.0)) % 4 * 90


def symbol_matrix(rot, mirror):
    """Y-down orientation of a placed symbol: rotate, then mirror (eeschema
    applies the mirror after the rotation)."""
    return matmul(_MIRROR.get(mirror, IDENTITY), _ROT[norm_angle(rot)])


def rot_matrix(deg):
    return _ROT[norm_angle(deg)]


def lib_to_local(p):
    """Library (Y-up) point -> symbol-local Y-down point."""
    return (p[0], -p[1])


def add(p, q):
    return (p[0] + q[0], p[1] + q[1])


def sub(p, q):
    return (p[0] - q[0], p[1] - q[1])


def scale(p, k):
    return (p[0] * k, p[1] * k)


def r4(v):
    """Round to KiCad's useful precision (0.1 µm) for output and keys."""
    return round(v + 0.0, 4)


def pt(p):
    return [r4(p[0]), r4(p[1])]


def key(p):
    """Exact-coincidence key for connectivity (KiCad IU are nm; 0.1 µm is
    well below any grid and above float noise)."""
    return (int(round(p[0] * 10000)), int(round(p[1] * 10000)))


def on_segment(p, a, b, tol=1e-4):
    """True when p lies on segment a-b (inclusive of the ends)."""
    if not (min(a[0], b[0]) - tol <= p[0] <= max(a[0], b[0]) + tol and
            min(a[1], b[1]) - tol <= p[1] <= max(a[1], b[1]) + tol):
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length < tol:
        return math.hypot(p[0] - a[0], p[1] - a[1]) <= tol
    cross = (p[0] - a[0]) * dy - (p[1] - a[1]) * dx
    return abs(cross) / length <= tol


class BBox:
    __slots__ = ("x0", "y0", "x1", "y1")

    def __init__(self):
        self.x0 = self.y0 = math.inf
        self.x1 = self.y1 = -math.inf

    def add(self, p, pad=0.0):
        self.x0 = min(self.x0, p[0] - pad)
        self.y0 = min(self.y0, p[1] - pad)
        self.x1 = max(self.x1, p[0] + pad)
        self.y1 = max(self.y1, p[1] + pad)
        return self

    def merge(self, other):
        if other and not other.empty:
            self.add((other.x0, other.y0))
            self.add((other.x1, other.y1))
        return self

    @property
    def empty(self):
        return self.x0 > self.x1

    def to_list(self):
        if self.empty:
            return None
        return [r4(self.x0), r4(self.y0), r4(self.x1), r4(self.y1)]


def arc_center(s, m, e):
    """Circle centre through three points, None when collinear."""
    ax, ay = s
    bx, by = m
    cx, cy = e
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) +
          (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) +
          (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy)


def arc_bbox(s, m, e):
    """Tight-enough bbox of a three-point arc (ends, mid and crossed axes)."""
    box = BBox().add(s).add(m).add(e)
    c = arc_center(s, m, e)
    if c is None:
        return box
    r = math.hypot(s[0] - c[0], s[1] - c[1])
    a0 = math.atan2(s[1] - c[1], s[0] - c[0])
    am = math.atan2(m[1] - c[1], m[0] - c[0])
    a1 = math.atan2(e[1] - c[1], e[0] - c[0])

    def ccw_between(a, x, b):
        span = (b - a) % (2 * math.pi)
        return (x - a) % (2 * math.pi) <= span

    ccw = ccw_between(a0, am, a1)
    for k in range(4):
        ang = k * math.pi / 2
        inside = ccw_between(a0, ang, a1) if ccw else ccw_between(a1, ang, a0)
        if inside:
            box.add((c[0] + r * math.cos(ang), c[1] + r * math.sin(ang)))
    return box

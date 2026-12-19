"""Board geometry: footprint transforms and pad outlines as world polygons.

KiCad board space is Y down; rotations in the file are degrees,
counter-clockwise on screen. Pad and text angles in the file are absolute
(they already include the footprint rotation); positions inside a footprint
are footprint-local.
"""

from __future__ import annotations

import math

ARC_STEPS = 6          # segments per rounded corner quarter


def rotate(p, deg):
    """Rotate a vector CCW on screen (Y down) by deg."""
    if not deg:
        return (p[0], p[1])
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return (p[0] * c + p[1] * s, -p[0] * s + p[1] * c)


def place(origin, deg, local):
    q = rotate(local, deg)
    return (origin[0] + q[0], origin[1] + q[1])


def _corner(cx, cy, r, a0):
    return [(cx + r * math.cos(math.radians(a0 + 90.0 * k / ARC_STEPS)),
             cy + r * math.sin(math.radians(a0 + 90.0 * k / ARC_STEPS)))
            for k in range(ARC_STEPS + 1)]


def rounded_rect(w, h, r):
    """Centred rounded rectangle (r clamped), clockwise on screen."""
    r = max(0.0, min(r, w / 2, h / 2))
    x, y = w / 2 - r, h / 2 - r
    if r <= 1e-9:
        return [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    pts = []
    pts += _corner(x, y, r, 0)          # bottom right (Y down)
    pts += _corner(-x, y, r, 90)        # bottom left
    pts += _corner(-x, -y, r, 180)      # top left
    pts += _corner(x, -y, r, 270)       # top right
    return pts


def pad_outline(shape, size, rratio=0.25, delta=(0.0, 0.0)):
    """Pad-local outline polygon (None for circles, drawn as circles)."""
    w, h = size
    if shape == "circle":
        return None
    if shape == "oval":
        return rounded_rect(w, h, min(w, h) / 2)
    if shape == "roundrect":
        return rounded_rect(w, h, rratio * min(w, h))
    if shape == "trapezoid":
        dx, dy = delta[0] / 2, delta[1] / 2
        return [(-w / 2 - dy, -h / 2 + dx), (w / 2 + dy, -h / 2 - dx),
                (w / 2 - dy, h / 2 + dx), (-w / 2 + dy, h / 2 - dx)]
    return rounded_rect(w, h, 0.0)       # rect, chamfered rect, custom anchor


def point_in_poly(p, poly):
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > p[1]) != (yj > p[1]):
            x = xi + (p[1] - yi) * (xj - xi) / ((yj - yi) or 1e-12)
            if p[0] < x:
                inside = not inside
        j = i
    return inside


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_cross(a, b, c, d):
    """Proper or touching intersection of segments a-b and c-d."""
    d1, d2 = _orient(c, d, a), _orient(c, d, b)
    d3, d4 = _orient(a, b, c), _orient(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return True
    return False


def seg_dist(p, a, b):
    vx, vy = b[0] - a[0], b[1] - a[1]
    l2 = vx * vx + vy * vy
    t = 0.0 if not l2 else max(0.0, min(1.0, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / l2))
    return math.hypot(p[0] - (a[0] + t * vx), p[1] - (a[1] + t * vy))


def arc_points(s, m, e, steps=16):
    """Polyline through a three-point arc (falls back to the chord)."""
    ax, ay = s
    bx, by = m
    cx, cy = e
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [s, e]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    a0 = math.atan2(ay - uy, ax - ux)
    am = math.atan2(by - uy, bx - ux)
    a1 = math.atan2(cy - uy, cx - ux)
    tau = 2 * math.pi
    sweep = (a1 - a0) % tau
    if (am - a0) % tau > sweep:          # mid not on the CCW-angle path
        sweep -= tau
    return [(ux + r * math.cos(a0 + sweep * k / steps),
             uy + r * math.sin(a0 + sweep * k / steps)) for k in range(steps + 1)]

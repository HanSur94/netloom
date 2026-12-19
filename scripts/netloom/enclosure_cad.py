"""Enclosure solids (#576): body and lid of an enclosure plan, written as STEP, STL or GLB.

    available()            raises EnclosureCadError when build123d is not installed
    build(plan)            (body, lid) build123d shapes of a plan of enclosure.plan()
    write(plan, path, fmt) builds both, closed (lid on top), and writes one file

Only this module imports build123d (requirements-enclosure.txt), and only inside the
functions: importing the module works without it. A plan that lacks a field the build
needs is refused with the field's name; nothing is guessed. Lengths are assembly
millimetres (x right, y down, z up); the lid sits at plan["lid"]["z0"], on top of the body.

The vertical outer edges are rounded first, then the cavity is cut, so the walls keep
their thickness around the corners.
"""

import os

FORMATS = ("step", "stl", "glb")
MISSING_MESSAGE = ("Enclosure export needs the optional build123d package: "
                   "pip install -r requirements-enclosure.txt")
CORNER_RADIUS_MM = 1.5       # rounding of the vertical outer edges (the plan has none)
STANDOFF_SINK_MM = 0.5       # a standoff reaches this far into the floor so the union is solid
CUT_OVERSHOOT_MM = 1.0       # cutters stick out of the part by this much

_NEEDED = {"params": ("wall",), "box": ("x0", "y0", "x1", "y1", "z0", "z1"), "floor": ("z1",),
           "lid": ("z0", "z1", "holes"), "standoffs": (), "openings": ()}
_ITEMS = {"standoffs": ("x", "y", "d", "hole_d", "z0", "z1"),
          "openings": ("wall", "center", "width", "z", "height"),
          "lid.holes": ("x", "y", "d")}


class EnclosureCadError(Exception):
    pass


def _bd():
    try:
        import build123d
    except ImportError:
        raise EnclosureCadError(MISSING_MESSAGE) from None
    return build123d


def available():
    """Return normally when build123d can be used, else raise EnclosureCadError."""
    _bd()


def _need(obj, key, path):
    if not isinstance(obj, dict) or obj.get(key) is None:
        raise EnclosureCadError("plan lacks the field %s" % path)
    return obj[key]


def _check(plan):
    """Raise EnclosureCadError naming the first field the plan lacks."""
    if not isinstance(plan, dict):
        raise EnclosureCadError("plan is not an object")
    for key, subs in _NEEDED.items():
        val = _need(plan, key, key)
        for sub in subs:
            _need(val, sub, "%s.%s" % (key, sub))
    for path, keys in _ITEMS.items():
        items = plan["lid"]["holes"] if path == "lid.holes" else plan[path]
        if not isinstance(items, list):
            raise EnclosureCadError("plan field %s is not a list" % path)
        for i, item in enumerate(items):
            for k in keys:
                _need(item, k, "%s[%d].%s" % (path, i, k))
    for o in plan["openings"]:
        if o["wall"] not in ("left", "right", "top", "bottom"):
            raise EnclosureCadError("plan field openings.wall is not left, right, top or bottom")


def _cuboid(b, x0, y0, z0, x1, y1, z1):
    return b.Pos((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2) * b.Box(x1 - x0, y1 - y0, z1 - z0)


def _cylinder(b, x, y, z0, z1, d):
    return b.Pos(x, y, (z0 + z1) / 2) * b.Cylinder(d / 2, z1 - z0)


def _rounded(b, x0, y0, z0, x1, y1, z1):
    """A cuboid whose vertical edges are rounded (never more than the footprint allows)."""
    solid = _cuboid(b, x0, y0, z0, x1, y1, z1)
    radius = min(CORNER_RADIUS_MM, (x1 - x0) / 2.5, (y1 - y0) / 2.5)
    return b.fillet(solid.edges().filter_by(b.Axis.Z), radius)


def _opening_cutter(b, o, box, wall):
    """The cutter of one opening: through the wall `o["wall"]` and no further."""
    over = CUT_OVERSHOOT_MM
    z0, z1 = o["z"] - o["height"] / 2, o["z"] + o["height"] / 2
    a0, a1 = o["center"] - o["width"] / 2, o["center"] + o["width"] / 2
    if o["wall"] == "left":
        return _cuboid(b, box["x0"] - over, a0, z0, box["x0"] + wall, a1, z1)
    if o["wall"] == "right":
        return _cuboid(b, box["x1"] - wall, a0, z0, box["x1"] + over, a1, z1)
    if o["wall"] == "top":
        return _cuboid(b, a0, box["y0"] - over, z0, a1, box["y0"] + wall, z1)
    return _cuboid(b, a0, box["y1"] - wall, z0, a1, box["y1"] + over, z1)


def build(plan):
    """(body, lid): the open box with standoffs and openings, and the lid plate with holes."""
    _check(plan)
    b = _bd()
    box, lid, wall = plan["box"], plan["lid"], plan["params"]["wall"]
    body = _rounded(b, box["x0"], box["y0"], box["z0"], box["x1"], box["y1"], lid["z0"])
    body -= _cuboid(b, box["x0"] + wall, box["y0"] + wall, plan["floor"]["z1"],
                    box["x1"] - wall, box["y1"] - wall, lid["z0"] + CUT_OVERSHOOT_MM)
    for s in plan["standoffs"]:
        post = _cylinder(b, s["x"], s["y"], s["z0"] - STANDOFF_SINK_MM, s["z1"], s["d"])
        post -= _cylinder(b, s["x"], s["y"], s["z0"], s["z1"] + CUT_OVERSHOOT_MM, s["hole_d"])
        body += post
    for o in plan["openings"]:
        body -= _opening_cutter(b, o, box, wall)
    plate = _rounded(b, box["x0"], box["y0"], lid["z0"], box["x1"], box["y1"], box["z1"])
    for h in lid["holes"]:
        plate -= _cylinder(b, h["x"], h["y"], lid["z0"] - CUT_OVERSHOOT_MM,
                           box["z1"] + CUT_OVERSHOOT_MM, h["d"])
    return body, plate


def write(plan, path, fmt):
    """Build body and lid, closed, and write them to `path` as step, stl or glb."""
    if fmt not in FORMATS:
        raise EnclosureCadError("format must be one of %s" % ", ".join(FORMATS))
    b = _bd()
    body, plate = build(plan)
    shape = b.Compound([body, plate])
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    if fmt == "step":
        ok = b.export_step(shape, path)
    elif fmt == "stl":
        ok = b.export_stl(shape, path)
    else:
        ok = b.export_gltf(shape, path, binary=True)
    if ok is False or not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise EnclosureCadError("build123d wrote no %s file" % fmt)
    return path

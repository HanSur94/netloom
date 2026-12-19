"""Shared machinery of the agent's view tools (view.schematic and friends).

Parses the common arguments (region, margin, zoom, highlight, size), resolves
a region to a box in mm from item geometry, caps the image size and writes the
caption. A view tool returns `image_result(png, caption, ...)`: the caption is
the normal text of the result, the PNG travels in a private field that the
native loop and the MCP server hand to the model as image content. Nothing
here needs kicad-cli.

Geometry (what a tool passes to resolve_region), all boxes (x0, y0, x1, y1) mm:
    {"sheet": box, "name": str, "refs": {ref: box}, "pins": {"U1.4": box},
     "nets": {name: box}}
"""

import math
import os
import re
from collections import namedtuple

MAX_SIZE = 1600                       # px on the long side, never exceeded
IMAGE_PART_MAX = 5 * 1024 * 1024      # bytes of one image sent to the provider
PX_PER_MM = 5                         # scale of zoom 1; zoom N is N times this
IMAGE_KEY = "_image"                  # PNG bytes or a path; never in JSON or history

REF_RE = re.compile(r"[A-Za-z]+\d+")
PIN_RE = re.compile(r"([A-Za-z]+\d+)\.(\w+)")

Region = namedtuple("Region", "box label note")


class ViewError(ValueError):
    """a bad view argument or an unresolvable region; the text is for the model"""


def _number(value, what):
    if isinstance(value, bool):
        raise ViewError("%s must be a number, not %r" % (what, value))
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ViewError("%s must be a number, not %r" % (what, value))
    if not math.isfinite(num):
        raise ViewError("%s must be a finite number, not %r" % (what, value))
    return num


def _box(value):
    parts = value.split(",") if isinstance(value, str) else value
    if not isinstance(parts, (list, tuple)) or len(parts) != 4:
        raise ViewError("region box must be x0,y0,x1,y1 in mm, got %r" % (value,))
    try:
        x0, y0, x1, y1 = (_number(p, "region") for p in parts)
    except ViewError:
        raise ViewError("region box must be four numbers x0,y0,x1,y1 in mm, got %r"
                        % (value,))
    if x1 <= x0 or y1 <= y0:
        raise ViewError("region box needs x1 > x0 and y1 > y0, got %r" % (value,))
    return (x0, y0, x1, y1)


def _region(value):
    if value is None:
        return {"kind": "sheet"}
    if isinstance(value, (list, tuple)) or (isinstance(value, str) and "," in value):
        return {"kind": "box", "box": _box(value)}
    if not isinstance(value, str) or not value.strip():
        raise ViewError("region must be a box [x0,y0,x1,y1] in mm, a reference "
                        "(U1), a pin (U1.4), a net name or 'selection', got %r"
                        % (value,))
    name = value.strip()
    if name.lower() == "selection":
        return {"kind": "selection"}
    if PIN_RE.fullmatch(name):
        return {"kind": "pin", "name": name}
    if REF_RE.fullmatch(name):
        return {"kind": "ref", "name": name}
    return {"kind": "net", "name": name}


def parse_view_args(args):
    """-> {"region", "margin", "zoom", "highlight", "size"}; ViewError if malformed."""
    args = args or {}
    margin = args.get("margin")
    if margin is None:
        margin = 0
    margin = _number(margin, "margin")
    if margin < 0:
        raise ViewError("margin must be 0 or more mm, got %r" % (args.get("margin"),))
    zoom = args.get("zoom", "fit")
    if zoom is None:
        zoom = "fit"
    if zoom != "fit":
        zoom = _number(zoom, "zoom")
        if zoom <= 0:
            raise ViewError("zoom must be a positive number or 'fit', got %r"
                            % (args.get("zoom"),))
    size = args.get("size")
    size = MAX_SIZE if size is None else _number(size, "size")
    if size <= 0:
        raise ViewError("size must be a positive number of pixels, got %r" % (size,))
    highlight = args.get("highlight")
    if highlight is None:
        highlight = []
    elif isinstance(highlight, str):
        highlight = [highlight]
    if not isinstance(highlight, list) or not all(
            isinstance(h, str) and h.strip() for h in highlight):
        raise ViewError("highlight must be a name or a list of names "
                        "(references, pins, nets)")
    return {"region": _region(args.get("region")), "margin": margin, "zoom": zoom,
            "highlight": highlight, "size": min(int(size), MAX_SIZE)}


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _lookup(table, key, what, noun="schematic"):
    try:
        return table[key]
    except KeyError:
        raise ViewError("unknown %s %s in this %s" % (what, key, noun))


def resolve_region(spec, margin, geometry, selection=None):
    """a parsed region -> Region(box, label, note), margin applied and the box
    kept inside the sheet. Unknown names raise ViewError naming them."""
    sheet = tuple(geometry["sheet"])
    noun = geometry.get("noun", "schematic")
    kind, note = spec["kind"], ""
    if kind == "sheet":
        box, label = sheet, geometry.get("name") or "sheet"
    elif kind == "box":
        box, label = spec["box"], "region"
    elif kind == "ref":
        box = _lookup(geometry.get("refs") or {}, spec["name"], "reference", noun)
        label = spec["name"]
    elif kind == "pin":
        ref = PIN_RE.fullmatch(spec["name"]).group(1)
        _lookup(geometry.get("refs") or {}, ref, "reference", noun)
        box = _lookup(geometry.get("pins") or {}, spec["name"],
                      "pad" if noun == "board" else "pin", noun)
        label = spec["name"]
    elif kind == "net":
        box = _lookup(geometry.get("nets") or {}, spec["name"], "net", noun)
        label = "net " + spec["name"]
    else:                                  # selection
        known = {}
        for table in ("refs", "pins", "nets"):
            known.update(geometry.get(table) or {})
        boxes = [known[i] for i in selection or [] if i in known]
        if boxes:
            box, label = _union(boxes), "selection"
        else:
            box, label = sheet, geometry.get("name") or "sheet"
            note = "no selection, showing the whole %s" % ("board" if noun == "board" else "sheet")
    box = tuple(float(v) for v in box)
    if margin:
        box = (box[0] - margin, box[1] - margin, box[2] + margin, box[3] + margin)
    # a board also has parts outside its outline (not placed yet): `limits` reaches them
    lim = tuple(geometry.get("limits") or sheet)
    box = (max(box[0], lim[0]), max(box[1], lim[1]),
           min(box[2], lim[2]), min(box[3], lim[3]))
    if box[2] - box[0] <= 0 or box[3] - box[1] <= 0:
        raise ViewError("that region lies outside the %s (%s,%s to %s,%s mm)"
                        % (noun, _g(lim[0]), _g(lim[1]), _g(lim[2]), _g(lim[3])))
    return Region(box, label, note)


def _g(value):
    return "%g" % value


def caption(kind, name, region, zoom):
    """what the image shows: subject, scale, region in mm (and why, on a fallback)"""
    x0, y0, x1, y1 = region.box
    text = "%s view of %s: %s, zoom %s, %s,%s–%s,%s mm" % (
        kind, name, region.label, zoom if zoom == "fit" else _g(zoom),
        _g(x0), _g(y0), _g(x1), _g(y1))
    return text + (" (%s)" % region.note if region.note else "")


def pixel_size(box, zoom, size):
    """(width, height) px of a render of `box`: 'fit' fills `size` on the long
    side, a number is PX_PER_MM * zoom per mm, never above `size`."""
    width, height = box[2] - box[0], box[3] - box[1]
    long_mm = max(width, height)
    long_px = size if zoom == "fit" else min(size, long_mm * PX_PER_MM * zoom)
    long_px = min(long_px, MAX_SIZE)
    scale = long_px / long_mm
    return max(1, round(width * scale)), max(1, round(height * scale))


def render_within_limit(render, size):
    """render(size) -> PNG bytes; smaller and smaller until it is under
    IMAGE_PART_MAX, else a ViewError that says the image was too large."""
    size = min(int(size), MAX_SIZE)
    while True:
        data = render(size)
        if len(data) <= IMAGE_PART_MAX:
            return data
        if size <= 200:
            raise ViewError("the image was too large (%d bytes, limit %d) even at "
                            "%d px; ask for a smaller region" % (len(data),
                                                                IMAGE_PART_MAX, size))
        size = int(size * 0.7)


def image_result(png, text, **fields):
    """a tool result with an image: `text` is the caption, `png` bytes (or a
    file path) goes in a private field."""
    if isinstance(png, (bytes, bytearray)) and len(png) > IMAGE_PART_MAX:
        return {"ok": False, "error": "the image was too large (%d bytes)" % len(png)}
    return dict(fields, ok=True, caption=text, **{IMAGE_KEY: png})


def image_of(result):
    """(png bytes, caption) of a tool result, or None when it carries no image."""
    if not isinstance(result, dict) or not result.get(IMAGE_KEY):
        return None
    data = result[IMAGE_KEY]
    if isinstance(data, str):
        try:
            if os.path.getsize(data) > IMAGE_PART_MAX:
                return None
            with open(data, "rb") as fh:
                data = fh.read()
        except OSError:
            return None
    if len(data) > IMAGE_PART_MAX:
        return None
    return bytes(data), str(result.get("caption") or "")


def public(result):
    """the result without its private image field (what text and history keep)"""
    return {k: v for k, v in result.items() if k != IMAGE_KEY}

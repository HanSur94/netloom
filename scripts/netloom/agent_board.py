"""Board steps the agent could not take: outline, placement, routing.

After `design.update-pcb` a new board has its parts in a row below an
outline that does not exist, and no tool led from there to a routed board.
Three steps close the gap, each ONE ledger entry (one undo in the editor):

    design.board-outline   an Edge.Cuts outline: rectangle (given, or fitted),
                           rounded rectangle, circle or polygon
    design.autoplace       parts lying outside the outline, packed inside it
    design.autoroute       Freerouting on a copy; the new copper is added here
    design.mounting-holes  four library mounting holes, one in each corner (or one at 'at')

None of them rewrites what is there: an existing outline is refused (changing
Edge.Cuts is the user's decision), placed parts stay where they are, and the
router only adds tracks and vias.
"""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import board_rules  # noqa: E402
import common  # noqa: E402
import edit_session  # noqa: E402
import mounting_holes  # noqa: E402
import pcb_model  # noqa: E402
import section_order as section_order_mod  # noqa: E402
import pcb_autoplace  # noqa: E402  (needed_size: plain geometry, no KiCad)
import via_stitch  # noqa: E402
import view_bulk
import view_commands  # noqa: E402

EDGE = "Edge.Cuts"
OUTLINE_WIDTH = 0.1            # mm, the stroke KiCad draws an outline with
SIZE_MIN, SIZE_MAX = 5.0, 500.0
PLACE_SPACING = 1.5            # mm between parts: room for a track and the text
DEFAULT_MARGIN = 3.0           # mm between the parts and a fitted outline
PLACE_MARGIN = 2.5             # mm to the outline: room for the reference text
BODY_PAD = 0.5                 # mm added around a part's pads (its body)
COURT_GAP = 0.05               # mm around a courtyard, so two never touch
ROUTE_TIMEOUT = 420            # s; a whole Freerouting run
ROUTE_ITEMS_CAP = 5000         # tracks + vias taken over from one run
_KEY = 4                       # decimals when comparing coordinates


def _num(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("%s must be a number" % name)
    if not lo <= value <= hi:
        raise ValueError("%s must be %g..%g" % (name, lo, hi))
    return float(value)


def _model(path, project_dir):
    return view_commands._model("pcb", path, project_dir)


def _outline_box(items):
    """Bounding box of the Edge.Cuts graphics, or None without an outline."""
    pts = []
    for g in items.get("graphics") or []:
        if g.get("layer") != EDGE:
            continue
        pts += g.get("pts") or []
        if g.get("c") and g.get("r"):           # a circle carries centre and radius
            (cx, cy), r = g["c"], g["r"]
            pts += [[cx - r, cy - r], [cx + r, cy + r]]
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return [min(xs), min(ys), max(xs), max(ys)]


def _part_boxes(model, items, courtyards=True):
    """reference -> {uuid, at, rot, box, extent, lib}: the box is around the part's pads
    and its courtyard,
    the extent around its pads, courtyard and silkscreen (without BODY_PAD)."""
    boxes = {}
    graphics = model.footprint_extents()
    for pad in items.get("pads") or []:
        box = pad.get("bbox")
        if not box:
            continue
        cur = boxes.get(pad["ref"])
        boxes[pad["ref"]] = box[:] if cur is None else [
            min(cur[0], box[0]), min(cur[1], box[1]), max(cur[2], box[2]), max(cur[3], box[3])]
    out = {}
    for fp in model.footprints():
        ref = fp["reference"]
        x, y = fp["at"]
        box = boxes.get(ref) or [x - 1.0, y - 1.0, x + 1.0, y + 1.0]
        gfx = graphics.get(ref) or {}
        extent = [box[0], box[1], box[2], box[3]]
        if gfx.get("box"):
            g = gfx["box"]
            extent = [min(extent[0], g[0]), min(extent[1], g[1]),
                      max(extent[2], g[2]), max(extent[3], g[3])]
        body = [box[0] - BODY_PAD, box[1] - BODY_PAD, box[2] + BODY_PAD, box[3] + BODY_PAD]
        court = gfx.get("courtyard") if courtyards else None
        if court:                # two courtyards that overlap are a DRC error: keep them apart
            body = [min(body[0], court[0] - COURT_GAP), min(body[1], court[1] - COURT_GAP),
                    max(body[2], court[2] + COURT_GAP), max(body[3], court[3] + COURT_GAP)]
        out[ref] = {"uuid": fp["uuid"], "at": [x, y], "rot": fp["rot"],
                    "box": body,
                    "extent": extent, "lib": gfx.get("lib", ""),
                    "court": gfx.get("courtyard")}
    return out


def _inside(at, box):
    return box[0] <= at[0] <= box[2] and box[1] <= at[1] <= box[3]


# ---- outline ----------------------------------------------------------------- #

SHAPES = ("rect", "rounded", "circle", "polygon")
POLY_MAX = 64                  # corners: what one polygon outline may have


def _required(arguments, name, shape):
    if arguments.get(name) is None:
        raise ValueError("%s is required for shape %s" % (name, shape))
    return arguments[name]


def _top_left(arguments):
    at = arguments.get("at") or [100.0, 100.0]
    if not isinstance(at, list) or len(at) != 2:
        raise ValueError("at must be [x, y] in mm (the top-left corner)")
    return _num(at[0], "at x", -1000, 1000), _num(at[1], "at y", -1000, 1000)


def _polygon_points(points):
    if not isinstance(points, list) or not 3 <= len(points) <= POLY_MAX:
        raise ValueError("points must be a list of 3..%d [x, y] pairs" % POLY_MAX)
    out = []
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) != 2:
            raise ValueError("points: every entry must be an [x, y] pair")
        out.append([_num(p[0], "points x", -1000, 1000),
                    _num(p[1], "points y", -1000, 1000)])
    return out


def _rounded_graphics(box, r):
    """4 lines and 4 quarter arcs (start, mid, end) running clockwise round box."""
    x0, y0, x1, y1 = box
    k = r * (1 - 2 ** -0.5)                    # a corner arc's mid point, off the corner
    graphics = []
    for a, b, mid in (
            ([x0 + r, y0], [x1 - r, y0], None),
            ([x1 - r, y0], [x1, y0 + r], [x1 - k, y0 + k]),
            ([x1, y0 + r], [x1, y1 - r], None),
            ([x1, y1 - r], [x1 - r, y1], [x1 - k, y1 - k]),
            ([x1 - r, y1], [x0 + r, y1], None),
            ([x0 + r, y1], [x0, y1 - r], [x0 + k, y1 - k]),
            ([x0, y1 - r], [x0, y0 + r], None),
            ([x0, y0 + r], [x0 + r, y0], [x0 + k, y0 + k])):
        if mid:
            graphics.append(("arc", [a, mid, b]))
        elif a != b:                           # r = half a side leaves no straight part
            graphics.append(("line", [a, b]))
    return graphics


def outline(project_dir, file, arguments):
    """Draw the board outline when there is none."""
    path = os.path.join(project_dir, file)
    with view_commands._LOCK:
        model = _model(path, project_dir)
        items = model.items()
        have = _outline_box(items)
    if have:
        return {"ok": False, "outline": have,
                "error": "the board already has an outline (%g x %g mm); changing "
                         "Edge.Cuts is the user's decision"
                         % (round(have[2] - have[0], 3), round(have[3] - have[1], 3))}
    shape = arguments.get("shape") or "rect"
    if shape not in SHAPES:
        raise ValueError("shape must be one of %s" % ", ".join(SHAPES))
    graphics = None                  # what a rectangle is not: several graphics
    width, height = arguments.get("width"), arguments.get("height")
    if shape == "rounded":
        width = _num(_required(arguments, "width", shape), "width", SIZE_MIN, SIZE_MAX)
        height = _num(_required(arguments, "height", shape), "height", SIZE_MIN, SIZE_MAX)
        radius = _num(_required(arguments, "corner_radius", shape), "corner_radius",
                      -1e9, 1e9)
        if not 0 < radius <= min(width, height) / 2.0:
            raise ValueError("corner_radius must be above 0 and at most half the "
                             "smaller side (%g mm)" % (min(width, height) / 2.0))
        x0, y0 = _top_left(arguments)
        box, how = [x0, y0, x0 + width, y0 + height], "rounded rectangle"
        graphics = _rounded_graphics(box, radius)
    elif shape == "circle":
        diameter = _num(_required(arguments, "diameter", shape), "diameter",
                        SIZE_MIN, SIZE_MAX)
        x0, y0 = _top_left(arguments)
        box, how = [x0, y0, x0 + diameter, y0 + diameter], "circle"
        centre = [x0 + diameter / 2.0, y0 + diameter / 2.0]
        graphics = [("circle", [centre, [centre[0] + diameter / 2.0, centre[1]]])]
    elif shape == "polygon":
        pts = _polygon_points(_required(arguments, "points", shape))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        box, how = [min(xs), min(ys), max(xs), max(ys)], "polygon"
        graphics = [("line", [pts[i], pts[(i + 1) % len(pts)]]) for i in range(len(pts))]
    elif (width is None) != (height is None):
        raise ValueError("give both width and height, or neither to fit the parts")
    elif width is not None:
        width = _num(width, "width", SIZE_MIN, SIZE_MAX)
        height = _num(height, "height", SIZE_MIN, SIZE_MAX)
        x0, y0 = _top_left(arguments)
        box, how = [x0, y0, x0 + width, y0 + height], "given size"
    else:
        margin = _num(arguments.get("margin", DEFAULT_MARGIN), "margin", 0.5, 50)
        with view_commands._LOCK:
            parts = _part_boxes(_model(path, project_dir), items)
        if not parts:
            raise ValueError("no parts on the board to fit an outline around: "
                             "give width and height")
        # parts still lie in update-pcb's row: size the board so that
        # design.autoplace (its spacing, its margin) gets every one of them in
        refs = sorted(parts)
        sizes = [(parts[r]["box"][2] - parts[r]["box"][0],
                  parts[r]["box"][3] - parts[r]["box"][1]) for r in refs]
        links = _links(items)
        inset = max(margin, PLACE_MARGIN)
        side = max(SIZE_MIN, (2.0 * sum((w + PLACE_SPACING) * (h + PLACE_SPACING)
                                        for w, h in sizes)) ** 0.5)
        for _ in range(40):
            if not place_connected(refs, sizes, links, side, side, PLACE_SPACING)[1]:
                break
            side *= 1.15
        need_w = need_h = side + 2 * inset
        box, how = [100.0, 100.0, 100.0 + need_w, 100.0 + need_h], "fitted to the parts"
    box = [round(v, 3) for v in box]
    if graphics is None:
        graphics = [("rect", [box[:2], box[2:]])]
    graphics = [(kind, [[round(v, 4) for v in p] for p in pts]) for kind, pts in graphics]
    with view_commands._LOCK:
        seq = _model(path, project_dir).add_graphics(
            graphics, layer=EDGE, width=OUTLINE_WIDTH, label="board-outline")
    return {"ok": True, "kind": "pcb", "file": file, "applied": True,
            "outline": box, "size": [round(box[2] - box[0], 3), round(box[3] - box[1], 3)],
            "how": how, "seq": seq,
            "note": "applied immediately; undo with the editor's undo. Parts "
                    "outside it go in with design.autoplace"}


# ---- outline from a DXF -------------------------------------------------------- #

NPTH = """(footprint "netloom:NPTH_%(d)smm" (layer "F.Cu") (uuid "%(u0)s") (at %(x)s %(y)s)
  (property "Reference" "%(ref)s" (at 0 0 0) (layer "F.SilkS") (hide yes) (uuid "%(u1)s")
    (effects (font (size 1 1) (thickness 0.15))))
  (property "Value" "NPTH_%(d)smm" (at 0 0 0) (layer "F.Fab") (hide yes) (uuid "%(u2)s")
    (effects (font (size 1 1) (thickness 0.15))))
  (attr exclude_from_pos_files exclude_from_bom board_only)
  (pad "" np_thru_hole circle (at 0 0) (size %(d)s %(d)s) (drill %(d)s)
    (layers "*.Cu" "*.Mask") (uuid "%(u3)s")))"""


def dxf_graphics(plan, at=None, holes=False):
    """A dxf_outline plan as board graphics, its top-left corner moved to `at`.

    -> (graphics [(kind, points)], hole circles [(centre, diameter)], box).
    With `holes` the mounting-hole candidates leave the graphics and come
    back as the hole list.
    """
    import dxf_outline
    pts = [q for lp in plan["loops"] for s in lp["segments"]
           for q in dxf_outline._extent_points(s)]
    x_min, y_min = min(q[0] for q in pts), min(q[1] for q in pts)
    ax, ay = at if at else (100.0, 100.0)
    dx, dy = ax - x_min, ay - y_min
    mv = lambda q: [round(q[0] + dx, 4), round(q[1] + dy, 4)]
    graphics, drill = [], []
    for loop in plan["loops"]:
        for seg in loop["segments"]:
            if seg["kind"] == "circle":
                c, r = mv(seg["center"]), seg["radius"]
                if holes and loop["hole_candidate"]:
                    drill.append((c, round(2 * r, 4)))
                else:
                    graphics.append(("circle", [c, [round(c[0] + r, 4), c[1]]]))
            elif seg["kind"] == "arc":
                graphics.append(("arc", [mv(seg["start"]), mv(seg["mid"]), mv(seg["end"])]))
            else:
                graphics.append(("line", [mv(seg["start"]), mv(seg["end"])]))
    box = [round(ax, 3), round(ay, 3), round(ax + plan["width_mm"], 3),
           round(ay + plan["height_mm"], 3)]
    return graphics, drill, box


def import_dxf(project_dir, file, plan, holes=False, at=None):
    """Write a DXF outline plan to the board as ONE step (draw-once rule)."""
    import uuid
    path = os.path.join(project_dir, file)
    if not SIZE_MIN <= plan["width_mm"] <= SIZE_MAX or not SIZE_MIN <= plan["height_mm"] <= SIZE_MAX:
        raise ValueError("the DXF outline is %g x %g mm; a board must be %g..%g mm a side "
                         "(check the file's units)" % (round(plan["width_mm"], 3),
                                                       round(plan["height_mm"], 3), SIZE_MIN, SIZE_MAX))
    if at is not None:
        at = _top_left({"at": at})
    graphics, drill, box = dxf_graphics(plan, at, holes)
    if len(graphics) + len(drill) > ROUTE_ITEMS_CAP:
        raise ValueError("the DXF outline has %d items, over the %d limit"
                         % (len(graphics) + len(drill), ROUTE_ITEMS_CAP))
    with view_commands._LOCK:
        model = _model(path, project_dir)
        have = _outline_box(model.items())
        if have:
            return {"ok": False, "outline": have,
                    "error": "the board already has an outline (%g x %g mm); changing "
                             "Edge.Cuts is the user's decision"
                             % (round(have[2] - have[0], 3), round(have[3] - have[1], 3))}
        items = [{"sexpr": model._graphic_sexpr(kind, pts, EDGE, OUTLINE_WIDTH)}
                 for kind, pts in graphics]
        taken = {f["reference"] for f in model.footprints()}
        refs = mounting_holes._free_references(taken, len(drill))
        for ref, (centre, diameter) in zip(refs, drill):
            ids = {"u%d" % i: str(uuid.uuid4()) for i in range(4)}
            items.append({"sexpr": NPTH % dict(ids, ref=ref, d="%g" % diameter,
                                               x="%g" % centre[0], y="%g" % centre[1])})
        seq = model.edit("board-outline-dxf", [{"kind": "add-items", "items": items}])
    return {"ok": True, "kind": "pcb", "file": file, "applied": True, "outline": box,
            "size": [round(box[2] - box[0], 3), round(box[3] - box[1], 3)],
            "graphics": len(graphics), "holes": [{"ref": r, "at": c, "diameter": d}
                                                 for r, (c, d) in zip(refs, drill)],
            "how": "DXF layer %s" % plan["layer"], "seq": seq,
            "note": "applied as one step; undo with the editor's undo"}


# ---- placement ---------------------------------------------------------------- #

def _links(items):
    """(ref, ref) -> how strongly two parts belong together.

    A net with k parts ties each pair with 1 / (k - 1): the two ends of a
    signal count fully, a rail shared by ten parts hardly at all.
    """
    nets = {}
    for pad in items.get("pads") or []:
        name = pad.get("net") or ""
        if name and not name.startswith("unconnected-"):
            nets.setdefault(name, set()).add(pad["ref"])
    links = {}
    for refs in nets.values():
        if len(refs) < 2:
            continue
        w = 1.0 / (len(refs) - 1)
        for a in refs:
            for b in refs:
                if a != b:
                    links[(a, b)] = links.get((a, b), 0.0) + w
    return links


def place_connected(refs, sizes, links, width, height, spacing, blocked=(), fixed=None,
                    start=None):
    """Put boxes into a width x height area, each next to what it connects to.

    The part with the strongest ties goes first, in the middle; every further
    one takes the free spot closest (weighted by the ties) to the parts
    already there. Returns (slots, overflow) like pcb_autoplace.pack_grid:
    slots[i] = (x, y, False) of the box's top-left corner, or None.
    """
    placed = dict(fixed or {})                 # ref -> centre
    rects = [tuple(b) for b in blocked]
    slots, todo = [None] * len(refs), list(range(len(refs)))
    step = max(0.5, max(width, height) / 160.0)

    def tie(i):
        return sum(links.get((refs[i], other), 0.0) for other in placed)

    def total(i):
        return sum(w for (a, _b), w in links.items() if a == refs[i])

    def free(x, y, w, h):
        if x < 0 or y < 0 or x + w > width + 1e-6 or y + h > height + 1e-6:
            return False
        for rx, ry, rw, rh in rects:
            if x < rx + rw + spacing and rx < x + w + spacing \
                    and y < ry + rh + spacing and ry < y + h + spacing:
                return False
        return True

    while todo:
        # strongest tie to what is placed; with nothing placed, the best-connected part
        i = max(todo, key=lambda k: (tie(k), total(k), sizes[k][0] * sizes[k][1], -k))
        todo.remove(i)
        w, h = sizes[i]
        pulls = [(placed[o], links[(refs[i], o)]) for o in placed if (refs[i], o) in links]
        if not pulls:
            pulls = [(start or (width / 2.0, height / 2.0), 1.0)]
        best = None
        y = 0.0
        while y + h <= height + 1e-6:
            x = 0.0
            while x + w <= width + 1e-6:
                if free(x, y, w, h):
                    cx, cy = x + w / 2.0, y + h / 2.0
                    cost = sum(wt * (abs(cx - px) + abs(cy - py)) for (px, py), wt in pulls)
                    if best is None or cost < best[0] - 1e-9:
                        best = (cost, x, y)
                x += step
            y += step
        if best is None:
            continue
        _cost, x, y = best
        slots[i] = (round(x, 4), round(y, 4), False)
        rects.append((x, y, w, h))
        placed[refs[i]] = (x + w / 2.0, y + h / 2.0)
    return slots, [i for i, slot in enumerate(slots) if slot is None]


AUTO_SIDES = {"front": "F.Cu", "back": "B.Cu"}
EFFORT_MAX = 12
DECOUPLE_MAX = 3.0             # mm from a decoupling cap's pad to its IC pin
DECOUPLE_GAP = 0.2             # mm kept between a decoupling cap and other parts
DECOUPLE_REACH = 8.0           # mm round the pin that is searched for a free spot
GROW_STEP = 1.12
CONNECTOR_REF = ("J", "P", "CN", "CON", "X")
GROUND = ("GND", "AGND", "DGND", "PGND", "VSS", "GNDA", "GNDD", "EARTH", "0")


def _ref_prefix(ref):
    return ref.rstrip("0123456789?").upper()


def _is_connector(ref, node):
    import netloomcore.sexpr as ks
    lib = str(node[1].text if len(node) > 1 and isinstance(node[1], ks.Atom) else "")
    return _ref_prefix(ref) in CONNECTOR_REF or lib.startswith("Connector")


def _is_ground(net):
    return net.lstrip("/").upper() in GROUND


def _is_rail(net):
    name = net.lstrip("/").upper()
    return name.startswith(("+", "-")) or name.startswith(("VCC", "VDD", "VBAT", "VBUS", "VIN",
                                                             "VOUT", "3V3", "5V", "1V8", "12V"))


def _fp_nodes(model):
    import netloomcore.sexpr as ks
    return {model._fp_ref(n): n for n in ks.children(model.tree, "footprint")}


def _power_pins(nodes):
    """(ref, pad number) of every pad KiCad marks as a power input."""
    import netloomcore.sexpr as ks
    out = set()
    for ref, node in nodes.items():
        for pad in ks.children(node, "pad"):
            if (ks.value(pad, "pintype") or "").startswith("power_in"):
                out.add((ref, pad[1].text))
    return out


def sheet_spots(path):
    """reference -> where each unit of the part sits on the board's schematic (its
    root sheet), a list of positions; empty when there is none to read."""
    sch = os.path.splitext(path)[0] + ".kicad_sch"
    if not os.path.isfile(sch):
        return {}
    try:
        import netloom as ev
        symbols = ev.model_edit_model("sch", sch).items().get("symbols") or []
    except Exception:                  # no schematic to go by: the rail decides alone
        return {}
    spots = {}
    for s in symbols:                  # an IC drawn as several units has several places
        if s.get("reference") and isinstance(s.get("at"), (list, tuple)) and len(s["at"]) >= 2:
            spots.setdefault(s["reference"], []).append([s["at"][0], s["at"][1]])
    return spots


def _spot_gap(spots, a, b):
    """Shortest distance on the sheet between any unit of `a` and any unit of `b`."""
    def places(ref):
        got = spots[ref]
        return got if got and isinstance(got[0], (list, tuple)) else [got]
    return min(math.hypot(p[0] - q[0], p[1] - q[1]) for p in places(a) for q in places(b))


def decoupling_pairs(items, nodes, spots=None):
    """cap ref -> (ic ref, ic pad, cap pad): a 2-pin capacitor one of whose
    nets is a power pin of exactly one IC. On a rail that several ICs share, the
    capacitor belongs to the IC it is drawn next to in the schematic (`spots`)."""
    pads = items.get("pads") or []
    by_ref, by_net = {}, {}
    for pad in pads:
        by_ref.setdefault(pad["ref"], []).append(pad)
        if pad.get("net"):
            by_net.setdefault(pad["net"], []).append(pad)
    power = _power_pins(nodes)
    pairs = {}
    for ref, mine in by_ref.items():
        if _ref_prefix(ref) != "C" or len(mine) != 2 or not all(p.get("net") for p in mine):
            continue
        for pad in mine:
            net = pad["net"]
            if _is_ground(net) or net.startswith("unconnected-"):
                continue
            ics = {}
            for other in by_net[net]:
                oref = other["ref"]
                if _ref_prefix(oref) not in ("U", "IC") or oref in ics:
                    continue
                if (oref, other["pad"]) in power or (not power and _is_rail(net)):
                    ics[oref] = other
            if len(ics) > 1 and spots and ref in spots:
                drawn = [r for r in ics if r in spots]
                if drawn:
                    best = min(drawn, key=lambda r: (_spot_gap(spots, ref, r), r))
                    ics = {best: ics[best]}
            if len(ics) == 1:
                ic, ic_pad = next(iter(ics.items()))
                pairs[ref] = (ic, ic_pad["pad"], pad["pad"])
                break
    return pairs


def _box_gap(a, b):
    """Distance between two boxes (0 when they touch or overlap)."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _moved_point(point, part, at, rot, flip):
    """Where a point fixed to a part ends up when the part is put at `at`."""
    import pcb_model
    lx, ly = pcb_model._rot_offset(point[0] - part["at"][0], point[1] - part["at"][1],
                                   -part["rot"])
    dx, dy = pcb_model._rot_offset(-lx if flip else lx, ly, rot)
    return [at[0] + dx, at[1] + dy]


def _ratsnest(centres, links):
    return sum(w * (abs(centres[a][0] - centres[b][0]) + abs(centres[a][1] - centres[b][1]))
               for (a, b), w in links.items() if a in centres and b in centres)


def _pack(todo, offs, links, blocked, fixed, area, spacing, effort=1, seed=1):
    """place_connected in absolute mm -> ({ref: origin}, [refs that found no room]).

    effort > 1 repeats the packing from random starts and orders and keeps
    the result with the fewest left-over parts, then the shortest ratsnest.
    """
    import random
    if not todo:
        return {}, []
    x0, y0 = area[0], area[1]
    width, height = area[2] - x0, area[3] - y0
    if width <= 0 or height <= 0:
        return {}, list(todo)
    rel_blocked = [(b[0] - x0, b[1] - y0, b[2] - b[0], b[3] - b[1]) for b in blocked]
    rel_fixed = {r: (c[0] - x0, c[1] - y0) for r, c in fixed.items()}
    best = None
    for run in range(max(1, effort)):
        order, start = list(todo), None
        if run:
            rng = random.Random(seed * 7919 + run)
            rng.shuffle(order)
            start = (rng.uniform(0.2, 0.8) * width, rng.uniform(0.2, 0.8) * height)
        sizes = [(offs[r][2] - offs[r][0], offs[r][3] - offs[r][1]) for r in order]
        slots, overflow = place_connected(order, sizes, links, width, height, spacing,
                                          rel_blocked, rel_fixed, start=start)
        at, centres = {}, dict(fixed)
        for i, r in enumerate(order):
            if slots[i] is None:
                continue
            at[r] = [x0 + slots[i][0] - offs[r][0], y0 + slots[i][1] - offs[r][1]]
            centres[r] = (x0 + slots[i][0] + sizes[i][0] / 2.0, y0 + slots[i][1] + sizes[i][1] / 2.0)
        score = (len(overflow), _ratsnest(centres, links))
        if best is None or score < best[0]:
            best = (score, at, [order[i] for i in overflow])
    return best[1], best[2]


def _auto_args(arguments, fps):
    spacing = _num(arguments.get("spacing", PLACE_SPACING), "spacing", 0, 20)
    margin = _num(arguments.get("margin", PLACE_MARGIN), "margin", 0, 20)
    side = arguments.get("side")
    if side is not None and side not in ("front", "back", "both"):
        raise ValueError("side must be front, back or both")
    effort = arguments.get("effort", 1)
    if isinstance(effort, bool) or not isinstance(effort, int) or not 1 <= effort <= EFFORT_MAX:
        raise ValueError("effort must be a whole number 1..%d" % EFFORT_MAX)
    flags = {}
    for name in ("decoupling", "connectors"):
        flags[name] = arguments.get(name, True)
        if not isinstance(flags[name], bool):
            raise ValueError("%s must be true or false" % name)
    only = arguments.get("only")
    if only is not None:
        if not isinstance(only, list) or not only or len(only) > 500 \
                or not all(isinstance(r, str) and r for r in only):
            raise ValueError("only must be a list of part references")
        unknown = sorted(set(only) - set(fps))
        if unknown:
            raise ValueError("not on the board: %s" % ", ".join(unknown))
        only = sorted(set(only))
    seed = arguments.get("seed", 1)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be a whole number")
    return spacing, margin, side, effort, flags, only, seed


def _through(items):
    """refs with a pad on more than one copper layer (they take room on both sides)."""
    return {p["ref"] for p in items.get("pads") or [] if len(p.get("layers") or []) > 1}


def suggest_size(box, todo, offs, links, blocked, fixed, margin, spacing):
    """The smallest outline, grown from the top-left corner, that takes every part."""
    w, h = box[2] - box[0], box[3] - box[1]
    for _ in range(40):
        w, h = w * GROW_STEP, h * GROW_STEP
        area = [box[0] + margin, box[1] + margin, box[0] + w - margin, box[1] + h - margin]
        if not _pack(todo, offs, links, blocked, fixed, area, spacing)[1]:
            return [math.ceil(w * 2) / 2.0, math.ceil(h * 2) / 2.0]
    return None


KEEPOUT_KEY = "\x00keepout"       # a keep-out among the boxes that block a placement


def _no_go(items):
    """Keep-out areas a part must not be placed into -> [{box, layers}]: those that
    forbid footprints, pads, tracks or vias (a part there could not be connected).
    A keep-out for the pour alone blocks no part."""
    out = []
    for zone in pcb_model.keepouts_from(items):
        flags = zone.get("flags") or {}
        if not any(flags.get(k) for k in ("footprints", "pads", "tracks", "vias")):
            continue
        xs, ys = [p[0] for p in zone["poly"]], [p[1] for p in zone["poly"]]
        layers = list(zone.get("layers") or []) if not flags.get("footprints") \
            else list(items.get("copper") or ["F.Cu", "B.Cu"])
        out.append({"box": [min(xs), min(ys), max(xs), max(ys)], "layers": layers})
    return out


SECTION_SLACK = 0.35          # a section strip is its parts' courtyard area times (1 + this)
OTHER_SECTION = "Other"       # the last strip: parts of no section


def _section_args(arguments):
    by_sections = arguments.get("by_sections")
    if by_sections is not None and not isinstance(by_sections, bool):
        raise ValueError("by_sections must be true or false")
    order = arguments.get("section_order")
    if order is not None and (not isinstance(order, list)
                              or not all(isinstance(n, str) for n in order)):
        raise ValueError("section_order must be a list of section names")
    return by_sections, order


def _schematic_sections(path):
    """[{name, refs, x}] of the board's sibling schematic; [] without one."""
    sch = os.path.splitext(path)[0] + ".kicad_sch"
    if not os.path.isfile(sch):
        return []
    try:
        import netloom as ev
        found = ev.model_edit_model("sch", sch).sections()
    except Exception:                  # no readable schematic: no sections
        return []
    return [{"name": s["name"], "refs": list(s["members"]), "x": s["rect"][0]} for s in found]


def _section_strips(usable, groups, parts, spacing=0.0):
    """Cut `usable` along its long side into one strip per (name, refs) group. A strip
    is as long as its parts' courtyard area times (1 + SECTION_SLACK) asks of the
    whole length (but never shorter than its widest part); together they tile `usable`.
    -> [{name, refs, rect, outer}], `outer` the strip's sides lying on the usable edge."""
    wide = usable[2] - usable[0] >= usable[3] - usable[1]
    lo, hi = (usable[0], usable[2]) if wide else (usable[1], usable[3])
    weights = [sum((parts[r]["box"][2] - parts[r]["box"][0]) * (parts[r]["box"][3] - parts[r]["box"][1])
                   for r in refs) * (1.0 + SECTION_SLACK) for _n, refs in groups]
    # the widest part along the long side is the least a strip can be; a strip that the
    # area share leaves shorter gets that length and the others share what remains
    along = (0, 2) if wide else (1, 3)
    floors = [max(parts[r]["box"][along[1]] - parts[r]["box"][along[0]] for r in refs) + spacing
              for _n, refs in groups]
    lengths, free = [None] * len(groups), set(range(len(groups)))
    while free:
        room = (hi - lo) - sum(l for l in lengths if l is not None)
        total = sum(weights[i] for i in free)
        short = [i for i in free if room * weights[i] / total < floors[i]]
        if not short:
            for i in free:
                lengths[i] = room * weights[i] / total
            break
        for i in short:
            lengths[i] = floors[i]
            free.discard(i)
    cut, strips = lo, []
    for i, ((name, refs), w) in enumerate(zip(groups, weights)):
        last = i == len(groups) - 1
        end = hi if last else cut + lengths[i]
        if wide:
            rect, outer = [cut, usable[1], end, usable[3]], {"top", "bottom"}
            outer |= ({"left"} if i == 0 else set()) | ({"right"} if last else set())
        else:
            rect, outer = [usable[0], cut, usable[2], end], {"left", "right"}
            outer |= ({"top"} if i == 0 else set()) | ({"bottom"} if last else set())
        strips.append({"name": name, "refs": refs, "rect": rect, "outer": outer})
        cut = end
    return strips


def autoplace(project_dir, file, arguments, _courtyards=True):
    """Move parts into the outline, each next to what it connects to.

    Without `only` these are the parts lying outside the outline. Connectors
    go onto the nearest edge and decoupling capacitors to their IC's power
    pin (both can be switched off); `side` picks the board side, `effort` the
    number of packing attempts.
    """
    path = os.path.join(project_dir, file)
    with view_commands._LOCK:
        model = _model(path, project_dir)
        items = model.items()
        fps = {f["reference"]: f for f in model.footprints()}
        spacing, margin, side, effort, flags, only, seed = _auto_args(arguments, fps)
        by_sections, section_order = _section_args(arguments)
        box = _outline_box(items)
        if not box:
            return {"ok": False, "error": "the board has no outline: draw one "
                                          "with design.board-outline first"}
        sections = _schematic_sections(path)
        links = _links(items)
        strip_order = section_order_mod.order_sections(
            sections, links, {r: f.get("value") or "" for r, f in fps.items()}, section_order)
        if by_sections is None:
            by_sections = bool(sections)
        by_sections = by_sections and bool(sections)
        parts = _part_boxes(model, items, _courtyards)
        if only is not None:
            locked = [r for r in only if fps[r]["locked"]]
            if locked:
                return locked_refusal(locked)
            todo, skipped = only, []
        else:
            outside = sorted(ref for ref, p in parts.items() if not _inside(p["at"], box))
            skipped = [r for r in outside if fps[r]["locked"]]
            todo = [r for r in outside if not fps[r]["locked"]]
        if not todo:
            out = {"ok": True, "kind": "pcb", "file": file, "applied": False, "placed": [],
                   "note": "every part is already inside the outline"}
            if skipped:
                out.update(skipped_locked=skipped,
                           note="only locked parts lie outside the outline; unlock them to place them")
            return out
        nodes = _fp_nodes(model)
        through = _through(items)
        pairs = {c: v for c, v in decoupling_pairs(items, nodes, sheet_spots(path)).items()
                 if c in todo} if flags["decoupling"] else {}
        pads_of = {}
        for pad in items.get("pads") or []:
            pads_of.setdefault(pad["ref"], {})[pad["pad"]] = pad

        clearance = _edge_clearance(project_dir, path)
        no_go = _no_go(items)
        plan, left = {}, list(todo)          # ref -> (at, rot, layer)
        report = {"connectors": [], "decoupled": []}
        # where this pass places: the whole outline, or one section strip of it
        zone = {"area": _inset(box, margin), "box": box, "edges": ("left", "right", "top", "bottom"),
                "bounds": _inset(box, min(margin, 0.5))}

        def strips_for():
            owner = {}
            for name in strip_order:
                for r in next(s["refs"] for s in sections if s["name"] == name):
                    owner.setdefault(r, name)
            groups = {n: [r for r in todo if owner.get(r) == n] for n in strip_order}
            groups[OTHER_SECTION] = [r for r in todo if r not in owner]
            named = [(n, refs) for n, refs in groups.items() if refs]
            return _section_strips(_inset(box, margin), named, parts, spacing)

        def layer_of(ref, target):
            return target or fps[ref]["layer"]

        def boxes_for(target, ignore=()):
            """Body boxes that block a part going to `target` (None: every part blocks)."""
            out = {}
            for ref, part in parts.items():
                if ref in ignore or (ref in todo and ref not in plan):
                    continue
                if ref in plan:
                    at, rot, layer = plan[ref]
                    body = _shifted(_body_offsets(part, rot, layer != fps[ref]["layer"]), at)
                else:
                    layer, body = fps[ref]["layer"], part["box"]
                if target is None or layer == target or ref in through:
                    out[ref] = body
            for n, zone in enumerate(no_go):      # nothing is placed into a keep-out
                if target is None or pcb_model.layer_match(target, zone["layers"]):
                    out["%s%d" % (KEEPOUT_KEY, n)] = zone["box"]
            return out

        def run(target):
            flips = {r: layer_of(r, target) != fps[r]["layer"] for r in left}
            offs = {r: _body_offsets(parts[r], parts[r]["rot"], flips[r]) for r in left}
            # 1. connectors: onto the nearest edge that has room, connector side out
            if flags["connectors"]:
                for ref in [r for r in left if _is_connector(r, nodes[r])]:
                    part = parts[ref]
                    cx, cy = (part["box"][0] + part["box"][2]) / 2.0, (part["box"][1] + part["box"][3]) / 2.0
                    cbox = zone["box"]
                    dist = {"left": abs(cx - cbox[0]), "right": abs(cx - cbox[2]),
                            "top": abs(cy - cbox[1]), "bottom": abs(cy - cbox[3])}
                    for edge in sorted((e for e in dist if e in zone["edges"]),
                                       key=lambda e: (dist[e], e)):
                        got, miss = _edge_plan([ref], parts, flips, items.get("pads") or [], cbox,
                                               edge, list(boxes_for(target).values()), clearance)
                        if not miss:
                            _r, at, rot = got[0]
                            plan[ref] = (at, rot, layer_of(ref, target))
                            report["connectors"].append({"ref": ref, "edge": edge})
                            left.remove(ref)
                            break
            # 2. everything but the decoupling capacitors, by connectivity
            area = zone["area"]
            main = [r for r in left if r not in pairs]
            blocked = boxes_for(target)
            fixed = {r: ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0) for r, b in blocked.items()
                     if not r.startswith(KEEPOUT_KEY)}
            at, _over = _pack(main, offs, links, list(blocked.values()), fixed, area, spacing,
                              effort, seed)
            for ref, origin in at.items():
                plan[ref] = (origin, parts[ref]["rot"], layer_of(ref, target))
                left.remove(ref)
            # 3. decoupling capacitors: the free spot nearest to their IC's power pin
            for cap in [r for r in left if r in pairs]:
                spot = _decouple_spot(cap, pairs[cap], target)
                if spot:
                    plan[cap] = spot[:3]
                    report["decoupled"].append({"cap": cap, "ic": pairs[cap][0],
                                                "pin": pairs[cap][1], "gap_mm": round(spot[3], 3)})
                    left.remove(cap)
            # caps that found no spot at their pin are packed like any other part
            rest = [r for r in left if r in pairs]
            if rest:
                blocked = boxes_for(target)
                fixed = {r: ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0) for r, b in blocked.items()
                     if not r.startswith(KEEPOUT_KEY)}
                at, _over = _pack(rest, offs, links, list(blocked.values()), fixed, area, spacing)
                for ref, origin in at.items():
                    plan[ref] = (origin, parts[ref]["rot"], layer_of(ref, target))
                    left.remove(ref)

        def _decouple_spot(cap, pair, target):
            ic, ic_pad, cap_pad = pair
            pin = pads_of.get(ic, {}).get(ic_pad)
            mine = pads_of.get(cap, {}).get(cap_pad)
            if not pin or not mine or (ic in todo and ic not in plan):
                return None
            pin_at, pin_box = pin["at"], pin["bbox"]
            if ic in plan:
                at, rot, layer = plan[ic]
                moved = _moved_point(pin["at"], parts[ic], at, rot, layer != fps[ic]["layer"])
                pin_box = [pin_box[0] + moved[0] - pin_at[0], pin_box[1] + moved[1] - pin_at[1],
                           pin_box[2] + moved[0] - pin_at[0], pin_box[3] + moved[1] - pin_at[1]]
                pin_at = moved
            part = parts[cap]
            layer = layer_of(cap, target)
            flip = layer != fps[cap]["layer"]
            rects = list(boxes_for(target).values())
            limit = zone["bounds"]
            half = [(mine["bbox"][2] - mine["bbox"][0]) / 2.0, (mine["bbox"][3] - mine["bbox"][1]) / 2.0]
            best = None
            steps = int(DECOUPLE_REACH / 0.25)
            for k in range(4):
                rot = (part["rot"] + 90.0 * k) % 360.0
                off = _body_offsets(part, rot, flip)
                pad_rel = _moved_point(mine["at"], part, [0.0, 0.0], rot, flip)
                h = half if k % 2 == 0 else half[::-1]
                for ix in range(-steps, steps + 1):
                    for iy in range(-steps, steps + 1):
                        at = [pin_at[0] + ix * 0.25 - pad_rel[0], pin_at[1] + iy * 0.25 - pad_rel[1]]
                        body = _shifted(off, at)
                        if body[0] < limit[0] or body[1] < limit[1] \
                                or body[2] > limit[2] or body[3] > limit[3]:
                            continue
                        px, py = at[0] + pad_rel[0], at[1] + pad_rel[1]
                        gap = _box_gap([px - h[0], py - h[1], px + h[0], py + h[1]], pin_box)
                        if best is not None and gap >= best[3] - 1e-9:
                            continue
                        if _hits(body, rects, DECOUPLE_GAP):
                            continue
                        best = ([round(at[0], 4), round(at[1], 4)], rot, layer, gap)
            return best

        def run_sides():
            if side == "both":
                run("F.Cu")
                if left:
                    run("B.Cu")
            else:
                run(AUTO_SIDES.get(side))

        strips, failed = [], []
        if by_sections:
            strips = strips_for()
            half = spacing / 2.0
            for strip in strips:
                r = strip["rect"]
                outer = strip["outer"]
                zone["box"] = r
                zone["edges"] = tuple(outer)
                zone["area"] = [r[0] + (0 if "left" in outer else half), r[1] + (0 if "top" in outer else half),
                                r[2] - (0 if "right" in outer else half), r[3] - (0 if "bottom" in outer else half)]
                zone["bounds"] = zone["area"]
                left[:] = strip["refs"]
                run_sides()
                if left:
                    failed.append(strip["name"])
                left[:] = []
            if failed:                   # a section does not fit its strip: place the whole board
                plan.clear()
                report["connectors"], report["decoupled"] = [], []
                zone.update(area=_inset(box, margin), box=box, bounds=_inset(box, min(margin, 0.5)),
                            edges=("left", "right", "top", "bottom"))
                left[:] = list(todo)
                run_sides()
        else:
            run_sides()

        ops, placed = [], []
        for ref in todo:
            if ref not in plan:
                continue
            at, rot, layer = plan[ref]
            at = [round(at[0], 4), round(at[1], 4)]
            ops.append({"kind": "set-footprint", "uuid": parts[ref]["uuid"], "at": at,
                        "rot": rot, "layer": layer})
            placed.append({"ref": ref, "at": at, "rot": rot, "layer": layer})
        suggested = None
        if left:
            offs = {r: _body_offsets(parts[r], parts[r]["rot"], False) for r in todo}
            others = {r: p["box"] for r, p in parts.items() if r not in todo}
            fixed = {r: ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0) for r, b in others.items()}
            suggested = suggest_size(box, todo, offs, links, list(others.values()), fixed,
                                     margin, spacing)
        tight = bool(left) and _courtyards
        seq = model.edit("autoplace", ops) if ops and not tight else None
    if tight:        # too small with courtyards kept apart: pack by the pads, as before
        return autoplace(project_dir, file, arguments, _courtyards=False)
    result = {"ok": True, "kind": "pcb", "file": file, "applied": bool(ops),
              "placed": placed, "outline": box, "seq": seq,
              "note": "applied immediately; undo with the editor's undo"}
    for key, rows in report.items():
        if rows:
            result[key] = rows
    off_edge = [r for r in todo if flags["connectors"] and _is_connector(r, nodes[r])
                and r not in {c["ref"] for c in report["connectors"]}]
    if off_edge:
        result["connectors_not_on_edge"] = off_edge
        result["note"] += ("; %s could not be placed on an edge (no room inside the outline "
                           "with %g mm clearance) and was packed like any other part"
                           % (", ".join(off_edge), clearance))
    far = [d["cap"] for d in report["decoupled"] if d["gap_mm"] > DECOUPLE_MAX]
    if far:
        result["decoupling_far"] = far
    if skipped:
        result["skipped_locked"] = skipped
    if by_sections:
        result["sections"] = [{"name": s["name"], "rect": [round(v, 4) for v in s["rect"]],
                               "refs": [r for r in s["refs"] if r in {p["ref"] for p in placed}]}
                              for s in strips]
        if failed:
            result["sections_failed"] = failed
            result["note"] += "; section(s) %s did not fit their strip: placed over the whole board" \
                % ", ".join(failed)
    if left:
        result["not_placed"] = sorted(left)
        result["note"] = (result["note"] + "; " if off_edge else "") + (
            "%d part(s) did not fit inside the outline - it is the "
            "user's to enlarge" % len(left))
        if suggested:
            result["suggested_size"] = suggested
            result["note"] += " (%g x %g mm would take them all)" % tuple(suggested)
    return result


def grow_board(project_dir, file, arguments):
    """Enlarge a rectangular outline to width x height, its top-left corner fixed."""
    import netloomcore.sexpr as ks
    path = os.path.join(project_dir, file)
    width = _num(arguments.get("width"), "width", SIZE_MIN, SIZE_MAX)
    height = _num(arguments.get("height"), "height", SIZE_MIN, SIZE_MAX)
    with view_commands._LOCK:
        model = _model(path, project_dir)
        edges = [n for n in model.tree[1:] if isinstance(n, list) and getattr(n, "head", "")
                 in ("gr_rect", "gr_line", "gr_arc", "gr_circle", "gr_poly")
                 and ks.value(n, "layer") == EDGE]
        if not edges:
            return {"ok": False, "error": "the board has no outline: draw one first"}
        if len(edges) != 1 or edges[0].head != "gr_rect":
            return {"ok": False, "error": "only a plain rectangular outline can be grown; "
                                          "redraw an outline of another shape"}
        a = [float(v) for v in ks.values(edges[0], "start")]
        b = [float(v) for v in ks.values(edges[0], "end")]
        x0, y0 = min(a[0], b[0]), min(a[1], b[1])
        have = [abs(b[0] - a[0]), abs(b[1] - a[1])]
        if width < have[0] - 1e-6 or height < have[1] - 1e-6:
            return {"ok": False, "error": "the board is %g x %g mm: growing never makes "
                                          "a side smaller" % (round(have[0], 3), round(have[1], 3))}
        if width < have[0] + 1e-6 and height < have[1] + 1e-6:
            return {"ok": False, "error": "the board already is %g x %g mm"
                    % (round(have[0], 3), round(have[1], 3))}
        text = model._graphic_sexpr("rect", [[x0, y0], [round(x0 + width, 4), round(y0 + height, 4)]],
                                    EDGE, OUTLINE_WIDTH)
        node = ks.parse(text)
        old_uuid = ks.value(edges[0], "uuid")
        ks.child(node, "uuid")[1] = ks.atom(old_uuid, quoted=True)
        seq = model.edit("grow-board", [{"kind": "replace", "uuid": old_uuid,
                                         "sexpr": ks.dumps(node)}])
    box = [x0, y0, round(x0 + width, 4), round(y0 + height, 4)]
    return {"ok": True, "kind": "pcb", "file": file, "applied": True, "outline": box,
            "size": [width, height], "was": [round(v, 4) for v in have], "seq": seq,
            "note": "outline enlarged as one step; undo with the editor's undo"}


# ---- group placement ---------------------------------------------------------- #

GROUP_MODES = ("region", "edge", "row", "ring", "cluster")
GROUP_ZONES = ("left", "right", "top", "bottom")
GROUP_SIDES = ("F.Cu", "B.Cu")
GROUP_REFS_MAX = 64
GROUP_GAP = 0.5            # mm kept between a staged part and any other part
SCAN_STEP = 0.5            # mm between the positions a row or ring is tried at
OUTWARD = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}


def locked_refusal(refs):
    """The one answer to an edit that targets locked footprints: nothing was
    changed (unlocked targets of the same request included), no ghost staged."""
    refs = sorted(refs)
    return {"ok": False, "error": "locked", "code": "locked", "refs": refs,
            "reason": "locked footprint(s): %s. Nothing was changed (unlocked "
                      "parts of this request included) and nothing was staged; "
                      "the user has to unlock them first." % ", ".join(refs)}


class _Refused(Exception):
    """A place-group call that cannot be staged: a code, a text, the refs at fault."""

    def __init__(self, code, text, refs=None):
        Exception.__init__(self, text)
        self.code, self.text, self.refs = code, text, refs


def _number(value, name, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or value != value or abs(value) > 1e6 or (positive and value <= 0):
        raise _Refused("bad-" + name, "%s must be a %snumber" % (name, "positive " if positive else ""))
    return float(value)


def _group_args(arguments):
    """Validate the tool arguments -> (refs, mode, region, edge, side, pitch, angle)."""
    mode = arguments.get("mode")
    if mode not in GROUP_MODES:
        raise _Refused("bad-mode", "mode must be one of %s" % ", ".join(GROUP_MODES))
    refs = arguments.get("refs")
    if not isinstance(refs, list) or not refs or len(refs) > GROUP_REFS_MAX \
            or not all(isinstance(r, str) and r for r in refs) or len(set(refs)) != len(refs):
        raise _Refused("bad-refs", "refs must be a list of 1..%d distinct references"
                       % GROUP_REFS_MAX)
    region = arguments.get("region")
    if region is not None and region not in GROUP_ZONES:
        if not isinstance(region, list) or len(region) != 4:
            raise _Refused("bad-region", "region must be [x0, y0, x1, y1] in mm or one of %s"
                           % ", ".join(GROUP_ZONES))
        region = [_number(v, "region") for v in region]
        if region[0] >= region[2] or region[1] >= region[3]:
            raise _Refused("bad-region", "region needs x0 < x1 and y0 < y1")
    if mode == "region" and region is None:
        raise _Refused("bad-region", "mode region needs a region")
    side = arguments.get("side")
    if side is not None and side not in GROUP_SIDES:
        raise _Refused("bad-side", "side must be F.Cu or B.Cu")
    edge = arguments.get("edge")
    if edge is not None and edge not in GROUP_ZONES:
        raise _Refused("bad-edge", "edge must be one of %s" % ", ".join(GROUP_ZONES))
    if mode == "edge" and edge is None:
        raise _Refused("bad-edge", "mode edge needs an edge: one of %s" % ", ".join(GROUP_ZONES))
    pitch = arguments.get("pitch")
    if pitch is not None:
        pitch = _number(pitch, "pitch", positive=True)
    angle = arguments.get("angle")
    if angle is not None:
        angle = _number(angle, "angle")
    return refs, mode, region, edge, side, pitch, angle


def _zone_rect(zone, box):
    """The outer third of the outline's bounding box on one side."""
    third_w, third_h = (box[2] - box[0]) / 3.0, (box[3] - box[1]) / 3.0
    return {"left": [box[0], box[1], box[0] + third_w, box[3]],
            "right": [box[2] - third_w, box[1], box[2], box[3]],
            "top": [box[0], box[1], box[2], box[1] + third_h],
            "bottom": [box[0], box[3] - third_h, box[2], box[3]]}[zone]


def _body_offsets(part, rot, flip):
    """Body box of a part turned to rot (and mirrored for the other side), relative to its origin."""
    import pcb_model
    if not flip and rot == part["rot"]:
        return [part["box"][0] - part["at"][0], part["box"][1] - part["at"][1],
                part["box"][2] - part["at"][0], part["box"][3] - part["at"][1]]
    corners = []
    for x in (part["box"][0], part["box"][2]):
        for y in (part["box"][1], part["box"][3]):
            lx, ly = pcb_model._rot_offset(x - part["at"][0], y - part["at"][1], -part["rot"])
            corners.append(pcb_model._rot_offset(-lx if flip else lx, ly, rot))
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return [min(xs), min(ys), max(xs), max(ys)]


def _hits(box, rects, gap):
    return any(box[0] < r[2] + gap and r[0] < box[2] + gap
               and box[1] < r[3] + gap and r[1] < box[3] + gap for r in rects)


def _shifted(offs, at):
    return [offs[0] + at[0], offs[1] + at[1], offs[2] + at[0], offs[3] + at[1]]


def _scan(lo, hi, descending=False):
    """lo..hi in SCAN_STEP steps, both ends included."""
    vals, v = [], lo
    while v < hi - 1e-9:
        vals.append(v)
        v += SCAN_STEP
    vals.append(hi)
    return vals[::-1] if descending else vals


def _overlay_pending(project_dir, file, parts, fps):
    """Parts that a pending group ghost will move count at their staged place."""
    import netloom as ev
    by_uuid = {f["uuid"]: r for r, f in fps.items()}
    for entry in ev.read_ghosts(project_dir):
        if entry.get("op") != "place-footprints" or entry.get("file") != file:
            continue
        for move in entry["args"]["moves"]:
            ref = by_uuid.get(move["id"])
            if ref:
                part = parts[ref]
                part["box"] = _shifted(_body_offsets(part, move["rot"],
                                                     move["layer"] != fps[ref]["layer"]),
                                       move["at"])


MATING_LIBS = ("connector", "usb", "jack", "socket",    # a plug goes in on one side
               "type-c", "type_c", "typec", "hdmi", "rj45", "rj11", "receptacle",
               "microsd", "tf-card", "sim-card", "dc-0", "dc0")
SIDE_ENTRY = ("horizontal", "angled", "right_angle", "rightangle", "right-angle", "_ra_", "-ra-")
MATING_SHIFT = 0.12                                    # of the body size, to count as one-sided


def _mating_side(part, pads):
    """Board offset from the part's pads to the side a plug goes in, or None.

    A receptacle (USB, barrel jack, card socket) has its solder pads at the back
    and its body reaching forward to the opening: the opening lies where the
    body centre is, seen from the middle of the pads. A footprint that is its
    own board edge (card edge fingers) or is symmetric has no such side."""
    lib = (part.get("lib") or "").lower()
    if not any(name in lib for name in MATING_LIBS) or \
            any(name in lib for name in ("pcbedge", "cardedge", "card_edge", "card-edge", "edge_connector")):
        return None
    if "vertical" in lib:              # the plug comes from above: no side to turn outward
        return None
    if not any(name in lib for name in MATING_LIBS[1:]) \
            and not any(name in lib for name in SIDE_ENTRY):
        return None                    # a plain connector (header with a latch or shroud)
    ext = part.get("court")          # the extent will not do: texts pull it off centre
    if not ext:
        return None
    # the contacts, not the shell and its mounting pads (SH, MP, S1 ...)
    pads = [p for p in pads if re.fullmatch(r"[AB]?\d+", str(p.get("pad") or ""))] or pads
    px = sum(p["at"][0] for p in pads) / len(pads)
    py = sum(p["at"][1] for p in pads) / len(pads)
    dx, dy = (ext[0] + ext[2]) / 2.0 - px, (ext[1] + ext[3]) / 2.0 - py
    size = max(ext[2] - ext[0], ext[3] - ext[1])
    if max(abs(dx), abs(dy)) < MATING_SHIFT * size:
        return None
    return (dx, 0.0) if abs(dx) >= abs(dy) else (0.0, dy)


def _outward_rotation(ref, part, flip, edge, pads, group):
    """Rotation that turns the part's connector side across the chosen edge.

    For a receptacle that is the side a plug goes in (_mating_side). Otherwise
    the connector side is where the pad lies with the most connections to
    parts outside the group (the farthest one on a tie, or when no pad has any).
    """
    import pcb_model
    nets = {}
    for pad in pads:
        if pad.get("net") and not pad["net"].startswith("unconnected-"):
            nets.setdefault(pad["net"], set()).add(pad["ref"])
    cx, cy = (part["box"][0] + part["box"][2]) / 2.0, (part["box"][1] + part["box"][3]) / 2.0

    def rank(pad):
        out = len(nets.get(pad.get("net"), set()) - set(group))
        return out, (pad["at"][0] - cx) ** 2 + (pad["at"][1] - cy) ** 2
    mine = [pad for pad in pads if pad["ref"] == ref]
    if not mine:
        return part["rot"]
    mating = _mating_side(part, mine)
    if mating:
        lx, ly = pcb_model._rot_offset(mating[0], mating[1], -part["rot"])
    else:
        pad = max(mine, key=rank)
        lx, ly = pcb_model._rot_offset(pad["at"][0] - cx, pad["at"][1] - cy, -part["rot"])
    if lx * lx + ly * ly < 1e-9:
        return part["rot"]
    if flip:
        lx = -lx
    want = OUTWARD[edge]

    def score(rot):
        dx, dy = pcb_model._rot_offset(lx, ly, rot)
        return dx * want[0] + dy * want[1]
    cands = [(part["rot"] + k * 90.0) % 360.0 for k in range(4)]
    return max(cands, key=score)             # the first (least turn) wins a tie


def _stage_group(project_dir, file, moves):
    """One validated place-footprints request -> one pending ghost."""
    import netloom as ev
    request = ev.model_edit_request({"kind": "pcb", "file": file, "op": "place-footprints",
                                     "args": {"moves": moves}})
    destructive, reason = ev.classify_request(request)
    ghost = ev.model_edit_preview(project_dir, request)          # nothing persisted
    return ev.ghost_add(project_dir, request, ghost, destructive=destructive, reason=reason)


def place_group(project_dir, file, arguments):
    """Compute where a group of parts goes and park all of it as ONE ghost."""
    try:
        return _place_group(project_dir, file, arguments)
    except _Refused as exc:
        if exc.code == "locked":
            return locked_refusal(exc.refs)
        out = {"ok": False, "error": exc.text, "code": exc.code}
        if exc.refs:
            out["refs"] = exc.refs
        return out


def _clip(rect, box):
    """rect cut down to box (None without a box); None when nothing is left."""
    out = rect if box is None else [max(rect[0], box[0]), max(rect[1], box[1]),
                                    min(rect[2], box[2]), min(rect[3], box[3])]
    return out if out[0] < out[2] and out[1] < out[3] else None


def _inset(box, margin):
    return [box[0] + margin, box[1] + margin, box[2] - margin, box[3] - margin]


def _row_area(region, edge, outline):
    """Where a row or ring may go: the region, the edge's outer third, or the outline."""
    if region is None and outline is None:
        raise _Refused("no-outline", "the board has no outline: draw one with "
                                     "design.board-outline first, or give a region rect")
    if region is not None:
        return _clip(region, outline)
    return _clip(_inset(_zone_rect(edge, outline) if edge else outline, PLACE_MARGIN), outline)


def _find_row(offs, pitch, vertical, area, descending, rects):
    """Origins of a straight row at an equal pitch in the first free spot, or None."""
    a, c = (1, 0) if vertical else (0, 1)
    lo_s = max(area[a] - o[a] - i * pitch for i, o in enumerate(offs))
    hi_s = min(area[a + 2] - o[a + 2] - i * pitch for i, o in enumerate(offs))
    lo_c = max(area[c] - o[c] for o in offs)
    hi_c = min(area[c + 2] - o[c + 2] for o in offs)
    if lo_s > hi_s + 1e-9 or lo_c > hi_c + 1e-9:
        return None
    for cc in _scan(lo_c, max(lo_c, hi_c), descending):
        for s in _scan(lo_s, max(lo_s, hi_s)):
            at = [(cc, s + i * pitch) if vertical else (s + i * pitch, cc)
                  for i in range(len(offs))]
            if not any(_hits(_shifted(o, p), rects, GROUP_GAP) for o, p in zip(offs, at)):
                return at
    return None


def _find_ring(offs, pitch, area, rects):
    """Origins of parts evenly spaced on a circle, the circle centred as near the area's middle as it fits."""
    n = len(offs)
    radius = 0.0 if n == 1 else pitch / (2.0 * math.sin(math.pi / n))
    turns = [math.radians(-90.0 + 360.0 * i / n) for i in range(n)]
    rel = [(radius * math.cos(t), radius * math.sin(t)) for t in turns]
    lo = [max(area[k] - r[k] - o[k] for r, o in zip(rel, offs)) for k in (0, 1)]
    hi = [min(area[k + 2] - r[k] - o[k + 2] for r, o in zip(rel, offs)) for k in (0, 1)]
    if lo[0] > hi[0] + 1e-9 or lo[1] > hi[1] + 1e-9:
        return None
    mid = ((area[0] + area[2]) / 2.0, (area[1] + area[3]) / 2.0)
    ideal = [min(max(mid[k], lo[k]), hi[k]) for k in (0, 1)]
    step = max(SCAN_STEP, max(hi[0] - lo[0], hi[1] - lo[1]) / 100.0)
    cands = sorted(((x, y) for x in _scan(lo[0], hi[0]) for y in _scan(lo[1], hi[1])),
                   key=lambda c: (c[0] - ideal[0]) ** 2 + (c[1] - ideal[1]) ** 2)
    for cx, cy in [tuple(ideal)] + cands[::max(1, round(step / SCAN_STEP))]:
        at = [(cx + r[0], cy + r[1]) for r in rel]
        if not any(_hits(_shifted(o, p), rects, GROUP_GAP) for o, p in zip(offs, at)):
            return at
    return None


# Footprints made to overhang the outline or sit flush with it (a USB receptacle,
# a card-edge finger board) keep the old rule: their pad box (plus BODY_PAD)
# touches the edge and no clearance is kept. Matched on the library name;
# "pcbedge" is KiCad's own card-edge library, Connector_PCBEdge.
EDGE_FLUSH_FAMILIES = ("usb", "pcbedge", "cardedge", "card_edge", "card-edge", "edge_connector")


def _flush_with_edge(part):
    lib = (part.get("lib") or "").lower()
    return any(name in lib for name in EDGE_FLUSH_FAMILIES)


def _edge_clearance(project_dir, path):
    """Copper-to-edge clearance of the board: the project rule when set, else the default margin."""
    import board_setup
    try:
        pro = board_setup._load_pro(board_setup.pro_path(path))
        rules = pro["board"]["design_settings"]["rules"]
        value = rules["min_copper_edge_clearance"]
        if not isinstance(value, bool) and isinstance(value, (int, float)) and value >= 0:
            return float(value)
    except (KeyError, TypeError, ValueError, OSError):
        pass
    return pcb_autoplace.DEFAULT_MARGIN_MM


def _edge_plan(todo, parts, flips, pads, outline, edge, others, clearance=0.0):
    """(ref, at, rot) with each part on the edge, connector side out.

    A part's whole extent (pads, courtyard, silkscreen) lies at least
    `clearance` inside the outline and touches that distance on the chosen
    edge. Flush footprints (EDGE_FLUSH_FAMILIES) keep their pad box on the edge.
    """
    rects, plan, miss = list(others), [], []
    along = 1 if edge in ("left", "right") else 0
    for ref in todo:
        part = parts[ref]
        rot = _outward_rotation(ref, part, flips[ref], edge, pads, todo)
        body = _body_offsets(part, rot, flips[ref])
        if _flush_with_edge(part):
            off, area = body, outline
        else:
            off = _body_offsets(dict(part, box=part["extent"]), rot, flips[ref])
            area = _inset(outline, clearance)
        fixed = {"left": area[0] - off[0], "right": area[2] - off[2],
                 "top": area[1] - off[1], "bottom": area[3] - off[3]}[edge]
        lo = area[along] - off[along]
        hi = area[along + 2] - off[along + 2]
        across = 1 - along
        fits = (lo <= hi + 1e-9 and off[across + 2] - off[across]
                <= area[across + 2] - area[across] + 1e-9)     # the extent fits both ways
        for t in _scan(lo, hi) if fits else []:
            at = (fixed, t) if along else (t, fixed)
            box = _shifted(body, at)
            if not _hits(box, rects, GROUP_GAP):
                rects.append(box)
                plan.append((ref, list(at), rot))
                break
        else:
            miss.append(ref)
    return plan, miss


def _line_plan(todo, parts, flips, mode, region, edge, pitch, angle, outline, others):
    """(ref, at, rot) for a row or a ring."""
    rot = angle or 0.0
    offs = [_body_offsets(parts[r], rot, flips[r]) for r in todo]
    if pitch is None:
        pitch = max(max(o[2] - o[0], o[3] - o[1]) for o in offs) + PLACE_SPACING
    area = _row_area(region, edge, outline)
    at = None
    if area:
        if mode == "ring":
            at = _find_ring(offs, pitch, area, others)
        else:
            vertical = edge in ("left", "right")
            at = _find_row(offs, pitch, vertical, area, edge in ("bottom", "right"), others)
    if at is None:
        raise _Refused("no-room", "no room for %s as a %s inside the %s" % (
            ", ".join(todo), mode, "region" if region else "outline"), list(todo))
    return [(r, [p[0], p[1]], rot) for r, p in zip(todo, at)]


def _place_group(project_dir, file, arguments):
    refs, mode, region, edge, side, pitch, angle = _group_args(arguments)
    path = os.path.join(project_dir, file)
    with view_commands._LOCK:
        model = _model(path, project_dir)
        items = model.items()
        fps = {f["reference"]: f for f in model.footprints()}
        unknown = [r for r in refs if r not in fps]
        if unknown:
            raise _Refused("unknown-ref", "not on the board: %s" % ", ".join(unknown), unknown)
        locked = sorted(r for r in refs if fps[r]["locked"])
        if locked:
            raise _Refused("locked", "locked footprint(s), unlock them first: %s"
                           % ", ".join(locked), locked)
        outline = _outline_box(items)
        parts = _part_boxes(model, items)
        _overlay_pending(project_dir, file, parts, fps)
        if region in GROUP_ZONES or mode == "edge":
            if not outline:
                raise _Refused("no-outline", "the board has no outline: %s needs one "
                                             "(design.board-outline)"
                               % ("edge mode" if mode == "edge" else "a named zone"))
            if region in GROUP_ZONES:
                region = _zone_rect(region, outline)
        if mode == "cluster" and not outline:
            raise _Refused("no-outline", "the board has no outline: draw one "
                                         "with design.board-outline first")
    todo = refs if mode in ("edge", "row", "ring") else sorted(refs)
    flips = {r: side is not None and side != fps[r]["layer"] for r in todo}
    others = {r: p for r, p in parts.items() if r not in todo}
    if mode == "edge":
        plan, miss = _edge_plan(todo, parts, flips, items.get("pads") or [], outline, edge,
                                [p["box"] for p in others.values()],
                                _edge_clearance(project_dir, path))
        if miss:
            raise _Refused("no-room", "no room along the %s edge for %s"
                           % (edge, ", ".join(miss)), miss)
    elif mode in ("row", "ring"):
        plan = _line_plan(todo, parts, flips, mode, region, edge, pitch, angle, outline,
                          [p["box"] for p in others.values()])
    else:
        plan = _pack_plan(todo, parts, flips, items, others, mode, region, outline)
    moves, placed = [], []
    for ref, at, rot in plan:
        at = [round(at[0], 4), round(at[1], 4)]
        layer = side or fps[ref]["layer"]
        moves.append({"id": fps[ref]["uuid"], "at": at, "rot": rot, "layer": layer})
        placed.append({"ref": ref, "at": at, "rot": rot, "layer": layer})
    entry = _stage_group(project_dir, file, moves)
    return {"ok": True, "kind": "pcb", "file": file, "applied": False,
            "pending": entry["id"], "class": entry["class"], "reason": entry["reason"],
            "placed": placed,
            "note": "staged as ONE pending ghost: agent.ghosts apply moves all %d part(s) "
                    "in one undoable step, dismiss leaves the board as it is" % len(placed)}


def _pack_plan(todo, parts, flips, items, others, mode, region, outline):
    """(ref, at, rot) from place_connected, the free-space search design.autoplace uses."""
    area = _inset(outline, PLACE_MARGIN) if mode == "cluster" else region
    offs = {r: _body_offsets(parts[r], parts[r]["rot"], flips[r]) for r in todo}
    sizes = [(offs[r][2] - offs[r][0], offs[r][3] - offs[r][1]) for r in todo]
    x0, y0 = area[0], area[1]
    blocked = [(p["box"][0] - x0, p["box"][1] - y0,
                p["box"][2] - p["box"][0], p["box"][3] - p["box"][1]) for p in others.values()]
    fixed = {r: ((p["box"][0] + p["box"][2]) / 2.0 - x0, (p["box"][1] + p["box"][3]) / 2.0 - y0)
             for r, p in others.items()}
    slots, overflow = place_connected(todo, sizes, _links(items), area[2] - x0, area[3] - y0,
                                      PLACE_SPACING, blocked, fixed)
    if overflow:
        miss = [todo[i] for i in overflow]
        raise _Refused("no-room", "no room for %s in the %s" % (
            ", ".join(miss), "region" if mode == "region" else "outline"), miss)
    # the slot is the body's corner; the part's origin sits off the body
    return [(r, [x0 + slots[i][0] - offs[r][0], y0 + slots[i][1] - offs[r][1]], parts[r]["rot"])
            for i, r in enumerate(todo)]
# ---- mounting holes ------------------------------------------------------------ #

def holes(project_dir, file, arguments):
    """Four mounting holes in the corners of the outline, or with `at` one hole
    there (one undo step)."""
    path = os.path.join(project_dir, file)
    mounting_holes.check_size(arguments.get("size"))
    with view_commands._LOCK:
        model = _model(path, project_dir)
        try:
            if arguments.get("at") is None:
                out = mounting_holes.place(model, project_dir, arguments["size"])
            else:
                out = mounting_holes.place_one(model, project_dir, arguments["size"], arguments["at"])
        except mounting_holes.MountingHoleError as exc:
            return {"ok": False, "error": str(exc)}
    return {"ok": True, "kind": "pcb", "file": file, "applied": True, "size": out["size"],
            "lib_id": out["lib_id"], "holes": [{"ref": h["ref"], "at": h["at"]} for h in out["holes"]],
            "seq": out["seq"],
            "note": "applied immediately as one step; undo with the editor's undo"}


# ---- board setup --------------------------------------------------------------- #

def board_setup_read(project_dir, file, arguments):
    """Rules, net classes, layers, stackup and mask of the board (read-only)."""
    import board_setup
    out = board_setup.read(os.path.join(project_dir, file))
    out["presets"] = [{"id": p["id"], "label": p["label"], "layers": p["layers"]}
                      for p in out["presets"]]
    return {"ok": True, "kind": "pcb", "file": file, "setup": out}


def _stage_setup(project_dir, file, patch, what):
    """One board-setup patch -> one pending ghost (nothing is written before Apply)."""
    import netloom as ev
    try:
        request = ev.model_edit_request({"kind": "pcb", "file": file, "op": "board-setup",
                                         "args": {"patch": patch}})
        destructive, reason = ev.classify_request(request)
        ghost = ev.model_edit_preview(project_dir, request)      # checks it against the board
    except ValueError as exc:
        return {"ok": False, "error": str(exc).replace("patch: ", "", 1)}
    entry = ev.ghost_add(project_dir, request, ghost, destructive=destructive, reason=reason)
    return {"ok": True, "kind": "pcb", "file": file, "applied": False, "pending": entry["id"],
            "class": entry["class"], "reason": entry["reason"], "setup": request["args"]["patch"],
            "note": "%s staged as a pending ghost: agent.ghosts apply writes it (the board "
                    "part is one undo step; the project file keeps a .bak), dismiss "
                    "leaves the setup as it is" % what}


def set_netclass(project_dir, file, arguments):
    """Add or change one net class and the nets that belong to it."""
    one = {"name": arguments.get("name")}
    for ours, theirs in (("clearance", "clearance"), ("width", "track_width"),
                         ("via_diameter", "via_diameter"), ("via_drill", "via_drill"),
                         ("diff_pair_width", "diff_pair_width"), ("diff_pair_gap", "diff_pair_gap")):
        if arguments.get(ours) is not None:
            one[theirs] = arguments[ours]
    if arguments.get("nets") is not None:
        one["nets"] = arguments["nets"]
    return _stage_setup(project_dir, file, {"netclass": one},
                        "net class %s" % (arguments.get("name") or ""))


def set_diff_pairs(project_dir, file, arguments):
    """Propose differential pairs (given, or detected from the net names); keeps the confirmed ones."""
    import board_setup
    import diff_pairs
    setup = board_setup.read(os.path.join(project_dir, file))
    confirmed = setup["diff_pairs"]["confirmed"]
    given = arguments.get("pairs")
    if given is None:
        have = {row["base"] for row in confirmed}
        new = [dict(c) for c in setup["diff_pairs"]["candidates"] if c["base"] not in have]
        if not new:
            return {"ok": False, "error": "no differential pairs to propose: none given and %s"
                    % ("all detected pairs are confirmed already" if confirmed else
                       "none of the net names looks like a pair (NAME+ / NAME-, NAME_P / NAME_N)")}
    else:
        if not isinstance(given, list) or not given:
            return {"ok": False, "error": "pairs must be a non-empty list"}
        new = []
        for i, row in enumerate(given):
            if not isinstance(row, dict):
                return {"ok": False, "error": "pair %d must be an object" % (i + 1)}
            one = {k: row[k] for k in ("base", "positive", "negative", "gap") if row.get(k) is not None}
            for ours, theirs in (("uncoupled", "uncoupled_max"), ("skew", "skew_max")):
                if row.get(ours) is not None:
                    one[theirs] = row[ours]
            new.append(one)
    # the patch replaces the whole confirmed set: carry the confirmed pairs over
    def base_of(one):
        if one.get("base"):
            return one["base"]
        hit = diff_pairs.detect([one.get("positive"), one.get("negative")])
        return hit[0]["base"] if hit else None
    replaced = {base_of(one) for one in new}
    keep = [{k: row[k] for k in ("base", "gap", "uncoupled_max", "skew_max") if row.get(k) is not None}
            for row in confirmed if row["base"] not in replaced]
    names = ", ".join(base_of(one) or "?" for one in new)
    return _stage_setup(project_dir, file, {"pairs": keep + new}, "differential pairs %s" % names)


def set_stackup(project_dir, file, arguments):
    """Change the thickness and / or material of stackup layers."""
    rows = arguments.get("rows")
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "error": "give rows: [{layer, thickness?, material?}]"}
    out = []
    for row in rows:
        if not isinstance(row, dict):
            return {"ok": False, "error": "every row must be an object"}
        one = {"name": row.get("layer")}
        for key in ("thickness", "material"):
            if row.get(key) is not None:
                one[key] = row[key]
        out.append(one)
    return _stage_setup(project_dir, file, {"stackup": out}, "stackup change")


def set_layers(project_dir, file, arguments):
    """Change the number of copper layers (2, 4, 6 or 8)."""
    return _stage_setup(project_dir, file, {"layers": arguments.get("count")},
                        "%s copper layers" % arguments.get("count"))


def set_rules(project_dir, file, arguments):
    """Set the design-rule minimums from a fab preset and / or single values."""
    patch = {}
    if arguments.get("preset") is not None:
        patch["preset"] = arguments["preset"]
    if arguments.get("rules") is not None:
        patch["rules"] = arguments["rules"]
    if not patch:
        return {"ok": False, "error": "give a preset or rules"}
    return _stage_setup(project_dir, file, patch, "design rules")


# ---- routing ------------------------------------------------------------------ #

def _seg_key(seg):
    a = tuple(round(v, _KEY) for v in seg["start"])
    b = tuple(round(v, _KEY) for v in seg["end"])
    return (min(a, b), max(a, b), seg["layer"])


def _via_key(via):
    return tuple(round(v, _KEY) for v in via["at"])


def _load_copy(path, project_dir):
    import pcb_model
    return pcb_model.PcbModel.load(os.path.realpath(path), project=project_dir)


def copy_rules(path, work):
    """The board's project and rule files next to its copy: the router's net
    classes (widths, clearances) come from them."""
    stem = os.path.splitext(path)[0]
    for ext in (".kicad_pro", ".kicad_dru"):
        if os.path.isfile(stem + ext):
            shutil.copyfile(stem + ext, os.path.join(work, os.path.basename(stem) + ext))


def route_refusal(items):
    """Why a board cannot be routed yet, or None."""
    if not _outline_box(items):
        return "the board has no outline: draw one with design.board-outline first"
    if not items.get("pads"):
        return "no parts on the board: design.update-pcb first"
    return None


def route_env(work):
    """Environment for kicad_autoroute.py on a copy: the router script only reads
    boards under NETLOOM_ROOTS, so the copy's folder joins the roots."""
    env = dict(os.environ)
    if env.get("NETLOOM_ROOTS"):
        env["NETLOOM_ROOTS"] = env["NETLOOM_ROOTS"] + os.pathsep + os.path.realpath(work)
    return env


def route_counts(report):
    """(connections the router closes, connections left, names of the nets still open)."""
    before = (report.get("before") or {}).get("unconnected") or 0
    after_rep = report.get("after") or {}
    after = after_rep.get("unconnected") or 0
    return max(before - after, 0), after, list(after_rep.get("unconnected_nets") or [])


def route_note(routed, unrouted, open_nets, tracks, vias):
    """One sentence on what a routed copy adds - the same numbers as the counts."""
    text = "%d track(s) and %d via(s) close %d connection(s)" % (tracks, vias, routed)
    if not routed:
        text = ("%d track(s) and %d via(s) added, but no open connection gets closed "
                "(the router re-laid or extended copper only)" % (tracks, vias))
    if unrouted:
        text += "; %d connection(s) stay open%s" % (
            unrouted, " (nets: %s)" % ", ".join(open_nets) if open_nets else "")
    return text


def _wide_fits(seg, width, net, pads, rules, vias=(), segments=(), keepouts=(), edge=None):
    """True when the segment at `width` keeps its clearance to every pad, via and
    track of another net (`segments` carry the width they will end up with), stays
    out of the keep-outs and inside the board (`edge`: outline box and clearance)."""
    layer = seg["layer"]
    a, b = tuple(seg["start"]), tuple(seg["end"])
    half = width / 2.0
    if keepouts:                   # the track's two sides, not only its centre line
        length = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        nx, ny = -(b[1] - a[1]) / length * half, (b[0] - a[0]) / length * half
        for dx, dy in ((0.0, 0.0), (nx, ny), (-nx, -ny)):
            if pcb_model.keepout_hits((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy),
                                      "track", layer, keepouts):
                return False
    if edge and edge[0]:
        (x0, y0, x1, y1), gap = edge
        reach = half + gap - 1e-6
        if any(p[0] - reach < x0 or p[0] + reach > x1 or p[1] - reach < y0 or p[1] + reach > y1
               for p in (a, b)):
            return False
    for via in vias:               # a via counts on every copper layer: a through via
        if via.get("net") == net:  # names only its two outer ones
            continue
        gap = pcb_model.seg_point_distance(tuple(via["at"]), a, b) - float(via["size"]) / 2.0
        if gap < width / 2.0 + rules.pair_clearance(net, via.get("net") or "", layer) - 1e-6:
            return False
    for other in segments:
        if other.get("net") == net or other.get("layer") != layer:
            continue
        gap = pcb_model.seg_seg_distance(a, b, tuple(other["start"]), tuple(other["end"])) \
            - float(other["width"]) / 2.0
        if gap < width / 2.0 + rules.pair_clearance(net, other.get("net") or "", layer) - 1e-6:
            return False
    for pad in pads:
        if pad.get("net") == net or not pcb_model.layer_match(layer, pad.get("layers") or []):
            continue
        box = pad.get("bbox")
        if box and (min(seg["start"][0], seg["end"][0]) - width - 1 > box[2]
                    or max(seg["start"][0], seg["end"][0]) + width + 1 < box[0]
                    or min(seg["start"][1], seg["end"][1]) - width - 1 > box[3]
                    or max(seg["start"][1], seg["end"][1]) + width + 1 < box[1]):
            continue
        gap = pcb_model.shape_distance_to_segment(pcb_model.pad_shape(pad),
                                                  tuple(seg["start"]), tuple(seg["end"]))
        if gap < width / 2.0 + rules.pair_clearance(net, pad.get("net") or "", layer) - 1e-6:
            return False
    return True


def _one_sided(via, segments, pads, zones):
    """True for a via that joins copper on one layer only (the router leaves some):
    fewer than two layers have a track end, a pad or a pour of its net at it."""
    x, y = via["at"]
    reach = float(via["size"]) / 2.0
    net = via.get("net")
    layers = set()
    for s in segments:             # a track that ends at it or runs through it
        if s.get("net") == net and pcb_model.seg_point_distance(
                (x, y), tuple(s["start"]), tuple(s["end"])) <= reach:
            layers.add(s["layer"])
    for p in pads:
        box = p.get("bbox")
        if p.get("net") == net and box and box[0] <= x <= box[2] and box[1] <= y <= box[3]:
            layers.update(p.get("layers") or [])
    for z in zones:                # a pour of its net, and the via sits in it
        if z.get("net") != net or z.get("keepout"):
            continue
        fills = [f for f in z.get("fills") or [] if f.get("pts")]
        if fills:
            layers.update(f["layer"] for f in fills if _in_polygon((x, y), f["pts"]))
        elif _in_polygon((x, y), z.get("outline") or []):
            layers.update(z.get("layers") or [])
    return len(layers) < 2


def _in_polygon(point, pts):
    """True when the point lies inside the polygon (even-odd rule)."""
    x, y = point
    inside = False
    for i in range(len(pts)):
        (x1, y1), (x2, y2) = pts[i][:2], pts[i - 1][:2]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _min_track(path):
    """The board's minimum track width (design rules of the project), 0 when unset."""
    import board_setup
    try:
        pro = board_setup._load_pro(board_setup.pro_path(path))
        value = pro["board"]["design_settings"]["rules"]["min_track_width"]
        if not isinstance(value, bool) and isinstance(value, (int, float)) and value > 0:
            return float(value)
    except (KeyError, TypeError, ValueError, OSError):
        pass
    return 0.0


def new_copper(project_dir, model, items, routed, necked=None, dropped=None, least=0.0,
               clashes=None, edge=None, wide=None):
    """What the routed copy has that the board does not -> (tracks, vias, widened).

    Specs as the add-copper edit takes them: a net by name. Freerouting necks a
    track down next to a fine-pitch pad whatever it is told: such a segment gets its
    net's width back only where that width keeps the clearance to the pads beside it,
    and stays narrow between fine-pitch pads (`necked` collects those).
    """
    new = _load_copy(routed, project_dir).items()
    have_segs = {_seg_key(s) for s in items.get("segments") or []}
    have_vias = {_via_key(v) for v in items.get("vias") or []}
    segs = [s for s in new.get("segments") or [] if _seg_key(s) not in have_segs]
    vias = [v for v in new.get("vias") or [] if _via_key(v) not in have_vias]
    rules = board_rules.rules_for(project_dir)
    tracks, widened = [], 0

    def floor_of(seg):
        return float(rules.for_net(seg.get("net") or "", seg["layer"], "track")["track_width"])
    # every track of the routed copy at the width it may end up with (the widest case)
    final = [dict(o, width=max(float(o["width"]), floor_of(o))) for o in new.get("segments") or []]
    areas = pcb_model.keepouts_from(new)
    for s in segs:
        _code, name = model._resolve_net(0, s.get("net") or None)
        floor = float(rules.for_net(name or "", s["layer"], "track")["track_width"])
        width = float(s["width"])
        if width < floor - 1e-9:
            if _wide_fits(s, floor, name or "", new.get("pads") or [], rules,
                          new.get("vias") or [], final, areas, edge):
                width = floor
                widened += 1
                if wide is not None:
                    wide.append(name or "")
            else:                      # stays narrow; up to the board's minimum where that fits
                lowest = min(least, floor)
                if width < lowest and _wide_fits(s, lowest, name or "", new.get("pads") or [],
                                                 rules, new.get("vias") or [], final, areas, edge):
                    width = lowest
                if necked is not None:
                    necked.append(name or "")
        tracks.append({"start": s["start"], "end": s["end"], "width": width,
                       "layer": s["layer"], "net": name or ""})
    if clashes is not None:            # new copper against what the board already had
        for t in tracks:
            hit = _clashing(t, t["net"], rules, items.get("vias") or [], items.get("segments") or [])
            if hit is not None:
                clashes.add((t["net"], hit))
    out_vias = []
    for v in vias:
        if _one_sided(v, new.get("segments") or [], new.get("pads") or [],
                      new.get("zones") or []):
            if dropped is not None:
                dropped.append(v.get("net") or "")
            continue
        _code, name = model._resolve_net(0, v.get("net") or None)
        out_vias.append({"at": v["at"], "size": v["size"], "drill": v["drill"],
                         "layers": v.get("layers") or ["F.Cu", "B.Cu"], "net": name or ""})
    if clashes is not None:            # a new via on copper of another net the board had
        for v in out_vias:
            hit = _via_clashing(v, rules, items.get("vias") or [], items.get("segments") or [])
            if hit is not None:
                clashes.add((v["net"], hit))
    return tracks, out_vias, widened


ROUTE_PASSES = 3               # the router closes on a later pass what one pass leaves open
ROUTE_AGAIN_WITHIN = 150       # s since the first pass began: later, no further pass starts
CLASH_SLACK = 0.01             # mm under the clearance before new copper counts as clashing


def _copper_ids(path, project_dir):
    with view_commands._LOCK:
        items = _model(path, project_dir).items()
    return {i["uuid"]: i.get("net") or "" for kind in ("segments", "vias")
            for i in items.get(kind) or [] if i.get("uuid")}


def _undo_steps(path, project_dir, count):
    with edit_session.project_lock(project_dir), view_commands._LOCK:
        for _ in range(count):
            _model(path, project_dir).undo_step()


def autoroute(project_dir, file, arguments):
    """Route the board. While connections stay open, the nets that are still open
    are taken up again from scratch (their copper of this run is removed first, so
    the router sees everything it must keep clear of); a pass that closes no more
    is taken back."""
    import time
    path = os.path.join(project_dir, file)
    started = time.time()
    before = _copper_ids(path, project_dir)
    out = _route_once(project_dir, file, arguments)
    passes = 1
    while (out.get("ok") and out.get("applied") is True and out.get("unconnected")
           and passes < ROUTE_PASSES
           and time.time() - started < ROUTE_AGAIN_WITHIN):   # a slow board gets one pass
        # a net left out for crossing old copper stays open whatever a pass does
        open_nets = set(out.get("open_nets") or []) - set(out.get("nets_left_out") or [])
        if not open_nets or any(net in open_nets for net in before.values()):
            break                      # copper that was there before this run: not ours to redo
        now = _copper_ids(path, project_dir)
        mine = [u for u, net in now.items() if u not in before and net in open_nets]
        steps = 0
        if mine:
            with edit_session.project_lock(project_dir):
                view_commands.apply("pcb", path, project_dir,
                                    [{"op": "delete", "uuids": mine, "bulk": True}])
            steps = 1
        try:
            more = _route_once(project_dir, file, arguments)
        except Exception:              # the first pass's copper comes back, whatever failed
            if steps:
                _undo_steps(path, project_dir, steps)
            break
        applied = more.get("ok") and more.get("applied") is True
        if not (applied and more.get("unconnected", 0) < out["unconnected"]):
            _undo_steps(path, project_dir, steps + (1 if applied else 0))
            break
        passes += 1
        if more.get("nets_left_out"):
            out["nets_left_out"] = sorted(set(out.get("nets_left_out") or [])
                                          | set(more["nets_left_out"]))
            out["next"] = more.get("next")
        for key in ("widened", "vias_left_out"):
            if out.get(key) or more.get(key):
                out[key] = (out.get(key) or 0) + (more.get(key) or 0)
        if more.get("necked") or out.get("necked"):
            a, b = out.get("necked") or {}, more.get("necked") or {}
            out["necked"] = {"segments": a.get("segments", 0) + b.get("segments", 0),
                             "nets": sorted(set(a.get("nets") or []) | set(b.get("nets") or []))}
        after = _copper_ids(path, project_dir)
        with view_commands._LOCK:
            items = _model(path, project_dir).items()
        fresh = {u for u in after if u not in before}
        out.update(tracks=sum(1 for i in items.get("segments") or [] if i.get("uuid") in fresh),
                   vias=sum(1 for i in items.get("vias") or [] if i.get("uuid") in fresh),
                   routed=out["routed"] + out["unconnected"] - more["unconnected"],
                   unconnected=more["unconnected"], open_nets=more.get("open_nets") or [],
                   seq=more.get("seq"), passes=passes)
        out["summary"] = route_note(out["routed"], out["unconnected"], out["open_nets"],
                                    out["tracks"], out["vias"])
        out["note"] = ("applied in %d passes (the nets a pass left open were routed again "
                       "from scratch); each pass is its own undo step. Check it with "
                       "run.kicad_drc" % passes)
    return out


def _via_clashing(via, rules, vias, segments):
    """The net of a via or track of another net that a new via comes too close to
    (a through via counts on every copper layer), else None."""
    net, at, half = via.get("net") or "", tuple(via["at"]), float(via["size"]) / 2.0
    for other in vias:
        if (other.get("net") or "") == net:
            continue
        gap = math.hypot(other["at"][0] - at[0], other["at"][1] - at[1]) \
            - float(other["size"]) / 2.0 - half
        if gap < rules.pair_clearance(net, other.get("net") or "", "F.Cu") - CLASH_SLACK:
            return other.get("net") or ""
    for other in segments:
        if (other.get("net") or "") == net:
            continue
        gap = pcb_model.seg_point_distance(at, tuple(other["start"]), tuple(other["end"])) \
            - float(other["width"]) / 2.0 - half
        if gap < rules.pair_clearance(net, other.get("net") or "", other["layer"]) - CLASH_SLACK:
            return other.get("net") or ""
    return None


def _clashing(seg, net, rules, vias, segments):
    """True when new copper comes closer to a via or track of another net than the
    clearance allows (copper the router could not see)."""
    layer, half = seg["layer"], float(seg["width"]) / 2.0
    a, b = tuple(seg["start"]), tuple(seg["end"])
    for via in vias:
        if (via.get("net") or "") == net:
            continue
        gap = pcb_model.seg_point_distance(tuple(via["at"]), a, b) - float(via["size"]) / 2.0 - half
        if gap < rules.pair_clearance(net, via.get("net") or "", layer) - CLASH_SLACK:
            return via.get("net") or ""
    for other in segments:
        if (other.get("net") or "") == net or other.get("layer") != layer:
            continue
        gap = pcb_model.seg_seg_distance(a, b, tuple(other["start"]), tuple(other["end"])) \
            - float(other["width"]) / 2.0 - half
        if gap < rules.pair_clearance(net, other.get("net") or "", layer) - CLASH_SLACK:
            return other.get("net") or ""
    return None


def _route_once(project_dir, file, arguments):
    """Route a copy with Freerouting and add its new copper to the board."""
    path = os.path.join(project_dir, file)
    with view_commands._LOCK:
        items = _model(path, project_dir).items()
    refusal = route_refusal(items)
    if refusal:
        return {"ok": False, "error": refusal}
    work = tempfile.mkdtemp(prefix="netloom-route-")
    try:
        src = os.path.join(work, os.path.basename(path))
        shutil.copyfile(path, src)
        copy_rules(path, work)
        routed = os.path.join(work, "routed.kicad_pcb")
        cmd = [sys.executable, os.path.join(HERE, "kicad_autoroute.py"), src,
               "-o", routed, "--json", "--timeout", str(ROUTE_TIMEOUT - 60)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=ROUTE_TIMEOUT, env=route_env(work))
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "the router gave no result within %d s" % ROUTE_TIMEOUT}
        try:
            report = json.loads(proc.stdout or "null")
        except ValueError:
            report = None
        if proc.returncode not in (0, 5) or not isinstance(report, dict) \
                or not os.path.isfile(routed):
            detail = ""
            if isinstance(report, dict) and isinstance(report.get("error"), dict):
                detail = str(report["error"].get("message") or "")
            return {"ok": False, "error": "autoroute failed: %s"
                    % (detail or (proc.stderr or proc.stdout or "no output").strip()[-300:])}
        if not (report.get("before") or {}).get("unconnected"):
            # the router re-lays finished nets in its own way: taking that
            # over would put a second copy of every track on the board
            return {"ok": True, "kind": "pcb", "file": file, "applied": False,
                    "tracks": 0, "vias": 0, "routed": 0, "unconnected": 0,
                    "open_nets": [],
                    "note": "nothing to route: every net is already connected"}
        closed, left, open_nets = route_counts(report)
        was_open = list((report.get("before") or {}).get("unconnected_nets") or [])
        stats = {"before": report.get("before"), "after": report.get("after"),
                 "seconds": report.get("routing_seconds")}
        necked, dropped, clashes, wide = [], [], set(), []
        with view_commands._LOCK:
            tracks, vias, widened = new_copper(
                project_dir, _model(path, project_dir), items, routed, necked, dropped,
                _min_track(path), clashes, (_outline_box(items), _edge_clearance(project_dir, path)),
                wide=wide)
        left_out = sorted({new for new, _old in clashes if new})
        if left_out:
            # the router takes a net that stays open up again without the copper it
            # already has, and so cannot keep clear of it: copper of such a net is not
            # added, the rest of the route is
            tracks = [t for t in tracks if t["net"] not in left_out]
            vias = [v for v in vias if v["net"] not in left_out]
            # the counts tell of what is added, not of what was left out
            necked = [n for n in necked if n not in left_out]
            dropped = [n for n in dropped if n not in left_out]
            widened = sum(1 for n in wide if n not in left_out) if wide else widened
        if left_out and not tracks and not vias and not arguments.get("preview"):
            nets = sorted({n for pair in clashes for n in pair if n})
            return {"ok": False, "clashing_nets": nets,
                    "error": "the router laid new tracks across copper that is already on "
                             "the board (%s) and nothing was added. Remove the routing of "
                             "these nets (design.clear-routing {nets: [...]}) and route again"
                             % ", ".join(nets)}
        if len(tracks) + len(vias) > ROUTE_ITEMS_CAP:
            return {"ok": False, "error": "the router returned %d items, over the %d limit"
                    % (len(tracks) + len(vias), ROUTE_ITEMS_CAP)}
        if left_out:                   # their connections stay open: at least one each
            again = [n for n in left_out if n not in open_nets and (n in was_open or not was_open)]
            open_nets = open_nets + again
            left, closed = left + len(again), max(closed - len(again), 0)
        result = {"ok": True, "kind": "pcb", "file": file, "tracks": len(tracks),
                  "vias": len(vias), "router": stats,
                  "routed": closed, "unconnected": left, "open_nets": open_nets,
                  "summary": route_note(closed, left, open_nets, len(tracks), len(vias))}
        if arguments.get("preview"):
            return dict(result, applied=False,
                        note="preview: nothing was added to the board")
        if not tracks and not vias:
            return dict(result, applied=False, note="the router added nothing")
        with view_commands._LOCK:
            model = _model(path, project_dir)
            ops = []
            if tracks:
                specs = []
                for t in tracks:
                    code, name = model._resolve_net(0, t["net"] or None)
                    specs.append({"start": t["start"], "end": t["end"], "width": t["width"],
                                  "layer": t["layer"], "netcode": code, "netname": name})
                ops.append({"kind": "add-segments", "segments": specs})
            if vias:
                specs = []
                for v in vias:
                    code, name = model._resolve_net(0, v["net"] or None)
                    specs.append({"at": v["at"], "size": v["size"], "drill": v["drill"],
                                  "layers": v["layers"], "netcode": code, "netname": name})
                ops.append({"kind": "add-vias", "vias": specs})
            seq = model.edit("autoroute", ops)
        if widened:
            result["widened"] = widened
        if necked:
            result["necked"] = {"segments": len(necked), "nets": sorted(set(necked))}
        if dropped:                    # vias of the router that joined one layer only
            result["vias_left_out"] = len(dropped)
        if left_out:
            result["nets_left_out"] = left_out
            result["next"] = ["the router laid %s across copper already on the board, so "
                              "their new tracks were not added and they stay open. Remove "
                              "their routing (design.clear-routing {nets: [...]}) and route "
                              "again" % ", ".join(left_out)]
        return dict(result, applied=True, seq=seq,
                    note="applied immediately as one step; undo with the editor's "
                         "undo. %s%sCheck it with run.kicad_drc"
                         % ("%d segment(s) the router made narrower than their net's "
                            "width were widened to it. " % widened if widened else "",
                            "%d segment(s) stay at the router's narrower width between "
                            "fine-pitch pads, where the net's width would break the "
                            "clearance. " % len(necked) if necked else ""))
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- keep-out ------------------------------------------------------------------- #

KEEPOUT_FLAGS = ("tracks", "vias", "copperpour", "pads", "footprints")


def keepout(project_dir, file, arguments):
    """A keep-out rule area (antenna, mounting, creepage): no tracks, vias or pour
    inside it unless told otherwise. One undoable step."""
    path = os.path.join(project_dir, file)
    rect, points = arguments.get("rect"), arguments.get("points")
    if (rect is None) == (points is None):
        raise ValueError("give rect [x1, y1, x2, y2] or points [[x, y], ...], one of them")

    def num(v):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("coordinates are numbers in mm")
        return float(v)
    if rect is not None:
        if not isinstance(rect, list) or len(rect) != 4:
            raise ValueError("rect is [x1, y1, x2, y2] in mm")
        x0, y0, x1, y1 = [num(v) for v in rect]
        x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        if x1 - x0 < 0.2 or y1 - y0 < 0.2:
            raise ValueError("the keep-out is smaller than 0.2 mm")
        points = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    else:
        if not isinstance(points, list) or not 3 <= len(points) <= 40 \
                or not all(isinstance(p, list) and len(p) == 2 for p in points):
            raise ValueError("points are 3 to 40 [x, y] corners in mm")
        points = [[num(p[0]), num(p[1])] for p in points]
    forbid = arguments.get("forbid") or ["tracks", "vias", "copperpour"]
    if not isinstance(forbid, list) or not forbid or any(f not in KEEPOUT_FLAGS for f in forbid):
        raise ValueError("forbid is a list of: %s" % ", ".join(KEEPOUT_FLAGS))
    name = str(arguments.get("name") or "keep-out").strip()[:64]
    with edit_session.project_lock(project_dir):
        with view_commands._LOCK:
            items = _model(path, project_dir).items()
        layers = arguments.get("layers") or list(items["copper"])
        if not isinstance(layers, list) or any(n not in items["copper"] for n in layers):
            return {"ok": False, "error": "layers must be copper layers of the board (%s)"
                                          % ", ".join(items["copper"])}
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        inside = []                    # what already sits in the area: the rule does not move it
        area = pcb_model.keepouts_from({"zones": [{
            "keepout": True, "uuid": "new", "layers": layers, "outline": points,
            "flags": {"tracks": True, "vias": True}}]})
        if "tracks" in forbid:         # a track that only crosses the area counts too
            inside += ["track of %s" % (s.get("net") or "no net") for s in items.get("segments") or []
                       if pcb_model.keepout_hits(tuple(s["start"]), tuple(s["end"]), "track",
                                                 s.get("layer"), area)]
        if "vias" in forbid:
            inside += ["via of %s" % (v.get("net") or "no net") for v in items.get("vias") or []
                       if pcb_model.keepout_hits(tuple(v["at"]), tuple(v["at"]), "via",
                                                 layers[0], area)]
        out = view_commands.apply("pcb", path, project_dir, [
            {"op": "add-zone", "layers": layers, "name": name, "points": points,
             "keepout": {f: f in forbid for f in KEEPOUT_FLAGS}}])
    result = {"ok": True, "kind": "pcb", "file": file, "applied": True, "name": name,
              "layers": layers, "forbids": forbid, "points": points,
              "seq": (out[-1] if isinstance(out, list) and out else {}).get("seq"),
              "note": "applied as one step; the router and a later pour keep out of it. "
                      "A pour that is already filled is not cut back: pour after the keep-out"}
    if inside:
        result["inside"] = sorted(set(inside))[:20]
        result["note"] += (". %d track end(s) or via(s) already lie inside: DRC reports them, "
                           "move or re-route them" % len(inside))
    return result


# ---- copper pour ---------------------------------------------------------------- #

def clear_routing(project_dir, file, arguments):
    """Remove the routed copper: all tracks and vias, and the zones unless told to
    keep them. Parts, outline and texts stay. One undoable step."""
    path = os.path.join(project_dir, file)
    keep_zones = arguments.get("keep_zones") is True
    nets = arguments.get("nets")
    if nets is not None and (not isinstance(nets, list) or not nets
                             or not all(isinstance(n, str) and n for n in nets)):
        raise ValueError("nets must be a list of net names")
    only = set(nets) if nets else None
    with edit_session.project_lock(project_dir):
        kinds = ["segments", "vias"] + ([] if keep_zones else ["zones"])
        with view_commands._LOCK:
            model = _model(path, project_dir)
            items = model.items()
            # a keep-out rule area is a zone in the file, and no routed copper: it stays
            found = {k: [i for i in items.get(k) or []
                         if i.get("uuid") and not i.get("keepout")
                         and (only is None or i.get("net") in only)] for k in kinds}
            is_locked = {i["uuid"]: view_bulk.fp_locked(model.find(i["uuid"]))
                         for k in kinds for i in found[k] if model.find(i["uuid"]) is not None}
        areas = sum(1 for z in items.get("zones") or [] if z.get("keepout"))
        take = {k: [i["uuid"] for i in found[k] if not is_locked.get(i["uuid"])] for k in kinds}
        removed = {k: len(take[k]) for k in kinds}
        locked = sum(len(found[k]) - len(take[k]) for k in kinds)
        ids = [u for k in kinds for u in take[k]]
        kept = (" %d locked item(s) were kept: unlock them to remove them, and mind them "
                "when routing." % locked) if locked else ""
        if not ids:
            return {"ok": True, "kind": "pcb", "file": file, "applied": False, "removed": removed,
                    "locked_kept": locked,
                    "note": ("nothing removed.%s" % kept) if locked else
                            "nothing to remove: the board has no routed copper%s"
                            % (" on these nets" if only else "")}
        if len(ids) > view_commands.BULK_IDS:
            return {"ok": False, "error": "the board has %d routed items, more than this tool "
                                          "removes in one step (%d): limit it with nets"
                                          % (len(ids), view_commands.BULK_IDS)}
        out = view_commands.apply("pcb", path, project_dir,
                                  [{"op": "delete", "uuids": ids, "bulk": True}])
    stay = (" %d keep-out area(s) stay: they are no routed copper." % areas) if areas else ""
    return {"ok": True, "kind": "pcb", "file": file, "applied": True, "removed": removed,
            "locked_kept": locked, "keepouts_kept": areas, "seq": (out[0] or {}).get("seq"),
            "note": "removed %d track segment(s), %d via(s)%s as one undoable step.%s%s "
                    "Route again with design.autoroute"
                    % (removed["segments"], removed["vias"],
                       "" if keep_zones else " and %d copper zone(s)" % removed["zones"],
                       kept, stay)}


STITCH_ROUNDS = 3
STITCH_MAX = 40                   # vias one ground plane may add
STITCH_RADII = (0.0, 0.35, 0.8, 1.4, 2.2)      # mm past the pad, tried in turn
ZONE_CLEARANCE = 0.3


def _stitch_plan(project_dir, path, model, net, report, taken, layers=None):
    """Vias (and their short tracks) that tie the pads of `net` the fill left
    open to the pour on the other side -> (tracks, vias) as add-copper specs.

    A pour on a routed board breaks into islands: a pad in an island that the
    fill removed, or that has no path to the rest, stays open. A via next to
    the pad reaches the plane on the opposite layer."""
    import pcb_model
    items = model.items()
    code = next((n["code"] for n in items["nets"] if n["name"] == net), None)
    outline = _outline_box(items)
    if code is None or not outline:
        return [], []
    rule = board_rules.rules_for(project_dir).for_net(net, None, "via")
    size, drill = float(rule["via_diameter"]), float(rule["via_drill"])
    gap, width = float(rule["clearance"]), float(rule["track_width"])
    obstacles = pcb_model.obstacles_from(items)
    # a via helps a pad when the plane also lies on a layer the pad is not on
    mine = [p for p in items["pads"] if p.get("net") == net and len(p.get("layers") or []) == 1
            and (layers is None or set(layers) - set(p["layers"]))]
    spots = []
    for group in list(report.get("unconnected_items") or []) + [
            v for v in report.get("violations") or [] if v.get("type") == "starved_thermal"]:
        for item in group.get("items") or []:
            pos = item.get("pos") or {}
            for pad in mine:
                if abs(pad["at"][0] - pos.get("x", 1e9)) < 0.02 and \
                        abs(pad["at"][1] - pos.get("y", 1e9)) < 0.02 and pad not in spots:
                    spots.append(pad)
    edge = size / 2.0 + max(_edge_clearance(project_dir, path), 0.3)
    area = _inset(outline, edge)
    boxes = [p["bbox"] for p in items["pads"] if p.get("bbox")]
    keepouts = pcb_model.keepouts_from(items)
    tracks, vias = [], []
    for pad in spots:
        if len(vias) + len(taken) >= STITCH_MAX:
            break
        px, py = pad["at"]
        half = max(pad.get("size") or [0.6, 0.6]) / 2.0
        found = None
        for extra in STITCH_RADII:
            r = half + size / 2.0 + 0.15 + extra
            for k in range(16):
                at = [round(px + r * math.cos(k * math.pi / 8), 3),
                      round(py + r * math.sin(k * math.pi / 8), 3)]
                if not (area[0] <= at[0] <= area[2] and area[1] <= at[1] <= area[3]):
                    continue
                if any(b[0] - size / 2 - 0.1 < at[0] < b[2] + size / 2 + 0.1 and
                       b[1] - size / 2 - 0.1 < at[1] < b[3] + size / 2 + 0.1 for b in boxes):
                    continue                          # not in or against any pad
                if any(math.hypot(at[0] - v[0], at[1] - v[1]) < size + gap
                       for v in taken + [w["at"] for w in vias]):
                    continue
                if pcb_model.via_collisions(at, size, code, obstacles, gap) or \
                        pcb_model.segment_collisions(pad["at"], at, width, pad["layers"][0],
                                                     code, obstacles, gap):
                    continue
                if pcb_model.keepout_hits(at, at, "via", pad["layers"][0], keepouts) or \
                        pcb_model.keepout_hits(pad["at"], at, "track", pad["layers"][0], keepouts):
                    continue                          # a keep-out forbids copper there
                found = at
                break
            if found:
                break
        if found:
            vias.append({"at": found, "size": size, "drill": drill,
                         "layers": ["F.Cu", "B.Cu"], "net": net})
            tracks.append({"start": list(pad["at"]), "end": found, "width": width,
                           "layer": pad["layers"][0], "net": net})
    return tracks, vias


def _dangling(report, via):
    """True when the DRC report names a dangling via at this via's place."""
    for v in report.get("violations") or []:
        if v.get("type") != "via_dangling":
            continue
        for item in v.get("items") or []:
            pos = item.get("pos") or {}
            if abs(via["at"][0] - pos.get("x", 1e9)) < 0.02 and abs(via["at"][1] - pos.get("y", 1e9)) < 0.02:
                return True
    return False


def _take_out(project_dir, path, tracks, vias):
    """Remove the tracks and vias just added from these specs (found by place and net)."""
    want_s = {_seg_key(t): t.get("net") for t in tracks}
    want_v = {_via_key(v): v.get("net") for v in vias}
    with edit_session.project_lock(project_dir):
        with view_commands._LOCK:
            items = _model(path, project_dir).items()
        ids = [s["uuid"] for s in items.get("segments") or []
               if s.get("uuid") and want_s.get(_seg_key(s), 0) == s.get("net")]
        ids += [v["uuid"] for v in items.get("vias") or []
                if v.get("uuid") and want_v.get(_via_key(v), 0) == v.get("net")]
        if ids:
            view_commands.apply("pcb", path, project_dir, [{"op": "delete", "uuids": ids, "bulk": True}])
    return len(ids)


def _add_copper(model, tracks, vias, name):
    ops = []
    if tracks:
        specs = []
        for t in tracks:
            code, net = model._resolve_net(0, t["net"] or None)
            specs.append({"start": t["start"], "end": t["end"], "width": t["width"],
                          "layer": t["layer"], "netcode": code, "netname": net})
        ops.append({"kind": "add-segments", "segments": specs})
    if vias:
        specs = []
        for v in vias:
            code, net = model._resolve_net(0, v["net"] or None)
            specs.append({"at": v["at"], "size": v["size"], "drill": v["drill"],
                          "layers": v["layers"], "netcode": code, "netname": net})
        ops.append({"kind": "add-vias", "vias": specs})
    return model.edit(name, ops)


def _open_on(report, net):
    """How many open connections and starved thermals of `net` a DRC report holds."""
    tag = "[%s]" % net
    opens = sum(1 for u in report.get("unconnected_items") or []
                if any(tag in str(i.get("description")) for i in u.get("items") or []))
    starved = sum(1 for v in report.get("violations") or []
                  if v.get("type") == "starved_thermal"
                  and any(tag in str(i.get("description")) for i in v.get("items") or []))
    return opens, starved


def refill_zones(project_dir, file, arguments):
    """Fill every zone of the board again (after tracks, vias or a new pour)."""
    import view_api_v1
    with edit_session.project_lock(project_dir):
        with view_commands._LOCK:
            zones = [z for z in _model(os.path.join(project_dir, file), project_dir)
                     .items().get("zones") or [] if not z.get("keepout")]
    if not zones:
        return {"ok": True, "kind": "pcb", "file": file, "applied": False, "filled": False,
                "note": "the board has no copper zone to fill: add one with "
                        "model.pcb.add-zone or design.ground-plane"}
    try:
        fill = view_api_v1.refill_board(project_dir, {"file": file})
    except view_api_v1.ApiError as exc:
        return {"ok": False, "error": "refill failed: %s" % exc.reason}
    return {"ok": True, "kind": "pcb", "file": file, "applied": True, "filled": True,
            "zones": len(zones), "fills_before": fill.get("fills_before"),
            "fills": fill.get("fills_after"), "drc": fill.get("drc"),
            "note": "every zone filled again. The fill rewrites the board file: the "
                    "editor's undo does not reach back past it (%s is the copy from "
                    "before)" % fill.get("backup")}


STITCH_MODES = ("grid", "edge")
STITCH_DRC_TIMEOUT = 300       # s; one DRC run with zone refill
_STITCH_LIB_TABLES = ("fp-lib-table", "sym-lib-table")


def _stitch_drc(kcli, board, timeout=STITCH_DRC_TIMEOUT):
    """DRC report (dict) of `board` with zones refilled in memory; the file is not saved.
    Raises RuntimeError when kicad-cli fails or leaves no readable report."""
    report = board + ".drc.json"
    try:
        proc = subprocess.run([kcli, "pcb", "drc", "--format", "json", "--severity-all",
                               "--refill-zones", "--output", report, board],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("DRC did not run: %s" % exc)
    if proc.returncode != 0:
        raise RuntimeError("DRC failed (exit %d): %s" % (proc.returncode, common.tail(proc.stderr)))
    try:
        with open(report, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        raise RuntimeError("DRC left no readable report")
    if not isinstance(data, dict):
        raise RuntimeError("DRC left no readable report")
    return data


def _stitch_scratch(project_dir, file, candidates, scratch):
    """Copy the board (with its project and library tables) into `scratch` and put the
    candidates on the copy as vias. Returns the copy's path and each candidate's via uuid."""
    stem = os.path.splitext(file)[0]
    for name in (file, stem + ".kicad_pro", stem + ".kicad_dru") + _STITCH_LIB_TABLES:
        if os.path.exists(os.path.join(project_dir, name)):
            shutil.copy2(os.path.join(project_dir, name), os.path.join(scratch, name))
    path = os.path.join(scratch, file)
    uuids = {}
    if candidates:
        with view_commands._LOCK:
            model = _model(path, scratch)
            _add_copper(model, [], [_stitch_via(c) for c in candidates], "stitch-vias")
            vias = _model(path, scratch).items()["vias"]
        for i, c in enumerate(candidates):
            for v in vias:
                if v.get("net") == c["net"] and abs(v["at"][0] - c["x"]) < 1e-3 \
                        and abs(v["at"][1] - c["y"]) < 1e-3:
                    uuids[i] = v.get("uuid")
    return path, uuids


def _stitch_via(c):
    return {"at": [c["x"], c["y"]], "size": c["size"], "drill": c["drill"],
            "layers": ["F.Cu", "B.Cu"], "net": c["net"]}


def _stitch_flagged(report, candidates, uuids):
    """(indexes of the candidates a DRC report names, number of violations in it). A
    candidate is named by the uuid of a violation item, or by an item lying on its pad."""
    flagged, count = set(), 0
    for key in ("violations", "unconnected_items"):
        for v in report.get(key) or []:
            if not isinstance(v, dict):
                continue
            count += 1
            for item in v.get("items") or []:
                pos = item.get("pos") or {}
                for i, c in enumerate(candidates):
                    if item.get("uuid") and item.get("uuid") == uuids.get(i):
                        flagged.add(i)
                    elif "x" in pos and "y" in pos and \
                            math.hypot(pos["x"] - c["x"], pos["y"] - c["y"]) <= max(c["size"] / 2.0, 0.02):
                        flagged.add(i)
    return flagged, count


_STITCH_NEEDS_KICAD = ("design.stitch-vias needs KiCad 10 (kicad-cli and its Python): install "
                       "KiCad 10 or set NETLOOM_KICAD_PYTHON and NETLOOM_KICAD_CLI")


def _stitch_tools():
    """Path of a usable KiCad 10 kicad-cli, or "\\0<reason>" when the CLI or KiCad's Python
    is missing (a path that does not exist counts as missing) or the CLI is older than 10."""
    try:
        kcli, kpy = common.kicad_cli(), common.kicad_python()
    except SystemExit:
        return "\0"
    for what, tool in (("kicad-cli", kcli), ("KiCad Python", kpy)):
        if not (os.path.isfile(tool) and os.access(tool, os.X_OK)):
            return "\0%s not found: %s" % (what, tool)
    try:
        out = subprocess.run([kcli, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return "\0kicad-cli does not run: %s" % kcli
    m = re.match(r"\s*(\d+)\.", out or "")
    if not m or int(m.group(1)) < 10:
        return "\0kicad-cli is version %s, KiCad 10 is needed" % ((out or "").strip() or "unknown")
    return kcli


def stitch_vias(project_dir, file, arguments):
    """Stitching vias between the pours of a net (grid or edge mode). The candidates go
    on a scratch copy first: DRC (zones refilled) names the vias that break a rule, those
    are dropped, DRC runs once more on what is left, and only then the survivors are
    written to the board as ONE undoable add-vias edit. The pours are not refilled."""
    path = os.path.join(project_dir, file)
    net = str(arguments.get("net") or via_stitch.DEFAULT_NET).strip()[:200]
    mode = arguments.get("mode") or via_stitch.DEFAULT_MODE
    if mode not in STITCH_MODES:
        raise ValueError("mode must be grid or edge")
    pitch = _num(arguments.get("pitch", via_stitch.DEFAULT_PITCH), "pitch", 0.5, 50)
    inset = _num(arguments.get("inset", via_stitch.DEFAULT_INSET), "inset", 0, 50)
    found = via_stitch.stitch(path, net=net, mode=mode, pitch=pitch, inset=inset)
    if found["status"] != "ok":
        return {"ok": False, "error": found["message"]}
    candidates = found["candidates"]
    if not candidates:
        return {"ok": True, "kind": "pcb", "file": file, "applied": False, "net": net,
                "mode": mode, "vias_added": 0, "dropped": 0, "violations": 0,
                "note": found["message"]}
    kcli = _stitch_tools()
    if kcli.startswith("\0"):
        return {"ok": False, "error": _STITCH_NEEDS_KICAD + (
            " (%s)" % kcli[1:] if len(kcli) > 1 else "")}
    keep, dropped, seen = list(candidates), 0, 0
    try:
        for _pass in range(2):                # check, drop the named vias, check what is left
            scratch = tempfile.mkdtemp(prefix="netloom-stitch-")
            try:
                board, uuids = _stitch_scratch(project_dir, file, keep, scratch)
                report = _stitch_drc(kcli, board)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            flagged, count = _stitch_flagged(report, keep, uuids)
            seen += count
            dropped += len(flagged)
            keep = [c for i, c in enumerate(keep) if i not in flagged]
            if not keep:
                break
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        return {"ok": False, "error": "the DRC gate could not run, no via was added: %s. %s"
                                      % (exc, _STITCH_NEEDS_KICAD)}
    gate = {"candidates": len(candidates), "dropped": dropped, "violations": seen}
    if not keep:
        return {"ok": False, "error": "the DRC gate dropped all %d candidate vias; none was "
                                      "added" % len(candidates), **gate}
    with edit_session.project_lock(project_dir):
        with view_commands._LOCK:
            model = _model(path, project_dir)
            _add_copper(model, [], [_stitch_via(c) for c in keep], "stitch-vias")
    return {"ok": True, "kind": "pcb", "file": file, "applied": True, "net": net, "mode": mode,
            "vias_added": len(keep), **gate,
            "note": "%d %s via(s) added in one undoable step (%d candidate(s) dropped by the "
                    "DRC gate, %d violation(s) seen). The copper pours were not refilled: run "
                    "design.refill-zones to fill them around the new vias"
                    % (len(keep), net, dropped, seen)}


def ground_plane(project_dir, file, arguments):
    """A filled zone over the whole board on one net (GND unless told); pads the
    fill leaves open get a via to the plane on the other side."""
    path = os.path.join(project_dir, file)
    net = str(arguments.get("net") or "GND").strip()[:200]
    layers = arguments.get("layers") or ["F.Cu", "B.Cu"]
    if not isinstance(layers, list) or not 1 <= len(layers) <= 8 \
            or not all(isinstance(n, str) and n.endswith(".Cu") for n in layers):
        raise ValueError("layers must be 1 to 8 copper layer names")
    pads = arguments.get("pads") or "auto"
    if pads not in ("auto", "thermal", "solid"):
        raise ValueError("pads must be thermal or solid")
    fallback = pads == "auto"            # thermal spokes, solid when they come out starved
    pads = "thermal" if fallback else pads
    clearance = arguments.get("clearance", ZONE_CLEARANCE)
    if isinstance(clearance, bool) or not isinstance(clearance, (int, float)) \
            or not 0.1 <= clearance <= 2:
        raise ValueError("clearance must be 0.1 to 2 mm")
    stitch = arguments.get("stitch", True) is not False
    with edit_session.project_lock(project_dir):
        with view_commands._LOCK:
            items = _model(path, project_dir).items()
        unknown = [n for n in layers if n not in items["copper"]]
        if unknown:
            return {"ok": False, "error": "the board has no copper layer %s (it has: %s)"
                                          % (", ".join(unknown), ", ".join(items["copper"]))}
        box = _outline_box(items)
        if not box:
            return {"ok": False, "error": "the board has no outline: draw one with "
                                          "design.board-outline first"}
        if net not in {n.get("name") for n in items.get("nets") or []}:
            return {"ok": False, "error": "the board has no net %s" % net}
        pours = [z for z in items.get("zones") or [] if not z.get("keepout")]
        # the pour this tool makes carries its net's name: only that one is filled again
        mine = [z for z in pours if z.get("net") == net and z.get("name") == net]
        if pours and len(mine) != len(pours):      # a keep-out is a rule area, not a pour
            return {"ok": False, "error": "the board already has %d other zone(s) (of other "
                                          "nets, or hand-drawn); changing them is the user's "
                                          "decision (design.clear-routing removes the zones "
                                          "together with the routing)"
                                          % (len(pours) - len(mine))}
        refill = bool(mine)            # the net's pour is there: fill it again, add none
        if refill:
            layers = [n for n in items["copper"] if any(n in (z.get("layers") or []) for z in mine)]
            want_solid = arguments.get("pads") == "solid"
            ignored = [k for k in ("clearance", "layers") if arguments.get(k) is not None] \
                + (["pads"] if arguments.get("pads") == "thermal" else [])
            fallback, out = False, [{}]
            pads = "as poured"
        else:
            x0, y0, x1, y1 = box
            out = view_commands.apply("pcb", path, project_dir, [
                {"op": "add-zone", "net": net, "layers": layers, "name": net,
                 "clearance": clearance, "pads": pads,
                 "points": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}])
    import view_api_v1
    try:
        fill = view_api_v1.refill_board(project_dir, {"file": file, "report": True})
    except view_api_v1.ApiError as exc:
        return {"ok": True, "kind": "pcb", "file": file, "applied": True, "filled": False,
                "net": net, "layers": layers, "seq": (out[0] or {}).get("seq"),
                "note": "zone added but not filled (%s)" % exc.reason}
    added, tried, stale, removed_stitch = [], [], None, 0
    for _round in range(STITCH_ROUNDS if stitch else 0):
        report = fill.get("report") or {}
        if not any(_open_on(report, net)):
            break
        with edit_session.project_lock(project_dir), view_commands._LOCK:
            model = _model(path, project_dir)
            tracks, vias = _stitch_plan(project_dir, path, model, net, report,
                                        added + tried, layers)
            if not vias:
                break
            _add_copper(model, tracks, vias, "stitch-ground")
        open_before = _open_on(report, net)
        try:
            fill = view_api_v1.refill_board(project_dir, {"file": file, "report": True})
        except view_api_v1.ApiError as exc:
            added += [v["at"] for v in vias]
            stale = exc.reason or "refill failed"     # the vias are in, the fill is the old one
            break
        after = _open_on(fill.get("report") or {}, net)
        helped = after[0] < open_before[0] or after[1] < open_before[1]
        # a via the plane does not reach on the other side joins nothing: DRC names it
        idle = vias if not helped else [v for v in vias if _dangling(fill.get("report") or {}, v)]
        if idle:
            ends = {_via_key(v) for v in idle}
            _take_out(project_dir, path,
                      [t for t in tracks if tuple(round(c, _KEY) for c in t["end"]) in ends
                       or tuple(round(c, _KEY) for c in t["start"]) in ends], idle)
            removed_stitch += len(idle)
            tried += [v["at"] for v in idle]
            try:
                fill = view_api_v1.refill_board(project_dir, {"file": file, "report": True})
            except view_api_v1.ApiError as exc:
                stale = exc.reason or "refill failed"
                break
        added += [v["at"] for v in vias if v not in idle]
        if not helped:
            break
    opens, starved = _open_on(fill.get("report") or {}, net)
    ops = []
    if (starved and fallback) or (refill and want_solid):
        import netloomcore.sexpr as ks
        with edit_session.project_lock(project_dir), view_commands._LOCK:
            model = _model(path, project_dir)
            for zone in ks.children(model.tree, "zone"):
                join = ks.child(zone, "connect_pads")
                if ks.child(zone, "keepout") is not None or ks.value(zone, "name") != net:
                    continue                      # only the pour made here
                if join is None or any(isinstance(a, ks.Atom) for a in join[1:]):
                    continue
                new = ks.parse(ks.dumps(zone))
                ks.child(new, "connect_pads").insert(1, ks.atom("yes"))
                ops.append({"kind": "replace", "uuid": ks.value(zone, "uuid"), "sexpr": ks.dumps(new)})
            if ops:
                model.edit("solid-zone-pads", ops)
                pads = "solid"                    # the file says so now, whatever the refill does
        try:
            if ops:
                fill = view_api_v1.refill_board(project_dir, {"file": file, "report": True})
                opens, starved = _open_on(fill.get("report") or {}, net)
        except view_api_v1.ApiError as exc:
            stale = exc.reason or "refill failed"
    result = {"ok": True, "kind": "pcb", "file": file, "applied": True, "filled": not stale,
              "net": net, "layers": layers, "pads": pads, "fills": fill.get("fills_after"),
              "stitch_vias": len(added), "open_connections": opens,
              **({"stitch_vias_taken_out": removed_stitch} if removed_stitch else {}),
              **({"pads_note": "thermal spokes came out starved on this board, so the pads "
                               "join the pour solid"} if fallback and pads == "solid" else {}),
              "drc": fill.get("drc"),
              **({"refilled": True} if refill else {}),
              "note": "%s. The fill rewrites the board file: the "
                      % ("the %s pour was already there and is filled again" % net if refill
                         else "zone added and filled") +
                      "editor's undo does not reach back past it (%s is the copy from "
                      "before)" % fill.get("backup")}
    hints = []
    if stale:
        hints.append("the board changed after the last fill and the refill failed (%s): the "
                     "numbers here are from the fill before. Run design.refill-zones" % stale)
    if refill and ignored:
        hints.append("%s of the existing pour were not changed: remove it with "
                     "design.clear-routing and pour again to change them" % ", ".join(ignored))
    if opens:
        hints.append("%d connection(s) of %s are still open: the pour does not reach those "
                     "pads and no via fits beside them. Route them with design.autoroute "
                     "BEFORE pouring (design.clear-routing with zones first), or move parts "
                     "apart" % (opens, net))
    if starved:
        hints.append("%d pad(s) have too few thermal spokes (starved_thermal): pour again "
                     "with pads solid (design.clear-routing removes the zone, then "
                     "design.ground-plane {pads: solid})" % starved)
    if hints:
        result["next"] = hints
    return result

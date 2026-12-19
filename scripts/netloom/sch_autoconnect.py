"""Auto-connect: which pins of the selected schematic parts belong together.

One place owns the rules (which parts count, name matching, rails, UART
crossing, wire / label / power decision, wire path, label text, proposal
ids). The preview request returns `propose()`; the apply command recomputes
it and looks the chosen ids up, so the two cannot disagree. `propose` is
read-only; `edit_ops` turns the chosen proposals into one op list for the
schematic model.
"""

import hashlib
import math
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from netloomcore import geom  # noqa: E402
from netloomcore.schematic import document as sch_document  # noqa: E402
from netloomcore.schematic import load as sch_load  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
import sch_model  # noqa: E402

GRID = 1.27
WIRE_MAX = 20 * GRID            # signal pairs closer than this get a wire
RAILS = {"GND", "VSS", "VCC", "VDD", "VIN", "VBAT", "VBUS", "3V3", "+3V3", "5V", "+5V"}
ALIASES = {"TXD": "TX", "RXD": "RX", "SCLK": "SCK"}
EPS = 1e-6
GROUND = {"GND", "VSS"}         # these power symbols point down, every other rail up
MAX_OUT = 16                    # longest stub straight out of a pin, in grid steps
MAX_SIDE = 6                    # longest sideways leg of a bent stub, in grid steps
SEARCH_RADIUS = 60.0            # items farther from the pin than this are not in the way
CHAR_WIDTH = 0.6                # approximate text width = characters * font size * this
LABEL_SIZE = 1.27
OVERLAP_TOL = 0.01
LABEL_ROT = {(1, 0): 0.0, (0, -1): 90.0, (-1, 0): 180.0, (0, 1): 270.0}   # text runs away from the anchor
DIR_NAMES = {(-1, 0): "left", (1, 0): "right", (0, -1): "up", (0, 1): "down"}


class AutoConnectError(ValueError):
    pass


def normalise(name):
    """Case and separator insensitive: 'I2C_SDA' == 'i2c-sda' == 'I2C SDA'."""
    name = (name or "").strip().upper()
    return re.sub(r"(?<=[A-Z0-9])[\s_\-]+(?=[A-Z0-9])", "_", name)


def _natural(text):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text or "")]


def _usable(name):
    return normalise(name) not in ("", "~", "NC")


def _pin(sym, pin):
    return {"uuid": sym["uuid"], "part": sym["ref"], "number": pin["number"],
            "name": pin["name"], "at": list(pin["at"])}


def _match(a, b):
    """Normalised shared name when the pair belongs together, else None."""
    na = ALIASES.get(normalise(a["name"]), normalise(a["name"]))
    nb = ALIASES.get(normalise(b["name"]), normalise(b["name"]))
    if {na, nb} == {"TX", "RX"}:
        return "TX/RX"
    if na == nb and na not in ("TX", "RX"):
        return na
    return None


def _path(a, b):
    ax, ay = a["at"]
    bx, by = b["at"]
    if abs(ax - bx) < EPS or abs(ay - by) < EPS:
        return [[ax, ay], [bx, by]]
    return [[ax, ay], [bx, ay], [bx, by]]


def _touches_foreign(pts, a, b, doc):
    """Does the path hit a pin, wire end or junction of anything else?"""
    mine = {(a["uuid"], a["number"]), (b["uuid"], b["number"])}
    foreign = [tuple(p["at"]) for s in doc["symbols"] for p in s["pins"]
               if (s["uuid"], p["number"]) not in mine]
    foreign += [tuple(w["pts"][0]) for w in doc["wires"]] + [tuple(w["pts"][-1]) for w in doc["wires"]]
    foreign += [tuple(j["at"]) for j in doc["junctions"]]
    return any(geom.on_segment(f, s, e) for f in foreign for s, e in zip(pts, pts[1:]))


def _proposal(a, b, shared, doc):
    rail = normalise(a["name"]) in RAILS and normalise(b["name"]) in RAILS
    out = {"a": a, "b": b}
    if rail:
        out.update(kind="power", power=a["name"].strip())
    else:
        close = abs(a["at"][0] - b["at"][0]) + abs(a["at"][1] - b["at"][1]) <= WIRE_MAX + EPS
        pts = _path(a, b)
        if close and not _touches_foreign(pts, a, b, doc):
            out.update(kind="wire", wire=pts)
        else:
            if shared == "TX/RX":
                tx = a if ALIASES.get(normalise(a["name"]), normalise(a["name"])) == "TX" else b
                text = "%s_TX" % tx["part"]
            else:
                text = a["name"].strip()
            out.update(kind="label", label=text)
    key = "%s|%s:%s|%s:%s" % (out["kind"], a["uuid"], a["number"], b["uuid"], b["number"])
    out["id"] = hashlib.sha1(key.encode()).hexdigest()[:12]
    return out


# ---- placement: where each label / power symbol sits ---------------------- #

def _text_box(text, at, angle, size, jh="left", jv="center"):
    """Approximate extent (x0, y0, x1, y1) of a text, from its length and font size."""
    w, h = max(len(text), 1) * size * CHAR_WIDTH, size
    x, y = at
    if angle % 180 == 0:
        xs = {"left": (x, x + w), "right": (x - w, x)}.get(jh, (x - w / 2, x + w / 2))
        ys = {"top": (y, y + h), "bottom": (y - h, y)}.get(jv, (y - h / 2, y + h / 2))
    else:
        ys = {"left": (y - w, y), "right": (y, y + w)}.get(jh, (y - w / 2, y + w / 2))
        xs = {"top": (x, x + h), "bottom": (x - h, x)}.get(jv, (x - h / 2, x + h / 2))
    return (xs[0], ys[0], xs[1], ys[1])


def _label_box(text, at, rot):
    return _text_box(text, at, rot, LABEL_SIZE, "left" if rot in (0, 90) else "right")


def _hit(a, b):
    t = OVERLAP_TOL
    return a[0] < b[2] - t and b[0] < a[2] - t and a[1] < b[3] - t and b[1] < a[3] - t


def _area(a, b):
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _segment_box(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def _outward(sym, pin):
    """Unit step pointing from the pin away from its symbol's body."""
    dx, dy = pin["at"][0] - pin["end"][0], pin["at"][1] - pin["end"][1]
    if math.hypot(dx, dy) < EPS:        # zero-length pin: out through the nearest edge of the body
        x0, y0, x1, y1 = sym["bbox"]
        x, y = pin["at"]
        dx, dy = min((x - x0, (-1, 0)), (x1 - x, (1, 0)), (y - y0, (0, -1)), (y1 - y, (0, 1)))[1]
    if abs(dx) >= abs(dy):
        return (1 if dx > 0 else -1, 0)
    return (0, 1 if dy > 0 else -1)


class _Board:
    """What a new label or power symbol must keep clear of: boxes of texts,
    bodies and wires, and the points and wires a stub must not touch."""

    def __init__(self, doc, wire_paths):
        self.boxes, self.points, self.segments = [], [], []
        for s in doc["symbols"]:
            self.boxes.append(tuple(s["bbox"]))
            self.boxes += [_text_box(t["text"], t["at"], t["angle"], t["size"], t["jh"], t["jv"])
                           for t in s["pin_texts"]]
            self.boxes += [_text_box(f["text"], f["at"], f["angle"], f["size"], f["jh"], f["jv"])
                           for f in s["fields"] if not f["hidden"] and f["text"]]
            self.points += [((s["uuid"], p["number"]), tuple(p["at"])) for p in s["pins"]]
        for lb in doc["labels"]:
            self.boxes.append(_text_box(lb["text"], lb["at"], lb["spin"], lb["size"],
                                        "left" if lb["spin"] in (0, 90) else "right"))
            self.points.append((None, tuple(lb["at"])))
        self.boxes += [_text_box(t["text"], t["at"], t["angle"], t["size"], t["jh"], t["jv"]) for t in doc["texts"]]
        self.points += [(None, tuple(j["at"])) for j in doc["junctions"]]
        for pts in [w["pts"] for w in doc["wires"]] + wire_paths:
            self.points += [(None, tuple(q)) for q in pts]
            self.segments += list(zip(pts, pts[1:]))
        self.boxes += [_segment_box(a, b) for a, b in self.segments]

    def add(self, boxes, stub, anchor):
        self.boxes += boxes + [_segment_box(a, b) for a, b in zip(stub, stub[1:])]
        self.segments += list(zip(stub, stub[1:]))
        self.points += [(None, tuple(q)) for q in stub] + [(None, tuple(anchor))]

    def near(self, at):
        """Boxes, points and segments within reach of a pin at `at`."""
        r = SEARCH_RADIUS
        view = (at[0] - r, at[1] - r, at[0] + r, at[1] + r)
        return ([b for b in self.boxes if _hit(b, view)],
                [q for q in self.points if view[0] <= q[1][0] <= view[2] and view[1] <= q[1][1] <= view[3]],
                [sg for sg in self.segments if _hit(_segment_box(*sg), view)])


def _stub_is_clear(pts, own, points, segments):
    """A stub must not run over or end on a pin, wire end, junction or wire of
    anything else: that would join another net."""
    for a, b in zip(pts, pts[1:]):
        if any(key != own and q != tuple(pts[0]) and geom.on_segment(q, a, b) for key, q in points):
            return False
    return not any(geom.on_segment(q, a, b) for q in pts[1:] for a, b in segments)


def _candidates(at, out):
    """Stub polylines from the pin, shortest first, each with the direction its
    last leg runs: none, straight out, then out and sideways."""
    x, y = at
    found = [([[x, y]], out)]
    for k in range(1, MAX_OUT + 1):
        far = [round(x + out[0] * k * GRID, 4), round(y + out[1] * k * GRID, 4)]
        found.append(([[x, y], far], out))
        if k > MAX_OUT // 2:
            continue
        for side in ((-out[1], out[0]), (out[1], -out[0])):
            for j in range(1, MAX_SIDE + 1):
                end = [round(far[0] + side[0] * j * GRID, 4), round(far[1] + side[1] * j * GRID, 4)]
                found.append(([[x, y], far, end], side))
    found.sort(key=lambda c: (sum(abs(b[0] - a[0]) + abs(b[1] - a[1]) for a, b in zip(c[0], c[0][1:])),
                              len(c[0])))
    return found


def _glyph_hangs_down(lib):
    """Does the library glyph reach below its pin at rotation 0? None when it has no outline."""
    pin_y = sch_load.load_lib_symbol(lib).pins[0].at[1]
    ys = []

    def walk(node):
        for kid in node:
            if not isinstance(kid, ks.Node) or kid.head in ("pin", "property"):
                continue
            if kid.head in ("xy", "start", "end", "mid", "center"):
                nums = [a.text for a in kid[1:] if isinstance(a, ks.Atom)]
                if len(nums) >= 2:
                    ys.append(float(nums[1]))
            walk(kid)
    walk(lib)
    if not ys:
        return None
    return pin_y - min(ys) >= max(ys) - pin_y


def _power_rot(lib, down):
    """0 when the library glyph already points the wanted way, else 180."""
    hangs = _glyph_hangs_down(lib)
    return 0.0 if hangs is None or hangs == down else 180.0


def _pin_offset(lib, rot):
    """Where the symbol's pin sits relative to its origin once rotated."""
    pin = sch_load.load_lib_symbol(lib).pins[0]
    return geom.apply(geom.symbol_matrix(rot, None), geom.lib_to_local(pin.at))


def _power_boxes(name, at, down, rot):
    """Glyph and Value text of a power symbol (rotated by `rot`) whose pin sits at `at`."""
    lib = sch_model.power_lib_symbol(name)
    off = _pin_offset(lib, rot)
    x, y = at
    boxes = [(x - GRID, y if down else y - 2 * GRID, x + GRID, y + 2 * GRID if down else y)]
    value = sch_model.power_fields(lib, [0.0, 0.0], rot).get("Value")
    if value and not value["hide"]:
        boxes.append(_text_box(name, [x + value["at"][0] - off[0], y + value["at"][1] - off[1]], 0,
                               LABEL_SIZE, (value["justify"] or ["center"])[0]))
    return boxes


def _place_pin(sym, pin, item, board):
    """Placement of one pin's label (item = its text) or power symbol
    (item = (name, points down)): the first candidate that overlaps nothing,
    else the least-overlapping one, else the pin end itself."""
    out = _outward(sym, pin)
    at = list(pin["at"])
    own = (pin["uuid"], pin["number"])
    boxes_near, points_near, segments_near = board.near(at)
    power = isinstance(item, tuple)
    natural = ((0, 1) if item[1] else (0, -1)) if power else None
    rot = _power_rot(sch_model.power_lib_symbol(item[0]), item[1]) if power else None
    best = None
    for pts, leg in _candidates(at, out):
        if power and (leg == (-natural[0], -natural[1]) or (len(pts) == 1 and out != natural)):
            continue                    # the wire would run through the glyph / pin faces away
        if len(pts) > 1 and not _stub_is_clear(pts, own, points_near, segments_near):
            continue
        shapes = _power_boxes(item[0], pts[-1], item[1], rot) if power else [_label_box(item, pts[-1], LABEL_ROT[leg])]
        probe = shapes + [_segment_box(a, b) for a, b in zip(pts, pts[1:])]
        score = sum(1 + _area(b, o) for b in probe for o in boxes_near if _hit(b, o))
        if best is None or score < best[0]:
            best = (score, pts, leg, shapes)
        if score == 0:
            break
    if best is None:
        leg = natural if power else out
        best = (0, [at], leg, _power_boxes(item[0], at, item[1], rot) if power else [_label_box(item, at, LABEL_ROT[out])])
    _, pts, leg, shapes = best
    stub = pts if len(pts) > 1 else []
    board.add(shapes, stub, pts[-1])
    return {"at": list(pts[-1]), "rot": rot if power else LABEL_ROT[leg],
            "dir": DIR_NAMES[natural if power else leg], "stub": [list(q) for q in stub]}


def _place(proposals, doc):
    """Give every label / power proposal a "placement" {"a": ..., "b": ...}.
    Labels are placed first, then power symbols, each in proposal order, so the
    result depends on the document and the proposals alone, never on which of
    them get applied."""
    pins = {(s["uuid"], p["number"]): (s, p) for s in doc["symbols"] for p in s["pins"]}
    board = _Board(doc, [p["wire"] for p in proposals if p["kind"] == "wire"])
    done = {}
    for kind in ("label", "power"):
        for prop in (p for p in proposals if p["kind"] == kind):
            item = prop["label"] if kind == "label" else (prop["power"], prop["power"].upper() in GROUND)
            for end in ("a", "b"):
                key = (prop[end]["uuid"], prop[end]["number"])
                if key + (kind,) not in done:
                    sym, raw = pins[key]
                    done[key + (kind,)] = _place_pin(sym, dict(raw, uuid=key[0]), item, board)
            prop["placement"] = {end: done[(prop[end]["uuid"], prop[end]["number"], kind)] for end in ("a", "b")}


def propose(path, uuids):
    """{"proposals": [...], "reason": str | None} for the selected symbols."""
    doc, _ = sch_document.load_document(path)
    by_uuid = {s["uuid"]: s for s in doc["symbols"]}
    chosen = []
    for u in uuids:
        if u not in by_uuid:
            raise AutoConnectError("no symbol %s in this schematic" % u)
        sym = by_uuid[u]
        if not sym["power"] and not sym["ref"].startswith("#") and sym not in chosen:
            chosen.append(sym)
    if len({s["ref"] for s in chosen}) < 2:
        return {"proposals": [], "reason": "Select at least two parts to auto-connect."}

    no_connects = {geom.key(n["at"]) for n in doc["no_connects"]}
    pins = [(_pin(s, p), p.get("net")) for s in chosen for p in s["pins"]
            if _usable(p["name"]) and geom.key(p["at"]) not in no_connects]
    pins.sort(key=lambda t: (_natural(t[0]["part"]), _natural(t[0]["number"]), t[0]["uuid"]))
    proposals = []
    for i, (a, na) in enumerate(pins):
        for b, nb in pins[i + 1:]:
            if a["part"] == b["part"] or (na is not None and na == nb):
                continue
            shared = _match(a, b)
            if shared:
                proposals.append(_proposal(a, b, shared, doc))
    if not proposals:
        return {"proposals": [], "reason": "No pin names match between the selected parts."}
    _place(proposals, doc)
    return {"proposals": proposals, "reason": None}


def edit_ops(m, proposals):
    """Ledger ops writing the proposals: wires, local labels, power symbols.

    A pin gets at most one label or power symbol however many proposals
    use it. Power symbols bring their library entry along as an op, so one
    undo takes it out again."""
    ops, wires, labels, symbols, seen_libs = [], [], [], [], set()
    marked = set()
    used = {m._prop(node, "Reference") for node in ks.children(m.tree, "symbol")}
    n = 0
    for p in proposals:
        if p["kind"] == "wire":
            wires += [{"kind": "wire", "points": [list(a), list(b)]}
                      for a, b in zip(p["wire"], p["wire"][1:]) if list(a) != list(b)]
            continue
        for pin in (p["a"], p["b"]):
            at = (pin["uuid"], pin["number"])
            if at in marked:
                continue
            marked.add(at)
            place = p["placement"]["a" if pin is p["a"] else "b"]
            x, y = place["at"]
            wires += [{"kind": "wire", "points": [list(a), list(b)]}
                      for a, b in zip(place["stub"], place["stub"][1:])]
            if p["kind"] == "label":
                labels.append({"kind": "label", "label_kind": "local", "shape": None,
                               "text": p["label"], "at": [x, y, place["rot"]]})
                continue
            name = p["power"]
            lib = sch_model.power_lib_symbol(name, m.project)
            if name not in seen_libs:
                seen_libs.add(name)
                ops.append({"kind": "add-lib-symbol", "sexpr": ks.dumps(lib)})
            while True:
                n += 1
                ref = "#PWR%02d" % n
                if ref not in used:
                    break
            used.add(ref)
            off = _pin_offset(lib, place["rot"])     # the symbol's own pin lands on the anchor
            x, y = round(x - off[0], 4), round(y - off[1], 4)
            symbols.append({"kind": "symbol", "lib_id": "power:%s" % name, "at": [x, y, place["rot"]],
                            "reference": ref, "value": name,
                            "properties": {"Reference": ref, "Value": name},
                            "pins": sch_model.pin_numbers(lib), "unit": 1,
                            "fields": sch_model.power_fields(lib, [x, y], place["rot"])})
    for kind, key, items in (("add-wires", "wires", wires), ("add-labels", "labels", labels),
                             ("add-symbols", "symbols", symbols)):
        if items:
            ops.append({"kind": kind, key: items})
    return ops

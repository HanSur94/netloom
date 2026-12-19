"""Clustering for the PDF spike: group page graphics into symbols around designator texts.

Pure Python, no pdfplumber and no KiCad. It works on plain dicts so it can be tested with
hand-built input. Coordinates are page coordinates with y growing downwards (pdfplumber's
`top`/`bottom`).

  word  - {"text", "x0", "x1", "top", "bottom"}
  rect  - {"x0", "x1", "top", "bottom"}            (a drawn box: a symbol body)
  line  - {"x1", "y1", "x2", "y2"}                  (a straight segment)
"""

import re

# KiCad-style reference designators: a known prefix, digits, an optional unit letter
# (R1, C3, U2, U1A, SW12). Values (10k, 100nF), net names (GND, +3V3) and part names
# (LM358) do not match.
DESIGNATOR = re.compile(r"^(?:[RCLDQUJPKSFTYXH]|SW|TP|LED|IC|FB|RV|BT)\d+[A-Z]?$")

MAX_ATTACH = 15.0      # pt: furthest a designator may sit from the body it belongs to
MAX_POWER_PART = 15.0  # pt: longest stem / bar of a power symbol
MAX_NET_GAP = 14.0     # pt: furthest a net-name text may sit from a power bar
EDGE_TOL = 1.0         # pt: a wire end this close to a body edge is a pin


def is_designator(text):
    return bool(DESIGNATOR.match(text))


def _gap(a, b):
    """Distance between two boxes with x0/x1/top/bottom (0 when they overlap)."""
    dx = max(a["x0"] - b["x1"], b["x0"] - a["x1"], 0)
    dy = max(a["top"] - b["bottom"], b["top"] - a["bottom"], 0)
    return (dx * dx + dy * dy) ** 0.5


def _length(line):
    return ((line["x2"] - line["x1"]) ** 2 + (line["y2"] - line["y1"]) ** 2) ** 0.5


def _is_h(line):
    return line["y1"] == line["y2"]


def _is_v(line):
    return line["x1"] == line["x2"]


def find_power_glyphs(lines, words):
    """Power symbols: a short bar with a short stem ending at its middle, and a net-name text.

    Returns (glyphs, used) with glyphs = [{"net", "x", "top"}] and used = indices of the
    lines that belong to a power symbol (they are not wires).
    """
    glyphs, used = [], set()
    names = [w for w in words if not is_designator(w["text"])]
    for i, bar in enumerate(lines):
        if i in used or not _is_h(bar) or _length(bar) > MAX_POWER_PART:
            continue
        mid = ((bar["x1"] + bar["x2"]) / 2, bar["y1"])
        stem = next((j for j, s in enumerate(lines)
                     if j not in used and j != i and _is_v(s) and _length(s) <= MAX_POWER_PART
                     and abs(s["x1"] - mid[0]) < 0.5
                     and min(abs(s["y1"] - mid[1]), abs(s["y2"] - mid[1])) < 0.5), None)
        if stem is None:
            continue
        box = {"x0": mid[0], "x1": mid[0], "top": mid[1], "bottom": mid[1]}
        near = min(names, key=lambda w: _gap(box, w), default=None)
        if near is None or _gap(box, near) > MAX_NET_GAP:
            continue
        used.update((i, stem))
        glyphs.append({"net": near["text"], "x": mid[0], "top": mid[1]})
    return glyphs, used


def _pins(rect, wires):
    """Distinct wire ends lying on the edge of a body rectangle."""
    ends = set()
    for w in wires:
        for x, y in ((w["x1"], w["y1"]), (w["x2"], w["y2"])):
            inside_x = rect["x0"] - EDGE_TOL <= x <= rect["x1"] + EDGE_TOL
            inside_y = rect["top"] - EDGE_TOL <= y <= rect["bottom"] + EDGE_TOL
            on_edge = (min(abs(x - rect["x0"]), abs(x - rect["x1"])) <= EDGE_TOL
                       or min(abs(y - rect["top"]), abs(y - rect["bottom"])) <= EDGE_TOL)
            if inside_x and inside_y and on_edge:
                ends.add((round(x, 1), round(y, 1)))
    return len(ends)


def cluster(words, rects, lines):
    """Form symbols. Returns {"symbols": [...], "texts": [...], "wires": n}.

    Each designator text attaches to the nearest body rectangle within MAX_ATTACH; a body
    with several texts is one (merged) symbol, a text without a body is a symbol of its own,
    a body without a text is a symbol without reference. Power glyphs are symbols with a net.
    Symbol: {"id", "texts", "net", "bbox", "aspect", "pins"}; aspect/pins are None when no body.
    """
    texts = [w for w in words if is_designator(w["text"])]
    glyphs, used = find_power_glyphs(lines, words)
    wires = [ln for i, ln in enumerate(lines) if i not in used]

    owners = {}  # rect index -> designator words
    loose = []
    for w in texts:
        best = min(range(len(rects)), key=lambda i: _gap(w, rects[i]), default=None)
        if best is not None and _gap(w, rects[best]) <= MAX_ATTACH:
            owners.setdefault(best, []).append(w)
        else:
            loose.append(w)

    symbols = []
    for i, r in enumerate(rects):
        attached = sorted(owners.get(i, []), key=lambda w: (w["x0"], w["top"]))
        width, height = r["x1"] - r["x0"], r["bottom"] - r["top"]
        symbols.append({
            "texts": [w["text"] for w in attached], "net": None,
            "bbox": [r["x0"], r["top"], r["x1"], r["bottom"]],
            "aspect": min(width, height) / max(width, height) if max(width, height) else None,
            "pins": _pins(r, wires)})
    for w in loose:
        symbols.append({"texts": [w["text"]], "net": None, "bbox": None, "aspect": None, "pins": None})
    for g in glyphs:
        symbols.append({"texts": [], "net": g["net"], "bbox": None, "aspect": None, "pins": None})
    symbols.sort(key=lambda s: (s["bbox"] is None, s["bbox"] or [0, 0], s["net"] or ""))
    for n, s in enumerate(symbols, 1):
        s["id"] = "S%d" % n
    return {"symbols": symbols, "texts": [w["text"] for w in texts], "wires": len(wires)}

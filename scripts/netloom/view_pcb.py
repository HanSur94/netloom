"""view.pcb: the agent looks at the board.

`plan(doc, args, selection)` works on the board document of netloomcore.board
(no kicad-cli): the region in mm, the layers, the caption and what to highlight.
`svg(doc, doc_plan)` draws the chosen layers straight from the parsed board
(every element carries `data-layer`, copper also `data-net`), cropped to the
region by the viewBox; `view(path, args)` rasterises that to a PNG.
"""

import html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common  # noqa: E402
import kicad_render  # noqa: E402
import view_common  # noqa: E402
from view_common import ViewError  # noqa: E402

ACCENT = "#e6007e"            # highlighted copper
MUTED = "#8a8f98"             # other copper while something is highlighted
MUTED_OPACITY = 0.45
BACKGROUND = "#10131a"
AIRWIRE = "#ffffff"
PAD_MARGIN = 2.0              # mm of room around the board in the "whole board" view
FALLBACK_COLOR = "#9aa0a8"
MARKER = "#ffb000"            # DRC violation markers
MARKER_RADIUS = 0.8           # mm

# friendly layer name -> KiCad layers; raw KiCad names are accepted as well
FRIENDLY_LAYERS = {
    "front copper": ["F.Cu"],
    "back copper": ["B.Cu"],
    "silkscreen front": ["F.SilkS"],
    "silkscreen back": ["B.SilkS"],
    "silkscreen": ["F.SilkS", "B.SilkS"],
    "board outline": ["Edge.Cuts"],
    "courtyard": ["F.CrtYd", "B.CrtYd"],
    "inner copper": [],        # the board's In1.Cu.. (none on a 2-layer board)
    "all copper": [],          # every copper layer of the board
}
# used when `layers` is omitted: both copper layers, both silkscreens, the outline
DEFAULT_LAYERS = ["front copper", "back copper", "silkscreen", "board outline"]
# bottom to top
_ORDER = ["B.Cu", "F.Cu", "B.CrtYd", "F.CrtYd", "B.SilkS", "F.SilkS", "Edge.Cuts"]


# ---- the last run.kicad_drc report ------------------------------------------ #

def drc_report_path(project_dir, board_path):
    """where run.kicad_drc keeps the last report of this board"""
    rel = os.path.relpath(os.path.abspath(board_path), os.path.abspath(project_dir))
    return os.path.join(project_dir, ".netloom", "drc",
                        rel.replace(os.sep, "__").replace("/", "__") + ".json")


def save_drc_report(project_dir, board_path, report):
    path = drc_report_path(project_dir, board_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(report, fh)
    os.replace(tmp, path)


def load_drc_report(project_dir, board_path):
    """-> {"violations": [...], "stale": bool} or None when none is stored"""
    path = drc_report_path(project_dir, board_path)
    try:
        with open(path, encoding="utf-8") as fh:
            report = json.load(fh)
        stale = os.path.getmtime(path) < os.path.getmtime(board_path)
    except (OSError, ValueError):
        return None
    if not isinstance(report, dict):
        return None
    return {"violations": report.get("violations") or [], "stale": stale}


def _position(violation):
    pos = violation.get("position")
    if isinstance(pos, dict):
        try:
            return float(pos["x"]), float(pos["y"])
        except (KeyError, TypeError, ValueError):
            return None
    return None


def drc_markers(drc, box):
    """-> (positions inside box, count outside box, count without a position)"""
    inside, outside, nopos = [], 0, 0
    for v in drc["violations"]:
        pos = _position(v) if isinstance(v, dict) else None
        if pos is None:
            nopos += 1
        elif box[0] <= pos[0] <= box[2] and box[1] <= pos[1] <= box[3]:
            inside.append(pos)
        else:
            outside += 1
    return inside, outside, nopos


def _norm(name):
    return re.sub(r"[\s_\-]+", " ", name.strip().lower())


def _aliases(doc):
    """{raw name or its alias -> canonical layer name} of this board"""
    out = {}
    for lay in doc.get("layers") or []:
        out[lay["name"]] = lay["name"]
        if lay.get("user"):
            out.setdefault(lay["user"], lay["name"])
    return out


def resolve_layers(value, doc):
    """layers argument -> list of KiCad layer names in drawing order"""
    if value is None:
        value = DEFAULT_LAYERS
    if isinstance(value, str):
        value = [v for v in value.split(",") if v.strip()]
    if not isinstance(value, (list, tuple)) or not value or not all(
            isinstance(v, str) and v.strip() for v in value):
        raise ViewError("layers must be a list of layer names; friendly names: %s "
                        "(raw KiCad layer names such as F.Cu are accepted too)"
                        % ", ".join(FRIENDLY_LAYERS))
    known = _aliases(doc)
    out = []
    for item in value:
        key = _norm(item)
        if key == "inner copper":
            names = [c for c in doc.get("copper") or [] if c.startswith("In")]
            if not names:
                raise ViewError("this board has no inner copper layers (it has: %s)"
                                % ", ".join(doc.get("copper") or ["F.Cu", "B.Cu"]))
        elif key == "all copper":
            names = list(doc.get("copper") or ["F.Cu", "B.Cu"])
        elif key in FRIENDLY_LAYERS:
            names = FRIENDLY_LAYERS[key]
        elif item.strip() in known:
            names = [known[item.strip()]]
        else:
            raise ViewError("unknown layer %r; friendly names: %s (raw KiCad layer "
                            "names such as F.Cu or In1.Cu are accepted too)"
                            % (item, ", ".join(FRIENDLY_LAYERS)))
        for name in names:
            if name not in out:
                out.append(name)
    return sorted(out, key=lambda n: (_ORDER.index(n) if n in _ORDER else -1,
                                      _inner_rank(n)))


def _inner_rank(name):
    m = re.fullmatch(r"In(\d+)\.Cu", name)
    return -int(m.group(1)) if m else 0


def _box(points, pad=0.0):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def geometry(doc):
    """boxes (mm) of the board, the references, the pads and the nets"""
    bbox = doc.get("outline_bbox") or doc["bbox"]
    board = (bbox[0] - PAD_MARGIN, bbox[1] - PAD_MARGIN,
             bbox[2] + PAD_MARGIN, bbox[3] + PAD_MARGIN)
    refs, pins, net_pts = {}, {}, {}
    for fp in doc["footprints"]:
        refs[fp["ref"]] = tuple(fp["bbox"])
        for pad in fp["pads"]:
            half = max(pad["size"]) / 2
            pins["%s.%s" % (fp["ref"], pad["number"])] = _box([pad["at"]], half)
            if pad["net"]:
                net_pts.setdefault(pad["net"], []).append(
                    ((pad["at"][0] - half, pad["at"][1] - half),
                     (pad["at"][0] + half, pad["at"][1] + half)))
    for t in doc["tracks"]:
        if t["net"]:
            net_pts.setdefault(t["net"], []).append((tuple(t["a"]), tuple(t["b"])))
    for v in doc["vias"]:
        if v["net"]:
            r = v["d"] / 2
            net_pts[v["net"]] = net_pts.get(v["net"], []) + [
                ((v["at"][0] - r, v["at"][1] - r), (v["at"][0] + r, v["at"][1] + r))]
    nets = {name: _box([p for pair in pts for p in pair], 0.6)
            for name, pts in net_pts.items()}
    limits = _union([board] + [(b[0] - PAD_MARGIN, b[1] - PAD_MARGIN,
                                b[2] + PAD_MARGIN, b[3] + PAD_MARGIN) for b in refs.values()])
    return {"sheet": board, "limits": limits, "name": doc.get("file") or "board", "refs": refs,
            "pins": pins, "nets": nets, "noun": "board"}


def _highlight(names, doc):
    """-> {"nets": set, "pads": set of "REF.PIN"} to draw in the accent colour"""
    refs = {fp["ref"]: fp for fp in doc["footprints"]}
    pads = {"%s.%s" % (fp["ref"], p["number"]) for fp in doc["footprints"]
            for p in fp["pads"]}
    nets = set(doc["nets"])
    out = {"nets": set(), "pads": set()}
    for name in names:
        name = name.strip()
        if name in pads:
            out["pads"].add(name)
        elif name in refs:
            out["pads"].update("%s.%s" % (name, p["number"]) for p in refs[name]["pads"])
        elif name in nets:
            out["nets"].add(name)
        else:
            raise ViewError("cannot highlight %s: no such reference, pad or net "
                            "on this board" % name)
    return out


def plan(doc, args, selection=None, drc=None):
    """the whole view without rendering -> dict(args, region, layers, caption,
    highlight, ratsnest, markers); ViewError for a bad argument or an unknown
    name. `drc` is the stored report (load_drc_report), needed when args["drc"]."""
    args = args or {}
    parsed = view_common.parse_view_args(args)
    layers = resolve_layers(args.get("layers"), doc)
    geo = geometry(doc)
    spec = parsed["region"]
    if spec["kind"] == "ref" and spec["name"] not in geo["refs"] \
            and spec["name"] in geo["nets"]:          # a net such as VCC5 looks like a reference
        spec = {"kind": "net", "name": spec["name"]}
    region = view_common.resolve_region(spec, parsed["margin"], geo, selection)
    ratsnest = args.get("ratsnest")
    if ratsnest is not None and not isinstance(ratsnest, bool):
        raise ViewError("ratsnest must be true or false, got %r" % (ratsnest,))
    want_drc = args.get("drc")
    if want_drc is not None and not isinstance(want_drc, bool):
        raise ViewError("drc must be true or false, got %r" % (want_drc,))
    caption = "%s; layers %s" % (
        view_common.caption("pcb", geo["name"], region, parsed["zoom"]),
        ", ".join(layers))
    markers, drc_info = [], None
    if want_drc:
        if drc is None:
            raise ViewError("no DRC report stored for this board: run "
                            "run.kicad_drc first, then call view.pcb with drc true")
        markers, outside, nopos = drc_markers(drc, region.box)
        drc_info = {"markers": len(markers), "outside_region": outside,
                    "without_position": nopos, "stale": drc["stale"]}
        caption += "; %d DRC markers" % len(markers)
        if outside:
            caption += " (%d more outside the region)" % outside
        if nopos:
            caption += "; %d violations without a position not drawn" % nopos
        if drc["stale"]:
            caption += "; the DRC report is older than the board and may be stale"
    return {"drc": drc_info, "markers": markers, "args": parsed,
            "region": region, "layers": layers, "caption": caption,
            "highlight": _highlight(parsed["highlight"], doc),
            "ratsnest": bool(ratsnest)}


# ---- drawing ---------------------------------------------------------------- #

def _g(v):
    return "%.4f" % v


def _color(doc, layer):
    for lay in doc["layers"]:
        if lay["name"] == layer:
            return lay["color"]
    return FALLBACK_COLOR


def _pts(points):
    return " ".join("%s,%s" % (_g(p[0]), _g(p[1])) for p in points)


class _Canvas:
    def __init__(self, doc, doc_plan):
        self.doc = doc
        self.layers = doc_plan["layers"]
        self.names = set(self.layers)
        self.alias = _aliases(doc)
        hl = doc_plan["highlight"]
        self.hl_nets, self.hl_pads = hl["nets"], hl["pads"]
        self.lit = bool(self.hl_nets or self.hl_pads)
        self.out = {layer: [] for layer in self.layers}

    def layer_of(self, name):
        name = self.alias.get(name, name)
        return name if name in self.names else None

    def copper_style(self, layer, net, pad_id=None):
        """fill colour and attributes of a piece of copper"""
        attrs = 'data-layer="%s" data-net="%s"' % (layer, html.escape(net or "", True))
        if not self.lit:
            return _color(self.doc, layer), attrs, ""
        if net in self.hl_nets or pad_id in self.hl_pads:
            return ACCENT, attrs + ' data-highlight="1"', ""
        return MUTED, attrs + ' data-muted="1"', ' opacity="%s"' % MUTED_OPACITY

    def add(self, layer, element):
        self.out[layer].append(element)

    def pad(self, fp, pad):
        pad_id = "%s.%s" % (fp["ref"], pad["number"])
        for layer in self.layers:
            if not layer.endswith(".Cu"):
                continue
            if layer not in pad["layers"] and "*.Cu" not in pad["layers"]:
                continue
            color, attrs, extra = self.copper_style(layer, pad["net"], pad_id)
            attrs += ' data-kind="pad" data-pad="%s"' % html.escape(pad_id, True)
            if pad["circle"]:
                (cx, cy), r = pad["circle"]
                self.add(layer, '<circle %s cx="%s" cy="%s" r="%s" fill="%s"%s/>'
                         % (attrs, _g(cx), _g(cy), _g(r), color, extra))
            else:
                for poly in pad["polys"]:
                    self.add(layer, '<polygon %s points="%s" fill="%s"%s/>'
                             % (attrs, _pts(poly), color, extra))

    def track(self, t):
        layer = self.layer_of(t["layer"])
        if layer is None or not layer.endswith(".Cu"):
            return
        color, attrs, extra = self.copper_style(layer, t["net"])
        pts = t["pts"] if t["t"] == "arc" else [t["a"], t["b"]]
        self.add(layer, '<polyline %s data-kind="track" points="%s" fill="none" '
                 'stroke="%s" stroke-width="%s" stroke-linecap="round" '
                 'stroke-linejoin="round"%s/>' % (attrs, _pts(pts), color, _g(t["w"]), extra))

    def via(self, v):
        for layer in self.layers:
            if not layer.endswith(".Cu") or layer not in v["layers"]:
                continue
            color, attrs, extra = self.copper_style(layer, v["net"])
            self.add(layer, '<circle %s data-kind="via" cx="%s" cy="%s" r="%s" '
                     'fill="%s"%s/>' % (attrs, _g(v["at"][0]), _g(v["at"][1]),
                                        _g(v["d"] / 2), color, extra))

    def zone(self, z):
        for fill in z["fills"]:
            layer = self.layer_of(fill["layer"])
            if layer is None or not layer.endswith(".Cu"):
                continue
            color, attrs, extra = self.copper_style(layer, z["net"])
            self.add(layer, '<polygon %s data-kind="zone" points="%s" fill="%s" '
                     'fill-opacity="0.5"%s/>' % (attrs, _pts(fill["pts"]), color,
                                                 extra))

    def graphic(self, g):
        layer = self.layer_of(g["layer"])
        if layer is None or layer.endswith(".Cu"):
            return
        color = _color(self.doc, layer)
        attrs = 'data-layer="%s" data-kind="graphic"' % layer
        fill = color if g["filled"] else "none"
        width = max(g["w"], 0.1)
        if g["t"] == "circle":
            self.add(layer, '<circle %s cx="%s" cy="%s" r="%s" fill="%s" stroke="%s" '
                     'stroke-width="%s"/>' % (attrs, _g(g["c"][0]), _g(g["c"][1]),
                                              _g(g["r"]), fill, color, _g(width)))
        else:
            tag = "polygon" if g["t"] == "polygon" else "polyline"
            self.add(layer, '<%s %s points="%s" fill="%s" stroke="%s" stroke-width="%s" '
                     'stroke-linecap="round" stroke-linejoin="round"/>'
                     % (tag, attrs, _pts(g["pts"]), fill if tag == "polygon" else "none",
                        color, _g(width)))

    def text(self, t):
        layer = self.layer_of(t["layer"])
        if layer is None or layer.endswith(".Cu") or not t["text"]:
            return
        x, y = t["at"]
        self.add(layer, '<text data-layer="%s" data-kind="text" x="%s" y="%s" '
                 'font-size="%s" fill="%s" text-anchor="middle" '
                 'dominant-baseline="central" transform="rotate(%s %s %s)">%s</text>'
                 % (layer, _g(x), _g(y), _g(t["size"][0] if isinstance(t["size"], (list, tuple))
                                            else t["size"]),
                    _color(self.doc, layer), _g(t["angle"] % 360), _g(x), _g(y),
                    html.escape(t["text"])))


def svg(doc, doc_plan, width=None, height=None):
    """the chosen layers of the board as SVG in mm, cropped to the region by the
    viewBox; the airwires on top when the plan asks for them"""
    box = doc_plan["region"].box
    cv = _Canvas(doc, doc_plan)
    for z in doc["zones"]:
        if not z["keepout"]:
            cv.zone(z)
    for t in doc["tracks"]:
        cv.track(t)
    for v in doc["vias"]:
        cv.via(v)
    for fp in doc["footprints"]:
        for pad in fp["pads"]:
            cv.pad(fp, pad)
        for g in fp["graphics"]:
            cv.graphic(g)
        for t in fp["texts"]:
            cv.text(t)
    for g in doc["graphics"]:
        cv.graphic(g)
    for t in doc["texts"]:
        cv.text(t)
    size = ""
    if width and height:
        size = ' width="%d" height="%d"' % (width, height)
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" version="1.1"%s '
             'viewBox="%s %s %s %s" preserveAspectRatio="none">'
             % (size, _g(box[0]), _g(box[1]), _g(box[2] - box[0]), _g(box[3] - box[1])),
             '<rect x="%s" y="%s" width="%s" height="%s" fill="%s"/>'
             % (_g(box[0]), _g(box[1]), _g(box[2] - box[0]), _g(box[3] - box[1]),
                BACKGROUND)]
    for layer in doc_plan["layers"]:
        parts.append('<g data-layer="%s">' % layer)
        parts.extend(cv.out[layer])
        parts.append("</g>")
    if doc_plan["ratsnest"]:
        parts.append('<g data-kind="ratsnest">')
        for w in doc["ratsnest"]:
            parts.append('<line data-kind="airwire" data-net="%s" x1="%s" y1="%s" '
                         'x2="%s" y2="%s" stroke="%s" stroke-width="0.12" '
                         'stroke-dasharray="0.5 0.35"/>'
                         % (html.escape(w["net"], True), _g(w["a"][0]), _g(w["a"][1]),
                            _g(w["b"][0]), _g(w["b"][1]), AIRWIRE))
        parts.append("</g>")
    if doc_plan.get("markers"):
        parts.append('<g data-kind="drc">')
        for x, y in doc_plan["markers"]:
            parts.append('<circle data-kind="drc-marker" cx="%s" cy="%s" r="%s" '
                         'fill="none" stroke="%s" stroke-width="0.2"/>'
                         '<circle data-kind="drc-marker-dot" cx="%s" cy="%s" r="0.15" '
                         'fill="%s"/>' % (_g(x), _g(y), _g(MARKER_RADIUS), MARKER,
                                          _g(x), _g(y), MARKER))
        parts.append("</g>")
    parts.append("</svg>")
    return "\n".join(parts)


def can_render():
    return kicad_render.have_rasteriser()


def render(doc, doc_plan):
    """-> PNG bytes of the planned view (needs a rasteriser, not kicad-cli)"""
    if not kicad_render.have_rasteriser():
        raise ViewError("no SVG->PNG converter found (rsvg-convert, qlmanage or "
                        "ImageMagick 'magick'); use run.render instead")
    box = doc_plan["region"].box
    args = doc_plan["args"]
    scratch = common.scratch("view-pcb")
    try:
        def draw(size):
            width, height = view_common.pixel_size(box, args["zoom"], size)
            src = os.path.join(scratch, "view.svg")
            out = os.path.join(scratch, "view.png")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write(svg(doc, doc_plan, width, height))
            if os.path.isfile(out):
                os.remove(out)
            if not kicad_render.svg_to_png(src, out, width, height):
                raise ViewError("SVG rasterization produced no PNG")
            with open(out, "rb") as fh:
                return fh.read()

        return view_common.render_within_limit(draw, args["size"])
    finally:
        common.cleanup(scratch)


def view(path, arguments, selection=None, project_dir=None):
    """the tool: a board file + view arguments -> tool result with an image;
    drc=true reads the report run.kicad_drc stored (never runs DRC itself)"""
    from netloomcore.board.document import load_document
    arguments = arguments or {}
    try:
        doc, _ = load_document(path)
        drc = None
        if arguments.get("drc") is True:
            drc = load_drc_report(project_dir or os.path.dirname(path), path)
        doc_plan = plan(doc, arguments, selection, drc)
        png = render(doc, doc_plan)
    except ViewError as exc:
        return {"ok": False, "error": str(exc)}
    extra = {"region_mm": [round(v, 3) for v in doc_plan["region"].box],
             "layers": doc_plan["layers"]}
    if doc_plan["ratsnest"]:
        extra["unrouted"] = doc["unrouted"]
    if doc_plan["drc"]:
        extra["drc"] = doc_plan["drc"]
    return view_common.image_result(png, doc_plan["caption"], **extra)

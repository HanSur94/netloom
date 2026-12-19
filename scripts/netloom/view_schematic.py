"""view.schematic: the agent looks at the schematic.

`plan(doc, args, selection)` works on the schematic geometry of
netloomcore.schematic (no kicad-cli): the region in mm, the caption, what to
highlight and the pin-end / wire-end marker positions. `view(path, args)` then
exports the sheet once with kicad-cli, crops the SVG viewBox to the region,
draws highlight and markers on top and rasterises it to a PNG.
"""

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

ACCENT = "#e6007e"            # highlighted items
PIN_END = "#0057d8"           # a pin's connection point
WIRE_END = "#d62000"          # a wire end that touches nothing
WIRE_END_OK = "#1a8a1a"       # a wire end that meets a pin, wire, junction or label
MUTE_OPACITY = 0.6            # white veil over everything not highlighted
MARKER_CAP = 40               # markers listed in the result text
EPS = 0.01                    # mm; points closer than this coincide


def _box_of(points, pad=0.0):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)


def _union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def geometry(doc):
    """boxes (mm) of the sheet, the references, the pins and the nets"""
    paper = doc["paper"]
    sheet = (0.0, 0.0, float(paper["w"]), float(paper["h"]))
    refs, pins, nets = {}, {}, {}
    net_pts = {}
    for sym in doc["symbols"]:
        if sym.get("power"):
            continue
        refs[sym["ref"]] = tuple(sym["bbox"])
        for pin in sym["pins"]:
            pins["%s.%s" % (sym["ref"], pin["number"])] = _box_of([pin["at"]], 0.6)
    for sym in doc["symbols"]:
        for pin in sym["pins"]:
            if pin.get("net") is not None:
                net_pts.setdefault(pin["net"], []).append(tuple(pin["at"]))
    for wire in doc["wires"]:
        if wire.get("net") is not None:
            net_pts.setdefault(wire["net"], []).extend(tuple(p) for p in wire["pts"])
    for net in doc["nets"]:
        if net["id"] in net_pts:
            nets[net["name"]] = _box_of(net_pts[net["id"]], 0.6)
    return {"sheet": sheet, "name": doc.get("file") or "sheet",
            "refs": refs, "pins": pins, "nets": nets}


def _inside(pt, box):
    return box[0] <= pt[0] <= box[2] and box[1] <= pt[1] <= box[3]


def _near(a, b):
    return abs(a[0] - b[0]) < EPS and abs(a[1] - b[1]) < EPS


def markers(doc, box):
    """pin ends and wire ends inside `box`. A wire end is `free` when it meets
    no pin end, no other wire end, no junction, label or no-connect."""
    pin_ends = {}
    for sym in doc["symbols"]:
        for pin in sym["pins"]:
            pin_ends.setdefault((pin["at"][0], pin["at"][1]),
                                "%s.%s" % (sym["ref"], pin["number"]))
    ends = {}
    for wire in doc["wires"]:
        if wire["kind"] != "wire":
            continue
        for pt in (wire["pts"][0], wire["pts"][-1]):
            ends.setdefault((pt[0], pt[1]), []).append(wire["uuid"])
    other = [tuple(j["at"]) for j in doc["junctions"]]
    other += [tuple(n["at"]) for n in doc["no_connects"]]
    other += [tuple(lab["at"]) for lab in doc["labels"]]
    pins_out = [{"at": [round(p[0], 3), round(p[1], 3)], "pin": name}
                for p, name in sorted(pin_ends.items()) if _inside(p, box)]
    wires_out = []
    for pt, uuids in sorted(ends.items()):
        if not _inside(pt, box):
            continue
        met = (len(uuids) > 1 or any(_near(pt, p) for p in pin_ends)
               or any(_near(pt, o) for o in other))
        wires_out.append({"at": [round(pt[0], 3), round(pt[1], 3)], "free": not met})
    return pins_out, wires_out


def _highlight_boxes(names, geo, doc):
    """what to draw in the accent colour: [("box", box) | ("wires", [pts])]"""
    items = []
    nets = {n["name"]: n["id"] for n in doc["nets"]}
    for name in names:
        name = name.strip()
        if name in geo["pins"]:
            items.append(("box", geo["pins"][name]))
        elif name in geo["refs"]:
            items.append(("box", geo["refs"][name]))
        elif name in nets:
            nid = nets[name]
            lines = [w["pts"] for w in doc["wires"] if w.get("net") == nid]
            for sym in doc["symbols"]:
                for pin in sym["pins"]:
                    if pin.get("net") == nid:
                        lines.append([pin["at"], pin["end"]])
            items.append(("wires", lines))
        else:
            raise ViewError("cannot highlight %s: no such reference, pin or net "
                            "in this schematic" % name)
    return items


def plan(doc, args, selection=None):
    """the whole view without rendering -> dict(region, caption, args, pin_ends,
    wire_ends, highlight); ViewError for a bad argument or an unknown name"""
    parsed = view_common.parse_view_args(args)
    geo = geometry(doc)
    region = view_common.resolve_region(parsed["region"], parsed["margin"], geo,
                                        selection)
    out = {"args": parsed, "region": region,
           "caption": view_common.caption("schematic", geo["name"], region,
                                          parsed["zoom"]),
           "highlight": _highlight_boxes(parsed["highlight"], geo, doc),
           "pin_ends": [], "wire_ends": []}
    if args and args.get("markers"):
        out["pin_ends"], out["wire_ends"] = markers(doc, region.box)
    return out


def _g(v):
    return "%.4f" % v


def overlay(doc_plan, marking):
    """SVG elements drawn over the sheet: veil, highlight, markers"""
    out = []
    items = doc_plan["highlight"]
    if items:
        out.append('<rect x="-1000" y="-1000" width="3000" height="3000" '
                   'fill="#ffffff" fill-opacity="%s"/>' % MUTE_OPACITY)
    for kind, data in items:
        if kind == "box":
            out.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s" '
                       'fill-opacity="0.18" stroke="%s" stroke-width="0.35"/>'
                       % (_g(data[0]), _g(data[1]), _g(data[2] - data[0]),
                          _g(data[3] - data[1]), ACCENT, ACCENT))
        else:
            for line in data:
                pts = " ".join("%s,%s" % (_g(p[0]), _g(p[1])) for p in line)
                out.append('<polyline points="%s" fill="none" stroke="%s" '
                           'stroke-width="0.5" stroke-linecap="round"/>'
                           % (pts, ACCENT))
    if marking:
        for m in doc_plan["pin_ends"]:
            out.append('<circle cx="%s" cy="%s" r="0.7" fill="none" stroke="%s" '
                       'stroke-width="0.2"/>' % (_g(m["at"][0]), _g(m["at"][1]),
                                                 PIN_END))
        for m in doc_plan["wire_ends"]:
            out.append('<circle cx="%s" cy="%s" r="0.4" fill="%s"/>'
                       % (_g(m["at"][0]), _g(m["at"][1]),
                          WIRE_END if m["free"] else WIRE_END_OK))
    return "\n".join(out)


_SVG_OPEN = re.compile(r"<svg\b[^>]*>", re.S)


def crop_svg(svg, box, width, height, extra):
    """the exported sheet cut to `box` (mm) and sized width x height px, with
    `extra` drawn on top"""
    head = ('<svg xmlns="http://www.w3.org/2000/svg" '
            'xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" '
            'width="%d" height="%d" viewBox="%s %s %s %s" '
            'preserveAspectRatio="none">'
            % (width, height, _g(box[0]), _g(box[1]), _g(box[2] - box[0]),
               _g(box[3] - box[1])))
    body = _SVG_OPEN.sub(lambda m: head, svg, count=1)
    return body.replace("</svg>", extra + "\n</svg>") if extra else body


def _export_svg(path, outdir):
    kcli = common.kicad_cli()
    proc = common.run([kcli, "sch", "export", "svg", "--output", outdir, path], 300)
    common.ok_or_error(proc, "sch export svg")
    stem = os.path.splitext(os.path.basename(path))[0]
    for name in (stem + ".svg",):
        if os.path.isfile(os.path.join(outdir, name)):
            return os.path.join(outdir, name)
    for name in sorted(os.listdir(outdir)):
        if name.endswith(".svg"):
            return os.path.join(outdir, name)
    raise ViewError("kicad-cli produced no SVG")


def render(path, doc_plan, marking):
    """-> PNG bytes of the planned view (needs kicad-cli and a rasteriser)"""
    if not kicad_render.have_rasteriser():
        raise ViewError("no SVG->PNG converter found (rsvg-convert, qlmanage or "
                        "ImageMagick 'magick'); use run.render instead")
    box = doc_plan["region"].box
    args = doc_plan["args"]
    scratch = common.scratch("view-schematic")
    try:
        svg = open(_export_svg(path, scratch), encoding="utf-8").read()
        extra = overlay(doc_plan, marking)

        def draw(size):
            width, height = view_common.pixel_size(box, args["zoom"], size)
            src = os.path.join(scratch, "view.svg")
            out = os.path.join(scratch, "view.png")
            with open(src, "w", encoding="utf-8") as fh:
                fh.write(crop_svg(svg, box, width, height, extra))
            if os.path.isfile(out):
                os.remove(out)
            if not kicad_render.svg_to_png(src, out, width, height):
                raise ViewError("SVG rasterization produced no PNG")
            with open(out, "rb") as fh:
                return fh.read()

        return view_common.render_within_limit(draw, args["size"])
    finally:
        common.cleanup(scratch)


def can_render():
    import shutil
    return bool(shutil.which("kicad-cli")) and kicad_render.have_rasteriser()


def view(path, arguments, selection=None):
    """the tool: a schematic file + view arguments -> tool result with an image"""
    from netloomcore.schematic.document import load_document
    arguments = arguments or {}
    try:
        doc, _ = load_document(path)
        doc_plan = plan(doc, arguments, selection)
        marking = bool(arguments.get("markers"))
        png = render(path, doc_plan, marking)
    except ViewError as exc:
        return {"ok": False, "error": str(exc)}
    except SystemExit:                       # common.error: tool missing / failed
        return {"ok": False, "error": "kicad-cli could not export the schematic "
                "(is KiCad installed?); use model.list-items instead"}
    extra = {"region_mm": [round(v, 3) for v in doc_plan["region"].box]}
    if marking:
        extra["pin_ends"] = doc_plan["pin_ends"][:MARKER_CAP]
        extra["wire_ends"] = doc_plan["wire_ends"][:MARKER_CAP]
        extra["markers_cut"] = max(len(doc_plan["pin_ends"]) - MARKER_CAP, 0) + \
            max(len(doc_plan["wire_ends"]) - MARKER_CAP, 0)
        extra["legend"] = ("blue ring = pin end, red dot = wire end touching "
                           "nothing (free), green dot = wire end that meets "
                           "something")
    return view_common.image_result(png, doc_plan["caption"], **extra)

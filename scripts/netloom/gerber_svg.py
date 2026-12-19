#!/usr/bin/env python3
"""gerber_svg - render a fab output folder (gerbers/ + drill/) into one SVG per layer.

Usage:
  gerber_svg.py FAB_DIR [-o OUT_DIR] [--json]

FAB_DIR is what kicad_fab.py wrote: FAB_DIR/gerbers/ and FAB_DIR/drill/. Only the
layers fab_layers.py defines are drawn (copper incl. inner, mask, silkscreen,
paste, Edge.Cuts) plus the drill files; User_*, Eco, Comments, Drawings, Margin,
adhesive, courtyard, Fab layers and the .gbrjob are skipped.

Every SVG uses the board outline's frame (the Edge.Cuts bounds) instead of its own
content box, so the layers lie exactly on top of each other. Bounds are
[xmin, ymin, xmax, ymax] in board coordinates (mm, KiCad Y-down); a non-zero
aux_axis_origin of the board file next to FAB_DIR is added back.

--json prints: {"frame": [..], "layers": [{"layer", "file", "bounds", "source"}]}
Only rendering needs gerbonara (requirements-gerber.txt); importing this module does not.
"""

import argparse
import glob
import os
import re
import sys
import warnings

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import fab_layers
import kicad_fab

MISSING_MESSAGE = ("Gerber view needs the optional gerbonara package: "
                   "pip install -r requirements-gerber.txt")

# KiCad's file-name part ("<project>-<part>.<ext>") -> layer name
_PARTS = {"F_Cu": "F.Cu", "B_Cu": "B.Cu", "F_Mask": "F.Mask", "B_Mask": "B.Mask",
          "F_Silkscreen": "F.SilkS", "B_Silkscreen": "B.SilkS",
          "F_Paste": "F.Paste", "B_Paste": "B.Paste", "Edge_Cuts": "Edge.Cuts"}
_INNER = re.compile(r"^In(\d+)_Cu$")
_AFTER_COPPER = ("F.Mask", "B.Mask", "F.SilkS", "B.SilkS", "F.Paste", "B.Paste", "Edge.Cuts")
DRILL = "Drill"


def layer_of(filename):
    """KiCad layer name a Gerber file name stands for, or None when it is not a fab layer."""
    base = os.path.basename(filename)
    if base.endswith(".gbrjob") or "-" not in base:
        return None
    part = base.rsplit("-", 1)[1].rsplit(".", 1)[0]
    if _INNER.match(part):
        return part.replace("_", ".")
    layer = _PARTS.get(part)
    return layer if layer in _fab_set() else None


def _fab_set():
    return {"F.Cu", "B.Cu"} | set(fab_layers.STD_LAYERS)


def select_layers(filenames):
    """[(layer, filename)] of the fab layers among `filenames`, in drawing order:
    F.Cu, inner copper (In1, In2, ...), B.Cu, then mask, silkscreen, paste, Edge.Cuts."""
    found = {}
    for name in filenames:
        layer = layer_of(name)
        if layer:
            found.setdefault(layer, name)
    inner = sorted((l for l in found if _INNER.match(l.replace(".", "_"))),
                   key=lambda l: int(l[2:-3]))
    order = ["F.Cu"] + inner + ["B.Cu"] + list(_AFTER_COPPER)
    return [(l, found[l]) for l in order if l in found]


def aux_origin(fab_dir):
    """(x, y) of the aux_axis_origin of the board file in or next to fab_dir, else (0, 0)."""
    fab_dir = os.path.abspath(fab_dir)
    for d in (os.path.dirname(fab_dir), fab_dir):
        for pcb in sorted(glob.glob(os.path.join(d, "*.kicad_pcb"))):
            with open(pcb, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            setup = text.find("(setup")
            m = kicad_fab._AUX_ORIGIN.search(text, setup) if setup >= 0 else None
            return (float(m.group(1)), float(m.group(2))) if m else (0.0, 0.0)
    return (0.0, 0.0)


def _outline_box(gerber, unit):
    """Gerber-coordinate box ((x0, y0), (x1, y1)) of the outline's centre lines."""
    boxes = []
    for obj in gerber.objects:
        (x0, y0), (x1, y1) = obj.bounding_box(unit)
        aperture = getattr(obj, "aperture", None)
        h = aperture.equivalent_width(unit) / 2 if aperture is not None else 0
        boxes.append((x0 + h, y0 + h, x1 - h, y1 - h))
    if not boxes:
        return gerber.bounding_box(unit)
    return ((min(b[0] for b in boxes), min(b[1] for b in boxes)),
            (max(b[2] for b in boxes), max(b[3] for b in boxes)))


def _files(directory, suffixes=None):
    if not os.path.isdir(directory):
        return []
    return sorted(os.path.join(directory, n) for n in os.listdir(directory)
                  if suffixes is None or n.endswith(suffixes))


def render(fab_dir, out_dir, origin=None):
    """Write one SVG per fab layer and drill file into out_dir.

    origin: the board's aux origin (x, y) when the caller knows it; by default it is read
    from a board file next to fab_dir.

    Returns {"frame": [x0, y0, x1, y1], "layers": [{layer, file, bounds, source}]}.
    Raises ImportError when gerbonara is missing and ValueError without an outline."""
    try:
        from gerbonara import ExcellonFile, GerberFile
        from gerbonara.utils import MM
    except ImportError as e:
        raise ImportError(MISSING_MESSAGE) from e

    gdir = os.path.join(fab_dir, "gerbers")
    gfiles = _files(gdir if os.path.isdir(gdir) else fab_dir)
    ddir = os.path.join(fab_dir, "drill")
    dfiles = _files(ddir if os.path.isdir(ddir) else fab_dir, (".drl",))
    chosen = select_layers(gfiles)
    outline = dict(chosen).get("Edge.Cuts")
    if outline is None:
        raise ValueError("no Edge.Cuts Gerber in %s: cannot tell the board's frame" % fab_dir)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")      # KiCad's drill header trips gerbonara's strict parser
        gx0, gy0, gx1, gy1 = (round(v, 6) for pt in _outline_box(GerberFile.open(outline), MM)
                              for v in pt)
        ax, ay = origin if origin is not None else aux_origin(fab_dir)
        # Gerber Y is up and relative to the aux origin; board Y is down
        frame = [round(gx0 + ax, 6), round(ay - gy1, 6), round(gx1 + ax, 6), round(ay - gy0, 6)]
        force = ((gx0, gy0), (gx1, gy1))

        os.makedirs(out_dir, exist_ok=True)
        entries = []
        jobs = [(l, p, GerberFile) for l, p in chosen] + [(DRILL, p, ExcellonFile) for p in dfiles]
        for layer, path, cls in jobs:
            svg = cls.open(path).to_svg(force_bounds=force, arg_unit=MM, svg_unit=MM, margin=0)
            name = os.path.basename(path) + ".svg"
            with open(os.path.join(out_dir, name), "w", encoding="utf-8") as fh:
                fh.write(str(svg))
            entries.append({"layer": layer, "file": name, "bounds": list(frame),
                            "source": os.path.basename(path)})
    return {"frame": frame, "layers": entries}


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("fab_dir", help="fab output folder (gerbers/ and drill/)")
    ap.add_argument("-o", "--output-dir", dest="output_dir", help="directory for the SVGs")
    ap.add_argument("--json", action="store_true", help="print the entries as JSON")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    if not os.path.isdir(a.fab_dir):
        common.error("file_not_found", "folder not found: %s" % a.fab_dir)
    out = a.output_dir or common.scratch("gerber-svg")
    try:
        result = render(a.fab_dir, out)
    except ImportError:
        common.error("tool_error", MISSING_MESSAGE)
    except ValueError as e:
        common.error("tool_error", str(e))
    except Exception as e:  # gerbonara raises its own errors on unreadable files
        common.error("tool_error", "could not render %s: %s" % (a.fab_dir, e))
    payload = dict(result, output_dir=os.path.abspath(out))
    common.emit(payload, a.json, "%d SVGs in %s" % (len(result["layers"]), out))
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

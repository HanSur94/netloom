#!/usr/bin/env python3
"""kicad_render - render a schematic or PCB to SVG/PDF/PNG for inspection.

Usage:
  kicad_render.py design.kicad_sch -o OUTDIR [--format svg|pdf|png] [--json]
  kicad_render.py board.kicad_pcb  -o OUTDIR [--format svg|pdf|png]
                [--layers F.Cu,Edge.Cuts] [--json]

* sch svg : kicad-cli sch export svg -> OUTDIR/<name>.svg (one per sheet)
* sch pdf : kicad-cli sch export pdf -> OUTDIR/<name>.pdf
* pcb svg : kicad-cli pcb export svg --mode-multi -> one SVG per layer
* pcb pdf : kicad-cli pcb export pdf -> OUTDIR/<name>.pdf
* pcb png : 3D render via `kicad-cli pcb render` -> OUTDIR/<name>.png
* sch png : SVG export + rasterize (rsvg-convert / qlmanage / magick)
--layers (default F.Cu,Edge.Cuts) is mandatory for pcb svg/pdf exports.

Default OUTDIR: $NETLOOM_SCRATCH/kicad-render-*/render (deleted unless NETLOOM_KEEP=1).

--json prints: {"output_dir": "...", "format": "svg",
                "files": [{"path": "...", "bytes": N}, ...]}
(files lists everything in OUTDIR, including intermediate SVG for sch png)
"""

import argparse
import glob
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common


def rasterize(svgs, outdir):
    """SVG -> PNG with the first available converter. Returns (pngs, renderer)."""
    conv = shutil.which("rsvg-convert")
    if conv:
        pngs = []
        for svg in svgs:
            out = os.path.join(outdir, os.path.splitext(os.path.basename(svg))[0] + ".png")
            proc = common.run([conv, "-o", out, svg])
            if proc.returncode == 0:
                pngs.append(out)
        return pngs, "rsvg-convert"
    conv = shutil.which("qlmanage")
    if conv:
        common.run([conv, "-t", "-s", "2000", "-o", outdir] + svgs)
        pngs = sorted(glob.glob(os.path.join(outdir, "*.svg.png")))
        return pngs, "qlmanage"
    conv = shutil.which("magick")
    if conv:
        pngs = []
        for svg in svgs:
            out = os.path.join(outdir, os.path.splitext(os.path.basename(svg))[0] + ".png")
            proc = common.run([conv, "-background", "white", svg, out])
            if proc.returncode == 0:
                pngs.append(out)
        return pngs, "magick"
    return [], None


def have_rasteriser():
    return any(shutil.which(t) for t in ("rsvg-convert", "qlmanage", "magick"))


_ROOT = re.compile(r"<svg\b[^>]*>", re.S)


def square_svg(text, side):
    """Wrap an SVG (with width/height attributes) in a white square canvas of
    side x side, centred, so a square-only rasteriser cuts nothing off."""
    m = _ROOT.search(text)
    if not m:
        return text
    root = m.group(0)

    def num(name):
        a = re.search(r'\b%s="([0-9.]+)' % name, root)
        return float(a.group(1)) if a else None
    w, h = num("width"), num("height")
    if not w or not h:
        return text
    scale = min(side / w, side / h)
    nw, nh = w * scale, h * scale
    inner = re.sub(r'\b(width|height)="[^"]*"', "", root, count=2)
    inner = inner.replace("<svg", '<svg x="%g" y="%g" width="%g" height="%g"'
                          % ((side - nw) / 2, (side - nh) / 2, nw, nh), 1)
    head = text[:m.start()]
    outer = ('<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
             'width="%d" height="%d" viewBox="0 0 %d %d">'
             '<rect width="100%%" height="100%%" fill="white"/>' % (side, side, side, side))
    return head + outer + inner + text[m.end():].rstrip() + "</svg>\n"


def svg_to_png(svg, out_png, width, height):
    """One SVG -> a PNG of about width x height px with the first available
    converter; True when out_png was written. The SVG carries its own size."""
    outdir = os.path.dirname(out_png)
    conv = shutil.which("rsvg-convert")
    if conv:
        proc = common.run([conv, "-w", str(width), "-h", str(height),
                           "-b", "white", "-o", out_png, svg])
        return proc.returncode == 0 and os.path.isfile(out_png)
    conv = shutil.which("qlmanage")
    if conv:
        # qlmanage only makes square thumbnails and crops anything that does
        # not fit; hand it an SVG padded to a square so nothing is cut off.
        side = max(width, height)
        squared = svg + ".square.svg"
        with open(svg, encoding="utf-8") as fh:
            text = fh.read()
        with open(squared, "w", encoding="utf-8") as fh:
            fh.write(square_svg(text, side))
        common.run([conv, "-t", "-s", str(side), "-o", outdir, squared])
        made = squared + ".png"
        if os.path.isfile(made):
            os.replace(made, out_png)
            return True
        return False
    conv = shutil.which("magick")
    if conv:
        proc = common.run([conv, "-background", "white", "-density", "300", svg,
                           "-resize", "%dx%d" % (width, height), out_png])
        return proc.returncode == 0 and os.path.isfile(out_png)
    return False


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help=".kicad_sch or .kicad_pcb")
    ap.add_argument("-o", "--output-dir", dest="output_dir", help="output directory")
    ap.add_argument("--format", choices=["svg", "pdf", "png"], default="svg")
    ap.add_argument("--layers", default="F.Cu,Edge.Cuts",
                    help="PCB layers for svg/pdf (default: F.Cu,Edge.Cuts)")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--kicad-cli", dest="kicad_cli")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    if not (a.input.endswith(".kicad_sch") or a.input.endswith(".kicad_pcb")):
        common.error("usage", "input must be .kicad_sch or .kicad_pcb")
    src = common.resolve_input(a.input, (".kicad_sch", ".kicad_pcb"))
    is_sch = src.endswith(".kicad_sch")
    kcli = common.kicad_cli(a.kicad_cli)
    scratch = common.scratch("kicad-render")
    try:
        outdir = os.path.abspath(a.output_dir or os.path.join(scratch, "render"))
        os.makedirs(outdir, exist_ok=True)
        stem = os.path.splitext(os.path.basename(src))[0]

        if a.format == "png" and not is_sch:
            out = os.path.join(outdir, stem + ".png")
            proc = common.run([kcli, "pcb", "render", "--output", out, src], a.timeout)
            if not (proc.returncode == 0 and os.path.isfile(out)):
                common.error("tool_error", "pcb 3D render failed",
                             stderr_tail=common.tail(
                                 (proc.stdout or "") + "\n" + (proc.stderr or "")))
        elif is_sch:
            if a.format == "pdf":
                out = os.path.join(outdir, stem + ".pdf")
                proc = common.run([kcli, "sch", "export", "pdf",
                                   "--output", out, src], a.timeout)
                common.ok_or_error(proc, "sch export pdf")
            else:
                proc = common.run([kcli, "sch", "export", "svg",
                                   "--output", outdir, src], a.timeout)
                common.ok_or_error(proc, "sch export svg")
                if a.format == "png":
                    svgs = glob.glob(os.path.join(outdir, "*.svg"))
                    pngs, renderer = rasterize(svgs, outdir)
                    if renderer is None:
                        common.error("tool_missing",
                                     "no SVG->PNG converter found (rsvg-convert, "
                                     "qlmanage, or ImageMagick 'magick')")
                    if not pngs:
                        common.error("tool_error", "SVG rasterization produced no PNGs")
        else:  # pcb svg|pdf
            if a.format == "pdf":
                out = os.path.join(outdir, stem + ".pdf")
                cmd = [kcli, "pcb", "export", "pdf", "--layers", a.layers,
                       "--output", out, src]
            else:
                cmd = [kcli, "pcb", "export", "svg", "--mode-multi",
                       "--layers", a.layers, "--output", outdir, src]
            proc = common.run(cmd, a.timeout)
            common.ok_or_error(proc, "pcb export %s" % a.format)

        files = [f for f in sorted(glob.glob(os.path.join(outdir, "*")))
                 if os.path.isfile(f)]
        if not files:
            common.error("tool_error", "render produced no files in %s" % outdir)
        payload = {"output_dir": outdir, "format": a.format,
                   "files": [{"path": f, "bytes": os.path.getsize(f)} for f in files]}
        common.emit(payload, a.json, "%d files in %s" % (len(files), outdir))
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

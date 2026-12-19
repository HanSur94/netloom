#!/usr/bin/env python3
"""kicad_fab - export Gerbers, drill, position and stats files via kicad-cli.

Usage:
  kicad_fab.py BOARD.kicad_pcb [-o OUT_DIR] [--steps gerbers,drill,pos,stats]
              [--json]

Default OUT_DIR: $NETLOOM_SCRATCH/kicad-fab-*/out (deleted unless NETLOOM_KEEP=1) -
pass -o for real fabrication output.

A non-zero (aux_axis_origin X Y) in the board's (setup) block makes gerbers and
drill use it as origin (drill/place file origin); otherwise absolute coordinates.

Layout: OUT_DIR/gerbers/ (Gerbers + *.gbrjob), OUT_DIR/drill/ (*.drl),
OUT_DIR/pos.csv (CSV, mm), OUT_DIR/stats.json.

--json prints: {"files": ["..."], "gerber_job_file": "...", "drill_file": "..."}
"""

import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import fab_layers

STEPS = ("gerbers", "drill", "pos", "stats")


def collect(root):
    files = []
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            files.append(os.path.join(dirpath, name))
    return sorted(files)


_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_AUX_ORIGIN = re.compile(r"\(\s*aux_axis_origin\s+(%s)\s+(%s)\s*\)" % (_NUM, _NUM))


def aux_origin(pcb):
    """The board's (setup) aux/drill origin (x, y) in mm; (0.0, 0.0) when it has none."""
    with open(pcb, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    setup = text.find("(setup")
    m = _AUX_ORIGIN.search(text, max(setup, 0)) if setup >= 0 else None
    return (float(m.group(1)), float(m.group(2))) if m else (0.0, 0.0)


def has_aux_origin(pcb):
    """True when the board's (setup) block sets a non-zero aux/drill origin."""
    return aux_origin(pcb) != (0.0, 0.0)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", help="path to .kicad_pcb")
    ap.add_argument("-o", "--output-dir", dest="output_dir",
                    help="output directory")
    ap.add_argument("--steps", default=",".join(STEPS),
                    help="comma list of: %s (default: all)" % ",".join(STEPS))
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--kicad-cli", dest="kicad_cli")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    steps = [s.strip() for s in a.steps.split(",") if s.strip()]
    bad = [s for s in steps if s not in STEPS]
    if bad:
        common.error("usage", "unknown steps: %s (valid: %s)"
                              % (", ".join(bad), ", ".join(STEPS)))

    pcb = common.resolve_input(a.pcb, ".kicad_pcb")
    kcli = common.kicad_cli(a.kicad_cli)
    aux = has_aux_origin(pcb)
    scratch = common.scratch("kicad-fab")
    try:
        out = os.path.abspath(a.output_dir or os.path.join(scratch, "out"))
        os.makedirs(out, exist_ok=True)
        produced = {}

        if "gerbers" in steps:
            gdir = os.path.join(out, "gerbers")
            os.makedirs(gdir, exist_ok=True)
            proc = common.run([kcli, "pcb", "export", "gerbers", "--output", gdir,
                               "--layers", fab_layers.fab_layers(pcb)]
                              + (["--use-drill-file-origin"] if aux else [])
                              + [pcb], a.timeout)
            produced["gerbers"] = [f for f in collect(gdir)]
        if "drill" in steps:
            ddir = os.path.join(out, "drill")
            os.makedirs(ddir, exist_ok=True)
            proc = common.run([kcli, "pcb", "export", "drill", "--output", ddir]
                              + (["--drill-origin", "plot"] if aux else [])
                              + [pcb], a.timeout)
            produced["drill"] = [f for f in collect(ddir) if f.endswith(".drl")]
        if "pos" in steps:
            posf = os.path.join(out, "pos.csv")
            proc = common.run([kcli, "pcb", "export", "pos", "--output", posf,
                               "--format", "csv", "--units", "mm", pcb], a.timeout)
            produced["pos"] = [posf] if os.path.isfile(posf) else []
        if "stats" in steps:
            stf = os.path.join(out, "stats.json")
            proc = common.run([kcli, "pcb", "export", "stats", "--output", stf,
                               "--format", "json", pcb], a.timeout)
            produced["stats"] = [stf] if os.path.isfile(stf) else []

        for step in steps:
            if not produced.get(step):
                common.error("tool_error", "no files produced for step '%s'" % step,
                             stderr_tail=common.tail(
                                 (proc.stdout or "") + "\n" + (proc.stderr or "")))

        files = collect(out)
        payload = {
            "files": files,
            "gerber_job_file": next((f for f in files if f.endswith(".gbrjob")), None),
            "drill_file": next((f for f in files if f.endswith(".drl")), None),
        }
        common.emit(payload, a.json, "%d files in %s" % (len(files), out))
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

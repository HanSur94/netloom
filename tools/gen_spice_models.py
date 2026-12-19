#!/usr/bin/env python3
"""Build-time generator for the MOSFET SPICE models in scripts/netloom/spice_models/.

Writes the four .lib files listed in PARTS (and nothing else; the hand-written
models are never read or written). `--check` regenerates them in memory and
compares byte-for-byte with the files on disk, naming each file that differs.

    python tools/gen_spice_models.py [--out DIR] [--check]

This is a build tool only: nothing under scripts/ may import it.
"""
import argparse
import os
import sys

DEFAULT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "scripts", "netloom", "spice_models")

# Notice carried by every generated file whose specs were taken from kicad-happy.
KICAD_HAPPY_MIT_NOTICE = """\
Specs partly taken from kicad-happy (MIT License).
Permission is hereby granted, free of charge, to any person obtaining a copy of
the kicad-happy software and associated documentation files, to deal in them
without restriction, subject to the following conditions: the copyright notice
and this permission notice shall be included in all copies or substantial
portions of it. THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED."""

# file -> part data. Level-1 cards: Kp is chosen so Rds(on) at the rated Vgs
# matches the datasheet figure recorded in models.json (check.value).
PARTS = {
    "2n7002.lib": dict(
        part="2N7002", name="M2N7002", polarity="NMOS", kicad_happy=True,
        desc="N-channel 60 V small-signal MOSFET, Vth about 1.8 V",
        params="Level=1 Vto=1.8 Kp=0.0642 Lambda=0.02 Rd=0.1 Rs=0.1 Cbd=25p Cgso=20p Cgdo=5p"),
    "si2302.lib": dict(
        part="SI2302", name="MSI2302", polarity="NMOS", kicad_happy=False,
        desc="N-channel 20 V logic-level MOSFET, Vth about 0.8 V",
        params="Level=1 Vto=0.8 Kp=6.76 Lambda=0.01 Rd=5m Rs=5m Cbd=60p Cgso=300p Cgdo=100p"),
    "ao3401.lib": dict(
        part="AO3401", name="MAO3401", polarity="PMOS", kicad_happy=False,
        desc="P-channel 30 V logic-level MOSFET, Vth about -1.3 V",
        params="Level=1 Vto=-1.3 Kp=7.8 Lambda=0.01 Rd=5m Rs=5m Cbd=80p Cgso=400p Cgdo=120p"),
    "bss84.lib": dict(
        part="BSS84", name="MBSS84", polarity="PMOS", kicad_happy=True,
        desc="P-channel 50 V small-signal MOSFET, Vth about -1.7 V",
        params="Level=1 Vto=-1.7 Kp=0.0522 Lambda=0.02 Rd=0.1 Rs=0.1 Cbd=20p Cgso=15p Cgdo=5p"),
}


def render(spec):
    lines = [
        "* %s %s." % (spec["part"], spec["desc"]),
        "* This is a behavioural model written in-house for Netloom (no vendor model text);",
        "* it models DC and first-order AC only.",
        "* Nodes: drain gate source bulk (M<name> d g s b %s)" % spec["name"],
    ]
    if spec["kicad_happy"]:
        lines += ["* " + l for l in KICAD_HAPPY_MIT_NOTICE.splitlines()]
    lines.append(".model %s %s(%s)" % (spec["name"], spec["polarity"], spec["params"]))
    return "\n".join(lines) + "\n"


def generate():
    """{file name: text} for every generated model."""
    return {name: render(spec) for name, spec in PARTS.items()}


def write(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for name, text in generate().items():
        with open(os.path.join(out_dir, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


def check(out_dir):
    """Names of generated files that are missing or differ on disk."""
    bad = []
    for name, text in generate().items():
        try:
            with open(os.path.join(out_dir, name), encoding="utf-8", newline="") as fh:
                same = fh.read() == text
        except OSError:
            same = False
        if not same:
            bad.append(name)
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=DEFAULT_DIR,
                    help="model directory (default: the built-in one)")
    ap.add_argument("--check", action="store_true", help="verify instead of writing")
    args = ap.parse_args(argv)
    if args.check:
        bad = check(args.out)
        for name in bad:
            print("out of date or missing: %s" % name)
        if bad:
            return 1
        print("ok: %d generated models match" % len(PARTS))
        return 0
    write(args.out)
    print("wrote %s" % ", ".join(PARTS))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Generate samples/orient/orient.kicad_sch: the edacore orientation fixture.

Every symbol is placed in all 12 rotation x mirror combinations (multi-unit
parts with each unit, the 74LS00 also in its De Morgan body style). Each
visible pin gets a local label "<REF>_<PIN>" at the pin position edacore
computes. kicad-cli then names that pin's net "/<REF>_<PIN>" only if
edacore's transform put the label exactly on the pin; any transform, unit or
body-style mistake shows up as an "unconnected-(...)" net in
tests/test_edacore_schematic.py.

  python3 samples/generators/gen_orient.py      (plain python3, no pcbnew)
"""

import os
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, REPO)

from edacore import sexpr as ks  # noqa: E402
from edacore.schematic.load import load_lib_symbol  # noqa: E402
from edacore.schematic.model import SymbolInstance  # noqa: E402
from edacore.schematic.resolve import resolve_symbol  # noqa: E402

SYMBOLS = os.path.join(os.environ.get(
    "KICAD_SHARED_SUPPORT", "/Applications/KiCad/KiCad.app/Contents/SharedSupport"),
    "symbols")
OUT = os.path.join(REPO, "samples", "orient", "orient.kicad_sch")
ROOT_UUID = "6f1e2d3c-4b5a-4968-8776-655443322110"
NS = uuid.UUID(ROOT_UUID)

# (library file, symbol, reference prefix, value, [(unit, body style), ...])
PARTS = [
    ("Device", "R", "R", "10k", [(1, 1)]),
    ("Device", "LED", "D", "LED", [(1, 1)]),
    ("Amplifier_Operational", "LM2904", "U", "LM2904", [(1, 1), (2, 1), (3, 1)]),
    ("74xx", "74LS00", "U", "74LS00", [(1, 1), (2, 2), (5, 1)]),
]
ORIENTS = [(rot, mirror) for mirror in (None, "x", "y") for rot in (0, 90, 180, 270)]


def uid(*parts):
    return str(uuid.uuid5(NS, "/".join(str(p) for p in parts)))


def lib_node(lib, name):
    with open(os.path.join(SYMBOLS, lib + ".kicad_sym"), encoding="utf-8") as fh:
        tree = ks.parse(fh.read())
    for node in ks.children(tree, "symbol"):
        if node[1].text == name:
            node[1] = ks.atom("%s:%s" % (lib, name), quoted=True)
            return node
    raise SystemExit("symbol %s:%s not found" % (lib, name))


def fmt(v):
    return ks.fmt_num(round(v, 4))


def main():
    libs, cache = {}, []
    for lib, name, *_ in PARTS:
        node = lib_node(lib, name)
        libs[name] = load_lib_symbol(node)
        cache.append(ks.dumps(node, 2))

    body, counters = [], {}
    y = 30.48
    for lib, name, prefix, value, units in PARTS:
        x = 25.4
        for rot, mirror in ORIENTS:
            counters[prefix] = counters.get(prefix, 0) + 1
            ref = "%s%d" % (prefix, counters[prefix])
            for k, (unit, style) in enumerate(units):
                at = (x, y + k * 25.4)
                inst = SymbolInstance(uuid=uid(ref, unit), lib_id="%s:%s" % (lib, name),
                                      lib_name=None, at=at, rot=rot, mirror=mirror,
                                      unit=unit, style=style, reference=ref, fields=[])
                resolved = resolve_symbol(inst, libs[name])
                mirror_s = "(mirror %s) " % mirror if mirror else ""
                body.append(
                    '\t(symbol (lib_id "%s:%s") (at %s %s %d) %s(unit %d) (body_style %d) '
                    '(exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) (uuid "%s")\n'
                    '\t\t(property "Reference" "%s" (at %s %s 0) (effects (font (size 1.27 1.27))))\n'
                    '\t\t(property "Value" "%s" (at %s %s 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
                    '\t\t(property "Footprint" "" (at %s %s 0) (hide yes) (effects (font (size 1.27 1.27))))\n'
                    '\t\t(instances (project "orient" (path "/%s" (reference "%s") (unit %d)))))'
                    % (lib, name, fmt(at[0]), fmt(at[1]), rot, mirror_s, unit, style,
                       inst.uuid, ref, fmt(at[0]), fmt(at[1] - 8), value, fmt(at[0]),
                       fmt(at[1] + 8), fmt(at[0]), fmt(at[1]), ROOT_UUID, ref, unit))
                for pin in resolved["pins"]:
                    if pin["hidden"]:
                        continue
                    px, py = pin["at"]
                    body.append('\t(label "%s_%s" (at %s %s 0) (effects (font (size 0.8 0.8)) '
                                '(justify left bottom)) (uuid "%s"))'
                                % (ref, pin["number"], fmt(px), fmt(py),
                                   uid("label", ref, pin["number"])))
            x += 30.48
        y += 25.4 * len(units) + 12.7

    text = ('(kicad_sch\n\t(version 20250114)\n\t(generator "eeschema")\n'
            '\t(generator_version "9.0")\n\t(uuid "%s")\n\t(paper "User" 420 %s)\n'
            '\t(lib_symbols\n%s\n\t)\n%s\n\t(sheet_instances (path "/" (page "1")))\n)\n'
            % (ROOT_UUID, fmt(y + 20), "\n".join(cache), "\n".join(body)))
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(text)
    print("wrote", os.path.relpath(OUT, REPO))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Generate the demo project demos/blinker555 (555 astable LED blinker).

Run like gen_samples.py (needs the installed KiCad symbol libraries, no pcbnew):

  python3 samples/generators/gen_blinker555.py

Outputs: demos/blinker555/blinker555.kicad_pro, blinker555.kicad_sch, sym-lib-table.
(demos/blinker555/README.md is written by hand.)

The circuit is a textbook astable: R1 (+3V3 -> DISCH), R2 (DISCH -> THRES/TRIG),
C1 (THRES/TRIG -> GND), OUT -> R3 -> D1 -> GND. It carries deliberate defects
that `scripts/netloom/sch_review.py` must find; they are pinned by
tests/test_sch_review.py:

  decoupling      U1  no capacitor from the 555 supply pin (+3V3) to ground
  floating_input  U1  RST (pin 4) is left unconnected
  single_pin_net  /CTRL  CONT (pin 5) ends on a label that nothing else uses

D1 is wired correctly with its series resistor R3 and must not be reported.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen_samples as g  # noqa: E402

OUT = os.path.join(g.REPO, "demos", "blinker555")
PROJECT = "blinker555"


def schematic_text():
    libs = [
        g.symbol_def("Timer", "NE555D"),
        g.symbol_def("Device", "R"),
        g.symbol_def("Device", "C"),
        g.symbol_def("Device", "LED"),
        g.symbol_def("power", "+3V3"),
        g.symbol_def("power", "GND"),
        g.symbol_def("power", "PWR_FLAG"),
    ]
    # geometry assumptions the coordinates below rely on
    assert {n: (x, y) for n, x, y in g.pins_of(libs[0])} == {
        "1": (0.0, -10.16), "2": (-10.16, -5.08), "3": (10.16, 0.0), "4": (-10.16, 5.08),
        "5": (0.0, 10.16), "6": (-10.16, -2.54), "7": (-10.16, 2.54), "8": (2.54, 10.16)}, "NE555 geometry"
    assert {n: (x, y) for n, x, y in g.pins_of(libs[1])} == {"1": (0.0, 3.81), "2": (0.0, -3.81)}, "R geometry"
    assert {n: (x, y) for n, x, y in g.pins_of(libs[2])} == {"1": (0.0, 3.81), "2": (0.0, -3.81)}, "C geometry"
    assert {n: (x, y) for n, x, y in g.pins_of(libs[3])} == {"1": (-3.81, 0.0), "2": (3.81, 0.0)}, "LED geometry"

    sch = "\t(kicad_sch\n"
    sch += "\t(version 20250114)\n"
    sch += '\t(generator "eeschema")\n'
    sch += '\t(generator_version "9.0")\n'
    sch += '\t(uuid "%s")\n' % g.ROOT_UUID
    sch += '\t(paper "A4")\n'
    sch += "\t(lib_symbols\n"
    for lib in libs:
        sch += "\t\t" + lib.replace("\n", "\n\t") + "\n"
    sch += "\t)\n"

    w = g.wire
    # +3V3 rail: power symbol and PWR_FLAG on the rail, R1 and U1.VCC tap it
    sch += w(80, 60.96, 102.54, 60.96)
    sch += w(80, 60.96, 80, 63.5)                # R1.1
    sch += w(102.54, 60.96, 102.54, 69.84)       # U1.8 VCC
    sch += g.junction(80, 60.96) + g.junction(85.09, 60.96)
    # node A: R1.2 / R2.1 / DISCH
    sch += w(80, 71.12, 80, 77.46)
    sch += w(80, 77.46, 80, 80.01)
    sch += w(80, 77.46, 89.84, 77.46)            # U1.7 DISCH
    sch += g.junction(80, 77.46)
    # node B: R2.2 / C1.1 / THRES / TRIG
    sch += w(80, 87.63, 84.76, 87.63)
    sch += w(84.76, 87.63, 84.76, 85.08)
    sch += w(84.76, 85.08, 84.76, 82.54)
    sch += w(84.76, 82.54, 89.84, 82.54)         # U1.6 THRES
    sch += w(84.76, 85.08, 89.84, 85.08)         # U1.2 TRIG
    sch += g.junction(84.76, 87.63) + g.junction(84.76, 85.08)
    # CONT stub ending on a label nothing else uses (single-pin net CTRL)
    sch += w(100, 69.84, 100, 66.04)
    sch += (
        '\t(label "CTRL"\n'
        "\t\t(at 100 66.04 90)\n"
        "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n"
        "\t\t\t(justify left bottom)\n\t\t)\n"
        '\t\t(uuid "%s")\n'
        "\t)\n" % g.uuid.uuid5(g.uuid.NAMESPACE_URL, "label/CTRL")
    )
    # output: OUT -> R3 -> D1 anode, D1 cathode -> GND
    sch += w(110.16, 80, 116.84, 80)
    sch += w(116.84, 87.62, 116.84, 92.71)
    sch += w(116.84, 92.71, 120.65, 92.71)       # D1 anode
    sch += w(128.27, 92.71, 128.27, 100.33)      # D1 cathode
    # GND rail: C1.2, U1.1 GND, D1 cathode; power symbol and PWR_FLAG on it
    sch += w(84.76, 95.25, 84.76, 100.33)
    sch += w(100, 90.16, 100, 100.33)
    sch += w(84.76, 100.33, 128.27, 100.33)
    sch += g.junction(92.71, 100.33) + g.junction(95.25, 100.33) + g.junction(100, 100.33)

    def inst(*a, **k):
        return g.instance(*a, project=PROJECT, **k)

    sch += inst("Timer:NE555D", 100, 80, 0, "U1", "NE555", ["1", "2", "3", "4", "5", "6", "7", "8"],
                "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                ref_at=(105, 76), val_at=(105, 84))
    sch += inst("Device:R", 80, 67.31, 0, "R1", "10k", ["1", "2"],
                "Resistor_SMD:R_0805_2012Metric", ref_at=(81.5, 66), val_at=(81.5, 69))
    sch += inst("Device:R", 80, 83.82, 0, "R2", "47k", ["1", "2"],
                "Resistor_SMD:R_0805_2012Metric", ref_at=(81.5, 82.5), val_at=(81.5, 85.5))
    sch += inst("Device:C", 84.76, 91.44, 0, "C1", "10u", ["1", "2"],
                "Capacitor_SMD:C_0805_2012Metric", ref_at=(86.3, 90), val_at=(86.3, 93))
    sch += inst("Device:R", 116.84, 83.81, 0, "R3", "330", ["1", "2"],
                "Resistor_SMD:R_0805_2012Metric", ref_at=(118.3, 82.5), val_at=(118.3, 85.5))
    sch += inst("Device:LED", 124.46, 92.71, 180, "D1", "LED", ["1", "2"],
                "LED_SMD:LED_0805_2012Metric", ref_at=(124.46, 90), val_at=(124.46, 95.5))
    sch += inst("power:+3V3", 80, 60.96, 0, "#PWR01", "+3V3", ["1"],
                ref_at=(80, 64.77), val_at=(80, 57.15), hidden_ref=True)
    sch += inst("power:PWR_FLAG", 85.09, 60.96, 0, "#FLG01", "PWR_FLAG", ["1"],
                ref_at=(85.09, 64.77), val_at=(85.09, 55.88), hidden_ref=True)
    sch += inst("power:GND", 92.71, 100.33, 0, "#PWR02", "GND", ["1"],
                ref_at=(92.71, 104.14), val_at=(92.71, 104.14), hidden_ref=True)
    sch += inst("power:PWR_FLAG", 95.25, 100.33, 0, "#FLG02", "PWR_FLAG", ["1"],
                ref_at=(95.25, 104.14), val_at=(95.25, 96.52), hidden_ref=True)

    sch += (
        "\t(sheet_instances\n"
        '\t\t(path "/"\n'
        '\t\t\t(page "1")\n'
        "\t\t)\n"
        "\t)\n"
        "\t(embedded_fonts no)\n"
    )
    sch += ")\n"
    return sch


SYM_LIB_TABLE = g.SYM_LIB_TABLE.replace(
    '\t(lib (name "Connector_Generic")(type "KiCad")(uri "${KICAD10_SYMBOL_DIR}/Connector_Generic.kicad_sym")(options "")(descr ""))\n',
    '\t(lib (name "Timer")(type "KiCad")(uri "${KICAD10_SYMBOL_DIR}/Timer.kicad_sym")(options "")(descr ""))\n')


def main():
    os.makedirs(OUT, exist_ok=True)
    g.write_text(os.path.join(OUT, PROJECT + ".kicad_sch"), schematic_text())
    g.write_text(os.path.join(OUT, PROJECT + ".kicad_pro"), g.PRO_FILE % PROJECT)
    g.write_text(os.path.join(OUT, "sym-lib-table"), SYM_LIB_TABLE)
    print("demo written to %s" % OUT)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Generate the committed sample KiCad projects in samples/.

Run with KiCad's bundled Python (pcbnew bindings required), e.g.:

  PY=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
  $PY samples/generators/gen_samples.py

Outputs (paths relative to the repo root):

  samples/rc_led/rc_led.kicad_pro      minimal project file
  samples/rc_led/rc_led.kicad_sch      J1 -> (C1, R1 -> D1), +3V3 / GND / LED_A
  samples/rc_led/rc_led.kicad_pcb      matching board, fully routed on F.Cu
  samples/broken/erc_fail.kicad_sch    rc_led schematic with duplicate reference (ERC error)
  samples/broken/drc_fail.kicad_pcb    rc_led board + track shorting into GND (DRC error)

The schematic embeds symbol definitions extracted from the installed KiCad
symbol libraries, so it stays loadable by the KiCad version it was built
with. If you upgrade KiCad and a file stops parsing, just re-run this script.
"""

import os
import re
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SAMPLES = os.path.join(REPO, "samples")

KICAD_SS = os.environ.get(
    "KICAD_SHARED_SUPPORT",
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport",
)
SYMBOLS = os.path.join(KICAD_SS, "symbols")
FOOTPRINTS = os.path.join(KICAD_SS, "footprints")

ROOT_UUID = "0e5a1c48-6a0e-4b6e-9d1f-2c3a4b5c6d7e"  # fixed so regenerating is diff-stable


# --------------------------------------------------------------------------
# schematic helpers
# --------------------------------------------------------------------------

def balanced(text, start):
    """Return the balanced-parens s-expression starting at `start`."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    raise ValueError("unbalanced s-expression")


def symbol_def(lib, name):
    """Extract `lib:name` from the installed symbol library, converted to the
    form eeschema embeds in schematics (v9/v10 sch format)."""
    path = os.path.join(SYMBOLS, lib + ".kicad_sym")
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    marker = '(symbol "%s"' % name
    block = balanced(src, src.index(marker))
    # v10 library tokens not present in v9-era embedded symbols
    for pat in (
        r"\s*\(in_pos_files [^)]*\)",
        r"\s*\(duplicate_pin_numbers_are_jumpers [^)]*\)",
        r"\s*\(show_name (?:no|yes)\)",
        r"\s*\(do_not_autoplace (?:no|yes)\)",
        r"\s*\(embedded_fonts [^)]*\)",
    ):
        block = re.sub(pat, "", block)
    block = block.replace(marker, '(symbol "%s:%s"' % (lib, name), 1)
    block = block[:-1] + "\t\t\t(embedded_fonts no)\n\t\t)"
    return block


def pins_of(block):
    """[(number, x, y)] of a symbol definition."""
    return [
        (m.group(3), float(m.group(1)), float(m.group(2)))
        for m in re.finditer(
            r"\(pin\s+\w+\s+\w+\s*\(at ([-\d.]+) ([-\d.]+) \d+\)"
            r".*?\(number \"([^\"]+)\"",
            block,
            re.S,
        )
    ]


def fmt(v):
    return ("%g" % v)


def prop(name, value, x, y, rot=0, justify=None, hide=False):
    effects = "\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n"
    if justify:
        effects += "\t\t\t\t(justify %s)\n" % justify
    if hide:
        effects += "\t\t\t\t(hide yes)\n"
    effects += "\t\t\t)\n"
    return (
        '\t\t(property "%s" "%s"\n'
        "\t\t\t(at %s %s %d)\n"
        "%s\t\t)\n" % (name, value, fmt(x), fmt(y), rot, effects)
    )


def instance(lib_id, x, y, rot, ref, value, pins, footprint="",
             ref_at=None, val_at=None, hidden_ref=False, project="rc_led"):
    uid = uuid.uuid5(uuid.NAMESPACE_URL, "eda-agent-tools/%s/%s" % (lib_id, ref))
    ref_at = ref_at or (x + 2.54, y - 1.27)
    val_at = val_at or (x + 2.54, y + 1.27)
    s = "\t(symbol\n"
    s += '\t\t(lib_id "%s")\n' % lib_id
    s += "\t\t(at %s %s %d)\n" % (fmt(x), fmt(y), rot)
    s += "\t\t(unit 1)\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)\n"
    s += '\t\t(uuid "%s")\n' % uid
    s += prop("Reference", ref, ref_at[0], ref_at[1],
              justify=None if hidden_ref else "left", hide=hidden_ref)
    s += prop("Value", value, val_at[0], val_at[1], justify="left")
    s += prop("Footprint", footprint, x, y, hide=True)
    s += prop("Datasheet", "~", x, y, hide=True)
    for number in pins:
        s += '\t\t(pin "%s"\n\t\t\t(uuid "%s")\n\t\t)\n' % (
            number, uuid.uuid5(uid, "pin/%s" % number))
    s += (
        "\t\t(instances\n"
        '\t\t\t(project "%s"\n'
        '\t\t\t\t(path "/%s"\n'
        '\t\t\t\t\t(reference "%s")\n'
        "\t\t\t\t\t(unit 1)\n"
        "\t\t\t\t)\n"
        "\t\t\t)\n"
        "\t\t)\n" % (project, ROOT_UUID, ref)
    )
    s += "\t)\n"
    return s


def wire(x1, y1, x2, y2):
    return (
        "\t(wire\n"
        "\t\t(pts\n"
        "\t\t\t(xy %s %s) (xy %s %s)\n"
        "\t\t)\n"
        "\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type solid)\n\t\t)\n"
        '\t\t(uuid "%s")\n'
        "\t)\n" % (fmt(x1), fmt(y1), fmt(x2), fmt(y2),
                   uuid.uuid5(uuid.NAMESPACE_URL, "wire/%s,%s-%s,%s" % (x1, y1, x2, y2)))
    )


def junction(x, y):
    return (
        "\t(junction\n\t\t(at %s %s)\n\t\t(diameter 0)\n\t\t(color 0 0 0 0)\n"
        '\t\t(uuid "%s")\n\t)\n'
        % (fmt(x), fmt(y), uuid.uuid5(uuid.NAMESPACE_URL, "junction/%s,%s" % (x, y)))
    )


def schematic_text(broken=False):
    libs = [
        symbol_def("Device", "R"),
        symbol_def("Device", "C"),
        symbol_def("Device", "LED"),
        symbol_def("Connector_Generic", "Conn_01x02"),
        symbol_def("power", "+3V3"),
        symbol_def("power", "GND"),
        symbol_def("power", "PWR_FLAG"),
    ]

    # geometry assumptions this layout relies on
    assert {n: (x, y) for n, x, y in pins_of(libs[0])} == {"1": (0.0, 3.81), "2": (0.0, -3.81)}, "R pin geometry"
    assert {n: (x, y) for n, x, y in pins_of(libs[3])} == {"1": (-5.08, 0.0), "2": (-5.08, -2.54)}, "connector geometry"
    assert {n: (x, y) for n, x, y in pins_of(libs[2])} == {"1": (-3.81, 0.0), "2": (3.81, 0.0)}, "LED geometry"

    sch = "\t(kicad_sch\n"
    sch += "\t(version 20250114)\n"
    sch += '\t(generator "eeschema")\n'
    sch += '\t(generator_version "9.0")\n'
    sch += '\t(uuid "%s")\n' % ROOT_UUID
    sch += '\t(paper "A4")\n'
    sch += "\t(lib_symbols\n"
    for lib in libs:
        sch += "\t\t" + lib.replace("\n", "\n\t") + "\n"
    sch += "\t)\n"

    # wires: VCC rail -> components -> GND rail (all pin endpoints land on wires)
    sch += wire(45.72, 63.5, 45.72, 52.07)      # J1.1 riser
    sch += wire(45.72, 52.07, 71.12, 52.07)     # +3V3 rail through R1.1, ends on C1.1
    if not broken:
        sch += wire(63.5, 59.69, 69.85, 59.69)  # R1.2 -> D1 anode (kept out of broken fixture)
    sch += wire(77.47, 59.69, 77.47, 68.58)     # D1 cathode riser
    sch += wire(45.72, 66.04, 45.72, 68.58)     # J1.2 riser
    sch += wire(45.72, 68.58, 77.47, 68.58)     # GND rail
    sch += wire(71.12, 59.69, 71.12, 68.58)     # C1.2 riser
    sch += junction(63.5, 52.07)                # R1.1 taps the +3V3 rail
    sch += junction(71.12, 68.58)               # C1.2 taps the GND rail
    sch += junction(55.88, 52.07)               # +3V3 power symbol
    sch += junction(58.42, 52.07)               # PWR_FLAG (+3V3)
    sch += junction(60.96, 68.58)               # GND power symbol
    sch += junction(64.77, 68.58)               # PWR_FLAG (GND)
    sch += (
        '\t(label "LED_A"\n'
        "\t\t(at 66.04 59.69 0)\n"
        "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n"
        "\t\t\t(justify left bottom)\n\t\t)\n"
        '\t\t(uuid "%s")\n'
        "\t)\n" % uuid.uuid5(uuid.NAMESPACE_URL, "label/LED_A")
    )

    sch += instance("Device:R", 63.5, 55.88, 0, "R1", "1k", ["1", "2"],
                    "Resistor_SMD:R_0805_2012Metric",
                    ref_at=(65.024, 54.61), val_at=(65.024, 57.15))
    sch += instance("Device:C", 71.12, 55.88, 0, "C1", "100n", ["1", "2"],
                    "Capacitor_SMD:C_0805_2012Metric",
                    ref_at=(72.644, 54.61), val_at=(72.644, 57.15))
    sch += instance("Device:LED", 73.66, 59.69, 180, "D1", "LED", ["1", "2"],
                    "LED_SMD:LED_0805_2012Metric",
                    ref_at=(73.66, 57.15), val_at=(73.66, 62.23))
    sch += instance("Connector_Generic:Conn_01x02", 50.8, 63.5, 0, "J1", "PWR", ["1", "2"],
                    "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
                    ref_at=(51.435, 61.595), val_at=(51.435, 64.135))
    sch += instance("power:+3V3", 55.88, 52.07, 0, "#PWR01", "+3V3", ["1"],
                    ref_at=(55.88, 55.88), val_at=(55.88, 48.26), hidden_ref=True)
    sch += instance("power:PWR_FLAG", 58.42, 52.07, 0, "#FLG01", "PWR_FLAG", ["1"],
                    ref_at=(58.42, 55.88), val_at=(58.42, 46.99), hidden_ref=True)
    sch += instance("power:GND", 60.96, 68.58, 0, "#PWR02", "GND", ["1"],
                    ref_at=(60.96, 72.39), val_at=(60.96, 72.39), hidden_ref=True)
    sch += instance("power:PWR_FLAG", 64.77, 68.58, 0, "#FLG02", "PWR_FLAG", ["1"],
                    ref_at=(64.77, 72.39), val_at=(64.77, 64.77), hidden_ref=True)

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


# --------------------------------------------------------------------------
# pcb helper
# --------------------------------------------------------------------------

def make_pcb(broken):
    import pcbnew

    def mm(v):
        return pcbnew.FromMM(v)

    board = pcbnew.BOARD()
    nets = {}
    for name in ("+3V3", "GND", "LED_A"):
        net = pcbnew.NETINFO_ITEM(board, name)
        board.Add(net)
        nets[name] = net

    def add_fp(lib, name, ref, value, x, y, pad_nets):
        fp = pcbnew.FootprintLoad(os.path.join(FOOTPRINTS, lib), name)
        if fp is None:
            raise RuntimeError("footprint not found: %s:%s" % (lib, name))
        board.Add(fp)
        fp.SetPosition(pcbnew.VECTOR2I(mm(x), mm(y)))
        fp.SetReference(ref)
        fp.SetValue(value)
        for pad in fp.Pads():
            pad.SetNet(nets[pad_nets[pad.GetNumber()]])
        return fp

    # layout: J1 left, C1 top-right, R1 middle-right, D1 bottom-right
    add_fp("Connector_PinHeader_2.54mm.pretty", "PinHeader_1x02_P2.54mm_Vertical",
           "J1", "PWR", 105, 106, {"1": "+3V3", "2": "GND"})
    add_fp("Capacitor_SMD.pretty", "C_0805_2012Metric",
           "C1", "100n", 113, 103.5, {"1": "+3V3", "2": "GND"})
    add_fp("Resistor_SMD.pretty", "R_0805_2012Metric",
           "R1", "1k", 110.9625, 108, {"1": "+3V3", "2": "LED_A"})
    add_fp("LED_SMD.pretty", "LED_0805_2012Metric",
           "D1", "LED", 111, 113, {"1": "GND", "2": "LED_A"})

    def track(net, p1, p2, width=0.3):
        t = pcbnew.PCB_TRACK(board)
        t.SetStart(pcbnew.VECTOR2I(mm(p1[0]), mm(p1[1])))
        t.SetEnd(pcbnew.VECTOR2I(mm(p2[0]), mm(p2[1])))
        t.SetWidth(mm(width))
        t.SetLayer(pcbnew.F_Cu)
        t.SetNet(nets[net])
        board.Add(t)

    # +3V3
    track("+3V3", (105, 106), (112.05, 106))       # rail from J1.1 to above C1.1
    track("+3V3", (110.05, 106), (110.05, 108))    # riser to R1.1
    track("+3V3", (112.05, 106), (112.05, 103.5))  # riser to C1.1
    # GND
    track("GND", (105, 108.54), (105, 115.5))      # J1.2 riser
    track("GND", (105, 115.5), (113.95, 115.5))    # rail
    track("GND", (113.95, 103.5), (113.95, 115.5))  # C1.2 riser
    track("GND", (110.0625, 113), (110.0625, 115.5))  # D1.1 riser
    # LED_A
    track("LED_A", (111.875, 108), (111.9375, 113))  # R1.2 -> D1.2

    if broken:
        # deliberate error: LED_A stub from D1.2 crossing the GND rail (tracks_crossing)
        track("LED_A", (111.9375, 113), (111.9375, 117))

    outline = pcbnew.PCB_SHAPE(board)
    outline.SetShape(pcbnew.SHAPE_T_RECT)
    outline.SetStart(pcbnew.VECTOR2I(mm(100), mm(100)))
    outline.SetEnd(pcbnew.VECTOR2I(mm(130), mm(118)))
    outline.SetLayer(pcbnew.Edge_Cuts)
    outline.SetWidth(mm(0.1))
    board.Add(outline)
    return board


SYM_LIB_TABLE = """(sym_lib_table
	(version 7)
	(lib (name "Device")(type "KiCad")(uri "${KICAD10_SYMBOL_DIR}/Device.kicad_sym")(options "")(descr ""))
	(lib (name "power")(type "KiCad")(uri "${KICAD10_SYMBOL_DIR}/power.kicad_sym")(options "")(descr ""))
	(lib (name "Connector_Generic")(type "KiCad")(uri "${KICAD10_SYMBOL_DIR}/Connector_Generic.kicad_sym")(options "")(descr ""))
)
"""

FP_LIB_TABLE = """(fp_lib_table
	(version 7)
	(lib (name "Resistor_SMD")(type "KiCad")(uri "${KICAD10_FOOTPRINT_DIR}/Resistor_SMD.pretty")(options "")(descr ""))
	(lib (name "Capacitor_SMD")(type "KiCad")(uri "${KICAD10_FOOTPRINT_DIR}/Capacitor_SMD.pretty")(options "")(descr ""))
	(lib (name "LED_SMD")(type "KiCad")(uri "${KICAD10_FOOTPRINT_DIR}/LED_SMD.pretty")(options "")(descr ""))
	(lib (name "Connector_PinHeader_2.54mm")(type "KiCad")(uri "${KICAD10_FOOTPRINT_DIR}/Connector_PinHeader_2.54mm.pretty")(options "")(descr ""))
)
"""

PRO_FILE = """{
  "board": {},
  "meta": {"filename": "%s.kicad_pro", "version": 1},
  "schematic": {},
  "sheets": [],
  "text_variables": {}
}
"""


def write_text(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    # schematic
    write_text(os.path.join(SAMPLES, "rc_led", "rc_led.kicad_sch"), schematic_text())
    # broken fixture: R1.2 -> D1.A wire is missing -> unconnected pins + dangling label
    write_text(os.path.join(SAMPLES, "broken", "erc_fail.kicad_sch"), schematic_text(broken=True))

    # library tables so ERC can resolve the libraries the symbols/footprints come from
    for sub, pro in (("rc_led", "rc_led"), ("broken", "erc_fail")):
        write_text(os.path.join(SAMPLES, sub, "sym-lib-table"), SYM_LIB_TABLE)
        write_text(os.path.join(SAMPLES, sub, "fp-lib-table"), FP_LIB_TABLE)
    write_text(os.path.join(SAMPLES, "broken", "erc_fail.kicad_pro"), PRO_FILE % "erc_fail")

    # pcbs (pcbnew also creates/updates the project file next to the board)
    import pcbnew
    pcbnew.SaveBoard(os.path.join(SAMPLES, "rc_led", "rc_led.kicad_pcb"), make_pcb(False))
    pcbnew.SaveBoard(os.path.join(SAMPLES, "broken", "drc_fail.kicad_pcb"), make_pcb(True))

    print("samples written to %s" % SAMPLES)


if __name__ == "__main__":
    sys.exit(main())

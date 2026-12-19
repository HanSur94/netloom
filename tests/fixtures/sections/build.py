#!/usr/bin/env python3
"""Builds tests/fixtures/sections/sections.kicad_sch and sections.kicad_pcb.

    python3 tests/fixtures/sections/build.py

The schematic is written as text with its symbols embedded (no KiCad library
needed); its sections are then drawn with sch_model.SchModel.add_section.
The board carries a footprint for every part, all outside its outline.
Everything but the section rectangles/titles (random uuids from add_section) is
deterministic; the geometry of a rebuild is identical.
"""
import os
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "scripts", "netloom"))
import sch_model  # noqa: E402

NAME = "sections"
NS = uuid.UUID("5ec710a5-0000-4000-8000-000000000547")
SHEET = str(uuid.uuid5(NS, "sheet"))


def uid(*key):
    return str(uuid.uuid5(NS, "/".join(map(str, key))))


# ---- parts -------------------------------------------------------------------------- #
# ref, library symbol, schematic position (mm), section, board footprint kind
PARTS = [
    ("J1", "Conn", (30, 70), "Input"),
    ("D1", "Two", (90, 60), "Protection"),
    ("R1", "Two", (100, 80), "Protection"),
    ("U1", "Ic", (150, 70), "Regulator"),
    ("C1", "Two", (135, 90), "Regulator"),
    ("C2", "Two", (170, 70), "Regulator"),
    ("U2", "Ic", (230, 70), "MCU"),
    ("C3", "Two", (250, 70), "MCU"),
    ("R2", "Two", (150, 130), None),            # the one part outside every section
]
SECTIONS = ("Input", "Protection", "Regulator", "MCU")

# board pads: ref -> [(pad, dx, dy, net, pintype)]
SMD2 = lambda a, b: [(1, -0.95, 0, a, "passive"), (2, 0.95, 0, b, "passive")]  # noqa: E731


def ic_pads(vin, sig):
    """SOIC-8 style: pad 1 = vin, 2 = sig, 4 = GND, 8 = +3V3 (a power input)."""
    nets = {1: vin, 2: sig, 4: "GND", 8: "+3V3"}
    pads = []
    for i in range(4):
        pads.append((i + 1, -2.7, -1.905 + 1.27 * i, nets.get(i + 1),
                     "power_in" if i + 1 == 4 else "input"))
        pads.append((8 - i, 2.7, -1.905 + 1.27 * i, nets.get(8 - i),
                     "power_in" if 8 - i == 8 else "input"))
    return pads


BOARD = {
    "J1": ("Connector_PinHeader_2.54mm:PinHeader_1x02", True,
           [(1, 0, -1.27, "VIN", "passive"), (2, 0, 1.27, "GND", "passive")]),
    "D1": ("Diode_SMD:D_SOD-123", False, SMD2("VIN", "GND")),
    "R1": ("Resistor_SMD:R_0805_2012Metric", False, SMD2("VIN", "EN")),
    "U1": ("Package_SO:SOIC-8", False, ic_pads("VIN", "EN")),
    "C1": ("Capacitor_SMD:C_0805_2012Metric", False, SMD2("VIN", "GND")),
    "C2": ("Capacitor_SMD:C_0805_2012Metric", False, SMD2("+3V3", "GND")),
    "U2": ("Package_SO:SOIC-8", False, ic_pads("EN", "SIG1")),
    "C3": ("Capacitor_SMD:C_0805_2012Metric", False, SMD2("+3V3", "GND")),
    "R2": ("Resistor_SMD:R_0805_2012Metric", False, SMD2("SIG1", "GND")),
}
NETS = ["VIN", "GND", "+3V3", "EN", "SIG1"]
OUTLINE = (100, 100, 160, 140)       # wide: strips run left to right
OUTSIDE_ROW_Y = 200                  # every footprint starts below the outline


# ---- schematic ---------------------------------------------------------------------- #

def _pin(num, x, y, ang, kind="passive"):
    return ('(pin %s line (at %s %s %s) (length 2.54) (name "" (effects (font (size 1.27 1.27)))) '
            '(number "%s" (effects (font (size 1.27 1.27)))))' % (kind, x, y, ang, num))


def _prop(name, value, x=0, y=0, hide=False):
    return ('(property "%s" "%s" (at %s %s 0) (effects (font (size 1.27 1.27))%s))'
            % (name, value, x, y, " (hide yes)" if hide else ""))


def _lib_symbol(lib_id, ref, body, pins):
    short = lib_id.split(":")[1]
    x0, y0, x1, y1 = body
    return ('(symbol "%s" (pin_numbers (hide yes)) (pin_names (offset 0)) (exclude_from_sim no) '
            '(in_bom yes) (on_board yes) %s %s %s %s\n'
            '(symbol "%s_0_1" (rectangle (start %s %s) (end %s %s) (stroke (width 0.254) '
            '(type default)) (fill (type none))))\n(symbol "%s_1_1" %s))'
            % (lib_id, _prop("Reference", ref), _prop("Value", short),
               _prop("Footprint", "", hide=True), _prop("Datasheet", "", hide=True),
               short, x0, y0, x1, y1, short, " ".join(pins)))


LIB = {
    "Two": ("Device:C", "C", (-1.016, -2.54, 1.016, 2.54),
            [_pin(1, 0, 3.81, 270), _pin(2, 0, -3.81, 90)]),
    "Conn": ("Connector:Conn_01x02", "J", (-1.27, -2.54, 1.27, 2.54),
             [_pin(1, -3.81, 1.27, 0), _pin(2, -3.81, -1.27, 0)]),
    "Ic": ("Device:IC8", "U", (-7.62, -6.35, 7.62, 6.35),
           [_pin(i + 1, -10.16, 3.81 - 2.54 * i, 0) for i in range(4)]
           + [_pin(8 - i, 10.16, 3.81 - 2.54 * i, 180) for i in range(4)]),
}
FOOTPRINT = {"Two": "Capacitor_SMD:C_0805_2012Metric", "Conn": "Connector_PinHeader_2.54mm:"
             "PinHeader_1x02", "Ic": "Package_SO:SOIC-8"}


def schematic_text():
    lib = "\n".join(_lib_symbol(*LIB[k][:1], LIB[k][1], LIB[k][2], LIB[k][3]) for k in LIB)
    syms = []
    for ref, kind, (x, y), _sec in PARTS:
        lib_id = LIB[kind][0]
        pins = [p.split('(number "')[1].split('"')[0] for p in LIB[kind][3]]
        syms.append(
            '(symbol (lib_id "%s") (at %s %s 0) (unit 1) (exclude_from_sim no) (in_bom yes) '
            '(on_board yes) (dnp no) (uuid "%s")\n%s %s %s\n%s\n'
            '(instances (project "%s" (path "/%s" (reference "%s") (unit 1)))))'
            % (lib_id, x, y, uid("sym", ref), _prop("Reference", ref, x + 3, y - 1.27),
               _prop("Value", lib_id.split(":")[1], x + 3, y + 1.27),
               _prop("Footprint", FOOTPRINT[kind], x, y, hide=True),
               "\n".join('(pin "%s" (uuid "%s"))' % (p, uid("pin", ref, p)) for p in pins),
               NAME, SHEET, ref))
    return ('(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0")\n'
            '(uuid "%s")\n(paper "A4")\n(lib_symbols\n%s)\n%s\n(sheet_instances (path "/" '
            '(page "1")))\n(embedded_fonts no))\n' % (SHEET, lib, "\n".join(syms)))


def build_schematic(path):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(schematic_text())
    model = sch_model.SchModel.load(path, session="build-sections")
    for name in SECTIONS:
        model.add_section(name, [r for r, _k, _p, sec in PARTS if sec == name])


# ---- board -------------------------------------------------------------------------- #

def board_text():
    out = ['(kicad_pcb (version 20240108) (generator "pcbnew")\n(general (thickness 1.6))\n'
           '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n(net 0 "")']
    out += ['(net %d "%s")' % (i + 1, n) for i, n in enumerate(NETS)]
    out.append('(gr_rect (start %s %s) (end %s %s) (stroke (width 0.1) (type default)) '
               '(fill no) (layer "Edge.Cuts") (uuid "%s"))' % (*OUTLINE, uid("outline")))
    for i, (ref, _k, _p, _s) in enumerate(PARTS):
        lib, through, pads = BOARD[ref]
        body = "".join(
            '(pad "%s" %s rect (at %s %s) (size 0.8 0.9) (layers %s) %s%s(uuid "%s"))\n'
            % (n, "thru_hole" if through else "smd", dx, dy,
               '"*.Cu" "*.Mask"' if through else '"F.Cu"',
               '(net %d "%s") ' % (NETS.index(net) + 1, net) if net else "",
               '(pintype "%s") ' % pt if pt else "", uid("pad", ref, n))
            for n, dx, dy, net, pt in pads)
        out.append('(footprint "%s" (layer "F.Cu") (uuid "%s") (at %s %s)\n'
                   '(property "Reference" "%s" (at 0 -2 0) (layer "F.SilkS") (uuid "%s"))\n'
                   '(property "Value" "v" (at 0 2 0) (layer "F.Fab") (uuid "%s"))\n%s)'
                   % (lib, uid("fp", ref), 20 + 12 * i, OUTSIDE_ROW_Y, ref,
                      uid("ref", ref), uid("val", ref), body))
    return "\n".join(out) + "\n)\n"


def main(out_dir=HERE):
    build_schematic(os.path.join(out_dir, NAME + ".kicad_sch"))
    with open(os.path.join(out_dir, NAME + ".kicad_pcb"), "w", encoding="utf-8") as fh:
        fh.write(board_text())


if __name__ == "__main__":
    main()

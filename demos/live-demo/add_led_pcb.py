#!/usr/bin/env python3
"""Viewer chat 864f4500: add D2 (LED 0805) + R2 (1k) to rc_led.kicad_pcb and route them.

R2 at (120, 108), D2 at (119.975, 113); stock footprints (same libs as R1/D1).
Branch: +3V3 -> R2 -> LED2_A (vertical x=120.9125) -> D2 -> GND.
+3V3 feed detours over the top (y=101, 0.85 mm off the edge) from C1.1.
GND return drops under D1 into D1.1 (GND) pad at the bottom rail y=114.6.
Route plan audited against the live Freerouting result (see DESIGN-STATE.md).
Run under KiCad's bundled python: kicad_python.py run add_led_pcb.py
"""
import json
import os
import pcbnew

PCB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rc_led.kicad_pcb')
FP_LIB = '/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints'
board = pcbnew.LoadBoard(PCB)
mm = pcbnew.FromMM


def V(x, y):
    return pcbnew.VECTOR2I(mm(x), mm(y))


def net(name):
    n = board.FindNet(name)
    if n is None:
        n = pcbnew.NETINFO_ITEM(board, name)
        board.Add(n)
    return n


assert board.FindFootprintByReference('R2') is None, 'already applied'


def place(lib, name, ref, val, x, y):
    fp = pcbnew.FootprintLoad('%s/%s' % (FP_LIB, lib), name)
    assert fp is not None, 'footprint not found: %s/%s' % (lib, name)
    fp.SetReference(ref)
    fp.SetValue(val)
    fp.SetPosition(V(x, y))
    board.Add(fp)
    return fp


r2 = place('Resistor_SMD.pretty', 'R_0805_2012Metric', 'R2', '1k', 120.0, 108.0)
d2 = place('LED_SMD.pretty', 'LED_0805_2012Metric', 'D2', 'LED', 119.975, 113.0)
for fp, names in ((r2, {'1': '+3V3', '2': 'LED2_A'}), (d2, {'1': 'GND', '2': 'LED2_A'})):
    for pad in fp.Pads():
        pad.SetNet(net(names[pad.GetNumber()]))

SEGS = [
    ('+3V3',   (112.05, 103.5), (112.05, 101.0)),     # up from C1.1
    ('+3V3',   (112.05, 101.0), (119.0875, 101.0)),   # over the top
    ('+3V3',   (119.0875, 101.0), (119.0875, 108.0)), # down to R2.1
    ('LED2_A', (120.9125, 108.0), (120.9125, 113.0)), # R2.2 -> D2.2
    ('GND',    (119.0375, 113.0), (119.0375, 114.6)), # D2.1 down
    ('GND',    (119.0375, 114.6), (110.0625, 114.6)), # bottom rail
    ('GND',    (110.0625, 114.6), (110.0625, 113.0)), # up into D1.1 (GND) pad
]
for name, a, b in SEGS:
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(V(*a))
    t.SetEnd(V(*b))
    t.SetWidth(mm(0.3))
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(net(name))
    board.Add(t)

board.BuildConnectivity()
pcbnew.SaveBoard(PCB, board)
print(json.dumps({
    'footprints': ['R2', 'D2'],
    'tracks': len(SEGS),
    'nets': sorted(n.GetNetname() for n in board.GetNetInfo().NetsByNetcode().values() if n.GetNetname()),
}))

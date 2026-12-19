#!/usr/bin/env python3
"""Viewer chat b60c1fb0: add D3 (LED 0805) + R3 (1k) to rc_led.kicad_pcb and route them.

Third branch, mirror of the R2/D2 pattern shifted +7.5 mm right:
R3 at (127.5, 108), D3 at (127.475, 113), stock footprints (same libs as R1/D1/R2/D2).
+3V3: continue the y=101 top run from the R2 takeoff corner (119.0875,101) to
x=126.5875, then down into R3.1 - same trick as the R2 feed.
LED3_A: R3.2 -> D3.2 vertical at x=128.4125.
GND: D3.1 down to y=114.6, rail left to the existing GND rail end (119.0375,114.6).
Clearances pre-audited against live pad/track data (see DESIGN-STATE.md).
Run under KiCad's bundled python: python3 scripts/eda/kicad_python.py run add_led3_pcb.py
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


assert board.FindFootprintByReference('R3') is None, 'already applied'


def place(lib, name, ref, val, x, y):
    fp = pcbnew.FootprintLoad('%s/%s' % (FP_LIB, lib), name)
    assert fp is not None, 'footprint not found: %s/%s' % (lib, name)
    fp.SetReference(ref)
    fp.SetValue(val)
    fp.SetPosition(V(x, y))
    board.Add(fp)
    return fp


r3 = place('Resistor_SMD.pretty', 'R_0805_2012Metric', 'R3', '1k', 127.5, 108.0)
d3 = place('LED_SMD.pretty', 'LED_0805_2012Metric', 'D3', 'LED', 127.475, 113.0)
for fp, names in ((r3, {'1': '+3V3', '2': 'LED3_A'}), (d3, {'1': 'GND', '2': 'LED3_A'})):
    for pad in fp.Pads():
        pad.SetNet(net(names[pad.GetNumber()]))

SEGS = [
    ('+3V3',   (119.0875, 101.0), (126.5875, 101.0)),  # continue top run
    ('+3V3',   (126.5875, 101.0), (126.5875, 108.0)),  # down to R3.1
    ('LED3_A', (128.4125, 108.0), (128.4125, 113.0)),  # R3.2 -> D3.2
    ('GND',    (126.5375, 113.0), (126.5375, 114.6)),  # D3.1 down
    ('GND',    (126.5375, 114.6), (119.0375, 114.6)),  # rail back to D2.1 drop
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
    'footprints': ['R3', 'D3'],
    'tracks': len(SEGS),
    'nets': sorted(n.GetNetname() for n in board.GetNetInfo().NetsByNetcode().values() if n.GetNetname()),
}))

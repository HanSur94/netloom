#!/usr/bin/env python3
"""Viewer chat 9b0dba38: add D4 (LED 0805) + R4 (1k) to rc_led.kicad_pcb and route them.

Fourth branch, in the free slot between branch 1 (x=111) and branch 2 (x=120):
  R4 at (115.9125, 108) -> pad1 +3V3 at x=115.0, pad2 LED4_A at x=116.825
  D4 at (115.8875, 113) -> pad1 GND at x=114.95, pad2 LED4_A at x=116.825
Routing (all on F.Cu, same geometry as the other three branches):
  +3V3: the y=101 top run is split at x=115.0, then drops 115.0,101 -> 115.0,108 into R4.1
  LED4_A: vertical 116.825,108 -> 116.825,113
  GND: D4.1 down 114.95,113 -> 114.95,114.6, and the y=114.6 rail is split at x=114.95
Existing tracks are edited IN PLACE (no Remove(): pcbnew SWIG proxies for objects created
after a remove() are unreliable on KiCad 10).
Every new segment is pre-audited numerically against live foreign-net copper before it is
created; the script aborts if any clearance comes out below the 0.2 mm project rule.
Run: python3 scripts/eda/kicad_python.py run add_led4_pcb.py
"""
import json
import os
import math
import pcbnew

PCB = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rc_led.kicad_pcb')
FP_LIB = '/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints'
CLEAR = 0.2       # project rule (rc_led.kicad_pro net_settings Default.clearance)
MARGIN = 0.01
board = pcbnew.LoadBoard(PCB)
mm = pcbnew.FromMM
to_mm = pcbnew.ToMM


def V(x, y):
    return pcbnew.VECTOR2I(mm(x), mm(y))


def net(name):
    n = board.FindNet(name)
    if n is None:
        n = pcbnew.NETINFO_ITEM(board, name)
        board.Add(n)
    return n


assert board.FindFootprintByReference('R4') is None, 'already applied'

R4 = (115.9125, 108.0)
D4 = (115.8875, 113.0)

# ---- planned copper: (net, x1, y1, x2, y2, width)
NEW_SEGS = [
    ('+3V3',   112.05, 101.0, 115.0, 101.0, 0.3),   # edited existing run, re-stated for the audit
    ('+3V3',   115.0, 101.0, 119.0875, 101.0, 0.3),  # split remainder
    ('+3V3',   115.0, 101.0, 115.0, 108.0, 0.2),     # drop into R4.1
    ('LED4_A', 116.825, 108.0, 116.825, 113.0, 0.3),  # R4.2 -> D4.2
    ('GND',    114.95, 113.0, 114.95, 114.6, 0.3),   # D4.1 down
    ('GND',    114.95, 114.6, 119.0375, 114.6, 0.3),  # rail split, right part
    ('GND',    114.95, 114.6, 110.0625, 114.6, 0.3),  # rail split, left part
]


def seg_seg(ax, ay, bx, by, cx, cy, dx, dy):
    """min distance between two segments"""
    def pt_seg(px, py, x1, y1, x2, y2):
        vx, vy = x2 - x1, y2 - y1
        L2 = vx * vx + vy * vy
        if L2 == 0:
            return math.hypot(px - x1, py - y1)
        t = max(0.0, min(1.0, ((px - x1) * vx + (py - y1) * vy) / L2))
        return math.hypot(px - (x1 + t * vx), py - (y1 + t * vy))

    d = min(pt_seg(ax, ay, cx, cy, dx, dy), pt_seg(bx, by, cx, cy, dx, dy),
            pt_seg(cx, cy, ax, ay, bx, by), pt_seg(dx, dy, ax, ay, bx, by))
    # proper crossing -> 0
    def orient(px, py, qx, qy, rx, ry):
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)
    o1 = orient(ax, ay, bx, by, cx, cy); o2 = orient(ax, ay, bx, by, dx, dy)
    o3 = orient(cx, cy, dx, dy, ax, ay); o4 = orient(cx, cy, dx, dy, bx, by)
    if o1 * o2 < 0 and o3 * o4 < 0:
        return 0.0
    return d


def seg_rect(ax, ay, bx, by, cx, cy, hw, hh):
    """min distance between a segment and an axis-aligned rectangle (centre cx,cy)"""
    x1, x2, y1, y2 = cx - hw, cx + hw, cy - hh, cy + hh
    # endpoint inside
    for px, py in ((ax, ay), (bx, by)):
        if x1 <= px <= x2 and y1 <= py <= y2:
            return 0.0
    edges = [(x1, y1, x2, y1), (x2, y1, x2, y2), (x2, y2, x1, y2), (x1, y2, x1, y1)]
    return min(seg_seg(ax, ay, bx, by, *e) for e in edges)


# ---- live foreign copper snapshot
pads, tracks = [], []
for fp in board.GetFootprints():
    for p in fp.Pads():
        pos = p.GetPosition()
        if not p.GetNetname():
            continue
        pads.append((p.GetNetname(), fp.GetReference() + '.' + p.GetNumber(),
                     to_mm(pos.x), to_mm(pos.y), to_mm(p.GetSize().x) / 2, to_mm(p.GetSize().y) / 2))
for t in board.GetTracks():
    if isinstance(t, pcbnew.PCB_VIA):
        continue
    s, e = t.GetStart(), t.GetEnd()
    tracks.append((t.GetNetname(), to_mm(s.x), to_mm(s.y), to_mm(e.x), to_mm(e.y),
                   to_mm(t.GetWidth())))

# ---- audit each planned segment against foreign-net copper
report = []
abort = []
for name, x1, y1, x2, y2, w in NEW_SEGS:
    worst = (1e9, None)
    for pn, pr, px, py, hw, hh in pads:
        if pn == name:
            continue
        c = seg_rect(x1, y1, x2, y2, px, py, hw, hh) - w / 2
        if c < worst[0]:
            worst = (c, 'pad %s' % pr)
    for tn, tx1, ty1, tx2, ty2, tw in tracks:
        if tn == name:
            continue
        c = seg_seg(x1, y1, x2, y2, tx1, ty1, tx2, ty2) - (w + tw) / 2
        if c < worst[0]:
            worst = (c, 'track %s (%.3f,%.3f)-(%.3f,%.3f)' % (tn, tx1, ty1, tx2, ty2))
    # new segments against each other (different nets)
    for name2, u1, v1, u2, v2, w2 in NEW_SEGS:
        if name2 == name:
            continue
        c = seg_seg(x1, y1, x2, y2, u1, v1, u2, v2) - (w + w2) / 2
        if c < worst[0]:
            worst = (c, 'new %s' % name2)
    report.append({'net': name, 'seg': [x1, y1, x2, y2, w],
                   'min_clearance_mm': round(worst[0], 4), 'to': worst[1]})
    if worst[0] < CLEAR - MARGIN:
        abort.append((name, round(worst[0], 4), worst[1]))

if abort:
    print(json.dumps({'aborted': abort, 'report': report}, indent=1))
    raise SystemExit('clearance pre-audit failed')

# ---- place footprints
def place(lib, name, ref, val, x, y):
    fp = pcbnew.FootprintLoad('%s/%s' % (FP_LIB, lib), name)
    assert fp is not None, 'footprint not found: %s/%s' % (lib, name)
    fp.SetReference(ref)
    fp.SetValue(val)
    fp.SetPosition(V(x, y))
    board.Add(fp)
    return fp


r4 = place('Resistor_SMD.pretty', 'R_0805_2012Metric', 'R4', '1k', *R4)
d4 = place('LED_SMD.pretty', 'LED_0805_2012Metric', 'D4', 'LED', *D4)
for fp, names in ((r4, {'1': '+3V3', '2': 'LED4_A'}), (d4, {'1': 'GND', '2': 'LED4_A'})):
    for pad in fp.Pads():
        pad.SetNet(net(names[pad.GetNumber()]))

# ---- split the two existing runs IN PLACE (no Remove())
split_ok = {'+3V3 run': False, 'GND rail': False}
for t in board.GetTracks():
    if isinstance(t, pcbnew.PCB_VIA) or not isinstance(t, pcbnew.PCB_TRACK):
        continue
    s, e = t.GetStart(), t.GetEnd()
    pts = {(round(to_mm(s.x), 4), round(to_mm(s.y), 4)), (round(to_mm(e.x), 4), round(to_mm(e.y), 4))}
    if (t.GetNetname() == '+3V3' and t.GetLayer() == pcbnew.F_Cu
            and pts == {(112.05, 101.0), (119.0875, 101.0)}):
        t.SetEnd(V(115.0, 101.0))          # keep start side, remainder added below
        split_ok['+3V3 run'] = True
    elif (t.GetNetname() == 'GND' and t.GetLayer() == pcbnew.F_Cu
          and pts == {(119.0375, 114.6), (110.0625, 114.6)}):
        t.SetEnd(V(114.95, 114.6))
        split_ok['GND rail'] = True
assert all(split_ok.values()), split_ok

# ---- create the copper
for name, x1, y1, x2, y2, w in NEW_SEGS:
    t = pcbnew.PCB_TRACK(board)
    t.SetStart(V(x1, y1))
    t.SetEnd(V(x2, y2))
    t.SetWidth(mm(w))
    t.SetLayer(pcbnew.F_Cu)
    t.SetNet(net(name))
    board.Add(t)

board.BuildConnectivity()
pcbnew.SaveBoard(PCB, board)
print(json.dumps({
    'footprints': ['R4', 'D4'],
    'tracks_new': len(NEW_SEGS),
    'splits': split_ok,
    'audit': report,
}, indent=1))

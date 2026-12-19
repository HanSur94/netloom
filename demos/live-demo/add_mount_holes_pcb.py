#!/usr/bin/env python3
"""Viewer chat 5433ed06: 4x M3 mounting holes on the board edges (rc_led.kicad_pcb).

- H1..H4: MountingHole_3.2mm_M3_Tight (NPTH 3.2mm) from local-footprints/live-demo.pretty
  near the four board corners: (102.15,102.15) (127.85,102.15) (102.15,115.85) (127.85,115.85).
- R3/D3 (the third LED branch) nudged -3.0 mm in x (-> 124.5 / 124.475) so the right edge
  has room; its 5 segments re-routed to the same nets.
- Every new segment and every hole is audited numerically against LIVE board geometry
  before anything is written: copper gap >= 0.35 (rule 0.2), hole wall >= 0.55,
  hole-to-foreign-courtyard >= 2.2 (courtyard overlap is error-severity here).

Run: python3 scripts/eda/kicad_python.py run add_mount_holes_pcb.py [--dry]
"""
import json
import os
import math
import sys

import pcbnew

HERE = os.path.dirname(os.path.abspath(__file__))
PCB = HERE + '/rc_led.kicad_pcb'
LOCAL_FP = HERE + '/local-footprints/live-demo.pretty'
DRY = '--dry' in sys.argv

board = pcbnew.LoadBoard(PCB)
mm, tomm = pcbnew.FromMM, pcbnew.ToMM


def V(x, y):
    return pcbnew.VECTOR2I(mm(x), mm(y))


# ---------------------------------------------------------------- geometry
def p_seg(px, py, ax, ay, bx, by):
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    L2 = vx * vx + vy * vy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / L2))
    return math.hypot(px - ax - t * vx, py - ay - t * vy)


def p_rect(px, py, r):
    x0, y0, x1, y1 = r
    dx = max(x0 - px, 0.0, px - x1)
    dy = max(y0 - py, 0.0, py - y1)
    return math.hypot(dx, dy)


def _o(px, py, qx, qy, rx, ry):
    return (qx - px) * (ry - py) - (qy - py) * (rx - px)


def seg_seg(a, b):
    (ax, ay), (bx, by) = a
    (cx, cy), (dx, dy) = b
    o1 = _o(ax, ay, bx, by, cx, cy)
    o2 = _o(ax, ay, bx, by, dx, dy)
    o3 = _o(cx, cy, dx, dy, ax, ay)
    o4 = _o(cx, cy, dx, dy, bx, by)
    if ((o1 > 0) != (o2 > 0)) and ((o3 > 0) != (o4 > 0)):
        return 0.0
    return min(p_seg(ax, ay, cx, cy, dx, dy), p_seg(bx, by, cx, cy, dx, dy),
               p_seg(cx, cy, ax, ay, bx, by), p_seg(dx, dy, ax, ay, bx, by))


def seg_rect(a, r):
    if seg_seg(a, ((r[0], r[1]), (r[2], r[1]))) == 0 or \
       seg_seg(a, ((r[2], r[1]), (r[2], r[3]))) == 0 or \
       seg_seg(a, ((r[2], r[3]), (r[0], r[3]))) == 0 or \
       seg_seg(a, ((r[0], r[3]), (r[0], r[1]))) == 0:
        return 0.0
    return min(p_seg(r[0], r[1], *a[0], *a[1]), p_seg(r[2], r[1], *a[0], *a[1]),
               p_seg(r[2], r[3], *a[0], *a[1]), p_seg(r[0], r[3], *a[0], *a[1]),
               p_rect(*a[0], r), p_rect(*a[1], r))


# ---------------------------------------------------------------- live copper
def bb_rect(bb):
    x0 = tomm(bb.GetX())
    y0 = tomm(bb.GetY())
    return (x0, y0, x0 + tomm(bb.GetWidth()), y0 + tomm(bb.GetHeight()))


def collect(board):
    items = []  # {'kind','net','ref','geom','hw'}
    for t in board.GetTracks():
        if t.GetClass() == 'PCB_VIA':
            raise SystemExit('unexpected via on board')
        items.append({'kind': 'seg', 'net': t.GetNetname(),
                      'a': (tomm(t.GetStart().x), tomm(t.GetStart().y)),
                      'b': (tomm(t.GetEnd().x), tomm(t.GetEnd().y)),
                      'hw': tomm(t.GetWidth()) / 2.0})
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            items.append({'kind': 'rect', 'net': pad.GetNetname(),
                          'ref': fp.GetReference(), 'geom': bb_rect(pad.GetBoundingBox()),
                          'hw': 0.0})
    return items


def gap_item(probe, item):
    """probe: ('seg', a, b, hw) or ('pt', p, r) -> copper gap in mm (never < 0)."""
    if probe[0] == 'seg':
        _, a, b, hw = probe
        d = seg_seg((a, b), (item['a'], item['b'])) if item['kind'] == 'seg' else seg_rect((a, b), item['geom'])
    else:
        _, p, r = probe
        d = (p_seg(p[0], p[1], *item['a'], *item['b']) if item['kind'] == 'seg'
             else p_rect(p[0], p[1], item['geom']))
        hw = r
    return max(0.0, d - hw - item['hw'])


# ---------------------------------------------------------------- plan
MOVES = {'R3': (124.5, 108.0), 'D3': (124.475, 113.0)}
SEGS_OLD = [
    ('GND', (126.5375, 114.6), (119.0375, 114.6)),
    ('GND', (126.5375, 113.0), (126.5375, 114.6)),
    ('+3V3', (119.0875, 101.0), (126.5875, 101.0)),
    ('+3V3', (126.5875, 101.0), (126.5875, 108.0)),
    ('LED3_A', (128.4125, 108.0), (128.4125, 113.0)),
]
SEGS_NEW = [
    ('GND', (123.5375, 114.6), (119.0375, 114.6), 0.3),
    ('GND', (123.5375, 113.0), (123.5375, 114.6), 0.3),
    ('+3V3', (119.0875, 101.0), (123.5875, 101.0), 0.3),
    ('+3V3', (123.5875, 101.0), (123.5875, 108.0), 0.3),
    ('LED3_A', (125.4125, 108.0), (125.4125, 113.0), 0.3),
]
HOLES = [('H1', 102.15, 102.15), ('H2', 127.85, 102.15),
         ('H3', 102.15, 115.85), ('H4', 127.85, 115.85)]
R_HOLE, CRTYD_R = 1.6, 2.2
EDGE = (100.0, 100.0, 130.0, 118.0)

# ---------------------------------------------------------------- guards
assert board.FindFootprintByReference('H1') is None, 'mounting holes already applied'
r3 = board.FindFootprintByReference('R3')
d3 = board.FindFootprintByReference('D3')
assert (tomm(r3.GetPosition().x), tomm(r3.GetPosition().y)) == (127.5, 108.0), 'R3 already moved'
assert (tomm(d3.GetPosition().x), tomm(d3.GetPosition().y)) == (127.475, 113.0), 'D3 already moved'

# ---------------------------------------------------------------- future state
cur = collect(board)
old_seg_ix = []
for i, it in enumerate(cur):
    if it['kind'] != 'seg':
        continue
    for net, a, b in SEGS_OLD:
        if it['net'] == net and ({it['a'], it['b']} == {a, b}):
            old_seg_ix.append(i)
assert len(old_seg_ix) == 5, 'expected exactly 5 old segments, found %d' % len(old_seg_ix)

future = [it for i, it in enumerate(cur)
          if i not in old_seg_ix
          and not (it['kind'] == 'rect' and it['ref'] in MOVES)]
for ref, (nx, ny) in MOVES.items():
    fp = r3 if ref == 'R3' else d3
    dx, dy = nx - tomm(fp.GetPosition().x), ny - tomm(fp.GetPosition().y)
    for pad in fp.Pads():
        x0, y0, x1, y1 = bb_rect(pad.GetBoundingBox())
        future.append({'kind': 'rect', 'net': pad.GetNetname(), 'ref': ref,
                       'geom': (x0 + dx, y0 + dy, x1 + dx, y1 + dy), 'hw': 0.0})
for net, a, b, w in SEGS_NEW:
    future.append({'kind': 'seg', 'net': net, 'a': a, 'b': b, 'hw': w / 2.0})

# courtyards (live, then shift the moved parts)
crtyds = []
for fp in board.GetFootprints():
    poly = fp.GetCourtyard(pcbnew.F_CrtYd)
    if poly.OutlineCount() > 0:
        crtyds.append([fp.GetReference(), bb_rect(poly.BBox())])
for ref, (nx, ny) in MOVES.items():
    fp = r3 if ref == 'R3' else d3
    dx, dy = nx - tomm(fp.GetPosition().x), ny - tomm(fp.GetPosition().y)
    for c in crtyds:
        if c[0] == ref:
            c[1] = (c[1][0] + dx, c[1][1] + dy, c[1][2] + dx, c[1][3] + dy)

report = {'segments': [], 'holes': []}

# audit 1: new segments vs foreign-net copper
COPPER_MIN = 0.35
ok = True
for net, a, b, w in SEGS_NEW:
    worst, worst_it = 1e9, None
    for it in future:
        if it['net'] == net:
            continue
        g = gap_item(('seg', a, b, w / 2.0), it)
        if g < worst:
            worst, worst_it = g, {k: it[k] for k in ('kind', 'net', 'ref') if k in it}
    report['segments'].append({'net': net, 'a': a, 'b': b, 'min_gap': round(worst, 3),
                               'vs': worst_it})
    if worst < COPPER_MIN:
        ok = False

# audit 2: holes vs copper, board edge, foreign courtyards
for name, cx, cy in HOLES:
    wall = min(cx - EDGE[0], EDGE[2] - cx, cy - EDGE[1], EDGE[3] - cy) - R_HOLE
    worst, worst_it = 1e9, None
    for it in future:
        g = gap_item(('pt', (cx, cy), R_HOLE), it)
        if g < worst:
            worst, worst_it = g, {k: it[k] for k in ('kind', 'net', 'ref') if k in it}
    cworst, cworst_ref = 1e9, None
    for ref, r in crtyds:
        d = p_rect(cx, cy, r)
        if d < cworst:
            cworst, cworst_ref = d, ref
    report['holes'].append({'ref': name, 'pos': (cx, cy), 'wall_mm': round(wall, 3),
                            'copper_gap_mm': round(worst, 3), 'vs': worst_it,
                            'courtyard_mm': round(cworst, 3), 'courtyard_vs': cworst_ref,
                            'courtyard_gap_mm': round(cworst - CRTYD_R, 3)})
    if wall < 0.55 or worst < COPPER_MIN or cworst < CRTYD_R:
        ok = False

report['pass'] = ok
print(json.dumps(report, indent=1, default=str))
if not ok:
    raise SystemExit('AUDIT FAILED - nothing written')
if DRY:
    print('DRY RUN - nothing written')
    raise SystemExit(0)

# ---------------------------------------------------------------- apply
# The 5 segments are 1:1 the same nets - edit endpoints IN PLACE (no Remove/Add:
# board.Remove() corrupts SWIG proxies for objects created afterwards).
nav = 0
for t in board.GetTracks():
    if t.GetClass() == 'PCB_VIA':
        continue
    a = (tomm(t.GetStart().x), tomm(t.GetStart().y))
    b = (tomm(t.GetEnd().x), tomm(t.GetEnd().y))
    for (net, oa, ob), (net2, na, nb, w) in zip(SEGS_OLD, SEGS_NEW):
        if t.GetNetname() == net and {a, b} == {oa, ob}:
            t.SetStart(V(*na))
            t.SetEnd(V(*nb))
            nav += 1
            break
assert nav == 5, 'expected 5 segments remapped, got %d' % nav

for ref, (nx, ny) in MOVES.items():
    (r3 if ref == 'R3' else d3).SetPosition(V(nx, ny))

io = pcbnew.PCB_IO_KICAD_SEXPR()
fps = []
for name, cx, cy in HOLES:
    fp = io.FootprintLoad(LOCAL_FP, 'MountingHole_3.2mm_M3_Tight')
    assert hasattr(fp, 'SetReference'), 'footprint load degraded (SWIG)'
    fp.SetReference(name)
    fp.SetValue('MountingHole M3')
    fp.SetPosition(V(cx, cy))
    fps.append(fp)
for fp in fps:
    board.Add(fp)

board.BuildConnectivity()
pcbnew.SaveBoard(PCB, board)
print('APPLIED + SAVED')

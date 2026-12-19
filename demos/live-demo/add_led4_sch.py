#!/usr/bin/env python3
"""Viewer chat 9b0dba38: add a FOURTH LED branch (R4 1k + D4 LED) to rc_led.kicad_sch.

Also repairs the invalid `(bus ...)` block left by the interactive viewer edit at
14:46 (6-point curve, no bus entries) which made the schematic unloadable.

Layout mirrors the R3/D3 branch (which sits at x=99.06 / x=109.22 after the
interactive move):
  R4 at (119.38, 48.26)  -> pin1 119.38,44.45 (+3V3 drop), pin2 119.38,52.07
  D4 at (129.54, 59.69, 180) -> A 125.73,59.69, K 133.35,59.69
  +3V3 rail extended 99.06,40.64 -> 119.38,40.64 (junction at the old corner)
  LED4_A between R4.2 and D4.A with a label
  GND: D4.K down to y=68.58, left to the existing GND rail end at 113.03 (junction)

Refuses to run twice.
"""
import re
import uuid

SCH = 'rc_led.kicad_sch'
src = open(SCH).read()
assert '(reference "R4")' not in src and '(reference "D4")' not in src, 'already applied'

BUS = ('\t(bus\n\t\t(pts\n\t\t\t(xy 43.18 34.29) (xy 60.96 31.75) (xy 55.88 40.64) '
       '(xy 43.18 38.1) (xy 43.18 34.29) (xy 43.18 34.29)\n\t\t)\n\t\t(stroke\n\t\t\t(width 0)\n'
       '\t\t\t(type solid)\n\t\t)\n\t\t(uuid "9a35f835-6e0a-4afa-a933-d85ca51e1eca")\n\t)\n')
assert BUS in src, 'bus block anchor missing'
src = src.replace(BUS, '', 1)


def extract(start, end_markers):
    i = src.index(start)

    def idx(m):
        try:
            return src.index(m, i + 1)
        except ValueError:
            return len(src)

    j = min(idx(m) for m in end_markers)
    return src[i:j]


def fresh_uuids(text):
    return re.sub(r'\(uuid "[0-9a-fA-F-]{36}"\)', lambda m: '(uuid "%s")' % uuid.uuid4(), text)


def wire(x1, y1, x2, y2):
    return ('\t(wire\n\t\t(pts\n\t\t\t(xy %s %s) (xy %s %s)\n\t\t)\n'
            '\t\t(stroke\n\t\t\t(width 0)\n\t\t\t(type solid)\n\t\t)\n'
            '\t\t(uuid "%s")\n\t)\n') % (x1, y1, x2, y2, uuid.uuid4())


def junction(x, y):
    return ('\t(junction\n\t\t(at %s %s)\n\t\t(diameter 0)\n\t\t(color 0 0 0 0)\n'
            '\t\t(uuid "%s")\n\t)\n') % (x, y, uuid.uuid4())


def label(text, x, y):
    return ('\t(label "%s"\n\t\t(at %s %s 0)\n\t\t(effects\n\t\t\t(font\n'
            '\t\t\t\t(size 1.27 1.27)\n\t\t\t)\n\t\t\t(justify left bottom)\n\t\t)\n'
            '\t\t(uuid "%s")\n\t)\n') % (text, x, y, uuid.uuid4())


graphics = ''.join([
    junction(99.06, 40.64),
    junction(113.03, 68.58),
    wire(99.06, 40.64, 119.38, 40.64),
    wire(119.38, 40.64, 119.38, 44.45),
    wire(119.38, 52.07, 119.38, 59.69),
    wire(119.38, 59.69, 125.73, 59.69),
    label('LED4_A', 121.92, 59.69),
    wire(133.35, 59.69, 133.35, 68.58),
    wire(133.35, 68.58, 113.03, 68.58),
])

r3 = extract('\t(symbol\n\t\t(lib_id "Device:R")\n\t\t(at 99.06 48.26 0)',
             ['\n\t(symbol\n', '\n\t(sheet_instances'])
r4 = r3
for old, new in [
    ('(at 99.06 48.26 0)', '(at 119.38 48.26 0)'),
    ('(property "Reference" "R3"', '(property "Reference" "R4"'),
    ('(at 100.584 46.99 0)', '(at 120.904 46.99 0)'),
    ('(at 100.584 49.53 0)', '(at 120.904 49.53 0)'),
    ('(reference "R3")', '(reference "R4")'),
]:
    assert old in r4, old
    r4 = r4.replace(old, new)
r4 = fresh_uuids(r4)

d3 = extract('\t(symbol\n\t\t(lib_id "Device:LED")\n\t\t(at 109.22 59.69 180)',
             ['\n\t(symbol\n', '\n\t(sheet_instances'])
d4 = d3
for old, new in [
    ('(at 109.22 59.69 180)', '(at 129.54 59.69 180)'),
    ('(property "Reference" "D3"', '(property "Reference" "D4"'),
    ('(at 109.22 57.15 0)', '(at 129.54 57.15 0)'),
    ('(at 109.22 62.23 0)', '(at 129.54 62.23 0)'),
    ('(at 109.22 59.69 0)', '(at 129.54 59.69 0)'),
    ('(reference "D3")', '(reference "D4")'),
]:
    assert old in d4, old
    d4 = d4.replace(old, new)
d4 = fresh_uuids(d4)

assert src.count('\t(symbol\n\t\t(lib_id "Device:R")') == 3, 'expected R1+R2+R3'
assert src.count('\t(symbol\n\t\t(lib_id "Device:LED")') == 3, 'expected D1+D2+D3'
out = src.replace('\t(sheet_instances', graphics + r4 + '\n' + d4 + '\n\t(sheet_instances', 1)
assert out != src
assert out.count('\t(symbol\n\t\t(lib_id "Device:R")') == 4
assert out.count('\t(symbol\n\t\t(lib_id "Device:LED")') == 4
assert '(bus' not in out
open(SCH, 'w').write(out)
print('ok: invalid bus removed; R4 + D4 + LED4_A added to %s' % SCH)

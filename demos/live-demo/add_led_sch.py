#!/usr/bin/env python3
"""Viewer chat 864f4500: add a second LED branch (R2 1k + D2 LED) to rc_led.kicad_sch.

Mirrors the existing R1/D1 symbol blocks (same embedded lib symbols, same layout
deltas): R2 at (81.28 55.88), D2 at (91.44 59.69, 180deg); rail extensions +
label LED2_A. Refuses to run twice.
"""
import re
import uuid

SCH = 'rc_led.kicad_sch'
src = open(SCH).read()
assert '(reference "R2")' not in src and '(reference "D2")' not in src, 'already applied'


def extract(start, end_markers):
    i = src.index(start)
    j = min(src.index(m, i + 1) for m in end_markers)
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


# --- new graphics: extend +3V3 rail to R2.1, R2.2->D2.A, D2.K->GND rail; LED2_A label
graphics = ''.join([
    junction(71.12, 52.07),          # C1.1 pin + rail extension
    junction(77.47, 68.58),          # GND rail extension
    wire(71.12, 52.07, 81.28, 52.07),
    wire(81.28, 59.69, 87.63, 59.69),
    wire(95.25, 59.69, 95.25, 68.58),
    wire(77.47, 68.58, 95.25, 68.58),
    label('LED2_A', 83.82, 59.69),
])

# --- R2: derived from the R1 block
r1 = extract('\t(symbol\n\t\t(lib_id "Device:R")\n\t\t(at 63.5 55.88 0)',
             ['\n\t(symbol\n', '\n\t(sheet_instances'])
r2 = r1
for old, new in [
    ('(at 63.5 55.88 0)', '(at 81.28 55.88 0)'),
    ('(property "Reference" "R1"', '(property "Reference" "R2"'),
    ('(at 65.024 54.61 0)', '(at 82.804 54.61 0)'),
    ('(at 65.024 57.15 0)', '(at 82.804 57.15 0)'),
    ('(reference "R1")', '(reference "R2")'),
]:
    assert old in r2, old
    r2 = r2.replace(old, new)
r2 = fresh_uuids(r2)

# --- D2: derived from the D1 block (LED at 180deg: K right -> GND, A left -> LED2_A)
d1 = extract('\t(symbol\n\t\t(lib_id "Device:LED")\n\t\t(at 73.66 59.69 180)',
             ['\n\t(symbol\n', '\n\t(sheet_instances'])
d2 = d1
for old, new in [
    ('(at 73.66 59.69 180)', '(at 91.44 59.69 180)'),
    ('(property "Reference" "D1"', '(property "Reference" "D2"'),
    ('(at 73.66 57.15 0)', '(at 91.44 57.15 0)'),
    ('(at 73.66 62.23 0)', '(at 91.44 62.23 0)'),
    ('(at 73.66 59.69 0)', '(at 91.44 59.69 0)'),
    ('(reference "D1")', '(reference "D2")'),
]:
    assert old in d2, old
    d2 = d2.replace(old, new)
d2 = fresh_uuids(d2)

anchor_r = '\t(symbol\n\t\t(lib_id "Device:R")'
anchor_led = '\t(symbol\n\t\t(lib_id "Device:LED")'
assert src.count(anchor_r) == 1 and src.count(anchor_led) == 1
out = src.replace(anchor_r, graphics + anchor_r, 1)
out = out.replace('\t(sheet_instances', r2 + '\n' + d2 + '\n\t(sheet_instances', 1)
assert out != src
assert out.count(anchor_r) == 2 and out.count(anchor_led) == 2
open(SCH, 'w').write(out)
print('ok: R2 + D2 + LED2_A added to %s' % SCH)

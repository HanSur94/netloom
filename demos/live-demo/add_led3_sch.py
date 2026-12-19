#!/usr/bin/env python3
"""Viewer chat b60c1fb0: add a THIRD LED branch (R3 1k + D3 LED) to rc_led.kicad_sch.

Copies the existing R2/D2 symbol blocks with a +17.78 mm x offset (same spacing
as R1->R2), extends the +3V3 and GND rails with junctions at the R2/D2 taps,
adds label LED3_A. Refuses to run twice.
"""
import re
import uuid

SCH = 'rc_led.kicad_sch'
src = open(SCH).read()
assert '(reference "R3")' not in src and '(reference "D3")' not in src, 'already applied'
DX = 17.78


def extract(start, end_markers):
    i = src.index(start)

    def idx(m):
        try:
            return src.index(m, i + 1)
        except ValueError:
            return len(src)  # last symbol in file: no following block marker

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


# --- new graphics: tee +3V3 rail at R2.1 (81.28,52.07) out to R3.1; R3.2->D3.A;
#     D3.K down to the GND rail (~y=68.58), tee at D2's tap (95.25,68.58)
graphics = ''.join([
    junction(81.28, 52.07),           # +3V3 rail tee (R2.1 pin)
    junction(95.25, 68.58),           # GND rail tee (D2 drop)
    wire(81.28, 52.07, 99.06, 52.07),
    wire(99.06, 59.69, 105.41, 59.69),
    wire(113.03, 59.69, 113.03, 68.58),
    wire(95.25, 68.58, 113.03, 68.58),
    label('LED3_A', 101.6, 59.69),
])

# --- R3: derived from the R2 block
r2 = extract('\t(symbol\n\t\t(lib_id "Device:R")\n\t\t(at 81.28 55.88 0)',
             ['\n\t(symbol\n', '\n\t(sheet_instances'])
r3 = r2
for old, new in [
    ('(at 81.28 55.88 0)', '(at 99.06 55.88 0)'),
    ('(property "Reference" "R2"', '(property "Reference" "R3"'),
    ('(at 82.804 54.61 0)', '(at 100.584 54.61 0)'),
    ('(at 82.804 57.15 0)', '(at 100.584 57.15 0)'),
    ('(reference "R2")', '(reference "R3")'),
]:
    assert old in r3, old
    r3 = r3.replace(old, new)
r3 = fresh_uuids(r3)

# --- D3: derived from the D2 block (180deg: pin2/A left -> LED3_A, pin1/K right -> GND)
d2 = extract('\t(symbol\n\t\t(lib_id "Device:LED")\n\t\t(at 91.44 59.69 180)',
             ['\n\t(symbol\n', '\n\t(sheet_instances'])
d3 = d2
for old, new in [
    ('(at 91.44 59.69 180)', '(at 109.22 59.69 180)'),
    ('(property "Reference" "D2"', '(property "Reference" "D3"'),
    ('(at 91.44 57.15 0)', '(at 109.22 57.15 0)'),
    ('(at 91.44 62.23 0)', '(at 109.22 62.23 0)'),
    ('(at 91.44 59.69 0)', '(at 109.22 59.69 0)'),
    ('(reference "D2")', '(reference "D3")'),
]:
    assert old in d3, old
    d3 = d3.replace(old, new)
d3 = fresh_uuids(d3)

anchor_r = '\t(symbol\n\t\t(lib_id "Device:R")'
anchor_led = '\t(symbol\n\t\t(lib_id "Device:LED")'
assert src.count(anchor_r) == 2 and src.count(anchor_led) == 2, 'expected R1+R2 and D1+D2'
out = src.replace(anchor_r, graphics + anchor_r, 1)
out = out.replace('\t(sheet_instances', r3 + '\n' + d3 + '\n\t(sheet_instances', 1)
assert out != src
assert out.count(anchor_r) == 3 and out.count(anchor_led) == 3
open(SCH, 'w').write(out)
print('ok: R3 + D3 + LED3_A added to %s' % SCH)

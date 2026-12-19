"""The 'sot' pad layout of part_gen: uneven sides and a wide tab."""
import json
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
import part_data  # noqa: E402
import part_gen as pg  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "part_gen")
PAD_RE = re.compile(r'\(pad "(\d+)" \w+ \w+ \(at ([-\d.]+) ([-\d.]+)\) \(size ([-\d.]+) ([-\d.]+)\)')


def sot(sides, pitch=0.95, tab=None, **extra):
    d = {"layout": "sot", "sides": list(sides), "pitch": pitch, "pad_w": 1.0,
         "pad_h": 0.6, "span": 2.2, "body_w": 1.6, "body_h": 2.9, "smd": True,
         "pad_count": sum(sides) + (1 if tab else 0), "tab": tab}
    d.update(extra)
    return d


def facts(dims):
    return {"mpn": "X1", "package": "SOT-X", "pins": [], "dims": dims}


def pads_of(dims):
    _name, text = pg.gen_footprint_rows(facts(dims))
    return {int(n): (float(x), float(y), float(w), float(h))
            for n, x, y, w, h in PAD_RE.findall(text)}


def test_2_plus_1():
    p = pads_of(sot([2, 1]))
    assert len(p) == 3
    assert p[1][1] == pytest.approx(-0.95, abs=1e-6)
    assert p[2][1] == pytest.approx(0.95, abs=1e-6)
    assert p[1][0] == p[2][0] < 0
    assert p[3][0] > 0 and p[3][1] == pytest.approx(0, abs=1e-6)


def test_3_plus_2():
    p = pads_of(sot([3, 2]))
    assert len(p) == 5
    assert [p[i][1] for i in (1, 2, 3)] == pytest.approx([-0.95, 0, 0.95], abs=1e-6)
    assert p[4][1] == pytest.approx(0.95, abs=1e-6)
    assert p[5][1] == pytest.approx(-0.95, abs=1e-6)
    assert all(p[i][0] > 0 for i in (4, 5)) and all(p[i][0] < 0 for i in (1, 2, 3))
    assert not [i for i in (4, 5) if abs(p[i][1]) < 1e-6]


def test_3_plus_3():
    p = pads_of(sot([3, 3]))
    assert len(p) == 6
    assert [p[i][1] for i in (1, 2, 3)] == pytest.approx([-0.95, 0, 0.95], abs=1e-6)
    assert [p[i][1] for i in (4, 5, 6)] == pytest.approx([0.95, 0, -0.95], abs=1e-6)


def test_tab():
    p = pads_of(sot([3, 0], pitch=2.3, tab=[3.3, 3.4]))
    assert len(p) == 4
    assert [p[i][1] for i in (1, 2, 3)] == pytest.approx([-2.3, 0, 2.3], abs=1e-6)
    assert p[1][2:] == p[2][2:] == p[3][2:]
    assert p[4][0] > 0 and p[4][1] == pytest.approx(0, abs=1e-6)
    assert p[4][3] > p[1][3]


def test_gen_footprint_forwards_and_courtyard():
    f = facts(sot([3, 0], pitch=2.3, tab=[3.3, 3.4], span=6.3))
    name, text = pg.gen_footprint(f)
    assert (name, text) == pg.gen_footprint_rows(f)
    assert pg.balanced_sexp(text)
    crt = re.findall(r'\(fp_line \(start ([-\d.]+) ([-\d.]+)\) \(end ([-\d.]+) ([-\d.]+)\) '
                     r'\(stroke \(width 0.05\) \(type solid\)\) \(layer "F.CrtYd"\)', text)
    cx = max(abs(float(v[0])) for v in crt)
    cy = max(abs(float(v[1])) for v in crt)
    for x, y, w, h in pads_of(f["dims"]).values():
        assert abs(x) + w / 2 <= cx and abs(y) + h / 2 <= cy


@pytest.mark.parametrize("name", ["SOIC-8", "TSSOP-20", "DIP-8", "QFN-32-EP", "data-dual", "chip-r"])
def test_existing_output_unchanged(name):
    with open(os.path.join(FIX, name + ".facts.json")) as fh:
        f = json.load(fh)
    with open(os.path.join(FIX, name + ".kicad_mod")) as fh:
        ref = fh.read()
    assert pg.gen_footprint(f)[1] == ref
    if f["dims"].get("layout"):
        assert pg.gen_footprint_rows(f)[1] == ref


def part(dims, pins):
    return {"part": "X1", "package": "ZZZ-9", "pins": [
        {"number": i + 1, "name": "P%d" % (i + 1), "type": "passive"} for i in range(pins)],
        "dims": dims}


def data_dims(**kw):
    d = {"layout": "sot", "sides": [3, 0], "tab_pad_mm": [3.3, 3.4], "pad_count": 4,
         "pitch_mm": 2.3, "pad_size_mm": [1.5, 0.95], "body_size_mm": [3.5, 6.5],
         "row_span_mm": 6.3, "smd": True}
    d.update(kw)
    return d


def test_part_data_accepts_sot_and_counts_tab():
    ok = part_data.validate(part(data_dims(), 4))
    assert ok["errors"] == [] and ok["warnings"] == []
    warn = part_data.validate(part(data_dims(), 3))
    assert warn["errors"] == [] and any("4 pad" in w for w in warn["warnings"])
    dims = part_data.facts(part(data_dims(), 4))["dims"]
    assert dims["layout"] == "sot" and dims["tab"] == [3.3, 3.4]
    assert pg.gen_footprint(part_data.facts(part(data_dims(), 4)))[1]


def test_part_data_rejects_inconsistent_sot():
    bad = part_data.validate(part(data_dims(pad_count=5), 5))
    assert bad["errors"]
    bad = part_data.validate(part(data_dims(sides=[4, 0], pad_count=5), 5))
    assert bad["errors"]

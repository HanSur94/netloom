#!/usr/bin/env python3
"""assert checks for part_gen.py (python3 tests/test_part_gen.py) - canned
fixtures only, no network."""
import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import part_gen as pg  # noqa: E402

# canned 3-pin SOT-23 transistor: 1=B 2=E 3=C
PINS = [{"number": 1, "name": "B", "type": "input"},
        {"number": 2, "name": "E", "type": "passive"},
        {"number": 3, "name": "C", "type": "passive"}]
DIMS = {"body_w": 2.9, "body_h": 1.3, "pad_w": 1.0, "pad_h": 0.6,
        "pitch": 0.95, "pad_count": 3, "smd": True}
FACTS = {"mpn": "MMBT3904", "lcsc": "C2040", "manufacturer": "onsemi",
         "desc": "NPN transistor 40V 200mA",
         "datasheet": "https://example.com/mmbt3904.pdf",
         "package": "SOT-23", "pins": PINS, "dims": DIMS}
CANNED_DETAIL = {"mpn": "MMBT3904", "manufacturer": "onsemi", "package": "SOT-23",
                 "desc": "NPN transistor 40V 200mA",
                 "datasheet": "https://example.com/mmbt3904.pdf"}


def exits(fn, *args, **kwargs):
    """Run fn expecting SystemExit; returns (code, stderr text)."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            fn(*args, **kwargs)
    except SystemExit as exc:
        return exc.code, err.getvalue()
    raise AssertionError("expected SystemExit from %s" % fn.__name__)


def pin_rows(text):
    """-> [(type, x, y, angle, name, number), ...] in file order."""
    return [(m.group(1), float(m.group(2)), float(m.group(3)), int(m.group(4)),
             m.group(5), m.group(6)) for m in re.finditer(
                 r'\(pin (\w+) line\s*\(at (-?[\d.]+) (-?[\d.]+) (\d+)\)'
                 r'[\s\S]*?\(name "([^"]+)"[\s\S]*?\(number "([^"]+)"', text)]


def main():
    # ---- symbol generator: sides by type, numeric order, properties
    name, sym = pg.gen_symbol(FACTS, "SOT-23")
    assert name == "MMBT3904" and pg.balanced_sexp(sym), sym
    rows = pin_rows(sym)
    assert [(r[4], r[5]) for r in rows] == [("B", "1"), ("E", "2"), ("C", "3")]
    by_name = {r[4]: r for r in rows}
    assert by_name["B"][1] < 0 and by_name["B"][0] == "input"  # inputs left
    assert by_name["E"][1] > 0 and by_name["C"][1] > 0          # rest right
    assert by_name["E"][2] > by_name["C"][2]                    # numeric top->bottom
    for prop in ('(property "Value" "MMBT3904"', '(property "Datasheet" '
                 '"https://example.com/mmbt3904.pdf"',
                 '(property "Manufacturer" "onsemi"', '(property "LCSC" "C2040"',
                 '(property "Footprint" "parts:SOT-23"'):
        assert prop in sym, prop
    assert '(pin passive line' in sym          # electrical types pass through

    # multiple pins per side keep numeric order top to bottom
    p4 = [{"number": 4, "name": "GND", "type": "power_in"},
          {"number": 3, "name": "VCC", "type": "power_in"},
          {"number": 2, "name": "Y", "type": "output"},
          {"number": 1, "name": "A", "type": "input"}]
    _, sym4 = pg.gen_symbol(dict(FACTS, pins=p4, mpn="74HC1G04"))
    rows4 = pin_rows(sym4)
    assert [(r[4], r[1] > 0) for r in rows4] == \
        [("A", False), ("Y", True), ("VCC", True), ("GND", True)]
    right = [r for r in rows4 if r[1] > 0]
    assert [r[4] for r in right] == ["Y", "VCC", "GND"]
    assert [r[2] for r in right] == sorted([r[2] for r in right], reverse=True)
    assert pg.balanced_sexp(sym4)

    # unknown facts stay "~", never fake values
    _, sym_min = pg.gen_symbol({"mpn": "X1", "lcsc": "", "manufacturer": "",
                                "datasheet": "", "desc": "", "package": "",
                                "pins": PINS, "dims": DIMS})
    assert '(property "Datasheet" "~"' in sym_min and '(property "LCSC" "~"' in sym_min

    # name sanitizing (trust boundary: mpn -> s-expr identifier)
    assert pg._ident('WE"IRD\\ MPN') == "WE_IRD__MPN"
    _, sym_esc = pg.gen_symbol(dict(FACTS, mpn='A"B'))
    assert pg.balanced_sexp(sym_esc) and '"A_B"' in sym_esc

    # ---- footprint generator: pitch layout, 2-pad passive, thru-hole
    fp_name, fp = pg.gen_footprint(FACTS)
    assert fp_name == "SOT-23" and pg.balanced_sexp(fp), fp
    assert '(attr smd)' in fp and '"F.CrtYd"' in fp and '"F.SilkS"' in fp
    pads = re.findall(r'\(pad "(\d+)" smd rect \(at (-?[\d.]+) 0\) '
                      r'\(size ([\d.]+) ([\d.]+)\)', fp)
    assert [(p[0], float(p[1])) for p in pads] == \
        [("1", -0.95), ("2", 0.0), ("3", 0.95)], pads
    assert all(p[2:] == ("1", "0.6") for p in pads)

    # 2-pad passive layout: pads at +/- pitch/2
    d2 = dict(DIMS, pad_count=2, pitch=2.0, body_w=3.2, body_h=1.6)
    _, fp2 = pg.gen_footprint(dict(FACTS, dims=d2, package="R0603"))
    pads2 = re.findall(r'\(pad "(\d+)" smd rect \(at (-?[\d.]+) 0\)', fp2)
    assert [(p[0], float(p[1])) for p in pads2] == [("1", -1.0), ("2", 1.0)]

    # thru-hole variant
    dth = dict(DIMS, smd=False, pad_count=2, pitch=2.54, pad_w=1.6, pad_h=1.6)
    _, fpth = pg.gen_footprint(dict(FACTS, dims=dth, package=""))
    assert '(attr through_hole)' in fpth and '(pad "1" thru_hole circle' in fpth
    assert '(drill ' in fpth and pg.balanced_sexp(fpth)
    assert pg.footprint_name(dict(FACTS, dims=dth, package="")) == "GEN_2P"  # name fallback

    # ---- input loaders + validation (trust boundary)
    tmp = tempfile.mkdtemp(prefix="part-gen-test-")
    try:
        pf = os.path.join(tmp, "pins.json")
        df = os.path.join(tmp, "dims.json")
        with open(pf, "w") as fh:
            json.dump(list(reversed(PINS)), fh)      # unordered in, sorted out
        assert pg.load_pins(pf) == PINS
        with open(df, "w") as fh:
            json.dump({"body_size_mm": [2.9, 1.3], "pad_size_mm": [1.0, 0.6],
                       "pitch_mm": 0.95, "pad_count": 3, "smd": True}, fh)
        assert pg.load_dims(df) == DIMS
        with open(df, "w") as fh:                    # thru_hole flag alias
            json.dump({"body_size_mm": [2.9, 1.3], "pad_size_mm": [1.0, 0.6],
                       "pitch_mm": 0.95, "pad_count": 3, "thru_hole": True}, fh)
        assert pg.load_dims(df)["smd"] is False

        def bad_pins(rows):
            with open(pf, "w") as fh:
                json.dump(rows, fh)
            return exits(pg.load_pins, pf)

        assert bad_pins([])[0] == 2
        assert bad_pins([{"number": 1, "name": "A"}])[0] == 2
        assert bad_pins([{"number": 1, "name": "A", "type": "wat"}])[0] == 2
        assert bad_pins([{"number": 1, "name": "A", "type": "input"},
                         {"number": 1, "name": "B", "type": "input"}])[0] == 2
        assert bad_pins("nope")[0] == 2

        with open(pf, "w") as fh:
            json.dump(PINS, fh)
        with open(df, "w") as fh:
            json.dump({"pad_size_mm": [1, 1], "pitch_mm": 1, "pad_count": 3,
                       "smd": True}, fh)
        assert exits(pg.load_dims, df)[0] == 2           # body_size_mm missing
        with open(df, "w") as fh:
            json.dump({"body_size_mm": [2, 1], "pad_size_mm": [1, 1],
                       "pitch_mm": 1, "pad_count": 3}, fh)
        assert exits(pg.load_dims, df)[0] == 2           # smd flag missing

        # ---- generate end to end into a temp project (canned detail, no net)
        proj = os.path.join(tmp, "proj")
        os.makedirs(proj)
        out = pg.generate(proj, "MMBT3904", lcsc="C2040", pins=PINS, dims=DIMS,
                          detail_fn=lambda code: dict(CANNED_DETAIL, lcsc=code))
        part = out["part"]
        assert part["symbol"] == "MMBT3904" and part["footprint"] == "SOT-23"
        assert part["facts"]["manufacturer"] == "onsemi"
        assert os.path.isfile(part["symbol_file"]) and os.path.isfile(part["footprint_file"])
        assert pg.balanced_sexp(open(part["symbol_file"]).read())
        assert pg.balanced_sexp(open(part["footprint_file"]).read())
        idx = json.load(open(os.path.join(proj, "local-parts", "parts-index.json")))
        assert idx["C2040"] == {"lcsc": "C2040", "mpn": "MMBT3904", "lib": "parts",
                                "symbols": ["MMBT3904"], "footprints": ["SOT-23"]}
        for table in ("sym-lib-table", "fp-lib-table"):
            assert '(name "parts")' in open(os.path.join(proj, table)).read()

        # second part appends to the same lib without clobbering the first
        out2 = pg.generate(proj, "MMBT3906", pins=PINS, dims=DIMS)
        assert out2["part"]["symbol"] == "MMBT3906"
        sym_text = open(part["symbol_file"]).read()
        assert '"MMBT3904"' in sym_text and '"MMBT3906"' in sym_text
        assert pg.balanced_sexp(sym_text)
        idx = json.load(open(os.path.join(proj, "local-parts", "parts-index.json")))
        assert set(idx) == {"C2040", "MMBT3906"}

        # duplicate symbol name refused, nothing rewritten
        code, err = exits(pg.generate, proj, "MMBT3906", pins=PINS, dims=DIMS)
        assert code == 1 and "already exists" in err

        # honesty: missing facts -> exit 1 + JSON error listing them, no files
        proj2 = os.path.join(tmp, "proj2")
        os.makedirs(proj2)
        code, err = exits(pg.generate, proj2, "GHOST1")
        assert code == 1, code
        e = json.loads(err)["error"]
        assert e["code"] == "missing_facts" and len(e["missing"]) == 2
        assert not os.path.exists(os.path.join(proj2, "local-parts"))
        # failed lcsc lookup is listed as missing too (still no output)
        code, err = exits(pg.generate, proj2, "GHOST2", lcsc="C1",
                          pins=PINS, dims=DIMS,
                          detail_fn=lambda code: (_ for _ in ()).throw(
                              RuntimeError("network down")))
        assert code == 1 and "lookup failed" in json.loads(err)["error"]["missing"][0]

        # ---- CLI main (argparse + loaders + summary JSON)
        with open(df, "w") as fh:
            json.dump({"body_size_mm": [2.9, 1.3], "pad_size_mm": [1.0, 0.6],
                       "pitch_mm": 0.95, "pad_count": 3, "smd": True}, fh)
        outj = io.StringIO()
        with contextlib.redirect_stdout(outj):
            rc = pg.main(["--project", proj, "--mpn", "CLI1",
                          "--pins-json", pf, "--package-dims-json", df, "--json"])
        assert rc == 0
        rep = json.loads(outj.getvalue())
        assert rep["part"]["symbol"] == "CLI1" and rep["part"]["facts"]["pins"]
        assert pg.main(["--project", proj, "--mpn", "CLI2",
                      "--pins-json", pf, "--package-dims-json", df]) == 0
        assert exits(pg.main, ["--project", proj, "--mpn", "X",
                               "--lcsc", "nope"])[0] == 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    pg.demo()
    print("PASS")


def test_part_gen():
    """pytest entry: the script-style checks above."""
    main()


if __name__ == "__main__":
    main()

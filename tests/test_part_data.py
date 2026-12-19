"""Part data contract: schema, checks, package table, multi-row footprints."""

import copy
import json
import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import part_data  # noqa: E402
import part_gen  # noqa: E402
import part_packages  # noqa: E402

REF = json.load(open(os.path.join(ROOT, "tests", "fixtures", "part_extract",
                                  "ne555_reference.json")))["pins"]


def ne555(package="SOIC-8"):
    return {"part": "NE555", "package": package, "pins": copy.deepcopy(REF)}


def pads(text):
    """[(number, kind, x, y)] of a .kicad_mod text."""
    return [(int(n), kind, float(x), float(y)) for n, kind, x, y in re.findall(
        r'\(pad "(\d+)" (\w+) \w+ \(at (-?[\d.]+) (-?[\d.]+)\)', text)]


def test_the_schema_file_is_the_source():
    assert os.path.dirname(part_data.SCHEMA_PATH) == os.path.dirname(part_gen.__file__)
    assert part_data.schema()["required"] == ["part", "pins"]
    assert part_data.validate(ne555()) == {"errors": [], "warnings": []}


@pytest.mark.parametrize("mutate, field", [
    (lambda d: d.pop("pins"), "pins"),
    (lambda d: d.update(pins=[]), "pins"),
    (lambda d: d.update(part=7), "part"),
    (lambda d: d["pins"][2].update(type="analog"), "pins[2].type"),
    (lambda d: d["pins"][0].update(number="one"), "pins[0].number"),
    (lambda d: d.update(dims={"pitch_mm": 0}), "dims.pitch_mm"),
    (lambda d: d.update(dims={"pad_size_mm": [1, -1]}), "dims.pad_size_mm[1]"),
])
def test_schema_violations_name_the_field(mutate, field):
    data = ne555()
    mutate(data)
    errors = part_data.validate(data)["errors"]
    assert errors and any(field in e for e in errors), errors


@pytest.mark.parametrize("junk", [None, [], "x", 3, {"pins": "no"}])
def test_nothing_escapes_the_checker(junk):
    assert part_data.validate(junk)["errors"]


def test_duplicate_pin_numbers_are_an_error():
    data = ne555()
    data["pins"][3]["number"] = 2
    assert any("duplicate pin number(s): 2" in e for e in part_data.validate(data)["errors"])


def test_pin_count_mismatch_is_a_warning_with_both_numbers():
    data = ne555()
    data["pins"].pop()
    report = part_data.validate(data)
    assert not report["errors"]
    assert any("7 pin(s)" in w and "8 pad(s)" in w for w in report["warnings"])


def test_a_guessed_pin_type_stays_marked_until_the_name_settles_it():
    data = ne555()
    data["pins"][4]["guess"] = True                      # CTRL: the sheet does not say
    data["pins"][1]["guess"] = False
    data["pins"][0].update(type="passive", guess=True)   # GND is a supply by its name
    assert part_data.validate(data)["errors"] == []
    out = part_data.normalize(data)["pins"]
    assert [p["number"] for p in out if p.get("guess")] == [5]
    assert "guess" not in out[1] and out[0]["type"] == "power_in"
    data["pins"][4]["guess"] = "yes"
    assert part_data.validate(data)["errors"] == ["pins[4].guess must be a boolean"]


def test_supply_pins_are_flagged_and_normalised():
    data = ne555()
    data["pins"][0]["type"] = "passive"
    data["pins"][7]["type"] = "input"
    warnings = part_data.validate(data)["warnings"]
    assert sum("supply pin" in w for w in warnings) == 2
    fixed = part_data.normalize(data)
    assert [p["type"] for p in fixed["pins"]] == [p["type"] for p in REF]
    assert data["pins"][0]["type"] == "passive"            # the input is not changed
    for name in ("VDD", "VSS", "AGND", "VCC1"):
        assert part_data.is_supply(name)
    for name in ("VOUT", "CV", "Q", "VREF_OUT", "G"):
        assert not part_data.is_supply(name)


@pytest.mark.parametrize("name, canon, layout, count, smd", [
    ("SOIC-8", "SOIC-8", "dual", 8, True), ("SOIC8", "SOIC-8", "dual", 8, True),
    ("SO-8", "SOIC-8", "dual", 8, True), ("soic_8", "SOIC-8", "dual", 8, True),
    ("TSSOP-14", "TSSOP-14", "dual", 14, True),
    ("DIP-8", "DIP-8", "dual", 8, False), ("PDIP-8", "DIP-8", "dual", 8, False),
    ("QFN-32", "QFN-32-EP", "quad", 32, True), ("QFN-32-EP", "QFN-32-EP", "quad", 32, True),
    ("QFN-32-1EP_5x5mm", "QFN-32-EP", "quad", 32, True),
])
def test_package_names_resolve(name, canon, layout, count, smd):
    dims = part_packages.resolve(name)
    assert part_packages.canonical(name) == canon
    assert (dims["layout"], dims["pad_count"], dims["smd"]) == (layout, count, smd)
    for key in ("pitch", "pad_w", "pad_h", "span", "body_w", "body_h"):
        assert dims[key] > 0


def test_unknown_package_uses_the_given_dimensions():
    assert part_packages.resolve("WEIRD-7") is None and part_packages.resolve("") is None
    data = ne555("WEIRD-8")
    assert any("not in the package table" in e for e in part_data.validate(data)["errors"])
    data["dims"] = {"layout": "dual", "pad_count": 8, "pitch_mm": 1.0, "pad_size_mm": [1.5, 0.5],
                    "body_size_mm": [3, 4], "row_span_mm": 4.2, "smd": True}
    assert part_data.validate(data) == {"errors": [], "warnings": []}
    got = pads(part_gen.gen_footprint(part_data.facts(data))[1])
    assert len(got) == 8 and got[0][2] == -2.1 and got[1][3] - got[0][3] == 1.0


@pytest.mark.parametrize("package, kind", [("SOIC-8", "smd"), ("DIP-8", "thru_hole")])
def test_dual_row_numbering(package, kind):
    name, text = part_gen.gen_footprint(part_data.facts(ne555(package)))
    assert name == package and part_gen.balanced_sexp(text)
    got = pads(text)
    assert [p[0] for p in got] == list(range(1, 9))
    assert all(p[1] == kind for p in got)
    left, right = got[:4], got[4:]
    assert len({p[2] for p in left}) == 1 and len({p[2] for p in right}) == 1
    assert left[0][2] < 0 < right[0][2]
    assert [p[3] for p in left] == sorted(p[3] for p in left)                 # 1-4 top to bottom
    assert [p[3] for p in right] == sorted((p[3] for p in right), reverse=True)  # 5-8 back up
    assert left[0][3] == right[-1][3]                                          # 1 faces 8


def test_qfn32_runs_counter_clockwise_with_an_exposed_pad():
    data = {"part": "MCU", "package": "QFN-32",
            "pins": [{"number": i, "name": "P%d" % i, "type": "bidirectional"}
                     for i in range(1, 34)]}
    assert part_data.validate(data) == {"errors": [], "warnings": []}
    got = pads(part_gen.gen_footprint(part_data.facts(data))[1])
    assert [p[0] for p in got] == list(range(1, 34))
    left, bottom, right, top = got[0:8], got[8:16], got[16:24], got[24:32]
    assert all(p[2] == left[0][2] < 0 for p in left) and left[0][3] < left[-1][3]
    assert all(p[3] == bottom[0][3] > 0 for p in bottom) and bottom[0][2] < bottom[-1][2]
    assert all(p[2] == right[0][2] > 0 for p in right) and right[0][3] > right[-1][3]
    assert all(p[3] == top[0][3] < 0 for p in top) and top[0][2] > top[-1][2]
    assert got[32][2:] == (0.0, 0.0)


def test_single_row_output_is_unchanged():
    facts = {"mpn": "MMBT3904", "package": "SOT-23",
             "dims": {"body_w": 2.9, "body_h": 1.3, "pad_w": 1.0, "pad_h": 0.6,
                      "pitch": 0.95, "pad_count": 3, "smd": True}}
    text = part_gen.gen_footprint(facts)[1]
    assert text.count("(pad ") == 3 and "F.Fab\"))" not in text and "roundrect" not in text
    assert '(pad "1" smd rect (at -0.95 0) (size 1 0.6) (layers "F.Cu" "F.Paste" "F.Mask"))' in text


def test_a_taken_symbol_name_raises_instead_of_exiting(tmp_path):
    part_gen.save_draft(str(tmp_path), ne555())
    before = sorted(os.listdir(tmp_path / "local-parts" / "parts.pretty"))
    with pytest.raises(part_gen.PartError, match="already exists"):
        part_gen.save_draft(str(tmp_path), ne555("DIP-8"))
    assert sorted(os.listdir(tmp_path / "local-parts" / "parts.pretty")) == before
    bad = ne555()
    bad["pins"][1]["number"] = 1
    with pytest.raises(part_gen.PartError, match="duplicate"):
        part_gen.save_draft(str(tmp_path), dict(bad, part="OTHER"))


def test_overriding_dimensions_win_over_the_table():
    data = ne555()
    data["dims"] = {"layout": "dual", "pad_count": 8, "pitch_mm": 1.27, "pad_size_mm": [2.2, 0.7],
                    "body_size_mm": [3.9, 4.9], "row_span_mm": 5.4, "smd": True}
    assert part_data.package_dims(data)[1] == "table"      # extracted numbers do not
    data["dims"]["override"] = True
    dims, source, _problem = part_data.package_dims(data)
    assert source == "data" and dims["span"] == 5.4 and dims["pad_w"] == 2.2


@pytest.mark.parametrize("name, canon, layout, pitch", [
    ("LQFP-48", "LQFP-48", "quad", 0.5), ("lqfp48", "LQFP-48", "quad", 0.5),
    ("LQFP_48", "LQFP-48", "quad", 0.5), ("TQFP-32", "TQFP-32", "quad", 0.8),
    ("LQFP-44", "LQFP-44", "quad", 0.8), ("TQFP-64", "TQFP-64", "quad", 0.5),
    ("LQFP-100", "LQFP-100", "quad", 0.5),
    ("SOT-23-3", "SOT-23-3", "sot", 0.95), ("sot-23-3", "SOT-23-3", "sot", 0.95),
    ("SOT23-5", "SOT-23-5", "sot", 0.95), ("SOT-23-6", "SOT-23-6", "sot", 0.95),
    ("SOT-223", "SOT-223", "sot", 2.3), ("sot_223", "SOT-223", "sot", 2.3),
    ("TSSOP-20", "TSSOP-20", "dual", 0.65), ("DIP-8", "DIP-8", "dual", 2.54),
])
def test_new_package_rows_resolve(name, canon, layout, pitch):
    dims = part_packages.resolve(name)
    assert part_packages.canonical(name) == canon
    assert dims["layout"] == layout and dims["pitch"] == pitch and dims["ep"] is None
    for key in ("pad_w", "pad_h", "span", "body_w", "body_h", "pad_count"):
        assert dims[key] > 0


@pytest.mark.parametrize("name", ["LQFP-50", "TQFP-36", "SOT-23-9", "SOT-23-8", "SOT-363",
                                  "SOT-23", "SOT-224", "LQFP"])
def test_unsupported_pin_counts_are_not_in_the_table(name):
    assert part_packages.resolve(name) is None and part_packages.canonical(name) is None


def _part(package, count):
    return {"part": "X", "package": package,
            "pins": [{"number": i, "name": "P%d" % i, "type": "passive"}
                     for i in range(1, count + 1)]}


def test_lqfp48_runs_counter_clockwise_without_an_exposed_pad():
    data = _part("LQFP-48", 48)
    assert part_data.validate(data) == {"errors": [], "warnings": []}
    got = pads(part_gen.gen_footprint(part_data.facts(data))[1])
    assert [p[0] for p in got] == list(range(1, 49))
    left, bottom, right, top = got[0:12], got[12:24], got[24:36], got[36:48]
    assert all(p[2] == left[0][2] < 0 for p in left) and left[0][3] < left[-1][3]
    assert all(p[3] == bottom[0][3] > 0 for p in bottom) and bottom[0][2] < bottom[-1][2]
    assert all(p[2] == right[0][2] > 0 for p in right) and right[0][3] > right[-1][3]
    assert all(p[3] == top[0][3] < 0 for p in top) and top[0][2] > top[-1][2]
    for side in (left, bottom, right, top):
        steps = [abs((b[3] - a[3]) + (b[2] - a[2])) for a, b in zip(side, side[1:])]
        assert all(abs(s - 0.5) < 1e-6 for s in steps)


def sot_pads(package, count):
    data = _part(package, count)
    assert part_data.validate(data) == {"errors": [], "warnings": []}
    text = part_gen.gen_footprint(part_data.facts(data))[1]
    assert part_gen.balanced_sexp(text)
    return {p[0]: p for p in pads(text)}, text


def test_sot23_3_pad_positions():
    got, _text = sot_pads("SOT-23-3", 3)
    assert sorted(got) == [1, 2, 3]
    assert got[1][2] < 0 and got[2][2] == got[1][2] and got[3][2] > 0
    assert (got[1][3], got[2][3], got[3][3]) == (-0.95, 0.95, 0.0)


def test_sot23_5_pad_positions():
    got, _text = sot_pads("SOT-23-5", 5)
    assert [got[i][3] for i in (1, 2, 3, 4, 5)] == [-0.95, 0.0, 0.95, 0.95, -0.95]
    assert all(got[i][2] < 0 for i in (1, 2, 3)) and all(got[i][2] > 0 for i in (4, 5))


def test_sot23_6_pad_positions():
    got, _text = sot_pads("SOT-23-6", 6)
    assert [got[i][3] for i in (1, 2, 3, 4, 5, 6)] == [-0.95, 0.0, 0.95, 0.95, 0.0, -0.95]


def test_sot223_has_a_wide_tab_on_the_right():
    got, text = sot_pads("SOT-223", 4)
    assert [got[i][3] for i in (1, 2, 3, 4)] == [-2.3, 0.0, 2.3, 0.0]
    assert all(got[i][2] < 0 for i in (1, 2, 3)) and got[4][2] > 0
    sizes = dict(re.findall(r'\(pad "(\d)" .*?\(size ([\d. ]+)\)', text))
    assert float(sizes["4"].split()[0]) > float(sizes["1"].split()[0])


@pytest.mark.parametrize("name", ["SOT-223-5", "SOT-223-6", "SOT-223-8",
                                  "TQFP-48-EP", "LQFP-64-EP", "TQFP-32-1EP"])
def test_variants_outside_the_table_do_not_resolve(name):
    assert part_packages.resolve(name) is None
    assert part_packages.canonical(name) is None


def test_sot223_3_still_resolves():
    assert part_packages.canonical("SOT-223-3") == "SOT-223"

def _vf(n=3):
    return [{"if_a": 0.001 * (i + 1), "vf_v": 0.6 + 0.05 * i, "page": 2, "from_curve": i % 2 == 0}
            for i in range(n)]


def _diode(points):
    data = ne555()
    data["spice"] = {"vf_points": points}
    return data


@pytest.mark.parametrize("count", [3, 5, 8])
def test_vf_points_within_three_to_eight_pass_and_survive_normalize(count):
    data = _diode(_vf(count))
    assert part_data.validate(data)["errors"] == []
    assert part_data.normalize(data)["spice"]["vf_points"] == data["spice"]["vf_points"]


@pytest.mark.parametrize("count,said", [(2, "at least 3"), (9, "more than 8")])
def test_vf_points_outside_three_to_eight_fail(count, said):
    errors = part_data.validate(_diode(_vf(count)))["errors"]
    assert any("spice.vf_points" in e and said in e for e in errors), errors


@pytest.mark.parametrize("field", ["if_a", "vf_v", "page", "from_curve"])
def test_a_vf_point_missing_a_field_names_it(field):
    points = _vf()
    del points[1][field]
    errors = part_data.validate(_diode(points))["errors"]
    assert any("spice.vf_points[1].%s is missing" % field in e for e in errors), errors


@pytest.mark.parametrize("field,value", [("if_a", 0), ("vf_v", -1), ("page", 0),
                                         ("from_curve", "yes")])
def test_a_bad_vf_point_value_fails(field, value):
    points = _vf()
    points[0][field] = value
    assert part_data.validate(_diode(points))["errors"]


def test_parts_without_spice_validate_as_before():
    assert "spice" not in part_data.schema()["required"]
    assert part_data.validate(ne555()) == {"errors": [], "warnings": []}


def test_the_1n4007_answer_fixture_is_valid():
    path = os.path.join(ROOT, "tests", "fixtures", "spice_fit", "1n4007_answer.json")
    data = json.load(open(path))
    assert part_data.validate(data)["errors"] == []
    assert all(p["page"] >= 1 for p in data["spice"]["vf_points"])

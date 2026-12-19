"""Page references (pin page, dimension origin) in part data."""

import copy
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import part_data  # noqa: E402

BASE = {"part": "X1", "package": "SOIC-8",
        "pins": [{"number": 1, "name": "GND", "type": "passive"},
                 {"number": 2, "name": "IN", "type": "input"}],
        "dims": {"layout": "dual", "pad_count": 8, "pitch_mm": 1.27, "pad_size_mm": [1.95, 0.6],
                 "body_size_mm": [3.9, 4.9], "row_span_mm": 4.95, "smd": True}}


def paged():
    d = copy.deepcopy(BASE)
    d["pins"][0]["page"] = 3
    d["pins"][1]["page"] = 4
    d["dims"]["sources"] = {"pitch_mm": {"page": 7}, "body_size_mm": {"standard_table": True}}
    return d


def test_pages_validate():
    assert part_data.validate(paged())["errors"] == []


def test_data_without_pages_validates_as_before():
    assert part_data.validate(BASE)["errors"] == []


def test_bad_pages_are_errors():
    for bad in (0, "3", 1.5, True):
        d = paged()
        d["pins"][0]["page"] = bad
        assert any("pins[0].page" in e for e in part_data.validate(d)["errors"]), bad
    d = paged()
    d["dims"]["sources"]["pitch_mm"] = {"page": 0}
    assert any("sources.pitch_mm.page" in e for e in part_data.validate(d)["errors"])


def test_a_dimension_cannot_be_both_page_and_standard_table():
    d = paged()
    d["dims"]["sources"]["pitch_mm"] = {"page": 2, "standard_table": True}
    assert part_data.validate(d)["errors"]


def test_normalize_keeps_pages_after_repairs():
    d = paged()
    d["pins"][0]["name"] = " GND "
    out = part_data.normalize(d)
    assert out["pins"][0] == {"number": 1, "name": "GND", "type": "power_in", "page": 3}
    assert out["dims"]["sources"]["pitch_mm"] == {"page": 7}


def test_normalize_reads_digit_strings_and_drops_page_of_standard_table():
    d = paged()
    d["pins"][1]["page"] = " 4 "
    d["dims"]["sources"] = {"pitch_mm": {"page": "7"},
                            "body_size_mm": {"standard_table": True, "page": 9}}
    out = part_data.normalize(d)
    assert out["pins"][1]["page"] == 4
    assert out["dims"]["sources"]["pitch_mm"] == {"page": 7}
    assert out["dims"]["sources"]["body_size_mm"] == {"standard_table": True}
    assert part_data.validate(out)["errors"] == []


def test_facts_ignore_pages():
    assert part_data.facts(part_data.normalize(paged())) == \
        part_data.facts(part_data.normalize(BASE))

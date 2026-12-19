"""view_common: argument parsing, regions, size cap, captions - no kicad-cli."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))

import view_common as vc  # noqa: E402

GEOM = {"sheet": (0, 0, 297, 210), "name": "blinker.kicad_sch",
        "refs": {"U1": (100, 80, 120, 100), "R1": (50, 50, 56, 52)},
        "pins": {"U1.4": (100, 90, 101, 91)},
        "nets": {"VIN": (20, 40, 100, 90)}}


def parse(**kw):
    return vc.parse_view_args(kw)


def test_region_kinds():
    assert parse(region=[1, 2, 30, 40])["region"] == {"kind": "box", "box": (1, 2, 30, 40)}
    assert parse(region="1,2,30,40")["region"]["box"] == (1, 2, 30, 40)
    assert parse(region="U1")["region"] == {"kind": "ref", "name": "U1"}
    assert parse(region="U1.4")["region"] == {"kind": "pin", "name": "U1.4"}
    assert parse(region="VIN")["region"] == {"kind": "net", "name": "VIN"}
    assert parse(region="selection")["region"] == {"kind": "selection"}
    assert parse()["region"] == {"kind": "sheet"}


def test_margin_is_optional_and_validated():
    assert parse(region="U1")["margin"] == 0
    assert parse(region="U1", margin=2.5)["margin"] == 2.5
    for bad in (-1, "wide", True):
        with pytest.raises(vc.ViewError, match="margin"):
            parse(region="U1", margin=bad)


@pytest.mark.parametrize("bad", ["1,2,3", [1, 2, 3], [5, 5, 1, 9], [1, "a", 3, 4], 7,
                                 " ", [1, 2, 3, float("nan")]])
def test_malformed_regions_are_rejected(bad):
    with pytest.raises(vc.ViewError, match="region"):
        parse(region=bad)


def test_zoom():
    assert parse()["zoom"] == "fit"
    assert parse(zoom="fit")["zoom"] == "fit"
    assert parse(zoom=2)["zoom"] == 2.0
    assert parse(zoom="1.5")["zoom"] == 1.5
    for bad in (0, -1, "big", True, float("inf"), None.__class__):
        with pytest.raises(vc.ViewError, match="zoom"):
            parse(zoom=bad)


def test_size_defaults_and_caps_at_1600():
    assert vc.MAX_SIZE == 1600 and parse()["size"] == 1600
    assert parse(size=800)["size"] == 800
    assert parse(size=4000)["size"] == 1600
    for bad in (0, -5, "x"):
        with pytest.raises(vc.ViewError, match="size"):
            parse(size=bad)


def test_highlight_is_a_list_of_names():
    assert parse(highlight="U1")["highlight"] == ["U1"]
    assert parse(highlight=["U1", "VIN"])["highlight"] == ["U1", "VIN"]
    assert parse()["highlight"] == []
    with pytest.raises(vc.ViewError, match="highlight"):
        parse(highlight=[1])


def resolve(region=None, selection=None, margin=0):
    spec = vc.parse_view_args({"region": region, "margin": margin})
    return vc.resolve_region(spec["region"], spec["margin"], GEOM, selection)


def test_reference_region_is_smaller_than_the_sheet_and_gets_the_margin():
    sheet = resolve()
    ref = resolve("U1")
    assert ref.box == (100, 80, 120, 100) and ref.label == "U1"

    def area(b):
        return (b[2] - b[0]) * (b[3] - b[1])
    assert area(ref.box) < area(sheet.box) and sheet.box == (0, 0, 297, 210)
    assert resolve("U1", margin=5).box == (95, 75, 125, 105)


def test_pin_net_and_box_regions():
    assert resolve("U1.4", margin=1).box == (99, 89, 102, 92)
    assert resolve("VIN").box == (20, 40, 100, 90)
    assert resolve([10, 10, 20, 20], margin=1).box == (9, 9, 21, 21)


def test_unknown_names_are_errors_that_name_them():
    for region, name in (("U9", "U9"), ("U1.99", "U1.99"), ("NOPE", "NOPE"), ("U9.1", "U9")):
        with pytest.raises(vc.ViewError, match=name):
            resolve(region)


def test_margin_is_clamped_to_the_sheet():
    assert resolve("U1", margin=500).box == (0, 0, 297, 210)


def test_selection_uses_the_selected_items_or_falls_back_to_the_sheet():
    got = resolve("selection", selection=["U1", "R1", "uuid-x"])
    assert got.box == (50, 50, 120, 100) and not got.note
    for sel in (None, [], ["uuid-x"]):
        got = resolve("selection", selection=sel)
        assert got.box == GEOM["sheet"] and "no selection" in got.note.lower()


def test_caption_names_subject_scale_and_region():
    cap = vc.caption("schematic", GEOM["name"], resolve("U1"), "fit")
    assert "U1" in cap and "zoom fit" in cap and "100,80–120,100 mm" in cap
    sel = resolve("selection")
    assert "no selection" in vc.caption("schematic", "s", sel, 2.0).lower()
    assert "zoom 2" in vc.caption("schematic", "s", sel, 2.0)
    assert "blinker.kicad_sch" in vc.caption("schematic", GEOM["name"], resolve(), "fit")


def test_pixel_size_follows_the_region_ratio_and_zoom():
    assert vc.pixel_size((0, 0, 200, 100), "fit", 1600) == (1600, 800)
    assert vc.pixel_size((0, 0, 100, 200), "fit", 1000) == (500, 1000)
    w, h = vc.pixel_size((0, 0, 100, 100), 2, 1600)
    assert max(w, h) <= 1600


def test_image_guard_retries_smaller_then_errors():
    sizes = []

    def render(size):
        sizes.append(size)
        return b"x" * (vc.IMAGE_PART_MAX + 1) if size > 700 else b"ok"
    assert vc.render_within_limit(render, 1600) == b"ok" and sizes[0] == 1600
    with pytest.raises(vc.ViewError, match="too large"):
        vc.render_within_limit(lambda s: b"x" * (vc.IMAGE_PART_MAX + 1), 1600)


def test_image_result_convention():
    res = vc.image_result(b"\x89PNG", "cap", extra=1)
    assert res["ok"] and res["caption"] == "cap" and res["extra"] == 1
    assert vc.image_of(res) == (b"\x89PNG", "cap")
    assert vc.image_of({"ok": True}) is None
    assert "_image" not in vc.public(res)

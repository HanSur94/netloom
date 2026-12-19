"""Mounting holes in all four corners: one board command, one agent tool.

Oracles: the geometry (4 mm from the edges, 4 mm from corner arcs), the board
file staying byte-identical on every refusal and after undo, and - with
kicad-cli - the board DRC reporting nothing new.
"""
import math
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import pcb_model  # noqa: E402
import view_api_v1  # noqa: E402
import view_commands as vc  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402
from netloomcore import footprints  # noqa: E402

CLI = os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli") or (
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
    if os.path.isfile("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli") else None)
needs_cli = pytest.mark.skipif(not CLI, reason="kicad-cli missing")
needs_libs = pytest.mark.skipif(not footprints.system_dir(),
                                reason="KiCad footprint libraries missing")
pytestmark = needs_libs

LIB = {"M2": "MountingHole:MountingHole_2.2mm_M2",
       "M2.5": "MountingHole:MountingHole_2.7mm_M2.5",
       "M3": "MountingHole:MountingHole_3.2mm_M3"}


def line(a, b):
    return ('\t(gr_line (start %g %g) (end %g %g) (stroke (width 0.1) (type solid)) '
            '(layer "Edge.Cuts") (uuid "%s"))\n' % (a + b + (_uid(),)))


def arc(a, mid, b):
    return ('\t(gr_arc (start %g %g) (mid %.6f %.6f) (end %g %g) (stroke (width 0.1) '
            '(type solid)) (layer "Edge.Cuts") (uuid "%s"))\n' % (a + mid + b + (_uid(),)))


_n = [0]


def _uid():
    _n[0] += 1
    return "00000000-0000-4000-8000-%012d" % _n[0]


def rect_outline(x0, y0, x1, y1):
    return ('\t(gr_rect (start %g %g) (end %g %g) (stroke (width 0.1) (type solid)) '
            '(fill no) (layer "Edge.Cuts") (uuid "%s"))\n' % (x0, y0, x1, y1, _uid()))


def rounded_outline(x0, y0, x1, y1, r):
    k = r * (1 - math.sqrt(0.5))
    out = [line((x0 + r, y0), (x1 - r, y0)), line((x1, y0 + r), (x1, y1 - r)),
           line((x1 - r, y1), (x0 + r, y1)), line((x0, y1 - r), (x0, y0 + r)),
           arc((x1 - r, y0), (x1 - k, y0 + k), (x1, y0 + r)),
           arc((x1, y1 - r), (x1 - k, y1 - k), (x1 - r, y1)),
           arc((x0 + r, y1), (x0 + k, y1 - k), (x0, y1 - r)),
           arc((x0, y0 + r), (x0 + k, y0 + k), (x0 + r, y0))]
    return "".join(out)


def make_board(outline):
    d = tempfile.mkdtemp(prefix="mh-")
    src = os.path.join(ROOT, "samples", "rc_led")
    for name in os.listdir(src):
        if os.path.isfile(os.path.join(src, name)):
            shutil.copy(os.path.join(src, name), d)
    pcb = os.path.join(d, "rc_led.kicad_pcb")
    with open(pcb, encoding="utf-8") as fh:
        text = fh.read()
    tree = ks.parse(text)
    for node in list(tree[1:]):                       # the sample's own outline goes
        if getattr(node, "head", "") == "gr_rect" and ks.value(node, "layer") == "Edge.Cuts":
            tree.remove(node)
    for node in ks.parse("(x %s)" % outline)[1:]:
        tree.insert(len(tree) - 1, node)
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(ks.dumps(tree) + "\n")
    return d, pcb


@pytest.fixture
def rect():
    d, pcb = make_board(rect_outline(90, 90, 130, 130))
    yield d, pcb
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def rounded():
    d, pcb = make_board(rounded_outline(90, 90, 130, 130, 8))
    yield d, pcb
    shutil.rmtree(d, ignore_errors=True)


def raw(path):
    with open(path, "rb") as fh:
        return fh.read()


def fps(pcb):
    return {f["reference"]: f for f in pcb_model.PcbModel.load(pcb).footprints()}


def place(d, size="M3", inset=None):
    cmd = {"op": "add-mounting-holes", "size": size}
    if inset is not None:
        cmd["inset"] = inset
    return vc.apply("pcb", os.path.join(d, "rc_led.kicad_pcb"), d, [cmd])[0]


def holes(pcb, before):
    return {r: f for r, f in fps(pcb).items() if r not in before}


def test_rectangular_board_gets_four_holes_4mm_from_the_edges(rect):
    d, pcb = rect
    before = fps(pcb)
    out = place(d)
    assert out["seq"]
    new = holes(pcb, before)
    assert len(new) == 4 and len(fps(pcb)) == len(before) + 4
    assert sorted(tuple(f["at"]) for f in new.values()) == [
        (94, 94), (94, 126), (126, 94), (126, 126)]


def test_the_distance_from_the_edge_can_be_chosen(rect):
    d, pcb = rect
    before = fps(pcb)
    out = place(d, inset=6.5)
    assert out["inset"] == 6.5
    assert sorted(tuple(f["at"]) for f in holes(pcb, before).values()) == [
        (96.5, 96.5), (96.5, 123.5), (123.5, 96.5), (123.5, 123.5)]


@pytest.mark.parametrize("inset", [1, 25, "4", True, float("nan")])
def test_a_distance_out_of_range_places_nothing(rect, inset):
    d, pcb = rect
    before = raw(pcb)
    with pytest.raises(vc.CommandError) as err:
        place(d, inset=inset)
    assert "distance from the edge" in str(err.value)
    assert raw(pcb) == before


def test_a_refusal_names_the_corner_and_what_is_in_the_way(rect):
    d, pcb = rect
    place(d)
    with pytest.raises(vc.CommandError) as err:
        place(d)
    assert str(err.value) == "the top-left hole would overlap H1"


@pytest.mark.parametrize("size", ["M2", "M2.5", "M3"])
def test_each_size_places_its_library_footprint(rect, size):
    d, pcb = rect
    before = fps(pcb)
    out = place(d, size)
    lib_ids = {"MountingHole:MountingHole_%s" % n.split("_", 1)[1]
               for n in [LIB[size].split(":")[1]]}
    assert lib_ids and out["lib_id"] == LIB[size]
    tree = pcb_model.PcbModel.load(pcb).tree
    names = [f[1].text.strip('"') for f in tree if getattr(f, "head", "") == "footprint"]
    assert names.count(LIB[size]) == 4
    assert len(holes(pcb, before)) == 4


def test_references_are_new_and_distinct(rect):
    d, pcb = rect
    before = fps(pcb)
    out = place(d)
    refs = [h["ref"] for h in out["holes"]]
    assert len(set(refs)) == 4 and not set(refs) & set(before)
    assert set(holes(pcb, before)) == set(refs)


def test_rounded_corners_push_the_holes_in_along_the_diagonal(rounded):
    d, pcb = rounded
    before = fps(pcb)
    place(d)
    pts = sorted(tuple(f["at"]) for f in holes(pcb, before).values())
    assert len(pts) == 4
    xs = sorted({round(p[0], 3) for p in pts})
    ys = sorted({round(p[1], 3) for p in pts})
    assert len(xs) == 2 and len(ys) == 2
    assert xs[0] + xs[1] == pytest.approx(220, abs=1e-3)      # mirror-symmetric
    assert ys[0] + ys[1] == pytest.approx(220, abs=1e-3)
    for x, y in pts:
        cx, cy = (98 if x < 110 else 122), (98 if y < 110 else 122)
        assert 90 + 4 - 1e-6 <= x <= 130 - 4 + 1e-6 and 94 - 1e-6 <= y <= 126 + 1e-6
        assert 8 - math.hypot(x - cx, y - cy) >= 4 - 1e-6        # clear of the arc
        assert min(x - 90, 130 - x, y - 90, 130 - y) >= 4 - 1e-6


@pytest.mark.parametrize("size", [None, "M4", "m3", 3, ["M3"], ""])
def test_bad_size_is_refused_and_the_file_is_untouched(rect, size):
    d, pcb = rect
    before = raw(pcb)
    cmd = {"op": "add-mounting-holes"}
    if size is not None:
        cmd["size"] = size
    with pytest.raises(vc.CommandError):
        vc.apply("pcb", pcb, d, [cmd])
    assert raw(pcb) == before
    args = {} if size is None else {"size": size}
    res = ac.execute_tool(d, "design.mounting-holes", args, auto_apply_small=True)
    assert res["ok"] is False and res["error"]
    assert raw(pcb) == before


def refused(d, pcb, word):
    before = raw(pcb)
    with pytest.raises(vc.CommandError) as err:
        place(d)
    assert word in str(err.value).lower()
    assert raw(pcb) == before
    res = ac.execute_tool(d, "design.mounting-holes", {"size": "M3"}, auto_apply_small=True)
    assert res["ok"] is False and word in res["error"].lower()
    assert raw(pcb) == before


def test_no_outline_places_nothing():
    d, pcb = make_board("")
    try:
        refused(d, pcb, "outline")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_board_too_small_places_nothing():
    d, pcb = make_board(rect_outline(100, 100, 112, 112))
    try:
        refused(d, pcb, "small")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_running_it_twice_collides_with_the_first_set(rect):
    d, pcb = rect
    place(d)
    refused(d, pcb, "overlap")


def test_a_track_in_the_corner_blocks_it():
    seg = ('\t(segment (start 92 94) (end 96 94) (width 0.25) (layer "F.Cu") '
           '(net "GND") (uuid "%s"))\n' % _uid())
    d, pcb = make_board(rect_outline(90, 90, 130, 130) + seg)
    try:
        refused(d, pcb, "overlap")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_part_in_the_corner_blocks_it():
    d, pcb = make_board(rect_outline(100, 100, 120, 120))      # C1, R1 ... sit there
    try:
        refused(d, pcb, "overlap")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def geometry(pcb):
    m = pcb_model.PcbModel.load(pcb)
    return ([(f["uuid"], tuple(f["at"])) for f in m.footprints()],
            m.items()["segments"], m.items()["vias"], m.items()["graphics"])


def test_existing_items_are_not_touched(rect):
    d, pcb = rect
    before = geometry(pcb)
    place(d)
    after = geometry(pcb)
    assert all(f in after[0] for f in before[0])
    assert after[1:] == before[1:]


def test_one_undo_removes_all_four_and_one_redo_restores_them(rect):
    d, pcb = rect
    before = raw(pcb)
    place(d)
    placed = raw(pcb)
    assert placed != before
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert raw(pcb) == before
    vc.apply("pcb", pcb, d, [{"op": "redo"}])
    assert raw(pcb) == placed


def test_holes_survive_update_pcb_with_delete_extra(rect):
    d, pcb = rect
    before = fps(pcb)
    place(d)
    new = set(holes(pcb, before))
    vc.apply("pcb", pcb, d, [{"op": "update-from-schematic", "delete_extra": True}])
    assert new <= set(fps(pcb))


def test_agent_tool_schema_and_result(rect):
    d, pcb = rect
    tool = next(t["function"] for t in ac.tool_schemas()
                if t["function"]["name"] == "design.mounting-holes")
    props = tool["parameters"]["properties"]
    assert tool["parameters"]["required"] == ["size"]
    assert props["size"]["enum"] == ["M2", "M2.5", "M3"] and "file" in props
    res = ac.execute_tool(d, "design.mounting-holes", {"size": "M2.5"}, auto_apply_small=True)
    assert res["ok"] is True and res["size"] == "M2.5"
    assert res["lib_id"] == LIB["M2.5"]
    assert sorted(h["at"] for h in res["holes"]) == [[94, 94], [94, 126], [126, 94], [126, 126]]
    assert all(h["ref"] for h in res["holes"])


def test_mounting_holes_stay_body_less():
    assert "MountingHole" in view_api_v1.NO_BODY_LIBS


def drc_set(d):
    out = view_api_v1.run_check(d, "pcb", "rc_led.kicad_pcb")
    return sorted((v["type"], v["severity"], v["description"]) for v in out["violations"])


@needs_cli
@pytest.mark.parametrize("kind", ["rect", "rounded"])
def test_drc_reports_nothing_new(kind, request):
    d, pcb = request.getfixturevalue(kind)
    before = drc_set(d)
    place(d)
    after = drc_set(d)
    for v in after:
        assert v in before, v
        before.remove(v)


@needs_cli
def test_3d_info_asks_for_no_body_for_the_holes(rect):
    d, pcb = rect
    before = set(fps(pcb))
    out = place(d)
    info = view_api_v1.board_3d_info(d, "rc_led.kicad_pcb")
    assert not {h["ref"] for h in out["holes"]} & {m["ref"] for m in info["missing"]}
    assert before


# ---- one hole at a point (place_one) ------------------------------------------------ #

def place_at(d, at, size="M3"):
    return vc.apply("pcb", os.path.join(d, "rc_led.kicad_pcb"), d,
                    [{"op": "add-mounting-hole", "size": size, "at": at}])[0]


def refused_at(d, pcb, at, word):
    before = raw(pcb)
    with pytest.raises(vc.CommandError) as err:
        place_at(d, at)
    assert word in str(err.value).lower()
    assert raw(pcb) == before
    res = ac.execute_tool(d, "design.mounting-holes", {"size": "M3", "at": at},
                          auto_apply_small=True)
    assert res["ok"] is False and word in res["error"].lower()
    assert raw(pcb) == before


def test_place_one_adds_one_hole_with_the_next_reference_and_one_undo(rect):
    d, pcb = rect
    before_raw, before = raw(pcb), fps(pcb)
    place(d)                                    # H1..H4
    placed4 = raw(pcb)
    res = place_at(d, [110, 95])
    assert [h["ref"] for h in res["holes"]] == ["H5"]
    new = holes(pcb, set(before) | {"H1", "H2", "H3", "H4"})
    assert list(new) == ["H5"] and tuple(new["H5"]["at"]) == (110, 95)
    assert raw(pcb).decode().count('(footprint "MountingHole:MountingHole_3.2mm_M3"') == 5
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert raw(pcb) == placed4
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert raw(pcb) == before_raw


def test_place_one_uses_the_point_as_sent(rect):
    # the client snaps to its own (maybe shifted) grid; the server must not re-snap
    d, pcb = rect
    res = place_at(d, [110.1, 95.1])
    assert res["holes"][0]["at"] == [110.1, 95.1]
    assert tuple(holes(pcb, set())["H1"]["at"]) == (110.1, 95.1)


def test_place_one_on_an_empty_board_is_h1(rect):
    d, pcb = rect
    before = fps(pcb)
    place_at(d, [95, 125])
    assert list(holes(pcb, before)) == ["H1"]


def test_place_one_refused_on_a_pad(rect):
    d, pcb = rect
    r1 = next(f for f in fps(pcb).values() if f["reference"] == "R1")
    refused_at(d, pcb, [r1["at"][0], r1["at"][1]], "r1")


def test_place_one_refused_on_a_track():
    seg = ('\t(segment (start 100 95) (end 120 95) (width 0.25) (layer "F.Cu") '
           '(net "GND") (uuid "%s"))\n' % _uid())
    d, pcb = make_board(rect_outline(90, 90, 130, 130) + seg)
    try:
        refused_at(d, pcb, [110, 95], "a track")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_place_one_refused_on_a_via():
    via = ('\t(via (at 110 95) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") '
           '(net "GND") (uuid "%s"))\n' % _uid())
    d, pcb = make_board(rect_outline(90, 90, 130, 130) + via)
    try:
        refused_at(d, pcb, [110, 95], "a via")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_place_one_refused_on_another_hole(rect):
    d, pcb = rect
    place_at(d, [110, 95])
    refused_at(d, pcb, [111, 95], "h1")


def test_place_one_refused_too_close_to_the_edge(rect):
    d, pcb = rect
    refused_at(d, pcb, [91, 95], "edge")


def test_place_one_refused_outside_the_outline(rect):
    d, pcb = rect
    refused_at(d, pcb, [60, 60], "outside")


@pytest.mark.parametrize("at", [None, [1], [1, 2, 3], ["a", 2], [float("nan"), 1], [True, 1], "ab"])
def test_place_one_malformed_at_is_refused(rect, at):
    d, pcb = rect
    before = raw(pcb)
    with pytest.raises(vc.CommandError):
        place_at(d, at)
    assert raw(pcb) == before


def test_place_one_unknown_size_and_no_outline_are_refused(rect):
    d, pcb = rect
    before = raw(pcb)
    with pytest.raises(vc.CommandError):
        place_at(d, [110, 95], size="M4")
    assert raw(pcb) == before
    d2, pcb2 = make_board("")
    try:
        refused_at(d2, pcb2, [110, 95], "outline")
    finally:
        shutil.rmtree(d2, ignore_errors=True)


def test_agent_tool_with_at_places_one_hole(rect):
    d, pcb = rect
    tool = next(t["function"] for t in ac.tool_schemas()
                if t["function"]["name"] == "design.mounting-holes")
    assert "at" in tool["parameters"]["properties"]
    assert tool["parameters"]["required"] == ["size"]
    res = ac.execute_tool(d, "design.mounting-holes", {"size": "M3", "at": [110, 95]},
                          auto_apply_small=True)
    assert res["ok"] is True and len(res["holes"]) == 1
    assert res["holes"][0]["at"] == [110, 95] and res["holes"][0]["ref"] == "H1"

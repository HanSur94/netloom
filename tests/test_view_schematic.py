"""view.schematic: region, highlight and marker numbers need no kicad-cli;
the rendered images are skipped without kicad-cli and a rasteriser."""
import asyncio
import os
import shutil
import sys
import zlib

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core as ac  # noqa: E402
import view_common as vc  # noqa: E402
import view_schematic as vs  # noqa: E402
from netloomcore.schematic.document import load_document  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "view", "blinker555_gaps.kicad_sch")
needs_render = pytest.mark.skipif(not vs.can_render(),
                                  reason="needs kicad-cli and a rasteriser")


@pytest.fixture(scope="module")
def doc():
    return load_document(FIXTURE)[0]


@pytest.fixture
def project(tmp_path):
    shutil.copy(FIXTURE, tmp_path / "blinker555.kicad_sch")
    return str(tmp_path)


def area(plan):
    x0, y0, x1, y1 = plan["region"].box
    return (x1 - x0) * (y1 - y0)


def decode(png):
    """(width, height, bytes per pixel, rows) of a non-interlaced 8-bit PNG"""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, head = 8, b"", None
    while pos < len(png):
        n = int.from_bytes(png[pos:pos + 4], "big")
        kind, body = png[pos + 4:pos + 8], png[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            head = (int.from_bytes(body[:4], "big"), int.from_bytes(body[4:8], "big"),
                    body[8], body[9])
        elif kind == b"IDAT":
            idat += body
        pos += n + 12
    w, h, depth, ctype = head
    assert depth == 8 and ctype in (2, 6), head
    bpp = 3 if ctype == 2 else 4
    raw, rows, prev, stride = zlib.decompress(idat), [], bytearray(w * bpp), w * bpp
    for y in range(h):
        f, row = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1:
                row[i] = (row[i] + a) & 255
            elif f == 2:
                row[i] = (row[i] + b) & 255
            elif f == 3:
                row[i] = (row[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(bytes(row))
        prev = row
    return w, h, bpp, rows


def count(png, test):
    w, h, bpp, rows = decode(png)
    return sum(1 for row in rows for x in range(w)
               if test(row[x * bpp], row[x * bpp + 1], row[x * bpp + 2]))


def accent(r, g, b):
    return r > 200 and g < 100 and b > 80      # the pink accent


def red(r, g, b):
    return r > 180 and g < 70 and b < 50       # a free wire end


# ---- regions, no kicad-cli ------------------------------------------------- #

def test_whole_sheet_caption_names_sheet_scale_and_region(doc):
    p = vs.plan(doc, {})
    assert p["region"].box == (0.0, 0.0, 297.0, 210.0)
    assert "blinker555_gaps.kicad_sch" in p["caption"]
    assert "zoom fit" in p["caption"] and "0,0–297,210 mm" in p["caption"]


def test_a_reference_region_is_smaller_and_stated(doc):
    whole, u1 = vs.plan(doc, {}), vs.plan(doc, {"region": "U1", "margin": 3})
    assert area(u1) < area(whole)
    assert u1["region"].box == (86.84, 66.84, 113.16, 93.16)
    assert "86.84,66.84–113.16,93.16 mm" in u1["caption"] and "U1" in u1["caption"]


def test_pin_net_and_selection_regions(doc):
    pin = vs.plan(doc, {"region": "U1.4"})
    assert pin["region"].box[0] < 89.84 < pin["region"].box[2]
    assert area(pin) < area(vs.plan(doc, {"region": "U1"}))
    assert area(vs.plan(doc, {"region": "+3V3"})) < area(vs.plan(doc, {}))
    sel = vs.plan(doc, {"region": "selection"}, selection=["U1"])
    assert sel["region"].box == vs.plan(doc, {"region": "U1"})["region"].box
    none = vs.plan(doc, {"region": "selection"})
    assert none["region"].box == (0.0, 0.0, 297.0, 210.0)
    assert "no selection" in none["caption"]


def test_unknown_names_are_errors_that_name_them(doc):
    for args, word in (({"region": "U99"}, "U99"), ({"region": "U1.99"}, "U1.99"),
                       ({"region": "NOPE"}, "NOPE"), ({"highlight": ["Q9"]}, "Q9")):
        with pytest.raises(vc.ViewError, match=word):
            vs.plan(doc, args)


def test_highlight_resolves_references_pins_and_nets(doc):
    p = vs.plan(doc, {"highlight": ["U1", "U1.4", "+3V3"]})
    assert [kind for kind, _ in p["highlight"]] == ["box", "box", "wires"]


def test_size_is_capped(doc):
    assert vs.plan(doc, {"size": 9000})["args"]["size"] == vc.MAX_SIZE
    assert vs.plan(doc, {})["args"]["size"] == 1600


# ---- markers, no kicad-cli ------------------------------------------------- #

def test_four_wire_ends_stop_short_of_the_pins_of_u1(doc):
    p = vs.plan(doc, {"region": "U1", "margin": 25, "zoom": 3, "markers": True})
    pins = {tuple(m["at"]) for m in p["pin_ends"]}
    assert (89.84, 85.08) in pins and (110.16, 80.0) in pins
    free = [tuple(m["at"]) for m in p["wire_ends"] if m["free"]]
    assert sorted(free) == [(87.3, 77.46), (87.3, 82.54), (87.3, 85.08), (112.7, 80.0)]
    assert not set(free) & pins
    # a wire that does reach a pin ends on it
    assert any(tuple(m["at"]) == (100.0, 90.16) and not m["free"] for m in p["wire_ends"])


def test_no_markers_unless_asked(doc):
    p = vs.plan(doc, {"region": "U1"})
    assert p["pin_ends"] == [] and p["wire_ends"] == []


# ---- tool sets and prompt -------------------------------------------------- #

def test_view_schematic_is_an_ask_tool_without_the_project_lock():
    assert "view.schematic" in ac.ASK_TOOLS and "view.schematic" in ac.UNLOCKED_TOOLS
    assert "view.schematic" in {t["function"]["name"] for t in ac.tool_schemas(ask=True)}


def test_read_only_call_is_dispatched(project):
    res = ac.execute_tool(project, "view.schematic", {"region": "U1"}, read_only=True)
    assert "not available" not in str(res.get("error"))


def test_the_prompt_tells_the_agent_to_look(project):
    text = ac.system_prompt(project)
    assert "inspect the result with the view tools" in text
    assert "before you report a task as done" in text


# ---- rendered, needs kicad-cli and a rasteriser ---------------------------- #

@needs_render
def test_whole_sheet_image(project):
    res = ac.execute_tool(project, "view.schematic", {}, read_only=True)
    png, caption = vc.image_of(res)
    assert len(png) <= vc.IMAGE_PART_MAX
    assert "zoom fit" in caption and "0,0–297,210 mm" in caption
    w, h, _, _ = decode(png)
    assert max(w, h) <= vc.MAX_SIZE


@needs_render
def test_highlight_changes_the_pixels(project):
    args = {"region": "U1", "margin": 5}
    plain = vc.image_of(ac.execute_tool(project, "view.schematic", args))[0]
    lit = vc.image_of(ac.execute_tool(project, "view.schematic",
                                      dict(args, highlight=["U1"])))[0]
    assert count(lit, accent) > count(plain, accent)


@needs_render
def test_markers_are_drawn(project):
    args = {"region": "U1", "margin": 25, "zoom": 3}
    plain = vc.image_of(ac.execute_tool(project, "view.schematic", args))[0]
    res = ac.execute_tool(project, "view.schematic", dict(args, markers=True))
    assert res["pin_ends"] and res["wire_ends"]
    assert count(vc.image_of(res)[0], red) > count(plain, red)


@needs_render
def test_over_mcp_image_plus_caption(project):
    pytest.importorskip("fastmcp")
    import mcp_server
    from fastmcp import Client
    server = mcp_server.build(project, read_only=True)

    async def run():
        async with Client(server) as client:
            return await client.call_tool("view.schematic", {"region": "U1"})
    out = asyncio.run(run())
    assert [c.type for c in out.content] == ["image", "text"]
    assert "U1" in out.content[1].text

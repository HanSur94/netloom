"""design.autoplace on the sectioned fixture (tests/fixtures/sections).

The golden file records the placement of the autoplace as it was before
by_sections existed; regenerate it only deliberately:
    python3 tests/test_autoplace_sections.py --record
"""
import json
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
import agent_board  # noqa: E402
import agent_core as ac  # noqa: E402
import pcb_model  # noqa: E402
import sch_model  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "sections")
sys.path.insert(0, FIXTURE)
import build  # noqa: E402

BOARD, SCH = "sections.kicad_pcb", "sections.kicad_sch"
GOLDEN = os.path.join(HERE, "autoplace_sections_golden.json")


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    for name in (BOARD, SCH):
        shutil.copyfile(os.path.join(FIXTURE, name), tmp_path / name)
    return str(tmp_path)


def autoplace(root, **args):
    return ac.execute_tool(root, "design.autoplace", dict(args, file=BOARD), apply_mode="all")


def placement(root):
    m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    return {f["reference"]: {"at": [round(v, 4) for v in f["at"]], "rot": f["rot"],
                             "layer": f["layer"]}
            for f in m.footprints()}


def schematic(root):
    return sch_model.SchModel.load(os.path.join(root, SCH), session="t-sections")


def test_schematic_has_the_four_sections_and_one_part_outside(root):
    sch = schematic(root)
    secs = sch.sections()
    assert [s["name"] for s in secs] == ["Input", "Protection", "Regulator", "MCU"]
    assert "J1" in secs[0]["members"]
    inside = {r for s in secs for r in s["members"]}
    everything = {ref for ref, _bb in sch._symbol_boxes()}
    assert len(everything - inside) == 1
    assert everything == {r for r, *_ in build.PARTS}


def test_sections_were_built_with_add_section(root, tmp_path):
    """Re-drawing the sections on a section-free copy gives the committed rectangles."""
    bare = tmp_path / "rebuilt"
    bare.mkdir()
    path = str(bare / SCH)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(build.schematic_text())
    model = sch_model.SchModel.load(path, session="t-rebuild")
    assert model.sections() == []
    for name in build.SECTIONS:
        model.add_section(name, [r for r, _k, _p, sec in build.PARTS if sec == name])
    got = [(s["name"], s["rect"], s["members"]) for s in model.sections()]
    want = [(s["name"], s["rect"], s["members"]) for s in schematic(root).sections()]
    assert got == want


def test_schematic_embeds_its_symbols(root):
    text = open(os.path.join(root, SCH), encoding="utf-8").read()
    assert text.count("(lib_symbols") == 1
    for lib_id in {v[0] for v in build.LIB.values()}:
        assert '(symbol "%s"' % lib_id in text


def test_board_has_an_outline_and_every_part_outside_it(root):
    m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    items = m.items()
    box = agent_board._outline_box(items)
    assert box == list(map(float, build.OUTLINE))
    fps = {f["reference"]: f for f in m.footprints()}
    assert set(fps) == {r for r, *_ in build.PARTS}
    parts = agent_board._part_boxes(m, items)
    assert set(parts) == set(fps)
    assert not any(agent_board._inside(p["at"], box) for p in parts.values())


def test_shared_rail_cap_goes_to_the_ic_it_is_drawn_next_to(root):
    m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    items = m.items()
    spots = agent_board.sheet_spots(os.path.join(root, BOARD))
    pairs = agent_board.decoupling_pairs(items, agent_board._fp_nodes(m), spots)
    assert pairs["C3"][0] == "U2"      # drawn beside the MCU, same +3V3 rail as the regulator
    assert pairs["C2"][0] == "U1"
    # without the schematic the shared rail is ambiguous: the position is what decides
    assert "C3" not in agent_board.decoupling_pairs(items, agent_board._fp_nodes(m))


def test_unchanged_autoplace_matches_the_golden(root):
    out = autoplace(root, by_sections=False)
    assert out["ok"] is True and out["applied"] is True
    with open(GOLDEN, encoding="utf-8") as fh:
        golden = json.load(fh)
    assert set(golden) == {r for r, *_ in build.PARTS}
    assert placement(root) == golden


# ---- by_sections ------------------------------------------------------------------ #

NAMES = ["Input", "Protection", "Regulator", "MCU"]


def members():
    return {s["name"]: s["members"] for s in schematic_sections()}


def schematic_sections():
    return sch_model.SchModel.load(os.path.join(FIXTURE, SCH), session="t-sec-fx").sections()


def run(root, **args):
    out = autoplace(root, **args)
    assert out["ok"] is True, out
    return out


def centre(root, ref):
    m = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    parts = agent_board._part_boxes(m, m.items())
    b = parts[ref]["box"]
    return (b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0


def inside(rect, c):
    return rect[0] <= c[0] <= rect[2] and rect[1] <= c[1] <= rect[3]


def test_every_part_lands_in_its_strip_left_to_right(root):
    out = run(root)
    secs = out["sections"]
    assert [s["name"] for s in secs] == NAMES + ["Other"]
    mem = members()
    for s in secs:
        want = mem.get(s["name"]) or ["R2"]
        assert sorted(s["refs"]) == sorted(want)
        for ref in s["refs"]:
            assert inside(s["rect"], centre(root, ref)), (s["name"], ref)
    xs = [s["rect"] for s in secs]
    for a, b in zip(xs, xs[1:]):
        assert abs(a[2] - b[0]) < 1e-3 and a[0] < b[0]


def test_strips_tile_the_usable_outline_and_follow_the_area(root):
    out = run(root)
    secs = out["sections"]
    box = list(map(float, build.OUTLINE))
    usable = agent_board._inset(box, agent_board.PLACE_MARGIN)
    assert abs(secs[0]["rect"][0] - usable[0]) < 1e-3 and abs(secs[-1]["rect"][2] - usable[2]) < 1e-3
    assert all(abs(s["rect"][1] - usable[1]) < 1e-3 and abs(s["rect"][3] - usable[3]) < 1e-3
               for s in secs)
    m = pcb_model.PcbModel.load(os.path.join(FIXTURE, BOARD))
    parts = agent_board._part_boxes(m, m.items())
    area = {s["name"]: sum((parts[r]["box"][2] - parts[r]["box"][0]) * (parts[r]["box"][3] - parts[r]["box"][1])
                           for r in s["refs"]) * (1 + agent_board.SECTION_SLACK) for s in secs}
    total = sum(area.values())
    checked = 0
    for s in secs:
        got = (s["rect"][2] - s["rect"][0]) / (usable[2] - usable[0])
        if s["name"] == "Other":      # one small part: held at its own width, not its share
            continue
        checked += 1
        assert abs(got - area[s["name"]] / total) < 0.1 * area[s["name"]] / total + 0.02
    assert checked == 4


def edit_board(root, old, new):
    path = os.path.join(root, BOARD)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    assert old in text
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text.replace(old, new))


def test_tall_outline_runs_top_to_bottom(root):
    edit_board(root, "(end 160 140)", "(end 130 190)")
    secs = run(root)["sections"]
    assert [s["name"] for s in secs] == NAMES + ["Other"]
    for a, b in zip(secs, secs[1:]):
        assert abs(a["rect"][3] - b["rect"][1]) < 1e-3 and a["rect"][1] < b["rect"][1]
    for s in secs:
        for ref in s["refs"]:
            assert inside(s["rect"], centre(root, ref)), (s["name"], ref)


def test_other_is_omitted_when_every_part_is_in_a_section(root):
    out = run(root, only=[r for r, *_ in build.PARTS if r != "R2"])
    assert [s["name"] for s in out["sections"]] == NAMES


def test_section_order_pins_the_strips(root):
    order = ["MCU", "Regulator", "Protection", "Input"]
    out = run(root, section_order=order)
    assert [s["name"] for s in out["sections"]][:4] == order


def test_unknown_section_name_is_refused_and_nothing_is_applied(root):
    before = placement(root)
    with pytest.raises(ValueError) as err:
        agent_board.autoplace(root, BOARD, {"section_order": ["Nope"]})
    for name in NAMES:
        assert name in str(err.value)
    assert placement(root) == before


def test_default_is_off_without_sections(root):
    sch = open(os.path.join(root, SCH), encoding="utf-8").read()
    with open(os.path.join(root, SCH), "w", encoding="utf-8") as fh:
        fh.write(sch[:sch.index("(text ")] + ")\n" if "(text " in sch else sch)
    assert _bare(root) == []
    out = run(root)
    assert "sections" not in out
    assert out["decoupled"] and {d["cap"]: d["ic"] for d in out["decoupled"]}["C3"] == "U2"


def _bare(root):
    return agent_board._schematic_sections(os.path.join(root, BOARD))


def test_decoupling_cap_follows_the_schematic_in_every_mode(root):
    for flag in (True, False):
        out = run(root, by_sections=flag)
        assert {d["cap"]: d["ic"] for d in out["decoupled"]}["C3"] == "U2"
        shutil.copyfile(os.path.join(FIXTURE, BOARD), os.path.join(root, BOARD))


def test_section_that_does_not_fit_falls_back_to_the_whole_board(root, tmp_path):
    edit_board(root, "(end 160 140)", "(end 160 112)")
    other = tmp_path / "off"
    other.mkdir()
    for name in (BOARD, SCH):
        shutil.copyfile(os.path.join(root, name), other / name)
    out = run(root, by_sections=True)
    assert out["sections_failed"] and set(out["sections_failed"]) <= set(NAMES + ["Other"])
    assert [s["name"] for s in out["sections"]]
    run(str(other), by_sections=False)
    assert placement(root) == placement(str(other))


def test_locked_in_only_is_refused_and_outside_locked_is_skipped(root):
    edit_board(root, '(uuid "44c89eee-6c20-554d-b6e7-d1ea7c7baee6") (at 44 200)',
               '(uuid "44c89eee-6c20-554d-b6e7-d1ea7c7baee6") (locked yes) (at 44 200)')
    refused = autoplace(root, by_sections=True, only=["R1"])
    assert refused.get("code") == "locked" or refused.get("ok") is False
    out = run(root, by_sections=True)
    assert out["skipped_locked"] == ["R1"]
    assert all("R1" not in s["refs"] for s in out["sections"])
    assert placement(root)["R1"]["at"] == [44.0, 200.0]


def test_bad_option_types_raise(root):
    for bad in ({"by_sections": "yes"}, {"section_order": "MCU"}, {"section_order": [1]}):
        with pytest.raises(ValueError):
            agent_board.autoplace(root, BOARD, bad)


def record():
    import tempfile
    os.environ["NETLOOM_NO_DISPATCH"] = "1"
    with tempfile.TemporaryDirectory() as tmp:
        for name in (BOARD, SCH):
            shutil.copyfile(os.path.join(FIXTURE, name), os.path.join(tmp, name))
        assert autoplace(tmp)["applied"] is True
        with open(GOLDEN, "w", encoding="utf-8") as fh:
            json.dump(placement(tmp), fh, indent=1, sort_keys=True)
            fh.write("\n")


# ---- HTTP route, tool schema and PCB document ------------------------------ #

def route(root, **body):
    import view_outline
    return view_outline.autoplace(dict(body, file=BOARD), root)


def test_route_forwards_by_sections_and_section_order(root):
    order = ["MCU", "Regulator", "Protection", "Input"]
    out = route(root, by_sections=True, section_order=order)
    assert [s["name"] for s in out["result"]["sections"]][:4] == order
    assert out["document"]["sections"] == NAMES


def test_route_unknown_section_name_is_400_listing_the_sections(root):
    import view_api_v1 as api
    with pytest.raises(api.ApiError) as err:
        route(root, by_sections=True, section_order=["Nope"])
    assert err.value.code == 400
    assert all(n in err.value.reason for n in NAMES)


def test_tool_schema_describes_both_options():
    spec = next(t["function"] for t in ac.tool_schemas()
                if t["function"]["name"] == "design.autoplace")
    props = spec["parameters"]["properties"]
    assert props["by_sections"]["type"] == "boolean"
    assert "default" in props["by_sections"]["description"]
    assert props["section_order"]["type"] == "array"
    assert props["section_order"]["items"]["type"] == "string"
    assert props["section_order"]["description"]


def test_pcb_document_lists_sections_in_schematic_order(root):
    import view_api_v1 as api
    assert api.document(root, "pcb", BOARD)["sections"] == NAMES


def test_pcb_document_sections_empty_without_schematic(root):
    import view_api_v1 as api
    os.remove(os.path.join(root, SCH))
    assert api.document(root, "pcb", BOARD)["sections"] == []


def test_pcb_document_not_stale_after_the_schematic_changes(root):
    import view_api_v1 as api
    assert api.document(root, "pcb", BOARD)["sections"] == NAMES
    schematic(root).add_section("Extra", ["J1"])
    assert api.document(root, "pcb", BOARD)["sections"] == NAMES + ["Extra"]
    shutil.copyfile(os.path.join(FIXTURE, SCH), os.path.join(root, SCH))
    assert api.document(root, "pcb", BOARD)["sections"] == NAMES


if __name__ == "__main__":
    if "--record" in sys.argv:
        record()
    else:
        sys.exit(pytest.main([__file__, "-q"]))

"""Agent tool gaps: clear a footprint, board / BOM flags, move a part's text,
add to and remove from the plan's lists."""
import json
import os
import shutil

import pytest

import agent_core
import agent_plan
import kicad_sexpr as ks
import netloom as ev
import sch_model

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "..", "samples", "rc_led")


@pytest.fixture
def project(tmp_path, monkeypatch):
    dst = tmp_path / "rc_led"
    shutil.copytree(SAMPLE, dst, ignore=shutil.ignore_patterns(".netloom"))
    monkeypatch.setenv("NETLOOM_ROOTS", str(tmp_path))
    return str(dst)


def _edit(project, op, args):
    return agent_core.execute_tool(project, "model.sch." + op, args, auto_apply_small=True)


def _symbol(project, ref):
    tree = ks.parse(open(os.path.join(project, "rc_led.kicad_sch"), encoding="utf-8").read())
    for node in ks.children(tree, "symbol"):
        props = {p[1].text: p for p in ks.children(node, "property") if len(p) > 2}
        if props["Reference"][2].text == ref:
            return node, props
    raise AssertionError("no %s" % ref)


def test_an_empty_footprint_clears_the_field_and_keeps_it(project):
    assert _symbol(project, "R1")[1]["Footprint"][2].text
    out = _edit(project, "set-footprint", {"id": "R1", "footprint": ""})
    assert out.get("ok"), out
    assert _symbol(project, "R1")[1]["Footprint"][2].text == ""


def test_a_footprint_that_is_not_empty_still_needs_library_and_name(project):
    out = _edit(project, "set-footprint", {"id": "R1", "footprint": "nonsense"})
    assert not out.get("ok") and "Library:Name" in out["error"]


def test_part_flags_exclude_a_part_from_board_and_bom_in_one_step(project):
    out = _edit(project, "set-part-flags", {"id": "R1", "on_board": False, "in_bom": False})
    assert out.get("ok"), out
    node, _ = _symbol(project, "R1")
    assert ks.value(node, "on_board") == "no" and ks.value(node, "in_bom") == "no"
    other, _ = _symbol(project, "D1")
    assert ks.value(other, "on_board") == "yes"
    back = _edit(project, "set-part-flags", {"id": "R1", "on_board": True, "in_bom": True})
    assert back.get("ok") and ks.value(_symbol(project, "R1")[0], "on_board") == "yes"


def test_part_flags_need_true_or_false_and_a_real_part(project):
    bad = _edit(project, "set-part-flags", {"id": "R1", "on_board": "no", "in_bom": True})
    assert not bad.get("ok") and "true or false" in bad["error"]
    gone = _edit(project, "set-part-flags", {"id": "R99", "on_board": False, "in_bom": True})
    assert not gone.get("ok") and "not a symbol" in gone["error"]


def test_move_field_moves_one_text_and_keeps_its_angle(project):
    _, props = _symbol(project, "R1")
    before = ks.values(props["Value"], "at")
    ref_before = ks.values(props["Reference"], "at")
    out = _edit(project, "move-field", {"id": "R1", "field": "Value", "at": [33.3, 44.4]})
    assert out.get("ok"), out
    _, props = _symbol(project, "R1")
    after = ks.values(props["Value"], "at")
    assert [float(after[0]), float(after[1])] == [33.3, 44.4]
    assert after[2:] == before[2:]
    assert ks.values(props["Reference"], "at") == ref_before


def test_move_field_only_moves_reference_or_value(project):
    out = _edit(project, "move-field", {"id": "R1", "field": "Footprint", "at": [1, 2]})
    assert not out.get("ok") and "enum" in out["error"]


def test_the_new_ops_do_not_ask_for_review():
    flags = {"kind": "sch", "op": "set-part-flags",
             "args": {"id": "R1", "on_board": False, "in_bom": False}}
    move = {"kind": "sch", "op": "move-field",
            "args": {"id": "R1", "field": "Value", "at": [1.0, 2.0]}}
    assert ev.classify_request(flags) == (False, "single field edit")
    assert ev.classify_request(move) == (False, "single field edit")


# ---- plan lists ---------------------------------------------------------- #

def _plan(project, **kw):
    return agent_core.execute_tool(project, "plan.update", kw)


def test_add_appends_and_keeps_the_stored_entries(project):
    _plan(project, patch={"decisions": ["a", "b"], "next": ["x"]})
    out = _plan(project, add={"decisions": ["c", "d"]})
    assert out["ok"] and out["plan"]["decisions"] == ["a", "b", "c", "d"]
    assert out["plan"]["next"] == ["x"]


def test_remove_takes_positions_of_the_stored_list(project):
    _plan(project, patch={"next": ["x", "y", "z"]})
    out = _plan(project, remove={"next": [0, 2]}, add={"next": ["w"]})
    assert out["plan"]["next"] == ["y", "w"]


def test_remove_refuses_a_position_that_is_not_there_and_writes_nothing(project):
    _plan(project, patch={"next": ["x"]})
    out = _plan(project, remove={"next": [3]})
    assert not out["ok"] and "no entry 3" in out["error"]
    assert agent_plan.load_plan(project)["next"] == ["x"]


def test_a_list_is_either_replaced_or_edited_not_both(project):
    out = _plan(project, patch={"decisions": ["z"]}, add={"decisions": ["c"]})
    assert not out["ok"] and "not both" in out["error"]


def test_add_is_validated_like_a_patch(project):
    assert not _plan(project, add={"parts": [{"no": "role"}]})["ok"]
    assert not _plan(project, add={"nonsense": ["a"]})["ok"]
    assert not _plan(project, add={"decisions": "a"})["ok"]
    steps = _plan(project, add={"steps": [{"text": "check", "status": "waiting"}]})
    assert steps["ok"] and steps["plan"]["steps"][-1]["text"] == "check"


def test_a_shortened_text_in_the_prompt_says_so(project):
    long = "The firmware limits the LED current " + "because " * 40 + "of the 4 A fuse"
    plan = agent_plan.validate({"decisions": [long, "short one"]})
    text = agent_plan.summary(plan)
    line = next(l for l in text.splitlines() if l.startswith("- decided: The firmware"))
    assert line.endswith(agent_plan.CUT) and len(line) <= 175
    assert "never write a shortened text back" in text
    assert "shortened" not in agent_plan.summary(agent_plan.validate({"decisions": ["short one"]}))


def test_list_items_shows_where_the_texts_are_and_the_flags_that_are_off(project):
    def r1():
        out = agent_core.execute_tool(project, "model.list-items", {"kind": "sch"})
        return next(s for s in out["items"]["symbols"] if s["reference"] == "R1")
    before = r1()
    assert set(before["texts"]) == {"Reference", "Value"} and "on_board" not in before
    _edit(project, "set-part-flags", {"id": "R1", "on_board": False, "in_bom": True})
    _edit(project, "move-field", {"id": "R1", "field": "Reference", "at": [12.5, 7.25]})
    after = r1()
    assert after["on_board"] is False and "in_bom" not in after
    assert after["texts"]["Reference"] == [12.5, 7.25]


# ---- review points of the first round ------------------------------------- #

def test_an_empty_add_or_remove_counts_as_not_given(project):
    out = _plan(project, patch={"next": ["x"]}, add={}, remove={})
    assert out["ok"] and out["plan"]["next"] == ["x"]


def test_a_plan_that_fits_is_not_shortened_for_a_note_it_does_not_need():
    lines = ["decision number %03d padded out to a fixed length of text" % i for i in range(40)]
    plan = agent_plan.validate({"decisions": lines})
    while len(agent_plan.summary(plan)) < agent_plan.SUMMARY_CAP - 80 or \
            "shortened" in agent_plan.summary(plan):
        if "shortened" in agent_plan.summary(plan):
            plan["decisions"].pop()
        else:
            plan["decisions"].append("x" * 20)
            if "shortened" in agent_plan.summary(plan):
                plan["decisions"].pop()
                break
    text = agent_plan.summary(plan)
    assert "shortened" not in text and len(text) <= agent_plan.SUMMARY_CAP
    assert text.count("- decided:") == len(plan["decisions"])


def test_an_ellipsis_the_user_wrote_is_not_a_cut():
    text = agent_plan.summary(agent_plan.validate({"decisions": ["wait and see…"]}))
    assert "wait and see…" in text and "shortened" not in text


def test_the_summary_with_cut_texts_stays_inside_the_cap():
    plan = agent_plan.validate({"decisions": ["long " * 60 + str(i) for i in range(30)]})
    text = agent_plan.summary(plan)
    assert len(text) <= agent_plan.SUMMARY_CAP and "never write a shortened text back" in text
    assert "\ue000" not in text


def test_move_field_moves_the_net_name_of_a_power_symbol(project):
    out = agent_core.execute_tool(project, "model.list-items", {"kind": "sch"})
    power = next(s for s in out["items"]["symbols"] if s["reference"].startswith("#PWR"))
    assert set(power["texts"]) == {"Value"} and "on_board" not in power
    moved = _edit(project, "move-field", {"id": power["uuid"], "field": "Value", "at": [5.5, 6.5]})
    assert moved.get("ok"), moved
    out = agent_core.execute_tool(project, "model.list-items", {"kind": "sch"})
    again = next(s for s in out["items"]["symbols"] if s["uuid"] == power["uuid"])
    assert again["texts"]["Value"] == [5.5, 6.5]


def test_update_pcb_with_its_defaults_is_staged_as_destructive(project):
    out = agent_core.execute_tool(project, "design.update-pcb", {})
    assert out.get("ok"), out
    ghost = ev.read_ghosts(project)[-1]
    assert ghost["op"] == "update-from-schematic" and ghost["class"] == "destructive"
    agent_core.execute_tool(project, "design.update-pcb", {"delete_extra": False, "replace": False})
    assert ev.read_ghosts(project)[-1]["class"] != "destructive"


# ---- a tool sweep on a real project: part names, full autonomy, datasheet lookup ----

def test_move_rotate_and_delete_take_part_references(project):
    import agent_core as ac

    def sym(ref):
        items = ac._dispatch(project, "model.list-items", {"kind": "sch"})["items"]["symbols"]
        return next(s for s in items if s["reference"] == ref)
    ref = next(s["reference"] for s in ac._dispatch(project, "model.list-items", {"kind": "sch"})["items"]["symbols"]
               if not s["reference"].startswith("#"))
    before = sym(ref)
    out = ac._dispatch(project, "model.sch.move-items", {"ids": [ref], "dx": 2.54, "dy": 0}, apply_mode="all")
    assert out["ok"] and out["applied"], out
    assert round(sym(ref)["at"][0] - before["at"][0], 2) == 2.54
    out = ac._dispatch(project, "model.sch.rotate-items", {"ids": [ref], "angle": 90}, apply_mode="all")
    assert out["ok"] and sym(ref)["rot"] == (before["rot"] + 90) % 360
    # a uuid still works, an unknown name is still refused
    assert ac._dispatch(project, "model.sch.move-items", {"ids": [before["uuid"]], "dx": 0, "dy": 2.54},
                        apply_mode="all")["ok"]
    with pytest.raises(ValueError, match="not a symbol"):
        ac._dispatch(project, "model.sch.move-items", {"ids": ["ZZ99"], "dx": 1, "dy": 1}, apply_mode="all")


def test_board_moves_take_part_references_and_keep_rotation_and_side(project):
    import agent_core as ac

    def fp(ref):
        return next(f for f in ac._dispatch(project, "model.list-items", {"kind": "pcb"})["items"]["footprints"]
                    if f["reference"] == ref)
    ref = ac._dispatch(project, "model.list-items", {"kind": "pcb"})["items"]["footprints"][0]["reference"]
    before = fp(ref)
    out = ac._dispatch(project, "model.pcb.move-items", {"ids": [ref], "dx": 1.0, "dy": 0}, apply_mode="all")
    assert out["ok"], out
    assert round(fp(ref)["at"][0] - before["at"][0], 3) == 1.0
    target = [round(before["at"][0] + 3, 3), round(before["at"][1], 3)]
    out = ac._dispatch(project, "model.pcb.place-footprints", {"moves": [{"id": ref, "at": target}]},
                       apply_mode="all")
    assert out["ok"], out
    after = fp(ref)
    assert [round(v, 3) for v in after["at"]] == target
    assert (after["rot"], after["layer"]) == (before["rot"], before["layer"])


def test_full_autonomy_applies_board_setup_at_once(project):
    import agent_core as ac
    staged = ac._dispatch(project, "design.set-rules", {"preset": "jlcpcb-2l"}, apply_mode="small")
    assert staged["ok"] and staged["applied"] is False and staged["pending"]
    ac._dispatch(project, "agent.ghosts", {"action": "dismiss", "id": "*"})
    out = ac._dispatch(project, "design.set-rules", {"preset": "jlcpcb-2l"}, apply_mode="all")
    assert out["ok"] and out["applied"] is True and "pending" not in out, out
    assert ac._dispatch(project, "agent.ghosts", {"action": "list"})["count"] == 0
    rules = ac._dispatch(project, "design.board-setup", {})["setup"]["rules"]
    assert rules["min_track_width"] == staged["setup"]["rules"]["min_track_width"]


def test_datasheet_lookup_skips_catalogue_rows_without_a_real_code(monkeypatch):
    import datasheet
    import view_parts
    rows = [{"mpn": "BH1750FVI", "lcsc": "C9900259973"}, {"mpn": "BH1750FVI-TR", "lcsc": "C78960"},
            {"mpn": "OTHER", "lcsc": "C1"}]
    monkeypatch.setattr(view_parts, "search", lambda q, src, root: {"results": rows})
    assert datasheet.find_part("BH1750FVI", "/tmp") == "C78960"
    assert datasheet.find_part("bh1750fvi-tr", "/tmp") == "C78960"
    monkeypatch.setattr(view_parts, "search", lambda q, src, root: {"results": rows[:1]})
    assert datasheet.find_part("BH1750FVI", "/tmp") is None


def test_a_new_net_class_takes_what_is_not_given_from_default(project):
    import agent_core as ac
    out = ac._dispatch(project, "design.set-netclass", {"name": "Power", "width": 0.4, "nets": ["GND"]},
                       apply_mode="all")
    assert out["ok"] and out["applied"] is True, out
    classes = {c["name"]: c for c in ac._dispatch(project, "design.board-setup", {})["setup"]["classes"]}
    assert classes["Power"]["track_width"] == 0.4
    assert classes["Power"]["via_drill"] == classes["Default"]["via_drill"]
    assert classes["Power"]["clearance"] == classes["Default"]["clearance"]


def _prop(found, name):
    prop = found[1].get(name)
    return prop[2].text if prop is not None else None


def test_set_field_writes_an_mpn_that_the_bom_can_carry(project):
    out = _edit(project, "set-field", {"id": "R1", "name": "LCSC", "value": "C25804"})
    assert out["ok"] and out["applied"], out
    assert _prop(_symbol(project, "R1"), "LCSC") == "C25804"
    out = _edit(project, "set-field", {"id": "R1", "name": "LCSC", "value": "C1"})
    assert _prop(_symbol(project, "R1"), "LCSC") == "C1"
    out = _edit(project, "set-field", {"id": "R1", "name": "LCSC", "value": ""})
    assert out["ok"] and _prop(_symbol(project, "R1"), "LCSC") is None
    for bad in ({"id": "R1", "name": "Value", "value": "1k"}, {"id": "R1", "name": "(x", "value": "1"},
                {"id": "ZZ9", "name": "MPN", "value": "1"}):
        out = _edit(project, "set-field", bad)
        assert out["ok"] is False, bad


def test_set_field_finds_an_existing_field_whatever_the_case_and_keeps_kicads_own(project):
    _edit(project, "set-field", {"id": "R1", "name": "MPN", "value": "RC0603"})
    out = _edit(project, "set-field", {"id": "R1", "name": "mpn", "value": "RC0603FR"})
    assert out["ok"], out
    props = _symbol(project, "R1")[1]
    assert _prop((None, props), "MPN") == "RC0603FR" and "mpn" not in props
    assert "Datasheet" in props
    out = _edit(project, "set-field", {"id": "R1", "name": "datasheet", "value": ""})
    assert out["ok"], out
    props = _symbol(project, "R1")[1]
    assert "Datasheet" in props and _prop((None, props), "Datasheet") == ""
    out = _edit(project, "set-field", {"id": "R1", "name": "Mpn", "value": ""})
    assert "MPN" not in _symbol(project, "R1")[1]

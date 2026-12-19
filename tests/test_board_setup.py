"""Board setup: rules and net classes in .kicad_pro, layers / stackup / mask in the board."""

import json
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, HERE)

import agent_core as ac  # noqa: E402
import board_rules  # noqa: E402
import board_setup as bs  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_commands  # noqa: E402
import view_outline  # noqa: E402
from test_agent_new_project import needs_cli  # noqa: E402

SAMPLE = os.path.join(ROOT, "samples", "rc_led")
PCB, PRO = "rc_led.kicad_pcb", "rc_led.kicad_pro"


@pytest.fixture
def proj(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    root = str(tmp_path_factory.mktemp("proj"))
    for name in os.listdir(SAMPLE):
        src = os.path.join(SAMPLE, name)
        # files only: a local run may leave an ignored .netloom/ state folder in the sample
        if os.path.isfile(src) and not name.endswith(".kicad_prl"):
            shutil.copy(os.path.join(SAMPLE, name), root)
    yield root


def text(proj, name):
    with open(os.path.join(proj, name), encoding="utf-8") as fh:
        return fh.read()


def pro(proj):
    return json.loads(text(proj, PRO))


def save(proj, patch):
    return view_outline.setup_post({"file": PCB, "patch": patch}, proj)


def refused(proj, patch):
    before = (text(proj, PCB), text(proj, PRO))
    with pytest.raises(api.ApiError) as exc:
        save(proj, patch)
    assert (text(proj, PCB), text(proj, PRO)) == before
    return exc.value


def tool(proj, _tool, **args):
    return ac.execute_tool(proj, _tool, dict(args, file=PCB))


# ---- reading ------------------------------------------------------------------- #

def test_read_reports_what_kicad_saved(proj):
    out = view_outline.setup_get(proj, PCB)["setup"]
    assert out["rules"]["min_track_width"] == 0.2 and out["rules"]["min_via_drill"] == 0.3
    assert out["rules"]["min_copper_edge_clearance"] == 0.5
    assert [c["name"] for c in out["classes"]] == ["Default"]
    assert out["classes"][0]["track_width"] == 0.2 and out["classes"][0]["nets"] == []
    assert out["layers"] == {"count": 2, "copper": ["F.Cu", "B.Cu"]}
    assert out["thickness"] == 1.6 and out["mask"]["pad_to_mask_clearance"] == 0.0
    assert {p["id"] for p in out["presets"]} == {"jlcpcb-2l", "jlcpcb-4l", "jlcpcb-6l", "jlcpcb-8l",
                                                     "pcbway-2l"}
    assert all(p["source"].startswith("https://") and p["checked"] for p in out["presets"])


def test_a_minimal_project_file_reads_as_kicads_defaults(proj):
    with open(os.path.join(proj, PRO), "w") as fh:
        fh.write('{\n  "meta": {\n    "filename": "x.kicad_pro",\n    "version": 3\n  }\n}\n')
    out = bs.read(os.path.join(proj, PCB))
    assert out["rules"]["min_via_diameter"] == 0.5 and out["classes"][0]["name"] == "Default"
    save(proj, {"netclass": {"name": "Power", "clearance": 0.3, "track_width": 0.5,
                             "via_diameter": 0.8, "via_drill": 0.4, "nets": ["+3V3"]}})
    names = [c["name"] for c in pro(proj)["net_settings"]["classes"]]
    assert names == ["Default", "Power"]


def test_read_reports_net_patterns_in_the_projects_order(proj):
    order = [("+*", "Power"), ("LED*", "HighSpeed"), ("*_A", "Power")]
    p = pro(proj)
    p["net_settings"]["classes"] = [{"name": n} for n in ("Default", "Power", "HighSpeed")]
    p["net_settings"]["netclass_patterns"] = [{"pattern": a, "netclass": b} for a, b in order]
    with open(os.path.join(proj, PRO), "w", encoding="utf-8") as fh:
        json.dump(p, fh)
    out = bs.read(os.path.join(proj, PCB))
    assert [(r["pattern"], r["netclass"]) for r in out["net_patterns"]] == order


# ---- the project file ---------------------------------------------------------- #

def test_saving_nothing_new_leaves_both_files_byte_identical(proj):
    before = (text(proj, PCB), text(proj, PRO))
    now = bs.read(os.path.join(proj, PCB))
    out = save(proj, {"rules": now["rules"], "classes": now["classes"],
                      "mask": now["mask"], "layers": 2})["result"]
    assert out["changed"] == [] and out["pro"] is False and out["seq"] is None
    assert (text(proj, PCB), text(proj, PRO)) == before
    assert not os.path.exists(os.path.join(proj, ".netloom", PRO + ".bak"))


def test_rules_land_in_the_project_file_and_nothing_else_moves(proj):
    before = pro(proj)
    out = save(proj, {"rules": {"min_track_width": 0.15, "min_via_drill": 0.25}})
    assert sorted(out["result"]["changed"]) == ["min_track_width", "min_via_drill"]
    after = pro(proj)
    rules = after["board"]["design_settings"]["rules"]
    assert rules["min_track_width"] == 0.15 and rules["min_through_hole_diameter"] == 0.25
    rules.update(min_track_width=0.2, min_through_hole_diameter=0.3)
    assert after == before
    assert json.loads(text(proj, ".netloom/" + PRO + ".bak")) == before
    assert out["result"]["backup"] == ".netloom/" + PRO + ".bak"
    assert out["setup"]["rules"]["min_track_width"] == 0.15


def test_a_preset_fills_the_minimums_and_single_values_win(proj):
    out = save(proj, {"preset": "jlcpcb-2l", "rules": {"min_clearance": 0.2}})["result"]
    assert out["preset"] == "jlcpcb-2l"
    rules = bs.read(os.path.join(proj, PCB))["rules"]
    assert rules["min_track_width"] == 0.127 and rules["min_clearance"] == 0.2
    assert rules["min_copper_edge_clearance"] == 0.3


def test_net_classes_keep_kicads_other_fields_and_carry_their_nets(proj):
    rows = [{"name": "Default", "clearance": 0.2, "track_width": 0.25, "via_diameter": 0.6,
             "via_drill": 0.3},
            {"name": "Power", "clearance": 0.25, "track_width": 0.6, "via_diameter": 0.9,
             "via_drill": 0.4, "diff_pair_width": 0.3, "diff_pair_gap": 0.2,
             "nets": ["+3V3", "V*"]}]
    save(proj, {"classes": rows})
    net = pro(proj)["net_settings"]
    default, power = net["classes"]
    assert default["track_width"] == 0.25 and default["priority"] == 2147483647
    assert default["bus_width"] == 12 and "pcb_color" in default          # KiCad's own keys stay
    assert power["name"] == "Power" and power["priority"] == 0 and power["wire_width"] == 6
    assert power["diff_pair_width"] == 0.3 and power["diff_pair_gap"] == 0.2
    assert net["netclass_patterns"] == [{"netclass": "Power", "pattern": "+3V3"},
                                        {"netclass": "Power", "pattern": "V*"}]
    got = bs.read(os.path.join(proj, PCB))["classes"]
    assert got[1]["nets"] == ["+3V3", "V*"] and got[1]["track_width"] == 0.6


def test_the_rules_reader_and_the_document_see_the_new_classes(proj):
    assert api.document(proj, "pcb", PCB)["rules"]["classes"][0]["track_width"] == 0.2
    save(proj, {"netclass": {"name": "Power", "clearance": 0.25, "track_width": 0.6,
                             "via_diameter": 0.9, "via_drill": 0.4, "nets": ["+3V3"]}})
    rules = board_rules.RuleSet(proj)
    assert rules.for_net("+3V3")["track_width"] == 0.6
    assert rules.for_net("GND")["track_width"] == 0.2
    names = [c["name"] for c in api.document(proj, "pcb", PCB)["rules"]["classes"]]
    assert "Power" in names               # the cached board document followed the project file


def test_netclass_updates_one_class_and_leaves_the_others(proj):
    save(proj, {"netclass": {"name": "Power", "clearance": 0.25, "track_width": 0.6,
                             "via_diameter": 0.9, "via_drill": 0.4, "nets": ["+3V3"]}})
    save(proj, {"netclass": {"name": "Power", "track_width": 0.8}})
    power = bs.read(os.path.join(proj, PCB))["classes"][1]
    assert power["track_width"] == 0.8 and power["clearance"] == 0.25 and power["nets"] == ["+3V3"]


# ---- the board file ------------------------------------------------------------- #

def test_four_layers_and_back_is_one_undo_step_each(proj):
    path = os.path.join(proj, PCB)
    before = text(proj, PCB)
    out = save(proj, {"layers": 4})
    assert out["setup"]["layers"]["copper"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert '(4 "In1.Cu" signal)' in text(proj, PCB) and '(6 "In2.Cu" signal)' in text(proj, PCB)
    names = [r["name"] for r in out["setup"]["stackup"]]
    assert names.index("F.Cu") < names.index("In1.Cu") < names.index("In2.Cu") < names.index("B.Cu")
    assert abs(out["setup"]["thickness"] - 1.6) < 0.01
    assert out["document"]["copper"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    view_commands.apply("pcb", path, proj, [{"op": "undo"}])
    assert text(proj, PCB) == before
    view_commands.apply("pcb", path, proj, [{"op": "redo"}])
    assert bs.read(path)["layers"]["count"] == 4
    save(proj, {"layers": 2})
    assert bs.read(path)["layers"]["copper"] == ["F.Cu", "B.Cu"]
    assert "In1.Cu" not in text(proj, PCB)


def test_going_back_to_two_layers_is_refused_while_inner_copper_exists(proj):
    save(proj, {"layers": 4})
    path = os.path.join(proj, PCB)
    with view_commands._LOCK:
        m = view_commands._model("pcb", path, proj)
        m.edit("inner", [{"kind": "add-segments", "segments": [
            {"start": [110, 105], "end": [115, 105], "width": 0.25, "layer": "In1.Cu",
             "netcode": 0, "netname": ""}]}])
    err = refused(proj, {"layers": 2})
    assert err.code == 400 and "inner layer In1.Cu still carries" in err.reason


SIX = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]


def inner_track(proj, layer):
    path = os.path.join(proj, PCB)
    with view_commands._LOCK:
        m = view_commands._model("pcb", path, proj)
        m.edit("inner", [{"kind": "add-segments", "segments": [
            {"start": [110, 105], "end": [115, 105], "width": 0.25, "layer": layer,
             "netcode": 0, "netname": ""}]}])


def test_six_layers_from_two_in_one_step(proj):
    path = os.path.join(proj, PCB)
    before = text(proj, PCB)
    out = save(proj, {"layers": 6})
    assert out["setup"]["layers"] == {"count": 6, "copper": SIX}
    board = text(proj, PCB)
    for n, name in ((4, "In1.Cu"), (6, "In2.Cu"), (8, "In3.Cu"), (10, "In4.Cu")):
        assert '(%d "%s" signal)' % (n, name) in board
    names = [r["name"] for r in out["setup"]["stackup"]]
    assert [n for n in names if n.endswith(".Cu")] == SIX
    assert len([r for r in out["setup"]["stackup"] if r["type"] in ("core", "prepreg")]) == 5
    assert abs(out["setup"]["thickness"] - 1.6) < 0.01
    assert out["document"]["copper"] == SIX
    view_commands.apply("pcb", path, proj, [{"op": "undo"}])
    assert text(proj, PCB) == before


def test_four_to_six_keeps_the_inner_copper_and_six_to_four_drops_only_in3_in4(proj):
    path = os.path.join(proj, PCB)
    save(proj, {"layers": 4})
    inner_track(proj, "In2.Cu")
    save(proj, {"layers": 6})
    assert bs.read(path)["layers"]["copper"] == SIX
    assert '(layer "In2.Cu")' in text(proj, PCB)
    save(proj, {"layers": 4})                       # In3 / In4 are empty: fine
    assert bs.read(path)["layers"]["copper"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert "In3.Cu" not in text(proj, PCB) and '(layer "In2.Cu")' in text(proj, PCB)
    err = refused(proj, {"layers": 2})
    assert "In2.Cu still carries a segment" in err.reason


def test_going_down_from_six_is_refused_while_in3_or_in4_carry_copper(proj):
    save(proj, {"layers": 6})
    inner_track(proj, "In4.Cu")
    err = refused(proj, {"layers": 4})
    assert err.code == 400 and "In4.Cu still carries a segment" in err.reason


def test_only_a_via_that_ends_on_a_layer_that_goes_blocks_going_down(proj):
    save(proj, {"layers": 6})
    path = os.path.join(proj, PCB)
    with open(path, encoding="utf-8") as fh:
        board = fh.read()

    def with_via(a, b):
        via = ('\t(via (at 112 105) (size 0.6) (drill 0.3) (layers "%s" "%s") (net 0) '
               '(uuid "0f0e0d0c-0b0a-0908-0706-050403020100"))\n' % (a, b))
        return bs.ks.parse(board.rstrip().rstrip(")") + via + ")\n")
    gone = ["In3.Cu", "In4.Cu"]
    assert bs._inner_in_use(with_via("F.Cu", "B.Cu"), gone) is None       # a through via shrinks
    assert bs._inner_in_use(with_via("In2.Cu", "B.Cu"), gone) is None     # so does this buried one
    assert bs._inner_in_use(with_via("In2.Cu", "In4.Cu"), gone) == ("via", "In4.Cu")
    assert bs._inner_in_use(with_via("F.Cu", "In3.Cu"), gone) == ("via", "In3.Cu")


def test_a_through_via_does_not_stop_six_to_four(proj):
    path = os.path.join(proj, PCB)
    save(proj, {"layers": 6})
    view_commands.apply("pcb", path, proj, [{"op": "add-via", "at": [125, 104], "net": "GND"}])
    save(proj, {"layers": 4})
    assert bs.read(path)["layers"]["count"] == 4


def test_the_six_layer_preset_is_offered(proj):
    out = view_outline.setup_get(proj, PCB)["setup"]
    six = [p for p in out["presets"] if p["layers"] == 6]
    assert six and six[0]["id"] == "jlcpcb-6l"
    assert bs.inner_names(2) == [] and bs.inner_names(6) == SIX[1:-1]


EIGHT = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "In5.Cu", "In6.Cu", "B.Cu"]


def test_eight_layers_from_two_with_kicads_numbers_and_a_1_6_mm_stackup(proj):
    assert bs.LAYER_COUNTS == (2, 4, 6, 8)
    out = save(proj, {"layers": 8})
    assert out["setup"]["layers"] == {"count": 8, "copper": EIGHT}
    board = text(proj, PCB)
    for n, name in ((12, "In5.Cu"), (14, "In6.Cu")):
        assert '(%d "%s" signal)' % (n, name) in board
    rows = out["setup"]["stackup"]
    assert [r["name"] for r in rows if r["name"].endswith(".Cu")] == EIGHT
    assert abs(sum(r.get("thickness") or 0 for r in rows) - out["setup"]["thickness"]) < 1e-6
    assert abs(out["setup"]["thickness"] - 1.6) < 1e-6
    assert '(thickness 1.6)' in board


def test_the_legacy_numbering_gives_in5_and_in6_the_numbers_5_and_6(proj):
    path = os.path.join(proj, PCB)
    with open(path, encoding="utf-8") as fh:
        board = fh.read()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(board.replace('(2 "B.Cu" signal)', '(31 "B.Cu" signal)'))
    save(proj, {"layers": 8})
    board = text(proj, PCB)
    for n, name in ((1, "In1.Cu"), (5, "In5.Cu"), (6, "In6.Cu")):
        assert '(%d "%s" signal)' % (n, name) in board


def test_eight_round_trips(proj):
    path = os.path.join(proj, PCB)
    save(proj, {"layers": 8})
    save(proj, {"layers": 2})
    assert bs.read(path)["layers"]["copper"] == ["F.Cu", "B.Cu"]
    save(proj, {"layers": 6})
    save(proj, {"layers": 8})
    save(proj, {"layers": 6})
    assert bs.read(path)["layers"]["copper"] == SIX
    save(proj, {"layers": 4})
    save(proj, {"layers": 8})
    assert bs.read(path)["layers"]["copper"] == EIGHT


@pytest.mark.parametrize("layer", ["In5.Cu", "In6.Cu"])
def test_going_down_from_eight_is_refused_while_in5_or_in6_carry_copper(proj, layer):
    save(proj, {"layers": 8})
    inner_track(proj, layer)
    err = refused(proj, {"layers": 6})
    assert err.code == 400 and "%s still carries a segment" % layer in err.reason


def test_a_through_via_does_not_stop_eight_to_two(proj):
    path = os.path.join(proj, PCB)
    save(proj, {"layers": 8})
    view_commands.apply("pcb", path, proj, [{"op": "add-via", "at": [125, 104], "net": "GND"}])
    save(proj, {"layers": 2})
    assert bs.read(path)["layers"]["count"] == 2


def test_the_eight_layer_preset_is_6l_values_with_a_source_and_a_date(proj):
    p = bs.PRESETS["jlcpcb-8l"]
    assert p["layers"] == 8 and p["rules"] == bs.PRESETS["jlcpcb-6l"]["rules"]
    assert p["source"].startswith("https://jlcpcb.com/capabilities") and p["checked"]
    out = tool(proj, "design.set-rules", preset="jlcpcb-8l")
    assert out["ok"], out
    schema = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    assert "jlcpcb-8l" in schema["design.set-rules"]["parameters"]["properties"]["preset"]["enum"]


def test_the_kicad_tools_usage_text_names_in6(proj, capsys):
    import kicad_tools
    with pytest.raises(SystemExit):
        kicad_tools.h_add_track(proj, ["1", "2", "3", "4", "0.2", "In7x.Cu"])
    seen = capsys.readouterr()
    assert "In1.Cu..In6.Cu" in seen.err + seen.out


@needs_cli
def test_kicad_runs_drc_after_two_to_eight_and_eight_to_two(proj):
    for count in (8, 2):
        save(proj, {"layers": count})
        report = ac.execute_tool(proj, "run.kicad_drc", {"file": PCB})
        assert "Failed to load" not in json.dumps(report), report
        assert report.get("ok") is not False or "violations" in json.dumps(report), report


def test_the_agent_stages_and_applies_eight_layers(proj):
    out = tool(proj, "design.set-layers", count=8)
    assert out["ok"] and out["applied"] is False and out["pending"], out
    assert bs.read(os.path.join(proj, PCB))["layers"]["count"] == 2     # only a ghost so far
    (ghost,) = ev.read_ghosts(proj)
    report, err = ev.ghost_resolve(proj, ghost["id"], "apply")
    assert err is None and report["status"] == "applied", report
    assert bs.read(os.path.join(proj, PCB))["layers"]["copper"] == EIGHT


def test_stackup_and_mask_values_are_written_and_the_thickness_follows(proj):
    out = save(proj, {"stackup": [{"name": "F.Cu", "thickness": 0.07},
                                  {"name": "dielectric 1", "thickness": 1.0, "material": "FR408",
                                   "epsilon_r": 3.7}],
                      "mask": {"pad_to_mask_clearance": 0.05, "solder_mask_min_width": 0.1}})
    setup = out["setup"]
    rows = {r["name"]: r for r in setup["stackup"]}
    assert rows["F.Cu"]["thickness"] == 0.07 and rows["dielectric 1"]["material"] == "FR408"
    assert rows["dielectric 1"]["epsilon_r"] == 3.7
    assert setup["mask"]["pad_to_mask_clearance"] == 0.05
    assert setup["mask"]["solder_mask_min_width"] == 0.1
    assert abs(setup["thickness"] - (0.01 + 0.07 + 1.0 + 0.035 + 0.01)) < 1e-6
    assert sorted(out["result"]["changed"]) == ["mask", "stackup", "thickness"]
    assert "pcbplotparams" in text(proj, PCB)                 # the rest of (setup) stays


# ---- refusals ------------------------------------------------------------------- #

@pytest.mark.parametrize("patch,word", [
    ({}, "nothing to change"),
    ({"colour": 1}, "unknown setting"),
    ({"preset": "nope"}, "preset must be one of"),
    ({"rules": {"min_track_width": -1}}, "must be"),
    ({"rules": {"min_track_width": "0.2"}}, "must be a number"),
    ({"rules": {"speed": 1}}, "unknown rule"),
    ({"layers": 3}, "layers must be 2, 4, 6 or 8"),
    ({"layers": 10}, "layers must be 2, 4, 6 or 8"),
    ({"classes": []}, "classes must be a list"),
    ({"classes": [{"name": "Power", "clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6,
                   "via_drill": 0.3}]}, "Default net class cannot be removed"),
    ({"classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6,
                   "via_drill": 0.3, "nets": ["GND"]}]}, "give it no nets"),
    ({"classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.2}]}, "missing"),
    ({"netclass": {"name": "Bad\"Name", "track_width": 0.2}}, "name must be"),
    ({"netclass": {"name": "Default", "via_diameter": 0.3, "via_drill": 0.4}}, "via_drill must be smaller"),
    ({"netclass": {"name": "Default", "via_drill": 0.7}}, "via_drill must be smaller"),
    ({"netclass": {"name": "Default", "nets": ["bad net"]}}, "nets must be"),
    ({"stackup": [{"name": "Nope.Cu", "thickness": 0.1}]}, "has no layer Nope.Cu"),
    ({"stackup": [{"name": "F.Cu", "thickness": 99}]}, "must be"),
    ({"mask": {"shine": 1}}, "unknown mask setting"),
])
def test_bad_patches_are_refused_and_write_nothing(proj, patch, word):
    err = refused(proj, patch)
    assert err.code == 400 and word in err.reason, err.reason


def test_a_broken_project_file_is_reported_not_overwritten(proj):
    with open(os.path.join(proj, PRO), "w") as fh:
        fh.write("{ not json")
    with pytest.raises(api.ApiError) as exc:
        view_outline.setup_get(proj, PCB)
    assert exc.value.code == 422 and "not valid JSON" in exc.value.reason
    with pytest.raises(api.ApiError):
        save(proj, {"layers": 4})
    assert text(proj, PRO) == "{ not json"


# ---- agent tools ---------------------------------------------------------------- #

def test_agent_tools_stage_ghosts_and_write_only_on_apply(proj):
    before = (text(proj, PCB), text(proj, PRO))
    a = tool(proj, "design.set-netclass", name="Power", clearance=0.25, width=0.6,
             via_diameter=0.9, via_drill=0.4, nets=["+3V3"])
    b = tool(proj, "design.set-layers", count=4)
    c = tool(proj, "design.set-rules", preset="jlcpcb-4l")
    for out in (a, b, c):
        assert out["ok"] and out["applied"] is False and out["pending"], out
        assert out["class"] == "destructive"
    assert (text(proj, PCB), text(proj, PRO)) == before
    queue = ev.read_ghosts(proj)
    assert [g["op"] for g in queue] == ["board-setup"] * 3
    for g in queue:
        report, err = ev.ghost_resolve(proj, g["id"], "apply")
        assert err is None and report["status"] == "applied", report
    now = bs.read(os.path.join(proj, PCB))
    assert now["layers"]["count"] == 4 and now["rules"]["min_track_width"] == 0.1
    assert now["classes"][1]["name"] == "Power" and now["classes"][1]["track_width"] == 0.6


def test_a_dismissed_setup_ghost_changes_nothing(proj):
    before = (text(proj, PCB), text(proj, PRO))
    out = tool(proj, "design.set-layers", count=4)
    report, err = ev.ghost_resolve(proj, out["pending"], "dismiss")
    assert err is None and report["status"] == "dismissed"
    assert (text(proj, PCB), text(proj, PRO)) == before


@pytest.mark.parametrize("name,args,word", [
    ("design.set-layers", {"count": 10}, "layers must be 2, 4, 6 or 8"),
    ("design.set-rules", {}, "give a preset or rules"),
    ("design.set-rules", {"preset": "acme"}, "preset must be one of"),
    ("design.set-netclass", {"name": "", "width": 0.5}, "name must be"),
])
def test_agent_tools_refuse_bad_input_and_stage_nothing(proj, name, args, word):
    out = tool(proj, name, **args)
    assert not out["ok"] and word in out["error"], out
    assert ev.read_ghosts(proj) == []


def test_the_read_tool_and_the_schemas(proj):
    out = tool(proj, "design.board-setup")
    assert out["ok"] and out["setup"]["layers"]["count"] == 2
    assert "rules" not in out["setup"]["presets"][0]
    names = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    assert names["design.set-netclass"]["parameters"]["required"] == ["name"]
    assert names["design.set-layers"]["parameters"]["properties"]["count"]["enum"] == [2, 4, 6, 8]
    assert "model.pcb.board-setup" not in names and "model.pcb.add-copper" not in names
    assert "design.board-setup" in ac.ASK_TOOLS and "design.set-rules" not in ac.ASK_TOOLS


def test_the_router_copy_takes_the_project_rules_along(proj, tmp_path):
    import agent_board
    open(os.path.join(proj, "rc_led.kicad_dru"), "w").write("(version 1)\n")
    agent_board.copy_rules(os.path.join(proj, PCB), str(tmp_path))
    assert sorted(os.listdir(tmp_path)) == ["rc_led.kicad_dru", "rc_led.kicad_pro"]


# ---- KiCad ---------------------------------------------------------------------- #

@needs_cli
def test_kicad_drc_uses_the_saved_minimum(proj):
    def narrow():
        report = ac.execute_tool(proj, "run.kicad_drc", {"file": PCB})
        return [v for v in json.dumps(report).split('"') if "track_width" in v]
    assert not narrow()
    save(proj, {"rules": {"min_track_width": 2.0}})         # every track of the sample is thinner
    assert narrow()


@needs_cli
@pytest.mark.parametrize("count", [4, 6, 8])
def test_kicad_loads_the_multilayer_board(proj, count):
    save(proj, {"layers": count, "mask": {"pad_to_mask_clearance": 0.05}})
    report = ac.execute_tool(proj, "run.kicad_drc", {"file": PCB})
    assert report.get("ok") is not False or "violations" in json.dumps(report), report
    assert "Failed to load" not in json.dumps(report)


# ---- fast net classes (netloom.fast_net_classes in the project file) ------------- #

CLOCK = {"name": "Clock", "clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3}


def fast_list(proj):
    return pro(proj).get("netloom", {}).get("fast_net_classes")


def flags(proj):
    return {c["name"]: c["fast"] for c in bs.read(os.path.join(proj, PCB))["classes"]}


def rows_now(proj):
    rows = [dict(c) for c in bs.read(os.path.join(proj, PCB))["classes"]]
    for r in rows:
        r.pop("fast")
    return rows


def put_pro(proj, mutate):
    data = pro(proj)
    mutate(data)
    with open(os.path.join(proj, PRO), "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


@pytest.mark.parametrize("netloom", [None, {}, {"fast_net_classes": "Default"},
                                     {"fast_net_classes": ["Default", 3]}, "x"])
def test_fast_reads_false_without_a_usable_list(proj, netloom):
    if netloom is not None:
        put_pro(proj, lambda d: d.update(netloom=netloom))
    assert flags(proj) and not any(flags(proj).values())


def test_fast_netclass_is_written_sorted_and_no_other_key_moves(proj):
    orig = pro(proj)
    save(proj, {"netclass": dict(CLOCK, fast=True)})
    new = pro(proj)
    assert new["netloom"]["fast_net_classes"] == ["Clock"]
    assert flags(proj)["Clock"] is True and flags(proj)["Default"] is False
    new.pop("netloom")
    new["net_settings"] = orig["net_settings"]
    assert new == orig
    save(proj, {"netclass": dict(CLOCK, name="Alpha", fast=True)})
    assert fast_list(proj) == ["Alpha", "Clock"]


def test_fast_false_removes_and_missing_fast_keeps_on_netclass(proj):
    save(proj, {"netclass": dict(CLOCK, fast=True)})
    save(proj, {"netclass": {"name": "Clock", "track_width": 0.3}})
    assert flags(proj)["Clock"] is True
    res = save(proj, {"netclass": {"name": "Clock", "fast": True}})
    assert "fast nets" not in res["result"]["changed"]
    res = save(proj, {"netclass": {"name": "Clock", "fast": False}})
    assert "fast nets" in res["result"]["changed"] and fast_list(proj) == []
    assert flags(proj)["Clock"] is False


def test_classes_row_without_fast_means_false_and_rename_or_delete_prunes(proj):
    save(proj, {"classes": [dict(r, fast=True) for r in rows_now(proj)] + [dict(CLOCK, fast=True)]})
    assert fast_list(proj) == ["Clock", "Default"]
    rows = [dict(r, name="Clk") if r["name"] == "Clock" else r for r in rows_now(proj)]
    save(proj, {"classes": [dict(r, fast=True) if r["name"] == "Default" else r for r in rows]})
    assert fast_list(proj) == ["Default"]
    save(proj, {"classes": [r for r in rows_now(proj) if r["name"] == "Default"]})
    assert fast_list(proj) == []


def test_stale_names_are_dropped_when_classes_are_saved(proj):
    put_pro(proj, lambda d: d.update(netloom={"fast_net_classes": ["Gone", "Default", "Default"]}))
    save(proj, {"classes": [dict(r, fast=True) for r in rows_now(proj)]})
    assert fast_list(proj) == ["Default"]


@pytest.mark.parametrize("patch", [{"rules": {"min_track_width": 0.15}}, {"preset": "jlcpcb-2l"},
                                   {"mask": {"pad_to_mask_clearance": 0.05}}, {"layers": 4}])
@pytest.mark.parametrize("have", [False, True])
def test_other_patches_leave_the_fast_list_alone(proj, patch, have):
    if have:
        put_pro(proj, lambda d: d.update(netloom={"fast_net_classes": ["B", "A"]}))
    before = pro(proj).get("netloom")
    save(proj, patch)
    assert pro(proj).get("netloom") == before


@pytest.mark.parametrize("bad", ["yes", 1, None, 0, []])
@pytest.mark.parametrize("shape", ["netclass", "classes"])
def test_non_boolean_fast_is_refused_and_writes_nothing(proj, bad, shape):
    row = dict(CLOCK, fast=bad)
    err = refused(proj, {shape: row if shape == "netclass" else [row] + rows_now(proj)})
    assert err.code == 400 and "fast" in err.reason


def test_fast_change_makes_the_backup(proj):
    res = save(proj, {"netclass": dict(CLOCK, fast=True)})
    assert "fast nets" in res["result"]["changed"] and res["result"]["pro"]
    assert os.path.isfile(os.path.join(proj, ".netloom", "rc_led.kicad_pro.bak"))

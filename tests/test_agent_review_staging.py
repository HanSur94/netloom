"""Review mode stages design.place-symbol / new-files / update-pcb as pending ghosts."""
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402
import project_new  # noqa: E402
import view_api_v1  # noqa: E402

SCH, PCB = "rc_led.kicad_sch", "rc_led.kicad_pcb"
PLACE = {"lib_id": "Device:R", "at": [100, 100]}


@pytest.fixture
def proj():
    folder = os.path.join(tempfile.mkdtemp(), "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    yield folder
    shutil.rmtree(os.path.dirname(folder))


@pytest.fixture
def empty():
    folder = os.path.join(tempfile.mkdtemp(), "proj")
    os.makedirs(folder)
    yield folder
    shutil.rmtree(os.path.dirname(folder))


def raw(proj, name):
    with open(os.path.join(proj, name), "rb") as fh:
        return fh.read()


def run(proj, name, args, mode="review"):
    return ac.execute_tool(proj, name, args, apply_mode=mode)


def pending_ids(proj):
    return {g["id"] for g in ev.read_ghosts(proj)}


def design_files(proj):
    return sorted(n for n in os.listdir(proj) if n.endswith((".kicad_sch", ".kicad_pcb")))


def actor(proj, rel):
    key = view_api_v1._stat_key(os.path.join(proj, rel))
    return view_api_v1.change_actor(proj, rel, key)["actor"]


def stage_place(proj, args=PLACE):
    before = raw(proj, SCH)
    res = run(proj, "design.place-symbol", args)
    assert res["applied"] is False and res["pending"] in pending_ids(proj)
    assert raw(proj, SCH) == before
    return res


def test_place_symbol_is_staged_with_a_ghost(proj):
    assert stage_place(proj)["ghost"]["added"]


def test_new_files_stages_and_creates_nothing(empty):
    res = run(empty, "design.new-files", {})
    assert res["applied"] is False and res["pending"] in pending_ids(empty)
    assert design_files(empty) == []


def test_update_pcb_is_staged(proj):
    before = raw(proj, PCB)
    res = run(proj, "design.update-pcb", {})
    assert res["applied"] is False and res["pending"] in pending_ids(proj)
    assert raw(proj, PCB) == before


def test_update_pcb_preview_is_not_staged(proj):
    res = run(proj, "design.update-pcb", {"preview": True})
    assert res["ok"] and not ev.read_ghosts(proj)


def test_apply_place_symbol_writes_as_agent(proj):
    res = stage_place(proj)
    rep, err = ev.ghost_resolve(proj, res["pending"], "apply")
    assert err is None and rep["status"] == "applied"
    assert b"Device:R" in raw(proj, SCH) and not ev.read_ghosts(proj)
    assert actor(proj, SCH) == "agent"


def test_apply_new_files_creates_them(empty):
    res = run(empty, "design.new-files", {})
    rep, err = ev.ghost_resolve(empty, res["pending"], "apply")
    assert err is None and rep["status"] == "applied"
    made = design_files(empty)
    assert len(made) == 2
    assert actor(empty, made[0]) == "agent"


def test_apply_update_pcb_as_agent(proj):
    res = run(proj, "design.update-pcb", {})
    rep, err = ev.ghost_resolve(proj, res["pending"], "apply")
    assert err is None and rep["status"] == "applied"
    assert actor(proj, PCB) == "agent"


def test_apply_all(proj):
    run(proj, "design.place-symbol", PLACE)
    run(proj, "design.place-symbol", {"lib_id": "Device:C", "at": [120, 100]})
    run(proj, "design.update-pcb", {})
    rep, err = ev.ghost_batch(proj, "apply")
    assert err is None and len(rep["applied"]) == 3 and not rep["failed"]
    assert not ev.read_ghosts(proj)
    assert b"Device:C" in raw(proj, SCH) and b"Device:R" in raw(proj, SCH)


def test_stale_when_file_changed(proj):
    res = stage_place(proj)
    with open(os.path.join(proj, SCH), "ab") as fh:
        fh.write(b"\n")
    before = raw(proj, SCH)
    rep, err = ev.ghost_resolve(proj, res["pending"], "apply")
    assert rep["status"] == "stale" and raw(proj, SCH) == before


def test_a_turn_of_placed_parts_and_edits_applies_in_one_go(proj):
    # as an agent stages it: every edit is built on the file before any of them
    order = [stage_place(proj, dict(PLACE, reference="R7"))["pending"],
             run(proj, "model.sch.add-wire", {"points": [[90, 100], [96.19, 100]]})["pending"],
             stage_place(proj, dict(PLACE, at=[120, 100], reference="R8"))["pending"],
             run(proj, "model.sch.add-label", {"text": "NEW", "at": [90, 100]})["pending"],
             stage_place(proj, dict(PLACE, at=[140, 100], reference="R9"))["pending"]]
    rep, err = ev.ghost_batch(proj, "apply")
    assert err is None and rep["applied"] == order and rep["failed"] is None and rep["left"] == []
    assert all(('"%s"' % ref).encode() in raw(proj, SCH) for ref in ("R7", "R8", "R9"))


def test_a_part_placed_twice_is_refused_and_stays_staged(proj):
    first = stage_place(proj, dict(PLACE, reference="R7"))["pending"]
    twice = stage_place(proj, dict(PLACE, reference="R7"))["pending"]
    assert ev.ghost_resolve(proj, first, "apply")[0]["status"] == "applied"
    rep, err = ev.ghost_resolve(proj, twice, "apply")
    assert err is None and rep["status"] == "error" and "already placed" in rep["reason"]
    assert [(g["id"], g["error_reason"]) for g in ev.read_ghosts(proj)] == [(twice, rep["reason"])]


def test_new_files_stale_when_a_file_appears(empty):
    res = run(empty, "design.new-files", {})
    project_new.create(empty, kinds=["sch"])
    before = design_files(empty)
    rep, err = ev.ghost_resolve(empty, res["pending"], "apply")
    assert rep["status"] == "stale" and design_files(empty) == before


def test_dismiss_leaves_disk(proj):
    res = stage_place(proj)
    before = raw(proj, SCH)
    rep, err = ev.ghost_resolve(proj, res["pending"], "dismiss")
    assert rep["status"] == "dismissed" and raw(proj, SCH) == before
    assert not ev.read_ghosts(proj)


@pytest.mark.parametrize("mode", ["small", "all"])
def test_other_modes_write_immediately(proj, mode):
    res = run(proj, "design.place-symbol", PLACE, mode)
    assert res["ok"] and "pending" not in res and b"Device:R" in raw(proj, SCH)
    res = run(proj, "design.update-pcb", {}, mode)
    assert res["applied"] is True and not ev.read_ghosts(proj)


def test_drc_sandbox_skips_staged_writes(proj):
    stage_place(proj)
    sand, copied, included, skipped, noop = ac._sandbox_with_ghosts(proj, SCH)
    ac._drop_sandbox(sand)
    assert len(skipped) == 1 and not included


# ---- the writing board tools ------------------------------------------------

OUTLINE = {"shape": "rect", "width": 30, "height": 20}
HOLES = {"size": "M3"}


@pytest.fixture
def bare(empty):
    project_new.create(empty, kinds=["pcb"])
    return empty


@pytest.fixture
def outlined(bare):
    run(bare, "design.board-outline", OUTLINE, "all")
    return bare


@pytest.fixture
def parts(empty):
    """A schematic and a board holding its parts inside a too small outline."""
    for ext in (".kicad_sch", ".kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led" + ext), empty)
    project_new.create(empty, kinds=["pcb"])
    run(empty, "design.update-pcb", {}, "all")
    run(empty, "design.board-outline", OUTLINE, "all")
    return empty


# fixture, tool, arguments: each of these changes the board when applied
BOARD_CASES = [("bare", "design.board-outline", OUTLINE),
               ("outlined", "design.mounting-holes", HOLES),
               ("parts", "design.autoplace", {}),
               ("proj", "design.ground-plane", {})]


def pcb_of(proj):
    return [n for n in design_files(proj) if n.endswith(".kicad_pcb")][0]


def project_bytes(proj):
    out = {}
    for base, dirs, names in os.walk(proj):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in names:
            if not n.startswith("."):       # the lock and the queue are not design files
                with open(os.path.join(base, n), "rb") as fh:
                    out[os.path.relpath(os.path.join(base, n), proj)] = fh.read()
    return out


def stage_board(proj, name, args):
    before = project_bytes(proj)
    res = run(proj, name, args)
    assert res["ok"] and res["applied"] is False and res["pending"] in pending_ids(proj), res
    assert project_bytes(proj) == before
    return res


@pytest.mark.parametrize("fixture,name,args", BOARD_CASES)
def test_board_writer_staged_and_applied(request, fixture, name, args):
    proj = request.getfixturevalue(fixture)
    pcb = pcb_of(proj)
    res = stage_board(proj, name, args)
    before = raw(proj, pcb)
    rep, err = ev.ghost_resolve(proj, res["pending"], "apply")
    assert err is None and rep["status"] == "applied" and not ev.read_ghosts(proj)
    assert raw(proj, pcb) != before and actor(proj, pcb) == "agent"


@pytest.mark.parametrize("fixture,name,args", BOARD_CASES)
def test_board_writer_dismiss_and_stale(request, fixture, name, args):
    proj = request.getfixturevalue(fixture)
    pcb = pcb_of(proj)
    res = stage_board(proj, name, args)
    before = raw(proj, pcb)
    rep, err = ev.ghost_resolve(proj, res["pending"], "dismiss")
    assert rep["status"] == "dismissed" and raw(proj, pcb) == before
    assert not ev.read_ghosts(proj)
    res = stage_board(proj, name, args)
    with open(os.path.join(proj, pcb), "ab") as fh:
        fh.write(b"\n")
    before = raw(proj, pcb)
    rep, err = ev.ghost_resolve(proj, res["pending"], "apply")
    assert rep["status"] == "stale" and raw(proj, pcb) == before


def test_autoroute_is_staged(proj):
    stage_board(proj, "design.autoroute", {})


def test_board_writers_apply_all(parts):
    run(parts, "design.autoplace", {})
    run(parts, "design.ground-plane", {})
    rep, err = ev.ghost_batch(parts, "apply")
    assert err is None and len(rep["applied"]) == 2 and not rep["failed"]
    assert actor(parts, pcb_of(parts)) == "agent"


def test_board_setup_read_is_not_staged(proj):
    res = run(proj, "design.board-setup", {})
    assert res["ok"] and not ev.read_ghosts(proj)


@pytest.mark.parametrize("mode", ["small", "all"])
def test_board_writers_immediate_in_other_modes(proj, mode):
    res = run(proj, "design.ground-plane", {}, mode)
    assert res["applied"] is True and "pending" not in res and not ev.read_ghosts(proj)


def test_a_refused_board_write_is_not_staged(proj):
    res = run(proj, "design.board-outline", OUTLINE)       # rc_led has an outline
    assert res["ok"] is False and not ev.read_ghosts(proj)


# ---- a further design in the same project --------------------------------- #

def test_a_named_design_is_added_beside_the_existing_one(proj):
    before = {n: raw(proj, n) for n in (SCH, PCB)}
    res = run(proj, "design.new-files", {"name": "BH1750_Module"})
    assert res["applied"] is False and res["pending"] in pending_ids(proj)
    assert design_files(proj) == [PCB, SCH]
    rep, err = ev.ghost_resolve(proj, res["pending"], "apply")
    assert err is None and rep["status"] == "applied"
    assert design_files(proj) == ["BH1750_Module.kicad_pcb", "BH1750_Module.kicad_sch", PCB, SCH]
    pros = sorted(n for n in os.listdir(proj) if n.endswith(".kicad_pro"))
    assert pros == ["rc_led.kicad_pro"]      # the original project file stays the only one
    assert {n: raw(proj, n) for n in (SCH, PCB)} == before
    assert actor(proj, "BH1750_Module.kicad_sch") == "agent"


def test_a_named_design_applies_at_once_and_says_to_pass_the_file(proj):
    res = run(proj, "design.new-files", {"name": "sensor", "kinds": ["sch"]}, mode="all")
    assert res["ok"] and "sensor.kicad_sch" in res["created"]
    assert "pass file (sensor.kicad_sch)" in res["note"]
    listed = run(proj, "model.list-items", {"kind": "sch", "file": "sensor.kicad_sch"})
    assert listed["ok"] and listed["file"] == "sensor.kicad_sch" and listed["items"]["symbols"] == []
    unnamed = run(proj, "model.list-items", {"kind": "sch"})
    assert not unnamed["ok"] and "several sch files" in unnamed["error"] and SCH in unnamed["error"]
    again = run(proj, "design.new-files", {"name": "sensor", "kinds": ["sch"]}, mode="all")
    assert again["ok"] and again["created"] == []


@pytest.mark.parametrize("name", ["../x", "a b", "x/y", 5, ".hidden", "x.kicad_pcb"])
def test_a_design_name_cannot_leave_the_folder(proj, name):
    res = run(proj, "design.new-files", {"name": name})
    assert not res["ok"] and "name" in res["error"]
    assert design_files(proj) == [PCB, SCH]


def test_the_agent_is_told_a_project_can_hold_several_designs(proj):
    fn = next(t["function"] for t in ac.tool_schemas() if t["function"]["name"] == "design.new-files")
    assert "name" in fn["parameters"]["properties"] and "any number of designs" in fn["description"]


def test_the_first_design_stays_the_main_one_whatever_the_new_name(proj):
    """A further design, even one that sorts first, must not take over the
    project's name, its net classes or the stem of later unnamed files."""
    import board_rules
    import common
    import kicad_topology
    assert common.project_label(proj) == "rc_led"
    with open(os.path.join(proj, "rc_led.kicad_pro"), "rb") as fh:
        main_pro = fh.read()
    classes = board_rules.RuleSet(proj).classes
    res = run(proj, "design.new-files", {"name": "AAA_first"}, mode="all")
    assert res["ok"] and sorted(res["created"]) == ["AAA_first.kicad_pcb", "AAA_first.kicad_sch"]
    assert sorted(n for n in os.listdir(proj) if n.endswith(".kicad_pro")) == ["rc_led.kicad_pro"]
    assert common.project_label(proj) == "rc_led"
    assert project_new.default_name(proj) == "rc_led"
    assert kicad_topology.find_schematic(proj) == SCH
    assert board_rules.RuleSet(proj).classes == classes
    assert raw(proj, "rc_led.kicad_pro") == main_pro
    again = run(proj, "design.new-files", {"name": "rc_led"}, mode="all")
    assert again["ok"] and again["created"] == [] and "several designs" not in again["note"]

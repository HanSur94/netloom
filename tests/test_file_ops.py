"""Rename and delete schematics, boards, simulations and assemblies."""
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import file_history  # noqa: E402
import file_ops  # noqa: E402
import netloom as ev  # noqa: E402


@pytest.fixture
def proj(tmp_path):
    folder = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder,
                    ignore=shutil.ignore_patterns(".netloom"))
    os.makedirs(os.path.join(folder, "sim"))
    with open(os.path.join(folder, "sim", "filter.cir"), "w") as fh:
        fh.write("* deck\n.end\n")
    with open(os.path.join(folder, "stack.assembly.json"), "w") as fh:
        json.dump({"schema": 1, "name": "stack", "cables": [],
                   "boards": [{"id": "rc_led", "name": "rc_led", "pcb": "rc_led.kicad_pcb"}]}, fh)
    return folder


def names(proj, sub=""):
    return sorted(n for n in os.listdir(os.path.join(proj, sub)) if not n.startswith("."))


def fails(status, fn, *args):
    with pytest.raises(file_ops.OpError) as exc:
        fn(*args)
    assert exc.value.status == status, str(exc.value)
    return str(exc.value)


def test_renaming_a_board_renames_the_whole_design_and_what_points_at_it(proj):
    assert file_history.record_version(proj, "rc_led.kicad_pcb", "user")[0]
    out = file_ops.rename(proj, {"file": "rc_led.kicad_pcb", "name": "blinker"})
    assert out["file"] == "blinker.kicad_pcb"
    assert set(out["moved"]) >= {"rc_led.kicad_pcb", "rc_led.kicad_sch", "rc_led.kicad_pro"}
    have = names(proj)
    assert "blinker.kicad_sch" in have and "blinker.kicad_pcb" in have and "blinker.kicad_pro" in have
    assert not any(n.startswith("rc_led.kicad_") for n in have)
    with open(os.path.join(proj, "stack.assembly.json")) as fh:
        assert json.load(fh)["boards"][0]["pcb"] == "blinker.kicad_pcb"
    assert "stack.assembly.json" in out["updated"]
    assert file_history.list_versions(proj, "blinker.kicad_pcb")
    assert not file_history.list_versions(proj, "rc_led.kicad_pcb")


def test_renaming_a_schematic_gives_the_same_result_as_renaming_its_board(proj):
    out = file_ops.rename(proj, {"file": "rc_led.kicad_sch", "name": "blinker"})
    assert out["file"] == "blinker.kicad_sch" and out["moved"]["rc_led.kicad_pcb"] == "blinker.kicad_pcb"


def test_a_simulation_and_an_assembly_are_renamed_on_their_own(proj):
    assert file_ops.rename(proj, {"file": "sim/filter.cir", "name": "lowpass"})["file"] == "sim/lowpass.cir"
    assert names(proj, "sim") == ["lowpass.cir"]
    out = file_ops.rename(proj, {"file": "stack.assembly.json", "name": "tower"})
    assert out["file"] == "tower.assembly.json" and out["moved"] == {"stack.assembly.json": "tower.assembly.json"}
    assert "rc_led.kicad_pcb" in names(proj)


def test_a_parent_schematic_follows_a_renamed_sheet(proj):
    sub = os.path.join(proj, "sheets")
    os.makedirs(sub)
    shutil.copy(os.path.join(proj, "rc_led.kicad_sch"), os.path.join(proj, "power.kicad_sch"))
    with open(os.path.join(proj, "rc_led.kicad_sch"), "a") as fh:
        fh.write('\n(property "Sheetfile" "power.kicad_sch")\n')
    out = file_ops.rename(proj, {"file": "power.kicad_sch", "name": "supply"})
    assert "rc_led.kicad_sch" in out["updated"]
    with open(os.path.join(proj, "rc_led.kicad_sch")) as fh:
        assert '(property "Sheetfile" "supply.kicad_sch")' in fh.read()


@pytest.mark.parametrize("name", ["", "a/b", "../x", "a b", ".hidden", "x.kicad_pcb", 7, None])
def test_a_bad_name_changes_nothing(proj, name):
    before = names(proj)
    fails(400, file_ops.rename, proj, {"file": "rc_led.kicad_pcb", "name": name})
    assert names(proj) == before


def test_a_taken_name_and_the_same_name_are_refused(proj):
    shutil.copy(os.path.join(proj, "rc_led.kicad_sch"), os.path.join(proj, "other.kicad_sch"))
    assert "other.kicad_sch already exists" in fails(409, file_ops.rename, proj,
                                                      {"file": "rc_led.kicad_pcb", "name": "other"})
    fails(400, file_ops.rename, proj, {"file": "rc_led.kicad_pcb", "name": "rc_led"})
    assert "rc_led.kicad_pcb" in names(proj) and "rc_led.kicad_sch" in names(proj)


@pytest.mark.parametrize("file", ["../x.kicad_pcb", "/etc/passwd", "missing.kicad_pcb", "rc_led.kicad_pro",
                                  "sym-lib-table", ".netloom/x.kicad_sch", ""])
def test_only_known_design_files_of_the_project_are_touched(proj, file):
    before = names(proj)
    for fn in (file_ops.delete, lambda r, b: file_ops.rename(r, dict(b, name="x"))):
        with pytest.raises(file_ops.OpError):
            fn(proj, {"file": file})
    assert names(proj) == before


def test_delete_moves_one_file_into_the_trash(proj):
    out = file_ops.delete(proj, {"file": "rc_led.kicad_pcb"})
    assert out["kind"] == "board" and out["trash"].startswith(".netloom/trash/")
    assert os.path.isfile(os.path.join(proj, out["trash"]))
    assert "rc_led.kicad_pcb" not in names(proj) and "rc_led.kicad_sch" in names(proj)
    for file in ("sim/filter.cir", "stack.assembly.json", "rc_led.kicad_sch"):
        kept = file_ops.delete(proj, {"file": file})["trash"]
        assert os.path.isfile(os.path.join(proj, kept))
    assert names(proj, "sim") == []


def test_nothing_is_renamed_or_deleted_under_the_agents_hands(proj, monkeypatch):
    monkeypatch.setattr(ev, "read_ghosts", lambda p: [{"file": "rc_led.kicad_sch"}])
    assert "edits waiting on rc_led.kicad_sch" in fails(409, file_ops.rename, proj,
                                                         {"file": "rc_led.kicad_pcb", "name": "x"})
    fails(409, file_ops.delete, proj, {"file": "rc_led.kicad_sch"})
    file_ops.delete(proj, {"file": "sim/filter.cir"})          # another file is free
    monkeypatch.setattr(ev, "read_ghosts", lambda p: [])
    monkeypatch.setattr(ev, "agent_project_busy", lambda p: True)
    fails(409, file_ops.delete, proj, {"file": "rc_led.kicad_pcb"})
    assert "rc_led.kicad_pcb" in names(proj)


def test_the_custom_rules_file_follows_a_design_rename(proj):
    with open(os.path.join(proj, "rc_led.kicad_dru"), "w") as fh:
        fh.write("(version 1)\n")
    out = file_ops.rename(proj, {"file": "rc_led.kicad_sch", "name": "blinker"})
    assert out["moved"].get("rc_led.kicad_dru") == "blinker.kicad_dru"
    assert "blinker.kicad_dru" in names(proj) and "rc_led.kicad_dru" not in names(proj)


def test_a_rename_that_only_changes_the_case_is_allowed(proj):
    out = file_ops.rename(proj, {"file": "sim/filter.cir", "name": "Filter"})
    assert out["file"] == "sim/Filter.cir"
    assert names(proj, "sim") == ["Filter.cir"]
    out = file_ops.rename(proj, {"file": "rc_led.kicad_pcb", "name": "RC_LED"})
    assert "RC_LED.kicad_sch" in names(proj) and "rc_led.kicad_sch" not in names(proj)


def test_a_name_ending_in_a_dot_is_refused(proj):
    fails(400, file_ops.rename, proj, {"file": "sim/filter.cir", "name": "f."})


def test_a_parent_in_a_subfolder_follows_its_renamed_sheet(proj):
    sub = os.path.join(proj, "sub")
    os.makedirs(sub)
    shutil.copy(os.path.join(proj, "rc_led.kicad_sch"), os.path.join(sub, "power.kicad_sch"))
    with open(os.path.join(sub, "main.kicad_sch"), "w") as fh:
        fh.write('(kicad_sch (sheet (property "Sheetfile" "power.kicad_sch")'
                 ' (property "Sheetname" "power.kicad_sch")))\n')
    with open(os.path.join(proj, "top.kicad_sch"), "w") as fh:
        fh.write('(kicad_sch (sheet (property "Sheetfile" "sub/power.kicad_sch")))\n')
    out = file_ops.rename(proj, {"file": "sub/power.kicad_sch", "name": "supply"})
    assert set(out["updated"]) == {"sub/main.kicad_sch", "top.kicad_sch"}
    text = open(os.path.join(sub, "main.kicad_sch")).read()
    assert '"Sheetfile" "supply.kicad_sch"' in text and '"Sheetname" "power.kicad_sch"' in text
    assert '"Sheetfile" "sub/supply.kicad_sch"' in open(os.path.join(proj, "top.kicad_sch")).read()


def test_a_deleted_file_takes_its_versions_to_the_trash(proj):
    assert file_history.record_version(proj, "sim/filter.cir", "user")[0]
    hist = os.path.join(proj, file_history.HISTORY_DIR, "sim", "filter.cir")
    assert os.path.isdir(hist)
    out = file_ops.delete(proj, {"file": "sim/filter.cir"})
    assert not os.path.exists(hist)
    assert os.path.isdir(os.path.join(proj, out["trash"] + ".history"))


def test_rename_and_delete_drop_the_cached_project_scan(proj, monkeypatch):
    import view_projects
    calls = []
    monkeypatch.setattr(view_projects, "invalidate", lambda: calls.append(1))
    file_ops.rename(proj, {"file": "rc_led.kicad_sch", "name": "blinker"})
    file_ops.delete(proj, {"file": "sim/filter.cir"})
    assert len(calls) == 2

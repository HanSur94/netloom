"""Project pane: discovery under NETLOOM_ROOTS and switching the viewer."""

import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import view_projects  # noqa: E402


@pytest.fixture
def roots(monkeypatch, tmp_path_factory):
    base = os.path.realpath(str(tmp_path_factory.mktemp("projects-")))
    for rel in ("a/board_one", "deep/x/board_two", "deep/x/y/too_deep", "node_modules/pkg", ".hidden/p"):
        os.makedirs(os.path.join(base, rel))
    for rel in ("a/board_one/one.kicad_sch", "a/board_one/one.kicad_pcb", "deep/x/board_two/two.kicad_pro",
                "deep/x/y/too_deep/t.kicad_sch", "node_modules/pkg/p.kicad_sch", ".hidden/p/p.kicad_sch"):
        open(os.path.join(base, rel), "w").close()
    os.makedirs(os.path.join(base, "a/board_one/sub/nested"))          # inside a project: not separate
    open(os.path.join(base, "a/board_one/sub/nested/n.kicad_sch"), "w").close()
    monkeypatch.setenv("NETLOOM_ROOTS", base)
    view_projects.invalidate()
    return base


def test_discovers_projects_within_depth_and_skips_noise(roots):
    names = {p["name"]: p for p in view_projects.scan()}
    # the name is the .kicad_pro stem (chosen at creation), else the folder name
    assert set(names) == {"board_one", "two"}
    assert names["board_one"]["sch"] == 1 and names["board_one"]["pcb"] == 1
    assert names["two"]["sch"] == 0                              # a .kicad_pro alone counts


def test_current_project_outside_the_roots_is_still_listed(roots, tmp_path_factory):
    elsewhere = str(tmp_path_factory.mktemp("elsewhere-"))
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_sch"), elsewhere)
    out = view_projects.listing(elsewhere)
    assert out["current"] == os.path.realpath(elsewhere)
    assert out["projects"][0]["path"] == os.path.realpath(elsewhere)


def test_open_switches_the_viewer_only_to_discovered_projects(roots):
    viewer = type("V", (), {"project_dir": "/nowhere", "_done": {"x": 1}})()
    target = os.path.join(roots, "a", "board_one")
    out = view_projects.open_project(viewer, {"path": target})
    assert out["name"] == "board_one" and viewer.project_dir == target and viewer._done == {}
    for bad in ("/etc", os.path.join(roots, "node_modules", "pkg"), "", None, os.path.join(roots, "a")):
        with pytest.raises(view_projects.ProjectError):
            view_projects.open_project(viewer, {"path": bad})
    assert viewer.project_dir == target


def test_open_refuses_a_project_that_cannot_be_a_root(roots):
    colon = os.path.join(roots, "a:b")
    os.makedirs(colon)
    open(os.path.join(colon, "c.kicad_sch"), "w").close()
    view_projects.invalidate()
    viewer = type("V", (), {"project_dir": "/nowhere", "_done": {}})()
    with pytest.raises(view_projects.ProjectError) as err:
        view_projects.open_project(viewer, {"path": colon})
    assert err.value.code == 400 and "separator" in str(err.value)
    assert viewer.project_dir == "/nowhere"


# ---- delete ---------------------------------------------------------------- #

def _viewer(path):
    return type("V", (), {"project_dir": path, "_done": {"x": 1}})()


def test_delete_moves_the_folder_into_the_trash_and_keeps_its_files(roots):
    target = os.path.join(roots, "a", "board_one")
    viewer = _viewer(os.path.join(roots, "deep", "x", "board_two"))
    out = view_projects.delete_project(viewer, {"path": target, "name": "board_one"})
    assert out["ok"] and out["opened"] is None and not os.path.exists(target)
    assert os.path.dirname(out["trash"]) == os.path.join(roots, ".netloom-trash")
    assert os.path.isfile(os.path.join(out["trash"], "one.kicad_sch"))
    assert {p["name"] for p in view_projects.scan()} == {"two"}      # the trash is not listed
    assert viewer.project_dir.endswith("board_two")


def test_delete_needs_the_exact_name_and_a_known_project(roots):
    target = os.path.join(roots, "a", "board_one")
    for body in ({"path": target}, {"path": target, "name": "board"}, {"path": target, "name": ""}):
        with pytest.raises(view_projects.ProjectError) as exc:
            view_projects.delete_project(_viewer("/nowhere"), body)
        assert exc.value.code == 400 and os.path.isdir(target)
    for path in (roots, os.path.join(roots, "a"), os.path.join(roots, "node_modules", "pkg"), "/etc", ""):
        with pytest.raises(view_projects.ProjectError):
            view_projects.delete_project(_viewer("/nowhere"), {"path": path, "name": os.path.basename(path)})
    assert os.path.isdir(os.path.join(roots, "node_modules", "pkg"))


def test_deleting_the_open_project_opens_another_one(roots):
    target = os.path.join(roots, "a", "board_one")
    viewer = _viewer(target)
    out = view_projects.delete_project(viewer, {"path": target, "name": "board_one"})
    assert out["opened"] == viewer.project_dir == os.path.join(roots, "deep", "x", "board_two")
    assert viewer._done == {} and not os.path.exists(target)


def test_the_only_project_is_not_deleted_while_it_is_open(roots):
    shutil.rmtree(os.path.join(roots, "deep"))
    target = os.path.join(roots, "a", "board_one")
    with pytest.raises(view_projects.ProjectError) as exc:
        view_projects.delete_project(_viewer(target), {"path": target, "name": "board_one"})
    assert exc.value.code == 409 and os.path.isdir(target)


def test_a_project_with_a_running_agent_turn_is_not_deleted(roots, monkeypatch):
    target = os.path.join(roots, "a", "board_one")
    monkeypatch.setattr(view_projects, "busy_reason", lambda p: "an agent turn is running" if p == target else None)
    with pytest.raises(view_projects.ProjectError) as exc:
        view_projects.delete_project(_viewer("/nowhere"), {"path": target, "name": "board_one"})
    assert exc.value.code == 409 and os.path.isdir(target)


def test_deleting_twice_keeps_both_copies_in_the_trash(roots):
    target = os.path.join(roots, "a", "board_one")
    first = view_projects.delete_project(_viewer("/nowhere"), {"path": target, "name": "board_one"})
    os.makedirs(target)
    open(os.path.join(target, "one.kicad_sch"), "w").close()
    second = view_projects.delete_project(_viewer("/nowhere"), {"path": target, "name": "board_one"})
    assert first["trash"] != second["trash"] and os.path.isdir(first["trash"]) and os.path.isdir(second["trash"])

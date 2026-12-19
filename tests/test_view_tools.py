"""view.current: the agent sees the view the user sent with the message of this turn.
Rendering is stubbed (the plan of the render call is captured), so no kicad-cli."""
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402
import netloom  # noqa: E402
import view_3d  # noqa: E402
import view_common  # noqa: E402
import view_current  # noqa: E402
import view_pcb  # noqa: E402
import view_schematic  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "view")
PNG = b"\x89PNG fake"

SCH = {"file": "blinker555_gaps.kicad_sch", "kind": "schematic",
       "area": [80, 60, 120, 100], "zoom": 2, "selection": ["U1", "R1"]}
PCB = {"file": "two_resistors.kicad_pcb", "kind": "pcb",
       "area": [0, 0, 20, 20], "zoom": 3, "selection": ["R1"]}


@pytest.fixture
def proj(tmp_path):
    for name in ("blinker555_gaps.kicad_sch", "two_resistors.kicad_pcb"):
        shutil.copy(os.path.join(FIX, name), tmp_path / name)
    return str(tmp_path)


@pytest.fixture
def plans(monkeypatch):
    """captures what the renderers were asked to draw"""
    seen = {}
    monkeypatch.setattr(view_schematic, "render",
                        lambda path, doc_plan, marking: seen.update(sch=doc_plan) or PNG)
    monkeypatch.setattr(view_pcb, "render",
                        lambda doc, doc_plan: seen.update(pcb=doc_plan) or PNG)
    monkeypatch.setattr(view_3d, "render",
                        lambda path, doc_plan: seen.update(d3=doc_plan) or PNG)
    return seen


def say(proj, view, msg_id="m1", thread="main"):
    netloom.chat_append(proj, "look here", msg_id, channel=thread, role="user",
                        extra={"view": view} if view is not None else None)


def run(proj, msg_id="m1", thread="main"):
    with edit_session.turn_context(thread, msg_id):
        return ac.execute_tool(proj, "view.current", {})


def test_schematic_image_caption_area_zoom_and_highlight(proj, plans):
    say(proj, SCH)
    out = run(proj)
    assert out["ok"] is True and view_common.image_of(out)[0] == PNG
    p = plans["sch"]
    assert p["region"].box == (80.0, 60.0, 120.0, 100.0)
    assert p["args"]["zoom"] == 2
    assert [k for k, _ in p["highlight"]] == ["box", "box"]
    cap = out["caption"]
    assert "blinker555_gaps.kicad_sch" in cap and "80,60–120,100 mm" in cap
    assert "zoom 2" in cap and "U1, R1" in cap and "highlighted" in cap


def test_pcb_image_caption_area_zoom_and_highlight(proj, plans):
    say(proj, PCB)
    out = run(proj)
    assert out["ok"] is True and view_common.image_of(out)[0] == PNG
    p = plans["pcb"]
    assert p["region"].box == (0.0, 0.0, 20.0, 20.0)
    assert p["args"]["zoom"] == 3 and p["highlight"]["pads"] == {"R1.1", "R1.2"}
    assert "two_resistors.kicad_pcb" in out["caption"] and "R1" in out["caption"]


def test_nothing_selected_is_said(proj, plans):
    say(proj, dict(PCB, selection=[]))
    out = run(proj)
    assert "nothing is selected" in out["caption"] and not plans["pcb"]["highlight"]["pads"]


def test_3d_closes_up_on_one_part_and_says_no_highlight(proj, plans):
    say(proj, dict(PCB, kind="3d"))
    out = run(proj)
    assert out["ok"] is True and "highlighting is not available in 3D" in out["caption"]
    assert "close-up of R1" in plans["d3"]["target"]
    say(proj, dict(PCB, kind="3d", selection=["R1", "R2"]), msg_id="m2")
    run(proj, "m2")
    assert plans["d3"]["target"] == "preset top"


def test_no_view_state_is_a_text_error_without_image(proj, plans):
    say(proj, None)
    for out in (run(proj), run(proj, "unknown"), ac.execute_tool(proj, "view.current", {})):
        assert out["ok"] is False and "view.schematic" in out["error"]
        assert "view.pcb" in out["error"] and view_common.image_of(out) is None
    assert plans == {}


def test_a_later_turn_does_not_see_an_earlier_view(proj, plans):
    say(proj, PCB, "m1")
    say(proj, None, "m2")
    assert run(proj, "m1")["ok"] is True
    assert run(proj, "m2")["ok"] is False


@pytest.mark.parametrize("bad", [
    "x", dict(PCB, kind="foo"), dict(PCB, file="/etc/x.kicad_pcb"),
    dict(PCB, file="../x.kicad_pcb"), dict(PCB, file="a.kicad_sch"),
    dict(PCB, area=[0, 0, 20]), dict(PCB, area=[5, 5, 1, 1]),
    dict(PCB, area=["a", 0, 1, 1]), dict(PCB, zoom=0), dict(PCB, zoom="2"),
    dict(PCB, zoom=True), dict(PCB, selection="R1"), dict(PCB, selection=[1]),
])
def test_malformed_views_are_dropped(bad):
    assert view_current.clean_view(bad) is None


def test_a_good_view_is_cleaned():
    assert view_current.clean_view(SCH) == {
        "file": SCH["file"], "kind": "schematic", "area": [80.0, 60.0, 120.0, 100.0],
        "zoom": 2.0, "selection": ["U1", "R1"]}
    assert view_current.clean_view(dict(PCB, selection=[]))["selection"] == []

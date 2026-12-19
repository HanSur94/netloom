"""design.clear-routing: the agent removes old tracks, vias and zones without item ids."""
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))

import agent_core as ac  # noqa: E402


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = tmp_path / "rc_led"
    path.mkdir()
    sample = os.path.join(HERE, "..", "samples", "rc_led")
    for name in os.listdir(sample):
        if os.path.isfile(os.path.join(sample, name)):
            shutil.copy(os.path.join(sample, name), path)
    return str(path)


def call(path, tool, mode=True, **args):
    return ac.execute_tool(path, tool, args, auto_apply_small=mode)


def counts(path):
    return call(path, "model.list-items", kind="pcb")["counts"]


def test_clear_routing_removes_tracks_vias_and_zones_and_keeps_the_parts(proj):
    before = counts(proj)
    assert before["segments"] == 8 and before["pads"] == 8
    import view_commands
    view_commands.apply("pcb", os.path.join(proj, "rc_led.kicad_pcb"), proj, [
        {"op": "add-zone", "net": "GND", "layers": ["F.Cu"], "name": "GND",
         "points": [[100, 95], [125, 95], [125, 110], [100, 110]]}])
    assert counts(proj)["zones"] == 1
    out = ac.execute_tool(proj, "design.clear-routing", {}, apply_mode="all")
    assert out["ok"] and out["applied"] is True and out["removed"]["segments"] == 8
    after = counts(proj)
    assert after["segments"] == 0 and after["vias"] == 0 and after["zones"] == 0
    assert after["pads"] == before["pads"] and after["footprints"] == before["footprints"]
    again = ac.execute_tool(proj, "design.clear-routing", {}, apply_mode="all")
    assert again["ok"] and again["applied"] is False and "nothing to remove" in again["note"]


def test_clear_routing_can_keep_zones_and_take_single_nets(proj):
    out = ac.execute_tool(proj, "design.clear-routing", {"nets": ["+3V3"], "keep_zones": True},
                          apply_mode="all")
    assert out["ok"] and 0 < out["removed"]["segments"] < 8 and "zones" not in out["removed"]
    left = call(proj, "model.list-items", kind="pcb")["items"]["segments"]
    assert left and all(s["net"] != "+3V3" for s in left)
    bad = ac.execute_tool(proj, "design.clear-routing", {"nets": []}, apply_mode="all")
    assert not bad["ok"] and "nets must be a list" in bad["error"]


def test_clear_routing_is_staged_for_review_and_changes_nothing_until_applied(proj):
    out = ac.execute_tool(proj, "design.clear-routing", {}, apply_mode="review")
    assert out.get("ok") and counts(proj)["segments"] == 8      # staged, the board is as it was


def test_the_tool_is_offered_to_the_agent_with_its_description():
    tool = next(t["function"] for t in ac.tool_schemas() if t["function"]["name"] == "design.clear-routing")
    assert "no item ids needed" in tool["description"]
    assert set(tool["parameters"]["properties"]) == {"keep_zones", "nets", "file"}


def _add_segments(proj, n, locked=0):
    """n more segments on +3V3, the first `locked` of them locked, written into the file."""
    import uuid
    path = os.path.join(proj, "rc_led.kicad_pcb")
    text = open(path, encoding="utf-8").read().rstrip()
    assert text.endswith(")")
    seg = ('\t(segment\n\t\t(start %s 90)\n\t\t(end %s 91)\n\t\t(width 0.2)\n%s\t\t(layer "B.Cu")\n'
           '\t\t(net 1)\n\t\t(uuid "%s")\n\t)\n')
    new = "".join(seg % (100 + i * 0.01, 100 + i * 0.01, "\t\t(locked yes)\n" if i < locked else "",
                         uuid.uuid4()) for i in range(n))
    open(path, "w", encoding="utf-8").write(text[:-1] + new + ")\n")


def test_clear_routing_takes_a_board_with_far_more_than_512_routed_items(proj):
    _add_segments(proj, 1500)
    assert counts(proj)["segments"] == 1508
    out = ac.execute_tool(proj, "design.clear-routing", {}, apply_mode="all")
    assert out["ok"] and out["removed"]["segments"] == 1508, out
    assert counts(proj)["segments"] == 0


def test_clear_routing_keeps_locked_items_and_keepout_areas_and_says_so(proj):
    import view_commands
    _add_segments(proj, 3, locked=2)
    view_commands.apply("pcb", os.path.join(proj, "rc_led.kicad_pcb"), proj, [
        {"op": "add-zone", "net": "GND", "layers": ["F.Cu"], "name": "GND",
         "points": [[100, 95], [125, 95], [125, 110], [100, 110]]}])
    path = os.path.join(proj, "rc_led.kicad_pcb")
    text = open(path, encoding="utf-8").read()
    zone = text.index("(zone")
    open(path, "w", encoding="utf-8").write(                # a second zone that is a keep-out area
        text[:zone] + '(zone\n\t\t(net 0)\n\t\t(net_name "")\n\t\t(layer "F.Cu")\n\t\t(uuid "11111111-2222-3333-4444-555555555555")\n'
        '\t\t(hatch edge 0.5)\n\t\t(keepout (tracks not_allowed) (vias not_allowed) (pads allowed) (copperpour not_allowed) (footprints allowed))\n'
        '\t\t(polygon (pts (xy 101 96) (xy 103 96) (xy 103 98) (xy 101 98)))\n\t)\n\t' + text[zone:])
    assert counts(proj)["zones"] == 2
    out = ac.execute_tool(proj, "design.clear-routing", {}, apply_mode="all")
    assert out["ok"] and out["locked_kept"] == 2 and "2 locked item(s) were kept" in out["note"], out
    after = counts(proj)
    assert after["segments"] == 2 and after["zones"] == 1
    again = ac.execute_tool(proj, "design.clear-routing", {}, apply_mode="all")
    assert again["applied"] is False and "locked" in again["note"] and "no routed copper" not in again["note"]


def test_a_plain_delete_command_keeps_its_cap(proj):
    import view_commands
    with pytest.raises(view_commands.CommandError):
        view_commands.apply("pcb", os.path.join(proj, "rc_led.kicad_pcb"), proj,
                            [{"op": "delete", "uuids": ["x" * 8] * 513}])

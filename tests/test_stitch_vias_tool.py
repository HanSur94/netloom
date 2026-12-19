"""design.stitch-vias as an agent tool: schema, registries and dispatch to the
board handler. The KiCad-free path checks the missing-KiCad message."""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import common  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "stitch")
NAME = "design.stitch-vias"


def _schema():
    return next(t["function"] for t in agent_core.tool_schemas()
                if t["function"]["name"] == NAME)


def test_schema_has_the_parameters_and_the_promises():
    sch = _schema()
    props = sch["parameters"]["properties"]
    assert {"net", "mode", "pitch", "inset"} <= set(props)
    assert props["mode"]["enum"] == ["grid", "edge"]
    desc = sch["description"]
    assert "DRC" in desc and "undo" in desc and "design.refill-zones" in desc


def test_registered_next_to_the_ground_plane():
    assert NAME in agent_core.EXTRA_TOOLS
    assert agent_core._BOARD_TOOLS[NAME] == "stitch_vias"
    assert NAME in agent_core._BOARD_WRITERS
    assert NAME in agent_core._LABELS
    assert agent_core._PLACES[NAME] == agent_core._PLACES["design.ground-plane"]


def test_dispatch_reaches_the_handler_without_kicad(tmp_path, monkeypatch):
    proj = str(tmp_path / "proj")
    shutil.copytree(FIX, proj)

    def no_kicad():
        raise SystemExit("no kicad")
    monkeypatch.setattr(common, "kicad_cli", no_kicad)
    out = agent_core.execute_tool(proj, NAME, {"net": "GND"}, apply_mode="all")
    assert not out.get("ok")
    assert "needs KiCad 10" in out["error"]

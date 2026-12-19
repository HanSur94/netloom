"""The agent's board tools: every edit the board editor has, on any copper layer.

model.pcb.add-track and add-via take a layer, width and net; add-zone, set-zone-outline,
add-text, add-graphic, set-footprint-props, set-footprint-model and set-aux-origin run
the editor's own commands; design.refill-zones, run.fab-package and run.export-3d are
the Fab pane's and the 3D export's jobs for the agent.
"""

import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_core  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model  # noqa: E402
import view_outline  # noqa: E402
from netloomcore.board import document as board_document  # noqa: E402
from test_agent_new_project import needs_cli  # noqa: E402

PCB = "rc_led.kicad_pcb"
J1_GND = [105, 108.54]          # J1 pad 2: a through-hole pad on GND
BOX = [[101, 101], [129, 101], [129, 117], [101, 117]]   # inside the outline


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = str(tmp_path / "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), path,
                    ignore=shutil.ignore_patterns(".netloom", "*.kicad_prl"))
    return path


def six(proj):
    view_outline.setup_post({"file": PCB, "patch": {"layers": 6}}, proj)


def edit(proj, op, **args):
    """validate + apply one model edit as the agent's apply step does."""
    request = ev.model_edit_request({"kind": "pcb", "file": PCB, "op": op, "args": args})
    return ev.model_edit_apply(proj, request, actor="agent")


def tool(proj, name, **args):
    """the agent's own call path, applying everything (full autonomy)."""
    return agent_core.execute_tool(proj, name, dict(args, file=PCB), apply_mode="all")


def items(proj):
    return pcb_model.PcbModel.load(os.path.join(proj, PCB)).items()


def doc(proj):
    return board_document.load_document(os.path.join(proj, PCB))[0]


# ---- the schema ------------------------------------------------------------- #

def test_the_agent_gets_every_board_op_with_optional_args_left_out_of_required():
    fns = {t["function"]["name"]: t["function"] for t in agent_core.tool_schemas()}
    for op in ("add-zone", "set-zone-outline", "add-text", "add-graphic",
               "set-footprint-props", "set-footprint-model", "set-aux-origin"):
        assert "model.pcb." + op in fns, op
    track = fns["model.pcb.add-track"]["parameters"]
    assert track["required"] == ["points"] and {"layer", "width"} <= set(track["properties"])
    via = fns["model.pcb.add-via"]["parameters"]
    assert via["required"] == ["at"] and {"net", "size", "drill"} <= set(via["properties"])
    for name in ("design.refill-zones", "run.fab-package", "run.export-3d"):
        assert name in fns, name


def test_an_old_call_without_the_new_args_still_validates():
    req = ev.model_edit_request({"kind": "pcb", "file": PCB, "op": "add-track",
                                 "args": {"points": [[0, 0], [1, 1]]}})
    assert req["args"] == {"points": [[0.0, 0.0], [1.0, 1.0]], "layer": None, "width": None}
    with pytest.raises(ValueError, match="not an argument of add-track: net"):
        ev.model_edit_request({"kind": "pcb", "file": PCB, "op": "add-track",
                               "args": {"points": [[0, 0], [1, 1]], "net": "GND"}})


@pytest.mark.parametrize("op,args,why", [
    ("add-track", {"points": [[0, 0], [1, 1]], "layer": "F.SilkS"}, "copper layer"),
    ("add-text", {"text": "x", "at": [0, 0], "layer": "Nope"}, "board layer"),
    ("add-zone", {"points": BOX, "keepout": {}}, "must map"),
    ("add-zone", {"points": BOX, "keepout": {"tracks": False}}, "forbid at least one"),
    ("set-footprint-model", {"id": "R1", "offset": [1, 2]}, r"\[x, y, z\]"),
])
def test_bad_new_args_are_refused_at_the_trust_boundary(op, args, why):
    with pytest.raises(ValueError, match=why):
        ev.model_edit_request({"kind": "pcb", "file": PCB, "op": op, "args": args})


def test_the_ghost_policy_gates_zones_the_origin_and_edge_cuts():
    def gated(op, **args):
        return ev.classify_request({"op": op, "args": args})[0]
    assert gated("add-zone", points=BOX, net="GND")
    assert gated("set-zone-outline", id="x", points=BOX)
    assert gated("set-aux-origin", at=[100, 118])
    assert gated("add-graphic", shape="circle", points=[[110, 110], [111, 110]],
                 layer="Edge.Cuts")
    assert not gated("add-graphic", shape="line", points=[[1, 1], [2, 2]], layer="F.SilkS")
    assert not gated("add-text", text="v1", at=[1, 1], layer=None)
    assert not gated("set-footprint-props", id="R1", locked=True)


# ---- tracks and vias on every layer ------------------------------------------- #

def test_a_track_on_an_inner_layer_takes_the_net_of_the_pad_and_its_width(proj):
    six(proj)
    edit(proj, "add-track", points=[J1_GND, [112, 108.54]], layer="In2.Cu", width=0.4)
    seg = [s for s in items(proj)["segments"] if s["layer"] == "In2.Cu"]
    assert len(seg) == 1 and seg[0]["net"] == "GND" and seg[0]["width"] == 0.4


def test_a_track_on_a_layer_the_board_lacks_is_refused(proj):
    with pytest.raises(ValueError, match="no copper layer In3.Cu"):
        edit(proj, "add-track", points=[J1_GND, [112, 108.54]], layer="In3.Cu")


def test_a_via_on_a_net_gets_the_nets_rule(proj):
    edit(proj, "add-via", at=[120, 115], net="GND")
    via = [v for v in items(proj)["vias"] if v["at"] == [120.0, 115.0]][0]
    assert via["net"] == "GND" and via["drill"] < via["size"]
    with pytest.raises(ValueError, match="no net NOPE"):
        edit(proj, "add-via", at=[121, 115], net="NOPE")
    with pytest.raises(ValueError, match="drill must be smaller"):
        edit(proj, "add-via", at=[121, 115], size=0.5, drill=0.6)


# ---- zones ---------------------------------------------------------------------- #

def test_a_pour_and_a_keepout_on_inner_layers(proj):
    six(proj)
    edit(proj, "add-zone", points=BOX, net="GND", layers=["In4.Cu", "In1.Cu"], name="PLANE")
    edit(proj, "add-zone", points=[[120, 102], [128, 102], [128, 108], [120, 108]],
         layers=["F.Cu", "B.Cu"], keepout={"tracks": True, "vias": True})
    zones = doc(proj)["zones"]
    plane = next(z for z in zones if z["name"] == "PLANE")
    assert plane["layers"] == ["In1.Cu", "In4.Cu"] and plane["net"] == "GND"
    assert any(z.get("keepout") for z in zones), zones


@pytest.mark.parametrize("args,why", [
    ({"points": BOX}, "needs net"),
    ({"points": BOX, "net": "GND", "keepout": {"vias": True}}, "not both"),
    ({"points": BOX, "net": "GND", "layers": ["In1.Cu"]}, "no copper layer In1.Cu"),
])
def test_a_zone_needs_a_net_or_a_keepout_on_the_boards_copper(proj, args, why):
    with pytest.raises(ValueError, match=why):
        edit(proj, "add-zone", **args)


def test_a_zone_outline_is_replaced(proj):
    edit(proj, "add-zone", points=BOX, net="GND")
    uid = items(proj)["zones"][0]["uuid"]
    edit(proj, "set-zone-outline", id=uid,
         points=[[102, 102], [110, 102], [110, 110], [102, 110]])
    zone = doc(proj)["zones"][0]
    xs = [p[0] for p in zone["outline"]]
    assert min(xs) == 102 and max(xs) == 110, zone["outline"]
    with pytest.raises(ValueError, match="not a zone"):
        edit(proj, "set-zone-outline", id="R1", points=BOX)


# ---- texts, drawings, footprints, origin ------------------------------------------ #

def test_text_and_drawings_go_on_the_boards_layers(proj):
    edit(proj, "add-text", text="RC LED v1", at=[115, 116], size=1.0)
    edit(proj, "add-graphic", shape="circle", points=[[125, 110], [126, 110]],
         layer="Edge.Cuts")
    edit(proj, "add-graphic", shape="line", points=[[102, 116], [108, 116]], width=0.15)
    with open(os.path.join(proj, PCB), encoding="utf-8") as fh:
        text = fh.read()
    assert '"RC LED v1"' in text and "gr_circle" in text
    with pytest.raises(ValueError, match="no layer User.9"):
        edit(proj, "add-text", text="x", at=[110, 110], layer="User.9")
    with pytest.raises(ValueError, match="a circle takes 2 points"):
        edit(proj, "add-graphic", shape="circle", points=[[1, 1], [2, 2], [3, 3]])


def test_a_locked_footprint_is_refused_by_placement(proj):
    edit(proj, "set-footprint-props", id="R1", locked=True, value="330")
    fp = next(f for f in pcb_model.PcbModel.load(os.path.join(proj, PCB)).footprints()
              if f["reference"] == "R1")
    assert fp["locked"]
    with pytest.raises(ValueError, match="locked footprint"):
        edit(proj, "place-footprints",
             moves=[{"id": fp["uuid"], "at": [110, 110], "rot": 0, "layer": "F.Cu"}])
    with pytest.raises(ValueError, match="give at least one"):
        edit(proj, "set-footprint-props", id="R1")
    with pytest.raises(ValueError, match="no footprint R9"):
        edit(proj, "set-footprint-props", id="R9", locked=False)


def test_model_offset_and_aux_origin(proj):
    edit(proj, "set-footprint-model", id="D1", offset=[0, 0, 0.2], rotate=[0, 0, 90])
    edit(proj, "set-aux-origin", at=[100, 118])
    with open(os.path.join(proj, PCB), encoding="utf-8") as fh:
        text = fh.read()
    assert "(aux_axis_origin 100 118)" in text
    edit(proj, "set-aux-origin")
    with open(os.path.join(proj, PCB), encoding="utf-8") as fh:
        assert "aux_axis_origin" not in fh.read()


# ---- the agent's own path ----------------------------------------------------------- #

def test_review_mode_stages_a_zone_and_apply_writes_it(proj):
    out = agent_core.execute_tool(proj, "model.pcb.add-zone",
                                  {"file": PCB, "points": BOX, "net": "GND"},
                                  apply_mode="review")
    assert out["ok"] and out["pending"], out
    assert not items(proj)["zones"]
    report, err = ev.ghost_resolve(proj, out["pending"], "apply")
    assert err is None and report["status"] == "applied", report
    assert items(proj)["zones"]


def test_refill_without_a_zone_says_so(proj):
    out = tool(proj, "design.refill-zones")
    assert out["ok"] and out["filled"] is False and "no copper zone" in out["note"], out


@needs_cli
def test_every_new_op_leaves_a_board_kicad_loads_and_refills(proj):
    six(proj)
    tool(proj, "model.pcb.add-track", points=[J1_GND, [112, 108.54]], layer="In3.Cu")
    tool(proj, "model.pcb.add-via", at=[112, 108.54], net="GND")
    tool(proj, "model.pcb.add-zone", points=BOX, net="GND", layers=["In1.Cu"])
    tool(proj, "model.pcb.add-zone", points=[[120, 102], [128, 102], [128, 106], [120, 106]],
         keepout={"tracks": True, "copperpour": True})
    tool(proj, "model.pcb.add-text", text="v1", at=[115, 116])
    tool(proj, "model.pcb.add-graphic", shape="rect", points=[[102, 112], [104, 114]],
         layer="F.SilkS")
    tool(proj, "model.pcb.set-footprint-props", id="J1", locked=True)
    tool(proj, "model.pcb.set-aux-origin", at=[100, 118])
    out = tool(proj, "design.refill-zones")
    assert out["ok"] and out["filled"], out
    plane = next(z for z in doc(proj)["zones"] if z.get("net") == "GND")
    assert {f.get("layer") for f in plane["fills"]} == {"In1.Cu"}
    cli = shutil.which("kicad-cli")
    proc = subprocess.run([cli, "pcb", "export", "svg", "--layers", "In3.Cu,F.SilkS",
                           "--mode-single", "-o", os.path.join(proj, "x.svg"),
                           os.path.join(proj, PCB)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


@needs_cli
def test_the_board_exports_as_vrml(proj):
    out = tool(proj, "run.export-3d", format="vrml")
    assert out["ok"] and out["path"] == "fab/rc_led.wrl", out
    assert os.path.getsize(os.path.join(proj, out["path"])) > 1000


@needs_cli
def test_the_fab_package_runs_the_audit_and_lands_in_fab(proj, monkeypatch):
    import view_fab
    monkeypatch.setattr(view_fab, "enrich", lambda code: {"basic": True})
    out = tool(proj, "run.fab-package", confirm=True)
    assert out["ok"], out
    if out["state"] == "needs_confirmation":       # confirm is passed: never here
        pytest.fail(out)
    assert out["zip"] == "fab/rc_led-jlcpcb.zip"
    assert os.path.exists(os.path.join(proj, out["zip"]))
    assert {"bom.csv", "cpl.csv"} <= set(out["files"]), out["files"]
    assert "basic_count" in out["totals"]

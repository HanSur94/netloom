"""design.autoplace puts a connector on an edge with its whole footprint inside the outline."""

import json
import os
import shutil
import subprocess
import sys
import uuid

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import agent_board  # noqa: E402
import agent_core as ac  # noqa: E402
import pcb_model  # noqa: E402

BOARD = "t.kicad_pcb"
LIB_HEADER = "PinHeader_1x02_P2.54mm_Vertical"
OUTLINE = (100, 100, 120, 115)          # 20 x 15 mm


def _line(x0, y0, x1, y1, layer, width):
    return ('(fp_line (start %s %s) (end %s %s) (stroke (width %s) (type solid)) '
            '(layer "%s") (uuid "%s"))\n' % (x0, y0, x1, y1, width, layer, uuid.uuid4()))


def header(ref, x, y, lib=LIB_HEADER, rot=0):
    """The KiCad 1x02 pin header: silkscreen and courtyard reach beyond its pads."""
    gfx = "".join(_line(*seg, "F.SilkS", 0.12) for seg in (
        (-1.38, -1.38, 0, -1.38), (-1.38, 0, -1.38, -1.38), (-1.38, 1.27, -1.38, 3.92),
        (-1.38, 1.27, 1.38, 1.27), (-1.38, 3.92, 1.38, 3.92), (1.38, 1.27, 1.38, 3.92)))
    gfx += ('(fp_rect (start -1.77 -1.77) (end 1.77 4.32) (stroke (width 0.05) (type solid)) '
            '(fill no) (layer "F.CrtYd") (uuid "%s"))\n' % uuid.uuid4())
    gfx += _line(-1.27, -1.27, 1.27, -1.27, "F.Fab", 0.1)
    pads = ('(pad "1" thru_hole rect (at 0 0) (size 1.7 1.7) (drill 1) (layers "*.Cu" "*.Mask") '
            '(net 1 "A") (uuid "%s"))\n'
            '(pad "2" thru_hole circle (at 0 2.54) (size 1.7 1.7) (drill 1) '
            '(layers "*.Cu" "*.Mask") (net 2 "GND") (uuid "%s"))\n' % (uuid.uuid4(), uuid.uuid4()))
    return ('(footprint "%s" (layer "F.Cu") (uuid "%s") (at %s %s%s)\n'
            '(property "Reference" "%s" (at 0 -2.38 0) (layer "F.SilkS") (uuid "%s") '
            '(effects (font (size 1 1) (thickness 0.15))))\n'
            '(property "Value" "v" (at 0 4.92 0) (layer "F.Fab") (hide yes) (uuid "%s"))\n%s%s)\n'
            % (lib, uuid.uuid4(), x, y, " %s" % rot if rot else "", ref, uuid.uuid4(),
               uuid.uuid4(), gfx, pads))


def resistor(ref, x, y):
    return ('(footprint "R_0805" (layer "F.Cu") (uuid "%s") (at %s %s)\n'
            '(property "Reference" "%s" (at 0 -2 0) (layer "F.SilkS") (hide yes) (uuid "%s"))\n'
            '(property "Value" "v" (at 0 2 0) (layer "F.Fab") (hide yes) (uuid "%s"))\n'
            '(pad "1" smd rect (at -1 0) (size 1 1.2) (layers "F.Cu") (net 1 "A") (uuid "%s"))\n'
            '(pad "2" smd rect (at 1 0) (size 1 1.2) (layers "F.Cu") (net 2 "GND") (uuid "%s")))\n'
            % (uuid.uuid4(), x, y, ref, uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()))


def write(root, parts, outline=OUTLINE, rule=None):
    text = ('(kicad_pcb (version 20240108) (generator "pcbnew")\n(general (thickness 1.6))\n'
            '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
            '(net 0 "")\n(net 1 "A")\n(net 2 "GND")\n'
            '(gr_rect (start %s %s) (end %s %s) (stroke (width 0.1) (type default)) '
            '(fill no) (layer "Edge.Cuts") (uuid "%s"))\n' % (*outline, uuid.uuid4()))
    with open(os.path.join(root, BOARD), "w") as fh:
        fh.write(text + "".join(parts) + ")\n")
    if rule is not None:
        pro = {"board": {"design_settings": {"rules": {"min_copper_edge_clearance": rule}}}}
        with open(os.path.join(root, "t.kicad_pro"), "w") as fh:
            json.dump(pro, fh)


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = str(tmp_path)
    yield path


def autoplace(root, **args):
    return ac.execute_tool(root, "design.autoplace", dict(args, file=BOARD),
                           apply_mode="all")


def extent_of(root, ref):
    """Pads + courtyard + silkscreen of one footprint, read back from the file."""
    model = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    return agent_board._part_boxes(model, model.items())[ref]["extent"]


def margins(ext, outline=OUTLINE):
    return {"left": ext[0] - outline[0], "top": ext[1] - outline[1],
            "right": outline[2] - ext[2], "bottom": outline[3] - ext[3]}


def parts(connector_at=(126, 107.5), **kw):
    return [header("J1", *connector_at, **kw), resistor("R1", 110, 107)]


def test_the_whole_footprint_stays_inside_with_the_default_clearance(root):
    write(root, parts())
    out = autoplace(root)
    assert out["ok"] and out["connectors"] == [{"ref": "J1", "edge": "right"}], out
    m = margins(extent_of(root, "J1"))
    assert min(m.values()) >= 1.0 - 1e-6, m
    assert abs(m["right"] - 1.0) < 0.5 + 1e-6            # on the chosen edge, within the scan step


def test_a_project_rule_larger_than_the_default_is_kept(root):
    write(root, parts(), rule=2.0)
    assert autoplace(root)["ok"]
    m = margins(extent_of(root, "J1"))
    assert min(m.values()) >= 2.0 - 1e-6, m
    assert abs(m["right"] - 2.0) < 0.5 + 1e-6


@pytest.mark.parametrize("edge,at", [("left", (95, 107.5)), ("top", (110, 95)),
                                     ("bottom", (110, 120))])
def test_every_edge_keeps_the_clearance(root, edge, at):
    write(root, parts(connector_at=at))
    out = autoplace(root)
    assert out["connectors"] == [{"ref": "J1", "edge": edge}], out
    m = margins(extent_of(root, "J1"))
    assert min(m.values()) >= 1.0 - 1e-6, m
    assert abs(m[edge] - 1.0) < 0.5 + 1e-6


@pytest.mark.parametrize("lib", ["Connector_USB:USB_C_Receptacle_GCT",
                                 "Connector_PCBEdge:BUS_PCIexpress_x1"])
def test_a_usb_or_card_edge_footprint_may_still_sit_flush_with_the_edge(root, lib):
    # the documented overhang/flush exemption (EDGE_FLUSH_FAMILIES), by KiCad's library names
    write(root, parts(lib=lib))
    out = autoplace(root)
    assert out["connectors"] == [{"ref": "J1", "edge": "right"}], out
    assert margins(extent_of(root, "J1"))["right"] < 1.0 - 1e-6   # reaches into the clearance


def test_an_outline_too_small_packs_the_connector_and_says_so(root):
    small = (100, 100, 107, 107)         # takes the pads (margin 0.5), not extent plus clearance
    write(root, [header("J1", 110, 95)], outline=small)
    out = autoplace(root, margin=0.5)
    assert out["ok"], out
    assert [p["ref"] for p in out["placed"]] == ["J1"], out
    assert out["connectors_not_on_edge"] == ["J1"]
    assert "J1" in out["note"] and "edge" in out["note"]
    assert not out.get("connectors")


@pytest.mark.skipif(not shutil.which("kicad-cli"), reason="kicad-cli not installed")
@pytest.mark.parametrize("at", [(126, 107.5), (95, 90)])
def test_kicad_drc_reports_nothing_at_the_edge(root, at):
    write(root, parts(connector_at=at))
    assert autoplace(root)["connectors"]
    report = os.path.join(root, "drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "--output", report, os.path.join(root, BOARD)],
                   check=True, capture_output=True, timeout=120)
    with open(report) as fh:
        data = json.load(fh)
    found = [v["type"] for v in data.get("violations", [])]
    assert not [t for t in found if "edge" in t or "courtyard" in t or "silk" in t], found


def test_a_visible_reference_text_counts_but_a_hidden_one_does_not(root):
    write(root, [header("J1", 110, 100)])
    model = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    box = model.footprint_extents()["J1"]["box"]
    assert box[1] <= 100 - 2.38 - 0.5 + 1e-6, box          # the text reaches above the courtyard
    write(root, [header("J1", 110, 100).replace(
        '(layer "F.SilkS") (uuid', '(layer "F.SilkS") (hide yes) (uuid', 1)])
    model = pcb_model.PcbModel.load(os.path.join(root, BOARD))
    assert model.footprint_extents()["J1"]["box"][1] > 100 - 2.38 - 0.5

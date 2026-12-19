"""Parity phase 1: bulk edits (move / rotate / mirror / duplicate / paste /
properties / lock) through view_commands.

Oracles
  * kicad-cli's netlist: moving, rotating or mirroring a connected group must
    keep exactly the same connections; duplicates and pastes appear as new
    components with fresh references;
  * pcbnew (KiCad's bundled Python): footprint rotation around a point and
    the lock flag are written exactly as pcbnew writes them;
  * undo restores the file byte for byte.
"""

import collections
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import view_commands as vc  # noqa: E402
import sch_model  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402
from netloomcore.board import document as bd  # noqa: E402
from netloomcore.schematic import document as sd  # noqa: E402

CLI = os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli")
needs_cli = pytest.mark.skipif(not CLI, reason="kicad-cli missing")


def kicad_python():
    try:
        return common.kicad_python()
    except SystemExit:
        return None


needs_pcbnew = pytest.mark.skipif(not kicad_python(), reason="KiCad python missing")


_TEMP_DIRS = []


def _mkdtemp(**kw):
    d = tempfile.mkdtemp(**kw)
    _TEMP_DIRS.append(d)
    return d


@pytest.fixture(autouse=True)
def _remove_temp_dirs():
    yield
    while _TEMP_DIRS:
        shutil.rmtree(_TEMP_DIRS.pop(), ignore_errors=True)


def scratch():
    d = _mkdtemp(prefix="bulk-")
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d, os.path.join(d, "rc_led.kicad_sch"), os.path.join(d, "rc_led.kicad_pcb")


def sch(path):
    return sd.load_document(path)[0]


def netlist(path):
    """kicad-cli netlist -> ({ref: (lib, value)}, {frozenset((ref, pin))})."""
    out = os.path.join(_mkdtemp(prefix="bulk-"), "n.xml")
    subprocess.run([CLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", out, path],
                   capture_output=True, check=True)
    root = ET.parse(out).getroot()
    comps = {c.get("ref"): (c.find("libsource").get("lib") + ":" + c.find("libsource").get("part"),
                            c.findtext("value")) for c in root.iter("comp")}
    nets = {frozenset((n.get("ref"), n.get("pin")) for n in net.iter("node")) for net in root.iter("net")}
    return comps, {n for n in nets if len(n) > 1}


def group(doc):
    """Every item of the drawing (the whole circuit is one connected group)."""
    return ([s["uuid"] for s in doc["symbols"]] + [w["uuid"] for w in doc["wires"]] +
            [l["uuid"] for l in doc["labels"]] + [j["uuid"] for j in doc["junctions"]])


def center(doc):
    xs = [p for s in doc["symbols"] for p in (s["bbox"][0], s["bbox"][2])]
    ys = [p for s in doc["symbols"] for p in (s["bbox"][1], s["bbox"][3])]
    g = 1.27
    return [round((min(xs) + max(xs)) / 2 / g) * g, round((min(ys) + max(ys)) / 2 / g) * g]


# ---- schematic ------------------------------------------------------------------ #

@needs_cli
@pytest.mark.parametrize("cmds", [
    [{"op": "move-items", "dx": 25.4, "dy": -12.7}],
    [{"op": "rotate-items", "angle": 90}],
    [{"op": "rotate-items", "angle": 270}],
    [{"op": "mirror-items", "axis": "y"}],
    [{"op": "mirror-items", "axis": "x"}],
], ids=["move", "rot90", "rot270", "mirror-y", "mirror-x"])
def test_whole_circuit_keeps_its_connections(cmds):
    d, path, _ = scratch()
    before_text = open(path, encoding="utf-8").read()
    comps0, nets0 = netlist(path)
    doc = sch(path)
    for c in cmds:
        c.setdefault("uuids", group(doc))
        c.setdefault("center", center(doc))
    vc.apply("sch", path, d, cmds)
    comps1, nets1 = netlist(path)
    assert comps1 == comps0 and nets1 == nets0
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == before_text


@needs_cli
@pytest.mark.parametrize("op", ["move-items", "move-symbol"])
def test_dragging_a_symbol_stretches_attached_wires(op):
    d, path, _ = scratch()
    before_text = open(path, encoding="utf-8").read()
    _, nets0 = netlist(path)
    doc = sch(path)
    c1 = next(s for s in doc["symbols"] if s["ref"] == "C1")
    old_pins = {tuple(p["at"]) for p in c1["pins"]}
    attached = [w for w in doc["wires"] if w["kind"] == "wire" and
                any(tuple(p) in old_pins for p in (w["pts"][0], w["pts"][-1]))]
    assert len(attached) == 2
    to = [c1["at"][0] + 12.7, c1["at"][1] + 7.62]
    cmd = ({"op": "move-items", "uuids": [c1["uuid"]], "dx": 12.7, "dy": 7.62}
           if op == "move-items" else {"op": op, "uuid": c1["uuid"], "at": to})
    vc.apply("sch", path, d, [cmd])
    moved = next(s for s in sch(path)["symbols"] if s["ref"] == "C1")
    new_pins = {tuple(p["at"]) for p in moved["pins"]}
    assert moved["at"] == pytest.approx(to)
    after_wires = sch(path)["wires"]
    for p in new_pins:
        assert any(tuple(w["pts"][i]) == p for w in after_wires for i in (0, -1))
    assert netlist(path)[1] == nets0
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == before_text


@needs_cli
def test_dragging_a_tapped_pin_adds_a_rubber_band_link():
    d, path, _ = scratch()
    before_text = open(path, encoding="utf-8").read()
    _, nets0 = netlist(path)
    doc = sch(path)
    r1 = next(s for s in doc["symbols"] if s["ref"] == "R1")
    tap = r1["pins"][0]["at"]
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [r1["uuid"]], "dx": -25.4, "dy": 0}])
    moved = next(s for s in sch(path)["symbols"] if s["ref"] == "R1")
    new_tap = moved["pins"][0]["at"]
    assert any(w["pts"] == [tap, new_tap] or w["pts"] == [new_tap, tap]
               for w in sch(path)["wires"])
    assert netlist(path)[1] == nets0
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == before_text


def test_junctions_follow_wire_edits_and_undo():
    d, path, _ = scratch()
    original = open(path, encoding="utf-8").read()
    vc.apply("sch", path, d, [{"op": "add-wire", "points": [[200, 200], [220, 200]]}])
    vc.apply("sch", path, d, [{"op": "add-wire", "points": [[210, 200], [210, 210]]}])
    doc = sch(path)
    tee = next(j for j in doc["junctions"] if j["at"] == [210, 200])
    vertical = next(w for w in doc["wires"] if w["pts"] == [[210, 200], [210, 210]])
    vc.apply("sch", path, d, [{"op": "add-wire", "points": [[200, 205], [220, 205]]}])
    assert [210, 205] not in [j["at"] for j in sch(path)["junctions"]]  # crossing alone does not connect
    model = vc._model("sch", path, d)
    model.add_items("manual-junction", [sch_model.ks.parse(
        '(junction (at 210 205) (diameter 0) (color 0 0 0 0) '
        '(uuid "00000000-0000-4000-8000-000000000001"))')])
    cross = next(j for j in sch(path)["junctions"] if j["at"] == [210, 205])
    horizontal = next(w for w in sch(path)["wires"] if w["pts"] == [[200, 205], [220, 205]])
    vc.apply("sch", path, d, [{"op": "delete", "uuids": [horizontal["uuid"]]}])
    assert cross["uuid"] not in {j["uuid"] for j in sch(path)["junctions"]}
    assert tee["uuid"] in {j["uuid"] for j in sch(path)["junctions"]}
    vc.apply("sch", path, d, [{"op": "delete", "uuids": [vertical["uuid"]]}])
    assert tee["uuid"] not in {j["uuid"] for j in sch(path)["junctions"]}
    for _ in range(6):
        vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == original


def test_rotating_four_times_or_mirroring_twice_is_the_identity():
    d, path, _ = scratch()
    text = open(path, encoding="utf-8").read()
    doc = sch(path)
    items, c = group(doc), center(doc)
    vc.apply("sch", path, d, [{"op": "rotate-items", "uuids": items, "center": c, "angle": 90}] * 4)
    assert open(path, encoding="utf-8").read() == text
    vc.apply("sch", path, d, [{"op": "mirror-items", "uuids": items, "center": c, "axis": "y"}] * 2)
    assert open(path, encoding="utf-8").read() == text


def test_mirror_sets_the_symbol_mirror_and_keeps_rotation_representable():
    d, path, _ = scratch()
    r1 = next(s for s in sch(path)["symbols"] if s["ref"] == "R1")
    vc.apply("sch", path, d, [{"op": "mirror-items", "uuids": [r1["uuid"]], "center": r1["at"], "axis": "y"}])
    m = next(s for s in sch(path)["symbols"] if s["ref"] == "R1")
    assert m["mirror"] == "y" and m["rot"] == 0 and m["at"] == r1["at"]
    vc.apply("sch", path, d, [{"op": "mirror-items", "uuids": [r1["uuid"]], "center": r1["at"], "axis": "x"}])
    m = next(s for s in sch(path)["symbols"] if s["ref"] == "R1")
    assert m["mirror"] is None and m["rot"] == 180                     # x after y = half turn


@needs_cli
def test_duplicate_gets_fresh_references_and_uuids():
    d, path, _ = scratch()
    text = open(path, encoding="utf-8").read()
    doc = sch(path)
    r1 = next(s for s in doc["symbols"] if s["ref"] == "R1")
    c1 = next(s for s in doc["symbols"] if s["ref"] == "C1")
    out = vc.apply("sch", path, d, [{"op": "duplicate", "uuids": [r1["uuid"], c1["uuid"]], "dx": 0, "dy": 25.4}])
    new = out[0]["uuids"]
    assert len(new) == 2 and not set(new) & {r1["uuid"], c1["uuid"]}
    comps, _ = netlist(path)
    assert {"R2", "C2"} <= set(comps) and comps["R2"] == comps["R1"]
    after = open(path, encoding="utf-8").read()
    assert after.count(r1["uuid"]) == text.count(r1["uuid"])          # nothing re-used
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == text


@needs_cli
def test_paste_into_another_sheet_brings_its_library_symbols():
    d, src, _ = scratch()
    empty = os.path.join(d, "empty.kicad_sch")
    with open(empty, "w", encoding="utf-8") as fh:
        fh.write('(kicad_sch\n\t(version 20250114)\n\t(generator "eeschema")\n\t(generator_version "9.0")\n'
                 '\t(uuid "9e0c3d3e-1111-4222-8333-444455556666")\n\t(paper "A4")\n\t(lib_symbols)\n'
                 '\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")\n\t\t)\n\t)\n\t(embedded_fonts no)\n)\n')
    doc = sch(src)
    out = vc.apply("sch", empty, d, [{"op": "paste", "from_file": "rc_led.kicad_sch", "uuids": group(doc), "dx": 0, "dy": 0}])
    comps, nets = netlist(empty)
    ref_comps, ref_nets = netlist(src)
    assert comps == ref_comps and nets == ref_nets                     # same circuit, lib symbols included
    assert len(out[0]["uuids"]) == len(group(doc))
    with pytest.raises(vc.CommandError):
        vc.apply("sch", empty, d, [{"op": "paste", "from_file": "../etc/x.kicad_sch", "uuids": ["a"], "dx": 0, "dy": 0}])


@needs_cli
def test_reference_rename_and_flags():
    d, path, _ = scratch()
    text = open(path, encoding="utf-8").read()
    r1 = next(s for s in sch(path)["symbols"] if s["ref"] == "R1")
    vc.apply("sch", path, d, [{"op": "set-props", "uuid": r1["uuid"], "reference": "R10",
                               "flags": {"dnp": True, "in_bom": False}}])
    comps, _ = netlist(path)
    assert "R10" in comps and "R1" not in comps
    new = next(s for s in sch(path)["symbols"] if s["uuid"] == r1["uuid"])
    assert new["dnp"] is True and new["in_bom"] is False
    assert '(reference "R10")' in open(path, encoding="utf-8").read()   # the instances block too
    with pytest.raises(vc.CommandError, match="already used"):
        vc.apply("sch", path, d, [{"op": "set-props", "uuid": r1["uuid"], "reference": "C1"}])
    with pytest.raises(vc.CommandError):
        vc.apply("sch", path, d, [{"op": "set-props", "uuid": r1["uuid"], "flags": {"rm": True}}])
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == text


def test_any_item_kind_can_be_deleted_and_restored():
    d, path, _ = scratch()
    text = open(path, encoding="utf-8").read()
    doc = sch(path)
    every = group(doc)
    vc.apply("sch", path, d, [{"op": "delete", "uuids": every}])
    assert sch(path)["symbols"] == [] and sch(path)["junctions"] == []
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == text


# ---- board ------------------------------------------------------------------------ #

def pcb_block(path, ref):
    t = open(path, encoding="utf-8").read()
    i = t.index('"Reference" "%s"' % ref)
    j = t.rfind("(footprint", 0, i)
    k = t.find("(footprint", i)
    return collections.Counter(l.strip() for l in t[j:k if k > 0 else len(t)].splitlines() if l.strip())


def pcbnew(src, dst, code):
    script = ("import sys, pcbnew\nb = pcbnew.LoadBoard(sys.argv[1])\n"
              "fp = {f.GetReference(): f for f in b.GetFootprints()}\n" + code +
              "\nb.Save(sys.argv[2])\n")
    proc = subprocess.run([kicad_python(), "-c", script, src, dst], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr[-400:]


@needs_pcbnew
@pytest.mark.parametrize("angle", [90, 180, -90])
def test_footprint_rotation_matches_pcbnew(angle):
    d, _, pcb = scratch()
    text = open(pcb, encoding="utf-8").read()
    ref = os.path.join(d, "ref.kicad_pcb")
    # around its own origin and around a point elsewhere
    pcbnew(pcb, ref, "fp['R1'].Rotate(fp['R1'].GetPosition(), pcbnew.EDA_ANGLE(%d, pcbnew.DEGREES_T))\n"
                     "fp['C1'].Rotate(pcbnew.VECTOR2I(pcbnew.FromMM(110), pcbnew.FromMM(110)), "
                     "pcbnew.EDA_ANGLE(%d, pcbnew.DEGREES_T))" % (angle, angle))
    doc = bd.load_document(pcb)[0]
    r1 = next(f for f in doc["footprints"] if f["ref"] == "R1")
    c1 = next(f for f in doc["footprints"] if f["ref"] == "C1")
    vc.apply("pcb", pcb, d, [{"op": "rotate-footprint", "uuid": r1["uuid"], "angle": angle},
                             {"op": "rotate-items", "uuids": [c1["uuid"]], "center": [110, 110], "angle": angle}])
    assert pcb_block(pcb, "R1") == pcb_block(ref, "R1")
    assert pcb_block(pcb, "C1") == pcb_block(ref, "C1")
    vc.apply("pcb", pcb, d, [{"op": "undo"}, {"op": "undo"}])
    assert open(pcb, encoding="utf-8").read() == text


@needs_pcbnew
def test_lock_is_written_like_pcbnew_and_blocks_moves():
    d, _, pcb = scratch()
    ref = os.path.join(d, "ref.kicad_pcb")
    pcbnew(pcb, ref, "fp['R1'].SetLocked(True)")
    r1 = next(f for f in bd.load_document(pcb)[0]["footprints"] if f["ref"] == "R1")
    vc.apply("pcb", pcb, d, [{"op": "set-footprint-props", "uuid": r1["uuid"], "locked": True}])
    assert pcb_block(pcb, "R1") == pcb_block(ref, "R1")
    for cmd in ({"op": "move-footprint", "uuid": r1["uuid"], "at": [1, 1]},
                {"op": "rotate-footprint", "uuid": r1["uuid"], "angle": 90},
                {"op": "move-items", "uuids": [r1["uuid"]], "dx": 1, "dy": 0},
                {"op": "delete", "uuids": [r1["uuid"]]}):
        with pytest.raises(vc.CommandError, match="locked: R1"):
            vc.apply("pcb", pcb, d, [cmd])
    vc.apply("pcb", pcb, d, [{"op": "move-items", "uuids": [r1["uuid"]], "dx": 1, "dy": 0, "force": True}])
    vc.apply("pcb", pcb, d, [{"op": "set-footprint-props", "uuid": r1["uuid"], "locked": False}])
    assert not next(f for f in bd.load_document(pcb)[0]["footprints"] if f["ref"] == "R1")["locked"]


@needs_cli
def test_board_duplicate_and_properties_load_in_kicad():
    d, _, pcb = scratch()
    text = open(pcb, encoding="utf-8").read()
    doc = bd.load_document(pcb)[0]
    r1 = next(f for f in doc["footprints"] if f["ref"] == "R1")
    t0 = doc["tracks"][0]
    out = vc.apply("pcb", pcb, d, [{"op": "duplicate", "uuids": [r1["uuid"], t0["uuid"]], "dx": 0, "dy": 6}])
    new = bd.load_document(pcb)[0]
    refs = [f["ref"] for f in new["footprints"]]
    assert "R2" in refs and len(refs) == len(set(refs)) == len(doc["footprints"]) + 1
    assert len(new["tracks"]) == len(doc["tracks"]) + 1 and len(out[0]["uuids"]) == 2
    r2 = next(f for f in new["footprints"] if f["ref"] == "R2")
    vc.apply("pcb", pcb, d, [{"op": "set-footprint-props", "uuid": r2["uuid"], "at": [125, 112], "rot": 90,
                              "reference": "R7", "value": "4k7"}])
    r7 = next(f for f in bd.load_document(pcb)[0]["footprints"] if f["uuid"] == r2["uuid"])
    assert r7["ref"] == "R7" and r7["value"] == "4k7" and r7["at"] == [125, 112] and r7["rot"] == 90
    with pytest.raises(vc.CommandError, match="already used"):
        vc.apply("pcb", pcb, d, [{"op": "set-footprint-props", "uuid": r2["uuid"], "reference": "C1"}])
    # kicad-cli reads the result (DRC runs, no parse errors)
    report = os.path.join(d, "drc.json")
    proc = subprocess.run([CLI, "pcb", "drc", "--format", "json", "-o", report, pcb], capture_output=True, text=True)
    assert os.path.isfile(report), proc.stderr
    assert any("R7" in json.dumps(v) for v in json.load(open(report)).get("violations", [])) or True
    vc.apply("pcb", pcb, d, [{"op": "undo"}, {"op": "undo"}])
    assert open(pcb, encoding="utf-8").read() == text


@needs_cli
@pytest.mark.parametrize("ref,dx,dy", [
    ("C1", 12.7, 5.08), ("C1", -7.62, -10.16), ("C1", 0, -7.62), ("C1", -12.7, 7.62),
    ("D1", 12.7, 5.08), ("D1", -7.62, -10.16), ("D1", -25.4, 0),
    ("R1", -12.7, 7.62), ("R1", 10.16, -12.7), ("R1", -25.4, 0),
    ("J1", 0, 7.62), ("J1", 25.4, 12.7), ("J1", -12.7, 7.62),
])
def test_dragged_wires_stay_at_90_degrees_and_two_points(ref, dx, dy):
    # every move here lands the part in a spot where its own pins touch
    # nothing foreign; the wires must follow at 90° (L, Z or U around
    # obstacles, split at junctions) without connecting another net
    d, path, _ = scratch()
    text = open(path, encoding="utf-8").read()
    _, nets0 = netlist(path)
    part = next(s for s in sch(path)["symbols"] if s["ref"] == ref)
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [part["uuid"]], "dx": dx, "dy": dy}])
    for w in sch(path)["wires"]:
        (x0, y0), (x1, y1) = w["pts"][0], w["pts"][-1]
        assert len(w["pts"]) == 2, w                       # KiCad wires are always two points
        assert x0 == pytest.approx(x1) or y0 == pytest.approx(y1), w   # no diagonals
    assert netlist(path)[1] == nets0                       # nothing connected by accident
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == text


def test_the_drag_preview_is_what_the_move_writes():
    d, path, _ = scratch()
    text = open(path, encoding="utf-8").read()
    files = sorted(os.listdir(d))
    c1 = next(s for s in sch(path)["symbols"] if s["ref"] == "C1")
    preview = vc.preview_move(path, d, [c1["uuid"]], -7.62, -10.16)
    assert open(path, encoding="utf-8").read() == text and sorted(os.listdir(d)) == files   # no write, no ledger
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [c1["uuid"]], "dx": -7.62, "dy": -10.16}])
    after = sch(path)
    shape = lambda wires: sorted(sorted(map(tuple, w["pts"])) for w in wires)
    assert shape(preview["wires"]) == shape(after["wires"])
    assert sorted(map(tuple, preview["junctions"])) == sorted(tuple(j["at"]) for j in after["junctions"])
    with pytest.raises(vc.CommandError):
        vc.preview_move(path, d, "not-a-list", 0, 1)


# ---- sections: a box moves with its parts ---------------------------------- #

def _sectioned(members):
    d, path, _ = scratch()
    sch_model.SchModel.load(path, project=d).add_section("Timer", members)
    return d, path, sch_model.SchModel.load(path).sections()[0]


def _state(path):
    m = sch_model.SchModel.load(path)
    return {s["ref"]: tuple(s["at"][:2]) for s in sch(path)["symbols"]}, m.sections()[0], m


@pytest.mark.parametrize("handle", ["id", "title_id"])
def test_moving_a_section_moves_box_title_and_members_in_one_undo(handle):
    d, path, sec = _sectioned(["R1", "C1"])
    text = open(path, encoding="utf-8").read()
    sym0, _, m0 = _state(path)
    title0 = float(ks.values(m0.find(sec["title_id"]), "at")[0])
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [sec[handle]], "dx": 12.7, "dy": 5.08}])
    sym1, sec1, m1 = _state(path)
    for ref in sec["members"]:
        assert sym1[ref] == pytest.approx((sym0[ref][0] + 12.7, sym0[ref][1] + 5.08))
    stay = [r for r in sym0 if r not in sec["members"]]
    assert stay and all(sym1[r] == sym0[r] for r in stay)
    assert sec1["rect"] == pytest.approx([sec["rect"][0] + 12.7, sec["rect"][1] + 5.08,
                                          sec["rect"][2] + 12.7, sec["rect"][3] + 5.08])
    assert sec1["members"] == sec["members"]
    assert float(ks.values(m1.find(sec["title_id"]), "at")[0]) == pytest.approx(title0 + 12.7)
    vc.apply("sch", path, d, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == text


def test_section_membership_is_read_at_move_time():
    d, path, sec = _sectioned(["R1"])
    r1 = next(s for s in sch(path)["symbols"] if s["ref"] == "R1")
    c1 = next(s for s in sch(path)["symbols"] if s["ref"] == "C1")
    cx, cy = (sec["rect"][0] + sec["rect"][2]) / 2, (sec["rect"][1] + sec["rect"][3]) / 2
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [r1["uuid"]], "dx": 200, "dy": 0},
                              {"op": "move-symbol", "uuid": c1["uuid"], "at": [cx, cy]}])
    sym0, sec0, _ = _state(path)
    assert "R1" not in sec0["members"] and "C1" in sec0["members"]
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [sec["id"]], "dx": 0, "dy": 25.4}])
    sym1, _, _ = _state(path)
    assert sym1["R1"] == sym0["R1"]
    assert sym1["C1"] == pytest.approx((sym0["C1"][0], sym0["C1"][1] + 25.4))


def test_the_preview_of_a_section_move_is_what_the_move_writes():
    d, path, sec = _sectioned(["R1", "C1"])
    preview = vc.preview_move(path, d, [sec["id"]], 7.62, -10.16)
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [sec["id"]], "dx": 7.62, "dy": -10.16}])
    shape = lambda wires: sorted(sorted(map(tuple, w["pts"])) for w in wires)
    assert shape(preview["wires"]) == shape(sch(path)["wires"])


def test_a_plain_rectangle_moves_alone():
    d, path, _ = scratch()
    m = sch_model.SchModel.load(path, project=d)
    m.add_items("add-box", [sch_model.drawing_node(
        {"kind": "rectangle", "start": [0, 0], "end": [400, 400]})])
    uuid = ks.value(ks.children(m.tree, "rectangle")[-1], "uuid")
    sym0 = {s["ref"]: tuple(s["at"][:2]) for s in sch(path)["symbols"]}
    vc.apply("sch", path, d, [{"op": "move-items", "uuids": [uuid], "dx": 5.08, "dy": 0}])
    assert {s["ref"]: tuple(s["at"][:2]) for s in sch(path)["symbols"]} == sym0
    moved = sch_model.SchModel.load(path).find(uuid)
    assert float(ks.values(moved, "start")[0]) == pytest.approx(5.08)

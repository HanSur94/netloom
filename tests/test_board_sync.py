"""Parity phase 3: Update PCB from Schematic, footprint libraries, the board
writer.

Oracles
  * kicad-cli's schematic-parity DRC (pcbnew's own board-vs-schematic check):
    after an update it reports nothing — missing, extra and mismatched
    footprints, values, fields, attributes and pad nets all agree;
  * undo restores the board byte for byte;
  * the board writer reproduces KiCad-written boards byte for byte (the
    samples, and KiCad's own demos where KiCad is installed).
"""

import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import board_sync  # noqa: E402
import pcb_model  # noqa: E402
import view_commands as vc  # noqa: E402
from netloomcore import footprints  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402

CLI = os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli")
needs_cli = pytest.mark.skipif(not CLI, reason="kicad-cli missing")
needs_libs = pytest.mark.skipif(not footprints.system_dir(), reason="KiCad footprint libraries missing")
DEMOS = "/Library/Application Support/kicad/demos"


_BASE = {}


@pytest.fixture(autouse=True)
def _tmp_base(tmp_path):
    """Helpers that are not fixtures create their folders under the test's tmp_path."""
    _BASE["dir"] = str(tmp_path)
    yield
    _BASE.clear()


def _mkdtemp(prefix="tmp"):
    return tempfile.mkdtemp(prefix=prefix, dir=_BASE["dir"])


def scratch():
    d = _mkdtemp("sync-")
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, d)
    return d, os.path.join(d, "rc_led.kicad_sch"), os.path.join(d, "rc_led.kicad_pcb")


def parity(pcb):
    out = os.path.join(_mkdtemp("drc-"), "drc.json")
    subprocess.run([CLI, "pcb", "drc", "--schematic-parity", "--format", "json", "-o", out, pcb],
                   capture_output=True, check=False)
    with open(out, encoding="utf-8") as fh:
        return [(v["type"], v["description"]) for v in json.load(fh).get("schematic_parity", [])]


def update(d, pcb, **opts):
    return vc.apply("pcb", pcb, d, [dict({"op": "update-from-schematic"}, **opts)])[0]


def board_fps(pcb):
    m = pcb_model.PcbModel.load(pcb)
    return {m._fp_ref(f): f for f in ks.children(m.tree, "footprint")}


def text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


@needs_cli
@needs_libs
def test_update_brings_the_board_into_parity_and_undo_is_exact():
    d, _, pcb = scratch()
    before = text(pcb)
    assert parity(pcb), "the sample board lacks library nicknames, symbol links and /LED_A"
    out = update(d, pcb)
    assert out["seq"] and not out["warnings"]
    kinds = {c["kind"] for c in out["changes"]}
    assert kinds == {"update", "net"}         # nicknames, links, the LED_A -> /LED_A rename
    assert parity(pcb) == []
    fps = board_fps(pcb)
    assert ks.unescape(fps["R1"][1].text) == "Resistor_SMD:R_0805_2012Metric"
    assert ks.value(fps["R1"], "path").startswith("/") and ks.value(fps["R1"], "sheetname") == "/"
    # the track on LED_A followed its pads to /LED_A
    m = pcb_model.PcbModel.load(pcb)
    assert "LED_A" not in [s["net"] for s in m.items()["segments"]]
    # a second update has nothing to do
    again = update(d, pcb)
    assert again == {"seq": None, "changes": [], "warnings": []}
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert text(pcb) == before


@needs_cli
@needs_libs
def test_missing_footprints_come_from_the_library_below_the_board():
    d, _, pcb = scratch()
    fps = board_fps(pcb)
    gone = [ks.value(fps[r], "uuid") for r in ("D1", "J1")]
    vc.apply("pcb", pcb, d, [{"op": "delete", "uuids": gone}])
    assert {t for t, _ in parity(pcb)} >= {"missing_footprint"}
    out = update(d, pcb)
    added = [c for c in out["changes"] if c["kind"] == "add"]
    assert sorted(c["ref"] for c in added) == ["D1", "J1"]
    assert parity(pcb) == []
    fps = board_fps(pcb)
    edge_bottom = board_sync._board_box(pcb_model.PcbModel.load(pcb).tree)[3]
    for ref, lib in (("D1", "LED_SMD:LED_0805_2012Metric"),
                     ("J1", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical")):
        fp = fps[ref]
        assert ks.unescape(fp[1].text) == lib
        assert ks.value(fp, "uuid") not in gone
        # pcbnew stamps every item; none of the library's file header survives
        assert ks.child(fp, "version") is None and ks.child(fp, "generator") is None
        for kid in fp[1:]:   # (pcbnew writes ki_fp_filters as a bare one-liner, no uuid)
            if isinstance(kid, ks.Node) and kid.head in ("pad", "fp_line", "fp_rect", "property", "fp_text") \
                    and not (kid.head == "property" and not kid[1].quoted):
                assert ks.value(kid, "uuid"), kid.head
    # new parts sit below the outline, not on top of the routed ones
    assert min(float(ks.values(fps[r], "at")[1]) for r in ("D1", "J1")) > edge_bottom
    pads = {ks.unescape(p[1].text): ks.unescape(ks.child(p, "net")[1].text) for p in ks.children(fps["D1"], "pad")}
    assert pads == {"1": "GND", "2": "/LED_A"}


@needs_cli
@needs_libs
def test_a_footprint_the_schematic_changed_is_replaced_in_place():
    d, sch, pcb = scratch()
    r1 = board_fps(pcb)["R1"]
    uuid, at = ks.value(r1, "uuid"), ks.values(r1, "at")
    sym = next(s for s in vc.sch_model.SchModel.load(sch).tree if isinstance(s, ks.Node) and s.head == "symbol"
               and any(ks.unescape(p[2].text) == "R1" for p in ks.children(s, "property") if ks.unescape(p[1].text) == "Reference"))
    vc.apply("sch", sch, d, [{"op": "set-fields", "uuid": ks.value(sym, "uuid"),
                              "fields": {"Footprint": "Resistor_SMD:R_1206_3216Metric"}}])
    before = text(pcb)
    out = update(d, pcb)
    assert [c["ref"] for c in out["changes"] if c["kind"] == "replace"] == ["R1"]
    assert parity(pcb) == []
    r1 = board_fps(pcb)["R1"]
    assert ks.unescape(r1[1].text) == "Resistor_SMD:R_1206_3216Metric"
    assert ks.value(r1, "uuid") == uuid and ks.values(r1, "at") == at
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert text(pcb) == before
    # with replacing off the board keeps its footprint and says why
    out = update(d, pcb, replace=False)
    assert not [c for c in out["changes"] if c["kind"] == "replace"]
    assert any("replace is off" in w for w in out["warnings"])


@needs_cli
@needs_libs
def test_footprints_no_symbol_claims_are_removed_unless_locked_or_kept():
    d, _, pcb = scratch()
    c1 = ks.value(board_fps(pcb)["C1"], "uuid")
    new = vc.apply("pcb", pcb, d, [{"op": "duplicate", "uuids": [c1], "dx": 10, "dy": 0}])[0]["uuids"][0]
    vc.apply("pcb", pcb, d, [{"op": "set-footprint-props", "uuid": new, "reference": "C9"}])
    assert "extra_footprint" in {t for t, _ in parity(pcb)}
    out = update(d, pcb, delete_extra=False)
    assert "C9" in board_fps(pcb) and any("C9" in w for w in out["warnings"])
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    vc.apply("pcb", pcb, d, [{"op": "set-footprint-props", "uuid": new, "locked": True}])
    out = update(d, pcb)
    assert "C9" in board_fps(pcb) and any("C9" in w and "locked" in w for w in out["warnings"])
    vc.apply("pcb", pcb, d, [{"op": "undo"}, {"op": "set-footprint-props", "uuid": new, "locked": False, "force": True}])
    out = update(d, pcb)
    assert [c["ref"] for c in out["changes"] if c["kind"] == "remove"] == ["C9"]
    assert "C9" not in board_fps(pcb) and parity(pcb) == []


def _legacy(pcb):
    """The sample board as KiCad 9 writes nets: declared codes, pads carry
    (net N "name"), tracks (net N)."""
    tree = ks.parse(text(pcb))
    names = []
    for node in tree[1:]:
        if isinstance(node, ks.Node) and node.head in ("footprint", "segment"):
            for n in [node] + ks.children(node, "pad"):
                net = ks.child(n, "net")
                if net is not None and net[1].text not in names:
                    names.append(net[1].text)
    code = {name: i + 1 for i, name in enumerate(names)}
    for node in tree[1:]:
        if not isinstance(node, ks.Node):
            continue
        if node.head == "segment":
            net = ks.child(node, "net")
            net[1:] = [ks.atom(code[net[1].text])]
        for pad in ks.children(node, "pad"):
            net = ks.child(pad, "net")
            if net is not None:
                net[1:] = [ks.atom(code[net[1].text]), ks.atom(net[1].text, quoted=True)]
    ks.child(tree, "version")[1] = ks.atom("20241229")
    at = tree.index(ks.child(tree, "setup")) + 1
    decls = [ks.parse('(net 0 "")')] + [ks.parse('(net %d "%s")' % (code[n], n)) for n in names]
    tree[at:at] = decls
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(ks.dumps(tree) + "\n")


@needs_cli
@needs_libs
def test_boards_that_declare_net_codes_get_the_new_nets_declared():
    d, sch, pcb = scratch()
    _legacy(pcb)
    with open(sch, encoding="utf-8") as fh:
        s = fh.read()
    with open(sch, "w", encoding="utf-8") as fh:
        fh.write(s.replace('(label "LED_A"', '(label "LED_B"'))
    before = text(pcb)
    out = update(d, pcb)
    assert parity(pcb) == []
    m = pcb_model.PcbModel.load(pcb)
    declared = {n["name"]: n["code"] for n in m.nets()}
    assert "/LED_B" in declared and "LED_A" in declared   # old codes stay, the new one is added
    assert {s["net"] for s in m.items()["segments"]} >= {"/LED_B"}
    assert any(c["kind"] == "net" for c in out["changes"])
    vc.apply("pcb", pcb, d, [{"op": "undo"}])
    assert text(pcb) == before


@needs_cli
def test_preview_writes_nothing_and_lists_the_symbols():
    d, _, pcb = scratch()
    before = text(pcb)
    out = vc.preview_sync(pcb, d, {"delete_extra": True, "replace": True})
    assert text(pcb) == before and not os.path.isdir(os.path.join(d, ".netloom", "workflow"))
    assert out["schematic"] == "rc_led.kicad_sch" and out["changes"]
    r1 = next(s for s in out["symbols"] if s["ref"] == "R1")
    assert r1["footprint"] == "Resistor_SMD:R_0805_2012Metric" and r1["filters"] == ["R_*"] and r1["pins"] == 2
    assert len(r1["uuids"]) == 1 and r1["file"] == "rc_led.kicad_sch"
    with pytest.raises(vc.CommandError):
        vc.preview_sync(pcb, d, {"replace": "yes"})


def test_a_board_without_its_schematic_is_a_clean_error():
    d, sch, pcb = scratch()
    os.remove(sch)
    with pytest.raises(vc.CommandError, match="no schematic"):
        update(d, pcb)


@needs_libs
def test_footprint_search_filters_and_lookup():
    rows = footprints.search("0805", limit=200)
    ids = [r["lib_id"] for r in rows]
    assert "Resistor_SMD:R_0805_2012Metric" in ids and "Capacitor_SMD:C_0805_2012Metric" in ids
    # a symbol's filters and pin count narrow it like CvPcb
    rows = footprints.search("0805", filters=["R_*"], pins=2)
    assert rows and all(r["name"].startswith("R_") and r["pads"] == 2 for r in rows)
    rows = footprints.search("", filters=["LED_SMD:*"], limit=500)
    assert rows and all(r["lib"] == "LED_SMD" for r in rows)
    node = footprints.load("Resistor_SMD:R_0805_2012Metric")
    assert node.head == "footprint" and ks.unescape(node[1].text) == "Resistor_SMD:R_0805_2012Metric"
    for bad in ("../etc:passwd", "Resistor_SMD:../../x", "no-colon", ""):
        assert footprints.path_of(bad) is None
    fp = vc.footprint_preview("Resistor_SMD:R_0805_2012Metric", None)
    assert len(fp["pads"]) == 2 and fp["courtyard"] and fp["lib_id"] == "Resistor_SMD:R_0805_2012Metric"
    with pytest.raises(vc.CommandError):
        vc.footprint_preview("Resistor_SMD:Nope", None)


def _boards():
    out = glob.glob(os.path.join(ROOT, "samples", "**", "*.kicad_pcb"), recursive=True)
    for name in ("pic_programmer", "complex_hierarchy", "interf_u", "video"):
        out += glob.glob(os.path.join(DEMOS, name, "*.kicad_pcb"))
    return out


@pytest.mark.parametrize("path", _boards(), ids=os.path.basename)
def test_the_board_writer_reproduces_kicad_files(path):
    src = text(path)
    tree = ks.parse(src)
    assert ks.dumps(tree) + "\n" == src


# ---- routes on nets the update takes away (hand-built board, no kicad-cli) -- #

def _fp(ref, pads):
    body = "".join('(pad "%s" smd rect (at 0 0) (size 1 1) (layers "F.Cu") %s)'
                   % (n, '(net "%s")' % net if net else "") for n, net in pads)
    return ('(footprint "Lib:FP" (layer "F.Cu") (uuid "u-%s") (at 10 10) '
            '(property "Reference" "%s" (at 0 0 0) (layer "F.SilkS")) '
            '(property "Value" "v" (at 0 0 0) (layer "F.Fab")) %s)' % (ref, ref, body))


def _copper(net, segs=0, vias=0, zones=0):
    out = ""
    for i in range(segs):
        out += ('(segment (start 0 0) (end 1 %d) (width 0.2) (layer "F.Cu") (net "%s") (uuid "s-%s-%d"))'
                % (i, net, net, i))
    for i in range(vias):
        out += ('(via (at 0 %d) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "%s") (uuid "v-%s-%d"))'
                % (i, net, net, i))
    for i in range(zones):
        out += ('(zone (net "%s") (net_name "%s") (layer "F.Cu") (uuid "z-%s-%d") '
                '(polygon (pts (xy 0 0) (xy 1 0) (xy 1 1))))' % (net, net, net, i))
    return out


def _sync_plan(footprints, copper, parts, delete_extra=True):
    """parts: ref -> {pad number: net name} as the netlist wants it."""
    d = _mkdtemp("sync-")
    pcb = os.path.join(d, "t.kicad_pcb")
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write('(kicad_pcb (version 20240108) (generator "pcbnew") %s %s)' % (footprints, copper))
    nets = {}
    for ref, pins in parts.items():
        for num, net in pins.items():
            if net:
                nets.setdefault(net, []).append((ref, num, "", "passive"))
    netlist = {"nets": [{"name": n, "nodes": nodes} for n, nodes in nets.items()],
               "components": [{"ref": r, "value": "v", "footprint": "Lib:FP", "fields": {}, "props": {},
                               "sheet_stamps": "", "stamps": [], "sheet_names": ""} for r in parts]}
    m = pcb_model.PcbModel.load(pcb)
    return board_sync.plan(m, netlist, d, delete_extra=delete_extra)


def _unroutes(changes):
    return [c for c in changes if c["kind"] == "unroute"]


def test_a_net_whose_pads_lose_it_reports_its_routes():
    fps = _fp("R1", [("1", "A"), ("2", "B")])
    ops, changes, _ = _sync_plan(fps, _copper("A", 2, 1, 1) + _copper("B", 1),
                                 {"R1": {"1": "", "2": "B"}})
    (entry,) = _unroutes(changes)
    assert "A" in entry["text"] and "2 tracks" in entry["text"] and "1 via" in entry["text"] \
        and "1 zone" in entry["text"]
    assert not [o for o in ops if o["kind"] == "replace" and "s-A" in o["sexpr"]]


def test_removed_footprints_take_their_nets_away():
    fps = _fp("R1", [("1", "A")]) + _fp("R2", [("1", "B")])
    _, changes, _ = _sync_plan(fps, _copper("A", 1) + _copper("B", 3), {"R1": {"1": "A"}})
    (entry,) = _unroutes(changes)
    assert "B" in entry["text"] and "3 tracks" in entry["text"]


def test_no_unroute_without_copper_or_while_a_pad_keeps_the_net():
    fps = _fp("R1", [("1", "A")]) + _fp("R2", [("1", "B")])
    _, changes, _ = _sync_plan(fps, _copper("A", 1), {"R1": {"1": "A"}, "R2": {"1": ""}})
    assert not _unroutes(changes)                       # B has pads but no copper
    _, changes, _ = _sync_plan(fps, _copper("A", 1) + _copper("B", 1), {"R1": {"1": "A"}},
                               delete_extra=False)      # R2 stays, still carries B
    assert not _unroutes(changes)
    _, changes, _ = _sync_plan(fps, _copper("Z", 1), {"R1": {"1": "A"}, "R2": {"1": "B"}})
    assert not _unroutes(changes)                       # Z never had a pad


def test_a_rename_is_one_net_entry_and_no_unroute():
    fps = _fp("R1", [("1", "A")])
    _, changes, _ = _sync_plan(fps, _copper("A", 2, 1, 1), {"R1": {"1": "/A"}})
    assert [c["kind"] for c in changes if c["kind"] in ("net", "unroute")] == ["net"]
    assert "4" in next(c for c in changes if c["kind"] == "net")["text"]


def test_an_old_format_library_footprint_gets_its_reference_on_the_board(monkeypatch):
    """easyeda2kicad and the part generator write `(fp_text reference "REF**")`.
    The sync names a part through the Reference property: such a part stayed
    "REF**" on the board, in the position file and on the silkscreen."""
    old = ('(footprint "WSOF-6" (version 20221018) (generator easyeda2kicad)\n'
           ' (fp_text reference REF** (at 0 -4.5) (layer F.SilkS) (effects (font (size 1 1) (thickness 0.15))))\n'
           ' (fp_text value WSOF-6 (at 0 4.5) (layer F.Fab) (effects (font (size 1 1) (thickness 0.15))))\n'
           ' (fp_text user %R (at 0 0) (layer F.Fab) (effects (font (size 1 1) (thickness 0.15))))\n'
           ' (pad 1 smd rect (at -1 0) (size 0.3 0.6) (layers F.Cu F.Paste F.Mask)))')
    monkeypatch.setattr(board_sync.fplib, "load", lambda lib_id, project: ks.parse(old))
    fp = board_sync._from_library("parts:WSOF-6", "/nowhere", "11111111-2222-3333-4444-555555555555", (10, 20))
    assert board_sync._prop_value(fp, "Reference") == "REF**"
    assert board_sync._prop_value(fp, "Value") == "WSOF-6"
    ref = board_sync._prop(fp, "Reference")
    assert ks.value(ref, "layer") == "F.SilkS" and ks.values(ref, "at")[:2] == ["0", "-4.5"]
    texts = [k for k in fp[1:] if isinstance(k, ks.Node) and k.head == "fp_text"]
    assert len(texts) == 1 and texts[0][1].text == "user"       # the %R text stays a text
    board_sync._set_prop_value(ref, "U3")                        # what the sync does next
    assert board_sync._prop_value(fp, "Reference") == "U3" and "REF**" not in ks.dumps(fp)


@needs_cli
def test_a_part_that_already_sits_on_the_board_as_ref_stars_gets_its_name(monkeypatch):
    """A board updated before the fix holds the old-format texts: the part is
    matched by its link and updated in place, so the update itself converts it."""
    old = ('(footprint "OLDR" (version 20221018) (generator easyeda2kicad)\n'
           ' (fp_text reference REF** (at 0 -2) (layer F.SilkS) (effects (font (size 1 1) (thickness 0.15))))\n'
           ' (fp_text value OLDR (at 0 2) (layer F.Fab) (effects (font (size 1 1) (thickness 0.15))))\n'
           ' (pad 1 smd rect (at -0.8 0) (size 0.8 0.9) (layers F.Cu F.Paste F.Mask))\n'
           ' (pad 2 smd rect (at 0.8 0) (size 0.8 0.9) (layers F.Cu F.Paste F.Mask)))\n')
    d, sch, pcb = scratch()
    os.makedirs(os.path.join(d, "p.pretty"))
    with open(os.path.join(d, "p.pretty", "OLDR.kicad_mod"), "w", encoding="utf-8") as fh:
        fh.write(old)
    with open(os.path.join(d, "fp-lib-table"), "w", encoding="utf-8") as fh:
        fh.write('(fp_lib_table (version 7)\n (lib (name "p")(type "KiCad")'
                 '(uri "${KIPRJMOD}/p.pretty")(options "")(descr "")))\n')
    with open(sch, encoding="utf-8") as fh:
        was = fh.read()
    assert "Resistor_SMD:R_0805_2012Metric" in was
    with open(sch, "w", encoding="utf-8") as fh:
        fh.write(was.replace("Resistor_SMD:R_0805_2012Metric", "p:OLDR"))
    with monkeypatch.context() as before:            # the board as the old code left it
        before.setattr(board_sync, "_modern_fields", lambda node: None)
        update(d, pcb, replace=True)
    assert "R1" not in board_fps(pcb) and "REF**" in text(pcb)
    out = update(d, pcb, replace=True)
    assert "R1" in board_fps(pcb) and "REF**" not in text(pcb)
    assert any("reference REF** → R1" in c["text"] for c in out["changes"])
    assert update(d, pcb, replace=True)["changes"] == []


def test_a_kicad_7_board_keeps_its_fp_text_references():
    """Only the library placeholder is converted: a real reference in the old format is the board's own."""
    real = ks.parse('(footprint "x" (fp_text reference R7 (at 0 1) (layer F.SilkS)) (fp_text value 1k (at 0 2) (layer F.Fab)))')
    stars = ks.parse('(footprint "x" (fp_text reference REF** (at 0 1) (layer F.SilkS)))')
    named = ks.parse('(footprint "x" (property "Reference" "REF**" (at 0 1) (layer "F.SilkS")))')
    assert not board_sync._placeholder_ref(real) and not board_sync._placeholder_ref(named)
    assert board_sync._placeholder_ref(stars)

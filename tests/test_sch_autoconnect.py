"""Auto-connect matching: which pins of the selected parts belong together.

The schematics here carry their own library symbols, so nothing needs an
installed KiCad library; `build_sch` writes them from a pin table.
"""

import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import sch_autoconnect as ac  # noqa: E402
import view_commands as vc  # noqa: E402

HEAD = """(kicad_sch
	(version 20250114)
	(generator "eeschema")
	(generator_version "9.0")
	(uuid "5d0c1a52-0000-4000-8000-000000000001")
	(paper "A4")
"""
EFFECTS = '(effects (font (size 1.27 1.27)))'


_TMP_DIRS = []


def _mkdtemp(prefix):
    """mkdtemp whose result is removed after the test, even when it fails."""
    d = tempfile.mkdtemp(prefix=prefix)
    _TMP_DIRS.append(d)
    return d


@pytest.fixture(autouse=True)
def _remove_tmp_dirs():
    yield
    while _TMP_DIRS:
        shutil.rmtree(_TMP_DIRS.pop(), ignore_errors=True)


def _uuid(n):
    return "5d0c1a52-0000-4000-8000-%012d" % n


def _lib(name, pins, power=False):
    """pins: (unit, number, name, etype, side 'L'|'R', row)."""
    out = ['(symbol "Test:%s"' % name]
    if power:
        out.append("(power)")
    out.append('(exclude_from_sim no) (in_bom yes) (on_board yes)')
    out.append('(property "Reference" "%s" (at 0 8 0) %s)' % ("#PWR" if power else "U", EFFECTS))
    out.append('(property "Value" "%s" (at 0 -12 0) %s)' % (name, EFFECTS))
    units = sorted({p[0] for p in pins})
    for u in units:
        out.append('(symbol "%s_%d_1"' % (name, u))
        out.append('(rectangle (start -5.08 7.62) (end 5.08 -10.16) (stroke (width 0.254) (type default)) (fill (type background)))')
        for _, num, pname, etype, side, row in (p for p in pins if p[0] == u):
            x, y, ang = {"R": (7.62, 5.08 - 2.54 * row, 180), "L": (-7.62, 5.08 - 2.54 * row, 0),
                         "T": (-2.54 + 2.54 * row, 10.16, 270), "B": (-2.54 + 2.54 * row, -12.7, 90)}[side]
            out.append('(pin %s line (at %s %s %d) (length 2.54) (name "%s" %s) (number "%s" %s))'
                       % (etype, x, y, ang, pname, EFFECTS, num, EFFECTS))
        out.append(")")
    out.append(")")
    return "\n".join(out)


def pin_at(part, row, side):
    return (part["x"] + (7.62 if side == "R" else -7.62), part["y"] - 5.08 + 2.54 * row)


def part(ref, lib, x, y, unit=1):
    return {"ref": ref, "lib": lib, "x": x, "y": y, "unit": unit}


def build_sch(libs, parts, wires=(), junctions=(), no_connects=()):
    """libs: {name: pins | (pins, power)}; returns the file text."""
    text = [HEAD, "(lib_symbols"]
    for name, spec in libs.items():
        pins, power = spec if isinstance(spec, tuple) else (spec, False)
        text.append(_lib(name, pins, power))
    text.append(")")
    n = 100
    for p in parts:
        n += 1
        text.append('(symbol (lib_id "Test:%s") (at %s %s 0) (unit %d) (exclude_from_sim no) (in_bom yes)'
                    ' (on_board yes) (dnp no) (uuid "%s")' % (p["lib"], p["x"], p["y"], p["unit"], _uuid(n)))
        text.append('(property "Reference" "%s" (at %s %s 0) %s)' % (p["ref"], p["x"], p["y"] - 10, EFFECTS))
        text.append('(property "Value" "%s" (at %s %s 0) %s)' % (p["lib"], p["x"], p["y"] + 12, EFFECTS))
        text.append('(instances (project "t" (path "/5d0c1a52-0000-4000-8000-000000000001" (reference "%s") (unit %d))))'
                    % (p["ref"], p["unit"]))
        text.append(")")
        p["uuid"] = _uuid(n)
    for a, b in wires:
        n += 1
        text.append('(wire (pts (xy %s %s) (xy %s %s)) (stroke (width 0) (type default)) (uuid "%s"))'
                    % (a[0], a[1], b[0], b[1], _uuid(n)))
    for j in junctions:
        n += 1
        text.append('(junction (at %s %s) (diameter 0) (color 0 0 0 0) (uuid "%s"))' % (j[0], j[1], _uuid(n)))
    for q in no_connects:
        n += 1
        text.append('(no_connect (at %s %s) (uuid "%s"))' % (q[0], q[1], _uuid(n)))
    text.append("(embedded_fonts no)\n)")
    return "\n".join(text)


def write(text):
    d = _mkdtemp("autoconn-")
    path = os.path.join(d, "t.kicad_sch")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def two(a_pins, b_pins, dx=40.64, wires=(), junctions=(), no_connects=(), a_ref="U1", b_ref="U2"):
    """U1 with its pins on the right, U2 with its pins on the left; pin i of
    each sits on row i. dx=40.64 puts same-row pins exactly 25.4 apart."""
    libs = {"A": [(1, str(i + 1), n, "bidirectional", "R", i) for i, n in enumerate(a_pins)],
            "B": [(1, str(i + 1), n, "bidirectional", "L", i) for i, n in enumerate(b_pins)]}
    parts = [part(a_ref, "A", 50.8, 50.8), part(b_ref, "B", 50.8 + dx, 50.8)]
    path = write(build_sch(libs, parts, wires, junctions, no_connects))
    return path, parts


def run(path, parts):
    return ac.propose(path, [p["uuid"] for p in parts])


def names(result):
    return sorted((p["a"]["part"], p["a"]["name"], p["b"]["part"], p["b"]["name"]) for p in result["proposals"])


def pairs(result):
    return sorted((p["a"]["name"], p["b"]["name"]) for p in result["proposals"])


def test_fewer_than_two_parts_gives_a_reason():
    path, parts = two(["SDA"], ["SDA"])
    res = run(path, parts[:1])
    assert res["proposals"] == []
    assert "at least two parts" in res["reason"]


def test_parts_without_matching_pins_give_a_reason():
    path, parts = two(["FOO"], ["BAR"])
    res = run(path, parts)
    assert res["proposals"] == []
    assert "no pin names match" in res["reason"].lower()


def test_power_symbols_and_hash_refs_are_ignored_in_the_selection():
    libs = {"A": [(1, "1", "SDA", "bidirectional", "R", 0)],
            "GND": ([(1, "1", "GND", "power_in", "R", 0)], True)}
    parts = [part("U1", "A", 50.8, 50.8), part("#PWR01", "GND", 91.44, 50.8)]
    res = run(write(build_sch(libs, parts)), parts)
    assert res["proposals"] == [] and "at least two parts" in res["reason"]


def test_two_units_of_one_part_count_as_one_part():
    libs = {"M": [(1, "1", "SDA", "bidirectional", "R", 0), (2, "2", "SDA", "bidirectional", "L", 0)]}
    parts = [part("U1", "M", 50.8, 50.8, 1), part("U1", "M", 91.44, 50.8, 2)]
    res = run(write(build_sch(libs, parts)), parts)
    assert res["proposals"] == [] and "at least two parts" in res["reason"]


def test_unknown_uuid_is_an_error():
    path, parts = two(["SDA"], ["SDA"])
    with pytest.raises(ac.AutoConnectError):
        ac.propose(path, [parts[0]["uuid"], "nope"])


def test_i2c_sample_proposes_exactly_the_four_pairs():
    path = os.path.join(ROOT, "samples", "i2c_sensor", "i2c_sensor.kicad_sch")
    from netloomcore.schematic import document as sd
    doc = sd.load_document(path)[0]
    uuids = [s["uuid"] for s in doc["symbols"]]
    res = ac.propose(path, uuids)
    assert pairs(res) == [("GND", "GND"), ("SCL", "SCL"), ("SDA", "SDA"), ("VDD", "VDD")]
    kinds = {p["a"]["name"]: p["kind"] for p in res["proposals"]}
    assert kinds["GND"] == kinds["VDD"] == "power"


@pytest.mark.parametrize("a,b", [("I2C_SDA", "i2c-sda"), ("I2C SDA", "I2C_SDA"), ("i2c-sda", "I2C SDA")])
def test_names_differing_in_case_and_separators_match(a, b):
    path, parts = two([a], [b])
    assert len(run(path, parts)["proposals"]) == 1


@pytest.mark.parametrize("a,b", [("SDA", "SDA1"), ("CS", "~{CS}"), ("IN+", "IN-"), ("3.3V", "33V")])
def test_near_miss_names_do_not_match(a, b):
    path, parts = two([a], [b])
    assert run(path, parts)["proposals"] == []


@pytest.mark.parametrize("name", ["", "~", "NC", "nc"])
def test_unnamed_and_nc_pins_are_never_proposed(name):
    path, parts = two([name], [name])
    assert run(path, parts)["proposals"] == []


def test_every_cross_part_pair_is_proposed_and_none_within_a_part():
    path, parts = two(["GND", "GND", "SDA"], ["GND", "SDA", "SDA"])
    res = run(path, parts)
    assert pairs(res) == [("GND", "GND")] * 2 + [("SDA", "SDA")] * 2
    assert all(p["a"]["part"] != p["b"]["part"] for p in res["proposals"])


@pytest.mark.parametrize("a,b", [("VDD", "3V3"), ("VDD", "VCC"), ("VDD", "+3V3"), ("3V3", "+3V3")])
def test_different_rails_are_not_proposed(a, b):
    path, parts = two([a], [b])
    assert run(path, parts)["proposals"] == []


@pytest.mark.parametrize("rail", ["GND", "VSS", "VCC", "VDD", "VIN", "VBAT", "VBUS", "3V3", "+3V3", "5V", "+5V"])
def test_each_listed_rail_pairs_with_itself_as_power(rail):
    path, parts = two([rail], [rail])
    (p,) = run(path, parts)["proposals"]
    assert p["kind"] == "power" and p["power"] == rail


def test_tx_pairs_with_rx_in_both_directions_and_aliases_apply():
    for a, b in [("TX", "RX"), ("RX", "TX"), ("TXD", "RXD"), ("RXD", "TXD")]:
        path, parts = two([a], [b])
        assert len(run(path, parts)["proposals"]) == 1, (a, b)
    for a, b in [("TX", "TX"), ("RX", "RX")]:
        path, parts = two([a], [b])
        assert run(path, parts)["proposals"] == [], (a, b)
    path, parts = two(["SCLK"], ["SCK"])
    assert len(run(path, parts)["proposals"]) == 1


@pytest.mark.parametrize("name", ["SDA", "SCL", "MOSI", "MISO", "SCK", "INT"])
def test_same_signal_names_pair(name):
    path, parts = two([name], [name])
    assert len(run(path, parts)["proposals"]) == 1


def test_pins_on_the_same_net_are_not_proposed():
    a_pin, b_pin = pin_at(part("", "", 50.8, 50.8), 0, "R"), pin_at(part("", "", 91.44, 50.8), 0, "L")
    path, parts = two(["SDA"], ["SDA"], wires=[(a_pin, b_pin)])
    assert run(path, parts)["proposals"] == []


def test_a_pin_with_a_no_connect_flag_is_not_proposed():
    path, parts = two(["SDA"], ["SDA"], no_connects=[pin_at(part("", "", 50.8, 50.8), 0, "R")])
    assert run(path, parts)["proposals"] == []


def test_exactly_25_4_mm_is_a_wire_and_one_more_grid_step_a_label():
    path, parts = two(["SDA"], ["SDA"], dx=40.64)
    (p,) = run(path, parts)["proposals"]
    a, b = pin_at(parts[0], 0, "R"), pin_at(parts[1], 0, "L")
    assert p["kind"] == "wire" and p["wire"][0] == pytest.approx(a) and p["wire"][-1] == pytest.approx(b) and len(p["wire"]) == 2
    path, parts = two(["SDA"], ["SDA"], dx=41.91)
    (p,) = run(path, parts)["proposals"]
    assert p["kind"] == "label" and p["label"] == "SDA" and "wire" not in p


def test_manhattan_distance_counts_and_the_path_is_orthogonal():
    path, parts = two(["X", "SDA"], ["SDA"], dx=35.56)       # dx 20.32 + dy 2.54 -> 22.86
    (p,) = run(path, parts)["proposals"]
    pts = p["wire"]
    assert p["kind"] == "wire" and len(pts) == 3
    assert all(a[0] == b[0] or a[1] == b[1] for a, b in zip(pts, pts[1:]))


@pytest.mark.parametrize("foreign", ["pin", "wire", "junction"])
def test_close_pair_becomes_a_label_when_its_path_touches_a_foreign_item(foreign):
    # SDA on row 0 of U1, row 1 of U2: path runs right from U1 then down onto U2's pin
    libs = {"A": [(1, "1", "SDA", "bidirectional", "R", 0)],
            "B": [(1, "1", "OTHER", "bidirectional", "L", 0), (1, "2", "SDA", "bidirectional", "L", 1)]}
    parts = [part("U1", "A", 50.8, 50.8), part("U2", "B", 80.01, 50.8)]
    a, corner = pin_at(parts[0], 0, "R"), pin_at(parts[1], 0, "L")    # horizontal first: corner is U2's row-0 pin
    wires, junctions = [], []
    if foreign == "wire":
        libs["B"] = libs["B"][1:]
        wires = [(((a[0] + corner[0]) / 2, a[1] - 5.08), ((a[0] + corner[0]) / 2, a[1]))]
        junctions = []
    elif foreign == "junction":
        libs["B"] = libs["B"][1:]
        junctions = [((a[0] + corner[0]) / 2, a[1])]
    path = write(build_sch(libs, parts, wires, junctions))
    (p,) = [q for q in run(path, parts)["proposals"]]
    assert p["kind"] == "label"


def test_close_pair_with_a_clear_path_stays_a_wire():
    path, parts = two(["SDA", "FOO"], ["SDA"], dx=40.64)
    (p,) = run(path, parts)["proposals"]
    assert p["kind"] == "wire"


def test_label_text_is_shared_and_uart_labels_name_the_transmitter():
    path, parts = two(["TX", "RX"], ["RX", "TX"], dx=60.96)
    res = run(path, parts)
    assert sorted(p["label"] for p in res["proposals"]) == ["U1_TX", "U2_TX"]
    assert {p["kind"] for p in res["proposals"]} == {"label"}


def test_proposal_shape_and_stable_ids():
    path, parts = two(["SDA", "VDD"], ["SDA", "VDD"], dx=60.96)
    first, second = run(path, parts), run(path, parts)
    assert [p["id"] for p in first["proposals"]] == [p["id"] for p in second["proposals"]]
    assert len({p["id"] for p in first["proposals"]}) == 2
    p = first["proposals"][0]
    assert set(p["a"]) >= {"part", "number", "name", "at"}
    assert p["a"]["part"] == "U1" and p["b"]["part"] == "U2"


def test_preview_leaves_the_file_alone():
    path, parts = two(["SDA"], ["SDA"])
    before = open(path, "rb").read()
    files = sorted(os.listdir(os.path.dirname(path)))
    run(path, parts)
    assert open(path, "rb").read() == before
    assert sorted(os.listdir(os.path.dirname(path))) == files


def test_command_layer_preview_and_validation():
    path, parts = two(["SDA"], ["SDA"])
    d = os.path.dirname(path)
    res = vc.preview_auto_connect(path, d, [p["uuid"] for p in parts])
    assert len(res["proposals"]) == 1
    for bad in ("x", [], None):
        with pytest.raises(vc.CommandError):
            vc.preview_auto_connect(path, d, bad)
    with pytest.raises(vc.CommandError):
        vc.preview_auto_connect(path, d, ["nope"])


# ---- apply --------------------------------------------------------------- #

import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

import edit_session  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
from netloomcore.schematic import document as sch_document  # noqa: E402
from netloomcore import library  # noqa: E402

needs_libs = pytest.mark.skipif(library.find_symbol("power:GND") is None,
                                reason="KiCad symbol libraries not installed")


def uuids_of(parts):
    return [p["uuid"] for p in parts]


def apply_cmd(path, parts, ids):
    return vc.apply("sch", path, os.path.dirname(path),
                    [{"op": "auto-connect", "uuids": uuids_of(parts), "ids": ids}])


def ledger(path):
    return edit_session.read_ledger(edit_session.ledger_path(os.path.dirname(path)))


def pin_nets(path):
    doc, _ = sch_document.load_document(path)
    return {(s["ref"], p["number"]): p.get("net") for s in doc["symbols"] if not s["power"] for p in s["pins"]}


def joined(nets, a, b):
    return nets[a] is not None and nets[a] == nets[b]


def key(p, side):
    return (p[side]["part"], p[side]["number"])


@pytest.mark.parametrize("dx,pins,kind", [(40.64, ["SDA", "SCL"], "wire"),
                                          (60.96, ["SDA", "SCL"], "label"),
                                          (60.96, ["GND", "VDD"], "power")])
def test_applied_pairs_join_and_others_stay_apart(dx, pins, kind):
    path, parts = two(pins, pins, dx=dx)
    props = run(path, parts)["proposals"]
    assert {p["kind"] for p in props} == {kind}
    first, second = props
    apply_cmd(path, parts, [first["id"]])
    nets = pin_nets(path)
    assert joined(nets, key(first, "a"), key(first, "b"))
    assert not joined(nets, key(second, "a"), key(second, "b"))
    assert not joined(nets, key(first, "a"), key(second, "a"))


def test_written_items_match_the_preview():
    path, parts = two(["SDA", "GND"], ["SDA", "GND"], dx=40.64)
    res = run(path, parts)
    wire = next(p for p in res["proposals"] if p["kind"] == "wire")
    power = next(p for p in res["proposals"] if p["kind"] == "power")
    apply_cmd(path, parts, [wire["id"], power["id"]])
    doc, _ = sch_document.load_document(path)
    assert sorted(s["value"] for s in doc["symbols"] if s["power"]) == ["GND", "GND"]
    assert sorted(tuple(s["at"][:2]) for s in doc["symbols"] if s["power"]) == \
        sorted([tuple(power["placement"]["a"]["at"]), tuple(power["placement"]["b"]["at"])])
    assert sorted(w["pts"] for w in doc["wires"]) == \
        sorted([wire["wire"]] + [pl["stub"] for pl in power["placement"].values() if pl["stub"]])


def test_label_proposal_writes_the_same_text_on_both_pins():
    path, parts = two(["INT"], ["INT"], dx=60.96)
    (p,) = run(path, parts)["proposals"]
    apply_cmd(path, parts, [p["id"]])
    doc, _ = sch_document.load_document(path)
    assert sorted((lb["text"], tuple(lb["at"][:2])) for lb in doc["labels"]) == \
        sorted([("INT", tuple(p["placement"]["a"]["at"])), ("INT", tuple(p["placement"]["b"]["at"]))])


def test_uart_crossing_gives_two_distinct_nets_named_after_the_transmitter():
    path, parts = two(["TX", "RX"], ["RX", "TX"], dx=60.96)
    props = run(path, parts)["proposals"]
    apply_cmd(path, parts, [p["id"] for p in props])
    nets = pin_nets(path)
    assert nets[("U1", "1")] == nets[("U2", "1")] != nets[("U1", "2")] == nets[("U2", "2")]
    doc, _ = sch_document.load_document(path)
    assert sorted(lb["text"] for lb in doc["labels"]) == ["U1_TX", "U1_TX", "U2_TX", "U2_TX"]


def test_one_apply_is_one_undo_entry_and_undo_redo_restore_bytes():
    path, parts = two(["SDA", "GND", "INT"], ["SDA", "GND", "INT"], dx=60.96)
    with open(path, "r+", encoding="utf-8") as fh:       # the file as the editor writes it
        text = ks.dumps_sch(ks.parse(fh.read())) + "\n"
        fh.seek(0)
        fh.write(text)
        fh.truncate()
    before = open(path, "rb").read()
    props = run(path, parts)["proposals"]
    assert {p["kind"] for p in props} == {"label", "power"}
    apply_cmd(path, parts, [p["id"] for p in props])
    after = open(path, "rb").read()
    assert after != before and len(ledger(path)) == 1
    vc.apply("sch", path, os.path.dirname(path), [{"op": "undo"}])
    assert open(path, "rb").read() == before
    vc.apply("sch", path, os.path.dirname(path), [{"op": "redo"}])
    assert open(path, "rb").read() == after


def test_a_pin_in_several_applied_proposals_gets_one_symbol():
    path, parts = two(["GND"], ["GND", "GND"], dx=60.96)
    props = run(path, parts)["proposals"]
    assert len(props) == 2
    apply_cmd(path, parts, [p["id"] for p in props])
    doc, _ = sch_document.load_document(path)
    powers = [tuple(s["at"][:2]) for s in doc["symbols"] if s["power"]]
    assert len(powers) == len(set(powers)) == 3
    nets = pin_nets(path)
    assert joined(nets, ("U1", "1"), ("U2", "1")) and joined(nets, ("U1", "1"), ("U2", "2"))


def test_label_pin_shared_by_two_proposals_gets_one_label():
    path, parts = two(["INT"], ["INT", "INT"], dx=60.96)
    props = run(path, parts)["proposals"]
    apply_cmd(path, parts, [p["id"] for p in props])
    doc, _ = sch_document.load_document(path)
    assert len(doc["labels"]) == 3


@pytest.mark.parametrize("bad", ["empty", "unknown", "mixed", "stale"])
def test_refusals_leave_file_and_ledger_untouched(bad):
    path, parts = two(["SDA", "GND"], ["SDA", "GND"], dx=60.96)
    props = run(path, parts)["proposals"]
    ids = {"empty": [], "unknown": ["deadbeef0000"], "mixed": [props[0]["id"], "deadbeef0000"],
           "stale": [p["id"] for p in props]}[bad]
    if bad == "stale":                  # a listed pin lost its name since the preview
        text = open(path, encoding="utf-8").read().replace('(name "SDA"', '(name "~"', 1)
        open(path, "w", encoding="utf-8").write(text)
    before = open(path, "rb").read()
    with pytest.raises(vc.CommandError):
        apply_cmd(path, parts, ids)
    assert open(path, "rb").read() == before
    assert ledger(path) == []


def test_a_refusal_in_a_batch_writes_nothing():
    path, parts = two(["SDA"], ["SDA"], dx=60.96)
    (p,) = run(path, parts)["proposals"]
    before = open(path, "rb").read()
    with pytest.raises(vc.CommandError):
        vc.apply("sch", path, os.path.dirname(path), [
            {"op": "auto-connect", "uuids": uuids_of(parts), "ids": [p["id"]]},
            {"op": "auto-connect", "uuids": uuids_of(parts), "ids": ["nope"]}])
    assert open(path, "rb").read() == before and ledger(path) == []


def test_malformed_ids_are_refused():
    path, parts = two(["SDA"], ["SDA"])
    for ids in (None, "x", [1], [""]):
        with pytest.raises(vc.CommandError):
            apply_cmd(path, parts, ids)


def _erc_violations(path):
    out = os.path.join(os.path.dirname(path), "erc.json")
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-error", "--severity-warning", "-o", out, path],
                   capture_output=True, text=True)
    with open(out, encoding="utf-8") as fh:
        report = json.load(fh)
    return [(v["type"], sorted(i.get("description", "") for i in v.get("items", [])))
            for s in report.get("sheets", []) for v in s.get("violations", [])]


@pytest.mark.skipif(not shutil.which("kicad-cli"), reason="kicad-cli not installed")
def test_i2c_sample_apply_adds_no_erc_violations_or_warnings():
    d = _mkdtemp("i2c-")
    path = os.path.join(d, "i2c_sensor.kicad_sch")
    shutil.copy(os.path.join(ROOT, "samples", "i2c_sensor", "i2c_sensor.kicad_sch"), path)
    doc, _ = sch_document.load_document(path)
    uuids = [s["uuid"] for s in doc["symbols"]]
    before = _erc_violations(path)
    ids = [p["id"] for p in ac.propose(path, uuids)["proposals"]]
    vc.apply("sch", path, d, [{"op": "auto-connect", "uuids": uuids, "ids": ids}])
    after = _erc_violations(path)
    assert len(after) <= len(before)
    # an undriven rail is reported on the new power symbol's pin instead of the part pin it joins
    assert {v[0] for v in after} <= {v[0] for v in before}, (before, after)


# ---- placement ----------------------------------------------------------- #

SIDE_ROT = {"L": 180.0, "R": 0.0, "T": 90.0, "B": 270.0}
SIDE_DIR = {"L": (-1, 0), "R": (1, 0), "T": (0, -1), "B": (0, 1)}


def _box(text, at, angle, size, jh="left", jv="center"):
    """Approximate text box (x0, y0, x1, y1): width from length and font size."""
    w, h = max(len(text), 1) * size * 0.6, size
    x, y = at
    if angle % 180 == 0:
        xs = {"left": (x, x + w), "right": (x - w, x)}.get(jh, (x - w / 2, x + w / 2))
        ys = {"top": (y, y + h), "bottom": (y - h, y)}.get(jv, (y - h / 2, y + h / 2))
    else:
        ys = {"left": (y - w, y), "right": (y, y + w)}.get(jh, (y - w / 2, y + w / 2))
        xs = {"top": (x, x + h), "bottom": (x - h, x)}.get(jv, (x - h / 2, x + h / 2))
    return (xs[0], ys[0], xs[1], ys[1])


def _hit(a, b, tol=0.01):
    return a[0] < b[2] - tol and b[0] < a[2] - tol and a[1] < b[3] - tol and b[1] < a[3] - tol


def _label_box(lb):
    spin = lb["spin"]
    return _box(lb["text"], lb["at"], spin, lb["size"], "left" if spin in (0, 90) else "right")


def _overlaps(doc):
    """Pairs (placed item, other item) whose approximate boxes overlap: placed
    labels and power symbols against each other, pin texts and symbol bodies."""
    placed, fixed = [], []
    for i, lb in enumerate(doc["labels"]):
        placed.append(("label %s" % lb["text"], i, _label_box(lb)))
    for i, s in enumerate(doc["symbols"]):
        if s["power"]:
            placed.append(("power %s" % s["ref"], 1000 + i, tuple(s["bbox"])))
            placed += [("power %s" % s["ref"], 1000 + i, _box(f["text"], f["at"], f["angle"], f["size"], f["jh"], f["jv"]))
                       for f in s["fields"] if not f["hidden"]]
        else:
            fixed.append(("body " + s["ref"], tuple(s["bbox"])))
            fixed += [("pin text %s" % t["text"], _box(t["text"], t["at"], t["angle"], t["size"], t["jh"], t["jv"]))
                      for t in s["pin_texts"]]
    bad = [(n, m) for n, _, b in placed for m, f in fixed if _hit(b, f)]
    bad += [(n, m) for n, i, b in placed for m, j, c in placed if i < j and _hit(b, c)]
    return bad


def _apply_all(path, parts):
    props = run(path, parts)["proposals"]
    apply_cmd(path, parts, [p["id"] for p in props])
    return props, sch_document.load_document(path)[0]


def _sides():
    libs = {"A": [(1, "1", "SDA", "bidirectional", "L", 0), (1, "2", "SCL", "bidirectional", "R", 0),
                  (1, "3", "INT", "bidirectional", "T", 0), (1, "4", "CS", "bidirectional", "B", 0)]}
    parts = [part("U1", "A", 50.8, 60.96), part("U2", "A", 111.76, 60.96)]
    return write(build_sch(libs, parts)), parts, {"1": "L", "2": "R", "3": "T", "4": "B"}


def test_labels_extend_away_from_the_body_on_all_four_sides():
    path, parts, side = _sides()
    props, doc = _apply_all(path, parts)
    assert {p["kind"] for p in props} == {"label"}
    for p in props:
        for end in ("a", "b"):
            pin, pl = p[end], p["placement"][end]
            sd = side[pin["number"]]
            assert pl["rot"] == SIDE_ROT[sd]
            dx, dy = pl["at"][0] - pin["at"][0], pl["at"][1] - pin["at"][1]
            ox, oy = SIDE_DIR[sd]
            assert abs(dx * oy - dy * ox) < 1e-6 and dx * ox + dy * oy >= 0          # on the outward ray
            written = [lb for lb in doc["labels"] if lb["at"] == pl["at"] and lb["spin"] == pl["rot"]]
            assert len(written) == 1 and written[0]["text"] == p["label"]


@needs_libs
def test_power_symbols_point_down_or_up_and_stub_when_the_pin_faces_elsewhere():
    libs = {"A": [(1, "1", "GND", "power_in", "L", 0), (1, "2", "VDD", "power_in", "R", 0),
                  (1, "3", "GND", "power_in", "T", 0), (1, "4", "VDD", "power_in", "T", 2),
                  (1, "5", "VSS", "power_in", "B", 0), (1, "6", "+3V3", "power_in", "B", 2)]}
    parts = [part("U1", "A", 50.8, 60.96), part("U2", "A", 111.76, 60.96)]
    path = write(build_sch(libs, parts))
    props, doc = _apply_all(path, parts)
    bodies = [s["bbox"] for s in doc["symbols"] if not s["power"]]
    wires = [w["pts"] for w in doc["wires"]]
    facing = {("VSS", "5"), ("VDD", "4")}                      # the pin already faces the glyph
    assert doc["wires"] and _overlaps(doc) == []
    for p in props:
        for end in ("a", "b"):
            pin, pl = p[end], p["placement"][end]
            syms = [s for s in doc["symbols"] if s["power"] and s["at"][:2] == pl["at"] and s["value"] == p["power"]]
            assert len(syms) == 1
            ground = p["power"] in ("GND", "VSS")
            box = syms[0]["bbox"]
            assert (box[1] >= pl["at"][1] - 0.01) if ground else (box[3] <= pl["at"][1] + 0.01)
            assert not any(b[0] < pl["at"][0] < b[2] and b[1] < pl["at"][1] < b[3] for b in bodies)
            if pl["stub"]:
                assert pl["stub"][0] == pin["at"] and pl["stub"][-1] == pl["at"]
                assert all([list(a), list(b)] in wires for a, b in zip(pl["stub"], pl["stub"][1:]))
            else:
                assert pl["at"] == pin["at"]
            assert (not pl["stub"]) == ((p["power"], pin["number"]) in facing)


def test_i2c_sample_result_has_no_overlapping_labels_or_power_symbols():
    d = _mkdtemp("i2c-")
    path = os.path.join(d, "i2c_sensor.kicad_sch")
    shutil.copy(os.path.join(ROOT, "samples", "i2c_sensor", "i2c_sensor.kicad_sch"), path)
    uuids = [s["uuid"] for s in sch_document.load_document(path)[0]["symbols"]]
    ids = [p["id"] for p in ac.propose(path, uuids)["proposals"]]
    vc.apply("sch", path, d, [{"op": "auto-connect", "uuids": uuids, "ids": ids}])
    doc = sch_document.load_document(path)[0]
    assert sum(s["power"] for s in doc["symbols"]) == 4
    assert _overlaps(doc) == []
    nets = {(s["ref"], q["number"]): q["net"] for s in doc["symbols"] if not s["power"] for q in s["pins"]}
    assert len({nets[("U1", n)] for n in "1234"}) == 4
    assert all(nets[("U1", n)] == nets[("U2", n)] for n in "1234")
    names = {n["id"]: n["name"] for n in doc["nets"]}
    assert sorted(names[nets[("U1", n)]] for n in "1234") == ["/SCL", "/SDA", "GND", "VDD"]


def test_a_label_with_no_free_place_at_the_pin_moves_out_along_a_stub():
    names = ["LONG_NET_NAME_%d" % i for i in range(4)]
    libs = {"A": [(1, str(i + 1), n, "bidirectional", "R", i) for i, n in enumerate(names)]}
    parts = [part("U1", "A", 50.8, 50.8), part("U2", "A", 150.8, 50.8)]
    notes = "".join('(text "KEEP" (exclude_from_sim no) (at %s %s 0) (effects (font (size 1.27 1.27))) (uuid "%s"))\n'
                    % (50.8 + 7.62 + 1.5, 50.8 - 5.08 + 2.54 * i, _uuid(900 + i)) for i in range(4))
    path = write(build_sch(libs, parts).replace("(embedded_fonts no)", notes + "(embedded_fonts no)"))
    props, doc = _apply_all(path, parts)
    assert any(p["placement"][e]["stub"] for p in props for e in "ab")
    keep = [_box(t["text"], t["at"], 0, t["size"], t["jh"], t["jv"]) for t in doc["texts"]]
    assert len(keep) == 4
    assert all(not _hit(_label_box(lb), k) for lb in doc["labels"] for k in keep)
    assert _overlaps(doc) == []
    nets = pin_nets(path)
    assert all(nets[("U1", str(i))] is not None and nets[("U1", str(i))] == nets[("U2", str(i))] for i in range(1, 5))
    assert len({nets[("U1", str(i))] for i in range(1, 5)}) == 4


def test_a_subset_apply_writes_the_same_placement_as_the_full_apply():
    path, parts, _ = _sides()
    one = run(path, parts)["proposals"][0]
    again = [p["placement"] for p in run(path, parts)["proposals"] if p["id"] == one["id"]]
    assert again == [one["placement"]]
    apply_cmd(path, parts, [one["id"]])
    doc = sch_document.load_document(path)[0]
    want = sorted((one["label"], tuple(one["placement"][e]["at"]), one["placement"][e]["rot"]) for e in "ab")
    assert sorted((lb["text"], tuple(lb["at"]), lb["spin"]) for lb in doc["labels"]) == want


def test_undo_removes_stubs_and_power_symbols_byte_for_byte():
    path, parts = two(["GND", "SDA"], ["GND", "SDA"], dx=60.96)
    with open(path, "r+", encoding="utf-8") as fh:
        text = ks.dumps_sch(ks.parse(fh.read())) + "\n"
        fh.seek(0)
        fh.write(text)
        fh.truncate()
    before = open(path, "rb").read()
    props, doc = _apply_all(path, parts)
    assert doc["wires"] and len(ledger(path)) == 1
    vc.apply("sch", path, os.path.dirname(path), [{"op": "undo"}])
    assert open(path, "rb").read() == before

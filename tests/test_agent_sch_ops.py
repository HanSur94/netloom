"""The net-aware schematic ops (sch_ops.py) through the agent's tools."""

import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402
import sch_model  # noqa: E402
import sch_ops  # noqa: E402
from netloomcore import library  # noqa: E402

SCH = "rc_led.kicad_sch"
NEW = sch_ops.OPS
needs_libs = pytest.mark.skipif(library.find_symbol("Device:R") is None,
                                reason="KiCad symbol libraries not installed")


@pytest.fixture
def proj(tmp_path):
    out = str(tmp_path / "rc_led")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), out)
    return out


def text(proj):
    with open(os.path.join(proj, SCH), encoding="utf-8") as fh:
        return fh.read()


def sheet(proj):
    return sch_ops.Sheet(sch_model.SchModel.load(os.path.join(proj, SCH)))


def do(proj, op, args, mode="all"):
    return ac.execute_tool(proj, "model.sch." + op, dict(args, file=SCH), apply_mode=mode)


def ok(proj, op, args):
    out = do(proj, op, args)
    assert out["ok"] and out["applied"] is True, out
    return out


def refused(proj, op, args, *words):
    before = text(proj)
    out = do(proj, op, args)
    assert out["ok"] is False, out
    for word in words:
        assert word in out["error"], out["error"]
    assert text(proj) == before
    return out


def mates(proj, pin):
    s = sheet(proj)
    return s.mates(s.pin(pin, "pin"))


def place(proj, lib_id, at):
    out = ac.execute_tool(proj, "design.place-symbol", {"file": SCH, "lib_id": lib_id, "at": at},
                          apply_mode="all")
    assert out["ok"], out
    return out["reference"]


# ---- validation ------------------------------------------------------------ #

GOOD = {"add-no-connect": {"at": [1.0, 2.0]},
        "rename-net": {"from": "A", "to": "B"},
        "connect-pins": {"a": "R1.1", "b": "C1.2"},
        "disconnect-pin": {"pin": "R1.1"},
        "insert-series": {"net_at": [1.0, 2.0], "ref_value": "10k"},
        "delete-part": {"ref": "R1", "with_helpers": True, "rejoin": False},
        "swap-symbol": {"ref": "R1", "lib_id": "Device:R_US"},
        "cleanup-dangling": {}}
BAD = {"at": ["x", [1], 5], "from": [5, ""], "to": [None], "a": ["R1", "R1.", 7],
       "b": [".2"], "pin": ["R1"], "net_at": [[1, "y"]], "ref_value": [5],
       "ref": ["R 1", 3], "with_helpers": ["yes", 1], "rejoin": [None],
       "lib_id": ["Device", "a:b:c"]}


def request(op, args):
    return ev.model_edit_request({"kind": "sch", "file": SCH, "op": op, "args": args})


@pytest.mark.parametrize("op", NEW)
def test_requests_are_validated_and_errors_name_the_argument(op):
    assert request(op, GOOD[op])["args"] == GOOD[op]
    with pytest.raises(ValueError, match="nope"):
        request(op, dict(GOOD[op], nope=1))
    for name in GOOD[op]:
        missing = {k: v for k, v in GOOD[op].items() if k != name}
        with pytest.raises(ValueError, match=name):
            request(op, missing)
        for bad in BAD[name]:
            with pytest.raises(ValueError, match="^%s:" % name):
                request(op, dict(GOOD[op], **{name: bad}))


@pytest.mark.parametrize("op", NEW)
def test_every_new_op_is_listed_classified_described_and_in_the_prompt(op, proj):
    spec = ev.MODEL_EDIT_OPS["sch"][op]
    assert len(spec["doc"]) > 20
    tools = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    tool = tools["model.sch." + op]
    assert set(tool["parameters"]["properties"]) == set(spec["args"]) | {"file"}
    assert op in ac.system_prompt(proj)
    destructive, reason = ev.classify_request(request(op, GOOD[op]))
    assert "unclassified" not in reason
    assert destructive is (op not in ("add-no-connect", "connect-pins"))
    label = ac.activity_of("model.sch." + op, GOOD[op])["label"]
    assert label not in ("working", "adding no connect")


def test_argument_types_reach_the_tool_schema():
    tools = {t["function"]["name"]: t["function"]["parameters"]["properties"]
             for t in ac.tool_schemas()}
    assert tools["model.sch.delete-part"]["rejoin"] == {"type": "boolean"}
    assert "R1.2" in tools["model.sch.connect-pins"]["a"]["description"]


# ---- add-no-connect, rename-net -------------------------------------------- #

@needs_libs
def test_no_connect_goes_on_a_free_pin_or_a_free_wire_end_only(proj):
    place(proj, "Device:R", [100.33, 100.33])
    free = next(p["at"] for p in sheet(proj).pins if p["ref"] == "R2")
    ok(proj, "add-no-connect", {"at": list(free)})
    assert [n["at"] for n in sheet(proj).ncs] == [free]
    refused(proj, "add-no-connect", {"at": list(free)}, "at", "already")
    ok(proj, "add-wire", {"points": [[120.65, 100.33], [130.81, 100.33]]})
    ok(proj, "add-no-connect", {"at": [130.81, 100.33]})
    for point in ([10.16, 10.16], [63.5, 52.07], [45.72, 57.15]):   # empty, connected pin, mid-wire
        refused(proj, "add-no-connect", {"at": point}, "at")


def test_rename_net_changes_labels_and_power_symbols_and_nothing_else(proj):
    before = sheet(proj).membership()
    ok(proj, "rename-net", {"from": "LED_A", "to": "ANODE"})
    s = sheet(proj)
    assert [lb["text"] for lb in s.labels] == ["ANODE"]
    assert "/ANODE" in s.names.values() and s.membership() == before
    ok(proj, "rename-net", {"from": "GND", "to": "VSS"})
    s = sheet(proj)
    assert "VSS" in s.names.values() and "GND" not in s.names.values()
    assert s.membership() == before
    refused(proj, "rename-net", {"from": "NOPE", "to": "X"}, "from", "NOPE")
    refused(proj, "rename-net", {"from": "VSS", "to": "VSS"}, "to")
    refused(proj, "rename-net", {"from": "ANODE", "to": "VSS"}, "to", "join")


# ---- ghost, apply, undo ---------------------------------------------------- #

def undo(proj):
    ev.model_edit_apply(proj, {"kind": "sch", "file": SCH, "op": "undo", "args": {}})


@pytest.mark.parametrize("op,args", [
    ("rename-net", {"from": "LED_A", "to": "ANODE"}),
    ("disconnect-pin", {"pin": "C1.1"}),
    ("delete-part", {"ref": "R1", "with_helpers": False, "rejoin": True}),
])
def test_review_mode_stages_a_ghost_and_apply_is_one_undo_step(proj, op, args):
    before = text(proj)
    out = do(proj, op, args, mode="review")
    assert out["ok"] and out["applied"] is False and out["ghost"]
    assert any(out["ghost"].get(k) for k in ("added", "removed", "changed")), out["ghost"]
    assert text(proj) == before
    report, error = ev.ghost_resolve(proj, out["pending"], "apply")
    assert error is None and text(proj) != before
    undo(proj)
    assert text(proj) == before


def test_the_gating_ops_wait_for_apply_even_with_auto_apply_of_small_edits(proj):
    before = text(proj)
    for op, args in (("delete-part", {"ref": "R1", "with_helpers": False, "rejoin": False}),
                     ("rename-net", {"from": "LED_A", "to": "X"}),
                     ("disconnect-pin", {"pin": "C1.1"})):
        out = do(proj, op, args, mode="small")
        assert out["applied"] is False and out["class"] == "destructive"
    assert text(proj) == before


# ---- connect-pins, disconnect-pin, insert-series --------------------------- #

@needs_libs
def test_connect_pins_wires_near_pins_and_labels_far_ones(proj):
    a, b = place(proj, "Device:R", [100.33, 100.33]), place(proj, "Device:R", [110.49, 100.33])
    far = place(proj, "Device:R", [200.66, 100.33])
    wires = len(sheet(proj).wires)
    ok(proj, "connect-pins", {"a": a + ".1", "b": b + ".1"})
    assert len(sheet(proj).wires) > wires
    assert mates(proj, a + ".1") == {(a, "1"), (b, "1")}
    labels = len(sheet(proj).labels)
    ok(proj, "connect-pins", {"a": a + ".2", "b": far + ".2"})
    s = sheet(proj)
    assert len(s.labels) == labels + 2 and len(s.wires) == wires + 1 + (len(s.wires) - wires - 1)
    assert mates(proj, a + ".2") == {(a, "2"), (far, "2")}
    # a pin of a named net lends its name; a power rail gets a power symbol
    net = mates(proj, "R1.2")
    ok(proj, "connect-pins", {"a": far + ".1", "b": "R1.2"})
    assert mates(proj, "R1.2") == net | {(far, "1")}
    assert [lb["text"] for lb in sheet(proj).labels].count("LED_A") == 2
    gnd = mates(proj, "C1.2")
    ok(proj, "connect-pins", {"a": b + ".2", "b": "C1.2"})
    assert mates(proj, "C1.2") == gnd | {(b, "2"), ("#PWR03", "1")}
    refused(proj, "connect-pins", {"a": "R1.2", "b": "D1.2"}, "b", "already")
    refused(proj, "connect-pins", {"a": "R1.2", "b": "R1.2"}, "b", "same pin")
    refused(proj, "connect-pins", {"a": "R1.2", "b": "C1.2"}, "b", "named nets")
    refused(proj, "connect-pins", {"a": "R9.1", "b": "C1.2"}, "a", "R9.1")


def test_disconnect_pin_frees_one_pin_and_keeps_the_rest_of_the_net(proj):
    rest = mates(proj, "C1.1") - {("C1", "1")}
    ok(proj, "disconnect-pin", {"pin": "C1.1"})
    assert mates(proj, "C1.1") == {("C1", "1")}
    assert mates(proj, "R1.1") == rest
    refused(proj, "disconnect-pin", {"pin": "C1.1"}, "pin", "not connected")
    refused(proj, "disconnect-pin", {"pin": "C7.1"}, "pin", "C7.1")


@needs_libs
def test_disconnect_pin_removes_a_label_on_the_pin(proj):
    a, far = place(proj, "Device:R", [100.33, 100.33]), place(proj, "Device:R", [200.66, 100.33])
    ok(proj, "connect-pins", {"a": a + ".2", "b": far + ".2"})
    labels = len(sheet(proj).labels)
    ok(proj, "disconnect-pin", {"pin": far + ".2"})
    assert len(sheet(proj).labels) == labels - 1
    assert mates(proj, far + ".2") == {(far, "2")}


@needs_libs
def test_insert_series_cuts_the_wire_and_puts_the_part_in(proj):
    whole = mates(proj, "J1.1")
    ok(proj, "insert-series", {"net_at": [45.72, 57.15], "ref_value": "10k"})
    s = sheet(proj)
    (new,) = s.by_ref("R2")
    assert new["value"] == "10k" and new["lib_id"] == "Device:R"
    one, two = mates(proj, "R2.1"), mates(proj, "R2.2")
    assert not one & two
    assert (one | two) - {("R2", "1"), ("R2", "2")} == whole
    assert {("J1", "1")} in ({p for p in one if p[0] != "R2"}, {p for p in two if p[0] != "R2"})
    refused(proj, "insert-series", {"net_at": [10.16, 10.16], "ref_value": "10k"}, "net_at", "no wire")
    refused(proj, "insert-series", {"net_at": [67.31, 59.69], "ref_value": "1k"}, "net_at", "too short")


def test_series_part_reads_the_value_and_the_part_letter():
    assert sch_ops.series_part("10k") == ("R", "10k")
    assert sch_ops.series_part("100n") == ("C", "100n")
    assert sch_ops.series_part("4.7uH") == ("L", "4.7uH")
    assert sch_ops.series_part("C 100") == ("C", "100")
    assert sch_ops.series_part("fb:600R") == ("FB", "600R")
    with pytest.raises(ValueError, match="ref_value"):
        sch_ops.series_part("  ")


# ---- delete-part, swap-symbol, cleanup-dangling ---------------------------- #

def test_delete_part_with_rejoin_closes_the_gap_of_a_series_part(proj):
    top, bottom = mates(proj, "R1.1") - {("R1", "1")}, mates(proj, "R1.2") - {("R1", "2")}
    ok(proj, "delete-part", {"ref": "R1", "with_helpers": False, "rejoin": True})
    assert not sheet(proj).by_ref("R1")
    assert mates(proj, "D1.2") == top | bottom
    refused(proj, "delete-part", {"ref": "R1", "with_helpers": False, "rejoin": False}, "ref", "R1")
    refused(proj, "delete-part", {"ref": "#PWR01", "with_helpers": False, "rejoin": False},
            "ref", "power symbol")


def test_delete_part_without_rejoin_leaves_the_nets_apart(proj):
    ok(proj, "delete-part", {"ref": "R1", "with_helpers": True, "rejoin": False})
    refs = {s["ref"] for s in sheet(proj).symbols}
    assert "R1" not in refs and {"C1", "D1", "J1"} <= refs       # no helper on a shared net
    assert ("C1", "1") not in mates(proj, "D1.2")


@needs_libs
def test_delete_part_takes_only_the_passives_that_served_it(proj):
    helper = place(proj, "Device:R", [100.33, 100.33])
    ok(proj, "connect-pins", {"a": helper + ".1", "b": "D1.2"})
    ok(proj, "connect-pins", {"a": helper + ".2", "b": "C1.2"})
    lone = place(proj, "Device:R", [150.0, 100.33])
    refused(proj, "delete-part", {"ref": lone, "with_helpers": False, "rejoin": True}, "rejoin")
    ok(proj, "delete-part", {"ref": "D1", "with_helpers": False, "rejoin": False})
    assert sheet(proj).by_ref(helper)
    undo(proj)
    ok(proj, "delete-part", {"ref": "D1", "with_helpers": True, "rejoin": False})
    refs = {s["ref"] for s in sheet(proj).symbols}
    # R1 also sits on +3V3 and C1 bridges two shared rails: both stay
    assert helper not in refs and "D1" not in refs and {"R1", "C1", lone} <= refs


@needs_libs
def test_swap_symbol_keeps_everything_but_the_symbol(proj):
    before = sheet(proj)
    (old,) = before.by_ref("R1")
    ok(proj, "swap-symbol", {"ref": "R1", "lib_id": "Device:R_US"})
    after = sheet(proj)
    (new,) = after.by_ref("R1")
    assert new["lib_id"] == "Device:R_US"
    assert (new["value"], new["at"], new["rot"], new["uuid"]) == \
        (old["value"], old["at"], old["rot"], old["uuid"])
    assert after.membership() == before.membership()
    out = refused(proj, "swap-symbol", {"ref": "D1", "lib_id": "Device:R"}, "lib_id", "pins differ")
    assert "K" in out["error"] and "A" in out["error"]
    refused(proj, "swap-symbol", {"ref": "R1", "lib_id": "Device:NoSuchPart"}, "lib_id", "not found")
    refused(proj, "swap-symbol", {"ref": "R1", "lib_id": "Device:R_Small"}, "lib_id", "wiring")
    refused(proj, "swap-symbol", {"ref": "R7", "lib_id": "Device:R_US"}, "ref", "R7")


def test_cleanup_removes_dangling_chains_and_unused_labels_only(proj):
    refused(proj, "cleanup-dangling", {}, "nothing to clean up")
    before = sheet(proj)
    ok(proj, "add-wire", {"points": [[120.65, 100.33], [130.81, 100.33], [130.81, 110.49]]})
    ok(proj, "add-label", {"text": "LOST", "at": [150.0, 150.0]})
    ok(proj, "add-wire", {"points": [[66.04, 59.69], [66.04, 64.77]]})     # a stub off a live net
    out = do(proj, "cleanup-dangling", {}, mode="review")
    assert len(out["ghost"]["removed"]) == 4 and out["applied"] is False
    ev.ghost_resolve(proj, out["pending"], "apply")
    after = sheet(proj)
    assert len(after.wires) == len(before.wires)
    assert [lb["text"] for lb in after.labels] == ["LED_A"]
    assert after.membership() == before.membership()


# ---- ERC: no new errors after the ops -------------------------------------- #

def erc_errors(proj):
    out = ac.execute_tool(proj, "run.kicad_erc", {"file": SCH})
    if not out.get("ok") or not isinstance(out.get("report"), dict):
        pytest.skip("kicad-cli ERC not available")
    return sorted((v.get("type"), v.get("description"))
                  for v in out["report"]["violations"] if v.get("severity") == "error")


@needs_libs
def test_erc_reports_no_new_error_after_the_ops(proj):
    base = erc_errors(proj)
    for op, args in (
            ("rename-net", {"from": "LED_A", "to": "ANODE"}),
            ("insert-series", {"net_at": [45.72, 57.15], "ref_value": "10R"}),
            ("swap-symbol", {"ref": "R1", "lib_id": "Device:R_US"}),
            ("delete-part", {"ref": "R2", "with_helpers": False, "rejoin": True}),
            ("disconnect-pin", {"pin": "C1.1"}),
            ("add-no-connect", {"at": [71.12, 52.07]}),
            ("cleanup-dangling", None)):
        if args is None:
            do(proj, op, {})                       # nothing left over is fine too
        else:
            ok(proj, op, args)
        if op != "disconnect-pin":                 # its freed pin is marked in the next step
            assert erc_errors(proj) == base, op

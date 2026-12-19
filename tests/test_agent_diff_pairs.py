"""design.set-diff-pairs and design.set-stackup: staged ghosts over the board_setup apply path."""

import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, HERE)

import agent_core as ac  # noqa: E402
import board_dru  # noqa: E402
import board_run  # noqa: E402
import netloom as ev  # noqa: E402

USB, RC = os.path.join(ROOT, "tests", "fixtures", "usb_pair"), os.path.join(ROOT, "samples", "rc_led")
PCB, DRU = "usb_pair.kicad_pcb", "usb_pair.kicad_dru"
RC_PCB = "rc_led.kicad_pcb"


def _copy(src, dst):
    os.makedirs(dst)
    for name in os.listdir(src):
        if os.path.isfile(os.path.join(src, name)) and not name.endswith(".kicad_prl"):
            shutil.copy(os.path.join(src, name), dst)
    return dst


@pytest.fixture
def usb(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    return _copy(USB, str(tmp_path / "usb"))


@pytest.fixture
def rc(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    return _copy(RC, str(tmp_path / "rc"))


def tool(proj, name, pcb=PCB, **args):
    return ac.execute_tool(proj, name, dict(args, file=pcb))


def raw(proj, name):
    path = os.path.join(proj, name)
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return fh.read()


def setup(proj, pcb=PCB):
    return tool(proj, "design.board-setup", pcb=pcb)["setup"]


def apply(proj, out):
    report, err = ev.ghost_resolve(proj, out["pending"], "apply")
    assert err is None and report["status"] == "applied", report


def test_detected_pair_is_staged_and_the_dru_is_untouched(usb):
    before = raw(usb, DRU)
    out = tool(usb, "design.set-diff-pairs")
    assert out["ok"] and out["applied"] is False and out["pending"], out
    assert len(ev.read_ghosts(usb)) == 1
    assert out["setup"]["pairs"] == [{"base": "USB_D", "positive": "USB_D+", "negative": "USB_D-"}]
    assert raw(usb, DRU) == before
    report, err = ev.ghost_resolve(usb, out["pending"], "dismiss")
    assert err is None and report["status"] == "dismissed"
    assert raw(usb, DRU) == before


def test_existing_dru_stays_byte_for_byte(usb):
    with open(os.path.join(usb, DRU), "w", encoding="utf-8") as fh:
        fh.write("(version 1)\n# mine\n")
    before = raw(usb, DRU)
    out = tool(usb, "design.set-diff-pairs")
    assert raw(usb, DRU) == before
    ev.ghost_resolve(usb, out["pending"], "dismiss")
    assert raw(usb, DRU) == before


def test_explicit_pairs_apply_writes_the_marked_rule(usb):
    out = tool(usb, "design.set-diff-pairs",
               pairs=[{"positive": "USB_D+", "negative": "USB_D-", "gap": 0.2,
                       "uncoupled": 5, "skew": 0.3}])
    assert out["ok"] and out["applied"] is False
    assert raw(usb, DRU) is None
    apply(usb, out)
    assert board_dru.MARK.encode() in raw(usb, DRU)
    row = setup(usb)["diff_pairs"]["confirmed"][0]
    assert row["base"] == "USB_D" and row["uncoupled_max"] == 5 and row["skew_max"] == 0.3


def test_omitted_values_are_not_in_the_patch(usb):
    out = tool(usb, "design.set-diff-pairs", pairs=[{"base": "USB_D"}])
    assert out["ok"], out
    assert out["setup"]["pairs"] == [{"base": "USB_D"}]


def test_confirmed_pairs_are_kept_and_same_base_is_replaced(usb):
    apply(usb, tool(usb, "design.set-diff-pairs", pairs=[{"base": "USB_D", "skew": 0.4}]))
    out = tool(usb, "design.set-diff-pairs")        # nothing new to detect
    assert not out["ok"] and "confirmed" in out["error"]
    out = tool(usb, "design.set-diff-pairs", pairs=[{"base": "USB_D", "skew": 0.2}])
    apply(usb, out)
    rows = setup(usb)["diff_pairs"]["confirmed"]
    assert [(r["base"], r["skew_max"]) for r in rows] == [("USB_D", 0.2)]


def test_nothing_detectable_is_an_error_and_stages_nothing(rc):
    out = tool(rc, "design.set-diff-pairs", pcb=RC_PCB)
    assert not out["ok"] and out["error"]
    assert ev.read_ghosts(rc) == []


def test_bad_explicit_pair_stages_nothing(usb):
    out = tool(usb, "design.set-diff-pairs", pairs=[{"base": "NOPE"}])
    assert not out["ok"] and ev.read_ghosts(usb) == []


def test_stackup_stages_and_applies(rc):
    before = raw(rc, RC_PCB)
    layer = "F.Cu"
    out = tool(rc, "design.set-stackup", pcb=RC_PCB,
               rows=[{"layer": layer, "thickness": 0.07, "material": "Copper2"}])
    assert out["ok"] and out["applied"] is False and out["pending"], out
    assert len(ev.read_ghosts(rc)) == 1 and raw(rc, RC_PCB) == before
    apply(rc, out)
    row = [r for r in setup(rc, RC_PCB)["stackup"] if r["name"] == layer][0]
    assert row["thickness"] == 0.07 and row["material"] == "Copper2"


def test_stackup_unknown_layer_lists_the_layers_and_stages_nothing(rc):
    out = tool(rc, "design.set-stackup", pcb=RC_PCB, rows=[{"layer": "Nope.Cu", "thickness": 0.05}])
    assert out["ok"] is False and "F.Cu" in out["error"] and "B.Cu" in out["error"], out
    assert ev.read_ghosts(rc) == []


def test_stackup_needs_rows(rc):
    assert not tool(rc, "design.set-stackup", pcb=RC_PCB)["ok"]


def test_schemas_and_phases():
    names = {t["function"]["name"]: t["function"] for t in ac.tool_schemas()}
    for name in ("design.set-diff-pairs", "design.set-stackup"):
        assert name in names and names[name]["parameters"]["type"] == "object"
    assert names["design.set-stackup"]["parameters"]["required"] == ["rows"]
    offered = 0
    for phase in board_run.STAGES:
        if {"design.board-setup", "design.set-netclass"} & set(phase["tools"]):
            assert "design.set-diff-pairs" in phase["tools"] and "design.set-stackup" in phase["tools"], phase["id"]
            offered += 1
    assert offered >= 2

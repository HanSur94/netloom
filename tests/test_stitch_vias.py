"""stitch_vias board handler: candidates are DRC-gated on a scratch copy, then
written to the real board as ONE add-vias ledger entry. Tests that run
kicad-cli skip when KiCad is missing."""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_board  # noqa: E402
import common  # noqa: E402
import edit_session  # noqa: E402
import pcb_model as pm  # noqa: E402
import view_commands  # noqa: E402


def _tool(fn):
    try:
        return fn()
    except SystemExit:
        return None


KCLI = _tool(common.kicad_cli)
KPY = _tool(common.kicad_python)
needs_kicad = pytest.mark.skipif(not (KCLI and KPY and os.path.exists(KCLI)
                                      and os.path.exists(KPY)),
                                 reason="KiCad Python or kicad-cli not available")

FIX = os.path.join(ROOT, "tests", "fixtures", "stitch")
SAMPLE = os.path.join(ROOT, "samples", "rc_led_zone")
BOARD = "rc_led_zone.kicad_pcb"


def _copy(src, tmp_path):
    dst = str(tmp_path / "proj")
    shutil.copytree(src, dst)
    return dst


def _bytes(project):
    with open(os.path.join(project, BOARD), "rb") as fh:
        return fh.read()


def _ledger(project):
    return edit_session.read_ledger(edit_session.ledger_path(project))


def _vias(project):
    return pm.PcbModel.load(os.path.join(project, BOARD)).items()["vias"]


def _fills(data):
    return re.findall(rb"\(filled_polygon.*?\n\t\t\)", data, re.S)


def _candidates(project):
    return agent_board.via_stitch.stitch(os.path.join(project, BOARD), net="GND")["candidates"]


def _drc(project):
    out = os.path.join(project, "drc.json")
    subprocess.run([KCLI, "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones",
                    "--output", out, os.path.join(project, BOARD)],
                   capture_output=True, check=True, timeout=300)
    with open(out) as fh:
        return json.load(fh)


def _sig(report):
    return {(v["type"], round(i["pos"]["x"], 2), round(i["pos"]["y"], 2))
            for k in ("violations", "unconnected_items") for v in report.get(k) or []
            for i in v.get("items") or []}


def _run(project, **args):
    return agent_board.stitch_vias(project, BOARD, dict({"net": "GND", "mode": "grid"}, **args))


@needs_kicad
def test_adds_gnd_vias_and_says_refill(tmp_path):
    project = _copy(FIX, tmp_path)
    before = len(_vias(project))
    res = _run(project)
    assert res["ok"] and res["applied"], res
    added = _vias(project)[before:]
    assert res["vias_added"] == len(added) > 0
    assert all(v["net"] == "GND" for v in added)
    assert "design.refill-zones" in res["note"]
    assert "dropped" in res and "violations" in res


@needs_kicad
def test_stitched_board_has_no_new_violation(tmp_path):
    project = _copy(FIX, tmp_path)
    base = _sig(_drc(project))
    assert _run(project)["ok"]
    assert _sig(_drc(project)) <= base


@needs_kicad
def test_one_ledger_entry_and_one_undo_restores_board(tmp_path):
    project = _copy(FIX, tmp_path)
    before = _bytes(project)
    n = len(_ledger(project))
    assert _run(project)["ok"]
    entries = _ledger(project)
    assert len(entries) == n + 1
    entry = entries[-1]
    assert not entry.get("barrier")
    assert {op["kind"] for op in entry["forward"]} == {"add-vias"}
    assert _fills(_bytes(project)) == _fills(before)
    with view_commands._LOCK:
        view_commands._model("pcb", os.path.join(project, BOARD), project).undo()
    assert _bytes(project) == before


@needs_kicad
def test_flagged_via_dropped_and_second_pass_on_reduced_set(tmp_path, monkeypatch):
    project = _copy(FIX, tmp_path)
    cands = _candidates(project)
    bad = cands[0]
    runs = []

    def fake(kcli, board, timeout=300):
        runs.append(board)
        hit = [v for v in pm.PcbModel.load(board).items()["vias"]
               if abs(v["at"][0] - bad["x"]) < 1e-3 and abs(v["at"][1] - bad["y"]) < 1e-3]
        viol = [{"type": "clearance", "items": [{"uuid": hit[0]["uuid"], "pos": {"x": 0, "y": 0}}]}] \
            if hit else []
        return {"violations": viol, "unconnected_items": []}

    monkeypatch.setattr(agent_board, "_stitch_drc", fake)
    res = _run(project)
    assert res["ok"], res
    assert len(runs) == 2
    assert res["dropped"] == 1 and res["violations"] == 1
    assert res["vias_added"] == len(cands) - 1
    assert not [v for v in _vias(project)
                if abs(v["at"][0] - bad["x"]) < 1e-3 and abs(v["at"][1] - bad["y"]) < 1e-3]


@needs_kicad
def test_violation_by_position_drops_candidate(tmp_path, monkeypatch):
    project = _copy(FIX, tmp_path)
    cands = _candidates(project)
    bad = cands[1]
    rep = {"violations": [{"type": "clearance", "items": [
        {"pos": {"x": bad["x"] + 0.01, "y": bad["y"]}}]}], "unconnected_items": []}
    monkeypatch.setattr(agent_board, "_stitch_drc", lambda *a, **k: rep)
    res = _run(project)
    assert res["dropped"] == 1 and res["vias_added"] == len(cands) - 1


@needs_kicad
def test_drop_everything_leaves_board_untouched(tmp_path, monkeypatch):
    project = _copy(FIX, tmp_path)
    before = _bytes(project)
    n = len(_ledger(project))
    rep = {"violations": [{"type": "clearance", "items": [{"pos": {"x": c["x"], "y": c["y"]}}]}
                          for c in _candidates(project)],
           "unconnected_items": []}
    monkeypatch.setattr(agent_board, "_stitch_drc", lambda *a, **k: rep)
    res = _run(project)
    assert not res["ok"] and res["dropped"] > 0
    assert _bytes(project) == before and len(_ledger(project)) == n


@needs_kicad
@pytest.mark.parametrize("how", ["nonzero", "noreport", "badreport"])
def test_drc_failure_leaves_board_untouched(tmp_path, monkeypatch, how):
    project = _copy(FIX, tmp_path)
    before = _bytes(project)
    n = len(_ledger(project))

    real_run = subprocess.run

    def fake_run(cmd, *a, **k):
        if "--version" in cmd:
            return real_run(cmd, *a, **k)
        if how == "badreport":
            with open(cmd[cmd.index("--output") + 1], "w") as fh:
                fh.write("{not json")
        return subprocess.CompletedProcess(cmd, 5 if how == "nonzero" else 0, "", "boom")

    monkeypatch.setattr(agent_board.subprocess, "run", fake_run)
    res = _run(project)
    assert not res["ok"] and "DRC" in res["error"]
    assert _bytes(project) == before and len(_ledger(project)) == n


@pytest.mark.parametrize("mode", ["grid", "edge"])
def test_refused_on_single_layer_pour(tmp_path, mode):
    project = _copy(SAMPLE, tmp_path)
    before = _bytes(project)
    n = len(_ledger(project))
    res = _run(project, mode=mode)
    assert not res["ok"] and "second layer" in res["error"]
    assert _bytes(project) == before and len(_ledger(project)) == n


def test_missing_kicad_message(tmp_path, monkeypatch):
    project = _copy(FIX, tmp_path)
    before = _bytes(project)

    def gone(*a, **k):
        raise SystemExit(4)

    monkeypatch.setattr(common, "kicad_cli", gone)
    monkeypatch.setattr(common, "kicad_python", gone)
    res = _run(project)
    assert not res["ok"]
    assert "KiCad 10" in res["error"] and "NETLOOM_KICAD_PYTHON" in res["error"]
    assert _bytes(project) == before and not _ledger(project)


def test_nonexistent_kicad_python_is_refused(tmp_path, monkeypatch):
    project = _copy(FIX, tmp_path)
    before = _bytes(project)
    monkeypatch.setenv("NETLOOM_KICAD_PYTHON", str(tmp_path / "nonexistent" / "python3"))
    res = _run(project)
    assert not res["ok"]
    assert "KiCad 10" in res["error"] and "NETLOOM_KICAD_PYTHON" in res["error"]
    assert _bytes(project) == before and not _ledger(project)


def test_old_kicad_cli_is_refused(tmp_path, monkeypatch):
    project = _copy(FIX, tmp_path)
    before = _bytes(project)
    cli = tmp_path / "kicad-cli"
    cli.write_text("#!/bin/sh\necho 9.0.8\n")
    cli.chmod(0o755)
    py = tmp_path / "py"
    py.write_text("#!/bin/sh\n")
    py.chmod(0o755)
    monkeypatch.setenv("NETLOOM_KICAD_CLI", str(cli))
    monkeypatch.setenv("NETLOOM_KICAD_PYTHON", str(py))
    res = _run(project)
    assert not res["ok"]
    assert "KiCad 10" in res["error"] and "NETLOOM_KICAD_PYTHON" in res["error"]
    assert "9.0.8" in res["error"]
    assert _bytes(project) == before and not _ledger(project)


def test_fence_mode_is_not_offered(tmp_path):
    with pytest.raises(ValueError):
        _run(_copy(FIX, tmp_path), mode="fence")


def test_scratch_copy_carries_the_custom_rules_file(tmp_path):
    project = _copy(FIX, tmp_path)
    rule = '(version 1)\n(rule "strict-hole" (constraint hole_to_hole (min 2mm)))\n'
    with open(os.path.join(project, "rc_led_zone.kicad_dru"), "w") as fh:
        fh.write(rule)
    scratch = str(tmp_path / "scratch")
    os.makedirs(scratch)
    agent_board._stitch_scratch(project, BOARD, [], scratch)
    with open(os.path.join(scratch, "rc_led_zone.kicad_dru")) as fh:
        assert fh.read() == rule

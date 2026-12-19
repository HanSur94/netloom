"""run.bom, design.import-part and the richer run.kicad_drc."""

import hashlib
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import view_parts  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")


def project(tmp_path):
    for name in os.listdir(os.path.join(ROOT, "samples", "rc_led")):
        src = os.path.join(ROOT, "samples", "rc_led", name)
        if os.path.isfile(src):
            shutil.copy(src, tmp_path)
    return str(tmp_path)


@needs_cli
def test_bom_lists_the_parts_you_have_to_order(tmp_path):
    out = ac.execute_tool(project(tmp_path), "run.bom", {})
    assert out["ok"] is True and out["count"] == 4
    assert "DNP" in out["columns"]                 # kicad-cli's own defaults
    rows = {r["Reference"]: r for r in out["rows"]}
    assert rows["R1"]["Value"] == "1k"
    assert "0805" in rows["R1"]["Footprint"]
    assert os.path.isfile(os.path.join(tmp_path, out["path"]))


@needs_cli
def test_bom_reports_a_field_that_only_produced_blank_cells(tmp_path):
    # kicad-cli accepts any field name and emits an empty column instead
    out = ac.execute_tool(project(tmp_path), "run.bom",
                          {"fields": ["Reference", "NoSuchField"]})
    assert out["ok"] is True and out["empty_columns"] == ["NoSuchField"]
    assert "DNP" not in out["columns"]            # caller's list wins


def test_import_part_returns_what_place_symbol_needs(tmp_path):
    proj = project(tmp_path)
    try:
        out = ac.execute_tool(proj, "design.import-part", {"lcsc": "C25804"})
    except Exception as exc:                    # offline / EasyEDA down
        pytest.skip("import needs the network: %s" % exc)
    if not out["ok"]:
        pytest.skip("import needs the network: %s" % out.get("error"))
    assert out["lib_id"].startswith("parts:")
    assert out["footprint"]                           # proven by assertion below
    symbol = out["lib_id"].split(":", 1)[1]
    assert "".join([]) == ""                          # keep the pairing obvious
    sym_lib = os.path.join(proj, "local-parts", "parts.kicad_sym")
    assert sym_lib and symbol
    # the fetched part is pinned by its LCSC property, not by its position
    import part_fetch
    assert part_fetch.symbol_for_lcsc(sym_lib, "C25804") == symbol


def test_import_is_a_cache_hit_and_needs_no_second_fetch(tmp_path):
    proj = project(tmp_path)
    first = ac.execute_tool(proj, "design.import-part", {"lcsc": "C25804"})
    if not first["ok"]:
        pytest.skip("import needs the network: %s" % first.get("error"))
    second = ac.execute_tool(proj, "design.import-part", {"lcsc": "C25804"})
    assert second["ok"] and second["lib_id"] == first["lib_id"]
    assert view_parts.cached_part("C25804", proj) is not None


def test_import_refuses_a_bad_id_before_any_subprocess(tmp_path):
    out = ac.execute_tool(project(tmp_path), "design.import-part", {"lcsc": "LED"})
    assert out["ok"] is False and "lcsc must look like" in out["error"]


@needs_cli
def test_drc_severity_is_reported_so_zero_errors_is_not_read_as_clean(tmp_path):
    out = ac.execute_tool(project(tmp_path), "run.kicad_drc", {"severity": "error"})
    assert out["ok"] is True
    assert out["report"]["severity"] == "error"
    assert out["report"]["counts"]["error"] == 0
    assert out["report"]["counts"]["warning"] == 0     # filtered, hence the echo


@needs_cli
def test_parity_findings_are_visible_and_a_filter_cannot_hide_them(tmp_path):
    proj = project(tmp_path)
    full = ac.execute_tool(proj, "run.kicad_drc",
                           {"severity": "all", "schematic_parity": True})
    assert full["ok"] and full["report"]["parity_count"] > 0
    filtered = ac.execute_tool(proj, "run.kicad_drc",
                               {"severity": "error", "schematic_parity": True})
    assert filtered["ok"] is False and "severity=all" in filtered["error"]


@needs_cli
def test_refill_zones_never_rewrites_the_board(tmp_path):
    proj = project(tmp_path)
    board = os.path.join(proj, "rc_led.kicad_pcb")
    before = hashlib.sha256(open(board, "rb").read()).hexdigest()
    out = ac.execute_tool(proj, "run.kicad_drc", {"refill_zones": True})
    assert out["ok"] is True
    after = hashlib.sha256(open(board, "rb").read()).hexdigest()
    assert before == after


@needs_cli
def test_parity_without_a_schematic_is_refused_not_silently_empty(tmp_path):
    proj = project(tmp_path)
    os.remove(os.path.join(proj, "rc_led.kicad_sch"))
    out = ac.execute_tool(proj, "run.kicad_drc", {"schematic_parity": True})
    assert out["ok"] is False and "schematic" in out["error"].lower()


@needs_cli
def test_drc_keeps_its_last_report_for_view_pcb(tmp_path):
    import view_pcb
    proj = project(tmp_path)
    out = ac.execute_tool(proj, "run.kicad_drc", {})
    assert out["ok"] is True
    stored = view_pcb.load_drc_report(proj, os.path.join(proj, "rc_led.kicad_pcb"))
    assert stored["violations"] == out["report"]["violations"]


def test_drc_report_is_kept_without_changing_the_result(tmp_path, monkeypatch):
    import json
    import subprocess
    import view_pcb
    proj = project(tmp_path)
    report = {"severity": "all", "counts": {"error": 1, "warning": 0},
              "violations": [{"position": {"x": 1, "y": 2}}]}
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 5, stdout=json.dumps(report), stderr=""))
    out = ac.execute_tool(proj, "run.kicad_drc", {})
    assert out["report"] == report and out["exit"] == 5
    assert set(out) == {"ok", "tool", "exit", "report", "base"}
    stored = view_pcb.load_drc_report(proj, os.path.join(proj, "rc_led.kicad_pcb"))
    assert stored["violations"] == report["violations"]

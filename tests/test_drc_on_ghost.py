"""Checks that can see the ghost queue (pending_ghosts)."""

import hashlib
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")
pytestmark = needs_cli


def project(tmp_path, sample="rc_led"):
    for name in os.listdir(os.path.join(ROOT, "samples", sample)):
        src = os.path.join(ROOT, "samples", sample, name)
        if os.path.isfile(src):
            shutil.copy(src, tmp_path)
    return str(tmp_path), os.path.join(str(tmp_path), sample + ".kicad_pcb")


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def test_a_staged_track_shows_up_only_in_the_staged_check(tmp_path):
    proj, board = project(tmp_path)
    plain = ac.execute_tool(proj, "run.kicad_drc", {})
    assert plain["base"] == "disk" and plain["report"]["counts"] == {"error": 0,
                                                                   "warning": 0}

    staged_edit = ac.execute_tool(proj, "model.pcb.add-track",
                                  {"points": [[26.0, 26.0], [36.0, 26.0]]})
    ghost = staged_edit["pending"]
    assert ac.execute_tool(proj, "run.kicad_drc", {})["report"]["counts"] == \
        {"error": 0, "warning": 0}                 # the disk board is unchanged

    out = ac.execute_tool(proj, "run.kicad_drc", {"pending_ghosts": True})
    assert out["base"] == "staged" and out["included_ghosts"] == [ghost]
    total = sum(out["report"]["counts"].values())
    assert total > 0                              # the consequence is visible


def test_the_real_board_is_never_written_and_nothing_leaks(tmp_path):
    proj, board = project(tmp_path)
    before = sha(board)
    ac.execute_tool(proj, "model.pcb.add-track",
                    {"points": [[26.0, 26.0], [36.0, 26.0]]})
    ac.execute_tool(proj, "run.kicad_drc", {"pending_ghosts": True})
    assert sha(board) == before
    assert not [d for d in os.listdir(os.path.join(proj, ".netloom")) if d.startswith(ac.SANDBOX_PREFIX)]
    assert not [k for k in ev._MODEL_CACHE if "check-" in k]


def test_an_empty_queue_reports_disk(tmp_path):
    proj, _ = project(tmp_path)
    out = ac.execute_tool(proj, "run.kicad_drc", {"pending_ghosts": True})
    assert out["base"] == "disk" and out["included_ghosts"] == []
    assert out["report"]["counts"] == ac.execute_tool(proj, "run.kicad_drc",
                                                      {})["report"]["counts"]


def test_a_ghost_for_another_file_is_skipped_not_applied(tmp_path):
    proj, _ = project(tmp_path)
    sch = os.path.join(proj, "rc_led.kicad_sch")
    ghost = ac.execute_tool(proj, "model.sch.add-label",
                            {"text": "TEST", "at": [20.0, 20.0]})["pending"]
    out = ac.execute_tool(proj, "run.kicad_drc", {"pending_ghosts": True})
    assert out["included_ghosts"] == []
    assert out["skipped_ghosts"] == [{"id": ghost, "why": "other file: rc_led.kicad_sch"}]
    assert os.path.isfile(sch)


def test_an_absolute_ghost_path_is_refused(tmp_path):
    proj, _ = project(tmp_path)
    ev._write_ghosts(proj, [{"id": "0badf00d", "ts": "x", "kind": "pcb",
                             "file": "/etc/passwd", "op": "add-track",
                             "args": {"points": [[0, 0], [1, 0]]},
                             "class": "small", "reason": "", "ghost": {},
                             "status": "pending"}])
    out = ac.execute_tool(proj, "run.kicad_drc", {"pending_ghosts": True})
    assert out["included_ghosts"] == []
    assert out["skipped_ghosts"][0]["id"] == "0badf00d"
    assert "absolute" in out["skipped_ghosts"][0]["why"]


def test_erc_in_the_sandbox_needs_no_library_tables(tmp_path):
    """Copying sym-lib-table/fp-lib-table is what stops phantom library errors."""
    proj, _ = project(tmp_path)
    plain = ac.execute_tool(proj, "run.kicad_erc", {})
    staged = ac.execute_tool(proj, "run.kicad_erc", {"pending_ghosts": True})
    assert staged["ok"] is True
    assert staged["report"]["counts"] == plain["report"]["counts"]

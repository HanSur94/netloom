"""Keep the test run's temp files out of the system temp folder.

On import (before any test module is collected) this creates one fresh run folder inside the
real temp folder and points TMPDIR, TEMP, TMP and tempfile.tempdir at it. Everything created
through tempfile, tmp_path (pytest's basetemp lives below it) and subprocesses (they inherit the
environment) ends up there. At the end of the run the folder is removed and the original values
are restored.

With pytest-xdist the controller creates the run folder; workers import this file with the
controller's redirect already in their environment and simply keep using that folder (a nested
per-worker folder would put tmp_path, which pytest bases on the controller, outside
tempfile.gettempdir()). The controller removes it when the run ends.

Leak guard: the entries of the real temp folder are snapshotted at start and compared at the end
(controller / plain runs only). The system temp folder is shared: unrelated processes and CI jobs
of other checkouts write there while the suite runs. So a new entry only fails the run when this
run created it. An audit hook (sys.addaudithook, installed in the controller and in every xdist
worker) records each entry that the test process creates directly in the real temp folder
(open for writing/creating, os.mkdir, os.rename/replace, symlink/link, shutil copies, tempfile
mkdtemp/mkstemp). Workers hand their records to the controller through a file in the run
folder. At the end:
- new entries recorded by the hook are leaks of this run: they are listed on stderr and fail the
  run (exit status 1). TEMP_GUARD_STRICT=0 turns that into a report only.
- other new entries come from foreign processes. They are listed on stderr as "not from this
  run" and never change the exit status. Child processes of a test inherit the redirected TMPDIR;
  if one of them bypasses it with a hard-coded path, its entry also lands in this group.

Skip the tests that need a KiCad install when there is none (CI's `python` job has no KiCad).

These tests call kicad-cli or read the KiCad symbol/footprint libraries without a guard of their own.
They are listed here, by file and test name, so they skip with a reason instead of failing; where a
test carries its own skipif it needs no entry. A machine with KiCad runs them all.
"""
import os
import shutil
import socketserver
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The test servers run serve_forever() with the default poll of 0.5 s, so every shutdown() in a
# fixture's teardown waited up to half a second; across the suite that was a minute of CI time.
# A call that names its own poll_interval (netloom.py's server) keeps it.
_serve_forever = socketserver.BaseServer.serve_forever


def _serve_forever_fast(self, poll_interval=0.05):
    return _serve_forever(self, poll_interval)


socketserver.BaseServer.serve_forever = _serve_forever_fast
_ENV_KEYS = ("TMPDIR", "TEMP", "TMP")

_original_env = {k: os.environ.get(k) for k in _ENV_KEYS}
_original_tempdir = tempfile.tempdir
_is_worker = "PYTEST_XDIST_WORKER" in os.environ
# Workers inherit the controller's redirect, so the controller hands them the real temp folder.
_REAL_TMP_KEY = "NETLOOM_PYTEST_REAL_TMP"
_real_tmp = Path(os.environ[_REAL_TMP_KEY] if _is_worker and _REAL_TMP_KEY in os.environ
                 else tempfile.gettempdir())
# Only the controller compares; workers just record what they create.
_snapshot = frozenset() if _is_worker else frozenset(p.name for p in _real_tmp.iterdir())
_run_dir = None
_created = set()
_watch = tuple({str(_real_tmp), os.path.realpath(_real_tmp)})
_WRITE_EVENTS = {"os.mkdir": (0,), "os.rename": (1,), "os.replace": (1,), "os.symlink": (1,),
                 "os.link": (1,), "shutil.copyfile": (1,), "shutil.copytree": (1,),
                 "tempfile.mkdtemp": (0,), "tempfile.mkstemp": (0,)}


def _record(path):
    if isinstance(path, bytes):
        path = os.fsdecode(path)
    if not isinstance(path, (str, os.PathLike)):
        return
    path = os.path.abspath(os.fspath(path))
    for root in _watch:
        if path.startswith(root + os.sep):
            name = path[len(root) + 1:].split(os.sep, 1)[0]
            if name:
                _created.add(name)
            return


def _audit(event, args):
    if event == "open":
        path, mode, flags = args
        if (mode and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & os.O_CREAT):
            _record(path)
    elif event in _WRITE_EVENTS:
        for i in _WRITE_EVENTS[event]:
            _record(args[i])


sys.addaudithook(_audit)

if not _is_worker:
    _run_dir = Path(tempfile.mkdtemp(prefix="netloom-pytest-run-", dir=_real_tmp)).resolve()
    for _k in _ENV_KEYS:
        os.environ[_k] = str(_run_dir)
    os.environ[_REAL_TMP_KEY] = str(_real_tmp)
    tempfile.tempdir = str(_run_dir)


def _created_by_run():
    """Names recorded by the audit hook in this process and in the xdist workers."""
    names = set(_created)
    for f in (_run_dir.glob(".temp-guard-*.txt") if _run_dir else ()):
        names.update(n for n in f.read_text().splitlines() if n)
    return names


def _cleanup():
    global _run_dir
    if _run_dir is None:
        return
    shutil.rmtree(_run_dir, ignore_errors=True)
    _run_dir = None
    for k, v in _original_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    tempfile.tempdir = _original_tempdir
    os.environ.pop(_REAL_TMP_KEY, None)


def _new_entries():
    return sorted(p.name for p in _real_tmp.iterdir() if p.name not in _snapshot)


def _entries(names, limit=None):
    shown = ", ".join(names[:limit]) + (f", ... ({len(names) - limit} more)" if limit and len(names) > limit else "")
    return f"{len(names)} new entr{'y' if len(names) == 1 else 'ies'} in {_real_tmp}: {shown}"


def pytest_sessionfinish(session, exitstatus):
    if _is_worker:
        # Hand this worker's records to the controller, which ends the session after all workers.
        if _created:
            worker = os.environ["PYTEST_XDIST_WORKER"]
            Path(tempfile.gettempdir(), f".temp-guard-{worker}.txt").write_text("\n".join(sorted(_created)))
        return
    created = _created_by_run()
    # Remove the run folder first so its own contents are never reported as leaks.
    _cleanup()
    new = _new_entries()
    leaked = [n for n in new if n in created]
    foreign = [n for n in new if n not in created]
    if foreign:
        print(f"\ntemp guard: not from this run, ignored: {_entries(foreign, limit=20)}", file=sys.stderr)
    if not leaked:
        return
    print(f"\ntemp guard: leaked by this run outside the run folder: {_entries(leaked)}", file=sys.stderr)
    if os.environ.get("TEMP_GUARD_STRICT") != "0":
        session.exitstatus = 1
    else:
        print("temp guard: TEMP_GUARD_STRICT=0, leak reported only", file=sys.stderr)


def pytest_unconfigure(config):
    _cleanup()


_APP = "/Applications/KiCad/KiCad.app/Contents"


def _have_kicad():
    cli = os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli") or os.path.join(_APP, "MacOS", "kicad-cli")
    syms = os.environ.get("KICAD10_SYMBOL_DIR") or os.path.join(_APP, "SharedSupport", "symbols")
    return os.path.isfile(cli) and os.path.isdir(syms)


NEEDS_KICAD = {
    "test_agent_apply_mode.py": {"test_native_turn_in_all_mode_leaves_empty_queue"},
    "test_agent_bom_import_drc.py": {
        "test_bom_lists_the_parts_you_have_to_order",
        "test_bom_reports_a_field_that_only_produced_blank_cells",
        "test_drc_severity_is_reported_so_zero_errors_is_not_read_as_clean",
        "test_parity_findings_are_visible_and_a_filter_cannot_hide_them",
        "test_refill_zones_never_rewrites_the_board",
    },
    "test_agent_core.py": {"test_search_parts_hits_the_local_kicad_library"},
    "test_agent_write_attribution.py": {"test_place_symbol_is_the_agents", "test_board_writes_are_the_agents"},
    "test_audit_fixes.py": {"test_the_sim_pane_gets_a_real_netlist"},
    "test_board_create.py": {
        "test_preview_names_the_target_and_writes_nothing",
        "test_create_matches_update_on_the_template_board",
        "test_create_lists_the_board_and_one_undo_entry_round_trips",
        "test_created_board_has_a_user_version_in_the_history",
        "test_preview_reports_symbols_without_a_usable_footprint",
        "test_other_boards_are_left_to_the_update",
        "test_build_new_board_is_pure",
    },
    "test_drc_on_ghost.py": {
        "test_a_staged_track_shows_up_only_in_the_staged_check",
        "test_an_empty_queue_reports_disk",
        "test_erc_in_the_sandbox_needs_no_library_tables",
    },
    "test_mcp_server.py": {
        "test_render_writes_viewable_svgs",
        "test_spice_netlist_is_exported_and_says_what_is_missing",
        "test_fab_package_has_copper_drill_and_a_zip",
    },
    "test_mounting_holes.py": {"test_holes_survive_update_pcb_with_delete_extra"},
    "test_pcb_edit.py": {"test_cli_roundtrip", "test_cleanup_loops_fixture", "test_drc_roundtrip"},
    "test_pcb_model.py": {"test_validation_hooks"},
    "test_phase6_schematic.py": {
        "test_a_section_from_the_selection_lists_its_members_in_the_document",
        "test_the_title_sits_where_it_was_asked_to",
        "test_a_quick_placed_part_takes_its_default_value",
    },
    "test_sch_autoconnect.py": {"test_power_symbols_point_down_or_up_and_stub_when_the_pin_faces_elsewhere"},
    "test_sch_model.py": {"test_validation_hooks"},
    "test_sim_schematic.py": {
        "test_set_fields_edit_add_remove_and_undo_is_byte_identical",
        "test_set_fields_validation",
        "test_new_schematic_validation",
    },
    "test_view_api_v1.py": {"test_refill_is_a_barrier"},
    "test_view_export.py": {"test_export_uses_resolved_model_paths"},
    "test_agent_review_staging.py": {
        "test_a_part_placed_twice_is_refused_and_stays_staged",
        "test_a_turn_of_placed_parts_and_edits_applies_in_one_go",
        "test_apply_all",
        "test_apply_place_symbol_writes_as_agent",
        "test_apply_update_pcb_as_agent",
        "test_board_writer_dismiss_and_stale",
        "test_board_writer_staged_and_applied",
        "test_board_writers_apply_all",
        "test_dismiss_leaves_disk",
        "test_drc_sandbox_skips_staged_writes",
        "test_other_modes_write_immediately",
        "test_place_symbol_is_staged_with_a_ghost",
        "test_stale_when_file_changed",
        "test_update_pcb_preview_is_not_staged",
    },
    "test_firmware_run_build.py": {
        "test_run_length_is_written_to_the_test_script",
        "test_unknown_or_ground_net_is_rejected",
    },
    "test_kicad_autoroute.py": {
        "test_a_fully_routed_board_gets_no_extra_copper",
    },
}


def pytest_collection_modifyitems(config, items):
    if _have_kicad():
        return
    skip = pytest.mark.skip(reason="KiCad (kicad-cli and its libraries) not installed")
    for item in items:
        if item.originalname in NEEDS_KICAD.get(os.path.basename(str(item.fspath)), ()):
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _never_run_the_real_claude_cli(monkeypatch):
    """No test may execute the developer's real `claude`: `claude auth status` rewrites ~/.claude.json.

    A test that needs a claude CLI sets NETLOOM_CLAUDE_CLI to its own fake, which overrides this.
    """
    monkeypatch.setenv("NETLOOM_CLAUDE_CLI", os.path.join(ROOT, "no-such-claude-cli"))


@pytest.fixture(autouse=True)
def _pinned_web_settings(monkeypatch, tmp_path_factory):
    """The agent's tool list depends on the Web access settings, so every test starts from the
    same ones: web access on, Brave with a key (both web tools offered). A test that needs another
    state sets NETLOOM_SETTINGS_PATH itself or writes through settings_store."""
    import json
    file = tmp_path_factory.mktemp("settings") / "settings.json"
    web = {"enabled": True, "search_provider": "brave", "search_key": "test-brave-key"}
    file.write_text(json.dumps({"agent": {"web": web}}))
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(file))
    monkeypatch.delenv("NETLOOM_SEARCH_API_KEY", raising=False)

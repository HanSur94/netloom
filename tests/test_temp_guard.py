"""Temp redirect (tests/conftest.py) and the guard that detects temp leaks.

Each scenario runs an *inner* pytest session in a subprocess. The inner session gets a copy of
tests/conftest.py and a sandbox directory standing in for the "real" system temp folder
(TMPDIR/TEMP/TMP point at it), so the outer suite never touches the real one and stays green.

Scoping of the guard: conftest.py takes a snapshot of the real temp folder at run start and
compares it at run end. A new entry that the run's test processes (controller or xdist worker)
created fails the run by default; TEMP_GUARD_STRICT=0 opts out (report only). A new entry made by
a foreign process (the shared machine's other runs) is reported but never fails the run.
"""
import importlib.util
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

CONFTEST = Path(__file__).with_name("conftest.py")

PROBE = textwrap.dedent('''
    import json, os, tempfile, pytest

    @pytest.hookimpl(trylast=True)
    def pytest_unconfigure(config):
        if hasattr(config, "workerinput"):
            return
        with open(os.environ["PROBE_OUT"], "w") as f:
            json.dump({"TMPDIR": os.environ.get("TMPDIR"), "TEMP": os.environ.get("TEMP"),
                       "TMP": os.environ.get("TMP"), "tempdir": tempfile.tempdir}, f)
''')


def run_inner(tmp_path, test_source, extra_args=(), strict=True):
    work = tmp_path / "inner"
    sandbox = tmp_path / "real_tmp"
    work.mkdir()
    sandbox.mkdir()
    (work / "conftest.py").write_text(CONFTEST.read_text())
    (work / "probe.py").write_text(PROBE)
    (work / "test_inner.py").write_text(textwrap.dedent(test_source))
    out = tmp_path / "probe.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "TEMP_GUARD"))}
    for key in ("TMPDIR", "TEMP", "TMP"):
        env[key] = str(sandbox)
    env.update(PROBE_OUT=str(out), LEAK_DIR=str(sandbox), PYTHONPATH=str(work))
    if not strict:
        env["TEMP_GUARD_STRICT"] = "0"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "probe", *extra_args],
        cwd=work, env=env, capture_output=True, text=True, timeout=120)
    probe = json.loads(out.read_text()) if out.exists() else None
    return proc, sandbox, probe


CLEAN_TEST = '''
    import os, subprocess, sys, tempfile

    IMPORT_TIME_DIR = tempfile.mkdtemp()

    def below(path, base):
        return os.path.realpath(path).startswith(os.path.realpath(base) + os.sep)

    def test_inside_run_folder():
        assert below(tempfile.gettempdir(), os.environ["LEAK_DIR"])

    def test_import_time_dir_below_run_folder():
        assert below(IMPORT_TIME_DIR, tempfile.gettempdir())

    def test_subprocess_sees_run_folder():
        out = subprocess.run([sys.executable, "-c", "import tempfile;print(tempfile.gettempdir())"],
                             capture_output=True, text=True).stdout.strip()
        assert os.path.realpath(out) == os.path.realpath(tempfile.gettempdir())

    def test_tmp_path_below_run_folder(tmp_path):
        assert below(tmp_path, tempfile.gettempdir())
'''


def test_run_is_redirected_and_cleaned_up(tmp_path):
    proc, sandbox, probe = run_inner(tmp_path, CLEAN_TEST)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert list(sandbox.iterdir()) == []  # run folder removed, nothing leaked
    assert probe["TMPDIR"] == probe["TEMP"] == probe["TMP"] == str(sandbox)
    assert probe["tempdir"] in (None, str(sandbox))


def test_guard_passes_without_leak(tmp_path):
    proc, _, _ = run_inner(tmp_path, "def test_nothing():\n    pass\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr


LEAK_TEST = '''
    import os
    def test_leak():
        os.mkdir(os.path.join(os.environ["LEAK_DIR"], "{name}"))
'''


def test_guard_fails_and_names_leaked_entry(tmp_path):
    proc, sandbox, _ = run_inner(tmp_path, LEAK_TEST.replace("{name}", "leaked-by-test-xyz"), strict=True)
    assert proc.returncode != 0
    assert "leaked-by-test-xyz" in proc.stdout + proc.stderr
    assert [p.name for p in sandbox.iterdir()] == ["leaked-by-test-xyz"]  # removed with outer tmp_path


def test_leak_is_only_reported_when_opted_out(tmp_path):
    proc, _, _ = run_inner(tmp_path, LEAK_TEST.replace("{name}", "leaked-default"), strict=False)
    assert proc.returncode == 0
    assert "1 passed" in proc.stdout
    assert "leaked-default" in proc.stdout + proc.stderr


def test_leak_fails_by_default(tmp_path):
    proc, _, _ = run_inner(tmp_path, LEAK_TEST.replace("{name}", "leaked-strict"))
    assert proc.returncode == 1


FILE_LEAK_TEST = '''
    import os
    def test_leak():
        with open(os.path.join(os.environ["LEAK_DIR"], "leaked-file.txt"), "w") as f:
            f.write("x")
'''


def test_leaked_file_fails(tmp_path):
    proc, _, _ = run_inner(tmp_path, FILE_LEAK_TEST)
    assert proc.returncode == 1
    assert "leaked-file.txt" in proc.stderr


FOREIGN_TEST = '''
    import os, subprocess, sys
    def test_foreign_process_writes_to_real_temp():
        # Stands in for another run on the same machine: a process outside this test process
        # creates an entry in the shared temp folder while the suite runs.
        subprocess.run([sys.executable, "-c", "import os, sys; os.mkdir(sys.argv[1])",
                        os.path.join(os.environ["LEAK_DIR"], "foreign-entry")], check=True)
'''


def test_foreign_entry_is_reported_but_does_not_fail(tmp_path):
    proc, sandbox, _ = run_inner(tmp_path, FOREIGN_TEST)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "not from this run" in proc.stderr and "foreign-entry" in proc.stderr
    assert "leaked by this run" not in proc.stderr
    assert [p.name for p in sandbox.iterdir()] == ["foreign-entry"]


@pytest.mark.skipif(importlib.util.find_spec("xdist") is None, reason="pytest-xdist not installed")
def test_xdist_worker_leak_fails(tmp_path):
    proc, _, _ = run_inner(tmp_path, LEAK_TEST.replace("{name}", "leaked-by-worker"), extra_args=("-n", "2"))
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "leaked by this run" in proc.stderr and "leaked-by-worker" in proc.stderr


@pytest.mark.skipif(importlib.util.find_spec("xdist") is None, reason="pytest-xdist not installed")
def test_xdist_workers_clean_up_and_are_not_leaks(tmp_path):
    tests = "\n".join(
        f"def test_{i}(tmp_path):\n    (tmp_path / 'f').write_text('x')\n" for i in range(16))
    proc, sandbox, _ = run_inner(tmp_path, tests, extra_args=("-n", "4"), strict=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert list(sandbox.iterdir()) == []


def test_pytest_ini_retention_values(pytestconfig):
    assert pytestconfig.getini("tmp_path_retention_policy") == "failed"
    assert str(pytestconfig.getini("tmp_path_retention_count")) == "3"

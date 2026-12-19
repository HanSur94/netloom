"""Stored simulation results are runtime output and must never land in git,
wherever the server ran (repo root, web/, a sample project)."""
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], capture_output=True, text=True)


pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or _git("rev-parse", "--git-dir").returncode != 0,
    reason="needs a git checkout",
)


@pytest.mark.parametrize("path", [
    ".netloom/sim-results/sr-0123456789ab.json",
    "web/.netloom/sim-results/sr-0123456789ab.json",
    "some/project/.netloom/sim-results/sr-0123456789ab.json",
])
def test_sim_results_are_ignored_at_any_depth(path):
    res = _git("check-ignore", "--no-index", "-q", path)
    assert res.returncode == 0, path + " is not ignored"


def test_no_sim_results_are_tracked():
    tracked = _git("ls-files").stdout.splitlines()
    # only files still present count: a deletion not yet staged is the fix
    leaked = [p for p in tracked
              if ".netloom/sim-results/" in p and os.path.exists(os.path.join(ROOT, p))]
    assert leaked == []

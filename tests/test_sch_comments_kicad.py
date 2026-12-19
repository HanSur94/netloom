"""Comment carriers survive a kicad-cli rewrite of the schematic."""

import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from netloomcore.schematic import document  # noqa: E402

# Not under samples/: the sample-wide tests expect comment-free schematics there.
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "comments", "commented.kicad_sch")


def test_fixture_has_open_and_resolved_comment():
    doc, _ = document.load_document(FIXTURE)
    open_c, done = doc["comments"]
    assert open_c["resolved"] is False and len(open_c["thread"]) == 1
    assert done["resolved"] is True and len(done["thread"]) > 1
    assert doc["texts"] == []


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not in PATH")
def test_comments_survive_kicad_cli_rewrite(tmp_path):
    before, _ = document.load_document(FIXTURE)
    copy = str(tmp_path / "commented.kicad_sch")
    shutil.copy(FIXTURE, copy)
    run = subprocess.run(["kicad-cli", "sch", "upgrade", "--force", copy],
                         capture_output=True, text=True)
    if run.returncode != 0 and "Unknown" in run.stderr + run.stdout:
        pytest.skip("kicad-cli has no 'sch upgrade'")
    assert run.returncode == 0, run.stdout + run.stderr
    with open(FIXTURE) as a, open(copy) as b:
        assert a.read() != b.read(), "kicad-cli did not rewrite the file"
    after, _ = document.load_document(copy)
    assert after["comments"] == before["comments"]
    assert after["texts"] == []

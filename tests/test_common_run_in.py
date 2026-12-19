"""common.run_in starts the snippet from a folder of its own.

Python puts the script's folder first on sys.path. A snippet written straight
into a crowded temp folder (hundreds of thousands of entries on a busy runner)
makes every import scan that folder: `import pcbnew` then took 60-80 s instead
of 0.2 s and the autoroute tests timed out.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts", "netloom"))

import common  # noqa: E402

PROBE = r'''
import json, os, sys
print(json.dumps({"dir": sys.path[0], "entries": os.listdir(sys.path[0]),
                  "file": os.path.abspath(__file__), "args": sys.argv[1:]}))
'''


def test_the_snippet_runs_alone_in_its_folder_with_its_args(tmp_path, monkeypatch):
    monkeypatch.setattr(common.tempfile, "tempdir", str(tmp_path))
    for i in range(50):                      # a crowded temp folder
        (tmp_path / ("crowd%d.py" % i)).write_text("")
    proc = common.run_in(sys.executable, PROBE, args=["a", 2])
    assert proc.returncode == 0, proc.stderr
    seen = json.loads(proc.stdout)
    assert seen["dir"] != str(tmp_path)
    assert seen["entries"] == [os.path.basename(seen["file"])]
    assert seen["args"] == ["a", "2"]


def test_the_snippet_folder_is_removed_afterwards(tmp_path, monkeypatch):
    monkeypatch.setattr(common.tempfile, "tempdir", str(tmp_path))
    proc = common.run_in(sys.executable, PROBE)
    assert proc.returncode == 0, proc.stderr
    assert os.listdir(tmp_path) == []

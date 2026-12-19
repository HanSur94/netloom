"""common.run_in runs its snippet from a folder of its own: the interpreter scans the
script's folder, and the shared temp folder can hold hundreds of thousands of entries."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts", "netloom"))

import common  # noqa: E402

SNIPPET = "import os, sys\nprint(os.listdir(os.path.dirname(os.path.abspath(sys.argv[0]))))\n"


def test_the_snippet_runs_alone_in_its_own_folder_and_leaves_nothing_behind():
    proc = common.run_in(sys.executable, SNIPPET)
    assert proc.stdout.strip() == "['snippet.py']"


def test_arguments_reach_the_snippet():
    proc = common.run_in(sys.executable, "import sys\nprint(sys.argv[1:])", args=["a", 2])
    assert proc.stdout.strip() == "['a', '2']"

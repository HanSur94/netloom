#!/usr/bin/env python3
"""kicad_python - thin wrapper around KiCad's bundled Python (pcbnew API).

Usage:
  kicad_python.py --check                  print interpreter path
  kicad_python.py run FILE.py [args...]    execute FILE.py under it
  kicad_python.py run - [args...]          execute stdin

The interpreter defaults to KiCad's bundled python3 on macOS
(NETLOOM_KICAD_PYTHON overrides); when it is missing this exits 4 with a
'not found' message ('KiCad python not available'). Scripts should print one
JSON object on stdout; KiCad may emit a benign wxApp assert on stderr -
ignore it.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "--check":
        print(common.kicad_python())
        return common.EXIT_OK
    if len(argv) >= 2 and argv[0] == "run":
        interp = common.kicad_python()
        code = sys.stdin.read() if argv[1] == "-" else open(argv[1]).read()
        proc = common.run_in(interp, code, args=argv[2:])
        sys.stdout.write(proc.stdout or "")
        sys.stderr.write(proc.stderr or "")
        return proc.returncode
    common.error("usage", "usage: kicad_python.py --check | run FILE|- [args...]")


if __name__ == "__main__":
    sys.exit(main())

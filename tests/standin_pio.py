#!/usr/bin/env python3
"""A stand-in for PlatformIO's `pio` in tests. Understands `run -d <dir>`: it
writes <dir>/.pio/build/<env>/firmware.elf, where <env> is the first
[env:<name>] of <dir>/platformio.ini. Steered by environment variables:

  STANDIN_LOG       file that receives the argv and cwd of every call as JSON lines
  STANDIN_MODE      ok (default) | errors (compiler errors on stderr, exit 1) |
                    fail (plain message, exit 2) | no-elf (exit 0, writes nothing) |
                    hang (sleeps)
  STANDIN_ERRORS    number of compiler error lines in errors mode (default 2)
"""
import json
import os
import re
import sys
import time


def main():
    argv = sys.argv[1:]
    log = os.environ.get("STANDIN_LOG")
    if log:
        with open(log, "a") as fh:
            fh.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")
    if argv[:1] != ["run"] or "-d" not in argv or argv.index("-d") + 1 >= len(argv):
        sys.stderr.write("usage: pio run -d <project dir>\n")
        return 2
    mode = os.environ.get("STANDIN_MODE", "ok")
    if mode == "hang":
        time.sleep(600)
        return 0
    if mode == "fail":
        sys.stderr.write("Error: Could not find the package\n")
        return 2
    if mode == "errors":
        for i in range(int(os.environ.get("STANDIN_ERRORS", "2"))):
            sys.stderr.write("src/main.cpp:%d:5: error: 'foo%d' was not declared in this scope\n"
                             % (10 + i, i))
        sys.stderr.write("*** [.pio/build/x/src/main.cpp.o] Error 1\n")
        return 1
    if mode == "no-elf":
        return 0
    project = argv[argv.index("-d") + 1]
    with open(os.path.join(project, "platformio.ini"), encoding="utf-8") as fh:
        env = re.search(r"^\[env:([^\]]+)\]", fh.read(), re.M).group(1)
    out = os.path.join(project, ".pio", "build", env)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "firmware.elf"), "wb") as fh:
        fh.write(b"\x7fELF stand-in")
    print("SUCCESS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

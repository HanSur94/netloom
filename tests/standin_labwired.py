#!/usr/bin/env python3
"""A stand-in for the labwired executable in tests. Subcommands: `--version`,
`chips`, `test --script <test.yaml>`. `test` runs in the run folder and writes
result.json and uart.log there. Steered by environment variables:

  STANDIN_LOG      file that receives the argv and cwd of every call as JSON lines
  STANDIN_MODE     ok (default) | fail (stderr text, exit 3) | no-result |
                   bad-json | bad-shape | hang (starts a child, then sleeps)
  STANDIN_PIDFILE  hang mode writes the pids of itself and its child here
  STANDIN_VERSION  version text; "fail" makes --version exit 1
  STANDIN_OUTPUT   output id that gets samples (default: every id in system.yaml)

result.json shape written: {"sim_time_s", "outputs": {id: {"t", "v"}}, "notes"}.
"""
import json
import os
import re
import subprocess
import sys
import time


def main():
    argv = sys.argv[1:]
    log = os.environ.get("STANDIN_LOG")
    if log:
        with open(log, "a") as fh:
            fh.write(json.dumps({"argv": argv, "cwd": os.getcwd()}) + "\n")
    if argv[:1] == ["--version"]:
        version = os.environ.get("STANDIN_VERSION", "labwired 9.9.9")
        if version == "fail":
            sys.stderr.write("no version\n")
            return 1
        print(version)
        return 0
    if argv[:1] == ["chips"]:
        print("stm32f103  Cortex-M3")
        return 0
    if argv[:1] != ["test"] or "--script" not in argv:
        sys.stderr.write("usage: labwired test --script <file>\n")
        return 2
    mode = os.environ.get("STANDIN_MODE", "ok")
    if mode == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        with open(os.environ["STANDIN_PIDFILE"], "w") as fh:
            json.dump({"parent": os.getpid(), "child": child.pid}, fh)
        time.sleep(600)
        return 0
    with open("uart.log", "w") as fh:
        fh.write("hello from firmware\n")
    if mode == "fail":
        sys.stderr.write("simulation error: unknown peripheral at 0x4001\n")
        return 3
    if mode == "no-result":
        return 0
    if mode == "bad-json":
        open("result.json", "w").write("{not json")
        return 0
    if mode == "bad-shape":
        open("result.json", "w").write("[1, 2]")
        return 0
    ids = re.findall(r'^      "(v_[^"]+)": "adc\.', open("system.yaml").read(), re.M)
    only = os.environ.get("STANDIN_OUTPUT")
    outputs = {i: {"t": [0.0, 0.001], "v": [0.0, 1.5]} for i in ids if only in (None, i)}
    with open("result.json", "w") as fh:
        json.dump({"sim_time_s": 0.5, "outputs": outputs,
                   "notes": ["ADC sampled at the coupling step"]}, fh)
    return 0


if __name__ == "__main__":
    sys.exit(main())

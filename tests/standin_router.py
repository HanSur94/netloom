#!/usr/bin/env python3
"""A stand-in for freerouting-cli in tests: records its arguments, prints
progress lines, and writes the session file a real run produced for the
unrouted rc_led board. Steered by environment variables:

  STANDIN_LOG    file that receives the argv as JSON (and the rules file's text)
  STANDIN_SES    session file to copy to the -do path (default tests/data/rc_led_routed.ses);
                 "none" writes no session
  STANDIN_LINES  progress lines to print (default 3)
  STANDIN_SLEEP  seconds to wait after the first line (default 0)
  STANDIN_SES_FIRST  session for the first run only (a marker file next to the -do path
                 tells a repeat run); STANDIN_DSN_COPY is a folder that receives the DSN of every run
  STANDIN_EARLY  "1": write the session before waiting (a partial result exists)
  STANDIN_RC     exit code (default 0)
"""
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    argv = sys.argv[1:]
    out = argv[argv.index("-do") + 1] if "-do" in argv else None
    rules = argv[argv.index("-dr") + 1] if "-dr" in argv else None
    log = os.environ.get("STANDIN_LOG")
    if log:
        text = open(rules).read() if rules and os.path.isfile(rules) else None
        with open(log, "w") as fh:
            json.dump({"argv": argv, "rules": text, "pid": os.getpid()}, fh)
    dsn = argv[argv.index("-de") + 1] if "-de" in argv else None
    keep = os.environ.get("STANDIN_DSN_COPY")
    if keep and dsn:
        n = len([f for f in os.listdir(keep) if f.startswith("dsn-copy")])
        shutil.copyfile(dsn, os.path.join(keep, "dsn-copy%d" % n))
    first = os.environ.get("STANDIN_SES_FIRST")
    marker = (out or "") + ".ran"
    if first and not os.path.exists(marker):
        open(marker, "w").close()
        os.environ["STANDIN_SES"] = first
    ses = os.environ.get("STANDIN_SES") or os.path.join(HERE, "data", "rc_led_routed.ses")

    def write():
        if out and ses != "none":
            shutil.copyfile(ses, out)

    lines = int(os.environ.get("STANDIN_LINES", "3"))
    print("standin: pass 1 of %d" % lines, flush=True)
    if os.environ.get("STANDIN_EARLY") == "1":
        write()
    time.sleep(float(os.environ.get("STANDIN_SLEEP", "0")))
    for i in range(2, lines + 1):
        print("standin: pass %d of %d" % (i, lines), flush=True)
    write()
    return int(os.environ.get("STANDIN_RC", "0"))


if __name__ == "__main__":
    sys.exit(main())

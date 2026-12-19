#!/usr/bin/env python3
"""Stand-in for the strip, route and DRC steps of bench_route.py (no KiCad).

stub_tool.py strip BOARD | route BOARD -o OUT --json [--preset P] | drc PATH --json
Records its arguments as one JSON line in $BENCH_STUB_LOG and answers with the
recorded report <step>_<board folder name>.json from $BENCH_STUB_DIR (default:
this folder). route marks the file it writes; drc fails when that mark is missing,
so a DRC on the unrouted copy cannot pass. $BENCH_STUB_FAIL=<step>:<board> makes
that step exit 1."""
import json
import os
import shutil
import sys

MARK = "\n;; routed by stub\n"
HERE = os.path.dirname(os.path.abspath(__file__))
kind, args = sys.argv[1], sys.argv[2:]
log = os.environ.get("BENCH_STUB_LOG")
if log:
    with open(log, "a") as fh:
        fh.write(json.dumps({"step": kind, "args": args}) + "\n")
path = args[0]
name = os.path.basename(os.path.dirname(path))
if os.environ.get("BENCH_STUB_FAIL", "") == kind + ":" + name:
    print("stub %s broke" % kind, file=sys.stderr)
    sys.exit(1)
if kind == "strip":
    with open(path, "a") as fh:
        fh.write(";; stripped by stub\n")
    sys.exit(0)
report = os.path.join(os.environ.get("BENCH_STUB_DIR", HERE), "%s_%s.json" % (kind, name))
if kind == "route":
    out = args[args.index("-o") + 1]
    if os.path.abspath(out) != os.path.abspath(path):
        shutil.copy(path, out)
    with open(out, "a") as fh:
        fh.write(MARK)
elif MARK not in open(path).read():
    print("DRC on a board that was not routed", file=sys.stderr)
    sys.exit(1)
if not os.path.isfile(report):
    print("not json")
    sys.exit(0)
data = json.load(open(report))
print(json.dumps(data))
open_ends = data.get("after", {}).get("unconnected") or data.get("counts", {}).get("error")
sys.exit(5 if open_ends else 0)

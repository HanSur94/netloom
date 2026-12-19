#!/usr/bin/env python3
"""hdl_sim - simulate (or lint) Verilog with iverilog or verilator.

Usage:
  hdl_sim.py SOURCES... --testbench TB.v [--simulator iverilog|verilator]
             [--top TOP] [--json]
  hdl_sim.py SOURCES... --simulator verilator        # lint only

iverilog: `iverilog -o $S/sim.vvp <sources> <tb>` then `vvp $S/sim.vvp`
(cwd=scratch, so $dumpfile("*.vcd") lands in scratch and is reported back).
verilator: --lint-only without --testbench, else --binary --timing, running
$S/obj_dir/V<tb>.

Exit 0 means the toolchain ran; check pass_hint / stdout_tail for the
testbench verdict. rc != 0 -> exit 1 with stderr tail (fix the RTL).

--json prints: {"returncode": 0, "stdout_tail": "...", "pass_hint": "...",
                "vcd_path": "...|null"}
"""

import argparse
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common


def newest_vcd(scratch):
    vcds = glob.glob(os.path.join(scratch, "*.vcd"))
    return max(vcds, key=os.path.getmtime) if vcds else None


def pass_hint(stdout):
    for line in (stdout or "").splitlines():
        if "PASS" in line:
            return line.strip()
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="+", help="Verilog source file(s)")
    ap.add_argument("--testbench", help="testbench file")
    ap.add_argument("--simulator", choices=["iverilog", "verilator"],
                    default="iverilog")
    ap.add_argument("--top", help="top module (verilator --top-module)")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--timeout", type=int, default=120)
    a = ap.parse_args(argv)
    common.set_json(a.json)

    srcs = [common.resolve_input(s) for s in a.sources]
    tb = common.resolve_input(a.testbench) if a.testbench else None
    scratch = common.scratch("hdl-sim")
    try:
        if a.simulator == "iverilog":
            iverilog = common.find_tool("iverilog", env="NETLOOM_IVERILOG",
                                        hint="brew install icarus-verilog")
            vvp = os.path.join(os.path.dirname(iverilog), "vvp")
            if not os.path.isfile(vvp):
                vvp = common.find_tool("vvp", hint="comes with icarus-verilog")
            vvp_file = os.path.join(scratch, "sim.vvp")
            cmd = [iverilog, "-o", vvp_file] + srcs + ([tb] if tb else [])
            proc = common.run(cmd, a.timeout)
            if proc.returncode != 0:
                common.error("tool_error",
                             "iverilog compile failed (rc=%d)" % proc.returncode,
                             stderr_tail=common.tail(
                                 (proc.stdout or "") + "\n" + (proc.stderr or "")))
            out_text = proc.stdout or ""
            if tb:
                proc = common.run([vvp, vvp_file], a.timeout, cwd=scratch)
                if proc.returncode != 0:
                    common.error("tool_error",
                                 "vvp run failed (rc=%d)" % proc.returncode,
                                 stderr_tail=common.tail(
                                     (proc.stdout or "") + "\n" + (proc.stderr or "")))
                out_text = proc.stdout or ""
        else:  # verilator
            verilator = common.find_tool("verilator", env="NETLOOM_VERILATOR",
                                         hint="brew install verilator")
            if not tb:
                cmd = [verilator, "--lint-only"]
                if a.top:
                    cmd += ["--top-module", a.top]
                cmd += srcs
                proc = common.run(cmd, a.timeout)
                if proc.returncode != 0:
                    common.error("tool_error",
                                 "verilator lint failed (rc=%d)" % proc.returncode,
                                 stderr_tail=common.tail(
                                     (proc.stdout or "") + "\n" + (proc.stderr or "")))
                out_text = proc.stdout or ""
            else:
                obj = os.path.join(scratch, "obj_dir")
                cmd = [verilator, "--binary", "--timing", "--Mdir", obj]
                if a.top:
                    cmd += ["--top-module", a.top]
                cmd += srcs + [tb]
                proc = common.run(cmd, a.timeout)
                if proc.returncode != 0:
                    common.error("tool_error",
                                 "verilator build failed (rc=%d)" % proc.returncode,
                                 stderr_tail=common.tail(
                                     (proc.stdout or "") + "\n" + (proc.stderr or "")))
                binary = os.path.join(
                    obj, "V" + os.path.splitext(os.path.basename(tb))[0])
                if not os.path.isfile(binary):
                    binary = None
                    for name in sorted(os.listdir(obj)):
                        cand = os.path.join(obj, name)
                        if (name.startswith("V") and os.path.isfile(cand)
                                and os.access(cand, os.X_OK)):
                            binary = cand
                            break
                if not binary:
                    common.error("tool_error",
                                 "verilator binary not found in %s" % obj)
                proc = common.run([binary], a.timeout, cwd=scratch)
                if proc.returncode != 0:
                    common.error("tool_error",
                                 "verilator sim failed (rc=%d)" % proc.returncode,
                                 stderr_tail=common.tail(
                                     (proc.stdout or "") + "\n" + (proc.stderr or "")))
                out_text = proc.stdout or ""

        payload = {"returncode": 0,
                   "stdout_tail": common.tail(out_text),
                   "pass_hint": pass_hint(out_text),
                   "vcd_path": newest_vcd(scratch)}
        common.emit(payload, a.json, payload["pass_hint"] or "sim ran (no PASS line)")
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

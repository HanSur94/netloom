#!/usr/bin/env python3
"""skidl_build - run a SKiDL script and return the generated netlist.

Usage:
  skidl_build.py SCRIPT.py [-o OUT_DIR] [--timeout 120] [--json]

The script runs with cwd = scratch under $NETLOOM_PYTHON (default
~/.venvs/eda/bin/python) with KICAD10_SYMBOL_DIR set; it is expected to call
generate_netlist(file_="...net"). The newest *.net in scratch is returned
(copied into -o OUT_DIR when given). ERC counts are parsed from SKiDL's
'INFO: N errors found' / 'N warnings found' lines.

Exit codes: 0 ok | 1 tool error | 2 usage | 3 timeout | 4 NETLOOM_PYTHON or
            KICAD10_SYMBOL_DIR missing

--json prints: {"netlist_path": "...", "erc": {"errors": N, "warnings": N},
                "stdout_tail": "..."}
"""

import argparse
import glob
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

def erc_counts(*texts):
    """Return (errors, warnings); prefer the netlist-generation pass, fall
    back to the ERC() pass, else (0, 0)."""
    text = "\n".join(t or "" for t in texts)

    def pair(scope):
        m_err = re.search(r"(\d+)\s+errors?\s+found\s+" + scope, text)
        m_warn = re.search(r"(\d+)\s+warnings?\s+found\s+" + scope, text)
        if m_err or m_warn:
            return (int(m_err.group(1)) if m_err else 0,
                    int(m_warn.group(1)) if m_warn else 0)
        return None

    return (pair("while generating netlist")
            or pair("while running ERC") or (0, 0))


def newest_net(scratch):
    nets = glob.glob(os.path.join(scratch, "*.net"))
    return max(nets, key=os.path.getmtime) if nets else None


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("script", help="SKiDL python script (.py)")
    ap.add_argument("-o", "--output-dir", dest="output_dir",
                    help="directory to copy the netlist into")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    script = common.resolve_input(a.script, ".py")
    interp = common.netloom_python()
    symdir = os.environ.get("KICAD10_SYMBOL_DIR", common.DEFAULT_KICAD10_SYMBOL_DIR)
    if not os.path.isdir(symdir):
        common.error("file_not_found",
                     "KICAD10_SYMBOL_DIR not found: %s" % symdir)
    scratch = common.scratch("skidl-build")
    try:
        env = dict(os.environ)
        env["KICAD10_SYMBOL_DIR"] = symdir
        local = os.path.join(os.path.dirname(script), "local-parts")
        if os.path.isdir(local):
            # ponytail: SKiDL only searches cwd + KICADx_SYMBOL_DIR, so copy the
            # project's local symbol libs into scratch (symbols only, no .pretty)
            for f in os.listdir(local):
                if f.endswith(".kicad_sym"):
                    shutil.copyfile(os.path.join(local, f), os.path.join(scratch, f))
        proc = common.run([interp, script], a.timeout, cwd=scratch, env=env)
        if proc.returncode != 0:
            common.error("tool_error", "SKiDL script failed (rc=%d)" % proc.returncode,
                         stderr_tail=common.tail(
                             (proc.stdout or "") + "\n" + (proc.stderr or "")))
        net = newest_net(scratch)
        if not net:
            common.error("tool_error", "no netlist (*.net) produced in scratch",
                         stderr_tail=common.tail(proc.stdout))
        if a.output_dir:
            outdir = os.path.abspath(a.output_dir)
            os.makedirs(outdir, exist_ok=True)
            dst = os.path.join(outdir, os.path.basename(net))
            shutil.copyfile(net, dst)
            net = dst
        errors, warnings = erc_counts(proc.stdout, proc.stderr)
        payload = {
            "netlist_path": os.path.abspath(net),
            "erc": {"errors": errors, "warnings": warnings},
            "stdout_tail": common.tail(proc.stdout or ""),
        }
        common.emit(payload, a.json, "netlist: %s (ERC: %d errors, %d warnings)"
                    % (net, payload["erc"]["errors"], payload["erc"]["warnings"]))
        return common.EXIT_OK
    finally:
        common.cleanup(scratch)


if __name__ == "__main__":
    sys.exit(main())

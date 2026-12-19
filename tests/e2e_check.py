#!/usr/bin/env python3
"""e2e_check - run every scripts/netloom tool end-to-end on the committed samples.

Usage:  python3 tests/e2e_check.py
Exit 0 = all checks passed (skips allowed), 1 = at least one FAIL.

Requires: kicad-cli 10, ngspice, yosys, iverilog+vvp, netlistsvg.
The P1 checks (kicad_file_summary, skidl_build) are skipped with a note when
the NETLOOM_PYTHON venv (~/.venvs/eda, skidl+kiutils) is absent.
Headless; scratch artifacts are kept for inspection (NETLOOM_KEEP=1 is forced).
"""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDA = os.path.join(ROOT, "scripts", "netloom")
S = os.path.join(ROOT, "samples")
SCH = os.path.join(S, "rc_led", "rc_led.kicad_sch")
PCB = os.path.join(S, "rc_led", "rc_led.kicad_pcb")

RESULTS = []


def run(script, *args, env=None):
    e = dict(os.environ)
    e["NETLOOM_KEEP"] = "1"
    if env:
        e.update(env)
    return subprocess.run(
        [sys.executable, os.path.join(EDA, script)] + [str(a) for a in args],
        capture_output=True, text=True, env=e)


def check(name, cond, detail=""):
    ok = bool(cond)
    RESULTS.append((name, ok))
    print("%s %s%s" % ("PASS" if ok else "FAIL", name,
                       (" -- " + str(detail)) if not ok else ""))
    return ok


def skip(name, why):
    print("SKIP %s (%s)" % (name, why))


def jload(proc):
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return None


def main():
    td = tempfile.mkdtemp(prefix="netloom-e2e-")

    # --- kicad_erc ---
    p = run("kicad_erc.py", SCH, "--json")
    d = jload(p)
    check("erc clean: rc0, zero violations",
          p.returncode == 0 and d and d["counts"] == {"error": 0, "warning": 0}
          and d["violations"] == [], (p.returncode, p.stdout[:200]))

    p = run("kicad_erc.py", os.path.join(S, "broken", "erc_fail.kicad_sch"), "--json")
    d = jload(p)
    types = [v["type"] for v in d["violations"]] if d else []
    check("erc broken: rc5 + pin_not_connected",
          p.returncode == 5 and "pin_not_connected" in types
          and d["counts"]["error"] >= 2, (p.returncode, types))

    p = run("kicad_erc.py", "/nonexistent.kicad_sch", "--json")
    err = None
    try:
        err = json.loads(p.stderr)
    except ValueError:
        pass
    check("erc missing file: rc2 + JSON error on stderr",
          p.returncode == 2 and err and err["error"]["code"] == "file_not_found",
          (p.returncode, p.stderr[:200]))

    p = run("kicad_erc.py", SCH, "--json",
            env={"NETLOOM_KICAD_CLI": "/nonexistent/kicad-cli"})
    check("erc missing dependency: rc4", p.returncode == 4, p.returncode)

    p = run("kicad_erc.py", SCH, "--json", env={"NETLOOM_ROOTS": "/nonexistent-root"})
    check("erc outside NETLOOM_ROOTS: rc2", p.returncode == 2, p.returncode)

    p = run("kicad_erc.py")
    check("erc usage error: rc2", p.returncode == 2, p.returncode)

    # --- kicad_drc ---
    p = run("kicad_drc.py", PCB, "--json")
    d = jload(p)
    check("drc clean: rc0", p.returncode == 0 and d
          and d["counts"] == {"error": 0, "warning": 0}, (p.returncode, p.stdout[:200]))

    p = run("kicad_drc.py", os.path.join(S, "broken", "drc_fail.kicad_pcb"), "--json")
    d = jload(p)
    types = [v["type"] for v in d["violations"]] if d else []
    check("drc broken: rc5 + tracks_crossing",
          p.returncode == 5 and "tracks_crossing" in types
          and d["counts"]["error"] >= 1, (p.returncode, types))

    # --- kicad_netlist ---
    for fmt, ext in (("kicadsexpr", "net"), ("kicadxml", "xml"), ("spice", "cir")):
        out = os.path.join(td, "rc_led." + ext)
        p = run("kicad_netlist.py", SCH, "--format", fmt, "-o", out, "--json")
        min_size = 30 if fmt == "spice" else 100
        ok = (p.returncode == 0 and os.path.isfile(out)
              and os.path.getsize(out) > min_size)
        if ok and fmt == "spice":
            with open(out) as fh:
                ok = fh.readline().startswith(".title")
        check("netlist %s: rc0 + file" % fmt, ok, (p.returncode, p.stdout[:150]))

    # --- kicad_bom ---
    bom = os.path.join(td, "bom.csv")
    p = run("kicad_bom.py", SCH, "-o", bom, "--json")
    d = jload(p)
    check("bom: rc0, >=4 rows, columns",
          p.returncode == 0 and d and d["rows"] >= 4 and "Value" in d["columns"],
          (p.returncode, d and d.get("columns")))

    # --- kicad_fab ---
    fab = os.path.join(td, "fab")
    p = run("kicad_fab.py", PCB, "-o", fab, "--json")
    d = jload(p)
    ok = (p.returncode == 0 and d
          and (d.get("gerber_job_file") or "").endswith(".gbrjob")
          and (d.get("drill_file") or "").endswith(".drl")
          and os.path.isfile(os.path.join(fab, "pos.csv"))
          and os.path.isfile(os.path.join(fab, "stats.json")))
    if ok:
        with open(os.path.join(fab, "stats.json")) as fh:
            json.load(fh)
    check("fab: rc0 + gerbers/drill/pos/stats", ok, (p.returncode, p.stdout[:200]))

    # --- kicad_render ---
    d1 = os.path.join(td, "r_sch")
    p = run("kicad_render.py", SCH, "-o", d1, "--json")
    d = jload(p)
    check("render sch svg", p.returncode == 0 and d and any(
        f["path"].endswith(".svg") and f["bytes"] > 1000 for f in d["files"]),
        (p.returncode, p.stdout[:150]))

    d2 = os.path.join(td, "r_pcb")
    p = run("kicad_render.py", PCB, "-o", d2, "--json")
    d = jload(p)
    check("render pcb svg (per-layer)", p.returncode == 0 and d and len(
        [f for f in d["files"] if f["path"].endswith(".svg")]) >= 2,
        (p.returncode, p.stdout[:150]))

    d3 = os.path.join(td, "r_png")
    p = run("kicad_render.py", PCB, "-o", d3, "--format", "png", "--json")
    d = jload(p)
    check("render pcb png (3D)", p.returncode == 0 and d and any(
        f["path"].endswith(".png") and f["bytes"] > 2000 for f in d["files"]),
        (p.returncode, p.stdout[:150]))

    d4 = os.path.join(td, "r_pdf")
    p = run("kicad_render.py", PCB, "-o", d4, "--format", "pdf", "--json")
    check("render pcb pdf", p.returncode == 0
          and os.path.isfile(os.path.join(d4, "rc_led.pdf")),
          (p.returncode, p.stdout[:150]))

    if shutil.which("rsvg-convert") or shutil.which("qlmanage") or shutil.which("magick"):
        d5 = os.path.join(td, "r_schpng")
        p = run("kicad_render.py", SCH, "-o", d5, "--format", "png", "--json")
        d = jload(p)
        check("render sch png (rasterized)", p.returncode == 0 and d and any(
            f["path"].endswith(".png") for f in d["files"]),
            (p.returncode, p.stdout[:150]))
    else:
        skip("render sch png", "no SVG->PNG converter installed")

    # --- spice_run ---
    p = run("spice_run.py", os.path.join(S, "spice", "divider.cir"), "--json")
    d = jload(p)
    check("spice divider: out == 5.0", p.returncode == 0 and d
          and abs(d["measures"].get("out", 0) - 5.0) < 1e-6,
          (p.returncode, d and d.get("measures")))

    p = run("spice_run.py", os.path.join(S, "spice", "rc_lowpass.cir"), "--json")
    d = jload(p)
    want = 100e-6 * math.log(9)
    got = d["measures"].get("trise") if d else None
    check("spice lowpass: trise ~ tau*ln(9) within 2%",
          p.returncode == 0 and d and d["measures"].get("v_final") == 1.0
          and got is not None and abs(got - want) / want < 0.02,
          (p.returncode, d and d.get("measures")))

    p = run("spice_run.py", os.path.join(S, "spice", "divider.cir"), "--json",
            env={"NETLOOM_NGSPICE": "/nonexistent/ngspice"})
    check("spice missing dependency: rc4", p.returncode == 4, p.returncode)

    # --- HDL flow ---
    hdl_out = os.path.join(td, "synth")
    p = run("hdl_synth.py", os.path.join(S, "hdl", "counter.v"),
            "--top", "counter", "-o", hdl_out, "--json")
    d = jload(p)
    check("hdl_synth: rc0, cells>0", p.returncode == 0 and d
          and d["cells"] > 0 and d["cells_by_type"], (p.returncode, p.stdout[:150]))

    p = run("hdl_sim.py", os.path.join(S, "hdl", "counter.v"),
            "--testbench", os.path.join(S, "hdl", "tb.v"), "--json")
    d = jload(p)
    check("hdl_sim iverilog: PASS count=2",
          p.returncode == 0 and d
          and "PASS count=2" in (d.get("pass_hint") or ""),
          (p.returncode, p.stdout[:200]))

    svg = os.path.join(td, "counter.svg")
    p = run("hdl_netlist_svg.py", os.path.join(hdl_out, "counter.json"),
            "-o", svg, "--json")
    d = jload(p)
    check("hdl_netlist_svg: rc0, >10kB", p.returncode == 0 and d
          and d["bytes"] > 10000, (p.returncode, p.stdout[:150]))

    # --- pcb_info / kicad_file_summary / skidl_build ---
    p = run("pcb_info.py", PCB, "--json")
    d = jload(p)
    check("pcb_info: rc0 + counts", p.returncode == 0 and d
          and d["layer_count"] == 2 and len(d["footprints"]) >= 4
          and d["net_count"] >= 2, (p.returncode, p.stdout[:200]))

    p = run("kicad_file_summary.py", SCH, "--json")
    d = jload(p)
    if p.returncode == 4:
        skip("kicad_file_summary sch", "no NETLOOM_PYTHON venv")
    else:
        check("kicad_file_summary sch: kind + counts", p.returncode == 0 and d
              and d["kind"] == "schematic" and d["counts"]["symbols"] >= 4,
              (p.returncode, p.stdout[:200]))

    p = run("kicad_file_summary.py", PCB, "--json")
    d = jload(p)
    if p.returncode == 4:
        skip("kicad_file_summary pcb", "no NETLOOM_PYTHON venv")
    else:
        check("kicad_file_summary pcb: kind + counts", p.returncode == 0 and d
              and d["kind"] == "pcb" and d["counts"]["footprints"] >= 4,
              (p.returncode, p.stdout[:200]))

    p = run("skidl_build.py", os.path.join(S, "skidl", "skidl_divider.py"),
            "-o", os.path.join(td, "skidl"), "--json")
    d = jload(p)
    if p.returncode == 4:
        skip("skidl_build", "no NETLOOM_PYTHON venv")
    else:
        check("skidl_build: rc0 + netlist", p.returncode == 0 and d
              and os.path.isfile(d["netlist_path"])
              and os.path.getsize(d["netlist_path"]) > 500,
              (p.returncode, p.stdout[:200]))

    # --- part_fetch ---
    proj = os.path.join(td, "pf")
    os.makedirs(proj)
    p = run("part_fetch.py", "--register-only", "--project", proj, "--json")
    ok = p.returncode == 0
    for t, uri in (("sym-lib-table", "local-parts/parts.kicad_sym"),
                   ("fp-lib-table", "local-parts/parts.pretty")):
        path = os.path.join(proj, t)
        txt = open(path).read() if os.path.exists(path) else ""
        ok = ok and '(name "parts")' in txt and uri in txt
    run("part_fetch.py", "--register-only", "--project", proj)
    txt = open(os.path.join(proj, "sym-lib-table")).read()
    ok = ok and txt.count('(name "parts")') == 1
    check("part_fetch register-only: tables + idempotent", ok, (p.returncode, p.stdout[:150]))

    p = run("part_fetch.py", "--project", proj)
    check("part_fetch usage error: rc2", p.returncode == 2, p.returncode)

    p = run("part_fetch.py", "--lcsc_id", "C2040", "--project", proj, "--json")
    d = jload(p)
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode == 4:
        skip("part_fetch live C2040", "no NETLOOM_PYTHON venv")
    elif p.returncode != 0 and any(w in out.lower() for w in ("connection", "timed out", "temporary failure")):
        skip("part_fetch live C2040", "network unreachable")
    else:
        ok = (p.returncode == 0 and d and d["part"]["symbols"]
              and d["part"]["footprints"]
              and os.path.isfile(os.path.join(proj, "local-parts", "parts.kicad_sym"))
              and os.path.isfile(os.path.join(proj, "local-parts", "parts-index.json")))
        check("part_fetch live C2040: symbol+footprint+index", ok, out[:200])

    # --- skidl + project-local parts lib ---
    probe = os.path.join(proj, "probe_skidl.py")
    with open(probe, "w") as fh:
        fh.write("from skidl import Part, ERC, generate_netlist\n"
                 "p = Part('parts', 'RP2040')\n"
                 "print('RESOLVED', p.name, p.footprint)\n"
                 "ERC()\ngenerate_netlist(file_='probe.net')\n")
    p = run("skidl_build.py", probe, "-o", os.path.join(td, "skidl_pf"), "--json")
    d = jload(p)
    if p.returncode == 4:
        skip("skidl_build local-parts", "no NETLOOM_PYTHON venv")
    elif not os.path.isfile(os.path.join(proj, "local-parts", "parts.kicad_sym")):
        skip("skidl_build local-parts", "part_fetch live fetch unavailable")
    else:
        check("skidl_build local-parts: Part('parts',...) resolves",
              p.returncode == 0 and d and os.path.isfile(d.get("netlist_path", "")),
              (p.returncode, (p.stdout or "")[:150]))

    # --- kicad_bom --join ---
    idx_path = os.path.join(td, "idx.json")
    with open(idx_path, "w") as fh:
        json.dump({"X": {"lcsc": "C99999", "symbols": [],
                         "footprints": ["R_0805_2012Metric"]}}, fh)
    bom2 = os.path.join(td, "bom_join.csv")
    p = run("kicad_bom.py", SCH, "-o", bom2, "--join", idx_path, "--json")
    d = jload(p)
    ok = p.returncode == 0 and d and "LCSC" in d["columns"]
    if ok:
        with open(bom2) as fh:
            ok = "C99999" in fh.read()
    check("bom --join: LCSC column filled", ok, (p.returncode, p.stdout[:150]))

    failed = [n for n, ok in RESULTS if not ok]
    print("\n%d/%d checks passed%s"
          % (len(RESULTS) - len(failed), len(RESULTS),
             "" if not failed else " - FAILED: " + ", ".join(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

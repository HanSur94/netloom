#!/usr/bin/env python3
"""bench_route - measure the autorouter on a fixed list of boards.

Usage:
  bench_route.py [--only NAME] [--preset NAME] [--out FILE.json]
  bench_route.py --table [--results-dir DIR]   Markdown table of all results files

Every board of bench/route/boards.json is copied (with its project files) into a
temp folder, stripped of its tracks, arcs and vias with pcbnew, routed with kicad_autoroute.py
(always with -o, to a separate file next to the stripped copy) and checked with
kicad_drc.py on that very routed file. samples/ is never written.
One row per board is printed, then the last line `routed N/M, DRC-clean K/M`.
The JSON (rows + Netloom / KiCad / Freerouting versions + machine) goes to --out,
else to bench/route/results/<git describe>.json.

Each step can be replaced by a command (split like a shell line; the board path
and the step's arguments are appended):
  NETLOOM_BENCH_STRIP   called as  CMD BOARD            (strips BOARD in place)
  NETLOOM_BENCH_ROUTE   called as  CMD BOARD -o ROUTED --json [--preset NAME]
  NETLOOM_BENCH_DRC     called as  CMD ROUTED --json

Exit codes: 0 done (a board that fails only gets routed=false) | 2 usage
            | 4 KiCad's python, kicad-cli or Freerouting missing.
"""

import argparse
import json
import multiprocessing
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(HERE))
BOARDS = os.path.join(ROOT, "bench", "route", "boards.json")
RESULTS = os.path.join(ROOT, "bench", "route", "results")
ENV_STRIP, ENV_ROUTE, ENV_DRC = "NETLOOM_BENCH_STRIP", "NETLOOM_BENCH_ROUTE", "NETLOOM_BENCH_DRC"
FREEROUTING_FALLBACKS = ("~/bin/freerouting/freerouting", "~/bin/freerouting/freerouting-cli")
STEP_TIMEOUT = 1800


def load_boards():
    with open(BOARDS, encoding="utf-8") as fh:
        return json.load(fh)


STRIP_SNIPPET = """
import sys
import pcbnew
board = pcbnew.LoadBoard(sys.argv[1])
for t in list(board.GetTracks()):  # PCB_TRACK, PCB_ARC and PCB_VIA
    board.Remove(t)
pcbnew.SaveBoard(sys.argv[1], board)
"""


def strip_board(path):
    """Remove every track, arc and via of the board with pcbnew (zones and footprints stay)."""
    proc = common.run_in(common.kicad_python(), STRIP_SNIPPET, [path])
    if proc.returncode != 0:
        print(common.tail((proc.stderr or "") + (proc.stdout or ""), 500), file=sys.stderr)
        return 1
    return 0


def env_cmd(name):
    raw = os.environ.get(name)
    return shlex.split(raw) if raw else None


def step(cmd, what, env, allowed=(0,)):
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=STEP_TIMEOUT,
                          stdin=subprocess.DEVNULL)
    if proc.returncode not in allowed:
        raise RuntimeError("%s failed (rc=%d): %s" % (what, proc.returncode, common.tail(
            (proc.stderr or "") + "\n" + (proc.stdout or ""), 500)))
    return proc


def report_of(proc, what):
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise RuntimeError("%s report unreadable" % what)
    return data


def run_board(entry, work, cmds, preset):
    row = {"name": entry.get("name", "?"), "layers": entry.get("layers"), "routed": False,
           "drc_errors": None, "drc_clean": False, "tracks": None, "vias": None,
           "seconds": 0.0, "error": None}
    start = time.time()
    try:
        src = os.path.join(ROOT, entry["path"])
        if not os.path.isfile(src):
            raise RuntimeError("board not found: %s" % entry["path"])
        folder = os.path.join(work, entry["name"])
        shutil.copytree(os.path.dirname(src), folder)
        board = os.path.join(folder, os.path.basename(src))
        env = common.helper_env(work)
        step(cmds["strip"] + [board], "strip", env)
        # A separate -o path next to the stripped copy (project files still apply): the
        # autoroute retry re-imports into its input, which must not be the output.
        routed = os.path.splitext(board)[0] + "-routed.kicad_pcb"
        route = cmds["route"] + [board, "-o", routed, "--json"]
        if preset:
            route += ["--preset", preset]
        rep = report_of(step(route, "route", env, allowed=(0, common.EXIT_VIOLATIONS)), "route")
        after = rep.get("after")
        if not isinstance(after, dict) or "unconnected" not in after:
            raise RuntimeError("route report unreadable")
        row["tracks"], row["vias"] = after.get("tracks"), after.get("vias")
        row["routed"] = after["unconnected"] == 0
        drc = report_of(step(cmds["drc"] + [routed, "--json"], "DRC", env,
                             allowed=(0, common.EXIT_VIOLATIONS)), "DRC")
        counts = drc.get("counts")
        if isinstance(counts, dict) and "error" in counts:
            row["drc_errors"] = int(counts["error"])
        elif isinstance(drc.get("violations"), list):
            row["drc_errors"] = sum(1 for v in drc["violations"]
                                    if isinstance(v, dict) and v.get("severity") == "error")
        else:
            raise RuntimeError("DRC report unreadable")
        row["drc_clean"] = row["routed"] and row["drc_errors"] == 0
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError, KeyError,
            TypeError, AttributeError) as exc:
        row["routed"], row["drc_clean"] = False, False
        row["error"] = str(exc) or exc.__class__.__name__
    row["seconds"] = round(time.time() - start, 1)
    return row


def freerouting_path():
    return common.find_tool("freerouting-cli", None, env="NETLOOM_FREEROUTING",
                            fallbacks=FREEROUTING_FALLBACKS,
                            hint="install the Freerouting CLI wrapper or set NETLOOM_FREEROUTING")


def locate(getter):
    """The tool's path when getter finds it, else None (getter exits when it cannot)."""
    try:
        path = getter()
    except SystemExit:
        return None
    return path if path and shutil.which(path) else None


def resolve_cmds():
    """Commands per step; exits 4 naming everything to install when a real tool is missing."""
    cmds = {"strip": env_cmd(ENV_STRIP) or [sys.executable, os.path.abspath(__file__), "--strip"],
            "route": env_cmd(ENV_ROUTE), "drc": env_cmd(ENV_DRC)}
    missing = []
    if (env_cmd(ENV_STRIP) is None or cmds["route"] is None) and not locate(common.kicad_python):
        missing.append("KiCad 10's Python (install KiCad, or set NETLOOM_KICAD_PYTHON)")
    if cmds["route"] is None:
        if not locate(freerouting_path):
            missing.append("Freerouting (install the freerouting-cli wrapper, or set NETLOOM_FREEROUTING)")
        cmds["route"] = [sys.executable, os.path.join(HERE, "kicad_autoroute.py")]
    if cmds["drc"] is None:
        if not locate(common.kicad_cli):
            missing.append("kicad-cli (install KiCad 10, or set NETLOOM_KICAD_CLI)")
        cmds["drc"] = [sys.executable, os.path.join(HERE, "kicad_drc.py")]
    if missing:
        print("error: not found - install: " + "; ".join(missing), file=sys.stderr)
        sys.exit(common.EXIT_MISSING)
    return cmds


def tool_version(getter):
    try:
        p = subprocess.run([getter(), "--version"], capture_output=True, text=True, timeout=30,
                           stdin=subprocess.DEVNULL)
        text = (p.stdout or p.stderr or "").strip()
        return text.splitlines()[0] if p.returncode == 0 and text else None
    except (SystemExit, OSError, subprocess.TimeoutExpired):
        return None


def netloom_version():
    try:
        out = subprocess.run(["git", "describe", "--tags", "--always", "--dirty"], cwd=ROOT,
                             capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    return out or "unknown"


TABLE_COLUMNS = ("routed", "drc_errors", "drc_clean", "tracks", "vias", "seconds")


def natural_key(text):
    """Sort key that orders v0.9.0 before v0.10.0."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", text) if p]


def cell(value):
    if value is None:
        return ""
    return str(value).lower() if isinstance(value, bool) else str(value)


def results_table(results_dir):
    """Markdown table of every results JSON in results_dir, sorted by version, then board."""
    entries = []
    for fname in sorted(os.listdir(results_dir)) if os.path.isdir(results_dir) else []:
        if not fname.endswith(".json"):
            continue
        try:
            with open(os.path.join(results_dir, fname), encoding="utf-8") as fh:
                data = json.load(fh)
            version = str(data.get("netloom_version") or fname[:-5])
            entries += [(version, r) for r in data["rows"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print("warning: skipping %s: %s" % (fname, exc), file=sys.stderr)
    entries.sort(key=lambda e: (natural_key(e[0]), e[1].get("name", "")))
    lines = ["| version | board | " + " | ".join(TABLE_COLUMNS) + " |",
             "|" + "---|" * (len(TABLE_COLUMNS) + 2)]
    for version, row in entries:
        cells = [version, str(row.get("name", ""))] + [cell(row.get(c)) for c in TABLE_COLUMNS]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--strip"]:  # the default strip step
        return strip_board(argv[1])
    ap = argparse.ArgumentParser(
        description="Route every benchmark board and count routed / DRC-clean boards.",
        epilog="Replace a step by a command: %s (CMD BOARD), %s (CMD BOARD -o ROUTED --json "
               "[--preset NAME]), %s (CMD ROUTED --json)." % (ENV_STRIP, ENV_ROUTE, ENV_DRC))
    ap.add_argument("--only", help="run only the board with this name")
    ap.add_argument("--preset", help="kicad_autoroute.py preset")
    ap.add_argument("--out", help="results JSON file (default bench/route/results/<version>.json)")
    ap.add_argument("--table", action="store_true",
                    help="print a Markdown table of all results files and exit (runs no board)")
    ap.add_argument("--results-dir", default=RESULTS,
                    help="folder --table reads (default bench/route/results)")
    a = ap.parse_args(argv)

    if a.table:
        print(results_table(a.results_dir))
        return 0
    boards = load_boards()
    if a.only:
        boards = [b for b in boards if b.get("name") == a.only]
        if not boards:
            ap.error("no board named %s" % a.only)
    cmds = resolve_cmds()
    work = os.path.realpath(tempfile.mkdtemp(prefix="netloom-bench-"))
    rows = []
    try:
        for b in boards:
            row = run_board(b, work, cmds, a.preset)
            rows.append(row)
            print("%-14s routed=%-5s drc_errors=%s drc_clean=%-5s tracks=%s vias=%s seconds=%s%s" % (
                row["name"], str(row["routed"]).lower(), row["drc_errors"],
                str(row["drc_clean"]).lower(), row["tracks"], row["vias"], row["seconds"],
                ("  error: " + row["error"]) if row["error"] else ""), flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    version = netloom_version()
    result = {"netloom_version": version,
              "kicad_version": tool_version(common.kicad_cli),
              "freerouting_version": tool_version(freerouting_path),
              "machine": {"platform": platform.platform(), "machine": platform.machine(),
                          "cpu_count": multiprocessing.cpu_count()},
              "preset": a.preset, "rows": rows}
    out = a.out or os.path.join(RESULTS, re.sub(r"[^A-Za-z0-9._-]", "_", version) + ".json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
        fh.write("\n")
    print("routed %d/%d, DRC-clean %d/%d" % (sum(r["routed"] for r in rows), len(rows),
                                             sum(r["drc_clean"] for r in rows), len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

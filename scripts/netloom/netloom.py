#!/usr/bin/env python3
"""netloom - live KiCad design view for one project directory (localhost only).

Usage:
  netloom.py PROJECT_DIR [PORT]        # PORT default 8765, auto-increments
  netloom.py PROJECT_DIR PORT --fixed-port   # exactly PORT, or exit 1 if busy

Watches PROJECT_DIR for *.kicad_pcb / *.kicad_sch changes and re-renders the
newest file of each kind through the sibling kicad_render.py (png), copying
the newest PNG of each kind to VIEWDIR/pcb.png / VIEWDIR/sch.png. A tiny HTTP
server (127.0.0.1 only) serves the page, the two images and a machine-readable
VIEWDIR/status.json that the page polls every 2 s:

  {"project": "rc_led", "port": 8766, "empty": false,
   "stage": {"n": 3, "name": "Routing", "file_mtime": "14:32:07",
             "age": "2 min ago", "notes": "...",
             "ladder": [{"n": 0, "name": "Setup", "state": "done"}, ...]},
   "running": [{"pid": 48211, "label": "Autorouting", "tool": "freerouting",
                "elapsed": 134}],
   "events": [{"ts": "16:58:12", "kind": "Board saved",
               "file": "rc_led.kicad_pcb", "agent": false}],
   "images": {"pcb_mtime": "16:58:13", "sch_mtime": null}}

Status sources:
* stage    - PROJECT_DIR/DESIGN-STATE.md, line "STAGE: N NAME" (N 0..5 =
             Setup, Spec, Placement, Routing, Validation, Fab); notes = tail of
             the text below that line. No file / no STAGE line -> stage: null.
* running  - `ps` scan for freerouting, kicad-cli, pcbnew and python3 running
             scripts/netloom/*.py (kicad_drc.py -> "Design rule check" etc.).
* events   - rolling last 50 project-file changes from an mtime snapshot diff
             (.dsn, .ses, .kicad_pcb, .kicad_sch, gerbers/drill, DESIGN-STATE.md,
             reports), merged with agent-reported lines from the optional
             PROJECT_DIR/.netloom/activity.jsonl ({"ts", "tool", "detail"}).

View dir: ~/.netloom/PORT/ (pcb/, sch/, index.html, status.json, viewer.log);
the chosen port is also written to ~/.netloom/last-port.

Exit codes: 0 clean stop, 1 no free port (with --fixed-port: PORT itself is
busy; no other port is tried), 2 usage (bad args, PROJECT_DIR missing), 4
missing dependency (kicad_render.py). Render failures never kill the viewer; they are
appended to VIEWDIR/viewer.log.
"""

import argparse
import csv
import glob
import hashlib
import math
import http.server
import importlib
import json
import base64
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re
import secrets
import shutil
import struct
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile
from datetime import datetime
from functools import partial
import board_rules
import common
import edit_session
import pcb_model
import sch_model
import sch_ops
import kicad_sexpr
import freshness
import view_api_v1

LADDER = ["Setup", "Spec", "Placement", "Routing", "Validation", "Fab"]
STAGE_RE = re.compile(r"^[\s>*#\-]*STAGE\s*:\s*(\d+)\s*(.*?)[\s*]*$", re.I)

SCRIPT_LABELS = {
    "kicad_drc.py": "Design rule check",
    "kicad_autoroute.py": "Autorouting pipeline",
    "kicad_render.py": "Rendering",
    "kicad_fab.py": "Fabrication export",
    "kicad_erc.py": "Electrical rule check",
    "part_fetch.py": "Part import",
    "kicad_tidy.py": "Board tidy",
    "part_search.py": "Part search",
    "pcb_autoplace.py": "Auto-place",
    "spice_run.py": "SPICE simulation",
    "kicad_netlist.py": "Netlist export",
}

KICAD_CLI_RULES = (
    (" drc", "Design rule check"),
    (" erc", "Electrical rule check"),
    ("render", "Rendering"),
    ("gerber", "Fabrication export"),
    ("drill", "Fabrication export"),
    ("gbrjob", "Fabrication export"),
    ("netlist", "Netlist export"),
    ("bom", "BOM export"),
)

GERBER_EXTS = {".gbr", ".ger", ".gtl", ".gbl", ".gts", ".gbs", ".gto", ".gbo",
               ".gtp", ".gbp", ".gko", ".gm1", ".g1", ".g2", ".drl", ".nc",
               ".xln", ".gbrjob"}

EVENT_LIMIT = 50
EVENT_SEED = 12
SCAN_INTERVAL = 0.5
FRESH_RETRY_S = 30                # freshness auto-rebuild retry backoff (s)
STATUS_INTERVAL = 1.0
IMG_INTERVAL_MS = 5000
PHASE_FILE = "DESIGN-STATE.md"

HERE = os.path.dirname(os.path.realpath(__file__))  # realpath: resolve the ~/bin symlink
RENDER_SCRIPT = os.path.join(HERE, "kicad_render.py")


# --------------------------------------------------------------------------- #
# status helpers
# --------------------------------------------------------------------------- #

def clock(mtime):
    return time.strftime("%H:%M:%S", time.localtime(mtime))


def human_age(seconds):
    s = int(max(0, seconds))
    if s < 45:
        return "just now"
    if s < 90:
        return "1 min ago"
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 7200:
        return "1 h ago"
    if s < 86400:
        return "%d h ago" % (s // 3600)
    if s < 172800:
        return "1 d ago"
    return "%d d ago" % (s // 86400)


def tail_notes(lines, max_lines=14, max_chars=1600):
    text = "\n".join(lines).strip()
    if not text:
        return ""
    text = "\n".join(text.splitlines()[-max_lines:])
    return text[-max_chars:]


def read_stage(project_dir):
    """DESIGN-STATE.md -> stage dict, or None when missing / no STAGE line."""
    path = os.path.join(project_dir, PHASE_FILE)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return None
    for i, line in enumerate(lines):
        m = STAGE_RE.match(line.rstrip())
        if not m:
            continue
        n = int(m.group(1))
        if not 0 <= n < len(LADDER):
            return None  # out-of-range stage -> "no state file" state
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            return None
        ladder = [{"n": k, "name": LADDER[k],
                   "state": "done" if k < n else ("cur" if k == n else "todo")}
                  for k in range(len(LADDER))]
        return {"n": n, "name": m.group(2).strip() or LADDER[n],
                "file_mtime": clock(mtime), "age": human_age(time.time() - mtime),
                "notes": tail_notes(lines[i + 1:]), "ladder": ladder}
    return None


def parse_etime(text):
    """`ps` etime ([[dd-]hh:]mm:ss) -> seconds, or None when unparseable."""
    days = 0
    if "-" in text:
        head, _, text = text.partition("-")
        if not head.isdigit():
            return None
        days = int(head)
    parts = text.split(":")
    if not all(p.isdigit() for p in parts) or not 1 <= len(parts) <= 3:
        return None
    parts = [int(p) for p in parts]
    while len(parts) < 3:
        parts.insert(0, 0)
    hours, minutes, seconds = parts
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def label_for(command):
    """(label, tool) for a tracked process class, else None."""
    m = re.search(r"scripts/netloom/([\w.\-]+\.py)", command)
    if m:
        script = m.group(1)
        if script == "netloom.py":
            return None
        return SCRIPT_LABELS.get(script, script), script
    if "kicad-cli" in command:
        for needle, label in KICAD_CLI_RULES:
            if needle in command:
                return label, "kicad-cli"
        return ("Export" if " export " in command else "KiCad CLI"), "kicad-cli"
    if "freerouting" in command:
        return "Autorouting", "freerouting"
    if "pcbnew" in command:
        return "PCB scripting", "pcbnew"
    return None


def detect_running():
    """Processes of interest right now, longest running first."""
    try:
        proc = subprocess.run(["ps", "-axo", "pid=,etime=,command="],
                              capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    me = os.getpid()
    rows = []
    for line in proc.stdout.splitlines():
        m = re.match(r"\s*(\d+)\s+(\S+)\s+(.*)$", line)
        if not m:
            continue
        pid, etime, command = int(m.group(1)), m.group(2), m.group(3)
        if pid == me:
            continue
        hit = label_for(command)
        if not hit:
            continue
        elapsed = parse_etime(etime)
        if elapsed is None:
            continue
        rows.append({"pid": pid, "label": hit[0], "tool": hit[1],
                     "elapsed": elapsed})
    rows.sort(key=lambda row: (-row["elapsed"], row["pid"]))
    return rows[:20]


def classify(rel_path):
    base = os.path.basename(rel_path)
    ext = os.path.splitext(base)[1].lower()
    if base == PHASE_FILE:
        return "Stage/state update"
    if ext == ".dsn":
        return "DSN export - autoroute started"
    if ext == ".ses":
        return "Route result imported"
    if ext == ".kicad_pcb":
        return "Board saved"
    if ext == ".kicad_sch":
        return "Schematic saved"
    if ext in GERBER_EXTS:
        return "Fabrication output"
    if ext == ".json":
        return "Report written"
    return None


def snapshot(root, max_depth=3, limit=4000):
    """relative path -> mtime for the project tree (bounded, hidden skipped)."""
    files = {}
    if not os.path.isdir(root):
        return files
    base = os.path.abspath(root).rstrip(os.sep)
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        depth = dirpath.rstrip(os.sep).count(os.sep) - base.count(os.sep)
        if depth >= max_depth:
            dirnames[:] = []
        for name in filenames:
            if name.startswith("."):
                continue
            path = os.path.join(dirpath, name)
            try:
                files[os.path.relpath(path, base)] = os.stat(path).st_mtime
            except OSError:
                continue
            if len(files) >= limit:
                return files
    return files


TS_FORMATS = ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z",
              "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
              "%H:%M:%S%z", "%H:%M:%S")


def parse_ts(value):
    """Agent-reported timestamp -> (local clock text, epoch sort key)."""
    text = str(value or "").strip()
    probe = re.sub(r"\.\d+", "", text)
    if probe.endswith("Z"):
        probe = probe[:-1] + "+00:00"
    stamp = None
    for fmt in TS_FORMATS:
        try:
            stamp = datetime.strptime(probe, fmt)
            break
        except ValueError:
            continue
    if stamp is None:
        return text, 0.0
    if stamp.year == 1900:                       # time-only: assume today
        today = datetime.now()
        stamp = stamp.replace(year=today.year, month=today.month,
                              day=today.day)
    if stamp.tzinfo is not None:                 # explicit zone -> local time
        stamp = stamp.astimezone()
    return stamp.strftime("%H:%M:%S"), stamp.timestamp()


def read_activity(project_dir):
    """PROJECT_DIR/.netloom/activity.jsonl -> agent-reported events (newest first)."""
    path = activity_path(project_dir)
    events = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return events
    for line in lines[-EVENT_LIMIT:]:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        ts, sort_key = parse_ts(row.get("ts"))
        tool = str(row.get("tool") or "")
        detail = str(row.get("detail") or "")
        events.append({"ts": ts, "kind": tool or "agent report",
                       "file": detail, "agent": True, "_sort": sort_key})
    return events


def newest_file(directory, pattern):
    hits = glob.glob(os.path.join(directory, pattern))
    if not hits:
        return None
    return max(hits, key=lambda path: os.stat(path).st_mtime)


def mtime_clock(path):
    try:
        return clock(os.stat(path).st_mtime)
    except OSError:
        return None

# ---- multi-board (G2): discovery + selection (trust boundary) -------------- #

BOARD_SKIP_DIRS = {"fab"}   # fab output dirs; hidden dirs (.git, .netloom-) too


def find_boards(root):
    """all *.kicad_pcb under root -> sorted project-relative paths ("/"-separated).

    Skips hidden dirs (.git, .netloom-*) and fab output dirs; never raises.
    """
    out = []
    if not os.path.isdir(root):
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if not d.startswith(".") and d not in BOARD_SKIP_DIRS)
        for name in filenames:
            if name.endswith(".kicad_pcb"):
                out.append(os.path.relpath(os.path.join(dirpath, name), root)
                           .replace(os.sep, "/"))
    return sorted(out)


def count_cu_layers(text):
    """kicad_pcb (layers ...) text -> copper layer count."""
    return len(re.findall(r'\(\d+\s+"[^"]+\.Cu"', text or ""))


def list_boards(root):
    """find_boards + per-board metadata for status.json.boards."""
    out = []
    for rel in find_boards(root):
        path = os.path.join(root, rel)
        layers = None
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                layers = count_cu_layers(fh.read(65536))
        except OSError:
            pass
        out.append({"file": rel,
                    "label": os.path.splitext(os.path.basename(rel))[0],
                    "mtime": mtime_clock(path),
                    "layer_count": layers})
    return out


def validate_board(files, requested):
    """requested board name -> the matching entry of files, or None.

    Trust boundary: only exact names from the discovered board list pass;
    empty requests, absolute paths and traversal return None (the caller
    falls back to its default)."""
    req = str(requested or "").strip().replace("\\", "/")
    if not req:
        return None
    if req.startswith("/") or ".." in req.split("/") or ":" in req:
        return None
    return req if req in list(files or []) else None


def default_board(root):
    """auto selection: the newest *.kicad_pcb in the tree (project-relative)."""
    def mtime(rel):
        try:
            return os.stat(os.path.join(root, rel)).st_mtime
        except OSError:
            return 0
    boards = find_boards(root)
    return max(boards, key=mtime) if boards else None


# --------------------------------------------------------------------------- #
# v3 status sources (copper, BOM, runs, stage history, freerouting, reports,
# chat/dispatch, workflow gate/verify, SIM rawfiles, export bundles) + page
# --------------------------------------------------------------------------- #

# --------------------------------------------------------------------------- #
# v3 status sources: copper layers, BOM, runs, stage history, freerouting,
# reports, chat + dispatch, workflow gate/verify, SIM rawfiles, export bundles
# --------------------------------------------------------------------------- #

CHAT_MAIN = "main"
CHANNEL_ID_RE = re.compile(r"[0-9a-f]{8}")
SCOPE_MAX = 32
SIM_DIR = "sim"
FROUT_LOG = os.path.expanduser("~/Library/Logs/freerouting/freerouting.log")
BOM_SCRIPT = os.path.join(HERE, "kicad_bom.py")
PCBINFO_SCRIPT = os.path.join(HERE, "pcb_info.py")
EXPORT_EXTS = {".kicad_sch", ".kicad_pcb", ".kicad_pro", ".zip", ".cir", ".raw",
               ".json", ".csv", ".md", ".net", ".png", ".jpg", ".jpeg", ".svg",
               ".pdf"}
EXPORT_TYPES = {".zip": "application/zip", ".cir": "text/plain",
                ".raw": "application/octet-stream",
                ".kicad_sch": "application/octet-stream",
                ".kicad_pcb": "application/octet-stream",
                ".kicad_pro": "application/octet-stream",
                ".json": "application/json", ".csv": "text/csv", ".md": "text/markdown",
                ".net": "text/plain", ".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".svg": "image/svg+xml",
                ".pdf": "application/pdf"}
EXPORT_NOTE = ("EasyEDA Pro: File \u2192 Import \u2192 KiCad (project or gerbers). "
               "LTspice: open .cir / .raw directly.")
TRACE_COLORS = ["#7ab0f5", "#57b87f", "#d07b7b", "#c9a86d", "#9a8cf5"]
SIM_POINTS_MAX = 50000
SIM_GRAPHS_FILE = "graphs.json"        # G3a: named saved SIM graphs
GRAPH_NAME_RE = re.compile(r"[A-Za-z0-9._ -]{1,64}")
DIAGRAM_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
DIAGRAM_SRC_MAX = 256 * 1024
MERMAID_FENCE_RE = re.compile(r"```mermaid[ \t]*\r?\n([\s\S]*?)\r?\n```[ \t]*(?=\r?\n|$)")
PLOT_FENCE_RE = re.compile(r"```netloom-plot[ \t]*\r?\n([\s\S]*?)\r?\n```[ \t]*(?=\r?\n|$)")
PLOT_RESULT_ID_RE = re.compile(r"sr-[0-9a-f]{12}")   # same id format as the sim result store
CHAT_BLOCK_RE = re.compile(MERMAID_FENCE_RE.pattern + "|" + PLOT_FENCE_RE.pattern)
SEND_CAP = 8 * 1024
REPORT_NAMES = ("drc", "erc", "route", "fab")
CHAT_LIMIT = 200
RUNS_LIMIT = 100

FR_PASS_RE = re.compile(r"Optimizer pass #(\d+):\s*optimizer score\s+(\S+)\s*->\s*(\S+)")
FR_ROUT_RE = re.compile(r"router score:\s*(\S+),\s*incomplete connections:\s*(\d+),"
                        r"\s*clearance violations:\s*(\d+)", re.I)
FR_JOB_RE = re.compile(r"Job '.*' finished with state:\s*([A-Za-z_]+)", re.I)
# freerouting 2.5 shapes: "Auto-routing pass #N ... with score S (U unrouted and
# V violations)" / "... final score: S (U unrouted and V violations)"
FR_AUTO_RE = re.compile(
    r"(?:Auto-routing pass #(\d+).*?\bwith |final )score:?\s*(\S+)\s*"
    r"\((\d+) unrouted and (\d+) violations?\)")
FR_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)")


def state_path(project_dir, key):
    """One Netloom state location below <project>/.netloom/ (common.netloom_paths)."""
    return common.netloom_paths(project_dir)[key]


def activity_path(project_dir):
    return state_path(project_dir, "activity")


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


check_project_root = common.check_project_root
helper_env = common.helper_env


def run_capture(cmd, timeout=60, project_dir=None):
    """Short bounded capture (pcb_info); -> (rc, stdout). Never kills the viewer."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env=helper_env(project_dir))
        return proc.returncode, proc.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def valid_channel_id(cid):
    """chat channel id: 'main' or 8 lowercase hex (trust boundary: file names)."""
    cid = str(cid or "").strip()
    return cid == CHAT_MAIN or bool(CHANNEL_ID_RE.fullmatch(cid))


def chat_path(project_dir, channel):
    """channel transcript path; main is .netloom/chat.jsonl."""
    if not channel or channel == CHAT_MAIN:
        return state_path(project_dir, "chat")
    return os.path.join(state_path(project_dir, "chats"), channel + ".jsonl")


def clean_scope(files):
    """project-relative file list -> sanitized list (trust boundary: attached
    to .netloom/inbox messages, so no traversal and no hidden paths)."""
    out = []
    for f in files if isinstance(files, list) else []:
        s = str(f).strip().replace("\\", "/")
        if s.startswith("./"):
            s = s[2:]
        if not s or s.startswith("/") or ".." in s.split("/"):
            continue
        if any(p.startswith(".") for p in s.split("/")):
            continue
        if s not in out:
            out.append(s)
        if len(out) >= SCOPE_MAX:
            break
    return out


def parse_chat_line(line):
    """one transcript line -> normalized row, or None when blank/corrupt."""
    line = (line or "").strip()
    if not line:
        return None
    try:
        row = json.loads(line)
    except ValueError:
        return None
    if not isinstance(row, dict):
        return None
    item = dict(row)                        # preserve stored fields
    ts, _ = parse_ts(row.get("ts"))
    item["ts"] = ts
    item["role"] = str(row.get("role") or "agent")
    item["text"] = str(row.get("text") or "")
    item["id"] = str(row.get("id") or "")
    return item


CHAT_TALK = 12              # messages a transcript view always holds, whatever the tool rows
CHAT_VIEW_CAP = 1200        # rows a view reaches back for them at most


def is_tool_row(row):
    """a tool call ("→ name {...}") or its result (indented) in the transcript."""
    text = str(row.get("text") or "")
    return row.get("role") == "agent" and (text.startswith("\u2192 ") or text.startswith("  "))


def _talk_start(lines, limit, talk, cap):
    """index where a view starts: the last `limit` lines, reaching further back
    (at most `cap` lines) until it holds `talk` messages that are not tool rows.
    A long agent turn writes hundreds of tool rows; without this the request
    that started it, and the answers before it, fall out of the view."""
    start = max(0, len(lines) - limit)
    floor = max(0, len(lines) - max(cap, limit))
    seen = 0
    for i in range(len(lines) - 1, floor - 1, -1):
        row = parse_chat_line(lines[i])
        if row is not None and not is_tool_row(row):
            seen += 1
            if seen >= talk:
                return min(start, i)
    return min(start, floor) if seen < talk else start


def read_chat_rows(path, limit=CHAT_LIMIT, talk=None, cap=CHAT_VIEW_CAP):
    """transcript file -> (rows, skipped); malformed lines counted, never fatal.
    With `talk`, the tail reaches back until it holds that many messages."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return [], 0
    rows, skipped = [], 0
    if limit is not None and talk:
        lines = lines[_talk_start(lines, limit, talk, cap):]
        limit = None
    for line in lines if limit is None else lines[-limit:]:
        item = parse_chat_line(line)
        if item is not None:
            rows.append(item)
        elif line.strip():
            skipped += 1
    return rows, skipped


def diagram_id(key, index):
    """stable .netloom/diagrams id per (key, block index) — the same chat line
    maps to the same <id>.mmd across reloads (G3b)."""
    return "dg-" + hashlib.sha1(("%s#%d" % (key, index)).encode("utf-8")).hexdigest()[:12]


def parse_mermaid_blocks(text, key):
    """text -> [{"text": ...}|{"id","src"}] around ```mermaid fences (G3b).

    Plain segments keep their exact content (the chip replaces only the
    fence itself); diagram ids are stable per (key, block index). An
    unclosed fence is not a diagram and stays plain text.
    """
    text = str(text or "")
    segs, pos, n = [], 0, 0
    for m in MERMAID_FENCE_RE.finditer(text):
        pre = text[pos:m.start()]
        if pre:
            segs.append({"text": pre})
        segs.append({"id": diagram_id(key, n), "src": m.group(1) + "\n"})
        pos, n = m.end(), n + 1
    if pos < len(text):
        segs.append({"text": text[pos:]})
    return segs


def parse_plot_spec(body):
    """netloom-plot JSON body -> ({"result_id","traces",["x"],["markers"]}, None)
    or (None, error message)."""
    try:
        data = json.loads(body)
    except ValueError as e:
        return None, "invalid JSON: %s" % e
    if not isinstance(data, dict):
        return None, "the block must be a JSON object"
    rid = None
    for k in ("result_id", "result", "id"):  # "result" is what the agent prompt shows
        if isinstance(data.get(k), str) and data[k]:
            rid = data[k]
            break
    if not isinstance(rid, str) or not rid:
        return None, "result id missing"
    if not PLOT_RESULT_ID_RE.fullmatch(rid):
        return None, "invalid result id"
    traces = data.get("traces", [])
    if not isinstance(traces, list):
        return None, "traces must be a list"
    spec = {"result_id": rid, "traces": traces}
    for k in ("x", "markers"):
        if data.get(k) is not None:
            spec[k] = data[k]
    return spec, None


def parse_chat_blocks(text, key):
    """like parse_mermaid_blocks, plus ```netloom-plot fences as plot segments.

    A plot segment is {"plot": spec, "text": fence} (or "plot_error" instead
    of "plot"); it has no "src", so front ends without plot support show the
    original text. Diagram ids count mermaid blocks only.
    """
    text = str(text or "")
    segs, pos, n = [], 0, 0
    for m in CHAT_BLOCK_RE.finditer(text):
        pre = text[pos:m.start()]
        if pre:
            segs.append({"text": pre})
        if m.group(1) is not None:
            segs.append({"id": diagram_id(key, n), "src": m.group(1) + "\n"})
            n += 1
        else:
            spec, err = parse_plot_spec(m.group(2))
            seg = {"plot": spec} if spec else {"plot_error": err}
            seg["text"] = m.group(0)
            segs.append(seg)
        pos = m.end()
    if pos < len(text):
        segs.append({"text": text[pos:]})
    return segs


def read_chat_tail(project_dir, limit=CHAT_LIMIT, channel=CHAT_MAIN, talk=None):
    """channel transcript tail -> (rows, skipped) (spec §6 + G2 channels).

    Rows keep every stored field (incl. per-message scope); ts/role/text/id
    are always present. Malformed/partial lines are skipped and counted.
    Lines carrying ```mermaid fences also get "seg" segments (G3b chips).
    """
    rows, skipped = read_chat_rows(chat_path(project_dir, channel), limit, talk)
    for row in rows:
        text = str(row.get("text") or "")
        if "```mermaid" in text or "```netloom-plot" in text:
            key = "%s/%s" % (channel, row.get("id") or row.get("ts") or text[:40])
            segs = parse_chat_blocks(text, key)
            if "```mermaid" in text or any("plot" in g or "plot_error" in g for g in segs):
                row["seg"] = segs
    return rows, skipped


def _turn_usage(value):
    """a stored row usage -> (input, output, cost|None), or None when unusable."""
    if not isinstance(value, dict):
        return None
    counts = []
    for key in ("input_tokens", "output_tokens"):
        n = value.get(key)
        if isinstance(n, bool) or not isinstance(n, (int, float)) or n < 0:
            return None
        counts.append(n)
    cost = value.get("cost")
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or cost < 0:
        cost = None
    return counts[0], counts[1], cost


def cost_sum(costs):
    """Sum of costs without float noise: 0.1 + 0.2 is 0.3, not 0.30000000000000004.

    Ten decimals keep the smallest per-turn costs (fractions of a micro-dollar)
    and drop the binary rounding error of the addition.
    """
    return round(math.fsum(costs), 10)


def chat_usage_total(project_dir, channel=CHAT_MAIN):
    """usage of the whole channel transcript -> total dict, or None without usage.

    Sums the stored per-turn usage of every row (not just the served tail).
    Rows without usable usage are left out, not counted as zero. The total
    carries a cost only when every counted turn has one.
    """
    rows, _ = read_chat_rows(chat_path(project_dir, channel), limit=None)
    turns = [u for u in (_turn_usage(r.get("usage")) for r in rows) if u]
    if not turns:
        return None
    inp, out = sum(t[0] for t in turns), sum(t[1] for t in turns)
    total = {"input_tokens": inp, "output_tokens": out, "tokens": inp + out,
             "turns": len(turns)}
    if all(t[2] is not None for t in turns):
        total["cost"] = cost_sum(t[2] for t in turns)
        total["currency"] = "USD"
    return total


CHAT_NAME_WORDS = 6


def channel_name(channel, stored, rows):
    """readable thread name: stored name, else the first words of the first user
    message, else "New chat" ("Main chat" for main). Never the raw id."""
    if stored:
        return stored
    if channel == CHAT_MAIN:
        return "Main chat"
    for row in rows:
        if row.get("role") == "user":
            words = str(row.get("text") or "").split()
            if words:
                name = " ".join(words[:CHAT_NAME_WORDS])
                return name + "\u2026" if len(words) > CHAT_NAME_WORDS else name
            break
    return "New chat"


def list_channels(project_dir):
    """all chat channels -> switcher rows {id,label,count,updated,scope,last,
    name,last_activity,messages,tokens,archived}. Read-only."""
    import chat_threads
    entries = [(CHAT_MAIN, chat_path(project_dir, CHAT_MAIN))]
    chats = state_path(project_dir, "chats")
    for path in sorted(glob.glob(os.path.join(chats, "*.jsonl"))):
        cid = os.path.splitext(os.path.basename(path))[0]
        if CHANNEL_ID_RE.fullmatch(cid):
            entries.append((cid, path))
    out = []
    for cid, path in entries:
        all_rows, _ = read_chat_rows(path, limit=None)
        rows = all_rows[-CHAT_LIMIT:]
        last = rows[-1] if rows else None
        meta = chat_threads.read_meta(project_dir, cid)
        usage = chat_usage_total(project_dir, cid)
        out.append({"id": cid, "label": cid if cid != CHAT_MAIN else "main",
                    "count": len(rows),
                    "updated": (last or {}).get("ts"),
                    "scope": clean_scope((last or {}).get("scope") or []),
                    "last": str((last or {}).get("text") or "")[:80],
                    "name": channel_name(cid, meta["name"], all_rows),
                    "last_activity": (all_rows[-1].get("ts") if all_rows else None),
                    "messages": len(all_rows),
                    "tokens": usage["tokens"] if usage else 0,
                    "archived": meta["archived"]})
    return out


def read_dispatch(project_dir):
    """<project>/.netloom/inbox/*.json -> ({id: status}, errors) — defensive mirror.

    Unreadable/non-JSON files are left out of the map but reported in errors;
    never raises.
    """
    out, errors = {}, []
    inbox = state_path(project_dir, "inbox")
    for path in sorted(glob.glob(os.path.join(inbox, "*.json"))):
        name = os.path.basename(path)
        row = read_json(path)
        if not isinstance(row, dict):
            errors.append(name + ": unreadable")
        elif row.get("id"):
            out[str(row["id"])] = str(row.get("status") or "new")
        else:
            errors.append(name + ": no id")
    return out, errors


def read_gate(project_dir):
    """.netloom/workflow/gate.json + answer.json -> status.json.gate or None (§3/§7)."""
    wf = state_path(project_dir, "workflow")
    gate = read_json(os.path.join(wf, "gate.json"))
    if not isinstance(gate, dict) or not gate.get("id"):
        return None
    answer = read_json(os.path.join(wf, "answer.json"))
    answered = bool(isinstance(answer, dict)
                    and str(answer.get("id")) == str(gate.get("id")))
    out = {
        "id": str(gate.get("id")),
        "kind": gate.get("kind"),
        "question": gate.get("question"),
        "choices": gate.get("choices") or [],
        "stage": gate.get("stage"),
        "answered": answered,
    }
    if gate.get("kind") == "agent_question":
        out.update(asked=gate.get("asked"), options=gate.get("options") or [],
                   recommended=gate.get("recommended"))
    if answered:
        out["answer"] = {"choice": str(answer.get("choice") or ""),
                         "comment": str(answer.get("comment") or "")}
    return out


def read_verify(project_dir):
    """.netloom/workflow/verify.json -> status.json.verify or None (§3)."""
    ver = read_json(os.path.join(state_path(project_dir, "workflow"), "verify.json"))
    if not isinstance(ver, dict):
        return None
    failing = []
    for chk in ver.get("checks") or []:
        if not isinstance(chk, dict):
            continue
        exit_ok = chk.get("exit") in (0, None)
        verdict_ok = str(chk.get("verdict", "")).lower() in ("", "pass")
        if not (exit_ok and verdict_ok):
            failing.append(str(chk.get("name") or "?"))
    return {"ok": bool(ver.get("ok")), "failing": failing}


def read_runs(project_dir, limit=RUNS_LIMIT):
    """.netloom/activity.jsonl -> runs[] (spec §3: ts, tool, label, exit, duration_s…)."""
    path = activity_path(project_dir)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return []
    known = {"ts", "tool", "detail", "exit", "duration_s", "label"}
    rows = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        ts, sort_key = parse_ts(row.get("ts"))
        tool = str(row.get("tool") or "")
        rows.append({
            "ts": ts, "tool": tool,
            "label": str(row.get("label") or SCRIPT_LABELS.get(tool, tool or "run")),
            "exit": row.get("exit"),
            "duration_s": row.get("duration_s"),
            "detail": str(row.get("detail") or ""),
            "metrics": {str(k): v for k, v in row.items() if k not in known},
            "_sort": sort_key,
        })
    rows.sort(key=lambda r: -r["_sort"])
    return [{k: v for k, v in r.items() if k != "_sort"} for r in rows]


def read_freerouting():
    """freerouting.log tail -> (fr, conv); (None, None) when the log has no run.
    Lines: 'Optimizer pass #N: optimizer score A -> B', 'router score: X,
    incomplete connections: N, clearance violations: M', \"Job '…' finished with
    state: …\" (shape verified on a real run). conv = per-route-iteration series."""
    try:
        with open(FROUT_LOG, "r", encoding="utf-8", errors="replace") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - 262144))
            text = fh.read()
    except OSError:
        return None, None
    fr = {"pass": None, "score": None, "score_before": None, "router_score": None,
          "unconn": None, "viol": None, "state": None, "active": False}
    try:
        fr["last_line_ts"] = os.path.getmtime(FROUT_LOG)   # fallback
    except OSError:
        fr["last_line_ts"] = None
    conv = {"score": [], "unconn": [], "drc": []}
    job_open = False
    for line in text.splitlines():
        m = FR_TS_RE.match(line)
        line_ts = m.group(1) if m else None
        m = FR_PASS_RE.search(line)
        if m:
            fr["pass"] = int(m.group(1))
            fr["score_before"] = str(m.group(2))
            fr["score"] = str(m.group(3))
            if line_ts:
                fr["last_line_ts"] = line_ts
            try:
                conv["score"].append(float(m.group(3)))
            except ValueError:
                pass
            job_open = True
        m = FR_AUTO_RE.search(line)
        if m:
            if m.group(1) is not None:
                fr["pass"] = int(m.group(1))
            if fr["score_before"] is None:
                fr["score_before"] = str(m.group(2))
            fr["score"] = str(m.group(2))
            fr["router_score"] = str(m.group(2))
            fr["unconn"] = int(m.group(3))
            fr["viol"] = int(m.group(4))
            if line_ts:
                fr["last_line_ts"] = line_ts
            try:
                conv["score"].append(float(m.group(2)))
            except ValueError:
                pass
            conv["unconn"].append(int(m.group(3)))
            conv["drc"].append(int(m.group(4)))
            job_open = True
        # one log line can carry both shapes ("... -> B (…), router score: X, …")
        m = FR_ROUT_RE.search(line)
        if m:
            fr["router_score"] = str(m.group(1))
            if fr["score"] is None:
                fr["score"] = str(m.group(1))
            fr["unconn"] = int(m.group(2))
            fr["viol"] = int(m.group(3))
            if line_ts:
                fr["last_line_ts"] = line_ts
            conv["unconn"].append(int(m.group(2)))
            conv["drc"].append(int(m.group(3)))
            continue
        m = FR_JOB_RE.search(line)
        if m:
            fr["state"] = m.group(1).strip()
            job_open = False
            if line_ts:
                fr["last_line_ts"] = line_ts
    fr["active"] = job_open
    if fr["pass"] is None and fr["score"] is None and fr["state"] is None:
        return None, None
    if not conv["score"]:
        conv = None
    return fr, conv


def whitelisted_report(rel_path):
    """reports/*.json whitelist: drc-*.json, erc.json, route.json, fab.json
    (plus the mirrored <name>-drc.json pipeline naming)."""
    base = os.path.basename(rel_path)
    if not base.endswith(".json"):
        return False
    stem = base[:-5]
    for name in REPORT_NAMES:
        if stem == name or stem.startswith(name + "-") or stem.endswith("-" + name):
            return True
    return False


def summarize_report(path, max_pairs=5):
    """report json -> {key: str} key-number chips (page never fetches reports)."""
    data = read_json(path)
    if not isinstance(data, dict):
        return None
    out = {}
    for key, val in data.items():
        if len(out) >= max_pairs:
            break
        if isinstance(val, bool):
            out[key] = "yes" if val else "no"
        elif isinstance(val, (int, float)):
            out[key] = str(val)
        elif isinstance(val, list):
            out[key] = "%d" % len(val)
        elif isinstance(val, dict):
            for k2, v2 in list(val.items())[:2]:
                if isinstance(v2, (int, float)) and len(out) < max_pairs:
                    out["%s %s" % (key, k2)] = str(v2)
        elif isinstance(val, str) and len(val) <= 24:
            out[key] = val
    return out or None


def drc_error_count(project_dir):
    """newest whitelisted DRC report -> severity-error violations (0 = clean
    or no report yet); same reports/ lookup the DRC pane uses."""
    hits = [path for path in
            glob.glob(os.path.join(project_dir, "reports", "*.json"))
            if whitelisted_report(path)
            and "drc" in os.path.basename(path).lower()]
    if not hits:
        return 0
    data = read_json(max(hits, key=lambda path: os.stat(path).st_mtime)) or {}
    violations = data.get("violations") or []
    if violations:
        return sum(1 for v in violations
                   if isinstance(v, dict) and v.get("severity") == "error")
    return int(((data.get("counts") or {}).get("error")) or 0)


def read_reports(project_dir):
    """reports/*.json -> [{file, ts, summary}] (whitelist only, card GOAL D)."""
    out = []
    for path in sorted(glob.glob(os.path.join(project_dir, "reports", "*.json"))):
        rel = os.path.relpath(path, project_dir)
        if not whitelisted_report(rel):
            continue
        try:
            ts = clock(os.path.getmtime(path))
        except OSError:
            ts = None
        out.append({"file": rel, "ts": ts, "summary": summarize_report(path) or {}})
    return out


# ---- SIM: stdlib .raw parser (ascii + binary) ------------------------------ #
# Provenance: rawfile layout per the ngspice/LTspice rawfile description
# (text header, 'Binary:'/'Values:' data sections, point-major doubles; the
# ngspice -r output of scripts/netloom/spice_run.py --want-raw is the reference).
# numpy exists on this machine but the viewer stays stdlib-only (struct).

RAW_UNITS = {"time": "s", "frequency": "Hz", "voltage": "V", "current": "A"}


def _raw_kind(plot):
    p = (plot or "").lower()
    if "transient" in p:
        return "tran"
    if p.startswith("ac") or "ac analysis" in p:
        return "ac"
    if "operating" in p:
        return "op"
    if "dc" in p:
        return "dc"
    return (p.split()[0] if p else "plot")


def parse_rawfile(path):
    """.raw -> {kind, points, x{name,unit,v}, series[{name,unit,color,y}]} | None."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    low = data.lower()
    i_bin, i_val = low.find(b"binary:"), low.find(b"values:")
    if i_bin < 0 and i_val < 0:
        return None
    def after(marker_at):
        # skip the line break after "Binary:" / "Values:" - binary data must
        # not start one byte late (whitespace is already skipped in ascii mode)
        b = data[marker_at + 7:]
        if b.startswith(b"\r\n"):
            return b[2:]
        if b[:1] in (b"\n", b"\r"):
            return b[1:]
        return b

    if i_bin >= 0 and (i_val < 0 or i_bin < i_val):
        header, body, ascii_mode = data[:i_bin], after(i_bin), False
    else:
        header, body, ascii_mode = data[:i_val], after(i_val), True
    text = header.decode("utf-8", "replace")

    def field(name):
        m = re.search(r"^%s\s*:\s*(.*)$" % re.escape(name), text, re.I | re.M)
        return m.group(1).strip() if m else ""

    try:
        nvars = int(field("No. Variables") or 0)
        npts = int(field("No. Points") or 0)
    except ValueError:
        return None
    if not nvars or not npts:
        return None
    kind = _raw_kind(field("Plotname"))
    flags = field("Flags").lower()
    cplx = "complex" in flags

    names, units = [], []
    vblock = re.split(r"Variables:", text, flags=re.I)
    vtext = vblock[-1] if len(vblock) > 1 else ""
    for vline in vtext.splitlines():
        parts = vline.split()
        if len(parts) >= 3 and parts[0].isdigit():
            names.append(parts[1])
            units.append(RAW_UNITS.get(parts[2].lower(), ""))
    if len(names) < nvars:
        for k in range(len(names), nvars):
            names.append("v%d" % k)
            units.append("")

    per = 2 if cplx else 1
    vals = []
    if ascii_mode:
        toks = body.split()
        i, need = 0, nvars * per
        while i < len(toks) and len(vals) < npts * need:
            i += 1                      # skip the point index token
            chunk = toks[i:i + need]
            if len(chunk) < need:
                break
            try:
                vals.extend(float(t) for t in chunk)
            except ValueError:
                break
            i += need
        if len(vals) < npts * need:
            npts = len(vals) // need or 1
            vals = vals[:npts * need]
    else:
        need = npts * nvars * per
        try:
            vals = list(struct.unpack_from("<%dd" % need, body, 0))
        except struct.error:
            try:
                half = npts * nvars * per // 2
                vals = list(struct.unpack_from("<%df" % (npts * nvars * per), body, 0))
            except struct.error:
                return None

    stride = nvars * per
    def col(k):
        out = []
        for p in range(npts):
            base = p * stride + k * per
            if cplx:
                re_, im = vals[base], vals[base + 1]
                mag = (re_ * re_ + im * im) ** 0.5
                out.append(20.0 * math.log10(mag) if kind == "ac" and mag > 0 else mag)
            else:
                out.append(vals[base])
        return out

    # decimate huge series before serving (spec: > 50k points)
    def dec(arr):
        if len(arr) <= SIM_POINTS_MAX:
            return arr
        step = -(-len(arr) // SIM_POINTS_MAX)
        out = arr[::step]
        if out[-1] != arr[-1]:
            out.append(arr[-1])
        return out

    measures = {}
    series = []
    if kind == "op" or npts < 2:
        for k in range(1, nvars):
            y = col(k)
            measures[names[k]] = ("%g %s" % (y[0], units[k])).strip()
        return {"kind": "op", "points": npts, "x": None,
                "series": [], "measures": measures}

    x = {"name": names[0], "unit": units[0], "v": dec(col(0)),
         "log": kind == "ac"}
    for k in range(1, nvars):
        y = dec(col(k))
        series.append({"name": names[k], "unit": ("dB" if kind == "ac" and cplx
                                                  else units[k]),
                       "color": TRACE_COLORS[(k - 1) % len(TRACE_COLORS)], "y": y})
    return {"kind": kind, "points": npts, "x": x, "series": series}


# ---- export artifacts (spec §8) ------------------------------------------- #

def project_files(project_dir):
    out = []
    for ext in (".kicad_sch", ".kicad_pcb", ".kicad_pro"):
        hit = newest_file(project_dir, "*" + ext)
        if hit:
            out.append(hit)
    return out


def find_decks(project_dir):
    """sim decks (*.cir) under <project>/sim/ or the project root (rel paths)."""
    out = set()
    for base in ("", SIM_DIR):
        for path in glob.glob(os.path.join(project_dir, base, "*.cir")):
            if os.path.isfile(path):
                out.add(os.path.relpath(path, project_dir).replace(os.sep, "/"))
    return sorted(out)


def validate_deck(project_dir, requested):
    """requested deck -> project-relative path or None (trust boundary: exact
    match against the discovered deck list; never leaves the project dir)."""
    requested = (requested or "").replace("\\", "/")
    return requested if requested in find_decks(project_dir) else None


def sim_files(project_dir):
    """decks + newest rawfile: <project>/sim/ first, project root fallback."""
    sim = os.path.join(project_dir, SIM_DIR)
    cirs = sorted(glob.glob(os.path.join(sim, "*.cir"))) or \
        sorted(glob.glob(os.path.join(project_dir, "*.cir")))
    raws = sorted(glob.glob(os.path.join(sim, "*.raw"))) or \
        sorted(glob.glob(os.path.join(project_dir, "*.raw")))
    newest_raw = max(raws, key=lambda p: os.stat(p).st_mtime) if raws else None
    return cirs, newest_raw


def sim_graphs_path(project_dir):
    """<project>/sim/graphs.json — named saved SIM graphs (G3a)."""
    return os.path.join(project_dir, SIM_DIR, SIM_GRAPHS_FILE)


def sim_graphs_load(project_dir):
    """graphs.json -> {"graphs": {name: state}}; empty store when absent or bad."""
    blob = read_json(sim_graphs_path(project_dir))
    graphs = blob.get("graphs") if isinstance(blob, dict) else None
    if not isinstance(graphs, dict):
        return {"graphs": {}}
    out = {}
    for name, state in graphs.items():
        if (isinstance(name, str) and GRAPH_NAME_RE.fullmatch(name)
                and isinstance(state, dict)):
            out[name] = state
    return {"graphs": out}


# ---- G3c: sim probe markers (netlist -> schematic pin coordinates) -------- #
# Reuses the existing kicadxml netlist export (kicad_netlist.py) for net -> pin
# connectivity and kicad_topology's sexpr reader for symbol positions; there is
# no hand-rolled .kicad_sch s-expression parsing here.

def norm_net(name):
    """normalize a net / probe node name for matching (drop the sheet-path '/')."""
    n = (name or "").strip()
    return n[1:] if n.startswith("/") else n


def probe_node(series_name):
    """'V(out)' -> 'out', 'I(R1)' -> 'R1'; bare names pass through unchanged."""
    s = (series_name or "").strip()
    m = re.match(r"^[vViI]\((.+)\)$", s)
    return m.group(1) if m else s

_PROBE_TOKEN_RE = re.compile(r"\b[vi]\(([^)]+)\)", re.I)


def sim_probe_nodes(project_dir):
    """probed node names, in order of appearance, from .probe/.meas lines in the
    newest sim deck; [] when there is no deck or no such lines."""
    cirs, _ = sim_files(project_dir)
    if not cirs:
        return []
    try:
        deck = max(cirs, key=lambda p: os.stat(p).st_mtime)
        text = open(deck, encoding="utf-8", errors="replace").read()
    except OSError:
        return []
    nodes, seen = [], set()
    for line in text.splitlines():
        low = line.lstrip().lower()
        if not (low.startswith(".probe") or low.startswith(".meas")):
            continue
        for m in _PROBE_TOKEN_RE.finditer(line):
            node = norm_net(m.group(1).strip())
            if node and node not in seen:
                seen.add(node)
                nodes.append(node)
    return nodes


def netlist_pin_map(netlist_xml_text, positions):
    """kicadxml netlist connectivity joined to schematic component positions.

    netlist_xml_text: output of kicad_netlist.py --format kicadxml (XML text).
    positions: {ref: (x, y)} symbol coordinates (kicad_topology.sch_positions).

    Returns {norm_net(net_name): [{"ref","pin","x","y"}, ...]} -- one entry per
    pin on the net whose component has a known position. Keys are normalized so
    sim .probe/.meas node names match regardless of a leading sheet-path '/'.
    """
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(netlist_xml_text)
    except ET.ParseError:
        return {}
    out = {}
    for net in root.iter("net"):
        key = norm_net(net.get("name", ""))
        for node in net.findall("node"):
            ref = node.get("ref")
            pos = positions.get(ref) if ref else None
            if pos is None:
                continue
            out.setdefault(key, []).append(
                {"ref": ref, "pin": node.get("pin"),
                 "x": float(pos[0]), "y": float(pos[1])})
    return out


_PAPER_MM = {"A5": (210, 148), "A4": (297, 210), "A3": (420, 297),
             "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841),
             "A": (279, 216), "B": (432, 279), "C": (559, 432),
             "USLetter": (279, 216), "USLegal": (356, 216),
             "USLedger": (432, 279)}


def sch_page_size(sch):
    """(width, height) in mm of the schematic page (default A4), read through
    the existing sexpr reader -- no hand-rolled s-expression parsing."""
    try:
        import kicad_topology
        root = kicad_topology.sexpr(open(sch, encoding="utf-8").read())[0]
    except Exception:
        return [297.0, 210.0]
    for node in kicad_topology._tags(root, "paper"):
        if len(node) < 2:
            continue
        name = str(node[1])
        if name in _PAPER_MM:
            w, h = _PAPER_MM[name]
            return [float(w), float(h)]
        if len(node) >= 4:
            try:
                return [float(node[2]), float(node[3])]
            except ValueError:
                pass
    return [297.0, 210.0]


def _graph_range(value):
    """[lo, hi] ascending numeric pair -> [float, float]; anything else -> None."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        lo, hi = float(value[0]), float(value[1])
    except (TypeError, ValueError):
        return None
    if not lo < hi or abs(lo) > 1e300 or abs(hi) > 1e300:
        return None
    return [lo, hi]


def _sim_graphs_write(project_dir, data):
    path = sim_graphs_path(project_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def sim_graph_save(project_dir, name, state):
    """upsert one named graph; returns the stored entry, None on bad input."""
    name = str(name or "").strip()
    if not GRAPH_NAME_RE.fullmatch(name) or not isinstance(state, dict):
        return None
    try:
        an = max(0, min(99, int(state.get("an") or 0)))
    except (TypeError, ValueError):
        an = 0
    show = state.get("show")
    entry = {
        "kind": str(state.get("kind") or "")[:32],
        "an": an,
        "show": [str(s)[:128] for s in show if isinstance(s, str)][:64]
                if isinstance(show, list) else [],
        "xlog": bool(state.get("xlog")),
        "ylog": bool(state.get("ylog")),
        "xrange": _graph_range(state.get("xrange")),
        "yrange": _graph_range(state.get("yrange")),
        "saved": fmt_clock_ts(),
    }
    data = sim_graphs_load(project_dir)
    data["graphs"][name] = entry
    _sim_graphs_write(project_dir, data)
    return entry


def sim_graph_delete(project_dir, name):
    """drop one named graph; True when it was there."""
    name = str(name or "").strip()
    data = sim_graphs_load(project_dir)
    if name not in data["graphs"]:
        return False
    del data["graphs"][name]
    _sim_graphs_write(project_dir, data)
    return True


def diagrams_dir(project_dir):
    """<project>/.netloom/diagrams — mermaid sources stored as <id>.mmd (G3b)."""
    return state_path(project_dir, "diagrams")


def diagram_load_all(project_dir):
    """.netloom/diagrams/*.mmd -> {id: src}; unreadable/foreign names skipped."""
    out = {}
    for path in glob.glob(os.path.join(diagrams_dir(project_dir), "*.mmd")):
        did = os.path.splitext(os.path.basename(path))[0]
        if not DIAGRAM_ID_RE.fullmatch(did):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                out[did] = fh.read()
        except OSError:
            continue
    return out


def diagram_save(project_dir, did, src):
    """write one <id>.mmd (atomic); True on success. Junk ids, empty or
    oversized sources are rejected and never reach the store."""
    did = str(did or "")
    src = str(src or "")
    if not DIAGRAM_ID_RE.fullmatch(did) or not src or len(src) > DIAGRAM_SRC_MAX:
        return False
    path = os.path.join(diagrams_dir(project_dir), did + ".mmd")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(src)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def sim_measures_json(sim_dir):
    """newest measures json in <project>/sim — graphs.json never wins (G3a)."""
    paths = [p for p in glob.glob(os.path.join(sim_dir, "*.json"))
             if os.path.basename(p) != SIM_GRAPHS_FILE]
    if not paths:
        return None
    return max(paths, key=lambda p: os.stat(p).st_mtime)


def fab_files(project_dir):
    out = []
    for base in (os.path.join(project_dir, "fab"), project_dir):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            if dirpath != base and base == project_dir:
                dirnames[:] = []           # root fallback: flat only
            for name in sorted(filenames):
                if os.path.splitext(name)[1].lower() in GERBER_EXTS:
                    out.append(os.path.join(dirpath, name))
        if out:
            break
    return out


def file_size(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return None


def norm_layer(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _agent_made(project_dir, porcelain):
    """True when the design files about to be committed were all last written
    by the agent (the version list of each file says who, and the file on disk
    must still be that version: a KiCad save records none)."""
    import file_history
    files = [ln[3:].strip().strip('"') for ln in porcelain.splitlines() if len(ln) > 3]
    design = [f for f in files if f.endswith((".kicad_sch", ".kicad_pcb"))]
    if not design:
        return False
    return all(file_history.written_by_agent(project_dir, rel) for rel in design)


def git_autocommit(project_dir):
    """Snapshot an existing repository. A folder without one gets a repository
    only after the user answered "yes" to the version-history question (or
    turned the snapshot switch on); a missing or "no" answer creates nothing.

    ponytail: one shared history, snapshot on the 5s dirty check;
    per-run commits with richer messages if it ever grows."""
    try:
        import view_git
        if not view_git.auto_enabled(project_dir):
            return                            # the user stages and commits by hand
        # a directory inside an existing work tree (a sample of this repo, a
        # vendored project) must not get its own .git: a nested repo hides its
        # files from the parent and doubles every commit
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                             cwd=project_dir, capture_output=True, text=True,
                             timeout=15)
        if (top.returncode == 0
                and os.path.realpath(top.stdout.strip())
                != os.path.realpath(project_dir)):
            return
        if not os.path.isdir(os.path.join(project_dir, ".git")):
            if not view_git.may_create_repo(project_dir):
                return
            subprocess.run(["git", "init", "-q"], cwd=project_dir, check=True,
                           capture_output=True, timeout=15)
        view_git.exclude_local_state(project_dir)
        # a merge in progress or an unmerged file: `add -A` would commit git's
        # conflict markers; wait until the user commits or aborts the merge
        if os.path.exists(os.path.join(project_dir, ".git", "MERGE_HEAD")):
            return
        unmerged = subprocess.run(["git", "ls-files", "--unmerged"], cwd=project_dir,
                                  capture_output=True, text=True, timeout=15)
        if unmerged.returncode != 0 or unmerged.stdout.strip():
            return
        st = subprocess.run(["git", "status", "--porcelain"], cwd=project_dir,
                            capture_output=True, text=True, timeout=15)
        if not st.stdout.strip():
            return
        subprocess.run(["git", "add", "-A"], cwd=project_dir, check=True,
                       capture_output=True, timeout=60)
        try:
            agent = _agent_made(project_dir, st.stdout)
        except Exception:
            agent = False
        name, email = ((view_git.AGENT_NAME, view_git.AGENT_EMAIL) if agent
                       else ("netloom", "netloom@local"))
        subprocess.run(["git", "-c", "user.name=" + name, "-c", "user.email=" + email,
                        "commit", "-q", "-m", "auto: snapshot " + fmt_clock_ts(),
                        "--author=%s <%s>" % (name, email)],
                       cwd=project_dir, check=True, capture_output=True, timeout=60)
    except Exception:
        pass                                  # git optional; viewer must not break


def fmt_clock_ts():
    return datetime.now().isoformat(timespec="seconds")


# ---- chat send + gate answer (the viewer's only writes) -------------------- #

# Immediate dispatch: create the kanban card NOW instead of waiting for the
# 60s netloom-inbox-dispatch cron (job 9118f560dbec). We call kanban_db.create_task
# directly over ssh (the hermes CLI costs ~19s just to import on the NAS); the
# card template below mirrors netloom-inbox-dispatch.py -- keep the two in sync.
# Dedupe: create_task returns the existing card for an idempotency_key
# (netloom-chat-<id>) instead of a duplicate, and on success we flip the inbox file
# to "dispatched", which the cron scanner skips (it only picks status "new").
# Failure anywhere -> log and leave the file "new"; the cron dispatches it later
# with the same idempotency key, so at most one card either way.
# -u hermes matters: ssh uses the passwd home for ~/.ssh, and only the hermes
# user's /opt/data/.ssh/known_hosts trusts the Mac; root's is empty.
# The Hermes host comes from the environment: NETLOOM_HERMES_SSH (user@host) and
# NETLOOM_HERMES_SSH_KEY (an identity file, optional). Unset: no immediate
# dispatch, the inbox file waits for the cron path.
def _dispatch_cmd():
    target = os.environ.get("NETLOOM_HERMES_SSH", "").strip()
    if not target:
        return None
    cmd = ["ssh", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8"]
    key = os.environ.get("NETLOOM_HERMES_SSH_KEY", "").strip()
    if key:
        cmd += ["-i", os.path.expanduser(key)]
    return cmd + [target, "docker exec -u hermes -i hermes python3 -"]

_DISPATCH_SCRIPT = r'''
import json, sqlite3
from hermes_cli import kanban_db as kb
d = json.loads(%r)
title = "Viewer chat: " + " ".join(d["message"].split())[:60]
body = (d["message"] + "\n\nProject: " + d["project"] + "\nRequest-id: " + d["id"] +
        "\n\nRead DESIGN-STATE.md and .netloom/chat.jsonl, treat the message as a "
        "change/continue request, do the work per the pcb-design-workflow "
        "skill, narrate in .netloom/chat.jsonl.")
# plain connect: kbc.connect_closing's init/checkpoint lifecycle costs 25-33s
# while kanban workers run; create_task only needs the already-initialised db.
conn = sqlite3.connect("/opt/data/kanban.db", isolation_level=None, timeout=30)
conn.execute("PRAGMA busy_timeout=30000")
tid = kb.create_task(conn, title=title, body=body,
                         assignee="electronics-engineer",
                         created_by="netloom-inbox-dispatch", priority=1,
                         idempotency_key="netloom-chat-" + d["id"],
                         skills=["pcb-design-workflow", "pcb-routing"])
print(tid)
'''


def _flip_dispatched(project_dir, msg_id, card):
    """mark .netloom/inbox/<id>.json dispatched so the 60s cron scanner skips it."""
    p = os.path.join(state_path(project_dir, "inbox"), msg_id + ".json")
    d = read_json(p)
    if isinstance(d, dict):
        d.update({"status": "dispatched", "card": card})
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False)
        os.replace(tmp, p)


def _dispatch_worker(project_dir, msg_id, payload):
    try:
        r = subprocess.run(_dispatch_cmd(), capture_output=True, text=True,
                           input=_DISPATCH_SCRIPT % json.dumps(payload),
                           timeout=20)
        card = (r.stdout or "").strip().splitlines()
        if r.returncode == 0 and card and card[-1].startswith("t_"):
            _flip_dispatched(project_dir, msg_id, card[-1])
        else:
            print("netloom: dispatch rc=%d: %s" % (r.returncode,
                  (r.stderr or "")[:200]), file=sys.stderr, flush=True)
    except Exception as exc:
        print("netloom: immediate dispatch failed: %s" % exc,
              file=sys.stderr, flush=True)          # cron fallback still runs


def dispatch_now(project_dir, msg_id, payload):
    """Fire the Hermes inbox->kanban create now; never blocks or fails /send.
    NETLOOM_NO_DISPATCH=1 (test servers) leaves the message to the cron path."""
    if os.environ.get("NETLOOM_NO_DISPATCH") or _dispatch_cmd() is None:
        return
    try:
        threading.Thread(target=_dispatch_worker,
                         args=(project_dir, msg_id, payload),
                         daemon=True).start()
    except Exception as exc:
        print("netloom: dispatch thread failed: %s" % exc,
              file=sys.stderr, flush=True)


def chat_send(project_dir, text, msg_id, channel=CHAT_MAIN, scope=None, attachments=None):
    """append the channel transcript + write .netloom/inbox/<id>.json.

    The inbox file keeps the dispatcher cron contract {id, ts, project,
    message, status} and adds channel + scope (which project files the
    message concerns) as extra fields.
    """
    channel = channel if valid_channel_id(channel) else CHAT_MAIN
    row = {"ts": fmt_clock_ts(), "role": "user", "text": text, "id": msg_id,
           "channel": channel, "scope": clean_scope(scope)}
    if attachments:
        row["attachments"] = attachments
    path = chat_path(project_dir, channel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    inbox = {"id": msg_id, "ts": row["ts"],
             "project": os.path.basename(os.path.abspath(project_dir)),
             "message": text, "status": "new",
             "channel": channel, "scope": row["scope"]}
    os.makedirs(state_path(project_dir, "inbox"), exist_ok=True)
    target = os.path.join(state_path(project_dir, "inbox"), msg_id + ".json")
    tmp = target + ".tmp"                        # atomic: temp + os.replace
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(inbox, fh, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, target)
    dispatch_now(project_dir, msg_id, inbox)  # ~seconds; cron is fallback
    return row

MENTION_KINDS = ("part", "net")
MENTIONS_MAX = 32
MENTION_NAME_MAX = 120


def clean_mentions(raw):
    """the well-formed, de-duplicated, capped part/net mentions of a request."""
    out, seen = [], set()
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        kind, name = entry.get("kind"), entry.get("name")
        if kind not in MENTION_KINDS or not isinstance(name, str):
            continue
        name = name.strip()
        if (not name or len(name) > MENTION_NAME_MAX
                or any(ord(c) < 32 or c in "\x7f\x85\u2028\u2029" for c in name)
                or (kind, name) in seen):
            continue
        seen.add((kind, name))
        out.append({"kind": kind, "name": name})
        if len(out) == MENTIONS_MAX:
            break
    return out


def chat_append(project_dir, text, msg_id, channel=CHAT_MAIN, role="agent",
                scope=None, items=None, mentions=None, attachments=None, extra=None,
                model=None, usage=None, tool=None):
    """append one transcript row only (no inbox, no kanban dispatch).

    The v5 in-process agent's chat_send-equivalent: the old page keeps
    chat_send (inbox + NAS dispatch); the agent narrates to the transcript as
    role "agent" through here. `items` (selected uuids) ride along on the row,
    and `usage` (tokens, cost) on the row that closes a turn.
    """
    channel = channel if valid_channel_id(channel) else CHAT_MAIN
    row = {"ts": fmt_clock_ts(), "role": role, "text": text,
           "id": msg_id or secrets.token_hex(4),
           "channel": channel, "scope": clean_scope(scope)}
    if items:
        row["items"] = [str(i) for i in items][:MODEL_EDIT_IDS_MAX]
    if usage:
        row["usage"] = usage
    if tool:
        row["tool"] = tool
    if attachments:
        row["attachments"] = attachments
    if mentions:
        row["mentions"] = clean_mentions(mentions)
    if model and role == "agent":          # which model wrote it; older rows have none
        row["model"] = str(model)
    if extra:                              # e.g. the version of a resent message
        row.update(extra)
    path = chat_path(project_dir, channel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _CHAT_WRITE_LOCK:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


_CHAT_WRITE_LOCK = threading.Lock()    # appends vs. the rewrite that drops a queued row
AGENT_QUEUE_LOCK = threading.RLock()   # busy check + enqueue (send) vs. release + drain (turn end)
_QUEUE_OWN = ("ts", "role", "text", "id", "channel", "scope", "items", "mentions",
              "attachments", "status", "apply_mode", "steer")


def chat_queue(project_dir, channel):
    """the channel's queued agent messages (transcript rows with status queued), oldest
    first; steered messages (steer: true) go ahead of the others."""
    rows, _ = read_chat_rows(chat_path(project_dir, channel), None)
    queued = [r for r in rows if r.get("status") == "queued"]
    return [r for r in queued if r.get("steer")] + [r for r in queued if not r.get("steer")]


def _chat_drop_queued(project_dir, channel, msg_id):
    """remove the queued row `msg_id` from the transcript; its stored row, or None
    when no such row is queued (the file is then left untouched)."""
    path = chat_path(project_dir, channel)
    with _CHAT_WRITE_LOCK:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines(True)
        except OSError:
            return None
        for i, line in enumerate(lines):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("status") == "queued" and str(row.get("id")) == msg_id:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write("".join(lines[:i] + lines[i + 1:]))
                os.replace(tmp, path)
                return row
    return None


def chat_dequeue(project_dir, channel, msg_id):
    """cancel a queued message; False when it is not queued."""
    with AGENT_QUEUE_LOCK:
        return _chat_drop_queued(project_dir, channel, str(msg_id)) is not None


def _agent_queue_drain(project_dir, channel):
    """start the oldest queued message of an idle channel as the next turn: its
    row moves to the end of the transcript as a plain user row. Call with
    AGENT_QUEUE_LOCK held."""
    while not agent_turn_busy(project_dir, channel):
        queued = chat_queue(project_dir, channel)
        row = queued and _chat_drop_queued(project_dir, channel, queued[0]["id"])
        if not row:
            return
        chat_append(project_dir, row.get("text", ""), row.get("id"), channel=channel, role="user",
                    scope=row.get("scope"), items=row.get("items"), mentions=row.get("mentions"),
                    attachments=row.get("attachments"),
                    extra={k: v for k, v in row.items() if k not in _QUEUE_OWN})
        try:
            start_agent_turn(project_dir, row.get("text", ""), row.get("id"), channel,
                             row.get("items") or [], row.get("apply_mode") or "review",
                             mentions=row.get("mentions"), skill=row.get("skill"))
        except Exception as exc:             # the next queued message still gets its turn
            chat_append(project_dir, "agent error: %s" % exc, None, channel=channel, role="agent")


_AGENT_TURNS = {}          # (project, channel) -> [cancel Event, ...] of running turns
_AGENT_TURNS_GEN = {}      # project -> counter, bumped on every start / end of a turn
_AGENT_TURNS_LOCK = threading.Lock()
_AGENT_TURN = threading.local()      # cancel Event of the turn on this worker thread


def _turn_key(project_dir, channel):
    return os.path.realpath(project_dir), channel


def agent_turn_busy(project_dir, channel):
    with _AGENT_TURNS_LOCK:
        return bool(_AGENT_TURNS.get(_turn_key(project_dir, channel)))


def agent_project_busy(project_dir):
    """True while any channel of the project has a running agent turn."""
    project = os.path.realpath(project_dir)
    with _AGENT_TURNS_LOCK:
        return any(key[0] == project and turns for key, turns in _AGENT_TURNS.items())


def agent_turns_generation(project_dir):
    """changes with every start and end of an agent turn (never repeats)."""
    with _AGENT_TURNS_LOCK:
        return _AGENT_TURNS_GEN.get(os.path.realpath(project_dir), 0)


def agent_turn_stop(project_dir, channel):
    """set the cancel signal of every running turn on the channel, and on the
    channels of the Parts workers of a board run on it."""
    import board_run
    channels = [channel] + board_run.worker_channels(project_dir, channel)
    with _AGENT_TURNS_LOCK:
        for name in channels:
            for cancel in _AGENT_TURNS.get(_turn_key(project_dir, name), ()):
                cancel.set()


def _agent_turn_release(key, cancel):
    with _AGENT_TURNS_LOCK:
        _AGENT_TURNS[key].remove(cancel)
        if not _AGENT_TURNS[key]:
            del _AGENT_TURNS[key]
        _AGENT_TURNS_GEN[key[0]] += 1


def start_agent_turn(project_dir, text, msg_id, channel, items, apply_mode,
                     ask=False, mentions=None, stage=None, done=None, skill=None, plan=False):
    """register a turn (busy from here on) and run _agent_worker on a thread;
    the turn is released when the worker has really ended, whatever happened.
    ask=True is a read-only turn, mentions the parts and nets named with @
    (see _agent_worker). `stage` ({"tools": [...], "steps": n}) is a staged
    turn of a board run; `done(result)` is called on the worker thread when
    the turn has ended (result: the harness result, or {"ok": False, ...}).
    `skill` names a skill whose instructions the turn follows. plan=True marks
    a Plan-mode turn: read-only, but it may fill the blocks and parts of the plan."""
    import view_projects
    if view_projects.is_preview_dir(project_dir):
        ask, plan = True, False     # a BoardRepo preview is never written, whoever started the turn
    key = _turn_key(project_dir, channel)
    cancel = threading.Event()
    with _AGENT_TURNS_LOCK:
        _AGENT_TURNS.setdefault(key, []).append(cancel)
        _AGENT_TURNS_GEN[key[0]] = _AGENT_TURNS_GEN.get(key[0], 0) + 1

    def run():
        _AGENT_TURN.cancel = cancel
        result = None
        try:
            with edit_session.turn_context(channel, msg_id):
                result = _agent_worker(project_dir, text, msg_id, channel, items,
                                       apply_mode, bool(ask), list(mentions or []),
                                       **({"stage": stage} if stage else {}),
                                       **({"skill": skill} if skill else {}),
                                       **({"plan": True} if plan and ask else {}))
        finally:
            _AGENT_TURN.cancel = None
            with AGENT_QUEUE_LOCK:         # release + drain: no send can queue in between
                _agent_turn_release(key, cancel)
                try:
                    _agent_queue_drain(project_dir, channel)
                except Exception:
                    pass
            if done is not None:           # after the release: the thread is idle again
                done(result if isinstance(result, dict)
                     else {"ok": False, "reason": "the turn ended without a result",
                           "stopped": cancel.is_set()})

    # one scheduler per project: at most agent_turns.LIMIT turns run, the rest
    # wait in order (and a thread runs one turn at a time)
    import agent_turns
    agent_turns.on_change(_agent_turns_changed)
    try:
        return agent_turns.submit(project_dir, channel, run)
    except BaseException:
        _agent_turn_release(key, cancel)
        raise


def _agent_turns_changed(project):
    """a turn was queued, started or ended: the chat push signal changes."""
    with _AGENT_TURNS_LOCK:
        _AGENT_TURNS_GEN[project] = _AGENT_TURNS_GEN.get(project, 0) + 1


def agent_turn_states(project_dir):
    """{channel: "running" | "queued"} of the threads with a turn."""
    import agent_turns
    return agent_turns.states(project_dir)


def _agent_worker(project_dir, text, msg_id, channel, items, apply_mode, ask=False,
                  mentions=None, stage=None, skill=None, plan=False):
    """run one agent turn in the background; errors become transcript lines.

    `apply_mode` is review | small | all (the old on/off flag still works).
    ask=True is a read-only turn: every harness (and the native fallback)
    gets it, and the apply mode is dropped because nothing can be applied.
    `stage` narrows the turn to a board-run stage's tools and gives it that
    stage's step budget. `skill` is a skill name: its instructions (for this
    mode and harness) go into the turn. Returns the harness result (None when
    it failed)."""
    staged = {} if not stage else {"tools": list(stage["tools"])}
    import agent_core                # lazy: agent_core imports netloom
    import activity                   # the live "what is the agent doing" feed
    import settings_store
    apply_mode = "review" if ask else agent_core.normalize_apply_mode(apply_mode)
    turn_ask = agent_core.PLAN_TURN if ask and plan else ask    # what the harnesses are given
    current = {"model": ""}           # the model of the harness running now, for its rows

    def append(*args, **kw):
        return chat_append(*args, model=current["model"], **kw)

    def publish(row):                 # the row says whose turn it is
        activity.publish(dict(row, channel=channel) if isinstance(row, dict) else row)
    if apply_mode == "all":
        activity.begin_turn(apply_mode)   # the viewer's change events name the agent
    try:
        harness = (settings_store.agent().get("harness") or "native")
        if stage and harness == "deepagents":
            harness = "native"            # DeepAgents takes no per-turn tool set
        extra_skill = {}
        if skill:
            import skills
            instructions, reason = skills.resolve(
                project_dir, skill, text, "ask" if ask else "agent", harness)
            if reason:
                append(project_dir, "skill refused: %s" % reason, secrets.token_hex(4),
                       channel=channel, role="agent", extra={"skill_refused": True})
                return {"ok": False, "reason": reason}
            extra_skill = {"skill": instructions}
        result = None
        ran = harness                     # the harness whose result we end up with
        if harness == "deepagents":
            try:
                import agent_deep
                if agent_deep.available():
                    result = agent_deep.run(project_dir, text, channel=channel,
                                            emit=lambda line, tool=None: append(
                                                project_dir, line, msg_id,
                                                channel=channel, role="agent",
                                                tool=tool),
                                            on_activity=publish,
                                            items=items, mentions=mentions,
                                            apply_mode=apply_mode,
                                            ask=ask, **extra_skill,
                                            **{k: settings_store.agent()[k]
                                               for k in ("token_budget", "cost_budget")})
                else:
                    append(project_dir,
                                "deepagents harness is not installed in this "
                                "viewer (start it with .venv-deepagents/bin/python) "
                                "— using the native loop",
                                msg_id, channel=channel, role="agent")
            except Exception as exc:
                partial = type(exc).__name__ == "DeepAgentsPartialError"
                append(project_dir,
                            ("deepagents failed after it already ran tools (%s) — "
                             "stopping; check the ghosts before retrying"
                             if partial else
                             "deepagents failed (%s) — falling back to the native loop")
                            % str(exc)[:160],
                            msg_id, channel=channel, role="agent")
                if partial:
                    return {"ok": False, "reason": str(exc)[:200]}
                result = None
        elif harness == "claude":
            import agent_claude
            if agent_claude.available():
                try:
                    import chat_threads
                    own = chat_threads.read(project_dir, channel)
                    glob = settings_store.agent()
                    model = own["model"] or agent_claude.model_setting()
                    effort = own["effort"] or (glob.get("effort")
                                               if glob.get("effort") in settings_store.EFFORTS
                                               else "")
                    current["model"] = model or "claude code default"
                    result = agent_claude.run(project_dir, text, channel=channel,
                                              emit=lambda line, usage=None, tool=None: append(
                                                  project_dir, line, msg_id,
                                                  channel=channel, role="agent",
                                                  usage=usage, tool=tool),
                                              on_activity=publish,
                                              items=items, mentions=mentions,
                                              apply_mode=apply_mode,
                                              model=model, effort=effort,
                                              on_model=lambda name: current.update(model=name),
                                              ask=turn_ask,
                                              cancel=getattr(_AGENT_TURN, "cancel", None),
                                              **staged, **extra_skill)
                except Exception as exc:
                    partial = isinstance(exc, agent_claude.ClaudeCodePartialError)
                    # without an LLM key there is no native loop to fall back to
                    fallback = not partial and agent_core.llm_config() is not None
                    append(project_dir,
                                "%s — %s" % (str(exc)[:200],
                                             "stopping; check the ghosts before retrying"
                                             if partial else
                                             "falling back to the native loop"
                                             if fallback else "nothing was changed"),
                                msg_id, channel=channel, role="agent")
                    if not fallback:
                        return {"ok": False, "reason": str(exc)[:200]}
                    result = None
            else:
                append(project_dir,
                            "claude code is not installed on this machine (or set "
                            "NETLOOM_CLAUDE_CLI) — using the native loop",
                            msg_id, channel=channel, role="agent")
        elif harness == "codex":
            import agent_codex
            if agent_codex.available():
                try:
                    import chat_threads
                    own = chat_threads.read(project_dir, channel)
                    glob = settings_store.agent()
                    effort = own["effort"] or (glob.get("effort")
                                               if glob.get("effort") in settings_store.EFFORTS
                                               else "")
                    result = agent_codex.run(project_dir, text, channel=channel,
                                             model=own["model"] or None, effort=effort,
                                             emit=lambda line, tool=None: append(
                                                 project_dir, line, msg_id,
                                                 channel=channel, role="agent",
                                                 tool=tool),
                                             on_activity=publish,
                                             items=items, mentions=mentions,
                                             apply_mode=apply_mode,
                                             ask=turn_ask, **staged, **extra_skill)
                except Exception as exc:
                    partial = isinstance(exc, agent_codex.CodexPartialError)
                    fallback = not partial and agent_core.llm_config() is not None
                    append(project_dir,
                                "%s — %s" % (str(exc)[:200],
                                             "stopping; check the ghosts before retrying"
                                             if partial else
                                             "falling back to the native loop"
                                             if fallback else "nothing was changed"),
                                msg_id, channel=channel, role="agent")
                    if not fallback:
                        return {"ok": False, "reason": str(exc)[:200]}
                    result = None
            else:
                append(project_dir,
                            "Codex is not installed on this machine (or set "
                            "NETLOOM_CODEX_CLI) — using the native loop",
                            msg_id, channel=channel, role="agent")
        if result is None:
            ran = "native"
            # a harness that fell through has its own model name: the native loop
            # takes the thread's model only when it is the harness itself
            turn = agent_core.native_turn(project_dir, channel, thread=harness == "native")
            current["model"] = turn["model"] if turn else ""
            cancel = getattr(_AGENT_TURN, "cancel", None)
            extra = {} if cancel is None else {"cancel": cancel}
            import settings_store
            cfg = settings_store.agent()
            extra.update(token_budget=cfg["token_budget"], cost_budget=cfg["cost_budget"])
            result = agent_core.run_agent(project_dir, text, channel=channel,
                                          msg_id=msg_id, items=items,
                                          mentions=mentions,
                                          apply_mode=apply_mode,
                                          on_activity=publish,
                                          turn=turn,
                                          ask=turn_ask, **extra, **staged, **extra_skill,
                                          **({"steps": stage["steps"]}
                                             if stage and stage.get("steps") else {}))
        if result.get("status") == "paused_limit":
            capped = result.get("paused") == "calls"
            # the thread keeps this: the row's `paused` field is read
            # back by the chat state (and is what a resume looks for)
            append(project_dir,
                   "%s — the handoff notes are in the plan; resume to continue from them"
                   % ("paused after %d tool calls" % _tool_call_limit(ran)
                      if capped else "paused at limit"),
                   secrets.token_hex(4), channel=channel, role="agent",
                   extra={"paused": "calls" if capped else "limit"})
        if not result.get("ok") and not result.get("stopped"):
            append(project_dir, "agent stopped: %s" % result.get("reason"),
                        secrets.token_hex(4), channel=channel, role="agent")
        return result
    except Exception as exc:
        append(project_dir, "agent error: %s" % str(exc)[:200],
                    secrets.token_hex(4), channel=channel, role="agent")
        return {"ok": False, "reason": str(exc)[:200]}
    finally:
        activity.clear_row(channel=channel)   # another thread's live row stays
        activity.end_turn()


def _tool_call_limit(harness):
    """The tool-call limit of the harness that paused a turn."""
    import agent_core
    if harness == "claude":
        import agent_claude
        return agent_claude.MAX_TOOL_CALLS
    if harness == "codex":
        import agent_codex
        return agent_codex.MAX_TOOL_CALLS
    if harness == "deepagents":
        import agent_deep
        return agent_deep.MAX_STEPS
    return agent_core.AGENT_MAX_STEPS


def gate_answer(project_dir, msg_id, choice, comment):
    """write .netloom/workflow/answer.json; stale/without-gate is ignored (§7)."""
    wf = state_path(project_dir, "workflow")
    gate = read_json(os.path.join(wf, "gate.json"))
    if not isinstance(gate, dict) or not gate.get("id"):
        return False
    if str(gate.get("id")) != str(msg_id):
        return False
    choices = gate.get("choices") or []
    own = (not choice and gate.get("kind") == "agent_question"
           and bool((comment or "").strip()))      # the user's own free-text answer
    if choices and choice not in choices and not own:
        return None                       # invalid choice -> caller sends 400
    os.makedirs(wf, exist_ok=True)
    answer = {"id": str(msg_id), "choice": choice,
              "comment": comment or "", "ts": fmt_clock_ts()}
    with open(os.path.join(wf, "answer.json"), "w", encoding="utf-8") as fh:
        json.dump(answer, fh, ensure_ascii=False)
        fh.write("\n")
    return True


# --------------------------------------------------------------------------- #
# status.json v3 feature contract (reserved keys, safe empty defaults)
# --------------------------------------------------------------------------- #

FEATURE_DEFAULTS = {
    # every key below is ALWAYS present in status.json; None = feature
    # inactive/absent (documented per key in README "status.json v3 contract")
    "copper": {"layers": {}, "board": None, "mtime": None, "generated_ts": None},
    "bom": None,
    "freerouting": None,
    "runs": [],
    "stages": [],
    "reports": [],
    "chat": {"tail": [], "dispatch": {}, "skipped": 0, "dispatch_errors": []},
    "dispatch": {},
}


def build_features(viewer):
    """Per-feature status values merged under their reserved top-level key.

    A feature lane may fill its key either inline in build_status() or via a
    sibling module view_feat_<key>.py exposing build(viewer) -> value; dict
    results are shallow-merged over the safe default, other results replace
    it. Missing module -> default; module raising -> default + one viewer.log
    line. Keys already produced by build_status are never overwritten
    (setdefault semantics in build_status).
    """
    out = {}
    for key, default in FEATURE_DEFAULTS.items():
        value = default
        try:
            mod = importlib.import_module("view_feat_" + key)
        except ImportError:
            mod = None
        if mod is not None:
            try:
                produced = mod.build(viewer)
                if produced is not None:
                    if isinstance(default, dict) and isinstance(produced, dict):
                        merged = dict(default)
                        merged.update(produced)
                        value = merged
                    else:
                        value = produced
            except Exception as exc:
                viewer.log("feature %s failed: %s" % (key, exc))
        out[key] = value
    return out


PAGE_PATH = os.path.join(HERE, "netloom_page.html")
V5_DIR = os.path.join(HERE, "v5")            # M1: v5 shell static dir
V5_FILES = ("index.html", "app.js", "app.css")


def v5_static_files(src_dir=V5_DIR):
    """[(name, path)] of the v5 shell files inside src_dir.

    Trust boundary: fixed allowlist of bare file names, and every resolved
    path must stay inside src_dir — a symlinked or foreign entry can never
    leak another file into the view dir. Missing files are skipped.
    """
    root = os.path.realpath(src_dir)
    out = []
    for name in V5_FILES:
        path = os.path.realpath(os.path.join(root, name))
        if os.path.dirname(path) == root and os.path.isfile(path):
            out.append((name, path))
    return out

# --------------------------------------------------------------------------- #
# viewer
# --------------------------------------------------------------------------- #

# ---- UI tool runs (POST /run) --------------------------------------------- #

RUN_TOOLS = {
    "erc":   ("kicad_erc.py", "*.kicad_sch", "erc"),
    "drc":   ("kicad_drc.py", "*.kicad_pcb", "drc"),
    "route": ("kicad_autoroute.py", "*.kicad_pcb", "route"),
    "fab":   ("kicad_fab.py", "*.kicad_pcb", "fab"),
    "tidy":  ("kicad_tidy.py", "*.kicad_pcb", "tidy"),
    "place": ("pcb_autoplace.py", "*.kicad_pcb", "place"),
    "sim":      ("spice_run.py", "*.cir", "sim"),
    "sim-deck": ("kicad_netlist.py", "*.kicad_sch", "simdeck"),
}
RUN_TIMEOUT = 900
STAMP_ARTIFACTS = {"fab": "fab", "erc": "erc", "drc": "drc",
                   "sim": "sim"}  # tool -> freshness artifact

POST_TOOLS = {          # extra whitelisted UI actions next to RUN_TOOLS
    "import": "part_fetch.py",
}
PART_ID_RE = re.compile(r"C\d{3,8}")


def build_part_argv(lcsc_id, project_dir):
    """POST_TOOLS['import'] + lcsc id -> fixed argv, or None (trust boundary:
    this runs a downloader; id = C + 3-8 digits, never arbitrary arguments)."""
    lcsc_id = (lcsc_id or "").strip()
    if not PART_ID_RE.fullmatch(lcsc_id):
        return None
    return [sys.executable, os.path.join(HERE, POST_TOOLS["import"]),
            "--lcsc_id", lcsc_id, "--project", project_dir, "--json"]


# ---- parts search (GET /parts) ------------------------------------------- #

PARTS_CACHE = {}        # q -> (ts, results); ponytail: one global cache, 60 s
# TTL + 200-key ceiling (drop-all on overflow), per-key TTL/eviction when it matters
PARTS_TTL = 60
PARTS_CACHE_MAX = 200
PARTS_LIMIT = 20
PARTS_QUERY_MAX = 80


def build_parts_argv(q, limit=PARTS_LIMIT, filters=None):
    """validated query -> part_search.py argv, or None (trust boundary: q lands
    in a subprocess argv; must be non-empty and <= PARTS_QUERY_MAX chars).
    `filters` is the validated dict of part_search.clean_filters; each value
    is its own argv item, written as --name=value so it is never an option."""
    q = (q or "").strip()
    if not q or len(q) > PARTS_QUERY_MAX:
        return None
    argv = [sys.executable, os.path.join(HERE, "part_search.py"), q,
            "--json", "--limit", str(limit)]
    for name in ("min_stock", "package", "manufacturer"):
        if (filters or {}).get(name) is not None:
            argv.append("--%s=%s" % (name.replace("_", "-"), filters[name]))
    if (filters or {}).get("basic_only"):
        argv.append("--basic-only")
    return argv


def build_parts_detail_argv(lcsc_id):
    """validated id -> part_search.py detail argv, or None (trust boundary:
    id lands in a subprocess argv; C + 3-8 digits, never arbitrary args)."""
    lcsc_id = (lcsc_id or "").strip()
    if not PART_ID_RE.fullmatch(lcsc_id):
        return None
    return [sys.executable, os.path.join(HERE, "part_search.py"),
            "detail", lcsc_id, "--json"]


def build_run_argv(tool, project_dir, board=None, deck=None):
    """RUN_TOOLS[tool] + design file -> argv, or None.

    Whitelist mapping only: the UI can trigger exactly these fixed
    command lines, never arbitrary commands (trust boundary). `board` (G2)
    pins the .kicad_pcb target and must resolve inside the project dir;
    `deck` (M5 sim wizard) pins a *.cir sim deck the same way. Without
    either the newest matching file is used.
    """
    spec = RUN_TOOLS.get(tool)
    if not spec:
        return None
    script, pattern, _report = spec
    if tool == "sim":
        if deck:
            pick = validate_deck(project_dir, deck)
            if not pick:
                return None
            source = os.path.join(project_dir, pick)
        else:
            decks = [os.path.join(project_dir, rel)
                     for rel in find_decks(project_dir)]
            source = (max(decks, key=lambda p: os.stat(p).st_mtime)
                      if decks else None)
    elif board and pattern == "*.kicad_pcb":
        source = project_board(project_dir, board)
    else:
        source = newest_file(project_dir, pattern)
    if not source:
        return None
    argv = [sys.executable, os.path.join(HERE, script), source, "--json"]
    if script == "kicad_fab.py":
        argv += ["-o", os.path.join(project_dir, "fab")]
    elif script == "kicad_autoroute.py":
        argv += ["-o", source]                # route in place (agent convention)
    elif script == "pcb_autoplace.py":
        argv += ["-o", source, "--project", project_dir]   # place in place
    elif script == "spice_run.py":
        argv += ["--want-raw"]                # M5 sim wizard keeps the raw file
    elif script == "kicad_netlist.py":
        stem = os.path.splitext(os.path.basename(source))[0]
        argv += ["--format", "spice", "-o",
                 os.path.join(project_dir, SIM_DIR, stem + "_netlist.cir")]
    return argv


# ---- model edit (M3): POST /model-edit request validation (trust boundary) - #

MODEL_EDIT_NUM_MAX = 1e9            # |mm| / |delta| ceiling for edit numbers
MODEL_EDIT_TEXT_MAX = 128           # label text ceiling (names/ids cap at 64)
MODEL_EDIT_IDS_MAX = 64             # items per request
MODEL_EDIT_POINTS_MAX = 64          # vertices per wire/track request
MODEL_EDIT_ITEM_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
MODEL_EDIT_REF_RE = re.compile(r"[A-Za-z0-9#][A-Za-z0-9_.:+-]{0,63}")   # R1, U1A, #PWR01
MODEL_EDIT_NET_RE = re.compile(r"[A-Za-z0-9_.+-]{1,64}")
MODEL_EDIT_EXTS = {"pcb": ".kicad_pcb", "sch": ".kicad_sch"}

MODEL_EDIT_TRACK_WIDTH = (0.05, 10.0)   # mm, set-track-width bounds

MODEL_EDIT_OPS = {                  # kind -> op -> {args: name -> rule, doc?}
    "pcb": {
        "move-items": {"args": {"ids": {"type": "ids"},
                                "dx": {"type": "num"}, "dy": {"type": "num"}},
                       "doc": "move footprints, track segments or vias by "
                              "(dx, dy) mm; ids are uuids from model.list-items "
                              "(a footprint's uuid, not its pads') or part "
                              "references (R1). Tracks do "
                              "not follow a moved footprint"},
        "move-track-endpoint": {"args": {
            "segment": {"type": "str", "id": True},
            "end": {"type": "enum", "values": ["start", "end"]},
            "to": {"type": "point"}},
            "doc": "move one end of a track segment to a point (mm)"},
        "delete-items": {"args": {"ids": {"type": "ids"}},
                         "doc": "delete board items by uuid"},
        "add-track": {"args": {"points": {"type": "points",
                                          "min": 2, "max": MODEL_EDIT_POINTS_MAX},
                               "layer": {"type": "copper", "optional": True},
                               "width": {"type": "num", "optional": True,
                                         "min": MODEL_EDIT_TRACK_WIDTH[0],
                                         "max": MODEL_EDIT_TRACK_WIDTH[1]}},
                      "doc": "add a track polyline through the points (mm) on one "
                             "copper layer (F.Cu unless layer names another of the "
                             "board's copper layers: B.Cu, In1.Cu..In6.Cu); the net "
                             "comes from the pad, track end or via at its start or "
                             "end on that layer (refused when they differ) and the "
                             "width from that net's rule (0.25 mm without a net) "
                             "unless width is given. Change layers through an "
                             "add-via at the joint"},
        "add-via": {"args": {"at": {"type": "point"},
                             "net": {"type": "net", "optional": True},
                             "size": {"type": "num", "optional": True,
                                      "min": 0.1, "max": 10},
                             "drill": {"type": "num", "optional": True,
                                       "min": 0.05, "max": 10}},
                    "doc": "add a through via at a point (mm), on net if given "
                           "(e.g. a stitching or fan-out via on GND); size and "
                           "drill default to the net's rule"},
        "add-zone": {"args": {"points": {"type": "points", "min": 3,
                                         "max": MODEL_EDIT_POINTS_MAX},
                              "layers": {"type": "coppers", "optional": True},
                              "net": {"type": "net", "optional": True},
                              "keepout": {"type": "keepout", "optional": True},
                              "name": {"type": "str", "optional": True, "max": 64,
                                       "empty": True}},
                     "doc": "add a zone with a polygon outline (mm): a copper pour "
                            "on net (a local plane, a pour under a regulator, a "
                            "split plane on an inner layer) or, with keepout, a "
                            "rule area that forbids the flagged items (tracks, "
                            "vias, pads, copperpour, footprints), e.g. under an "
                            "antenna. layers: copper layers, F.Cu by default. "
                            "design.ground-plane covers the whole board instead; "
                            "design.refill-zones fills a new pour"},
        "set-zone-outline": {"args": {"id": {"type": "str", "id": True},
                                      "points": {"type": "points", "min": 3,
                                                 "max": MODEL_EDIT_POINTS_MAX}},
                             "doc": "replace the outline of a zone (uuid from "
                                    "model.list-items) by a new polygon (mm)"},
        "add-text": {"args": {"text": {"type": "str", "max": MODEL_EDIT_TEXT_MAX},
                              "at": {"type": "point"},
                              "layer": {"type": "layer", "optional": True},
                              "size": {"type": "num", "optional": True,
                                       "min": 0.2, "max": 20},
                              "angle": {"type": "num", "optional": True,
                                        "min": -360, "max": 360}},
                     "doc": "add board text (name, version, polarity marks, "
                            "connector pin labels) on a layer: F.SilkS by default, "
                            "or B.SilkS, F.Fab, B.Fab, a copper layer, User.*; "
                            "size is the text height in mm (1.27)"},
        "add-graphic": {"args": {"shape": {"type": "enum",
                                           "values": ["line", "rect", "circle", "arc",
                                                      "poly"]},
                                 "points": {"type": "points", "min": 2,
                                            "max": MODEL_EDIT_POINTS_MAX},
                                 "layer": {"type": "layer", "optional": True},
                                 "width": {"type": "num", "optional": True,
                                           "min": 0.01, "max": 5}},
                        "doc": "add a drawing on a layer (F.SilkS by default): line "
                               "(2 points), rect (2 corners), circle (centre, a point "
                               "on it), arc (start, mid, end), poly (3+ points). On "
                               "Edge.Cuts a closed shape inside the outline is a "
                               "cutout or slot; on F.SilkS / B.SilkS a marking"},
        "set-footprint-props": {"args": {"id": {"type": "str", "id": True},
                                         "locked": {"type": "bool", "optional": True},
                                         "reference": {"type": "ref", "optional": True},
                                         "value": {"type": "str", "optional": True,
                                                   "empty": True}},
                                "doc": "lock or unlock a footprint (locked parts are "
                                       "never moved by placement or the autorouter) "
                                       "or set its reference or value on the board; "
                                       "id is the reference (R1) or footprint uuid. "
                                       "Position and side: place-footprints"},
        "set-footprint-model": {"args": {"id": {"type": "str", "id": True},
                                         "offset": {"type": "xyz", "optional": True},
                                         "rotate": {"type": "xyz", "optional": True},
                                         "scale": {"type": "xyz", "optional": True}},
                                "doc": "align a footprint's 3D model: offset in mm, "
                                       "rotate in degrees, scale (no 0), each [x, y, z]; "
                                       "check with view.3d"},
        "set-aux-origin": {"args": {"at": {"type": "point", "optional": True}},
                           "doc": "set the drill / place origin the fab outputs are "
                                  "measured from (usually the board's lower-left "
                                  "corner); without at the origin goes back to 0, 0"},
        "set-track-width": {"args": {
            "ids": {"type": "ids"},
            "width": {"type": "num", "min": MODEL_EDIT_TRACK_WIDTH[0],
                      "max": MODEL_EDIT_TRACK_WIDTH[1]}},
            "doc": "set the width (mm) of track segments; ids are segment "
                   "uuids from model.list-items"},
        "place-footprints": {"args": {"moves": {"type": "placements"}},
                             "doc": "move several footprints in ONE step: moves "
                                    "is a list of {id (reference like R1, or footprint "
                                    "uuid), at [x, y], rot, layer F.Cu|B.Cu}; without "
                                    "rot or layer the part keeps its own; locked footprints are "
                                    "refused. design.place-group computes them"},
        "move-text": {"args": {"id": {"type": "str", "id": True},
                               "field": {"type": "enum", "values": ["Reference", "Value"]},
                               "at": {"type": "point"}},
                      "doc": "move the Reference or Value text of one footprint (the "
                             "silkscreen name) to a point in board mm, so it does not "
                             "sit on a pad, on another text or over the board edge "
                             "(DRC silk_over_copper, silk_overlap, silk_edge_clearance); "
                             "its angle stays. id is the part's reference (R1) or the "
                             "footprint uuid"},
        "hide-texts": {"args": {"ids": {"type": "ids"},
                                "field": {"type": "enum", "values": ["Reference", "Value"]},
                                "hidden": {"type": "bool"}},
                       "doc": "hide (hidden true) or show the Reference or Value text of "
                              "several footprints in one step; ids are references (R1) or "
                              "footprint uuids. A hidden text is not printed and no "
                              "longer counts in DRC"},
        # internal ops: staged by design.* tools and the autorouter, never
        # offered to the agent as model.pcb.* tools
        "board-setup": {"args": {"patch": {"type": "setup"}}, "internal": True},
        "add-copper": {"args": {"tracks": {"type": "tracks"}, "vias": {"type": "vias"}},
                       "internal": True},
        "undo": {"args": {}},
        "redo": {"args": {}},
    },
    "sch": {
        "move-items": {"args": {"ids": {"type": "ids"},
                                "dx": {"type": "num"}, "dy": {"type": "num"}},
                       "doc": "move symbols by (dx, dy) mm; ids are references (R1), symbol uuids "
                              "or a section's id (box, title and member parts "
                              "move together)"},
        "rotate-items": {"args": {"ids": {"type": "ids"},
                                  "angle": {"type": "num"}},
                         "doc": "rotate symbols (references like R1, or uuids) by an angle in degrees"},
        "delete-items": {"args": {"ids": {"type": "ids"}},
                         "doc": "delete schematic items by uuid"},
        "add-wire": {"args": {"points": {"type": "points",
                                         "min": 2, "max": MODEL_EDIT_POINTS_MAX}},
                     "doc": "add a wire through the points (mm)"},
        "add-label": {"args": {"text": {"type": "str", "max": MODEL_EDIT_TEXT_MAX},
                               "at": {"type": "point"}},
                      "doc": "add a local net label at a point on a wire or pin"},
        "add-power": {"args": {"name": {"type": "net"}, "at": {"type": "point"}},
                      "doc": "add a power symbol (e.g. GND, +3V3, PWR_FLAG) at a "
                             "point; it is snapped to the 1.27 mm grid and its "
                             "pin is at that point"},
        "add-section": {"args": {"name": {"type": "str", "max": MODEL_EDIT_TEXT_MAX},
                                 "refs": {"type": "refs"}},
                        "doc": "group parts into a named section: a titled box "
                               "around the listed references (R1, U1, #PWR01 ...), "
                               "e.g. Power, Timer, Output; model.list-items lists "
                               "the sections and their members, and moving a "
                               "section's id moves its parts with it"},
        "set-value": {"args": {"id": {"type": "str", "id": True},
                               "value": {"type": "str", "max": MODEL_EDIT_TEXT_MAX}},
                      "doc": "set a symbol's Value field (e.g. 470, 100n); id is "
                             "the symbol's uuid or its reference (R1). The "
                             "board's footprint follows on the next design.update-pcb"},
        "set-footprint": {"args": {"id": {"type": "str", "id": True},
                                   "footprint": {"type": "str", "max": MODEL_EDIT_TEXT_MAX,
                                                 "empty": True}},
                          "doc": "assign a footprint (e.g. "
                                 "Resistor_SMD:R_0805_2012Metric, from "
                                 "design.search-footprints) to a symbol; id is "
                                 "its uuid or reference. design.update-pcb then "
                                 "puts it on the board. An empty string clears "
                                 "the footprint; to keep a part off the board "
                                 "prefer set-part-flags"},
        "set-part-flags": {"args": {"id": {"type": "str", "id": True},
                                    "on_board": {"type": "bool"},
                                    "in_bom": {"type": "bool"}},
                           "doc": "set a part's 'on board' and 'in BOM' flags (both "
                                  "are written); id is its uuid or reference. "
                                  "on_board false is KiCad's Exclude from board: "
                                  "design.update-pcb leaves the part out and removes "
                                  "its footprint. in_bom false is Exclude from BOM. "
                                  "For parts that are in the schematic but not on "
                                  "this board (an LED strip, an off-board module)"},
        "set-field": {"args": {"id": {"type": "str", "id": True},
                               "name": {"type": "str", "max": 40},
                               "value": {"type": "str", "max": MODEL_EDIT_TEXT_MAX,
                                         "empty": True}},
                      "doc": "set any other field of a part, e.g. name MPN, LCSC, "
                             "Manufacturer or Datasheet (the BOM carries them; "
                             "run.bom fields lists the columns); id is its uuid or "
                             "reference. A new field is hidden on the sheet; an "
                             "empty value removes the field. Not for Reference, "
                             "Value or Footprint: those have their own tools"},
        "move-field": {"args": {"id": {"type": "str", "id": True},
                                "field": {"type": "enum",
                                          "values": ["Reference", "Value"]},
                                "at": {"type": "point"}},
                       "doc": "move the Reference or Value text of one symbol to a "
                              "point (mm, sheet coordinates) so it does not sit on "
                              "a wire, a pin name or a neighbour; its angle stays. "
                              "id is the symbol's uuid or its reference; for a "
                              "power symbol give its uuid and move Value (the "
                              "net name)"},
        # net-aware ops (sch_ops.py): planned, checked on a copy, one undo step
        "add-no-connect": {"args": {"at": {"type": "point"}},
                           "doc": "put a no-connect marker on the end of an "
                                  "unconnected pin or on a free wire end"},
        "rename-net": {"args": {"from": {"type": "net"}, "to": {"type": "net"}},
                       "doc": "rename a net: every label and power symbol that "
                              "names net `from` gets the name `to`"},
        "connect-pins": {"args": {"a": {"type": "pin"}, "b": {"type": "pin"}},
                         "doc": "connect two pins given as ref.pin (R1.2, U3.14): "
                                "a wire when they are near, the same label (or "
                                "power symbol) on both when they are far apart"},
        "disconnect-pin": {"args": {"pin": {"type": "pin"}},
                           "doc": "take one pin (ref.pin) off its net: removes the "
                                  "wire stub, label or power symbol on it; the "
                                  "rest of the net stays connected"},
        "insert-series": {"args": {"net_at": {"type": "point"},
                                   "ref_value": {"type": "str", "max": 64}},
                          "doc": "cut the wire at a point and put a 2-pin part in "
                                 "series there; ref_value is the value, optionally "
                                 "with the part letter (10k, 'C 100n', 'L 10u', "
                                 "'D 1N4148'); it gets the next free reference"},
        "delete-part": {"args": {"ref": {"type": "ref"},
                                 "with_helpers": {"type": "bool"},
                                 "rejoin": {"type": "bool"}},
                        "doc": "delete a part by reference. with_helpers also "
                               "removes the passives that only served it (on a "
                               "net nothing else uses); rejoin wires the two nets "
                               "of a 2-pin series part together"},
        "swap-symbol": {"args": {"ref": {"type": "ref"}, "lib_id": {"type": "libid"}},
                        "doc": "give a part another library symbol (Library:Name) "
                               "with the same pins; reference, value, footprint, "
                               "position and wiring are kept"},
        "cleanup-dangling": {"args": {},
                             "doc": "remove wires with an end that connects to "
                                    "nothing and labels whose net has no pin"},
        "undo": {"args": {}},
        "redo": {"args": {}},
    },
}


def _model_number(value):
    """JSON number -> finite float inside MODEL_EDIT_NUM_MAX, else ValueError."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    f = float(value)
    if not (abs(f) < MODEL_EDIT_NUM_MAX):   # NaN and inf fall out here too
        raise ValueError("number out of range")
    return f


def _model_point(value):
    """[x, y] mm pair -> [float, float], else ValueError."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("bad point")
    return [_model_number(value[0]), _model_number(value[1])]


def _model_points(value):
    """2..MODEL_EDIT_POINTS_MAX points -> [[float, float], ...]."""
    if not isinstance(value, list) or not 2 <= len(value) <= MODEL_EDIT_POINTS_MAX:
        raise ValueError("bad points")
    return [_model_point(p) for p in value]


def _model_ids(value):
    """1..MODEL_EDIT_IDS_MAX item ids -> list of ids (no junk spellings)."""
    if not isinstance(value, list) or not 1 <= len(value) <= MODEL_EDIT_IDS_MAX:
        raise ValueError("bad ids")
    out = []
    for item in value:
        if not isinstance(item, str) or not MODEL_EDIT_ITEM_ID_RE.fullmatch(item):
            raise ValueError("bad item id")
        out.append(item)
    return out


def _model_placements(value):
    """1..MODEL_EDIT_IDS_MAX {id, at, rot, layer} -> validated copies, else ValueError."""
    if not isinstance(value, list) or not 1 <= len(value) <= MODEL_EDIT_IDS_MAX:
        raise ValueError("bad moves")
    out = []
    for move in value:
        if not isinstance(move, dict) or set(move) != {"id", "at", "rot", "layer"}:
            raise ValueError("a move needs exactly id, at, rot, layer")
        if move["layer"] not in ("F.Cu", "B.Cu"):
            raise ValueError("move layer must be F.Cu or B.Cu")
        out.append({"id": _model_item_id(move["id"]), "at": _model_point(move["at"]),
                    "rot": _model_number(move["rot"]) % 360.0, "layer": move["layer"]})
    if len({m["id"] for m in out}) != len(out):
        raise ValueError("a footprint appears twice in moves")
    return out


def _model_refs(value):
    """1..MODEL_EDIT_IDS_MAX part references -> list of references."""
    if not isinstance(value, list) or not 1 <= len(value) <= MODEL_EDIT_IDS_MAX:
        raise ValueError("bad refs")
    for item in value:
        if not isinstance(item, str) or not MODEL_EDIT_REF_RE.fullmatch(item):
            raise ValueError("bad ref: %s" % (item if isinstance(item, str) else type(item).__name__))
    return list(value)


def _model_item_id(value):
    if not isinstance(value, str) or not MODEL_EDIT_ITEM_ID_RE.fullmatch(value):
        raise ValueError("bad item id")
    return value


def _model_text(value):
    """printable label text -> str, else ValueError."""
    if not isinstance(value, str) or not value or len(value) > MODEL_EDIT_TEXT_MAX:
        raise ValueError("bad text")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("bad text")
    if '"' in value or "\\" in value:
        # the models write quoted atoms verbatim: either character leaves a
        # file KiCad refuses to load (measured: kicad-cli exit 3)
        raise ValueError('text cannot contain " or \\')
    return value


def _model_net(value):
    """net / power name -> str, else ValueError."""
    if not isinstance(value, str) or not MODEL_EDIT_NET_RE.fullmatch(value):
        raise ValueError("bad net name")
    return value


def _model_file(value, kind):
    """project-relative design file (extension per kind), else ValueError."""
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("bad file")
    if not value.endswith(MODEL_EDIT_EXTS[kind]):
        raise ValueError("bad file extension")
    if (value.startswith("/") or value.startswith("~") or "\\" in value
            or re.match(r"[A-Za-z]:", value)):
        raise ValueError("file must be project-relative")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("bad file")
    if any(part in ("", ".", "..") or part != part.strip() for part in value.split("/")):
        raise ValueError("bad file path")
    return value


MODEL_COPPER_MAX = 5000             # tracks / vias one add-copper request may carry
_LAYER_RE = re.compile(r"(F|B|In\d{1,2})\.Cu")
_COPPER_NET_RE = re.compile(r"[^\x00-\x1f\x7f\"\\]{0,200}")
_BOARD_LAYER_RE = re.compile(r"(F|B|In\d{1,2})\.Cu|[FB]\.(SilkS|Fab|Mask|Paste|CrtYd|Adhes)"
                             r"|Edge\.Cuts|Margin|Dwgs\.User|Cmts\.User|Eco[12]\.User"
                             r"|User\.\d{1,2}")
KEEPOUT_FLAGS = ("tracks", "vias", "pads", "copperpour", "footprints")


def _model_copper(value, what):
    """add-copper tracks / vias -> clean specs, else ValueError."""
    if not isinstance(value, list) or len(value) > MODEL_COPPER_MAX:
        raise ValueError("must be a list of up to %d %ss" % (MODEL_COPPER_MAX, what))
    out = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("every %s must be an object" % what)
        net = item.get("net") or ""
        if not isinstance(net, str) or not _COPPER_NET_RE.fullmatch(net):
            raise ValueError("bad net name")
        if what == "track":
            layer = item.get("layer")
            if not isinstance(layer, str) or not _LAYER_RE.fullmatch(layer):
                raise ValueError("bad track layer")
            width = _model_number(item.get("width"))
            if not 0.01 <= width <= 25:
                raise ValueError("track width must be 0.01..25")
            out.append({"start": _model_point(item.get("start")), "end": _model_point(item.get("end")),
                        "width": width, "layer": layer, "net": net})
        else:
            size, drill = _model_number(item.get("size")), _model_number(item.get("drill"))
            if not 0.05 <= drill < size <= 25:
                raise ValueError("via size must be above its drill, both 0.05..25")
            layers = item.get("layers") or ["F.Cu", "B.Cu"]
            if not isinstance(layers, list) or len(layers) != 2 \
                    or not all(isinstance(n, str) and _LAYER_RE.fullmatch(n) for n in layers):
                raise ValueError("bad via layers")
            out.append({"at": _model_point(item.get("at")), "size": size, "drill": drill,
                        "layers": layers, "net": net})
    return out


_MODEL_NAME_RULES = {       # arg type -> (pattern, example for the error text)
    "pin": (re.compile(r"[A-Za-z#][A-Za-z0-9_#]{0,31}\.[A-Za-z0-9_+~-]{1,16}"), "R1.2"),
    "ref": (re.compile(r"[A-Za-z#][A-Za-z0-9_#]{0,31}"), "R1"),
    "libid": (re.compile(r"[^\s:\"()]{1,80}:[^\s:\"()]{1,120}"), "Library:Name"),
}


def _model_arg(value, rule):
    """one arg against one whitelist rule -> the validated value."""
    kind = rule.get("type")
    if kind == "num":
        number = _model_number(value)
        if not rule.get("min", number) <= number <= rule.get("max", number):
            raise ValueError("number must be %s..%s" % (rule.get("min", "-inf"),
                                                        rule.get("max", "inf")))
        return number
    if kind == "point":
        return _model_point(value)
    if kind == "points":
        return _model_points(value)
    if kind == "ids":
        return _model_ids(value)
    if kind == "placements":
        return _model_placements(value)
    if kind == "setup":
        import board_setup
        return board_setup.validate(value)        # SetupError is a ValueError
    if kind == "tracks":
        return _model_copper(value, "track")
    if kind == "vias":
        return _model_copper(value, "via")
    if kind == "refs":
        return _model_refs(value)
    if kind == "str":
        if rule.get("empty") and value == "":
            return ""
        return _model_item_id(value) if rule.get("id") else _model_text(value)
    if kind == "enum":
        if not isinstance(value, str) or value not in rule.get("values", ()):
            raise ValueError("bad enum value")
        return value
    if kind == "net":
        return _model_net(value)
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError("must be true or false")
        return value
    if kind == "copper":
        if not isinstance(value, str) or not _LAYER_RE.fullmatch(value):
            raise ValueError("must be a copper layer like F.Cu, In1.Cu or B.Cu")
        return value
    if kind == "coppers":
        if not isinstance(value, list) or not 1 <= len(value) <= 32 or not all(
                isinstance(n, str) and _LAYER_RE.fullmatch(n) for n in value):
            raise ValueError("must be a list of copper layers like F.Cu, In1.Cu, B.Cu")
        return list(dict.fromkeys(value))
    if kind == "layer":
        if not isinstance(value, str) or not _BOARD_LAYER_RE.fullmatch(value):
            raise ValueError("must be a board layer like F.SilkS, Edge.Cuts or User.1")
        return value
    if kind == "xyz":
        if not isinstance(value, list) or len(value) != 3:
            raise ValueError("must be [x, y, z]")
        return [_model_number(v) for v in value]
    if kind == "keepout":
        if not isinstance(value, dict) or not value or not set(value) <= set(KEEPOUT_FLAGS) \
                or not all(isinstance(v, bool) for v in value.values()):
            raise ValueError("must map some of %s to true or false" % ", ".join(KEEPOUT_FLAGS))
        if not any(value.values()):
            raise ValueError("a keepout must forbid at least one of %s"
                             % ", ".join(KEEPOUT_FLAGS))
        return {k: bool(value.get(k)) for k in KEEPOUT_FLAGS}
    if kind in _MODEL_NAME_RULES:
        pattern, example = _MODEL_NAME_RULES[kind]
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise ValueError("must look like %s" % example)
        return value
    raise ValueError("bad op schema")


def model_edit_request(payload):
    """POST /model-edit body -> {"kind","file","op","args"} (trust boundary).

    Op names come from the MODEL_EDIT_OPS whitelist only and every arg must
    match its rule exactly (all present, none extra); anything else raises
    ValueError. The endpoint applies the validated request through the M2
    sch/pcb models after this gate.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    keys = set(payload)
    if not {"kind", "file", "op"} <= keys or not keys <= {"kind", "file", "op", "args"}:
        raise ValueError("payload keys must be kind, file, op [, args]")
    kind = payload["kind"]
    if not isinstance(kind, str) or kind not in MODEL_EDIT_OPS:
        raise ValueError("bad kind")
    op = payload["op"]
    if not isinstance(op, str) or op not in MODEL_EDIT_OPS[kind]:
        raise ValueError("bad op")
    file = _model_file(payload["file"], kind)
    args_in = payload.get("args", {})
    if not isinstance(args_in, dict):
        raise ValueError("args must be an object")
    rules = MODEL_EDIT_OPS[kind][op]["args"]
    needed = {name for name, rule in rules.items() if not rule.get("optional")}
    if not needed <= set(args_in) <= set(rules):
        missing = sorted(needed - set(args_in))
        extra = sorted(str(k) for k in set(args_in) - set(rules))
        raise ValueError("args must match the op schema exactly (%s)" % "; ".join(
            ["missing: " + ", ".join(missing)] * bool(missing)
            + ["not an argument of %s: %s" % (op, ", ".join(extra))] * bool(extra)))
    args = {}
    for name, rule in rules.items():
        if name not in args_in or (rule.get("optional") and args_in[name] is None):
            args[name] = None                # an optional arg left out
            continue
        try:
            args[name] = _model_arg(args_in[name], rule)
        except ValueError as exc:
            raise ValueError("%s: %s" % (name, exc))
    return {"kind": kind, "file": file, "op": op, "args": args}


# ---- model edit apply (M3): the M2 models behind /model-edit ---------------- #

MODEL_EDIT_BODY_CAP = 16 * 1024
_MODEL_CACHE = {}                   # real path -> the live M2 model instance


def model_edit_model(kind, path):
    """cached M2 model for one design file.

    One instance per real path keeps the session (and its .bak) stable for the
    viewer run; the instance is dropped when the file on disk no longer matches
    the model's saved text (someone else wrote it).
    """
    key = os.path.realpath(path)
    try:
        with open(key, encoding="utf-8") as fh:
            text = fh.read()
    except OSError as exc:
        raise ValueError("cannot read design file: %s" % exc)
    hit = _MODEL_CACHE.get(key)
    if hit is not None and text == hit._saved_text:
        return hit
    cls = pcb_model.PcbModel if kind == "pcb" else sch_model.SchModel
    model = cls.load(key)
    _MODEL_CACHE[key] = model
    return model


def model_edit_default(root, kind):
    """newest design file of this kind under root -> project-relative name."""
    best = None
    for dirpath, dirnames, names in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if not d.startswith(".") and d not in BOARD_SKIP_DIRS]
        for nm in names:
            if not nm.endswith(MODEL_EDIT_EXTS[kind]):
                continue
            rel = os.path.relpath(os.path.join(dirpath, nm), root)
            rel = rel.replace(os.sep, "/")
            try:
                _model_file(rel, kind)
            except ValueError:
                continue
            mtime = os.stat(os.path.join(dirpath, nm)).st_mtime
            if best is None or mtime > best[0]:
                best = (mtime, rel)
    return best[1] if best else None


def _model_pcb_edit(model, op, args, project_dir=None):
    """whitelisted pcb op -> one model edit (one write-back) -> ledger seq."""
    if op == "move-items":
        for item_uuid in args["ids"]:
            node = model.find(item_uuid)
            if node is None or node.head not in ("segment", "via", "footprint"):
                raise ValueError(
                    "not a movable item: %s (movable: a footprint by its reference "
                    "or uuid, a track segment or via by its uuid from "
                    "model.list-items - not a pad)" % item_uuid)
        return model.edit("move-items", [{"kind": "translate",
                                          "uuids": args["ids"],
                                          "dx": args["dx"], "dy": args["dy"]}])
    if op == "move-text":
        return model.edit("move-text", [model.footprint_text_op(
            args["id"], args["field"], at=args["at"])])
    if op == "hide-texts":
        return model.edit("hide-texts", [model.footprint_text_op(
            fp_id, args["field"], hidden=args["hidden"]) for fp_id in args["ids"]])
    if op == "move-track-endpoint":
        return model.move_track_end(args["segment"], args["end"], args["to"])
    if op == "delete-items":
        return model.delete_items(args["ids"])
    if op == "add-track":
        points = args["points"]
        layer = args.get("layer") or pcb_model.DEFAULT_LAYER
        copper = model.copper()
        if layer not in copper:
            raise ValueError("the board has no copper layer %s (it has: %s): "
                             "design.set-layers changes the layer count"
                             % (layer, ", ".join(copper)))
        net = pcb_model.infer_track_net(model.items(), points[0], points[-1], layer)
        width = args.get("width")
        if width is None and net and project_dir is not None:
            width = board_rules.rules_for(project_dir).for_net(
                net, layer, "track")["track_width"]
        if width is None:
            return model.add_track_polyline(points, layer=layer, netname=net or None)
        return model.add_track_polyline(points, width=width, layer=layer,
                                        netname=net or None)
    if op == "add-via":
        net = args.get("net")
        if net and net not in {n["name"] for n in model.items().get("nets") or []}:
            raise ValueError("the board has no net %s" % net)
        size, drill = args.get("size"), args.get("drill")
        if (size is None or drill is None) and project_dir is not None:
            rule = board_rules.rules_for(project_dir).for_net(net or "", None, "via")
            size = rule["via_diameter"] if size is None else size
            drill = rule["via_drill"] if drill is None else drill
        size = pcb_model.DEFAULT_VIA_SIZE if size is None else size
        drill = pcb_model.DEFAULT_VIA_DRILL if drill is None else drill
        if not drill < size:
            raise ValueError("the via drill must be smaller than its size")
        if net is None and args.get("size") is None and args.get("drill") is None:
            return model.add_via(args["at"])          # as before: no net, default size
        return model.add_via(args["at"], size=size, drill=drill, netname=net or None)
    if op in _EDITOR_PCB_OPS:
        return _editor_pcb_edit(model, op, args, project_dir)
    if op == "set-track-width":
        return model.set_track_width(args["ids"], args["width"])
    if op == "place-footprints":
        locked = {f["uuid"]: f["reference"] for f in model.footprints() if f["locked"]}
        refused = sorted(locked[m["id"]] for m in args["moves"] if m["id"] in locked)
        if refused:
            raise ValueError("locked footprint(s): %s" % ", ".join(refused))
        return model.edit("place-footprints", [
            {"kind": "set-footprint", "uuid": m["id"], "at": m["at"],
             "rot": m["rot"], "layer": m["layer"]} for m in args["moves"]])
    if op == "board-setup":
        import board_setup
        out = board_setup.apply(model, args["patch"])
        return out["seq"]
    if op == "add-copper":
        if not args["tracks"] and not args["vias"]:
            raise ValueError("no copper to add")
        ops = []
        if args["tracks"]:
            specs = []
            for t in args["tracks"]:
                code, name = model._resolve_net(0, t["net"] or None)
                specs.append({"start": t["start"], "end": t["end"], "width": t["width"],
                              "layer": t["layer"], "netcode": code, "netname": name})
            ops.append({"kind": "add-segments", "segments": specs})
        if args["vias"]:
            specs = []
            for v in args["vias"]:
                code, name = model._resolve_net(0, v["net"] or None)
                specs.append({"at": v["at"], "size": v["size"], "drill": v["drill"],
                              "layers": v["layers"], "netcode": code, "netname": name})
            ops.append({"kind": "add-vias", "vias": specs})
        return model.edit("autoroute", ops)
    raise ValueError("bad op")          # unreachable: the whitelist gates it


_EDITOR_PCB_OPS = ("add-zone", "set-zone-outline", "add-text", "add-graphic",
                   "set-footprint-props", "set-footprint-model", "set-aux-origin")


def _footprint_uuid(model, item_id):
    """reference (R1) or footprint uuid -> the footprint's uuid, else ValueError."""
    fps = model.footprints()
    for fp in fps:
        if fp["uuid"] == item_id:
            return item_id
    hits = [fp["uuid"] for fp in fps if fp.get("reference") == item_id]
    if len(hits) != 1:
        raise ValueError("%s footprint %s on the board (use the reference or the "
                         "footprint uuid from model.list-items)"
                         % ("no" if not hits else "more than one", item_id))
    return hits[0]


def _board_layer(model, layer):
    """A drawing or text layer must be one the board declares (KiCad refuses a
    board whose items name an undeclared layer)."""
    names = model.layer_names()
    if names is not None and layer not in names:
        raise ValueError("the board has no layer %s (it has: %s)"
                         % (layer, ", ".join(n for n in names if not n.endswith(".Cu")
                                             or n in model.copper())))


def _editor_pcb_edit(model, op, args, project_dir):
    """The pcb ops that the board editor already has: the agent's request becomes
    the editor command, so both write the same thing and check the same rules."""
    import view_commands
    given = {k: v for k, v in args.items() if v is not None}
    if op == "add-zone":
        cmd = {"op": op, "points": given["points"]}
        for key in ("layers", "name", "keepout"):
            if key in given:
                cmd[key] = given[key]
        if "keepout" not in given:
            if not given.get("net"):
                raise ValueError("a copper zone needs net (or give keepout for a "
                                 "rule area)")
            if given["net"] not in {n["name"] for n in model.items().get("nets") or []}:
                raise ValueError("the board has no net %s" % given["net"])
            cmd["net"] = given["net"]
        elif given.get("net"):
            raise ValueError("a keepout has no net: give net or keepout, not both")
    elif op == "set-zone-outline":
        node = model.find(given["id"])
        if node is None or getattr(node, "head", None) != "zone":
            raise ValueError("not a zone: %s (zone uuids are in model.list-items)"
                             % given["id"])
        cmd = {"op": op, "uuid": given["id"], "points": given["points"]}
    elif op == "add-text":
        _board_layer(model, given.get("layer") or "F.SilkS")
        cmd = dict(given, op=op)
    elif op == "add-graphic":
        shape, pts = given.pop("shape"), given["points"]
        need = {"line": 2, "rect": 2, "circle": 2, "arc": 3}.get(shape)
        if need and len(pts) != need:
            raise ValueError("a %s takes %d points" % (shape, need))
        if shape == "poly" and len(pts) < 3:
            raise ValueError("a poly takes 3 or more points")
        _board_layer(model, given.get("layer") or "F.SilkS")
        cmd = dict(given, op=op, kind=shape)
    elif op == "set-footprint-props":
        uid = _footprint_uuid(model, given.pop("id"))
        if not set(given) & {"locked", "reference", "value"}:
            raise ValueError("give at least one of locked, reference, value")
        cmd = dict(given, op=op, uuid=uid)
    elif op == "set-footprint-model":
        uid = _footprint_uuid(model, given.pop("id"))
        cmd = dict(given, op=op, uuid=uid)
    else:                                   # set-aux-origin
        cmd = {"op": op, "at": given.get("at")}
    out = view_commands._apply_pcb(model, cmd, project_dir)
    return out["seq"]


def _value_targets(model, item_id):
    """set-value target (a uuid or a reference like R1) -> symbol uuids.

    A reference names every unit of a multi-unit part; power symbols are not
    parts (their value is the net they tie to) and are refused.
    """
    symbols = model.items()["symbols"]
    hits = [s for s in symbols if s["uuid"] == item_id] \
        or [s for s in symbols if s.get("reference") == item_id]
    if not hits:
        raise ValueError("not a symbol: %s (use the uuid or the reference "
                         "from model.list-items)" % item_id)
    if any(str(s.get("reference") or "").startswith("#") for s in hits):
        raise ValueError("%s is a power symbol: its value is its net - delete "
                         "it and place another with add-power" % item_id)
    return [s["uuid"] for s in hits]


def _model_sch_edit(model, op, args):
    """whitelisted sch op -> one model edit (one write-back) -> ledger seq."""
    if op in ("move-items", "rotate-items"):
        specs = {s["uuid"]: s for s in model.items()["symbols"]}
        ops = []
        for item_uuid in args["ids"]:
            spec = specs.get(item_uuid)
            if spec is None and op == "move-items":
                section_ops = model.section_move_ops(item_uuid, args["dx"], args["dy"])
                if section_ops is not None:
                    ops += section_ops
                    continue
            if spec is None:
                raise ValueError("not a symbol: %s" % item_uuid)
            if op == "move-items":
                at = [spec["at"][0] + args["dx"], spec["at"][1] + args["dy"],
                      spec["rot"]]
            else:
                at = [spec["at"][0], spec["at"][1],
                      (spec["rot"] + args["angle"]) % 360.0]
            ops.append({"kind": "set-symbol-at", "uuid": item_uuid, "at": at})
        return model.edit(op, ops)      # the whole batch lands in one ledger entry
    if op == "delete-items":
        return model.delete_items(args["ids"])
    if op == "add-wire":
        # a KiCad wire has exactly two points: a polyline is one wire per
        # segment (eeschema refuses to load a file with a longer one)
        pts = args["points"]
        wires = [{"kind": "wire", "points": [a, b]}
                 for a, b in zip(pts, pts[1:]) if a != b]
        if not wires:
            raise ValueError("a wire needs two different points")
        return model.edit("add-wire", [{"kind": "add-wires", "wires": wires}])
    if op == "add-label":
        return model.add_net_label(args["text"], args["at"])
    if op == "add-power":
        # on the grid, from the installed library, with the next free reference
        return model.place_power_symbol(args["name"], sch_model.snap(args["at"]))
    if op == "add-section":
        return model.add_section(args["name"], args["refs"])
    if op == "set-value":
        return model.edit("set-value", [
            {"kind": "set-symbol-field", "uuid": item_uuid, "name": "Value",
             "value": args["value"]}
            for item_uuid in _value_targets(model, args["id"])])
    if op == "set-footprint" and args["footprint"] == "":
        return model.edit("set-footprint", [       # cleared, the field itself stays
            {"kind": "set-symbol-field", "uuid": item_uuid, "name": "Footprint",
             "value": ""}
            for item_uuid in _value_targets(model, args["id"])])
    if op == "set-field":
        name = args["name"].strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 _.#-]{0,39}", name):
            raise ValueError("name: a field name like MPN, LCSC or Manufacturer")
        if name.lower() in ("reference", "value", "footprint"):
            raise ValueError("name: %s has its own tool (set-value, set-footprint)" % name)
        ops = []
        for item_uuid in _value_targets(model, args["id"]):
            # "mpn" names the part's existing "MPN": never a second field beside it
            have = next((n for n in model.symbol_field_names(item_uuid)
                         if n.lower() == name.lower()),
                        # a new field: KiCad's own two in KiCad's spelling
                        {"datasheet": "Datasheet", "description": "Description"}.get(
                            name.lower(), name))
            # KiCad's own fields stay: they are emptied, not removed (a part
            # without one gets it empty, as KiCad itself writes every symbol)
            keep = have.lower() in ("datasheet", "description")
            if args["value"] == "" and not keep \
                    and have not in model.symbol_field_names(item_uuid):
                continue                     # no such field: nothing to remove
            ops.append({"kind": "set-symbol-field", "uuid": item_uuid, "name": have,
                        "value": args["value"] if args["value"] != "" or keep else None})
        if not ops:
            raise ValueError("%s has no %s field to empty" % (args["id"], name))
        return model.edit("set-field", ops)
    if op == "set-part-flags":
        import view_bulk
        return view_bulk.sch_set_flags(
            model, _value_targets(model, args["id"]),
            {"on_board": args["on_board"], "in_bom": args["in_bom"]})
    if op == "move-field":
        symbols = model.items()["symbols"]     # power symbols too: their net name moves
        targets = [s["uuid"] for s in symbols if s["uuid"] == args["id"]] \
            or [s["uuid"] for s in symbols if s.get("reference") == args["id"]]
        if not targets:
            raise ValueError("not a symbol: %s (use the uuid or the reference "
                             "from model.list-items)" % args["id"])
        if len(targets) != 1:
            raise ValueError("%s has %d units: give the uuid of the unit whose "
                             "text to move" % (args["id"], len(targets)))
        return model.edit("move-field", [
            {"kind": "set-field-at", "uuid": targets[0], "name": args["field"],
             "at": [round(v, 4) for v in args["at"]]}])
    if op == "set-footprint":
        if not re.fullmatch(r"[^\s:\"()]+:[^\s:\"()]+", args["footprint"]):
            raise ValueError("footprint must look like Library:Name")
        seq = model.edit("set-footprint", [
            {"kind": "set-symbol-field", "uuid": item_uuid, "name": "Footprint",
             "value": args["footprint"]}
            for item_uuid in _value_targets(model, args["id"])])
        if not model._dry:               # DRC resolves the library through the table
            import project_new
            project_new.ensure_for_footprint(model.project, args["footprint"])
        return seq
    if op in sch_ops.OPS:
        return sch_ops.run(model, op, args)
    raise ValueError("bad op")          # unreachable: the whitelist gates it


def agent_write(project_dir, file, write):
    """Run write() as the in-app agent's write of project file `file`, so the
    activity feed names the agent and the thread of the running turn."""
    import view_api_v1
    turn = edit_session.current_turn()
    return view_api_v1.write_as_agent(
        file, os.path.join(project_dir, file), write,
        thread=turn["thread"] if turn else None)


def model_edit_apply(project_dir, request, actor=None):
    """validated request -> edit report; one model edit + write-back per call.

    `actor` names who made the edit: it becomes the ledger session of the
    entry (like the API's actor); the model's own session is restored after.
    """
    path = os.path.join(project_dir, request["file"])
    # one writer per project, any PID: the model is (re)loaded inside the lock
    # so it starts from whatever another process wrote last
    with edit_session.project_lock(project_dir):
        model = model_edit_model(request["kind"], path)
        model.clear_ghost()
        if request["op"] == "undo":
            return {"undone": bool(model.undo()), "ghost": model.ghost_diff()}
        if request["op"] == "redo":
            return {"redone": bool(model.redo()), "ghost": model.ghost_diff()}
        session = model.session
        if actor:
            model.session = actor
        try:
            if request["kind"] == "pcb":
                seq = _model_pcb_edit(model, request["op"], request["args"], project_dir)
            else:
                seq = _model_sch_edit(model, request["op"], request["args"])
        finally:
            model.session = session
        return {"seq": seq, "ghost": model.ghost_diff()}


# ---- agent ghost policy (M4) --------------------------------------------- #
# Agent edits never write the design file from the tool loop. Each validated
# request is classified destructive vs small and previewed as a ghost diff on a
# throwaway model (EditModel.dry(): no file write, no .bak, no ledger entry).
# Destructive ops (delete, rewire/move of routed copper, Edge.Cuts, fab layers)
# ALWAYS park as a pending ghost for the v5 Apply/Dismiss card; small ops
# (single move/label/wire/add) auto-apply only when the 'auto-apply small
# edits' setting is on. Apply = model_edit_apply + undo ledger; Dismiss = drop.

GHOST_CAP = 100                          # pending entries kept per project
GHOST_ID_RE = re.compile(r"[0-9a-f]{8}")

_DESTRUCTIVE_LAYERS = ("Edge.Cuts",)     # board outline
_DESTRUCTIVE_LAYER_SUFFIX = (".Fab",)    # fabrication layers
_COPPER_ITEMS = ("segment", "via")       # routed copper (pcb)


def _layer_is_destructive(layer):
    if not layer:
        return False
    return (layer in _DESTRUCTIVE_LAYERS
            or any(layer.endswith(sfx) for sfx in _DESTRUCTIVE_LAYER_SUFFIX))


def classify_request(request, item_info=None):
    """validated edit request -> (destructive, reason) per the ghost policy.

    Pure and total: `item_info` maps a touched uuid -> {"kind","layer"} (from
    model_item_info). Destructive edits always gate; small edits (single
    move/label/wire/add) may auto-apply. Anything unclassified gates too -    the safe side. kind/layer only matter for move/rotate targets.
    """
    op = request["op"]
    args = request.get("args") or {}
    info = item_info or {}
    ids = list(args.get("ids") or [])
    if op == "delete-items":
        return True, "delete always gates"
    if op == "move-track-endpoint":
        return True, "rewire of routed copper always gates"
    if op == "place-footprints":
        return True, "group placement always gates"
    if op == "board-setup":
        return True, "board setup always gates"
    if op == "add-copper":
        return True, "routed copper always gates"
    if op in ("add-zone", "set-zone-outline"):
        return True, "zones and rule areas always gate"
    if op == "set-aux-origin":
        return True, "the fab origin always gates"
    if op in ("add-text", "add-graphic"):
        if _layer_is_destructive(args.get("layer")):
            return True, "Edge.Cuts/fab edit always gates"
        return False, "add"
    if op in ("set-footprint-props", "set-footprint-model"):
        return False, "single field edit"
    if op in ("add-track", "add-via", "add-wire", "add-label", "add-power",
              "add-no-connect", "connect-pins", "add-section"):
        return False, "add"
    if op == "rename-net":
        return True, "renaming a net always gates"
    if op in ("disconnect-pin", "insert-series"):
        return True, "cutting a connection always gates"
    if op in ("delete-part", "cleanup-dangling"):
        return True, "delete always gates"
    if op == "swap-symbol":
        return True, "symbol swap always gates"
    if op == "set-track-width":
        return True, "change of routed copper always gates"
    if op in ("set-value", "set-footprint", "set-part-flags", "move-field", "set-field",
              "move-text"):
        return False, "single field edit"
    if op == "hide-texts":
        return False, "text visibility"
    touched = [info.get(uid, {}) for uid in ids]
    if any(_layer_is_destructive(t.get("layer")) for t in touched):
        return True, "Edge.Cuts/fab edit always gates"
    if any(t.get("kind") in _COPPER_ITEMS for t in touched):
        return True, "move of routed copper always gates"
    if op in ("move-items", "rotate-items"):
        if len(ids) == 1:
            if ids[0] in info:
                return False, "single move"
            return True, "unknown move target gates"    # unverifiable -> gate
        return True, "bulk move gates"
    return True, "unclassified edit gates"


def model_item_info(kind, path, ids):
    """touched uuid -> {"kind","layer"} for classification (read-only).

    `find()` walks the whole tree (footprints included), so a moved footprint
    resolves even though items() only lists pads. Unresolved ids are skipped;    the op rules then classify conservatively.
    """
    model = model_edit_model(kind, path)
    out = {}
    for uid in ids:
        node = model.find(uid)
        if node is None or not hasattr(node, "head"):
            continue
        layer = kicad_sexpr.value(node, "layer")
        if layer is None:
            layers = kicad_sexpr.values(node, "layers")
            layer = layers[0] if layers else None
        out[uid] = {"kind": node.head, "layer": layer}
    return out


def model_edit_preview(project_dir, request):
    """ghost diff for a validated request WITHOUT persisting anything.

    A throwaway model (never the shared cache) runs the same edit dispatch in
    dry mode: apply_ops fills the GhostDiff while record()/save() are no-ops,
    so the design file, the .bak and the undo ledger are untouched. The real
    write happens later via model_edit_apply (Apply / auto-apply).
    """
    if request["op"] in ("undo", "redo"):
        raise ValueError("history ops cannot be previewed")
    path = os.path.join(project_dir, request["file"])
    cls = pcb_model.PcbModel if request["kind"] == "pcb" else sch_model.SchModel
    try:
        model = cls.load(path)
    except OSError as exc:
        raise ValueError("cannot read design file: %s" % exc)
    model.clear_ghost()
    with model.dry():
        if request["kind"] == "pcb":
            _model_pcb_edit(model, request["op"], request["args"], project_dir)
        else:
            _model_sch_edit(model, request["op"], request["args"])
    return model.ghost_diff()


def ghost_path(project_dir):
    return state_path(project_dir, "ghosts")


def read_ghosts(project_dir):
    """pending agent ghosts for one project ([] when none/corrupt)."""
    data = read_json(ghost_path(project_dir))
    return data if isinstance(data, list) else []


def _write_ghosts(project_dir, ghosts):
    os.makedirs(os.path.dirname(ghost_path(project_dir)), exist_ok=True)
    tmp = ghost_path(project_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(ghosts, fh, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, ghost_path(project_dir))


def ghost_add(project_dir, request, ghost, destructive, reason, out_of_scope=None):
    """park a pending agent edit as a ghost (v5 renders the Apply card).

    `ghost` is the previewed ghost diff; the entry keeps the validated request
    so Apply can replay it through model_edit_apply (write-back + ledger).
    `out_of_scope` (a one-line reason) flags an edit outside the turn's scope;
    unflagged entries keep the old shape.
    """
    entry = {"id": secrets.token_hex(4), "ts": fmt_clock_ts(),
             "kind": request["kind"], "file": request["file"],
             "op": request["op"], "args": request["args"],
             "class": "destructive" if destructive else "small",
             "reason": reason, "ghost": ghost, "status": "pending"}
    if out_of_scope:
        entry.update(out_of_scope=True, scope_reason=out_of_scope)
    # where it came from and what it was built against: Apply checks the file
    # again when it changed since (parallel threads), and tags the edit
    turn = edit_session.current_turn()
    if turn:
        entry["channel"] = turn["thread"]
        if turn.get("turn_id"):
            entry["msg"] = turn["turn_id"]
    entry["base"] = file_hash(os.path.join(project_dir, request["file"]))
    with edit_session.project_lock(project_dir):    # queue: read-modify-write
        ghosts = read_ghosts(project_dir)[-GHOST_CAP + 1:]
        ghosts.append(entry)
        _write_ghosts(project_dir, ghosts)
    return entry


def file_hash(path):
    """SHA-256 of a file's content, or None when it cannot be read."""
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


def _ghost_old(diff):
    """{(kind, uuid): old state} of everything a ghost diff changes or removes."""
    return {(e.get("kind"), e.get("uuid")): json.dumps(e.get("old"), sort_keys=True)
            for key in ("changed", "removed") for e in (diff or {}).get(key) or []}


def ghost_stale_reason(project_dir, entry, request):
    """None when a ghost still fits the current file, else why it is stale.

    Only asked when the file changed since the ghost was built: the edit is
    previewed again on the current file; it must still validate, and every
    item it changes or removes must be in the state the ghost was built on.
    """
    try:
        now = model_edit_preview(project_dir, request)
    except Exception as exc:
        return "the edit no longer fits the file: %s" % str(exc)[:160]
    before, after = _ghost_old(entry.get("ghost")), _ghost_old(now)
    for key, old in before.items():
        if key not in after:
            return "%s %s is no longer in the file" % (key[0] or "item", key[1] or "")
        if after[key] != old:
            return "%s %s was changed since this edit was proposed" % (key[0] or "item",
                                                                      key[1] or "")
    if set(after) - set(before):
        return "the edit would now change other items than it showed"
    return None


# Staged writes that are not model edits (design.place-symbol / new-files /
# update-pcb in review mode). The entry keeps the tool's arguments in `args`
# and Apply replays them through the editor's own commands.
STAGED_WRITE_OPS = ("place-symbol", "new-files", "update-from-schematic", "board-tool",
                    "set-page", "place-placeholder")


def staged_write_stale_reason(project_dir, entry):
    """None while the file(s) a staged write was built on are unchanged."""
    if entry["op"] == "new-files":
        have = [n for n in entry["args"]["files"]
                if os.path.exists(os.path.join(project_dir, n))]
        return "%s now exists" % have[0] if have else None
    if entry.get("base") != file_hash(os.path.join(project_dir, entry["file"])):
        return "%s was changed since this edit was proposed" % entry["file"]
    return None


def staged_write_apply(project_dir, entry):
    """Replay a staged non-model write as the in-app agent -> its result."""
    import view_commands
    op, args, file = entry["op"], entry["args"], entry["file"]
    if op == "new-files":
        import project_new
        before = set(os.listdir(project_dir))
        made = project_new.create(project_dir, kinds=args["kinds"], name=args.get("name"))
        for name in sorted(set(os.listdir(project_dir)) - before):
            if name.endswith((".kicad_sch", ".kicad_pcb")):
                agent_write(project_dir, name, lambda: None)
        git_autocommit(project_dir)
        return {"created": made}
    if op == "board-tool":      # the tool's own write, as in the immediate modes
        import agent_core
        return agent_core.execute_tool(project_dir, args["tool"], args["arguments"],
                                       apply_mode="all")
    if op == "place-placeholder":   # the example rebuild's stand-in part (#313)
        import example_rebuild
        example_rebuild.write_placeholder(project_dir, args["placeholder"])
        cmd = {k: v for k, v in args.items() if k != "placeholder"}
        return agent_write(project_dir, file, lambda: view_commands.apply(
            entry["kind"], os.path.join(project_dir, file), project_dir,
            [dict(cmd, op="place-symbol")]))
    return agent_write(project_dir, file, lambda: view_commands.apply(
        entry["kind"], os.path.join(project_dir, file), project_dir, [dict(args, op=op)]))


def _same_turn(a, b):
    """Both edits were staged by the same agent turn (one author, one sequence)."""
    return bool(a.get("channel") and a.get("msg") and a.get("channel") == b.get("channel")
                and a.get("msg") == b.get("msg"))


def _request_of(entry):
    return {"kind": entry["kind"], "file": entry["file"],
            "op": entry["op"], "args": entry["args"]}


def _catch_up(project_dir, ghosts, entry, old_base, now):
    """`entry` was just found to fit a file that changed since its turn staged
    it. The turn's other model edits on that file were built on the same state:
    check each against the change once, here, so the turn's own applies do not
    count as that change later. One that no longer fits goes stale. Mutates
    `ghosts` (caller holds the project lock and writes the queue)."""
    for g in ghosts:
        if (g is entry or g.get("status") == "stale" or g.get("file") != entry["file"]
                or g.get("base") != old_base or g.get("op") in STAGED_WRITE_OPS
                or not _same_turn(g, entry)):
            continue
        reason = ghost_stale_reason(project_dir, g, _request_of(g))
        if reason is None:
            g["base"] = now
        else:
            g.update(status="stale", stale_reason=reason)


def _follow_apply(project_dir, applied, before):
    """The queue's own write is no outside change. After `applied` changed its
    file (hash `before` -> now), the edits built on the state before it follow:
    the other edits of the same turn (an agent stages a turn's edits one after
    the other on the unchanged file, they are one sequence), and every staged
    write, which only knows the file's hash. Edits of other turns keep their
    base and are checked against the change when applied. Caller holds the
    project lock."""
    if before is None:
        return
    now = file_hash(os.path.join(project_dir, applied["file"]))
    ghosts = read_ghosts(project_dir)
    for g in ghosts:
        if (g.get("file") == applied["file"] and g.get("base") == before
                and g.get("status") != "stale"
                and (g.get("op") in STAGED_WRITE_OPS or _same_turn(g, applied))):
            g["base"] = now
    _write_ghosts(project_dir, ghosts)


def _misfit(project_dir, entry, now):
    """Why a staged edit may not be written to its file (hash `now`), or None."""
    reason = entry.get("stale_reason") if entry.get("status") == "stale" else None
    if reason is None and entry["op"] in STAGED_WRITE_OPS:
        reason = staged_write_stale_reason(project_dir, entry)
    elif reason is None and entry.get("base") and entry["base"] != now:
        reason = ghost_stale_reason(project_dir, entry, _request_of(entry))
    return reason


def ghost_check(project_dir, ghost_id):
    """The check Apply makes, without the write: an edit that no longer fits
    its file goes stale. Returns the reason, or None when it fits (or is gone)."""
    with edit_session.project_lock(project_dir):
        ghosts = read_ghosts(project_dir)
        entry = next((g for g in ghosts if g.get("id") == ghost_id), None)
        if entry is None:
            return None
        reason = _misfit(project_dir, entry,
                         file_hash(os.path.join(project_dir, entry["file"])))
        if reason is not None and entry.get("status") != "stale":
            entry.update(status="stale", stale_reason=reason)
            _write_ghosts(project_dir, ghosts)
        return reason


def ghost_resolve(project_dir, ghost_id, action):
    """POST /agent-ghost {id, action}: apply -> model_edit_apply + undo ledger.

    dismiss drops the ghost (nothing written); apply replays the stored
    request through model_edit_apply and the entry leaves the queue. A ghost
    whose file changed since it was built is checked again first (one hold of
    the project lock covers check and write): when it no longer fits it stays
    in the queue as status "stale", nothing is written, and it can only be
    dismissed or re-run. An apply by the queue itself is no such change for
    the edits of the same turn (_follow_apply). An edit the editor refuses on
    Apply stays in the queue with its `error_reason` (status "error" in the
    report): it can be applied again or dismissed. Returns (report, error_reason).
    """
    if action not in ("apply", "dismiss"):
        return None, "bad action"
    if not GHOST_ID_RE.fullmatch(str(ghost_id)):
        return None, "bad id"
    with edit_session.project_lock(project_dir):
        ghosts = read_ghosts(project_dir)
        idx = next((i for i, g in enumerate(ghosts) if g.get("id") == ghost_id),
                   None)
        if idx is None:
            return None, "unknown ghost"
        entry = ghosts[idx]
        request = _request_of(entry)
        staged = entry["op"] in STAGED_WRITE_OPS
        before = file_hash(os.path.join(project_dir, entry["file"]))
        if action == "apply":
            fresh = entry.get("status") != "stale"
            reason = _misfit(project_dir, entry, before)
            if reason is None and fresh and not staged and entry.get("base") not in (None, before):
                _catch_up(project_dir, ghosts, entry, entry["base"], before)
            if reason is not None:
                entry.update(status="stale", stale_reason=reason)
                _write_ghosts(project_dir, ghosts)
                return {"id": ghost_id, "status": "stale", "reason": reason}, None
        ghosts.pop(idx)                        # drop from the pending queue
        _write_ghosts(project_dir, ghosts)
        if action == "dismiss":
            return {"id": ghost_id, "status": "dismissed"}, None
        try:
            # the edit belongs to the turn that proposed it, not to this click
            with edit_session.turn_context(entry.get("channel"), entry.get("msg")):
                if staged:
                    report = staged_write_apply(project_dir, entry)
                else:
                    report = agent_write(project_dir, request["file"],
                                         lambda: model_edit_apply(project_dir, request))   # write-back + undo ledger
        except Exception as exc:               # refused: back into the queue, where it was
            reason = str(exc)[:200] or exc.__class__.__name__
            ghosts = read_ghosts(project_dir)
            ghosts.insert(min(idx, len(ghosts)), dict(entry, error_reason=reason))
            _write_ghosts(project_dir, ghosts)
            return {"id": ghost_id, "status": "error", "reason": reason}, None
        _follow_apply(project_dir, entry, before)
    return {"id": ghost_id, "status": "applied", "result": report}, None


def ghost_batch(project_dir, action, ids=None, only_small=False):
    """Resolve the staged edits of one click (apply-all / dismiss-all) in queue order.

    The selection is fixed up front: the queue as it is now, narrowed to `ids`
    and, with `only_small`, to non-destructive edits (edits staged while the run
    goes on are not touched). Every edit goes through ghost_resolve, one project
    lock hold each.

    An edit that goes stale or is refused stays in the queue with its reason.
    The later edits of the same turn may build on it (wires to a part it would
    have placed), so they are held back: checked, not written. Edits of other
    turns go on. An edit whose failure was known before the click (already
    stale, or refused before) holds nothing back: the user saw it and clicked.
    `failed` is the first edit that failed in this run, `left` every other one
    not applied, `held` those of `left` that still fit and only wait.
    Returns (report, error_reason).
    """
    if action not in ("apply", "dismiss"):
        return None, "bad action"
    if ids is not None and not (isinstance(ids, list) and all(
            GHOST_ID_RE.fullmatch(str(i)) for i in ids)):
        return None, "bad id"
    chosen = None if ids is None else {str(i) for i in ids}
    queue = read_ghosts(project_dir)
    todo = [g["id"] for g in queue
            if (chosen is None or g.get("id") in chosen)
            and not (only_small and g.get("class") == "destructive")]
    was_stale = {g.get("id") for g in queue if g.get("status") == "stale"}
    known = was_stale | {g.get("id") for g in queue if g.get("error_reason")}
    done, failed, left, held, held_turns = [], None, [], [], set()
    for ghost_id in todo:
        entry = next((g for g in read_ghosts(project_dir) if g.get("id") == ghost_id), None)
        if entry is None:
            continue                                  # resolved meanwhile
        turn = (entry.get("channel"), entry.get("msg"))
        turn = turn if all(turn) else None
        if action == "apply" and ghost_id in was_stale:
            left.append(ghost_id)                     # known before the click: skipped
            continue
        if action == "apply" and entry.get("status") == "stale":   # found by an earlier apply
            rep, err = {"status": "stale", "reason": entry.get("stale_reason")}, None
        elif action == "apply" and turn in held_turns:
            reason = ghost_check(project_dir, ghost_id)
            if reason is None:
                held.append(ghost_id)
                left.append(ghost_id)
                continue
            rep, err = {"status": "stale", "reason": reason}, None
        else:
            rep, err = ghost_resolve(project_dir, ghost_id, action)
        if err == "unknown ghost":
            continue                                  # resolved meanwhile
        if err:
            return None, err
        if rep["status"] in ("applied", "dismissed"):
            done.append(ghost_id)
            continue
        if failed is None:                            # stale / error: it stays staged
            failed = {"id": ghost_id, "reason": rep.get("reason")}
        else:
            left.append(ghost_id)
        if turn and ghost_id not in known:
            held_turns.add(turn)
    return {"action": action, "applied" if action == "apply" else "dismissed": done,
            "failed": failed, "left": left, "held": held}, None


# ---- PCB pane edit mode (G4b-2: POST /pcb-edit -> pcb_edit.py) ------------ #

PCBEDIT_SCRIPT = os.path.join(HERE, "pcb_edit.py")
PCBEDIT_OPS = ("items", "add-track", "add-via", "move-track-end", "move-segment",
               "delete-items", "undo", "redo", "cleanup-loops")
PCBEDIT_BODY_CAP = 16 * 1024
PCBEDIT_TIMEOUT = 180                 # pcb_edit drives pcbnew once per edit
PCBEDIT_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
PCBEDIT_LAYER_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,31}")
PCBEDIT_VIALAYER_RE = re.compile(r"[A-Za-z*][A-Za-z0-9_.*]{0,31}")


def project_board(project_dir, board):
    """project-relative board name -> its path inside the project, or None.

    Trust boundary shared by the run/edit argv builders: the name must
    resolve to a real file inside the project dir (no absolute paths, no
    traversal, no non-files)."""
    rel = str(board or "").strip().replace("\\", "/")
    cand = os.path.join(project_dir, rel)
    root = os.path.realpath(project_dir)
    if (not rel or rel.startswith("/") or ".." in rel.split("/")
            or not os.path.isfile(cand)):
        return None
    if os.path.commonpath([root, os.path.realpath(cand)]) != root:
        return None
    return cand


def _edit_num(value, lo, hi):
    """validated float for a CLI number flag, or None (NaN never passes)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    return f if lo <= f <= hi else None


def _edit_point(value):
    """[x, y] mm pair -> 'x,y' text, or None."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    x = _edit_num(value[0], -1e6, 1e6)
    y = _edit_num(value[1], -1e6, 1e6)
    if x is None or y is None:
        return None
    return "%g,%g" % (x, y)


def _edit_net(value):
    """net name or code -> --net value, or None (no dashes/control chars)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        code = _edit_num(value, 0, 1e6)
        return None if code is None else "%g" % code
    if not isinstance(value, str):
        return None
    if not 1 <= len(value) <= 128 or value.startswith("-"):
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        return None
    return value


def _edit_uuid(value):
    if not isinstance(value, str) or not PCBEDIT_UUID_RE.fullmatch(value):
        return None
    return value


def build_pcb_edit_argv(op, params, project_dir, board=None):
    """POST /pcb-edit request -> pcb_edit.py argv, or None.

    Whitelist mapping like build_run_argv: the UI picks one fixed subcommand
    plus a small set of validated geometry fields, nothing else reaches the
    CLI (trust boundary). `board` is a project-relative .kicad_pcb name and
    is required - edits always pin one concrete board. The session and the
    ledger stay the CLI's own (omitted --session continues the active
    session)."""
    if (not isinstance(params, dict) or not isinstance(op, str)
            or op not in PCBEDIT_OPS):
        return None
    source = project_board(project_dir, board)
    if not source:
        return None
    args = [op]
    if op == "add-track":
        pts = params.get("points")
        if not isinstance(pts, list) or not 2 <= len(pts) <= 64:
            return None
        text = []
        for p in pts:
            one = _edit_point(p)
            if one is None:
                return None
            text.append(one)
        net = _edit_net(params.get("net"))
        if net is None:
            return None
        args += ["--points", " ".join(text), "--net", net]
        layer = params.get("layer")
        if layer is not None:
            if not isinstance(layer, str) or not PCBEDIT_LAYER_RE.fullmatch(layer):
                return None
            args += ["--layer", layer]
        width = params.get("width")
        if width is not None:
            width = _edit_num(width, 0.001, 25)
            if width is None:
                return None
            args += ["--width", "%g" % width]
    elif op == "add-via":
        at = _edit_point(params.get("at"))
        net = _edit_net(params.get("net"))
        if at is None or net is None:
            return None
        args += ["--at", at, "--net", net]
        for key in ("size", "drill"):
            val = params.get(key)
            if val is not None:
                val = _edit_num(val, 0.001, 25)
                if val is None:
                    return None
                args += ["--" + key, "%g" % val]
        layers = params.get("layers")
        if layers is not None:
            if not isinstance(layers, list) or not 1 <= len(layers) <= 2:
                return None
            toks = []
            for lay in layers:
                if (not isinstance(lay, str)
                        or not PCBEDIT_VIALAYER_RE.fullmatch(lay)):
                    return None
                toks.append(lay)
            args += ["--layers", ",".join(toks)]
    elif op == "move-track-end":
        uid = _edit_uuid(params.get("uuid"))
        which = params.get("which")
        to = _edit_point(params.get("to"))
        if uid is None or which not in ("start", "end") or to is None:
            return None
        args += ["--uuid", uid, "--which", which, "--to", to]
    elif op == "move-segment":
        uid = _edit_uuid(params.get("uuid"))
        dx = _edit_num(params.get("dx"), -1000, 1000)
        dy = _edit_num(params.get("dy"), -1000, 1000)
        if uid is None or dx is None or dy is None:
            return None
        args += ["--uuid", uid, "--dx", "%g" % dx, "--dy", "%g" % dy]
    elif op == "delete-items":
        uids = params.get("uuids")
        if not isinstance(uids, list) or not 1 <= len(uids) <= 32:
            return None
        for u in uids:
            uid = _edit_uuid(u)
            if uid is None:
                return None
            args += ["--uuid", uid]
    return [sys.executable, PCBEDIT_SCRIPT, source] + args + ["--json"]


def run_pcb_edit(argv, project_dir=None):
    """one pcb_edit.py call -> (rc, stdout, stderr); never raises, never exits."""
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True,
                              timeout=PCBEDIT_TIMEOUT, env=helper_env(project_dir))
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 3, "", "pcb_edit timed out after %ss" % PCBEDIT_TIMEOUT   # exit 3
    except OSError as exc:
        return 1, "", "pcb_edit failed to start: %s" % exc              # exit 1


def pcb_edit_report(out, err):
    """pcb_edit stdout/stderr -> (data, code, message) for the UI response.

    Success payloads are the CLI's --json report; refusals carry the error
    code (e.g. "collision" on exit 5) from the CLI's stderr JSON."""
    data = None
    try:
        parsed = json.loads((out or "").strip() or "null")
        if isinstance(parsed, dict):
            data = parsed
    except ValueError:
        data = None
    code = message = None
    text = (err or "").strip()
    if text:
        start = text.find("{")
        obj = None
        if start >= 0:
            try:
                obj = json.loads(text[start:])
            except ValueError:
                obj = None
        if isinstance(obj, dict) and isinstance(obj.get("error"), dict):
            code = str(obj["error"].get("code") or "") or None
            message = str(obj["error"].get("message") or "") or None
        if message is None:
            message = text[-300:]
    return data, code, message


def build_enlarge_argv(project_dir, gate):
    """place-overflow gate.json -> pcb_autoplace --enlarge argv, or None.

    Trust boundary: the gate file feeds a subprocess argv; the board ref must
    be a plain relative .kicad_pcb path resolving inside the project dir. The
    run writes a bigger Edge.Cuts rectangle - only ever start it from the
    answer path after 'enlarge board' is received (§7 gate).
    """
    if not isinstance(gate, dict) or gate.get("kind") != "place-overflow":
        return None
    rel = str(gate.get("pcb") or "").strip().replace("\\", "/")
    cand = os.path.join(project_dir, rel)
    root = os.path.realpath(project_dir)
    if (not rel or rel.startswith("/") or ".." in rel.split("/")
            or not rel.endswith(".kicad_pcb") or not os.path.isfile(cand)):
        return None
    if os.path.commonpath([root, os.path.realpath(cand)]) != root:
        return None
    return [sys.executable, os.path.join(HERE, "pcb_autoplace.py"), cand,
            "--json", "--enlarge", "-o", cand, "--project", project_dir]


def run_detail(data, rc):
    """stdout json + exit code -> (one-line detail, metric extras)."""
    metrics = {}
    if isinstance(data, dict):
        counts = data.get("counts")
        after, files = data.get("after"), data.get("files")
        part = data.get("part")
        if isinstance(counts, dict):
            metrics = {"errors": counts.get("error", 0),
                       "warnings": counts.get("warning", 0)}
        elif isinstance(after, dict):
            metrics = {"unconnected": after.get("unconnected", 0),
                       "tracks": after.get("tracks", 0),
                       "vias": after.get("vias", 0)}
        elif isinstance(files, list):
            metrics = {"files": len(files)}
        elif (isinstance(data.get("status"), str)
              and isinstance(data.get("placed"), int)):
            metrics = {"placed": data.get("placed", 0),
                       "overflow": data.get("overflow", 0)}
        elif isinstance(part, dict) and ("symbols" in part
                                         or "footprints" in part):
            metrics = {"symbols": len(part.get("symbols") or []),
                       "footprints": len(part.get("footprints") or [])}
        elif isinstance(data.get("tidy"), dict):
            tidy = data["tidy"]
            metrics = {"moved": tidy.get("moved", 0),
                       "removed": tidy.get("removed", 0)}
        elif isinstance(data.get("measures"), dict) and "returncode" in data:
            metrics = {"measures": len(data["measures"])}
    if "errors" in metrics:
        detail = ("clean" if not (metrics["errors"] or metrics["warnings"]) else
                  "%d errors, %d warnings" % (metrics["errors"], metrics["warnings"]))
    elif "unconnected" in metrics:
        detail = "%d unconnected, %d tracks" % (metrics["unconnected"], metrics["tracks"])
    elif "files" in metrics:
        detail = "%d files" % metrics["files"]
    elif "symbols" in metrics:
        detail = "imported %d symbols, %d footprints" % (
            metrics["symbols"], metrics["footprints"])
    elif "moved" in metrics:
        detail = "%d moved, %d removed" % (metrics["moved"], metrics["removed"])
    elif "placed" in metrics:
        detail = "placed %d, overflow %d" % (metrics["placed"], metrics["overflow"])
    elif "measures" in metrics:
        detail = "%d measures" % metrics["measures"]
    else:
        detail = "exit %d" % rc
    return detail, metrics


def append_activity(project_dir, row):
    os.makedirs(os.path.dirname(activity_path(project_dir)), exist_ok=True)
    with open(activity_path(project_dir), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def run_tool_background(viewer, tool, argv):
    """run one whitelisted CLI; report to .netloom/activity.jsonl + reports/."""
    t0, rc, data = time.time(), 1, None
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=RUN_TIMEOUT, cwd=viewer.project_dir,
                              env=helper_env(viewer.project_dir))
        rc = proc.returncode
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            data = None
        if rc not in (0, 5):
            viewer.log("run %s exit %d: %s"
                       % (tool, rc, (proc.stderr or "").strip()[-200:]))
    except subprocess.TimeoutExpired:
        rc = 3
        viewer.log("run %s timeout after %ds" % (tool, RUN_TIMEOUT))
    except OSError as exc:
        viewer.log("run %s failed: %s" % (tool, exc))
    finally:
        with viewer._run_lock:
            viewer.active_runs.discard(tool)
    detail, metrics = run_detail(data, rc)
    row = {"ts": fmt_clock_ts(), "tool": os.path.basename(argv[1]),
           "label": SCRIPT_LABELS.get(os.path.basename(argv[1]), tool),
           "exit": rc, "duration_s": round(time.time() - t0, 1), "detail": detail}
    row.update(metrics)
    append_activity(viewer.project_dir, row)
    spec = RUN_TOOLS.get(tool)
    if isinstance(data, dict) and spec:        # feeds DRC pane + reports lane
        target = os.path.join(viewer.project_dir, "reports",
                              spec[2] + ".json")
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            tmp = target + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False)
            os.replace(tmp, target)
        except OSError as exc:
            viewer.log("run %s report write failed: %s" % (tool, exc))
    artifact = STAMP_ARTIFACTS.get(tool)
    if artifact and rc == 0:
        try:
            freshness.stamp(viewer.project_dir, artifact)
        except OSError as exc:
            viewer.log("run %s freshness stamp failed: %s" % (tool, exc))


class Viewer:
    """Render/watch loop + status.json writer for one project directory."""

    def __init__(self, project_dir, port, view_dir, log_path):
        self.project_dir = project_dir
        self.port = port
        self.view_dir = view_dir
        self.log_path = log_path
        self.render_script = RENDER_SCRIPT
        self.stop = threading.Event()
        self._log_lock = threading.Lock()
        self._child = None
        self._done = {}          # kind -> (path, mtime) of the last attempt
        self._snapshot = None
        self._events = []        # rolling file-change events, newest first
        self._stage_hist = self._load_stage_hist()
        self._layers = []        # discovered copper layers (pcb_info)
        self._edge = None        # "Edge.Cuts" when its svg was produced
        self._bom = None         # cached status.json.bom
        self._sim_cache = {}     # raw path -> (mtime, parsed)
        self.active_runs = set()          # UI-triggered tools currently running
        self._run_lock = threading.Lock()
        self.active_board = None    # G2: selected board (rel path) or None = auto
        self._status_lock = threading.Lock()
        self._fresh_retry = 0.0    # freshness auto-rebuild backoff

    # -- logging ----------------------------------------------------------- #

    def log(self, message):
        line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
        with self._log_lock:
            try:
                with open(self.log_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        print("netloom: " + message, flush=True)

    # -- subprocess handling ----------------------------------------------- #

    def _kill_child(self, proc):
        """Signal a render child's whole session; never touches its pipes.

        Only the owning thread reads the pipes (`communicate`), so this stays
        safe when shutdown() runs from another thread.
        """
        for sig, grace in ((signal.SIGTERM, 3.0), (signal.SIGKILL, 2.0)):
            try:
                os.killpg(os.getpgid(proc.pid), sig)
            except OSError:
                try:
                    proc.send_signal(sig)
                except OSError:
                    pass
            deadline = time.time() + grace
            while proc.poll() is None and time.time() < deadline:
                time.sleep(0.2)
            if proc.poll() is not None:
                return

    def _run_child(self, cmd):
        """Run a render; on shutdown kill the child tree. -> (rc|None, stderr)."""
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE, text=True,
                                    start_new_session=True,
                                    env=helper_env(self.project_dir))
        except OSError as exc:
            self.log("cannot run %s: %s" % (cmd[0], exc))
            return 1, ""
        self._child = proc
        try:
            while True:
                try:
                    _, err = proc.communicate(timeout=0.25)
                except subprocess.TimeoutExpired:
                    if self.stop.is_set():
                        self._kill_child(proc)
                        self._drain(proc)
                        return None, "cancelled at shutdown"
                    continue
                if self.stop.is_set():
                    return None, "cancelled at shutdown"
                return proc.returncode, err or ""
        finally:
            self._child = None

    @staticmethod
    def _drain(proc):
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass

    def shutdown(self):
        self.stop.set()
        child = self._child
        if child is not None and child.poll() is None:
            self._kill_child(child)

    # -- render loop ------------------------------------------------------- #

    def board_source(self):
        """absolute path of the active board (selected or newest)."""
        rel = self.active_board or default_board(self.project_dir)
        return os.path.join(self.project_dir, rel) if rel else None

    def select_board(self, requested):
        """?board= / POST board -> project-relative board file or None (auto).

        Trust boundary: exact match against the discovered board list;
        unknown names fall back to auto and never leave the project dir."""
        sel = validate_board(find_boards(self.project_dir), requested)
        self.active_board = sel
        return sel

    # -- freshness (decision 5): source digests -> artifact staleness -------- #

    def _freshness_extra(self):
        """derived files living in the view dir (not the project dir)."""
        return {
            "bom": [os.path.join(self.view_dir, "bom.csv")],
            "renders": ([os.path.join(self.view_dir, "pcb.png"),
                         os.path.join(self.view_dir, "sch.png")] +
                        sorted(glob.glob(os.path.join(self.view_dir,
                                                      "copper-*.svg")))),
        }

    def freshness_status(self):
        return freshness.status(self.project_dir, self._freshness_extra())

    def rebuild_stale(self):
        """auto-rebuild cheap stale artifacts (renders, BOM), rate-limited."""
        now = time.time()
        if now - self._fresh_retry < FRESH_RETRY_S:
            return
        self._fresh_retry = now
        for name in freshness.auto_stale_names(self.project_dir,
                                               self._freshness_extra()):
            if name == "renders":
                for kind in ("pcb", "sch"):
                    source = (self.board_source() if kind == "pcb" else
                              newest_file(self.project_dir, "*.kicad_sch"))
                    if not source:
                        continue
                    self.render(kind, source)
                    try:
                        self._done[kind] = (source, os.stat(source).st_mtime)
                    except OSError:
                        pass
            elif name == "bom":
                source = newest_file(self.project_dir, "*.kicad_sch")
                if source:
                    self._bom = self.build_bom(source)

    def _pending(self):
        jobs = []
        for kind, pattern in (("pcb", "*.kicad_pcb"), ("sch", "*.kicad_sch")):
            path = (self.board_source() if kind == "pcb"
                    else newest_file(self.project_dir, pattern))
            if not path:
                continue
            try:
                mtime = os.stat(path).st_mtime
            except OSError:
                continue
            if self._done.get(kind) != (path, mtime):
                jobs.append((kind, path, mtime))
        return jobs

    def render(self, kind, source):
        outdir = os.path.join(self.view_dir, kind)
        os.makedirs(outdir, exist_ok=True)
        cmd = [sys.executable or "python3", self.render_script, source,
               "-o", outdir, "--format", "png", "--json"]
        self.log("render %s: %s" % (kind, os.path.basename(source)))
        rc, err = self._run_child(cmd)
        if rc is None:
            return
        if rc != 0:
            self.log("render %s failed (rc %d): %s" % (kind, rc, err.strip()[-600:]))
            return
        newest = newest_file(outdir, "*.png")
        if not newest:
            self.log("render %s produced no png in %s" % (kind, outdir))
            return
        target = os.path.join(self.view_dir, kind + ".png")
        tmp = target + ".tmp"
        shutil.copyfile(newest, tmp)
        os.replace(tmp, target)
        self.log("%s <- %s" % (os.path.basename(target), os.path.basename(newest)))
        if kind == "pcb":
            self.render_copper(source)
        elif kind == "sch":
            self._bom = self.build_bom(source)
        freshness.stamp(self.project_dir, "renders")

    # -- v3: stage history, copper layers, BOM, sim, export ----------------- #

    def _load_stage_hist(self):
        raw = read_json(os.path.join(self.view_dir, "stage-history.json"))
        return raw if isinstance(raw, list) else []

    def _stage_history(self, stage):
        """own stage history: [{n, name, ts, dur}] (spec §3 stage_history)."""
        hist = self._stage_hist
        if stage:
            key = (stage["n"], stage["name"])
            if not hist or (hist[-1].get("n"), hist[-1].get("name")) != key:
                hist.append({"n": stage["n"], "name": stage["name"],
                             "ts": time.time()})
                try:
                    with open(os.path.join(self.view_dir, "stage-history.json"),
                              "w", encoding="utf-8") as fh:
                        json.dump(hist, fh)
                except OSError:
                    pass
        out = []
        now = time.time()
        for i, h in enumerate(hist):
            nxt = hist[i + 1].get("ts") if i + 1 < len(hist) else None
            row = {"n": h.get("n"), "name": h.get("name"),
                   "ts": clock(h.get("ts", 0)),
                   "dur": int(nxt - h["ts"]) if nxt else None}
            if nxt is None:      # running slice: live seconds (dur stays null)
                row["now_dur"] = int(now - h.get("ts", now))
            out.append(row)
        return out

    def render_copper(self, source):
        """one SVG per discovered copper layer (+ Edge.Cuts) via kicad_render."""
        rc, out = run_capture([sys.executable or "python3", PCBINFO_SCRIPT,
                               source, "--json"], project_dir=self.project_dir)
        layers = []
        if rc == 0:
            start, end = out.find("{"), out.rfind("}")
            if 0 <= start < end:
                try:
                    info = json.loads(out[start:end + 1])
                    layers = [str(x) for x in (info.get("copper_layers") or [])]
                except ValueError:
                    layers = []
        if not layers:
            self.log("copper: no layers discovered from %s"
                     % os.path.basename(source))
            return
        self._layers = layers
        want = layers + ["Edge.Cuts"]
        outdir = os.path.join(self.view_dir, "cu")
        os.makedirs(outdir, exist_ok=True)
        rc, err = self._run_child([sys.executable or "python3", self.render_script,
                                   source, "-o", outdir, "--format", "svg",
                                   "--layers", ",".join(want), "--json"])
        if rc != 0:
            self.log("copper render failed (rc %s): %s" % (rc, err.strip()[-400:]))
            return
        produced = {}
        for path in glob.glob(os.path.join(outdir, "*.svg")):
            produced[norm_layer(os.path.splitext(os.path.basename(path))[0])] = path
        self._edge = None
        for lay in want:
            key = norm_layer(lay)
            hit = next((p for k, p in produced.items() if key in k), None)
            if not hit:
                continue
            target = os.path.join(self.view_dir, "copper-%s.svg" % lay)
            tmp = target + ".tmp"
            shutil.copyfile(hit, tmp)
            os.replace(tmp, target)
            if lay == "Edge.Cuts":
                self._edge = "Edge.Cuts"
        self.log("copper: %s (+%s)" % (",".join(layers), self._edge or "no edge"))

    def build_bom(self, source):
        """kicad_bom.py -o VIEWDIR/bom.csv -> status.json.bom (value+footprint)."""
        out_csv = os.path.join(self.view_dir, "bom.csv")
        rc, err = self._run_child([sys.executable or "python3", BOM_SCRIPT,
                                   source, "-o", out_csv, "--json"])
        if rc != 0 or not os.path.isfile(out_csv):
            self.log("bom export failed (rc %s): %s" % (rc, err.strip()[-400:]))
            return None
        groups, lines, rows = [], 0, []
        try:
            with open(out_csv, newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    lines += 1
                    raw = {k: (v or "").strip() for k, v in row.items()}
                    refs = (row.get("Reference") or "").strip()
                    value = (row.get("Value") or "").strip()
                    fp = (row.get("Footprint") or "").strip().split(":")[-1]
                    rows.append(dict(raw, ref=refs, value=value, footprint=fp))
                    qty_raw = (row.get("QUANTITY") or "1").strip() or "1"
                    qty = int(qty_raw) if qty_raw.isdigit() else 1
                    for g in groups:
                        if (g["value"], g["footprint"]) == (value, fp):
                            g["refs"] += ", " + refs
                            g["qty"] += qty
                            break
                    else:
                        groups.append({"refs": refs, "value": value,
                                       "footprint": fp, "qty": qty})
        except OSError as exc:
            self.log("bom parse failed: %s" % exc)
            return None
        freshness.stamp(self.project_dir, "bom")
        return {"updated": mtime_clock(out_csv), "lines": lines, "groups": groups,
                "rows": rows, "count": len(rows), "csv_url": "/bom.csv",
                "generated_ts": mtime_clock(out_csv)}

    def _sim_status(self, running):
        """status.json.sim from <project>/sim/*.raw (+ measures json; fallback:
        newest *.raw anywhere in the project)."""
        sim_dir = os.path.join(self.project_dir, SIM_DIR)
        raws = glob.glob(os.path.join(sim_dir, "*.raw"))
        if raws:
            raws = sorted(raws, key=lambda p: os.stat(p).st_mtime)[-3:]
        else:
            raws = glob.glob(os.path.join(self.project_dir, "*.raw"))
            raws = sorted(raws, key=lambda p: os.stat(p).st_mtime)[-1:]
        analyses = []
        measures = {}
        newest_json = sim_measures_json(sim_dir)
        if newest_json:
            blob = read_json(newest_json)
            if isinstance(blob, dict) and isinstance(blob.get("measures"), dict):
                measures = {str(k): (v if isinstance(v, (int, float)) else str(v))
                            for k, v in blob["measures"].items()}
        for path in raws:
            try:
                mtime = os.stat(path).st_mtime
            except OSError:
                continue
            cached = self._sim_cache.get(path)
            if not cached or cached[0] != mtime:
                cached = (mtime, parse_rawfile(path))
                self._sim_cache[path] = cached
            parsed = cached[1]
            if parsed:
                entry = dict(parsed)
                entry["measures"] = dict(parsed.get("measures") or measures)
                analyses.append(entry)
        merged = dict(measures)                    # spec: top-level measures
        for an in analyses:
            for k, v in (an.get("measures") or {}).items():
                merged.setdefault(k, v)
        probes, page = self._sim_probes(analyses)
        return {"running": any(r["tool"] == "spice_run.py" for r in running),
                "analyses": analyses, "measures": merged,
                "probes": probes, "page": page}

    def _sim_netlist(self, sch):
        """kicadxml netlist at <viewdir>/sim.net, rebuilt when the schematic
        changes; returns the XML text ('' when unavailable)."""
        try:
            mtime = os.stat(sch).st_mtime
        except OSError:
            return ""
        cached = getattr(self, "_net_cache", None)
        if cached and cached[0] == mtime:
            return cached[1]
        out = os.path.join(self.view_dir, "sim.net")
        xml_text = ""
        try:
            script = os.path.join(HERE, "kicad_netlist.py")
            common.run([sys.executable, script, sch, "--format", "kicadxml",
                        "-o", out], 60)
            if os.path.isfile(out):
                with open(out, encoding="utf-8") as fh:
                    xml_text = fh.read()
        except (SystemExit, Exception):
            xml_text = ""
        self._net_cache = (mtime, xml_text)
        return xml_text

    def _sim_probes(self, analyses):
        """G3c: numbered probe markers -> schematic pin coordinates.

        Probe nodes come from the deck's .probe/.meas lines (falling back to the
        waveform series when the deck declares none); each dot is colored by its
        matching legend trace and mapped to pin coordinates via the netlist."""
        sch = newest_file(self.project_dir, "*.kicad_sch")
        if not sch:
            return [], [297.0, 210.0]
        page = sch_page_size(sch)
        by_node = {}
        for an in analyses:
            for s in (an.get("series") or []):
                node = norm_net(probe_node(s.get("name", "")))
                if not node:
                    continue
                meta = by_node.setdefault(node, {"color": s.get("color"),
                                                 "names": []})
                nm = s.get("name")
                if nm and nm not in meta["names"]:
                    meta["names"].append(nm)
        nodes = sim_probe_nodes(self.project_dir)   # .probe/.meas first
        for node in by_node:                        # then any series-only nodes
            if node not in nodes:
                nodes.append(node)
        if not nodes:
            return [], page
        positions = {}
        try:
            import kicad_topology
            positions = kicad_topology.sch_positions(sch)
        except (SystemExit, Exception):
            positions = {}
        pinmap = netlist_pin_map(self._sim_netlist(sch), positions)
        probes = []
        for i, node in enumerate(nodes, 1):
            meta = by_node.get(node, {})
            probes.append({"n": i, "node": node, "color": meta.get("color"),
                           "names": meta.get("names", []),
                           "pins": pinmap.get(node, [])})
        return probes, page

    def _zip(self, name, srcs):
        """lazy ZIP bundle in the view dir, rebuilt when any source is newer."""
        target = os.path.join(self.view_dir, name)
        try:
            newest = max(os.stat(p).st_mtime for p in srcs if os.path.isfile(p))
        except ValueError:
            return None
        if os.path.isfile(target) and os.stat(target).st_mtime >= newest:
            return target
        tmp = target + ".tmp"
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
                for p in srcs:
                    if not os.path.isfile(p):
                        continue
                    try:
                        arc = os.path.relpath(p, self.project_dir)
                    except ValueError:
                        arc = os.path.basename(p)
                    if arc.startswith(".."):
                        arc = os.path.basename(p)
                    zf.write(p, arc)
            os.replace(tmp, target)
        except OSError as exc:
            self.log("zip %s failed: %s" % (name, exc))
            return None
        return target

    def make_zips(self):
        """Project ZIP / EasyEDA ZIP / LTspice ZIP (spec §8)."""
        stem = os.path.basename(os.path.abspath(self.project_dir))
        proj = project_files(self.project_dir)
        cirs, raw = sim_files(self.project_dir)
        bom_csv = os.path.join(self.view_dir, "bom.csv")
        zips = {}
        if proj:
            zips["project"] = self._zip(stem + "-project.zip", proj)
        easy = proj + fab_files(self.project_dir)
        if os.path.isfile(bom_csv):
            easy = easy + [bom_csv]
        if easy:
            zips["easyeda"] = self._zip(stem + "-easyeda.zip", easy)
        gerb = fab_files(self.project_dir)
        if gerb:
            zips["gerbers"] = self._zip(stem + "-gerbers.zip", gerb)
        lt = cirs + ([raw] if raw else [])
        if lt:
            zips["ltspice"] = self._zip(stem + "-ltspice.zip", lt)
        return zips

    def _export_status(self):
        if not os.path.isdir(self.project_dir):
            return None
        zips = self.make_zips()
        kicad = [{"file": os.path.basename(p), "size": file_size(p)}
                 for p in project_files(self.project_dir)]
        if zips.get("project"):
            kicad.append({"file": os.path.basename(zips["project"]),
                          "size": file_size(zips["project"])})
        easy = []
        if zips.get("easyeda"):
            easy.append({"file": os.path.basename(zips["easyeda"]),
                         "size": file_size(zips["easyeda"])})
        lt = []
        cirs, raw = sim_files(self.project_dir)
        for p in cirs:
            lt.append({"file": os.path.basename(p), "size": file_size(p)})
        if raw:
            lt.append({"file": os.path.basename(raw), "size": file_size(raw)})
        if zips.get("ltspice"):
            lt.append({"file": os.path.basename(zips["ltspice"]),
                       "size": file_size(zips["ltspice"])})
        groups = [{"label": "KiCad", "items": kicad}]
        if easy:
            groups.append({"label": "EasyEDA", "items": easy})
        if lt:
            groups.append({"label": "LTspice", "items": lt})
        if zips.get("gerbers"):
            groups.append({"label": "JLCPCB", "items": [
                {"file": os.path.basename(zips["gerbers"]),
                 "size": file_size(zips["gerbers"])}]})
        return {"groups": groups, "note": EXPORT_NOTE}

    def find_export(self, name):
        for base in (self.view_dir, self.project_dir,
                     os.path.join(self.project_dir, SIM_DIR),
                     os.path.join(self.project_dir, "reports"),
                     os.path.join(self.project_dir, "local-parts"),
                     state_path(self.project_dir, "attachments")):
            path = os.path.join(base, name)
            if os.path.isfile(path):
                return path
        # ponytail: bounded basename walk for files outside the fixed bases
        # (datasheets/, nested pdfs); first hit wins - ambiguous names resolve
        # in tree order, upgrade to a full relative-path /doc/ route if it bites
        root = os.path.abspath(self.project_dir)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            if dirpath.rstrip(os.sep).count(os.sep) - root.count(os.sep) >= 6:
                dirnames[:] = []
            if name in filenames:
                return os.path.join(dirpath, name)
        return None

    def run_render_loop(self):
        while not self.stop.is_set():
            for kind, source, mtime in self._pending():
                if self.stop.is_set():
                    return
                self.render(kind, source)
                self._done[kind] = (source, mtime)
            self.rebuild_stale()
            self.stop.wait(SCAN_INTERVAL)

    # -- status ------------------------------------------------------------ #

    def _update_events(self):
        snap = snapshot(self.project_dir)
        fresh = []
        for rel, mtime in snap.items():
            previous = None if self._snapshot is None else self._snapshot.get(rel)
            if previous is not None and mtime <= previous:
                continue
            kind = classify(rel)
            if kind:
                fresh.append({"ts": clock(mtime), "kind": kind, "file": rel,
                              "agent": False, "_sort": mtime})
        if self._snapshot is None:            # seed history from what is on disk
            fresh.sort(key=lambda row: -row["_sort"])
            fresh = fresh[:EVENT_SEED]
        self._snapshot = snap
        self._events = (fresh + self._events)[:EVENT_LIMIT]
        merged = self._events + read_activity(self.project_dir)
        merged.sort(key=lambda row: -row["_sort"])
        events = []
        for row in merged[:EVENT_LIMIT]:
            row = dict(row)                      # keep _sort on the stored rows
            row.pop("_sort", None)
            if (row.get("kind") == "Report written"
                    and whitelisted_report(row.get("file", ""))):
                rep = summarize_report(os.path.join(self.project_dir, row["file"]))
                if rep:
                    row["report"] = rep
            events.append(row)
        return events

    def _copper_status(self):
        """status.json.copper: per-layer SVG urls + board provenance."""
        board = self.board_source() if os.path.isdir(self.project_dir) else None
        if not self._layers and not board:
            return None
        layers = {}
        for lay in self._layers:
            name = "copper-%s.svg" % lay
            if os.path.isfile(os.path.join(self.view_dir, name)):
                layers[lay] = "/" + name
        svgs = glob.glob(os.path.join(self.view_dir, "copper-*.svg"))
        gen = max((os.stat(x).st_mtime for x in svgs), default=None)
        return {"layers": layers, "board": board,
                "mtime": mtime_clock(board) if board else None,
                "generated_ts": clock(gen) if gen else None}

    def build_status(self, channel=None):
        with self._status_lock:   # status writer thread + live /status.json
            return self._build_status(channel)

    def _build_status(self, channel):
        project = os.path.basename(os.path.abspath(self.project_dir))
        has_project = os.path.isdir(self.project_dir)
        has_files = has_project and any(
            glob.glob(os.path.join(self.project_dir, pattern))
            for pattern in ("*.kicad_pcb", "*.kicad_sch", "*.kicad_pro"))
        stage = read_stage(self.project_dir) if has_project else None
        running = detect_running()
        fr, conv = read_freerouting()
        if fr:
            for row in running:
                if row["tool"] == "freerouting":
                    row["fr"] = {"pass": fr["pass"], "score": fr["score"],
                                 "unconn": fr["unconn"], "viol": fr["viol"]}
        # GOAL A shape; "active" comes from the live process chips
        fr_active = any(row["tool"] == "freerouting" for row in running)
        fr_status = None
        if fr or fr_active:
            f = fr or {}
            fr_status = {
                "active": fr_active,
                "pass": f.get("pass"),
                "score_before": f.get("score_before"),
                "score_after": f.get("score"),
                "router_score": f.get("router_score"),
                "incomplete_connections": f.get("unconn"),
                "clearance_violations": f.get("viol"),
                "job_state": f.get("state"),
                "last_line_ts": f.get("last_line_ts"),
            }
        stage_history = self._stage_history(stage)
        # GOAL B: live process chips join the history as running rows
        runs = read_runs(self.project_dir) if has_project else []
        runs = [{"ts": clock(time.time() - row["elapsed"]), "tool": row["tool"],
                 "label": row["label"], "exit": None,
                 "duration_s": row["elapsed"],
                 "detail": "running \u00b7 pid %d" % row["pid"],
                 "metrics": {"pid": row["pid"]}, "running": True}
                for row in running] + runs
        cu_paths = glob.glob(os.path.join(self.view_dir, "copper-*.svg"))
        cu_mtime = max((os.stat(p).st_mtime for p in cu_paths), default=None)
        cid = channel if valid_channel_id(channel) else CHAT_MAIN
        chat_tail, chat_skipped = (read_chat_tail(self.project_dir, channel=cid)
                                   if has_project else ([], 0))
        chat_channels = list_channels(self.project_dir) if has_project else []
        chat_dispatch, dispatch_errors = (read_dispatch(self.project_dir)
                                          if has_project else ({}, []))
        status = {
            "project": project if has_project else None,
            "port": self.port,
            "empty": not has_files,
            "stage": stage,
            "running": running,
            "events": self._update_events(),
            "images": {"pcb_mtime": mtime_clock(os.path.join(self.view_dir, "pcb.png")),
                       "sch_mtime": mtime_clock(os.path.join(self.view_dir, "sch.png")),
                       "cu_mtime": clock(cu_mtime) if cu_mtime else None},
            "boards": list_boards(self.project_dir) if has_project else [],
            "active_board": (self.active_board
                             or default_board(self.project_dir)),
            "layers": self._layers,
            "edge": self._edge,
            "copper": self._copper_status(),
            "freerouting": fr_status,
            "conv": conv,
            "bom": self._bom,
            "runs": runs,
            "stage_history": stage_history,
            "stages": stage_history,
            "reports": read_reports(self.project_dir) if has_project else [],
            "chat": {"tail": chat_tail, "dispatch": chat_dispatch,
                     "skipped": chat_skipped, "channel": cid,
                     "channels": chat_channels,
                     "dispatch_errors": dispatch_errors},
            "dispatch": chat_dispatch,          # top-level alias (card wording)
            "gate": read_gate(self.project_dir) if has_project else None,
            "verify": read_verify(self.project_dir) if has_project else None,
            "export": self._export_status() if has_files else None,
            "sim": (self._sim_status(running) if has_project
                    else {"running": False, "analyses": []}),
        }
        for key, value in build_features(self).items():
            status.setdefault(key, value)   # contract: reserved keys always present
        return status

    def write_status(self):
        payload = self.build_status()
        tmp = os.path.join(self.view_dir, "status.json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=1, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, os.path.join(self.view_dir, "status.json"))

    def run_status_loop(self):
        ticks = 0
        while not self.stop.is_set():
            try:
                self.write_status()
            except Exception as exc:                       # keep serving
                self.log("status update failed: %s" % exc)
            ticks += 1
            if ticks % 5 == 0:                            # 5s dirty check
                try:
                    git_autocommit(self.project_dir)
                except Exception:
                    pass
            self.stop.wait(STATUS_INTERVAL)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, viewer=None, **kwargs):
        self.viewer = viewer
        super().__init__(*args, **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt, *args):                     # no access-log spam
        pass

    # -- api: export download, chat send, gate answer ----------------------- #

    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve_html(self, file_path):
        """one html file served fresh (edit + refresh); json 404 when missing."""
        try:
            with open(file_path, "rb") as fh:
                body = fh.read()
        except OSError:
            return self._json(404, {"ok": False, "reason": "no page"})
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _v5_index(self):
        """v5 shell index: the view-dir copy (what /v5/ serves) or the source."""
        view_dir = getattr(self.viewer, "view_dir", None)
        if view_dir:
            copy = os.path.join(view_dir, "v5", "index.html")
            if os.path.isfile(copy):
                return copy
        return os.path.join(V5_DIR, "index.html")

    def _refused(self, write):
        """403 for a rebound Host or a cross-site write (view_api_v1 has the
        rules); True when the request was answered here."""
        reason = view_api_v1.request_refusal(self, write)
        if not reason:
            return False
        self.close_connection = True        # an unread POST body stays unread
        self._json(403, {"ok": False, "reason": reason})
        return True

    def do_HEAD(self):
        if self._refused(write=False):
            return None
        return super().do_HEAD()

    def do_GET(self):
        if self._refused(write=False):
            return None
        path = urllib.parse.urlparse(self.path).path
        if view_api_v1.handles(path):       # /api/v1/* and the web client's files
            return view_api_v1.handle(self, self.viewer.project_dir if self.viewer else None)
        if path in ("/", "/index.html"):    # the web client is the page at /
            return view_api_v1.serve_root(self)
        if path in ("/v5", "/v5/"):         # the old interface, kept
            return self._serve_html(self._v5_index())
        if path == "/legacy":               # old single-file page stays served
            return self._serve_html(PAGE_PATH)
        if path == "/export":
            return self.handle_export()
        if path.startswith("/doc/"):
            return self._serve_named(path[5:], attach=False)
        if path == "/files.json":
            return self.handle_files()
        if path == "/parts":
            return self.handle_parts()
        if path == "/parts-detail":
            return self.handle_parts_detail()
        if path == "/git.json":
            return self.handle_git_log()
        if path == "/status.json":
            return self.handle_status()
        if path == "/sim/graphs":
            return self.handle_sim_graphs()
        if path == "/diagrams":
            return self.handle_diagrams()
        if path == "/model-items":
            return self.handle_model_items()
        if path == "/agent-ghosts":
            return self.handle_agent_ghosts()
        if path == "/freshness":            # M5 freshness layer
            return self.handle_freshness()
        return super().do_GET()

    def handle_freshness(self):
        """GET /freshness -> {source, artifacts:[{name, generated_ts, stale}]}."""
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        try:
            status = self.viewer.freshness_status()
        except OSError as exc:
            return self._json(500, {"ok": False, "reason": str(exc)})
        return self._json(200, {"ok": True, "source": status["source"],
                                "artifacts": status["artifacts"]})

    def handle_status(self):
        """live status.json: ?board= selects the board, ?channel= the chat."""
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        channel = (qs.get("channel") or [""])[0] or None
        if self.viewer:
            if "board" in qs:
                self.viewer.select_board((qs.get("board") or [""])[0])
            payload = self.viewer.build_status(channel=channel)
        else:
            payload = {}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_export(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return self._serve_named((qs.get("file") or [""])[0], attach=True)

    def handle_files(self):
        root = self.viewer.project_dir if self.viewer else None
        if not root or not os.path.isdir(root):
            return self._json(404, {"ok": False, "reason": "no project"})
        out = []

        def walk(rel, depth):
            d = os.path.join(root, rel) if rel else root
            try:
                names = sorted(os.listdir(d))
            except OSError:
                return
            for nm in names:
                # .netloom/ is the viewer's own state folder (chat, lock,
                # backups, history), not a project file: keep it out of the tree
                if nm in (".git", ".netloom"):
                    continue
                relp = (rel + "/" if rel else "") + nm
                try:
                    st = os.stat(os.path.join(root, relp))
                except OSError:
                    continue
                isdir = os.path.isdir(os.path.join(root, relp))
                out.append({"path": relp, "dir": isdir,
                            "size": 0 if isdir else st.st_size,
                            "mtime": st.st_mtime})
                if isdir and depth < 6:
                    walk(relp, depth + 1)

        walk("", 0)
        return self._json(200, {"ok": True,
                                "project": os.path.basename(root),
                                "files": out})


    def handle_model_items(self):
        """GET /model-items?kind=pcb|sch[&file=...] -> M2 geometry for the v5
        canvas overlays (read-only mirror of the edit trust boundary)."""
        root = self.viewer.project_dir if self.viewer else None
        if not root or not os.path.isdir(root):
            return self._json(404, {"ok": False, "reason": "no project"})
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        kind = (qs.get("kind") or ["pcb"])[0]
        if kind not in MODEL_EDIT_OPS:
            return self._json(400, {"ok": False, "reason": "bad kind"})
        want = (qs.get("file") or [""])[0]
        try:
            file = _model_file(want, kind) if want \
                else model_edit_default(root, kind)
        except ValueError as exc:
            return self._json(400, {"ok": False, "reason": str(exc)[:120]})
        if not file:
            return self._json(404, {"ok": False, "reason": "no design file"})
        try:
            model = model_edit_model(kind, os.path.join(root, file))
        except ValueError as exc:
            return self._json(400, {"ok": False, "reason": str(exc)[:120]})
        data = {"ok": True, "kind": kind, "file": file, "items": model.items()}
        if kind == "pcb":
            data["footprints"] = model.footprints()
        return self._json(200, data)

    def handle_model_edit(self):
        """POST /model-edit -> one validated M2 model edit (M3 trust boundary)."""
        body = self._read_body(MODEL_EDIT_BODY_CAP)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        try:
            request = model_edit_request(payload)
        except ValueError as exc:
            return self._json(400, {"ok": False, "reason": str(exc)[:120]})
        root = self.viewer.project_dir if self.viewer else None
        if not root or not os.path.isdir(root):
            return self._json(404, {"ok": False, "reason": "no project"})
        try:
            result = model_edit_apply(root, request)
        except ValueError as exc:
            return self._json(400, {"ok": False, "reason": str(exc)[:120]})
        except Exception as exc:
            return self._json(500, {"ok": False, "reason": "edit failed: %s" % exc})
        return self._json(200, {"ok": True, "request": request, "result": result})

    def handle_parts(self):
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        import part_search
        try:
            want = part_search.clean_filters(**{
                name: (qs.get(name) or [None])[0] for name in part_search.FILTERS})
        except ValueError as exc:
            return self._json(400, {"ok": False, "reason": str(exc)})
        argv = build_parts_argv((qs.get("q") or [""])[0], filters=want)
        if not argv:
            return self._json(400, {"ok": False, "reason": "bad query"})
        q = "\x00".join(argv[2:])              # cache key: the query and its filters
        now = time.time()
        hit = PARTS_CACHE.get(q)
        if hit and now - hit[0] < PARTS_TTL:
            return self._json(200, {"ok": True, "results": hit[1], "cached": True})
        if not os.path.isfile(argv[1]):       # backend missing -> clean degrade
            return self._json(200, {"ok": False, "reason": "search unavailable"})
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=15,
                                  env=helper_env(self.viewer.project_dir if self.viewer else None))
            if proc.returncode != 0:
                raise ValueError("exit %d" % proc.returncode)
            results = json.loads(proc.stdout).get("results")
            if not isinstance(results, list):
                raise ValueError("bad payload")
        except Exception:
            return self._json(200, {"ok": False, "reason": "search unavailable"})
        if len(PARTS_CACHE) >= PARTS_CACHE_MAX:
            PARTS_CACHE.clear()
        PARTS_CACHE[q] = (now, results)
        return self._json(200, {"ok": True, "results": results})

    def _serve_named(self, name, attach):
        name = urllib.parse.unquote(name or "")
        parts = name.split("/")
        if not name or not all(parts) or any(
                p in (".", "..", ".netloom") or "\\" in p or p.startswith(".netloom-")
                for p in parts):
            return self._json(400, {"ok": False, "reason": "bad file name"})
        ext = os.path.splitext(name)[1].lower()
        if ext not in EXPORT_EXTS:
            return self._json(400, {"ok": False, "reason": "extension not allowed"})
        path = self.viewer.find_export(name) if self.viewer else None
        if not path:
            return self._json(404, {"ok": False, "reason": "not found"})
        try:
            with open(path, "rb") as fh:
                body = fh.read()
        except OSError:
            return self._json(404, {"ok": False, "reason": "not found"})
        self.send_response(200)
        self.send_header("Content-Type",
                         EXPORT_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        if attach:
            self.send_header("Content-Disposition",
                             'attachment; filename="%s"' % name)
        self.end_headers()
        self.wfile.write(body)

    def handle_parts_detail(self):
        """GET /parts-detail?lcsc=Cxxxxx -> enriched part (price ladder)."""
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        argv = build_parts_detail_argv((qs.get("lcsc") or [""])[0])
        if not argv:
            return self._json(400, {"ok": False, "reason": "bad lcsc id"})
        code = argv[3]
        now = time.time()
        hit = PARTS_CACHE.get("d:" + code)          # same cache pattern as /parts
        if hit and now - hit[0] < PARTS_TTL:
            return self._json(200, {"ok": True, "part": hit[1], "cached": True})
        if not os.path.isfile(argv[1]):       # backend missing -> clean degrade
            return self._json(200, {"ok": False, "reason": "search unavailable"})
        try:
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=15,
                                  env=helper_env(self.viewer.project_dir if self.viewer else None))
            if proc.returncode != 0:
                raise ValueError("exit %d" % proc.returncode)
            part = json.loads(proc.stdout)
            if not isinstance(part, dict):
                raise ValueError("bad payload")
        except Exception:
            return self._json(200, {"ok": False, "reason": "search unavailable"})
        if len(PARTS_CACHE) >= PARTS_CACHE_MAX:
            PARTS_CACHE.clear()
        PARTS_CACHE["d:" + code] = (now, part)
        return self._json(200, {"ok": True, "part": part})

    def handle_git_log(self):
        root = self.viewer.project_dir if self.viewer else None
        commits = []
        branches = []
        dirty = False
        if root and os.path.isdir(os.path.join(root, ".git")):
            try:
                out = subprocess.run(
                    ["git", "log", "--format=%h%x1f%ci%x1f%s", "-n", "40"],
                    cwd=root, capture_output=True, text=True, timeout=15).stdout
                for line in out.splitlines():
                    p = line.split("\x1f")
                    if len(p) == 3:
                        commits.append({"sha": p[0], "date": p[1], "subject": p[2]})
                out = subprocess.run(
                    ["git", "branch", "--format=%(refname:short)%(HEAD)"],
                    cwd=root, capture_output=True, text=True, timeout=15).stdout
                for line in out.splitlines():
                    line = line.rstrip()
                    cur = line.endswith("*")
                    name = (line[:-1] if cur else line).strip()
                    if name:
                        branches.append({"name": name, "current": cur})
                dirty = bool(subprocess.run(
                    ["git", "status", "--porcelain"], cwd=root,
                    capture_output=True, text=True, timeout=15).stdout.strip())
            except Exception:
                pass
        branch = next((b["name"] for b in branches if b["current"]), None)
        return self._json(200, {"ok": True, "commits": commits,
                                "branches": branches, "branch": branch,
                                "dirty": dirty})

    def handle_git_restore(self):
        body = self._read_body(4096)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        root = self.viewer.project_dir if self.viewer else None
        if not root or not os.path.isdir(os.path.join(root, ".git")):
            return self._json(400, {"ok": False, "reason": "no git repo"})
        op = str((row or {}).get("op") or "")
        if op in ("switch", "create"):         # v3.6: branch switch/create
            b = str((row or {}).get("branch") or "")
            if not re.fullmatch(r"[A-Za-z0-9._/-]{1,64}", b) or ".." in b or b.startswith("-"):
                return self._json(400, {"ok": False, "reason": "bad branch name"})
            cmd = ["git", "switch", b] if op == "switch" else ["git", "checkout", "-b", b]
            try:
                git_autocommit(root)          # never lose the current state
                subprocess.run(cmd, cwd=root, check=True, capture_output=True, timeout=120)
            except subprocess.CalledProcessError as exc:
                err = (exc.stderr or exc.stdout or str(exc)).strip()
                return self._json(500, {"ok": False, "reason": err[:120]})
            except Exception as exc:
                return self._json(500, {"ok": False, "reason": str(exc)[:120]})
            return self._json(200, {"ok": True, "branch": b})
        sha = str((row or {}).get("sha") or "")
        if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
            return self._json(400, {"ok": False, "reason": "bad sha"})
        try:
            git_autocommit(root)              # never lose the current state
            subprocess.run(["git", "restore", "--source=" + sha, "--", "."],
                           cwd=root, check=True, capture_output=True, timeout=120)
        except Exception as exc:
            return self._json(500, {"ok": False, "reason": str(exc)[:120]})
        return self._json(200, {"ok": True, "sha": sha})

    def handle_attach(self):
        body = self._read_body(12 * 1024 * 1024)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing or too big"})
        try:
            row = json.loads(body.decode("utf-8"))
            blob = base64.b64decode(str((row or {}).get("data") or ""), validate=True)
        except Exception:
            return self._json(400, {"ok": False, "reason": "bad payload"})
        name = os.path.basename(str(row.get("name") or "image.png"))
        ext = os.path.splitext(name)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            name = name.rsplit(".", 1)[0] + ".png"
        if not blob or len(blob) > 10 * 1024 * 1024:
            return self._json(400, {"ok": False, "reason": "empty or oversized image"})
        root = self.viewer.project_dir if self.viewer else None
        if not root:
            return self._json(400, {"ok": False, "reason": "no project"})
        d = state_path(root, "attachments")
        os.makedirs(d, exist_ok=True)
        fname = datetime.now().strftime("%H%M%S-") + re.sub(r"[^A-Za-z0-9._-]", "_", name)
        with open(os.path.join(d, fname), "wb") as fh:
            fh.write(blob)
        return self._json(200, {"ok": True, "path": ".netloom/attachments/" + fname, "file": fname})

    def _read_body(self, cap):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n <= 0 or n > cap:
            return None
        return self.rfile.read(n)

    def do_POST(self):
        if self._refused(write=True):
            return None
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/v1/"):     # v6 commands, checks, presence, parts, sim
            return view_api_v1.handle_post(self, self.viewer.project_dir if self.viewer else None)
        import view_projects
        refusal = view_projects.preview_refusal(self.viewer, path)     # deny by default in a preview
        if refusal:
            return self._json(409, refusal)
        if path == "/run":
            return self.handle_run()
        if path == "/pcb-edit":
            return self.handle_pcb_edit()
        if path == "/model-edit":
            return self.handle_model_edit()
        if path == "/part":
            return self.handle_part()
        if path == "/send":
            return self.handle_send()
        if path == "/agent-ghost":
            return self.handle_agent_ghost()
        if path == "/answer":
            return self.handle_answer()
        if path == "/git":
            return self.handle_git_restore()
        if path == "/attach":
            return self.handle_attach()
        if path == "/sim/graphs":
            return self.handle_sim_graphs_post()
        if path == "/diagrams":
            return self.handle_diagrams_post()
        if path == "/project/new":
            return self.handle_project_new()
        return self._json(404, {"ok": False, "reason": "unknown endpoint"})

    def handle_send(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n > SEND_CAP:                        # reject before reading/writing
            return self._json(413, {"ok": False, "reason": "body over 8 KB"})
        body = self._read_body(SEND_CAP)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        text = str(row.get("text") or "").strip() if isinstance(row, dict) else ""
        if not text:
            return self._json(400, {"ok": False, "reason": "empty text"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        msg_id = str(row.get("id") or "")
        if not re.fullmatch(r"[0-9a-f]{8}", msg_id):
            msg_id = secrets.token_hex(4)
        channel = str(row.get("channel") or CHAT_MAIN)
        if not valid_channel_id(channel):
            return self._json(400, {"ok": False, "reason": "bad channel"})
        scope = clean_scope(row.get("scope") or [])
        if isinstance(row, dict) and row.get("agent"):
            # v5 in-process agent mode (M4): NO kanban dispatch (the old page
            # keeps chat_send's NAS path). Narrate to the transcript as
            # role 'agent' and run the tool loop in the background.
            items = row.get("items") or []
            if not isinstance(items, list):
                items = []
            items = [str(i) for i in items if MODEL_EDIT_ITEM_ID_RE.fullmatch(str(i))]
            import agent_core
            try:
                apply_mode = agent_core.apply_mode_of(row)
            except ValueError as exc:
                return self._json(400, {"ok": False, "reason": str(exc)})
            mentions = clean_mentions(row.get("mentions"))
            chat_append(self.viewer.project_dir, text, msg_id,
                        channel=channel, role="user", scope=scope, items=items,
                        mentions=mentions)
            start_agent_turn(self.viewer.project_dir, text, msg_id,
                             channel, items, apply_mode, mentions=mentions)
            return self._json(200, {"ok": True, "id": msg_id,
                                    "channel": channel, "scope": scope,
                                    "agent": True})
        saved = chat_send(self.viewer.project_dir, text, msg_id,
                          channel=channel, scope=scope)
        return self._json(200, {"ok": True, "id": saved["id"],
                                "channel": channel, "scope": scope})

    def handle_agent_ghosts(self):
        """GET /agent-ghosts -> pending agent ghosts (v5 Apply/Dismiss cards)."""
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(404, {"ok": False, "reason": "no project"})
        return self._json(200, {"ok": True,
                                "ghosts": read_ghosts(self.viewer.project_dir)})

    def handle_agent_ghost(self):
        """POST /agent-ghost {id, action} -> apply (model_edit_apply) or drop."""
        body = self._read_body(4096)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not isinstance(row, dict):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(404, {"ok": False, "reason": "no project"})
        report, err = ghost_resolve(self.viewer.project_dir,
                                    str(row.get("id") or ""),
                                    str(row.get("action") or ""))
        if err:
            return self._json(400, {"ok": False, "reason": err})
        out = {"ok": True}
        out.update(report)
        return self._json(200, out)
    def handle_project_new(self):
        body = self._read_body(4096)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        name = str(row.get("name") or "") if isinstance(row, dict) else ""
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name) or ".." in name:
            return self._json(400, {"ok": False, "reason": "bad name"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        target = os.path.join(os.path.dirname(self.viewer.project_dir), name)
        reason = check_project_root(target) if ":" in target else None
        if reason:
            return self._json(400, {"ok": False, "reason": "cannot open %s: %s" % (target, reason)})
        if os.path.exists(target):
            return self._json(400, {"ok": False, "reason": "already exists"})
        try:
            os.makedirs(target)
            with open(os.path.join(target, "DESIGN-STATE.md"), "w", encoding="utf-8") as fh:
                fh.write("# DESIGN-STATE\n\nSTAGE: 0 Setup\n\n"
                         "New project '%s' created %s.\n" % (name, fmt_clock_ts()))
        except OSError as exc:
            return self._json(500, {"ok": False, "reason": str(exc)[:120]})
        try:
            import project_new
            made = project_new.create(target, name=name)   # empty sch + board
        except (OSError, ValueError) as exc:
            return self._json(500, {"ok": False, "reason": str(exc)[:120]})
        git_autocommit(target)                      # a repository only after the user said yes
        chat_send(self.viewer.project_dir,
                  "New KiCad project %s created at %s "
                  "(DESIGN-STATE.md stage 0, empty %s). Work in that directory "
                  "from now on." % (name, target, ", ".join(made) or "design files"),
                  secrets.token_hex(4))
        # the new project's own transcript starts with what exists
        chat_append(target, "Project %s created with %s. Ask the agent to "
                    "build the schematic." % (name, ", ".join(made) or "no files"),
                    secrets.token_hex(4), role="agent")
        self.viewer.project_dir = target
        self.viewer._done.clear()
        return self._json(200, {"ok": True, "path": target, "name": name})

    def handle_answer(self):
        body = self._read_body(4096)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not isinstance(row, dict):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        res = gate_answer(self.viewer.project_dir, str(row.get("id") or ""),
                          str(row.get("choice") or ""),
                          str(row.get("comment") or ""))
        if res is None:
            return self._json(400, {"ok": False, "reason": "invalid choice"})
        if not res:
            return self._json(200, {"ok": False, "reason": "stale"})  # §7: ignored
        gate = read_json(os.path.join(state_path(self.viewer.project_dir, "workflow"),
                                      "gate.json"))
        if (isinstance(gate, dict) and gate.get("kind") == "place-overflow"
                and str(row.get("choice")) == "enlarge board"):
            argv = build_enlarge_argv(self.viewer.project_dir, gate)
            if not argv:
                self.viewer.log("enlarge skipped: bad board ref in gate")
            else:
                with self.viewer._run_lock:
                    if "enlarge" not in self.viewer.active_runs:
                        self.viewer.active_runs.add("enlarge")
                        self.viewer.log("enlarge requested via gate answer: %s"
                                        % gate.get("pcb"))
                        threading.Thread(
                            target=run_tool_background,
                            args=(self.viewer, "enlarge", argv),
                            name="netloom-run-enlarge", daemon=True).start()
        return self._json(200, {"ok": True})

    def handle_run(self):
        body = self._read_body(4096)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        tool = str(row.get("tool") or "") if isinstance(row, dict) else ""
        if tool not in RUN_TOOLS:
            return self._json(400, {"ok": False, "reason": "unknown tool"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        board = str(row.get("board") or "") if isinstance(row, dict) else ""
        if board and not validate_board(find_boards(self.viewer.project_dir), board):
            return self._json(400, {"ok": False, "reason": "unknown board"})
        deck = str(row.get("deck") or "") if isinstance(row, dict) else ""
        if deck and not validate_deck(self.viewer.project_dir, deck):
            return self._json(400, {"ok": False, "reason": "unknown deck"})
        if tool == "fab" and not row.get("force"):
            errors = drc_error_count(self.viewer.project_dir)  # trust boundary:
            if errors:                            # force:true is the explicit opt-out
                return self._json(409, {"ok": False, "reason": "drc errors present",
                                        "errors": errors})
        argv = build_run_argv(tool, self.viewer.project_dir,
                              board=board or self.viewer.active_board,
                              deck=deck)
        if not argv:
            return self._json(400, {"ok": False,
                                    "reason": "no design file for %s" % tool})
        with self.viewer._run_lock:
            if tool in self.viewer.active_runs:
                return self._json(409, {"ok": False, "reason": "already running"})
            self.viewer.active_runs.add(tool)
        self.viewer.log("run requested via UI: %s" % tool)
        threading.Thread(target=run_tool_background,
                         args=(self.viewer, tool, argv),
                         name="netloom-run-" + tool, daemon=True).start()
        warning = None
        if tool == "fab" and "fab" in freshness.stale_names(
                self.viewer.project_dir, self.viewer._freshness_extra()):
            warning = "board changed since last export"
        return self._json(200, {"ok": True, "tool": tool, "warning": warning})

    def handle_part(self):
        """POST /part {"lcsc_id"} -> part_fetch.py import (one at a time)."""
        body = self._read_body(4096)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        lcsc = str(row.get("lcsc_id") or "") if isinstance(row, dict) else ""
        argv = build_part_argv(lcsc, self.viewer.project_dir)
        if not argv:
            return self._json(400, {"ok": False, "reason": "bad lcsc id"})
        with self.viewer._run_lock:
            if "import" in self.viewer.active_runs:
                return self._json(409, {"ok": False, "reason": "already running"})
            self.viewer.active_runs.add("import")
        self.viewer.log("part import requested via UI: %s" % argv[3])
        threading.Thread(target=run_tool_background,
                         args=(self.viewer, "import", argv),
                         name="netloom-run-import", daemon=True).start()
        return self._json(200, {"ok": True, "lcsc_id": argv[3]})

    def handle_pcb_edit(self):
        """POST /pcb-edit {"op","board",...} -> one pcb_edit.py edit (sync).

        The PCB pane edit mode's only write path (G4b-2): a whitelisted
        pcb_edit.py call whose JSON report is passed through, so the page can
        show the refusal (e.g. code "collision" on exit 5) instead of
        committing when the obstacle guard rejects a move."""
        body = self._read_body(PCBEDIT_BODY_CAP)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing or too big"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not isinstance(row, dict):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        op = row.get("op")
        board = str(row.get("board") or "") or str(self.viewer.active_board or "")
        if board and not validate_board(find_boards(self.viewer.project_dir), board):
            return self._json(400, {"ok": False, "reason": "unknown board"})
        argv = build_pcb_edit_argv(op, row, self.viewer.project_dir,
                                   board or default_board(self.viewer.project_dir))
        if not argv:
            return self._json(400, {"ok": False, "reason": "bad edit request"})
        self.viewer.log("pcb-edit requested via UI: %s" % op)
        rc, out, err = run_pcb_edit(argv, self.viewer.project_dir)
        data, code, message = pcb_edit_report(out, err)
        if rc != 0 and not message:
            message = "pcb_edit failed (rc %s)" % rc
        return self._json(200, {"ok": rc == 0, "op": str(op), "rc": rc,
                                "code": code, "message": message, "data": data})

    def handle_sim_graphs(self):
        """GET /sim/graphs -> {"graphs": {name: state}} (G3a)."""
        root = self.viewer.project_dir if self.viewer else None
        if not root or not os.path.isdir(root):
            return self._json(404, {"ok": False, "reason": "no project"})
        return self._json(200, {"ok": True, "graphs": sim_graphs_load(root)["graphs"]})

    def handle_sim_graphs_post(self):
        """POST /sim/graphs {"name","graph"} -> save; {"op":"delete","name"} -> drop."""
        body = self._read_body(64 * 1024)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing or too big"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not isinstance(row, dict):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        root = self.viewer.project_dir
        name = str(row.get("name") or "")
        if str(row.get("op") or "") == "delete":
            if not sim_graph_delete(root, name):
                return self._json(404, {"ok": False, "reason": "unknown graph"})
            return self._json(200, {"ok": True, "name": name.strip(),
                                    "graphs": sim_graphs_load(root)["graphs"]})
        entry = sim_graph_save(root, name, row.get("graph"))
        if entry is None:
            return self._json(400, {"ok": False, "reason": "bad graph"})
        return self._json(200, {"ok": True, "name": name.strip(), "graph": entry,
                                "graphs": sim_graphs_load(root)["graphs"]})



    def handle_diagrams(self):
        """GET /diagrams -> {id: src}; GET /diagrams?id=.. -> one source (G3b)."""
        root = self.viewer.project_dir if self.viewer else None
        if not root or not os.path.isdir(root):
            return self._json(404, {"ok": False, "reason": "no project"})
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        did = (qs.get("id") or [""])[0]
        sources = diagram_load_all(root)
        if did:
            if not DIAGRAM_ID_RE.fullmatch(did) or did not in sources:
                return self._json(404, {"ok": False, "reason": "unknown diagram"})
            return self._json(200, {"ok": True, "id": did, "src": sources[did]})
        return self._json(200, {"ok": True, "diagrams": sources})

    def handle_diagrams_post(self):
        """POST /diagrams {"id","src"} -> save one .mmd (G3b)."""
        body = self._read_body(DIAGRAM_SRC_MAX + 4096)
        if body is None:
            return self._json(400, {"ok": False, "reason": "body missing or too big"})
        try:
            row = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not isinstance(row, dict):
            return self._json(400, {"ok": False, "reason": "bad json"})
        if not self.viewer or not os.path.isdir(self.viewer.project_dir):
            return self._json(400, {"ok": False, "reason": "no project"})
        did = str(row.get("id") or "")
        if not diagram_save(self.viewer.project_dir, did, row.get("src")):
            return self._json(400, {"ok": False, "reason": "bad diagram"})
        return self._json(200, {"ok": True, "id": did})


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Live KiCad design view for one project directory "
                    "(localhost only; renders on file changes).")
    ap.add_argument("project_dir", help="project directory to watch")
    ap.add_argument("port", nargs="?", type=int, default=8765,
                    help="first port to try (default 8765, auto-increments)")
    ap.add_argument("--fixed-port", action="store_true",
                    help="serve on exactly PORT or exit 1 if it is busy "
                         "(never try another port; for a LaunchAgent)")
    args = ap.parse_args(argv)

    if not 1 <= args.port <= 65535:
        ap.error("port must be 1..65535")
    project_dir = os.path.abspath(os.path.expanduser(args.project_dir))
    if not os.path.isdir(project_dir):
        ap.error("project dir not found: %s" % args.project_dir)
    reason = check_project_root(project_dir)
    if reason:
        ap.error("project dir %s cannot be used: %s" % (project_dir, reason))
    netloom_legacy.adopt_project(project_dir)    # .eda-* files from before the rename

    if not os.path.isfile(RENDER_SCRIPT):
        print("netloom: missing %s (exit 4)" % RENDER_SCRIPT, file=sys.stderr)
        return 4
    try:
        with open(PAGE_PATH, "r", encoding="utf-8") as fh:
            page = fh.read()
    except OSError:
        print("netloom: missing %s (exit 4)" % PAGE_PATH, file=sys.stderr)
        return 4
    home_view = os.path.join(os.path.expanduser("~"), ".netloom")
    try:
        os.makedirs(home_view, exist_ok=True)
    except OSError as exc:
        print("netloom: cannot create %s: %s (exit 1)" % (home_view, exc),
              file=sys.stderr)
        return 1
    port = args.port
    server = None
    view_dir = ""
    while port < 65536:                    # first free port at or above args.port
        view_dir = os.path.join(home_view, str(port))
        try:
            os.makedirs(os.path.join(view_dir, "pcb"), exist_ok=True)
            os.makedirs(os.path.join(view_dir, "sch"), exist_ok=True)
            viewer = Viewer(project_dir, port, view_dir,
                            os.path.join(view_dir, "viewer.log"))
            server = http.server.ThreadingHTTPServer(
                ("127.0.0.1", port),
                partial(Handler, directory=view_dir, viewer=viewer))
        except OSError:
            server = None
            if args.fixed_port:
                break
            port += 1
            continue
        break
    if server is None:
        if args.fixed_port:
            print("netloom: port %d is busy (--fixed-port) (exit 1)" % args.port,
                  file=sys.stderr)
        else:
            print("netloom: no free port at or above %d (exit 1)" % args.port,
                  file=sys.stderr)
        return 1

    with open(os.path.join(view_dir, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(page)
    for lane_js in sorted(glob.glob(os.path.join(HERE, "view_lanes", "lane-*.js"))):
        shutil.copyfile(lane_js, os.path.join(view_dir, os.path.basename(lane_js)))
    kc_js = os.path.join(HERE, "kicanvas.js")
    if os.path.exists(kc_js):
        shutil.copyfile(kc_js, os.path.join(view_dir, "kicanvas.js"))
    mm_js = os.path.join(HERE, "mermaid.min.js")
    if os.path.exists(mm_js):
        shutil.copyfile(mm_js, os.path.join(view_dir, "mermaid.min.js"))
    v5_files = v5_static_files()
    if v5_files:
        os.makedirs(os.path.join(view_dir, "v5"), exist_ok=True)
        for name, path in v5_files:
            shutil.copyfile(path, os.path.join(view_dir, "v5", name))
    with open(os.path.join(home_view, "last-port"), "w", encoding="utf-8") as fh:
        fh.write("%d\n" % port)

    open(viewer.log_path, "w", encoding="utf-8").close()   # fresh log per run
    viewer.log("watching %s  ->  http://localhost:%d" % (project_dir, port))
    viewer.log("view dir %s" % view_dir)
    view_api_v1.log_build_state(viewer.log)

    status_thread = threading.Thread(target=viewer.run_status_loop,
                                     name="netloom-status", daemon=True)
    render_thread = threading.Thread(target=viewer.run_render_loop,
                                     name="netloom-render", daemon=True)

    def handle_signal(signum, frame):
        viewer.stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    try:
        viewer.write_status()
        status_thread.start()
        render_thread.start()
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        viewer.stop.set()
        try:
            server.shutdown()
        except Exception:
            pass
        server.server_close()
        render_thread.join(timeout=10)
        status_thread.join(timeout=5)
        if render_thread.is_alive():                       # last-resort cleanup
            viewer.shutdown()
            render_thread.join(timeout=5)
        viewer.log("stopped (port %d)" % port)
    return 0


if __name__ == "__main__":
    sys.exit(main())

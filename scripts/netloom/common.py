#!/usr/bin/env python3
"""Shared helpers for the netloom CLI wrappers.

Conventions (eda-tools-shortlist.md section 3.0, binds these scripts):

* argv-only subprocess calls, stdin=DEVNULL, per-call timeout (default 120 s,
  renders 300 s, sims per tool); missing binary -> 'tool_missing', exit 4,
  never a traceback.
* Inputs are realpath()-resolved and must live under a root in $NETLOOM_ROOTS
  (colon-separated, default "$HOME/Projects:$HOME/Documents:$TMPDIR").
* Tool-generated files land in $NETLOOM_SCRATCH/<tool>-<uuid>/
  (default "$TMPDIR/netloom-tools") and are deleted after the call unless
  NETLOOM_KEEP=1. Explicit -o destinations are the caller's and are kept.
* --json prints one JSON object on stdout; errors go to stderr as
  {"error": {"code", "message", "stderr_tail"}} when --json is on, plain
  text otherwise. Error codes: file_not_found | tool_missing | timeout |
  parse_error | tool_error.

Exit codes:
  0 ok | 1 tool error | 2 usage/validation | 3 timeout | 4 missing dependency
  | 5 design-rule violations present (ERC/DRC family)
"""

import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import shutil
import subprocess
import sys
import tempfile
import uuid

EXIT_OK = 0
EXIT_TOOL_ERROR = 1
EXIT_USAGE = 2
EXIT_TIMEOUT = 3
EXIT_MISSING = 4
EXIT_VIOLATIONS = 5

_ERROR_EXIT = {
    "usage": EXIT_USAGE,
    "file_not_found": EXIT_USAGE,
    "tool_error": EXIT_TOOL_ERROR,
    "parse_error": EXIT_TOOL_ERROR,
    "timeout": EXIT_TIMEOUT,
    "tool_missing": EXIT_MISSING,
}

DEFAULT_KICAD_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
DEFAULT_KICAD_PYTHON = (
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/"
    "Python.framework/Versions/Current/bin/python3"
)
DEFAULT_NETLOOM_PYTHON = "~/.venvs/eda/bin/python"
DEFAULT_KICAD10_SYMBOL_DIR = (
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols"
)

_JSON = False


def set_json(flag):
    global _JSON
    _JSON = bool(flag)


def error(code, message, stderr_tail=None, exit_code=None):
    """Print an error and exit with the section 3.0 exit code for `code`."""
    rc = _ERROR_EXIT.get(code, EXIT_TOOL_ERROR) if exit_code is None else exit_code
    if _JSON:
        err = {"code": code, "message": message}
        if stderr_tail:
            err["stderr_tail"] = stderr_tail
        print(json.dumps({"error": err}, indent=2), file=sys.stderr)
    else:
        print("error: %s" % message, file=sys.stderr)
    sys.exit(rc)


def tail(text, limit=4000):
    text = (text or "").strip()
    return text if len(text) <= limit else text[-limit:]


def run(cmd, timeout=120, cwd=None, env=None):
    """argv-only subprocess with stdin closed; failures map to exit 3/4/1."""
    try:
        return subprocess.run(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        error("tool_missing", "binary not found: %s" % cmd[0])
    except subprocess.TimeoutExpired as exc:
        err = exc.stderr or b""
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        error("timeout", "timed out after %ss: %s" % (timeout, " ".join(cmd)),
              stderr_tail=tail(err) or None)
    except OSError as exc:
        error("tool_error", "failed to run %s: %s" % (cmd[0], exc))


def ok_or_error(proc, what, allowed=(0,)):
    if proc.returncode not in allowed:
        error("tool_error", "%s failed (rc=%d)" % (what, proc.returncode),
              stderr_tail=tail((proc.stdout or "") + "\n" + (proc.stderr or "")))
    return proc


def _proc_output(proc):
    return tail((proc.stdout or "") + "\n" + (proc.stderr or ""))


def find_tool(name, explicit=None, env=None, fallbacks=(), hint=None):
    cand = explicit or (env and os.environ.get(env)) or shutil.which(name)
    if not cand:
        for path in fallbacks:
            path = os.path.expanduser(path)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                cand = path
                break
    if not cand:
        error("tool_missing", "%s not found%s"
                             % (name, (". " + hint) if hint else ""))
    return cand


def kicad_cli(explicit=None):
    return find_tool("kicad-cli", explicit, env="NETLOOM_KICAD_CLI",
                     fallbacks=(DEFAULT_KICAD_CLI,),
                     hint="install KiCad (brew install --cask kicad) "
                          "or set NETLOOM_KICAD_CLI")


def ngspice(explicit=None):
    return find_tool("ngspice", explicit, env="NETLOOM_NGSPICE",
                     hint="brew install ngspice (or set NETLOOM_NGSPICE)")


def labwired(explicit=None):
    """Locate labwired (explicit, $NETLOOM_LABWIRED, PATH) without exiting.

    Returns {"available": True, "path": ...} or
    {"available": False, "hint": "<one-line install hint>"}."""
    cand = explicit or os.environ.get("NETLOOM_LABWIRED") or shutil.which("labwired")
    if cand:
        return {"available": True, "path": cand}
    return {"available": False,
            "hint": "labwired not found: download a release binary from "
                    "https://github.com/w1ne/labwired-core/releases and put it on the PATH, "
                    "or set NETLOOM_LABWIRED to its path"}


def platformio(explicit=None):
    """Locate PlatformIO's `pio` (explicit, $NETLOOM_PIO, PATH) without exiting.

    Returns {"available": True, "path": ...} or
    {"available": False, "hint": "<one-line install hint>"}."""
    cand = explicit or os.environ.get("NETLOOM_PIO") or shutil.which("pio")
    if cand:
        return {"available": True, "path": cand}
    return {"available": False,
            "hint": "PlatformIO (pio) not found: pip install platformio, "
                    "or set NETLOOM_PIO to its path"}


def kicad_python(explicit=None):
    return find_tool("kicad-python3", explicit, env="NETLOOM_KICAD_PYTHON",
                     fallbacks=(DEFAULT_KICAD_PYTHON,),
                     hint="set NETLOOM_KICAD_PYTHON to KiCad's bundled python3")


def netloom_python():
    return find_tool("NETLOOM_PYTHON", None, env="NETLOOM_PYTHON",
                     fallbacks=(DEFAULT_NETLOOM_PYTHON,),
                     hint="create it: python3 -m venv ~/.venvs/eda && "
                          "~/.venvs/eda/bin/pip install skidl kiutils")


def netloom_roots():
    raw = os.environ.get("NETLOOM_ROOTS")
    parts = ([p for p in raw.split(":") if p] if raw else
             ["~/Projects", "~/Documents", tempfile.gettempdir()])
    return [os.path.realpath(os.path.expanduser(p)) for p in parts]


def check_project_root(project_dir):
    """Reason the directory cannot be an extra NETLOOM_ROOTS entry, else None."""
    if ":" in project_dir:
        return "contains ':', the NETLOOM_ROOTS separator"
    if not os.path.isdir(project_dir):
        return "not an existing directory"
    return None


def helper_env(project_dir):
    """Environment for a helper process: this process's environment with
    NETLOOM_ROOTS = configured roots + the open project. os.environ is untouched."""
    env = dict(os.environ)
    roots = netloom_roots()
    if project_dir and check_project_root(project_dir) is None:
        real = os.path.realpath(project_dir)
        if real not in roots:
            roots.append(real)
    env["NETLOOM_ROOTS"] = ":".join(roots)
    return env


def resolve_input(path, suffixes=()):
    """realpath + NETLOOM_ROOTS validation (section 3.0); exits 2 when invalid."""
    real = os.path.realpath(os.path.expanduser(path))
    if not os.path.isfile(real):
        error("file_not_found", "file not found: %s" % path)
    if suffixes:
        if isinstance(suffixes, str):
            suffixes = (suffixes,)
        if not real.endswith(tuple(suffixes)):
            error("usage", "expected %s: %s" % (" or ".join(suffixes), path))
    roots = netloom_roots()
    if not any(real == r or real.startswith(r + os.sep) for r in roots):
        error("usage",
              "input is outside NETLOOM_ROOTS (%s): %s - set NETLOOM_ROOTS to add a root"
              % (":".join(roots), path))
    return real


def scratch(tool):
    base = os.environ.get("NETLOOM_SCRATCH") or os.path.join(tempfile.gettempdir(), "netloom-tools")
    path = os.path.join(os.path.expanduser(base), "%s-%s" % (tool, uuid.uuid4().hex[:12]))
    os.makedirs(path, exist_ok=True)
    return path


def cleanup(path):
    """Delete tool-generated scratch unless NETLOOM_KEEP=1 (section 3.0)."""
    if os.environ.get("NETLOOM_KEEP") == "1":
        return
    shutil.rmtree(path, ignore_errors=True)
    parent = os.path.dirname(path)
    if os.path.basename(parent) == "netloom-tools":
        try:
            os.rmdir(parent)   # only succeeds once the last scratch run is gone
        except OSError:
            pass


def emit(payload, as_json, text=None):
    if as_json:
        print(json.dumps(payload, indent=2))
    elif text is not None:
        print(text)


def run_in(interp, code, args=(), cwd=None, env=None, timeout=120):
    """Run a python snippet under `interp` (KiCad bundled python / NETLOOM_PYTHON)."""
    # The interpreter puts the script's folder first on sys.path and scans it, so
    # the snippet lives alone in a folder of its own: the shared temp folder can
    # hold hundreds of thousands of entries and made KiCad's python stall.
    folder = tempfile.mkdtemp(prefix="netloom-snippet-")
    path = os.path.join(folder, "snippet.py")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(code)
        return subprocess.run([interp, path] + [str(a) for a in args], cwd=cwd,
                              env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        error("timeout", "python snippet timed out after %ss" % timeout)
    except OSError as exc:
        error("tool_error", "failed to run %s: %s" % (interp, exc))
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def netloom_paths(project_dir):
    """All Netloom state locations of a project, every one below
    `<project>/.netloom/` (chat, chat_thread, chats, ghosts, workflow, lock,
    inbox, attachments, diagrams, activity, pcb_bak, sch_bak, pro_bak).
    A cached BoardRepo board is a read-only preview: its state (chat, ...) lives in
    a folder next to the cache, never inside the cached board."""
    root = os.path.abspath(project_dir)
    try:
        import boardrepo
        import view_projects
        cache = os.path.realpath(boardrepo.root_path(view_projects.CACHE_ROOT))
        real = os.path.realpath(root)
        if real != cache and real.startswith(cache + os.sep):
            root = os.path.join(cache + "-preview-state", os.path.relpath(real, cache))
    except ImportError:
        pass
    return netloom_legacy.state_paths(root)


def backup_path(project_dir, file_path):
    """Pre-edit backup of a design file, below `<project>/.netloom/`. The
    project's own .kicad_pcb/.kicad_sch/.kicad_pro land on the netloom_paths()
    pcb_bak/sch_bak/pro_bak names; other files (sub-sheets) get their
    project-relative path, "/" written as "__"."""
    base = os.path.dirname(netloom_paths(project_dir)["pcb_bak"])
    rel = os.path.relpath(os.path.realpath(file_path),
                          os.path.realpath(project_dir)).replace(os.sep, "__")
    return os.path.join(base, rel + ".bak")


def backup_hint(project_dir, file_path):
    """Project-relative, forward-slash path of backup_path() for messages."""
    return os.path.relpath(backup_path(project_dir, file_path),
                           os.path.abspath(project_dir)).replace(os.sep, "/")


def project_label(path):
    """Display name of a project folder: the stem of its single .kicad_pro
    (the name chosen at creation), else the folder name."""
    path = os.path.abspath(path)
    try:
        pros = [n for n in os.listdir(path) if n.endswith(".kicad_pro")]
    except OSError:
        pros = []
    if len(pros) == 1:
        return pros[0][:-len(".kicad_pro")]
    return os.path.basename(path)

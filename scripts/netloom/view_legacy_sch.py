"""Legacy KiCad 5 schematics (.sch): detect them in a project, render one to SVG
with kicad-cli in a temp folder, and start KiCad's Schematic Editor on it.

The viewer cannot edit a legacy .sch; it shows a rendering and lets the user
convert it in KiCad. Nothing here writes into the project folder.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile

import common

HEADER = "EESchema Schematic File Version"
SVG_TIMEOUT = 120
COMPANION_EXT = (".sch", ".lib", ".pro", ".kicad_pro")   # what a legacy sheet set needs beside it
_EESCHEMA_APP = "Contents/Applications/eeschema.app"


class LegacyError(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


def _platform():
    """`sys.platform`; a seam so tests can pose as another OS."""
    return sys.platform


def is_legacy_sch(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(len(HEADER)) == HEADER
    except OSError:
        return False


def _sub_sheets(path):
    """Basenames of the sheets a legacy schematic includes ('F1 "x.sch" 60' lines)."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return set()
    out = set()
    for block in re.findall(r"\$Sheet(.*?)\$EndSheet", text, re.S):
        m = re.search(r'^F1 "([^"]+)"', block, re.M)
        if m:
            out.add(os.path.basename(m.group(1).replace("\\", "/")))
    return out


def find_legacy(root, skip_dirs=(), limit=2000):
    """Project-relative path of the legacy root sheet, or None. The caller has
    checked that the project has no .kicad_sch."""
    sheets = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs and not d.startswith("."))
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            if (name.endswith(".sch") and not name.startswith(("~", "_autosave"))
                    and not os.path.islink(full) and is_legacy_sch(full)):
                sheets.append(os.path.relpath(full, root).replace(os.sep, "/"))
        if len(sheets) >= limit:
            break
    if not sheets:
        return None
    included = set()
    for rel in sheets:
        included |= _sub_sheets(os.path.join(root, rel))
    stem = os.path.basename(os.path.realpath(root))
    for name in sorted(os.listdir(root)):
        if name.endswith((".pro", ".kicad_pro")):
            stem = name.rsplit(".", 1)[0]
            break

    def rank(rel):
        base = os.path.basename(rel)
        return (rel.count("/"), base[:-4] != stem, base in included, rel)

    return min(sheets, key=rank)


def resolve(root, rel):
    """Absolute real path of the legacy schematic `rel` inside the project."""
    import view_files
    if not isinstance(rel, str) or not rel.endswith(".sch"):
        raise LegacyError(400, "not a .sch file")
    try:
        real = view_files.resolve(root, rel)
    except view_files.FilesError as exc:
        raise LegacyError(exc.status, str(exc))
    if not is_legacy_sch(real):
        raise LegacyError(400, "not a legacy KiCad 5 schematic")
    return real


def render_svg(root, rel, find_cli):
    """SVG bytes of the root sheet of legacy schematic `rel`. kicad-cli runs on
    a temp copy of the sheet and its neighbours, so the project is untouched."""
    real = resolve(root, rel)
    cli = find_cli("kicad_cli")
    if not cli:
        raise LegacyError(503, "kicad-cli not found: cannot render the legacy schematic")
    src = os.path.dirname(real)
    work = tempfile.mkdtemp(prefix="netloom-legacy-sch-")
    try:
        copy = os.path.join(work, "src")
        os.makedirs(copy)
        for name in os.listdir(src):
            full = os.path.join(src, name)
            if name.endswith(COMPANION_EXT) and os.path.isfile(full):
                shutil.copy2(full, os.path.join(copy, name))
        out = os.path.join(work, "out")
        os.makedirs(out)
        try:
            proc = subprocess.run([cli, "sch", "export", "svg", "--output", out,
                                   os.path.join(copy, os.path.basename(real))],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=SVG_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise LegacyError(504, "kicad-cli timed out rendering the schematic")
        stem = os.path.splitext(os.path.basename(real))[0]
        svgs = sorted(f for f in os.listdir(out) if f.endswith(".svg"))
        if proc.returncode != 0 or not svgs:
            tail = (proc.stderr or proc.stdout or "").strip()[-200:]
            raise LegacyError(502, "kicad-cli failed (exit %d): %s" % (proc.returncode, tail))
        pick = stem + ".svg" if stem + ".svg" in svgs else svgs[0]
        with open(os.path.join(out, pick), "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(work, ignore_errors=True)


def launch(argv):
    """Start the editor (tests replace this)."""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def _inside(real_root, real):
    return real == real_root or real.startswith(real_root + os.sep)


def editor_argv(real, find_cli):
    """Command that opens `real` in KiCad's Schematic Editor, or None."""
    cli = find_cli("kicad_cli")
    if _platform() == "darwin":
        app = None
        if cli:
            app = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(cli))),
                               "Applications", "eeschema.app")
        if not app or not os.path.isdir(app):
            app = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(common.DEFAULT_KICAD_CLI))),
                               _EESCHEMA_APP)
        if not os.path.isdir(app):
            return None
        return ["open", "-a", app, real]
    exe = shutil.which("eeschema")
    if not exe and cli:
        cand = os.path.join(os.path.dirname(cli), "eeschema")
        exe = cand if os.path.isfile(cand) else None
    return [exe, real] if exe else None


def open_in_editor(root, body, find_cli):
    """Start KiCad's Schematic Editor on a legacy .sch of the open project."""
    real = resolve(root, (body or {}).get("path"))
    if not _inside(os.path.realpath(root), real):
        raise LegacyError(400, "file is outside the project")
    if os.environ.get("NETLOOM_ROOTS") and not any(
            _inside(r, real) for r in common.netloom_roots()):
        raise LegacyError(403, "file is outside NETLOOM_ROOTS")
    argv = editor_argv(real, find_cli)
    if not argv:
        return {"ok": False, "reason": "KiCad's Schematic Editor not found: open %s in KiCad yourself"
                % os.path.basename(real)}
    try:
        launch(argv)
    except OSError as exc:
        return {"ok": False, "reason": "could not start KiCad: %s" % exc}
    return {"ok": True}

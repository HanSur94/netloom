"""Import a design from another EDA tool (EAGLE, Altium, EasyEDA, KiCad 5) over the API.

Two ways in:
  {path}    a file that is already on disk under NETLOOM_ROOTS
  {files}   uploaded files ([{name, data(base64)}], a board and its schematic);
            they are stored in a new `<name>-import/` folder next to the open
            project, and the KiCad copy is written into that folder beside them

foreign_import.import_design then writes `<name>-kicad/` next to the source
(never in place) and returns the report with KiCad's warnings. The client
opens the new folder as a project.
"""

import base64
import binascii
import os
import re
import shutil

import common
import foreign_import

UPLOAD_MAX = 24 * 1024 * 1024          # all uploaded files together
UPLOAD_BODY_CAP = 34 * 1024 * 1024
FILES_MAX = 12                         # a KiCad 5 project: .pro, .sch (+ sheets), .kicad_pcb, 2 .lib, .mod
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\- ]{0,100}\.[A-Za-z0-9_]{2,9}")
SOURCE_EXT = (".brd", ".sch", ".pcbdoc", ".schdoc", ".json", ".epro", ".zip",
              ".pro", ".kicad_pcb", ".lib", ".mod")
STATUS = {"source_missing": 404, "unsupported_type": 400, "target_exists": 409,
          "kicad_cli_not_found": 501, "pcbnew_unavailable": 501,
          "converter_failed": 422, "no_output": 422}


class ImportError_(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _in_roots(path):
    real = os.path.realpath(path)
    return any(real == r or real.startswith(r + os.sep) for r in common.netloom_roots())


def _parent(root):
    """Where a new source folder goes: next to the open project."""
    parent = os.path.dirname(os.path.realpath(root)) if root else ""
    if parent and os.path.isdir(parent) and _in_roots(parent):
        return parent
    for r in common.netloom_roots():
        if os.path.isdir(r):
            return r
    raise ImportError_("no project folder to import into", 500)


def _store(root, files):
    """Uploaded files -> a new <stem>-source/ folder; returns the main file."""
    if not isinstance(files, list) or not 1 <= len(files) <= FILES_MAX:
        raise ImportError_("upload the board and / or schematic file (at most %d files)" % FILES_MAX)
    blobs, total = [], 0
    for f in files:
        name = f.get("name") if isinstance(f, dict) else None
        data = f.get("data") if isinstance(f, dict) else None
        if not isinstance(name, str) or not isinstance(data, str):
            raise ImportError_("each file needs a name and its data")
        name = os.path.basename(name.replace("\\", "/"))
        if not NAME_RE.fullmatch(name) or not name.lower().endswith(SOURCE_EXT):
            raise ImportError_("not a design file this import reads: %s" % name[:80])
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise ImportError_("%s is not valid base64" % name)
        total += len(raw)
        if total > UPLOAD_MAX:
            raise ImportError_("the files are larger than %d MB together" % (UPLOAD_MAX >> 20), 413)
        blobs.append((name, raw))
    if len({n.lower() for n, _ in blobs}) != len(blobs):
        raise ImportError_("two uploaded files have the same name")
    # the main file: a KiCad 5 .pro, else the board; the rest are found by its base name
    # (a project's libraries and .kicad_pcb are companions only, never the main file)
    def rank(name):
        low = name.lower()
        return (0 if low.endswith(".pro") else 1 if low.endswith((".brd", ".pcbdoc"))
                else 3 if low.endswith((".lib", ".mod", ".kicad_pcb")) else 2)
    order = sorted(blobs, key=lambda b: (rank(b[0]), b[0]))
    first_stem = os.path.splitext(order[0][0])[0]
    parent = _parent(root)
    folder, n = os.path.join(parent, first_stem + "-import"), 1
    while os.path.lexists(folder):
        n += 1
        if n > 50:
            raise ImportError_("too many imports named %s here; remove an old one first" % first_stem, 409)
        folder = os.path.join(parent, "%s-import-%d" % (first_stem, n))
    os.makedirs(folder)
    try:
        for name, raw in blobs:
            with open(os.path.join(folder, name), "wb") as fh:
                fh.write(raw)
        return os.path.join(folder, order[0][0]), folder
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def run(root, body):
    """Convert and report: {project_dir, report}."""
    made = None
    if body.get("files") is not None:
        source, made = _store(root, body.get("files"))
    else:
        path = body.get("path")
        if not isinstance(path, str) or not path.strip() or len(path) > 1024:
            raise ImportError_("give the path of the design file, or upload it")
        source = os.path.realpath(os.path.expanduser(path.strip()))
        if not _in_roots(source):
            raise ImportError_("the file is outside the folders Netloom may read (NETLOOM_ROOTS)", 403)
    try:
        report = foreign_import.import_design(source)
    except foreign_import.ForeignImportError as exc:
        if made:
            shutil.rmtree(made, ignore_errors=True)
        raise ImportError_(exc.message, STATUS.get(exc.code, 400))
    import view_projects
    view_projects.invalidate()
    return {"ok": True, "project_dir": report["project_dir"], "name": report["name"],
            "format": foreign_import.FORMAT_LABEL.get(report["format"], report["format"]),
            "report": report}

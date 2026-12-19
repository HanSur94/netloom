"""Project files for the Files tab: folder tree, raw bytes, reveal in Finder.

Every path that comes from a request is a project-relative string; `resolve`
is the only door to the disk and refuses anything that leaves the project root
(absolute paths, `..` segments, symlinks pointing outside).
"""

import datetime
import os
import re
import subprocess
import sys

FOLDER_CAP = 200          # entries listed per folder; the rest is counted in `omitted`
NEVER_LISTED = {".git", "node_modules"}   # plus any name starting .netloom
CACHE_DIRS = {"cache", "__pycache__"}

KINDS = {
    ".kicad_sch": "schematic", ".kicad_pcb": "board", ".kicad_pro": "kicad-project",
    # KiCad's own settings beside the project: design files, never documents
    ".kicad_prl": "kicad-project", ".kicad_dru": "kicad-project",
    ".cir": "netlist", ".sp": "netlist", ".spice": "netlist", ".net": "netlist",
    ".mmd": "diagram", ".pdf": "pdf",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".svg": "image", ".webp": "image",
    ".step": "model-3d", ".stp": "model-3d", ".wrl": "model-3d", ".glb": "model-3d",
    ".gbr": "fab", ".drl": "fab", ".zip": "fab", ".gbrjob": "fab",
    ".gtl": "fab", ".gbl": "fab", ".gto": "fab", ".gbo": "fab", ".gts": "fab",
    ".gbs": "fab", ".gtp": "fab", ".gbp": "fab", ".gm1": "fab", ".gko": "fab",
    ".gta": "fab", ".gba": "fab", ".gml": "fab",
    ".csv": "bom-csv", ".bak": "backup",
}
LIBRARY_TABLES = {"fp-lib-table", "sym-lib-table", "fp-info-cache"}
INNER_LAYER = re.compile(r"\.g\d+$")      # .g1 .g2 ... inner copper layers

CONTENT_TYPES = {
    ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg", ".webp": "image/webp", ".svg": "image/svg+xml",
    ".glb": "model/gltf-binary", ".csv": "text/csv; charset=utf-8",
    ".json": "application/json", ".zip": "application/zip",
}


class FilesError(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


def never_listed(name):
    return name in NEVER_LISTED or name.startswith(".netloom")


def classify(name, in_backup=False):
    """Kind of a file by its (case-insensitive) name."""
    low = name.lower()
    if in_backup or low.endswith(("-bak", ".bak")) or low.startswith(("_autosave", "~")):
        return "backup"
    if low in LIBRARY_TABLES:
        return "library-table"
    ext = os.path.splitext(low)[1]
    if INNER_LAYER.search(low):
        return "fab"
    return KINDS.get(ext, "other")


def _hidden_dir(name):
    low = name.lower()
    return (low == "backups" or low.endswith("-backups") or low in CACHE_DIRS
            or low.endswith(("-cache", "_cache")))


def _iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _inside(real_root, real):
    return real == real_root or real.startswith(real_root + os.sep)


def tree(root, max_scan, cap=None, stats=None):
    """Nested tree of the project folder; at most `max_scan` entries in all.

    `stats`, if given, is filled with {path: (mtime_ns, size)} for every listed file.
    """
    cap = FOLDER_CAP if cap is None else cap
    real_root = os.path.realpath(root)
    budget = [max_scan]
    truncated = [False]

    def walk(path, rel, in_backup, parent_hidden):
        try:
            names = os.listdir(path)
        except OSError:
            return [], 0
        found = []
        for name in names:
            if never_listed(name):
                continue
            full = os.path.join(path, name)
            link = os.path.islink(full)
            if link and not _inside(real_root, os.path.realpath(full)):
                continue
            try:
                st = os.stat(full)
            except OSError:
                continue
            found.append((name, full, os.path.isdir(full), link, st))
        found.sort(key=lambda e: (not e[2], e[0].lower(), e[0]))
        shown, left = [], 0
        for i, (name, full, is_dir, link, st) in enumerate(found):
            if i >= cap:
                left = len(found) - i
                break
            if budget[0] <= 0:
                truncated[0] = True
                left = len(found) - i
                break
            budget[0] -= 1
            erel = rel + "/" + name if rel else name
            entry = {"name": name, "path": erel, "modified": _iso(st.st_mtime)}
            if is_dir:
                hidden = parent_hidden or _hidden_dir(name)
                entry.update(kind="folder", hidden=hidden)
                if link:                      # listed, never descended: no loops
                    entry["children"] = []
                else:
                    kids, omitted = walk(full, erel, in_backup or name.lower().endswith("-backups")
                                         or name.lower() == "backups", hidden)
                    entry["children"] = kids
                    if omitted:
                        entry["omitted"] = omitted
            else:
                kind = classify(name, in_backup)
                if stats is not None:
                    stats[erel] = (st.st_mtime_ns, st.st_size)
                entry.update(kind=kind, size=st.st_size,
                             hidden=parent_hidden or kind == "backup"
                             or name.lower() == "fp-info-cache")
            shown.append(entry)
        return shown, left

    kids, omitted = walk(real_root, "", False, False)
    out = {"ok": True, "name": os.path.basename(real_root), "path": "", "kind": "folder",
           "hidden": False, "children": kids, "truncated": truncated[0]}
    if omitted:
        out["omitted"] = omitted
    return out


def snapshot(root, max_scan):
    """{path: (mtime_ns, size)} of the files `tree` lists (same bounded walk)."""
    stats = {}
    tree(root, max_scan, cap=max_scan, stats=stats)
    return stats


def resolve(root, rel):
    """Real path of the project file `rel`; FilesError 400 / 404 otherwise."""
    if (not isinstance(rel, str) or not rel or "\x00" in rel or "\\" in rel
            or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel)):
        raise FilesError(400, "file must be a relative project path")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise FilesError(400, "file must not contain empty, '.' or '..' segments")
    real_root = os.path.realpath(root)
    real = os.path.realpath(os.path.join(real_root, *parts))
    if not _inside(real_root, real):
        raise FilesError(400, "file is outside the project")
    if any(never_listed(p) for p in parts) or not os.path.isfile(real):
        raise FilesError(404, "no such file")
    return real


def raw(root, rel):
    """(bytes, content type) of a project file."""
    real = resolve(root, rel)
    ext = os.path.splitext(real)[1].lower()
    with open(real, "rb") as fh:
        return fh.read(), CONTENT_TYPES.get(ext, "application/octet-stream")


def _platform():
    """`sys.platform`; a seam so tests can pose as macOS without patching the process-wide `sys`."""
    return sys.platform


def launch_reveal(path):
    """Show `path` selected in Finder (tests replace this)."""
    subprocess.run(["open", "-R", path], check=False, timeout=10)


def reveal(root, body):
    real = resolve(root, (body or {}).get("file"))
    if _platform() != "darwin":
        return {"ok": False, "reason": "reveal is unsupported on this platform"}
    launch_reveal(real)
    return {"ok": True}

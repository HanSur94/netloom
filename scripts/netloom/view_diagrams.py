"""Mermaid diagram files of a project: docs/diagrams/*.mmd (view_api_v1.py routes).

  list    all .mmd files directly under docs/diagrams/
  read    the source of one of them
  create  a new file from a name (sanitised, numbered when taken) and a source
  save    overwrite an existing file

Paths are project-relative with '/'. Nothing outside docs/diagrams/ is touched,
and neither symlinked files nor a docs/ or docs/diagrams/ that leads out of
the project are followed.
"""

import os
import re
import time

DIAGRAM_DIR = "docs/diagrams"
EXT = ".mmd"
MAX_SOURCE_BYTES = 256 * 1024


class DiagramError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _dir_path(root):
    """Absolute docs/diagrams path; refuses a folder chain that leaves the project."""
    real_root = os.path.realpath(root)
    path = os.path.join(real_root, *DIAGRAM_DIR.split("/"))
    real = os.path.realpath(path)
    if os.path.commonpath([real, real_root]) != real_root:
        raise DiagramError(400, "docs/diagrams leads outside the project")
    return real


def _check_source(source):
    if not isinstance(source, str) or not source.strip():
        raise DiagramError(400, "source must be a non-empty string")
    try:
        size = len(source.encode("utf-8"))
    except UnicodeEncodeError:
        raise DiagramError(400, "source is not valid text")
    if size > MAX_SOURCE_BYTES:
        raise DiagramError(413, "source over %d KiB" % (MAX_SOURCE_BYTES // 1024))


def _file_path(root, rel):
    if not isinstance(rel, str) or not rel:
        raise DiagramError(400, "file must be a string")
    if "\\" in rel or rel.startswith(("/", "~")):
        raise DiagramError(400, "file must be a project-relative path with '/'")
    parts = rel.split("/")
    if (len(parts) != 3 or "/".join(parts[:2]) != DIAGRAM_DIR or ".." in parts
            or not parts[2].endswith(EXT) or parts[2].startswith(".")):
        raise DiagramError(400, "file must be %s/<name>%s" % (DIAGRAM_DIR, EXT))
    return os.path.join(_dir_path(root), parts[2])


def _sanitize(name):
    if not isinstance(name, str):
        return ""
    name = re.sub(r"[^A-Za-z0-9._-]", "", name.strip().replace(" ", "-"))
    if name.endswith(EXT):
        name = name[:-len(EXT)]
    return name.lstrip(".")


def listing(root):
    try:
        folder = _dir_path(root)
    except DiagramError:
        return {"ok": True, "files": []}
    try:
        names = os.listdir(folder)
    except OSError:
        return {"ok": True, "files": []}
    files = [DIAGRAM_DIR + "/" + n for n in sorted(names)
             if n.endswith(EXT) and not n.startswith(".")
             and os.path.isfile(os.path.join(folder, n))
             and not os.path.islink(os.path.join(folder, n))]
    return {"ok": True, "files": files}


def _existing(root, rel):
    path = _file_path(root, rel)
    if os.path.islink(path):
        raise DiagramError(400, "symlinked diagram files are not supported")
    if not os.path.isfile(path):
        raise DiagramError(404, "no such diagram: " + rel)
    return path


def read(root, rel):
    path = _existing(root, rel)
    try:
        with open(path, encoding="utf-8") as f:
            return {"ok": True, "file": rel, "source": f.read()}
    except (OSError, UnicodeDecodeError):
        raise DiagramError(400, "diagram is not readable text")


def save(root, rel, source):
    _check_source(source)
    path = _existing(root, rel)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(source)
    except OSError as exc:
        raise DiagramError(400, "cannot write diagram: %s" % exc.strerror)
    return {"ok": True, "file": rel}


def create(root, name, source):
    _check_source(source)
    base = _sanitize(name) or time.strftime("diagram-%Y%m%d-%H%M%S")
    folder = _dir_path(root)
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise DiagramError(400, "cannot create %s: %s" % (DIAGRAM_DIR, exc.strerror))
    n = 1
    while True:
        fname = base + ("" if n == 1 else "-%d" % n) + EXT
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(os.path.join(folder, fname), flags)
        except FileExistsError:
            n += 1
            continue
        except OSError as exc:
            raise DiagramError(400, "cannot write diagram: %s" % exc.strerror)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(source)
        return {"ok": True, "file": DIAGRAM_DIR + "/" + fname}

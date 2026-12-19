"""Rename and delete the design files of a project.

  POST /api/v1/files/rename {file, name}   give a schematic, board, simulation
                                           deck or assembly a new name
  POST /api/v1/files/delete {file}         move one of them into the trash

`file` is a project-relative path, `name` the new name without folder and
extension. A board finds its schematic and project file by their shared name,
so renaming a top-level schematic or board renames the whole design:
<name>.kicad_sch, .kicad_pcb, .kicad_pro, .kicad_prl and .kicad_dru together. What points
at a renamed file follows: board paths in *.assembly.json, the Sheetfile of a
parent schematic, the file name inside the .kicad_pro, and the file's version
history. Deleting moves the one file to .netloom/trash/<time>/ and erases
nothing. Both are refused while an agent turn runs or the agent has edits
waiting on the file.
"""

import json
import os
import re
import time

import file_history
import view_files

NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# .kicad_dru: KiCad loads the custom rules by the project's name
DESIGN_EXTS = (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_prl", ".kicad_dru")
DECK_EXTS = (".cir", ".sp", ".spice", ".net")
ASSEMBLY_EXT = ".assembly.json"
TRASH_DIR = os.path.join(".netloom", "trash")


class OpError(ValueError):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


def kind_of(rel):
    """(kind, extension) of a file these operations accept, else OpError."""
    low = rel.lower()
    if low.endswith(ASSEMBLY_EXT):
        return "assembly", rel[-len(ASSEMBLY_EXT):]
    for ext, kind in ((".kicad_sch", "schematic"), (".kicad_pcb", "board")):
        if low.endswith(ext):
            return kind, rel[-len(ext):]
    for ext in DECK_EXTS:
        if low.endswith(ext):
            return "simulation", rel[-len(ext):]
    raise OpError(400, "only schematics, boards, simulations and assemblies "
                       "can be renamed or deleted here")


def _ev():
    import netloom
    return netloom


def _checked(root, body):
    rel = body.get("file")
    try:
        view_files.resolve(root, rel)
    except view_files.FilesError as exc:
        raise OpError(exc.status, str(exc))
    kind, ext = kind_of(rel)
    return rel, kind, ext


def _refuse_if_in_use(root, rels):
    ev = _ev()
    if ev.agent_project_busy(root):
        raise OpError(409, "an agent turn is running: wait for it to finish or stop it")
    waiting = sorted({g.get("file") for g in ev.read_ghosts(root)} & set(rels))
    if waiting:
        raise OpError(409, "the agent has edits waiting on %s: apply or discard them first"
                      % ", ".join(waiting))


def _is_design(rel, kind):
    """A top-level schematic or board: part of a design that shares one name."""
    return kind in ("schematic", "board") and "/" not in rel


def _moves(root, rel, kind, ext, name):
    """{old rel: new rel} of a rename."""
    folder = rel[:rel.rfind("/") + 1]
    stem = rel[len(folder):len(rel) - len(ext)]
    if not _is_design(rel, kind):
        return {rel: folder + name + ext}
    out = {}
    for e in DESIGN_EXTS:
        if os.path.isfile(os.path.join(root, stem + e)):
            out[stem + e] = name + e
    return out


def _replace_strings(value, table):
    """`value` with every string that is a key of `table` swapped; (new, changed)."""
    if isinstance(value, str):
        return (table[value], True) if value in table else (value, False)
    if isinstance(value, list):
        pairs = [_replace_strings(v, table) for v in value]
        return [p[0] for p in pairs], any(p[1] for p in pairs)
    if isinstance(value, dict):
        pairs = {k: _replace_strings(v, table) for k, v in value.items()}
        return {k: p[0] for k, p in pairs.items()}, any(p[1] for p in pairs.values())
    return value, False


def _write(path, text):
    tmp = path + ".tmp-rename"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


SHEETFILE_RE = re.compile(r'(\(property\s+"Sheetfile"\s+")((?:[^"\\]|\\.)*)(")')


def _schematics(root):
    """Project-relative paths of every schematic below root (hidden folders left out)."""
    out = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for n in sorted(files):
            if n.endswith(".kicad_sch"):
                out.append(os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/"))
    return out


def _follow_sheets(root, sheets):
    """Sheetfile of every parent schematic: KiCad reads it relative to the
    parent's own folder -> the parents changed."""
    changed = []
    for rel in _schematics(root):
        path = os.path.join(root, *rel.split("/"))
        base = os.path.dirname(rel)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()

            def swap(m):
                target = os.path.normpath(os.path.join(base, m.group(2))).replace(os.sep, "/")
                if target not in sheets:
                    return m.group(0)
                to = os.path.relpath(sheets[target], base or ".").replace(os.sep, "/")
                return m.group(1) + to + m.group(3)

            new = SHEETFILE_RE.sub(swap, text)
            if new != text:
                _write(path, new)
                changed.append(rel)
        except (OSError, ValueError):
            continue                     # an unreadable neighbour does not stop the rename
    return changed


def _follow(root, moves):
    """Point the files that name a renamed file at its new name -> files changed."""
    changed = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return changed
    sheets = {old: new for old, new in moves.items() if old.endswith(".kicad_sch")}
    for n in names:
        path = os.path.join(root, n)
        if not os.path.isfile(path):
            continue
        try:
            if n.endswith(ASSEMBLY_EXT) or n.endswith(".kicad_pro"):
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
                table = dict(moves) if n.endswith(ASSEMBLY_EXT) else {
                    old: new for old, new in moves.items() if old.endswith(".kicad_pro")}
                new, hit = _replace_strings(data, table)
                if hit:
                    _write(path, json.dumps(new, indent=2) + "\n")
                    changed.append(n)
        except (OSError, ValueError):
            continue                     # an unreadable neighbour does not stop the rename
    if sheets:
        changed += _follow_sheets(root, sheets)
    return changed


def _same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _projects_changed():
    """The project pane's scan caches names and file counts."""
    try:
        import view_projects
        view_projects.invalidate()
    except Exception:
        pass


def rename(root, body):
    rel, kind, ext = _checked(root, body)
    name = body.get("name")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or ".." in name or name.endswith("."):
        raise OpError(400, "name: letters, digits, . _ - (up to 64), without the extension")
    for e in DESIGN_EXTS + DECK_EXTS + (ASSEMBLY_EXT, ".assembly"):
        if name.lower().endswith(e):
            raise OpError(400, "give the name without its extension (%s)" % e)
    moves = _moves(root, rel, kind, ext, name)
    if moves.get(rel) == rel:
        raise OpError(400, "that is already its name")
    _refuse_if_in_use(root, list(moves))
    # on a file system that ignores case, RC_LED "exists" as soon as rc_led does:
    # a target that is the source itself is free
    taken = sorted(new for old, new in moves.items()
                   if new not in moves and os.path.lexists(os.path.join(root, new))
                   and not _same_file(os.path.join(root, new), os.path.join(root, old)))
    if taken:
        raise OpError(409, "%s already exists" % ", ".join(taken))
    done = []
    try:
        for old, new in moves.items():
            os.rename(os.path.join(root, old), os.path.join(root, new))
            done.append((old, new))
    except OSError as exc:
        for old, new in reversed(done):                      # all or nothing
            try:
                os.rename(os.path.join(root, new), os.path.join(root, old))
            except OSError:
                pass
        raise OpError(500, "could not rename: %s" % str(exc)[:200])
    for old, new in moves.items():                            # the versions follow the file
        src = os.path.join(root, file_history.HISTORY_DIR, *old.split("/"))
        dst = os.path.join(root, file_history.HISTORY_DIR, *new.split("/"))
        if os.path.isdir(src) and (not os.path.exists(dst) or _same_file(src, dst)):
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                os.rename(src, dst)
            except OSError:
                pass
    updated = _follow(root, moves)
    _projects_changed()
    _ev().git_autocommit(root)
    return {"ok": True, "file": moves[rel], "moved": moves, "updated": updated}


def delete(root, body):
    rel, kind, _ext = _checked(root, body)
    _refuse_if_in_use(root, [rel])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(root, TRASH_DIR, stamp, *rel.split("/"))
    n = 1
    while os.path.exists(dest):
        n += 1
        dest = os.path.join(root, TRASH_DIR, "%s-%d" % (stamp, n), *rel.split("/"))
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        os.rename(os.path.join(root, *rel.split("/")), dest)
    except OSError as exc:
        raise OpError(500, "could not move %s to the trash: %s" % (rel, str(exc)[:200]))
    # the versions go with the file: a later file of the same name starts empty
    hist = os.path.join(root, file_history.HISTORY_DIR, *rel.split("/"))
    if os.path.isdir(hist):
        try:
            os.rename(hist, dest + ".history")
        except OSError:
            pass
    _projects_changed()
    _ev().git_autocommit(root)
    return {"ok": True, "file": rel, "kind": kind,
            "trash": os.path.relpath(dest, root).replace(os.sep, "/")}


def post(path, body, root):
    if path == "/api/v1/files/rename":
        return rename(root, body)
    if path == "/api/v1/files/delete":
        return delete(root, body)
    raise OpError(404, "unknown files endpoint")

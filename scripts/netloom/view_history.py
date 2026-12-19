"""Version history of design files over the API.

Every save of a schematic or board leaves a copy in .netloom/history/<file>/
(file_history.record_version, called from EditModel.save) with who made it:
the user or the agent. This module lists the versions, builds the document of
one for a read-only preview, and restores one.

Restore writes the old content as the new file state and records it as a new
version, so nothing is lost: the state before the restore stays in the list.
The undo ledger cannot describe a whole-file rewrite, so it gets a barrier
entry for this file, like a zone refill.
"""

import os
import shutil
import time
import uuid

import edit_session
import file_history

KINDS = {".kicad_sch": "sch", ".kicad_pcb": "pcb"}


class HistoryError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _kind(rel):
    ext = os.path.splitext(rel)[1]
    if ext not in KINDS:
        raise HistoryError("history is kept for .kicad_sch and .kicad_pcb files")
    return ext, KINDS[ext]


def _copy_path(root, rel, stamp):
    if not isinstance(stamp, str) or not file_history._TS_RE.match(stamp):
        raise HistoryError("bad version")
    try:
        folder, _ = file_history._history_dir(root, rel)
    except ValueError as exc:
        raise HistoryError(str(exc))
    path = os.path.join(folder, file_history._copy_name(stamp, os.path.splitext(rel)[1]))
    if not os.path.isfile(path):
        raise HistoryError("no such version", 404)
    return path


def listing(root, rel):
    """{"versions": [...newest first], "max": 50}; the newest is the file as it is."""
    _kind(rel)
    versions = file_history.list_versions(root, rel)
    for i, v in enumerate(versions):
        v["current"] = i == 0
    return {"ok": True, "file": rel, "versions": versions, "max": file_history.MAX_VERSIONS}


def version_document(root, rel, stamp, api):
    """The stored version as a document (read-only preview, diff source)."""
    ext, kind = _kind(rel)
    path = _copy_path(root, rel, stamp)
    loader = api._LOADERS[kind][1]
    try:
        doc, _ = loader(path)
    except (ValueError, UnicodeDecodeError, KeyError, IndexError) as exc:
        raise HistoryError("cannot read this version: %s" % str(exc)[:160], 422)
    doc["file"] = rel
    if kind == "pcb":
        doc.setdefault("rules", api.document(root, "pcb", rel).get("rules"))
    return {"ok": True, "file": rel, "timestamp": stamp, "kind": kind, "document": doc}


def restore(root, rel, stamp, api, body=None):
    """Make the stored version the file again; the result is a new version."""
    ext, kind = _kind(rel)
    src = _copy_path(root, rel, stamp)
    dest = api.resolve_rel(root, rel, ext)
    try:                                   # never restore something unreadable
        api._LOADERS[kind][1](src)
    except (ValueError, UnicodeDecodeError, KeyError, IndexError) as exc:
        raise HistoryError("this version cannot be read, nothing restored: %s" % str(exc)[:160], 422)

    def write():
        with edit_session.project_lock(root):
            tmp = "%s.tmp-%s" % (dest, uuid.uuid4().hex[:8])
            try:
                shutil.copyfile(src, tmp)
                os.replace(tmp, dest)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            entries = edit_session.read_ledger(edit_session.ledger_path(root))
            entries.append({"seq": (entries[-1]["seq"] + 1) if entries else 1,
                            "name": "restore-version", "op": "restore-version",
                            "kind": "barrier", "barrier": True,
                            "target": os.path.basename(dest), "undone": False,
                            "ts": time.time(), "session": None, "forward": [],
                            "inverse": [], "restored": stamp})
            edit_session.write_ledger(edit_session.ledger_path(root), entries)
        return file_history.record_version(root, rel, "user", summary="restored version %s" % stamp)

    version, warning = api.write_attributed(rel, dest, body or {}, write)
    out = {"ok": True, "file": rel, "restored": stamp, "version": version,
           "document": api.document(root, kind, rel)}
    if warning:
        out["history_warning"] = warning
    return out

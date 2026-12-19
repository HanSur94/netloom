"""Autosave and crash recovery for unsaved work.

Schematic and board edits are written to their file with every command, so
they are never unsaved. What can be lost is text the user is still editing in
the browser before pressing Save: a simulation deck, a symbol or footprint in
the library editor, a part draft. The client sends such drafts here on an
interval; they are kept in .netloom/autosave/ (never over the real file) and
offered again after a crash or restart when they are newer than the saved
file. A normal save, or Discard, clears the draft.
"""

import hashlib
import json
import os
import re
import time

AUTOSAVE_DIR = os.path.join(".netloom", "autosave")
KINDS = ("sim", "symbol", "footprint", "partgen")
NAME_RE = re.compile(r"[^\x00-\x1f\\]{1,200}")
DATA_MAX = 2 * 1024 * 1024             # one draft, as JSON text
DRAFTS_MAX = 64


class AutosaveError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _check(kind, name):
    if kind not in KINDS:
        raise AutosaveError("kind must be one of: %s" % ", ".join(KINDS))
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise AutosaveError("bad draft name")


def _path(root, kind, name):
    _check(kind, name)
    digest = hashlib.sha1(("%s\n%s" % (kind, name)).encode("utf-8")).hexdigest()[:20]
    return os.path.join(root, AUTOSAVE_DIR, "%s-%s.json" % (kind, digest))


def _saved_mtime(root, rel):
    """mtime of the saved file a draft belongs to; None when there is none."""
    if not isinstance(rel, str) or not rel or rel.startswith(("/", "~")) or "\\" in rel \
            or any(p in ("", ".", "..") for p in rel.split("/")):
        return None
    path = os.path.join(root, rel)
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def put(root, body):
    """Store one draft: {kind, name, data, file?, summary?}."""
    kind, name, data = body.get("kind"), body.get("name"), body.get("data")
    path = _path(root, kind, name)
    text = json.dumps(data, ensure_ascii=False)
    if len(text) > DATA_MAX:
        raise AutosaveError("draft is larger than %d MB" % (DATA_MAX // (1024 * 1024)), 413)
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    if not os.path.exists(path) and len(os.listdir(folder)) >= DRAFTS_MAX:
        oldest = min((os.path.join(folder, f) for f in os.listdir(folder)), key=os.path.getmtime)
        os.remove(oldest)
    summary = body.get("summary")
    row = {"kind": kind, "name": name, "ts": time.time(), "data": data,
           "file": body.get("file") if isinstance(body.get("file"), str) else "",
           "summary": summary[:300] if isinstance(summary, str) else ""}
    tmp = path + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(row, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return {"ok": True, "ts": row["ts"]}


def clear(root, body):
    """Remove one draft (after a normal save or Discard)."""
    path = _path(root, body.get("kind"), body.get("name"))
    try:
        os.remove(path)
        return {"ok": True, "cleared": True}
    except OSError:
        return {"ok": True, "cleared": False}


def listing(root, with_data=False):
    """Drafts that are worth offering: newer than the saved file they belong
    to (or with no saved file yet). Older ones are removed on the way."""
    folder = os.path.join(root, AUTOSAVE_DIR)
    out = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return {"ok": True, "drafts": out}
    for fname in names:
        path = os.path.join(folder, fname)
        if not fname.endswith(".json"):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                row = json.load(fh)
            _check(row.get("kind"), row.get("name"))
        except (OSError, ValueError):
            continue
        saved = _saved_mtime(root, row.get("file") or "")
        if saved is not None and saved >= float(row.get("ts") or 0):
            try:
                os.remove(path)            # the file was saved after this draft
            except OSError:
                pass
            continue
        item = {"kind": row["kind"], "name": row["name"], "ts": row.get("ts"),
                "file": row.get("file") or "", "summary": row.get("summary") or "",
                "saved": saved}
        if with_data:
            item["data"] = row.get("data")
        out.append(item)
    out.sort(key=lambda r: -(r["ts"] or 0))
    return {"ok": True, "drafts": out}


def get(root, kind, name):
    path = _path(root, kind, name)
    try:
        with open(path, encoding="utf-8") as fh:
            row = json.load(fh)
    except (OSError, ValueError):
        raise AutosaveError("no such draft", 404)
    return {"ok": True, "kind": kind, "name": name, "ts": row.get("ts"), "data": row.get("data"),
            "file": row.get("file") or "", "summary": row.get("summary") or ""}

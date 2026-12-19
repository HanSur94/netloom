"""file_history - per-file version history under <project>/.netloom/history/.

record_version() stores a copy of a project file plus a JSON sidecar (author,
thread, summary) as <history>/<rel path>/<timestamp><ext> and <timestamp>.json,
keeps at most MAX_VERSIONS per file and never raises: problems come back as a
human-readable warning. list_versions() returns the versions newest first.
Timestamps are UTC with millisecond precision (YYYYMMDDTHHMMSS_mmmZ), so plain
text order is chronological. A source with extension .json is stored as
<timestamp>.copy.json so it cannot collide with its sidecar.
"""

import datetime
import json
import os
import re
import shutil
import uuid

MAX_VERSIONS = 50
MAX_SUMMARY_LEN = 200
HISTORY_DIR = os.path.join(".netloom", "history")

_TS_RE = re.compile(r"^\d{8}T\d{6}_\d{3}Z$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]+")
_STEP = datetime.timedelta(milliseconds=1)


def _utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def _stamp(moment):
    moment = moment.astimezone(datetime.timezone.utc)
    return moment.strftime("%Y%m%dT%H%M%S_") + "%03dZ" % (moment.microsecond // 1000)


def _clean_summary(text):
    text = _CTRL_RE.sub(" ", str(text or ""))
    text = " ".join(text.split())[:MAX_SUMMARY_LEN].strip()
    return text or "(no summary)"


def _copy_name(stamp, ext):
    return stamp + (".copy.json" if ext.lower() == ".json" else ext)


def _history_dir(project, rel_path):
    parts = [p for p in str(rel_path).replace("\\", "/").split("/") if p]
    if not parts or os.path.isabs(str(rel_path)) or ".." in parts or "." in parts:
        raise ValueError("invalid project-relative path: %r" % (rel_path,))
    return os.path.join(project, HISTORY_DIR, *parts), os.path.join(project, *parts)


def _write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


def _read_meta(path):
    try:
        with open(path, encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


def _stamps(folder):
    """Timestamps that have a sidecar file, oldest first."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(n[:-5] for n in names
                  if n.endswith(".json") and _TS_RE.match(n[:-5])
                  and os.path.isfile(os.path.join(folder, n)))


def _prune(folder, ext):
    for stamp in _stamps(folder)[:-MAX_VERSIONS]:
        for name in (_copy_name(stamp, ext), stamp + ".json"):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def record_version(project, rel_path, author, thread=None, summary="", now=None):
    """Store a version of project/rel_path. Returns (version, warning): the
    version dict on success, or (None, warning text) when it could not be stored."""
    try:
        if author not in ("user", "agent"):
            raise ValueError("author must be 'user' or 'agent'")
        folder, src = _history_dir(project, rel_path)
        if not os.path.isfile(src):
            raise ValueError("file not found: %s" % rel_path)
        if author == "agent":
            thread = str(thread).strip() if thread is not None else ""
            thread = thread or "agent-" + uuid.uuid4().hex[:12]
        else:
            thread = None
        ext = os.path.splitext(src)[1]
        os.makedirs(folder, exist_ok=True)
        moment = (now or _utcnow)()
        existing = _stamps(folder)
        while True:
            stamp = _stamp(moment)
            if (not existing or stamp > existing[-1]) and not os.path.exists(
                    os.path.join(folder, _copy_name(stamp, ext))):
                break
            moment += _STEP
        copy_path = os.path.join(folder, _copy_name(stamp, ext))
        meta_path = os.path.join(folder, stamp + ".json")
        tmp_copy = os.path.join(folder, ".tmp-" + uuid.uuid4().hex + ext)
        tmp_meta = os.path.join(folder, ".tmp-" + uuid.uuid4().hex + ".json")
        version = {"timestamp": stamp, "author": author, "thread": thread,
                   "summary": _clean_summary(summary)}
        try:
            shutil.copyfile(src, tmp_copy)
            _write_json(tmp_meta, version)
            os.replace(tmp_copy, copy_path)
            try:
                os.replace(tmp_meta, meta_path)
            except OSError:
                os.remove(copy_path)
                raise
        finally:
            for tmp in (tmp_copy, tmp_meta):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        _prune(folder, ext)
        return version, None
    except (OSError, ValueError) as exc:
        return None, "Could not record file history for %s: %s" % (rel_path, exc)


def list_versions(project, rel_path):
    """Versions of project/rel_path, newest first; [] if there are none."""
    try:
        folder, _ = _history_dir(project, rel_path)
    except ValueError:
        return []
    out = []
    for stamp in reversed(_stamps(folder)):
        meta = _read_meta(os.path.join(folder, stamp + ".json"))
        if meta is None:
            continue
        out.append({"timestamp": stamp, "author": meta.get("author"),
                    "thread": meta.get("thread"), "summary": meta.get("summary")})
    return out


def version_path(project, rel_path, stamp):
    """Path of the stored copy of one version."""
    folder, _ = _history_dir(project, rel_path)
    return os.path.join(folder, _copy_name(stamp, os.path.splitext(rel_path)[1]))


def _same_bytes(a, b):
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            return fa.read() == fb.read()
    except OSError:
        return False


def written_by_agent(project, rel_path):
    """True when the newest version is the agent's AND the file on disk is still
    that version. A save made outside netloom (KiCad) records no version, so the
    list alone cannot tell; the content must match."""
    try:
        versions = list_versions(project, rel_path)
        if not versions or versions[0].get("author") != "agent":
            return False
        _, src = _history_dir(project, rel_path)
        return _same_bytes(src, version_path(project, rel_path, versions[0]["timestamp"]))
    except (OSError, ValueError):
        return False

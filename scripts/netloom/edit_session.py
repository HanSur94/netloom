"""edit_session - shared edit-session machinery for the hybrid models (v5 M2).

The conventions pcb_edit.py established, now used by sch_model and pcb_model:
one <board>.bak per session (taken before the first edit of a session, omitted
session continues the active one), the <project>/.netloom/workflow/edit-undo.jsonl
undo ledger (forward/inverse op lists + an undone flag, so undo/redo survives
page reloads and separate invocations), ghost diffs for the UI previews, and
atomic write-back via temp + os.replace.
"""

import contextlib
import json
import os
import shutil
import sys
import threading
import time
import uuid as _uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

SESSION_FILE = "edit-session.json"
UNDO_FILE = "edit-undo.jsonl"

def workflow_dir(project):
    return common.netloom_paths(project)["workflow"]


def read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


@contextlib.contextmanager
def _tmp_guard(tmp):
    """a failed write or rename leaves no temp file behind (the target stays as it was)."""
    try:
        yield
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.tmp-%s" % (path, _uuid.uuid4().hex[:8])
    with _tmp_guard(tmp):
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)


class BarrierError(RuntimeError):
    """Raised when an undo would cross a barrier (a refill rewrote the board)."""


def backup_once(pcb, session, project):
    """One <board>.bak per session: taken before the first edit, never again."""
    state_path = os.path.join(workflow_dir(project), SESSION_FILE)
    state = read_json(state_path)
    # ponytail: no-session edits inherit the current session — only an explicit
    # NEW session id re-backs-up (the test contract), never an empty one
    if not session:
        session = (state or {}).get("session") or "default"
    # every file backed up in this session, by project-relative path. One
    # "board" slot was not enough: editing A, then B, then A again took a
    # second A.bak - of the already-edited file - and lost the original.
    name = os.path.basename(pcb)
    try:
        key = os.path.relpath(os.path.realpath(pcb),
                              os.path.realpath(project)).replace(os.sep, "/")
    except ValueError:                       # another drive (Windows)
        key = name
    done = {}
    if state and state.get("session") == session:
        if isinstance(state.get("boards"), dict):
            done.update(state["boards"])
        if state.get("board"):               # state written before "boards"
            done.setdefault(state["board"], state.get("backup"))
    if key in done:
        return None
    bak = common.backup_path(project, pcb)
    os.makedirs(os.path.dirname(bak), exist_ok=True)
    tmp = "%s.tmp-%s" % (bak, _uuid.uuid4().hex[:8])
    with _tmp_guard(tmp):
        shutil.copyfile(pcb, tmp)
        os.replace(tmp, bak)
    done[key] = os.path.basename(bak)
    write_json(state_path, {"session": session,
                            "board": name,
                            "backup": os.path.basename(bak),
                            "boards": done,
                            "ts": time.strftime("%Y-%m-%d %H:%M:%S")})
    return bak


def ledger_path(project):
    return os.path.join(workflow_dir(project), UNDO_FILE)


def read_ledger(path):
    entries = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    continue               # tolerate a torn tail line
    except OSError:
        pass
    return entries


def write_ledger(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.tmp-%s" % (path, _uuid.uuid4().hex[:8])
    with _tmp_guard(tmp):
        with open(tmp, "w", encoding="utf-8") as fh:
            for entry in entries:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        os.replace(tmp, path)


def rename_uuids(obj, mapping):
    """Rewrite item uuid references in op structures after pcbnew re-issued
    uuids for re-added items - keeps every ledger entry in one namespace."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "uuid" and isinstance(v, str):
                out[k] = mapping.get(v, v)
            elif k == "uuids" and isinstance(v, list):
                out[k] = [mapping.get(x, x) for x in v]
            else:
                out[k] = rename_uuids(v, mapping)
        return out
    if isinstance(obj, list):
        return [rename_uuids(x, mapping) for x in obj]
    return obj


# ---- one writer per project, across processes ----------------------------- #
# The viewer, its in-app agent and every MCP server are separate threads or
# PIDs writing the same design files. flock() serialises them; the per-thread
# depth makes it re-entrant, because an agent tool that holds the lock applies
# its edit through the same code path a browser edit takes.

_LOCK_STATE = threading.local()


@contextlib.contextmanager
def project_lock(project_dir):
    try:
        import fcntl
    except ImportError:                      # non-POSIX: no lock
        yield
        return
    key = os.path.realpath(project_dir)
    held = getattr(_LOCK_STATE, "held", None)
    if held is None:
        held = _LOCK_STATE.held = {}
    if held.get(key):
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    lock = common.netloom_paths(key)["lock"]
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    fd = os.open(lock,
                 os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        held[key] = 1
        try:
            yield
        finally:
            held[key] = 0
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


# ---- the agent turn an edit belongs to ------------------------------------- #
# Set per thread of execution by whoever runs an agent turn (the turn worker,
# a tool call of a harness, the MCP server of a Claude Code turn). An edit made
# while it is set is recorded with its chat thread and the id of the user
# message; edits of any other thread (browser, HTTP API) carry nothing.

_TURN = threading.local()


def current_turn():
    """{"thread", "turn_id"} of the agent turn running on this thread, or None."""
    return getattr(_TURN, "turn", None)


def current_selection():
    """the items (ids) the running agent turn was given, or None outside a turn"""
    return getattr(_TURN, "selection", None)


@contextlib.contextmanager
def turn_context(thread, turn_id, selection=None):
    """edits inside belong to this turn. Without a thread there is no turn;
    without a turn_id the thread is known (its attachments) but edits are
    recorded untagged. `selection` is what the view tools read as "selection"."""
    before, before_selection = current_turn(), current_selection()
    _TURN.turn = ({"thread": str(thread), "turn_id": str(turn_id) if turn_id else None}
                  if thread else None)
    _TURN.selection = list(selection) if selection else None
    try:
        yield
    finally:
        _TURN.turn, _TURN.selection = before, before_selection


def push_entry(project, session, name, forward, inverse, mapping=None,
                target=None, extra=None):
    """Append one edit; a new edit drops the undone tail (classic redo stack).

    `mapping` renames re-issued uuids in the existing entries (undo of a delete
    re-adds its item under a fresh uuid). Inside an agent turn (current_turn)
    the entry carries its thread and turn_id; entries a rewind took back stay
    in the ledger (a rewound turn can be re-applied), whatever is pushed later.
    `extra` adds fields to the entry.
    """
    path = ledger_path(project)
    entries = read_ledger(path)
    last = max((i for i, e in enumerate(entries) if not e.get("undone")), default=-1)
    entries = entries[:last + 1] + [e for e in entries[last + 1:] if e.get("rewound")]
    if mapping:
        for entry in entries:
            entry["forward"] = rename_uuids(entry["forward"], mapping)
            entry["inverse"] = rename_uuids(entry["inverse"], mapping)
    seq = max(e["seq"] for e in entries) + 1 if entries else 1
    entry = {"seq": seq, "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
             "session": session, "op": name,
             "forward": forward, "inverse": inverse, "undone": False,
             "target": target}
    turn = current_turn()
    if turn and turn.get("turn_id"):
        entry.update(thread=turn["thread"], turn_id=turn["turn_id"])
    if extra:
        entry.update(extra)
    entries.append(entry)
    write_ledger(path, entries)
    return seq


def undo_target(entries):
    """Index of the entry undo would revert (newest still applied), or None."""
    for i in range(len(entries) - 1, -1, -1):
        if not entries[i].get("undone"):
            return i
    return None


def tag_group(project, seqs):
    """Mark the ledger entries `seqs` as one step: undo and redo take them together
    (a routed track with its via, several footprints flipped at once)."""
    seqs = sorted({s for s in seqs if isinstance(s, int)})
    if len(seqs) < 2:
        return
    path = ledger_path(project)
    entries = read_ledger(path)
    hit = False
    for entry in entries:
        if entry.get("seq") in seqs:
            entry["group"] = seqs[0]
            hit = True
    if hit:
        write_ledger(path, entries)


def redo_target(entries):
    """Index of the entry redo would re-apply (first of the undone tail).
    Entries taken back by a turn rewind are not redo's: re-apply brings them back."""
    for i, entry in enumerate(entries):
        if entry.get("undone") and not entry.get("rewound"):
            return i
    return None


# ---- creating a design file ---------------------------------------------- #
# A creation is one ledger entry flagged "creates": undo removes the file,
# redo writes the recorded text back (kept as a blob, like a turn's edits).

def _write_atomic(path, text):
    tmp = "%s.tmp-%s" % (path, _uuid.uuid4().hex[:8])
    with _tmp_guard(tmp):
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp, path)


def _record_history(project, path, summary):
    try:
        import file_history
        rel = os.path.relpath(path, project).replace(os.sep, "/")
        return file_history.record_version(project, rel, "user", summary=summary)[1]
    except Exception as exc:                  # history is a convenience
        return "Could not record file history: %s" % exc


def create_file(project, path, text, session=None, op="create-board"):
    """Write a new design file and record it as one undoable ledger entry.

    Refuses (FileExistsError) when the file is there; any other OSError leaves
    no file and no temp file behind. Returns (seq, history_warning)."""
    project = os.path.realpath(project)
    if os.path.exists(path):
        raise FileExistsError(path)
    _write_atomic(path, text)
    try:
        warning = _record_history(project, path, op)
        seq = push_entry(project, session or "you", op, [], [],
                         target=os.path.basename(path),
                         extra={"creates": True,
                                "path": os.path.relpath(path, project).replace(os.sep, "/"),
                                "post": blob_put(project, text)})
    except BaseException:
        os.unlink(path)
        raise
    return seq, warning


def _step_creation(project, entry, undo):
    """Take a creation entry back (remove the file) or bring it back."""
    path = os.path.join(project, entry["path"])
    if undo:
        if os.path.exists(path):
            os.unlink(path)
        return
    text = blob_get(project, entry.get("post"))
    if text is None:
        raise BarrierError("cannot redo: the recorded content of %s is gone" % entry["path"])
    if os.path.exists(path):
        raise BarrierError("cannot redo: %s exists again" % entry["path"])
    _write_atomic(path, text)
    _record_history(project, path, "redo %s" % entry.get("op"))


def step_creation(project, target, undo):
    """Undo / redo the newest creation of `target` (a file name) when that is
    the entry undo / redo would reach; None otherwise. For a file that is not
    on disk, where no model can be loaded."""
    project = os.path.realpath(project)
    path = ledger_path(project)
    entries = read_ledger(path)
    mine = [e for e in entries if e.get("target") in (None, target)]
    idx = undo_target(mine) if undo else redo_target(mine)
    if idx is None or not mine[idx].get("creates"):
        return None
    entry = mine[idx]
    _step_creation(project, entry, undo)
    entry["undone"] = undo
    write_ledger(path, entries)
    return entry


# ---- rewind / re-apply of whole agent turns, across files ------------------ #
# A turn-tagged entry also keeps the file's text before and after the edit
# (content-addressed in .netloom/workflow/turn-blobs). Rewinding a turn whose
# edits are the newest of a file therefore restores that file byte for byte;
# where other edits stay applied on top, the recorded inverse ops are used.

BLOB_DIR = "turn-blobs"
BLOB_CAP = 96 * 1024 * 1024          # bytes kept; the oldest go first


class InterleavedError(RuntimeError):
    """Other edits lie between the turns to rewind and the ledger end."""

    def __init__(self, entries):
        super().__init__("%d other edit(s) were made after this point: keep them "
                         "or undo them too" % len(entries))
        self.entries = entries


class RewindError(RuntimeError):
    """A rewind / re-apply step did not fit the files; nothing was changed."""


def _sha(text):
    import hashlib
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def blob_put(project, text):
    folder = os.path.join(workflow_dir(project), BLOB_DIR)
    sha = _sha(text)
    path = os.path.join(folder, sha)
    if not os.path.exists(path):
        os.makedirs(folder, exist_ok=True)
        tmp = "%s.tmp-%s" % (path, _uuid.uuid4().hex[:8])
        with _tmp_guard(tmp):
            with open(tmp, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            os.replace(tmp, path)
        blobs = sorted((os.path.getmtime(os.path.join(folder, n)), n)
                       for n in os.listdir(folder) if ".tmp-" not in n)
        total = sum(os.path.getsize(os.path.join(folder, n)) for _t, n in blobs)
        for _t, name in blobs:
            if total <= BLOB_CAP or name == sha:
                break
            total -= os.path.getsize(os.path.join(folder, name))
            os.unlink(os.path.join(folder, name))
    return sha


def blob_get(project, sha):
    if not sha:
        return None
    try:
        with open(os.path.join(workflow_dir(project), BLOB_DIR, sha),
                  encoding="utf-8", newline="") as fh:
            text = fh.read()
    except OSError:
        return None
    return text if _sha(text) == sha else None


def _entry_file(entry):
    return entry.get("path") or entry.get("target")


def _load_model(project, rel):
    path = os.path.join(project, rel)
    if rel.endswith(".kicad_pcb"):
        import pcb_model
        return pcb_model.PcbModel.load(path, project=project)
    import sch_model
    return sch_model.SchModel.load(path, project=project)


def _replay(project, entries, order, undo, exact_ok):
    """apply inverse (undo) or forward ops of entries[order] in memory and
    write files + ledger only when every step worked."""
    models, touched = {}, {}
    for i in order:
        entry = entries[i]
        rel = _entry_file(entry)
        try:
            if rel not in models:
                models[rel] = _load_model(project, rel)
            model = models[rel]
            ops = entry["inverse"] if undo else entry["forward"]
            applied = model.apply_ops(ops)["applied"]
            if ops and not model.inverse_of(applied):
                raise ValueError("the edit no longer finds its items")
            if undo:
                entry.update(forward=model.inverse_of(applied),
                             inverse=model.rewrite_ops(ops, applied))
            else:
                entry.update(inverse=model.inverse_of(applied),
                             forward=model.rewrite_ops(ops, applied))
        except Exception as exc:
            raise RewindError("cannot %s %s in %s (edit %s): %s — nothing was changed"
                              % ("undo" if undo else "re-apply", entry.get("op"),
                                 rel, entry.get("seq"), str(exc)[:200]))
        touched.setdefault(rel, []).append(entry)
    texts = {}
    for rel, done in touched.items():
        model = models[rel]
        exact = None
        if rel in exact_ok:
            if undo:
                exact = blob_get(project, done[-1].get("pre"))       # the oldest undone
            elif _sha(model._saved_text) == done[0].get("pre"):
                exact = blob_get(project, done[-1].get("post"))      # the newest re-applied
        texts[rel] = (model._saved_text, exact if exact is not None else model.dumps())
    written = []
    try:
        for rel, (_old, new) in texts.items():
            path = os.path.join(project, rel)
            tmp = "%s.tmp-%s" % (path, _uuid.uuid4().hex[:8])
            with _tmp_guard(tmp):
                with open(tmp, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new)
                os.replace(tmp, path)
            written.append(rel)
        write_ledger(ledger_path(project), entries)
    except BaseException:
        for rel in written:                       # put back what was already replaced
            with open(os.path.join(project, rel), "w", encoding="utf-8", newline="") as fh:
                fh.write(texts[rel][0])
        raise
    return sorted(texts)


def rewind(project, thread, turn_ids, interleaved=None):
    """Undo every still-applied edit of `thread`'s turns `turn_ids`, newest
    first, across all design files. All or nothing.

    Other applied edits after the oldest of them (a user's, another thread's)
    raise InterleavedError unless `interleaved` says what to do: "keep" leaves
    them applied, "include" undoes them too. A refill barrier in between
    raises BarrierError. Returns {"rewound": n, "files": [...]}.
    """
    wanted = set(turn_ids)
    with project_lock(project):
        entries = read_ledger(ledger_path(project))
        mine = [i for i, e in enumerate(entries) if not e.get("undone")
                and e.get("thread") == thread and e.get("turn_id") in wanted]
        if not mine:
            return {"rewound": 0, "files": []}
        files = {_entry_file(entries[i]) for i in mine}
        names = {os.path.basename(f) for f in files}
        tail = range(mine[0], len(entries))
        for i in tail:
            if entries[i].get("barrier") and entries[i].get("target") in names:
                raise BarrierError("no undo across the refill barrier — restore %s "
                                   "to go back" % common.backup_hint(
                                       project, os.path.join(project, entries[i]["target"])))
        others = [i for i in tail if i not in mine and not entries[i].get("undone")
                  and not entries[i].get("barrier")]
        if others and interleaved not in ("keep", "include"):
            raise InterleavedError([{"file": _entry_file(entries[i]), "op": entries[i].get("op"),
                                     "seq": entries[i].get("seq")} for i in others])
        order = sorted(mine + (others if interleaved == "include" else []), reverse=True)
        kept = set() if interleaved != "keep" else {
            os.path.basename(_entry_file(entries[i]) or "") for i in others}
        exact = {f for f in {_entry_file(entries[i]) for i in order}
                 if os.path.basename(f) not in kept}
        _mark(entries, order, True, set(mine))
        done = _replay(project, entries, order, True, exact)
        return {"rewound": len(order), "files": done}


def _mark(entries, order, undo, mine):
    for i in order:
        entries[i]["undone"] = undo
        if undo and i in mine:
            entries[i]["rewound"] = True
        else:
            entries[i].pop("rewound", None)


def reapply(project, thread, turn_ids):
    """Apply the recorded forward edits of previously rewound turns again, in
    their original order. All or nothing. Returns {"reapplied": n, "files": [...]}."""
    wanted = set(turn_ids)
    with project_lock(project):
        entries = read_ledger(ledger_path(project))
        order = [i for i, e in enumerate(entries) if e.get("rewound")
                 and e.get("thread") == thread and e.get("turn_id") in wanted]
        if not order:
            return {"reapplied": 0, "files": []}
        for i in order:
            entries[i]["undone"] = False
            entries[i].pop("rewound", None)
        done = _replay(project, entries, order, False,
                       {_entry_file(entries[i]) for i in order})
        return {"reapplied": len(order), "files": done}


# --------------------------------------------------------------------------- #
# request building (trust boundaries + geometry rules)
# --------------------------------------------------------------------------- #



# --------------------------------------------------------------------------- #
# ghost diff (the UI renders these as edit previews)
# --------------------------------------------------------------------------- #

class GhostDiff:
    """Accumulated geometry changes since the last clear.

    Entries carry old+new coordinates so the canvas can draw both the original
    and the proposed shape: added/removed keep one side, changed keeps both.
    """

    def __init__(self):
        self.added = []
        self.removed = []
        self.changed = []

    def add(self, kind, item_uuid, geom):
        self.added.append({"kind": kind, "uuid": item_uuid, "new": geom})

    def remove(self, kind, item_uuid, geom):
        self.removed.append({"kind": kind, "uuid": item_uuid, "old": geom})

    def change(self, kind, item_uuid, old, new):
        self.changed.append({"kind": kind, "uuid": item_uuid,
                             "old": old, "new": new})

    def clear(self):
        del self.added[:]
        del self.removed[:]
        del self.changed[:]

    def to_dict(self):
        return {"added": list(self.added), "removed": list(self.removed),
                "changed": list(self.changed)}

    def __bool__(self):
        return bool(self.added or self.removed or self.changed)


# --------------------------------------------------------------------------- #
# write-back validation hooks
# --------------------------------------------------------------------------- #

def validate_file(path, timeout=120):
    """Check a written file the way the verify pipeline will: it must parse
    with kicad_file_summary.py (kiutils) and kicad-cli must accept it.

    Returns a report dict; missing tools are reported, not raised.
    """
    report = {"file": path, "summary": None, "kicad_cli": None}
    here = os.path.dirname(os.path.abspath(__file__))
    proc = common.run([sys.executable,
                       os.path.join(here, "kicad_file_summary.py"),
                       path, "--json"], timeout=timeout)
    if proc.returncode == common.EXIT_MISSING:   # no NETLOOM_PYTHON venv / kiutils
        report["summary"] = "kiutils missing"
    else:
        report["summary"] = "ok" if proc.returncode == 0 else (
            "error (exit %d)" % proc.returncode)
    try:
        cli = common.kicad_cli()
    except SystemExit:                  # common.error() exits when it is not found
        cli = None
    verb = "sch" if path.endswith(".kicad_sch") else "pcb"
    check = "erc" if verb == "sch" else "drc"
    if not cli:
        report["kicad_cli"] = "kicad-cli missing"
        return report
    tmp = "%s.validate-%s.json" % (path, _uuid.uuid4().hex[:8])
    try:
        proc = common.run([cli, verb, check, "--format", "json",
                           "-o", tmp, path], timeout=timeout)
        report["kicad_cli"] = "ok" if proc.returncode == 0 else (
            "rejected (exit %d)" % proc.returncode)
    finally:
        for junk in (tmp, tmp.replace(".json", ".rpt")):
            try:
                os.unlink(junk)
            except OSError:
                pass
    return report


# --------------------------------------------------------------------------- #
# model base: tree + dirty/ghost + ledger-backed undo/redo + write-back
# --------------------------------------------------------------------------- #

AGENT_SESSION = "agent"                # ledger session of an agent-applied edit


class EditModel:
    """Common state for the sch/pcb edit models.

    Subclasses provide parse()/dumps() for their file flavor plus apply_ops()
    and the ledger op vocabulary (inverse_of/rewrite_ops). Everything else -
    session resolution, the .bak, the jsonl ledger, dirty tracking, ghost
    accumulation and the atomic write-back - lives here.
    """

    def __init__(self, path, project=None, session=None):
        self.path = os.path.realpath(os.path.expanduser(path))
        self.project = (os.path.realpath(os.path.expanduser(project))
                        if project else os.path.dirname(self.path))
        self.session = session or self._active_session() \
            or "s-" + _uuid.uuid4().hex[:8]
        with open(self.path, encoding="utf-8") as fh:
            self.text = fh.read()
        self.tree = self.parse(self.text)
        self.ghost = GhostDiff()
        self.backup = None
        self._saved_text = self.text
        self._dry = False
        self._last_op = ""                 # name of the newest edit (history summary)
        self.history_warning = None

    @classmethod
    def load(cls, path, project=None, session=None):
        return cls(path, project=project, session=session)

    def _active_session(self):
        state = read_json(os.path.join(workflow_dir(self.project),
                                       SESSION_FILE))
        return (state or {}).get("session")

    # -- subclass hooks ---------------------------------------------------- #
    def parse(self, text):
        raise NotImplementedError

    def dumps(self):
        raise NotImplementedError

    def apply_ops(self, ops):
        raise NotImplementedError

    def inverse_of(self, applied):
        raise NotImplementedError

    def rewrite_ops(self, ops, applied):
        raise NotImplementedError

    def accept_entry(self, entry):
        """Whether a ledger entry belongs to this file (legacy entries have
        no target and predate multi-file sessions)."""
        return entry.get("target") in (None, os.path.basename(self.path))

    # -- state ------------------------------------------------------------- #
    @property
    def dirty(self):
        """True when the in-memory tree differs from the last saved state."""
        return self.dumps() != self._saved_text

    def ghost_diff(self):
        return self.ghost.to_dict()

    def clear_ghost(self):
        self.ghost.clear()

    @contextlib.contextmanager
    def dry(self):
        """persistence off: record()/save() become no-ops (ghost preview only).

        Used by the M4 ghost policy to compute a pending edit's ghost diff on a
        throwaway model without touching the design file, the .bak or the undo
        ledger. apply_ops() still fills self.ghost. One instance-level flag,
        reset in `finally`, so nested/concurrent models stay independent.
        """
        self._dry = True
        try:
            yield self
        finally:
            self._dry = False

    # -- editing ----------------------------------------------------------- #
    def edit(self, name, forward, save=True):
        """Apply forward ops, record them on the ledger (with the session
        .bak on the first edit) and write back. Returns the undo seq."""
        applied = self.apply_ops(forward)["applied"]
        seq = self.record(name, forward, applied)
        if save:
            self.save()
        return seq

    def record(self, name, forward, applied, mapping=None):
        if self._dry:
            return 0
        self._last_op = name
        self.backup = backup_once(self.path, self.session,
                                  self.project) or self.backup
        # the model engine never re-issues uuids, so mapping stays empty
        # unless a caller passes one (pcb_edit keeps reissue_map tested)
        extra = None
        turn = current_turn()
        if turn and turn.get("turn_id"):
            # a turn's edit keeps the file text around it: rewind restores it exactly
            chained = getattr(self, "_chain", None)
            before = chained[1] if chained and chained[0] is self._saved_text \
                else self._saved_text
            after = self.dumps()
            self._chain = (self._saved_text, after)
            extra = {"path": os.path.relpath(self.path, self.project).replace(os.sep, "/"),
                     "pre": blob_put(self.project, before),
                     "post": blob_put(self.project, after)}
        return push_entry(self.project, self.session, name,
                          self.rewrite_ops(forward, applied),
                          self.inverse_of(applied), mapping,
                          target=os.path.basename(self.path), extra=extra)

    def undo(self, save=True):
        """Revert the newest still-applied edit of this file on the ledger."""
        entries = read_ledger(ledger_path(self.project))
        mine = [e for e in entries if self.accept_entry(e)]
        idx = undo_target(mine)
        if idx is None:
            return None
        entry = mine[idx]
        if entry.get("barrier"):
            if entry.get("op") == "restore-version":
                raise BarrierError("no undo across a restored version — pick the version "
                                   "you want in the history of %s" % os.path.basename(self.path))
            raise BarrierError(
                "no undo across the refill barrier — restore %s to go back"
                % common.backup_hint(self.project, self.path))
        if entry.get("creates"):
            _step_creation(self.project, entry, True)
            entry["undone"] = True
            write_ledger(ledger_path(self.project), entries)
            return entry
        applied = self.apply_ops(entry["inverse"])["applied"]
        entry.update({"forward": self.inverse_of(applied),
                      "inverse": self.rewrite_ops(entry["inverse"], applied)})
        entry["undone"] = True
        write_ledger(ledger_path(self.project), entries)
        self._last_op = "undo %s" % (entry.get("op") or entry.get("name") or "")
        if save:
            self.save()
        return entry

    def redo(self, save=True):
        """Re-apply the newest undone edit of this file on the ledger."""
        entries = read_ledger(ledger_path(self.project))
        mine = [e for e in entries if self.accept_entry(e)]
        idx = redo_target(mine)
        if idx is None:
            return None
        entry = mine[idx]
        applied = self.apply_ops(entry["forward"])["applied"]
        entry.update({"inverse": self.inverse_of(applied),
                      "forward": self.rewrite_ops(entry["forward"], applied)})
        entry["undone"] = False
        write_ledger(ledger_path(self.project), entries)
        self._last_op = "redo %s" % (entry.get("op") or entry.get("name") or "")
        if save:
            self.save()
        return entry

    def _next_group(self, undo):
        """Group id of the entry the next undo (or redo) would take, else None."""
        mine = [e for e in read_ledger(ledger_path(self.project)) if self.accept_entry(e)]
        idx = undo_target(mine) if undo else redo_target(mine)
        return None if idx is None else mine[idx].get("group")

    def undo_step(self, save=True):
        """undo, and with it the rest of the batch the entry was written in."""
        return self._step(True, save)

    def redo_step(self, save=True):
        return self._step(False, save)

    def _step(self, undo, save):
        """One undo or redo over a whole batch: every entry of the group, then one save
        (one version in the file history). Whatever was taken back before a refusal is
        saved too, so the file on disk matches the ledger."""
        one = self.undo if undo else self.redo
        entry = one(save=False)
        if entry is None:
            return None
        group = entry.get("group")
        # only the undo of a created file leaves this file as it is
        changed = not (undo and entry.get("creates"))
        try:
            while group is not None and self._next_group(undo) == group:
                more = one(save=False)
                if more is None:
                    break
                changed = changed or not (undo and more.get("creates"))
        finally:
            if save and changed:
                self.save()
        return entry

    def _history(self, first=False):
        """One version in the file history per save, marked user or agent.
        A history failure never fails the save (see history_warning).
        first=True runs before the write: a file without history gets its
        current content as the oldest version, so the first edit can be
        taken back too."""
        try:
            import file_history
            rel = os.path.relpath(self.path, self.project)
            if rel.startswith(".."):
                return
            if first:
                if not file_history.list_versions(self.project, rel.replace(os.sep, "/")):
                    file_history.record_version(self.project, rel.replace(os.sep, "/"), "user",
                                                summary="before the first recorded edit")
                return
            turn = current_turn()
            said = getattr(self, "history_author", None)   # set per batch by the command layer
            agent = bool(turn) or (said == "agent" if said else self.session == AGENT_SESSION)
            _, self.history_warning = file_history.record_version(
                self.project, rel.replace(os.sep, "/"), "agent" if agent else "user",
                thread=(turn or {}).get("thread"), summary=self._last_op or "edit")
        except Exception as exc:                  # history is a convenience
            self.history_warning = "Could not record file history: %s" % exc

    # -- write-back -------------------------------------------------------- #
    def save(self, out=None, validate=False):
        """Write the tree back via temp + os.replace.

        Content that was not edited keeps its exact parsed bytes, so a no-op
        save is a true no-op and never rewrites the file. With validate=True
        the written file must still parse with kicad_file_summary.py and be
        accepted by kicad-cli (raises ValueError otherwise).
        """
        if self._dry:
            return None
        target = os.path.realpath(os.path.expanduser(out)) if out else self.path
        text = self.dumps()
        if text == self._saved_text and target == self.path:
            return None
        tmp = "%s.tmp-%s" % (target, _uuid.uuid4().hex[:8])
        with _tmp_guard(tmp):
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
            if target == self.path:
                self._history(first=True)         # the state before the first recorded save
            os.replace(tmp, target)
        self._saved_text = text
        self.text = text
        if target == self.path:
            self._history()
        if validate:
            report = validate_file(target)
            bad = (report["summary"] or "").startswith("error") \
                or (report["kicad_cli"] or "").startswith("rejected")
            if bad:
                raise ValueError("write-back failed validation: %r" % report)
        return target

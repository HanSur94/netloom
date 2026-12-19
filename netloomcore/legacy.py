"""Names from before the rename: the project was called eda-view.

Importing this module carries an existing install over, once and in place:

* `EDA_*` environment variables are read as `NETLOOM_*` when the new name is
  not set, so old shell profiles and launch scripts keep working;
* `~/.eda-view` (settings, caches, indexes) becomes `~/.netloom`;
* `adopt_project(dir)` renames a project's `.eda-*` files (chat, activity,
  ghosts, inbox, workflow gates, diagrams) to `.netloom-*`, then moves the
  `.netloom-*` entries (and the pre-edit .bak files) below `.netloom/`.

Nothing is copied or deleted: every step is a rename that is skipped (or, for
the move into `.netloom/`, gets a `.migrated-N` name) when the target exists, so it can run any number of times.
"""

import os

OLD_ENV, NEW_ENV = "EDA_", "NETLOOM_"
OLD_HOME, NEW_HOME = ".eda-view", ".netloom"
OLD_DOT, NEW_DOT = ".eda", ".netloom"
OLD_LOCK = ".eda-view.lock"            # a fresh lock file is made on demand


def adopt_env(environ=None):
    """Mirror EDA_X to NETLOOM_X where NETLOOM_X is unset; returns the names."""
    environ = os.environ if environ is None else environ
    taken = []
    for name in [n for n in environ if n.startswith(OLD_ENV)]:
        new = NEW_ENV + name[len(OLD_ENV):]
        if new not in environ:
            environ[new] = environ[name]
            taken.append(new)
    return taken


def home():
    """~/.netloom, taking ~/.eda-view over the first time."""
    base = os.path.expanduser("~")
    new, old = os.path.join(base, NEW_HOME), os.path.join(base, OLD_HOME)
    if not os.path.lexists(new) and os.path.isdir(old):
        try:
            os.rename(old, new)
        except OSError:
            pass                       # another process was first, or read-only
    return new


def adopt_project(root):
    """Rename `.eda-*` (and `.eda/`) in a project directory; returns new names."""
    moved = []
    try:
        names = os.listdir(root)
    except OSError:
        return moved
    try:
        return _rename_old(root, names, moved)
    finally:
        migrate_state(root)


def _rename_old(root, names, moved):
    for name in names:
        if name == OLD_LOCK or not (name == OLD_DOT or name.startswith(OLD_DOT + "-")):
            continue
        new = NEW_DOT + name[len(OLD_DOT):]
        src, dst = os.path.join(root, name), os.path.join(root, new)
        if os.path.lexists(dst):
            continue                   # both exist: the new one is in use
        try:
            os.rename(src, dst)
            moved.append(new)
        except OSError:
            pass
    return moved


STATE_DIR = ".netloom"


def state_paths(root):
    """Every per-project Netloom state location, all below `<root>/.netloom/`."""
    base = os.path.join(root, STATE_DIR)
    stem = _stem(root)
    return {
        "chat": os.path.join(base, "chat.jsonl"),
        "chat_thread": os.path.join(base, "chat-thread.json"),
        "chats": os.path.join(base, "chats"),
        "ghosts": os.path.join(base, "ghosts.json"),
        "workflow": os.path.join(base, "workflow"),
        "lock": os.path.join(base, "lock"),
        "inbox": os.path.join(base, "inbox"),
        "attachments": os.path.join(base, "attachments"),
        "diagrams": os.path.join(base, "diagrams"),
        "activity": os.path.join(base, "activity.jsonl"),
        "pcb_bak": os.path.join(base, stem + ".kicad_pcb.bak"),
        "sch_bak": os.path.join(base, stem + ".kicad_sch.bak"),
        "pro_bak": os.path.join(base, stem + ".kicad_pro.bak"),
    }


def _stem(root):
    """Project name: the stem of the single .kicad_pro, else the folder name."""
    root = os.path.abspath(root)
    try:
        pros = [n for n in os.listdir(root) if n.endswith(".kicad_pro")]
    except OSError:
        pros = []
    if len(pros) == 1:
        return pros[0][:-len(".kicad_pro")]
    return os.path.basename(root)


# old top-level name -> key in state_paths()
_OLD_STATE = {
    ".netloom-chat.jsonl": "chat", ".netloom-chat-thread.json": "chat_thread",
    "chats": "chats", ".netloom-ghosts.json": "ghosts",
    ".netloom-workflow": "workflow", ".netloom.lock": "lock",
    ".netloom-inbox": "inbox", ".netloom-attachments": "attachments",
    ".netloom-diagrams": "diagrams", ".netloom-activity.jsonl": "activity",
}


def _lock_is_held(path):
    try:
        import fcntl
        with open(path, "a") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(fh, fcntl.LOCK_UN)
    except (ImportError, OSError):
        pass
    return False


def _move(src, dst):
    """Rename src to dst; when dst exists keep it and use dst.migrated-N."""
    if os.path.lexists(dst):
        n = 1
        while os.path.lexists("%s.migrated-%d" % (dst, n)):
            n += 1
        dst = "%s.migrated-%d" % (dst, n)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.rename(src, dst)
    return dst


def migrate_state(root):
    """Move the old top-level Netloom entries below `.netloom/`; returns the
    new paths. Only moves: nothing is deleted or overwritten, and a lock that
    another process holds stays where it is."""
    paths = state_paths(root)
    pairs = [(old, paths[key]) for old, key in _OLD_STATE.items()]
    pairs += [(os.path.basename(paths[k]), paths[k])
              for k in ("pcb_bak", "sch_bak", "pro_bak")]
    moved = []
    for old, dst in pairs:
        src = os.path.join(root, old)
        if not os.path.lexists(src):
            continue
        if old == ".netloom.lock" and _lock_is_held(src):
            continue
        try:
            moved.append(_move(src, dst))
        except OSError:
            pass
    return moved


adopt_env()
home()

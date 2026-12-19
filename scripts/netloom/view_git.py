"""Git panel: a thin wrapper over the `git` CLI, limited to the project folder.

status / init / clone / stage / unstage / commit / log / branches / checkout /
merge, remotes / fetch / incoming / push, and the document of a design file at a commit for the visual diff.

Rules:
  - git runs without a shell, with fixed arguments; user text (paths, branch
    names, messages, revisions) is validated and never reaches an option slot
  - every command runs inside the project folder and names its paths after
    `--`; a project that sits inside a larger repository only sees and touches
    its own folder
  - git never asks for a password here (GIT_TERMINAL_PROMPT=0): a remote that
    needs one fails with git's message
  - merge conflicts are shown and left to the user; KiCad files are never
    merged automatically by this code
"""

import os
import re
import shutil
import subprocess
import tempfile

TIMEOUT = 60
CLONE_TIMEOUT = 300
LOG_MAX = 200
PATHS_MAX = 400
MESSAGE_MAX = 4000
BRANCH_RE = re.compile(r"(?!-)(?!.*\.\.)(?!.*[\x00-\x20~^:?*\[\\])(?!.*@\{)(?!/)(?!.*//)[^\x7f]{1,120}(?<!/)(?<!\.lock)(?<!\.)")
REV_RE = re.compile(r"[0-9a-fA-F]{4,64}|HEAD(~\d{1,3})?")
REV_PARENT_RE = re.compile(r"(?:[0-9a-fA-F]{4,64}|HEAD)\^?")
COMMIT_STATE = {"A": "added", "M": "modified", "D": "deleted", "T": "modified"}
URL_RE = re.compile(r"(https://[^\s'\"\\]{3,400}|ssh://[^\s'\"\\]{3,400}|git@[A-Za-z0-9.\-]{1,200}:[^\s'\"\\]{1,300})")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,80}")
DESIGN_EXTS = (".kicad_sch", ".kicad_pcb")
# the only git subcommands the wrapper runs inside a project folder
ALLOWED = frozenset(("status", "add", "restore", "reset", "commit", "log", "branch", "checkout",
                     "switch", "merge", "init", "rev-parse", "show",
                     "remote", "fetch", "push", "diff", "for-each-ref", "merge-base"))


class GitError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


MODE_FILE = os.path.join(".netloom", "git.json")


def auto_enabled(root):
    """True while the viewer may snapshot the project into git by itself (the
    default). Off once the user chose to stage and commit by hand."""
    try:
        import json
        with open(os.path.join(root, MODE_FILE), encoding="utf-8") as fh:
            return json.load(fh).get("auto") is not False
    except (OSError, ValueError, AttributeError):
        return True


def _mode(root):
    import json
    try:
        with open(os.path.join(root, MODE_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_mode(root, **keys):
    """Merge keys into .netloom/git.json: the other keys stay."""
    import json
    data = _mode(root)
    data.update(keys)
    path = os.path.join(root, MODE_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def versions_answer(root):
    """The stored answer to "keep a version history?": "yes", "no" or "" (open)."""
    value = _mode(root).get("versions")
    return value if value in ("yes", "no") else ""


def may_create_repo(root):
    """True when Netloom may git-init this folder by itself: the user said yes."""
    return versions_answer(root) == "yes"


def _create_repo(root):
    """git init + local-state exclude, only for a folder that is no work tree yet."""
    if _toplevel(root):
        return False
    _git(root, ["init", "-q"])
    exclude_local_state(root)
    return True


def set_auto(root, on):
    if not isinstance(on, bool):
        raise GitError("on must be true or false")
    if available() and not _toplevel(root):
        # no repository and nothing around it: the switch is the answer
        if on:
            _create_repo(root)
        _write_mode(root, auto=on, versions="yes" if on else "no")
    else:
        _write_mode(root, auto=on)
    return status(root)


def answer(root, value):
    """Store the answer to the version-history question; "yes" creates the
    repository (never inside an outer work tree)."""
    if value not in ("yes", "no"):
        raise GitError("answer must be yes or no")
    if not available():
        raise GitError("git is not installed on this machine", 409)
    top = _toplevel(root)
    if top and os.path.realpath(top) != os.path.realpath(root):
        raise GitError("this project sits inside a larger repository; "
                       "Netloom does not change it", 409)
    if value == "yes":
        _create_repo(root)
    _write_mode(root, versions=value)
    return status(root)


# KiCad and kicad-cli write ~<name>.lck next to an open file and remove it
# again: committing them made two snapshots for nothing around every render
LOCAL_STATE = (".netloom/", "*.lck")


def exclude_local_state(root):
    """Keep Netloom's own working files (version copies, autosave drafts, the
    lock) out of every commit of this repository, through .git/info/exclude:
    the project's own .gitignore is not touched."""
    path = os.path.join(root, ".git", "info", "exclude")
    try:
        have = open(path, encoding="utf-8").read() if os.path.isfile(path) else ""
        missing = [p for p in LOCAL_STATE if p not in have.splitlines()]
        if not missing:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(("" if have.endswith("\n") or not have else "\n")
                     + "# Netloom local state\n" + "\n".join(missing) + "\n")
    except OSError:
        pass


def available():
    return shutil.which("git") is not None


def _git(root, args, timeout=TIMEOUT, check=True, text=True, net=False):
    if not args or args[0] not in ALLOWED:
        raise GitError("git %s is not allowed here" % (args[0] if args else ""), 403)
    return _run(root, args, timeout, check, text, net)


def _run(root, args, timeout=TIMEOUT, check=True, text=True, net=False):
    if not available():
        raise GitError("git is not installed on this machine", 501)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    if net:                                # talks to a remote: never ask, never wait for a person
        env["GCM_INTERACTIVE"] = "never"
        env["GIT_SSH_COMMAND"] = (env.get("GIT_SSH_COMMAND") or "ssh") + " -o BatchMode=yes"
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    cmd = ["git", "-c", "protocol.ext.allow=never", "-c", "core.quotepath=off"] + list(args)
    try:
        proc = subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GitError("git took longer than %d s and was stopped" % timeout, 504)
    except OSError as exc:
        raise GitError("git could not be started: %s" % exc, 500)
    out = proc.stdout.decode("utf-8", "replace") if text else proc.stdout
    err = proc.stderr.decode("utf-8", "replace").strip()
    if check and proc.returncode != 0:
        raise GitError(_clean(err or (out if text else "")) or "git failed", 409)
    return proc.returncode, out, err


def _clean(message):
    lines = [ln.strip() for ln in str(message).splitlines() if ln.strip()]
    lines = [re.sub(r"^(fatal|error|hint): ", "", ln) for ln in lines]
    return " ".join(lines)[:400]


def _paths(root, value):
    if not isinstance(value, list) or not 1 <= len(value) <= PATHS_MAX:
        raise GitError("paths must be a list of project files")
    out = []
    for p in value:
        if not isinstance(p, str) or not p or len(p) > 512 or p.startswith(("/", "~", "-", ":")) \
                or "\\" in p or "\x00" in p or any(part in ("", ".", "..") for part in p.split("/")):
            raise GitError("bad path: %s" % str(p)[:60])
        top = os.path.realpath(root)
        real = os.path.realpath(os.path.join(root, p))
        if real != top and not real.startswith(top + os.sep):
            raise GitError("path leaves the project folder: %s" % p[:60])
        out.append(p)
    return out


def _branch(name):
    if not isinstance(name, str) or not BRANCH_RE.fullmatch(name):
        raise GitError("bad branch name")
    return name


def _rev(root, rev):
    if not isinstance(rev, str) or not REV_RE.fullmatch(rev):
        raise GitError("bad revision")
    rc, out, _ = _git(root, ["rev-parse", "--verify", "--quiet", rev + "^{commit}"], check=False)
    if rc != 0 or not out.strip():
        raise GitError("no such commit", 404)
    return out.strip()


def _toplevel(root):
    """Top folder of the work tree around root ("" when there is none)."""
    if not available():
        return ""
    rc, out, _ = _git(root, ["rev-parse", "--show-toplevel"], check=False)
    return out.strip() if rc == 0 else ""


def is_repo(root):
    """True when the project folder is itself the top of a repository."""
    top = _toplevel(root)
    return bool(top) and os.path.realpath(top) == os.path.realpath(root)


def _writable(root):
    """The write endpoints only act on a repository of the project folder: never
    on an outer work tree that merely contains it."""
    top = _toplevel(root)
    if not top:
        raise GitError("this project is not a git repository yet", 409)
    if os.path.realpath(top) != os.path.realpath(root):
        raise GitError("this project sits inside a larger repository; "
                       "Netloom does not change it", 409)


def _prefix(root):
    """The project folder inside its repository ("" when it is the top)."""
    _, out, _ = _git(root, ["rev-parse", "--show-prefix"])
    return out.strip()


# ---- read ------------------------------------------------------------------ #

STATE = {"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied",
         "U": "conflict", "?": "untracked", "T": "type changed"}


def status(root):
    """Branch, changed files of the project folder, merge state."""
    if not available():
        return {"ok": True, "git": False, "repo": False,
                "reason": "git is not installed on this machine"}
    top = _toplevel(root)
    if not top:
        return {"ok": True, "git": True, "repo": False, "auto": auto_enabled(root),
                "versions": versions_answer(root), "ask": not versions_answer(root)}
    if os.path.realpath(top) != os.path.realpath(root):
        return {"ok": True, "git": True, "repo": False, "nested": True, "outer": top,
                "auto": False, "ask": False}
    _, out, _ = _git(root, ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=all",
                            "--", "."])
    fields = out.split("\0")
    branch, ahead, behind, upstream = "", 0, 0, ""
    files = []
    i = 0
    while i < len(fields):
        row = fields[i]
        i += 1
        if not row:
            continue
        if row.startswith("## "):
            head = row[3:]
            m = re.match(r"(?:No commits yet on |Initial commit on )?(.+?)(?:\.\.\.(\S+))?(?: \[(.*)\])?$", head)
            if m:
                branch, upstream = m.group(1), m.group(2) or ""
                for part in (m.group(3) or "").split(", "):
                    if part.startswith("ahead "):
                        ahead = int(part[6:])
                    elif part.startswith("behind "):
                        behind = int(part[7:])
            continue
        x, y, path = row[0], row[1], row[3:]
        if x in "RC":
            i += 1                         # the old name follows; not shown
        if path == ".netloom" or path.startswith(LOCAL_STATE):
            continue                       # Netloom's own files are never listed
        conflict = "U" in (x, y) or (x == y and x in "AD")
        files.append({"path": path,
                      "conflict": conflict,
                      "staged": x not in " ?" and not conflict,
                      "unstaged": y != " " or x == "?",
                      "state": "conflict" if conflict else STATE.get(x if x not in " ?" else y, "modified"),
                      "design": path.endswith(DESIGN_EXTS)})
    rc, _, _ = _git(root, ["rev-parse", "--verify", "--quiet", "MERGE_HEAD"], check=False)
    rc2, head, _ = _git(root, ["rev-parse", "--verify", "--quiet", "HEAD"], check=False)
    return {"ok": True, "git": True, "repo": True, "branch": branch, "upstream": upstream,
            "ahead": ahead, "behind": behind, "files": files, "merging": rc == 0,
            "head": head.strip()[:12] if rc2 == 0 else "", "nested": False, "ask": False,
            "branches": _branch_rows(root)[0], "auto": auto_enabled(root)}


AGENT_NAME, AGENT_EMAIL = "netloom agent", "agent@netloom.local"


def _refs(decoration):
    """`%D` with full ref names -> (branch and tag names, True where HEAD is)."""
    refs, head = [], False
    for part in decoration.split(","):
        part = part.strip()
        if part.startswith("HEAD"):
            head = True
            part = part[len("HEAD -> "):] if part.startswith("HEAD -> ") else ""
        if part.startswith("tag: refs/tags/"):
            refs.append({"name": part[len("tag: refs/tags/"):], "kind": "tag"})
        elif part.startswith("refs/heads/"):
            refs.append({"name": part[len("refs/heads/"):], "kind": "branch"})
    return refs, head


def _stamp_of(date):
    """An ISO commit date -> the version-list stamp of the end of that second (UTC)."""
    from datetime import datetime, timezone
    try:
        when = datetime.fromisoformat(date).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None
    return when.strftime("%Y%m%dT%H%M%S_") + "999Z"


def _made_by_agent(root, design, date, cache, sha=None):
    """True when every design file of a commit was last written by the agent
    before it: the version list of each file says who wrote it and when. This
    is how a snapshot made before snapshots carried the agent's name is told
    apart. A file without a version from that time counts as the user's."""
    stamp = _stamp_of(date)
    if not design or stamp is None:
        return False
    import file_history
    for rel in design:
        if rel not in cache:
            try:
                cache[rel] = file_history.list_versions(root, rel)
            except Exception:
                cache[rel] = []
        last = next((v for v in cache[rel] if v["timestamp"] <= stamp), None)   # newest first
        if not last or last.get("author") != "agent":
            return False
        if sha:                            # the commit must hold that version's content, not a later KiCad save
            try:
                rc, blob, _ = _git(root, ["show", "%s:./%s" % (sha, rel)], check=False, text=False)
                with open(file_history.version_path(root, rel, last["timestamp"]), "rb") as fh:
                    if rc != 0 or blob != fh.read():
                        return False
            except (OSError, ValueError, GitError):
                return False
    return True


def log(root, limit=LOG_MAX):
    """Newest commits of every branch that touch the project folder, newest
    first. Each says who made it ("ai" for a snapshot of the agent's work,
    else "you"), the branches and tags that point at it, and whether HEAD does."""
    if not is_repo(root):
        return {"ok": True, "commits": []}
    rc, out, _ = _git(root, ["log", "--branches", "--tags", "HEAD", "--date-order",
                             "-n", str(max(1, min(int(limit), LOG_MAX))),
                             "--date=iso-strict", "--decorate=full", "--name-only", "--relative",
                             "--pretty=format:%x1e%H%x1f%an%x1f%ad%x1f%s%x1f%P%x1f%ae%x1f%D",
                             "--", "."],
                      check=False)
    commits, versions = [], {}
    if rc != 0:
        return {"ok": True, "commits": commits}          # no commit yet
    for block in out.split("\x1e")[1:]:
        head, _, rest = block.partition("\n")
        parts = head.split("\x1f")
        if len(parts) < 7:
            continue
        files = [f for f in rest.split("\n") if f.strip() and not f.startswith(".netloom")]
        refs, at_head = _refs(parts[6])
        commits.append({"hash": parts[0], "short": parts[0][:8], "author": parts[1],
                        "date": parts[2], "subject": parts[3],
                        "parents": parts[4].split(), "files": files,
                        "design": [f for f in files if f.endswith(DESIGN_EXTS)],
                        "who": "ai" if parts[5] == AGENT_EMAIL or (
                            len(parts[4].split()) < 2 and parts[3].startswith("auto: snapshot")
                            and _made_by_agent(root, [f for f in files if f.endswith(DESIGN_EXTS)],
                                               parts[2], versions, parts[0])) else "you",
                        "refs": refs, "head": at_head})
    return {"ok": True, "commits": commits}


def _branch_rows(root):
    _, out, _ = _git(root, ["branch", "--list", "--format=%(refname:short)%09%(HEAD)"])
    rows = [ln.split("\t") for ln in out.splitlines() if ln.strip()]
    return [r[0] for r in rows], next((r[0] for r in rows if len(r) > 1 and r[1].strip() == "*"), "")


def branches(root):
    if not is_repo(root):
        return {"ok": True, "branches": [], "current": ""}
    names, current = _branch_rows(root)
    if not current:                        # before the first commit the branch has no ref yet
        current = status(root).get("branch", "")
    return {"ok": True, "branches": names, "current": current}


def file_at(root, rev, rel):
    """Text of a project file at a commit (None when the commit has no such file)."""
    sha = _rev(root, rev)
    (rel,) = _paths(root, [rel])
    rc, out, _ = _git(root, ["show", "%s:./%s" % (sha, rel)], check=False)
    return (out if rc == 0 else None), sha


def _build_document(root, api, kind, rel, text, sha):
    """The viewer document of a design file's text, built by the same loader the
    live /sch and /pcb endpoints use."""
    loader = api._LOADERS[kind][1]
    tmp = tempfile.mkdtemp(prefix="netloom-git-")
    try:
        path = os.path.join(tmp, os.path.basename(rel))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            doc, _ = loader(path)
        except (ValueError, UnicodeDecodeError, KeyError, IndexError) as exc:
            raise GitError("cannot read %s at %s: %s" % (rel, sha[:8], str(exc)[:160]), 422)
        doc["file"] = rel
        if kind == "pcb":
            doc["sections"] = []           # same fields as the live document; no schematic at a revision
        if kind == "pcb" and not doc.get("rules"):
            try:
                doc["rules"] = api.document(root, "pcb", rel).get("rules")
            except Exception:
                doc["rules"] = None
        return doc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _design_kind(rel):
    ext = os.path.splitext(rel)[1]
    if ext not in DESIGN_EXTS:
        raise GitError("the visual diff is for .kicad_sch and .kicad_pcb files")
    return "sch" if ext == ".kicad_sch" else "pcb"


def commit_documents(root, rev, rel, api):
    """The file's documents at a commit and at its first parent, for the visual
    diff of that commit ({after, before}: before is None for an added file)."""
    _writable(root)                        # top-level detection only; never an outer repository
    kind = _design_kind(rel)

    def build(revision):
        text, sha = file_at(root, revision, rel)
        if text is None:
            return None, sha
        return _build_document(root, api, kind, rel, text, sha), sha

    after, sha = build(rev)
    if after is None:
        raise GitError("%s is not in commit %s" % (rel, sha[:8]), 404)
    rc, parent, _ = _git(root, ["rev-parse", "--verify", "--quiet", sha + "^"], check=False)
    before = build(parent.strip())[0] if rc == 0 and parent.strip() else None
    return {"ok": True, "file": rel, "kind": kind, "rev": sha, "after": after, "before": before}


def _commit_rev(rev):
    """A commit named by 4-64 hex digits or HEAD, optionally followed by one ^."""
    if not isinstance(rev, str) or not REV_PARENT_RE.fullmatch(rev):
        raise GitError("bad revision")
    return rev


def _resolve(root, rev):
    rc, out, _ = _git(root, ["rev-parse", "--verify", "--quiet", rev + "^{commit}"], check=False)
    return out.strip() if rc == 0 and out.strip() else None


def commit_files(root, rev):
    """The files of the project folder a commit changed, against its first parent."""
    rev = _commit_rev(rev)
    _writable(root)
    sha = _resolve(root, rev)
    if not sha:
        raise GitError("no such commit", 404)
    parent = _resolve(root, sha + "^")
    _, out, _ = _git(root, ["show", "--first-parent", "-m", "--no-renames", "--name-status", "-z",
                            "--format=", "--relative", sha, "--", "."])
    fields = out.split("\0")
    files = []
    for i in range(0, len(fields) - 1, 2):
        code, path = fields[i].strip(), fields[i + 1]
        if not code or path == ".netloom" or path.startswith(LOCAL_STATE):
            continue
        files.append({"path": path, "state": COMMIT_STATE.get(code[0], "modified")})
    return {"ok": True, "sha": sha, "parent": parent, "files": files}


def document_at(root, rev, rel, api):
    """A design file's viewer document at a revision; a file the revision does
    not have (or the parent of a root commit) gives the empty document."""
    rev = _commit_rev(rev)
    kind = _design_kind(rel if isinstance(rel, str) else "")
    (rel,) = _paths(root, [rel])
    _writable(root)
    sha = _resolve(root, rev.rstrip("^"))
    if not sha:
        raise GitError("no such commit", 404)
    if rev.endswith("^"):
        sha = _resolve(root, rev)
    text = None
    if sha:
        rc, out, _ = _git(root, ["show", "%s:./%s" % (sha, rel)], check=False)
        text = out if rc == 0 else None
    empty = '(kicad_sch (version 20231120) (generator "netloom"))' if kind == "sch" \
        else '(kicad_pcb (version 20240108) (generator "netloom"))'
    doc = _build_document(root, api, kind, rel, empty if text is None else text, (sha or rev)[:8])
    return {"ok": True, "file": rel, "kind": kind, "rev": rev, "document": doc}


# ---- write ----------------------------------------------------------------- #

def init(root):
    top = _toplevel(root)
    if top and os.path.realpath(top) != os.path.realpath(root):
        raise GitError("this project sits inside a larger repository; "
                       "Netloom does not change it", 409)
    if top:
        raise GitError("this project is already a git repository")
    _git(root, ["init"])
    exclude_local_state(root)
    # the user created this repository on purpose: nothing may be committed
    # behind their back, so snapshots stay off unless they chose otherwise
    if "auto" not in _mode(root):
        _write_mode(root, auto=False)
    _write_mode(root, versions="yes")
    ignore = os.path.join(root, ".gitignore")
    if not os.path.exists(ignore):         # local state that does not belong in a repository
        with open(ignore, "w", encoding="utf-8") as fh:
            fh.write("# Netloom / KiCad local state\n.netloom/\n"
                     "*.kicad_prl\n*-backups/\n*.bak\n~*\n_autosave-*\nfp-info-cache\n")
    return status(root)


def stage(root, paths):
    paths = _paths(root, paths)
    _writable(root)
    _git(root, ["add", "--"] + paths)
    return status(root)


def unstage(root, paths):
    paths = _paths(root, paths)
    _writable(root)
    _git(root, ["reset", "-q", "--"] + paths)      # also before the first commit
    return status(root)


def commit(root, message):
    if not isinstance(message, str) or not message.strip() or len(message) > MESSAGE_MAX:
        raise GitError("write a commit message first")
    _writable(root)
    st = status(root)
    if any(f["state"] == "conflict" for f in st["files"]):
        raise GitError("resolve the merge conflicts first")
    if not any(f["staged"] for f in st["files"]) and not st.get("merging"):
        raise GitError("stage at least one file first")
    rc, out, err = _git(root, ["commit", "-m", message.strip()], check=False)
    if rc != 0:
        text = _clean(err or out)
        if "user.email" in text or "user.name" in text or "identity" in text.lower():
            raise GitError("git does not know who you are yet. Run: git config --global "
                           "user.name \"Your Name\" and git config --global user.email you@example.com")
        raise GitError(text or "commit failed")
    _, sha, _ = _git(root, ["rev-parse", "HEAD"])
    return dict(status(root), committed=sha.strip())


def create_branch(root, name, start=None):
    """A new branch, checked out; from the commit `start` when one is given."""
    name = _branch(name)
    _writable(root)
    sha = _rev(root, start) if start is not None else None
    if name in branches(root)["branches"]:
        raise GitError("there is a branch %s already" % name, 409)
    _git(root, ["checkout", "-b", name] + ([sha] if sha else []))
    return dict(status(root), **{"branches": branches(root)["branches"]})


def _fence_restore(root, design):
    """Before a commit restore rewrites design files: keep the current content as
    a version (changes made outside netloom exist nowhere else) and write an undo
    barrier, as the per-file restore does, so Undo cannot apply an older edit."""
    import time
    import edit_session
    import file_history
    with edit_session.project_lock(root):
        entries = edit_session.read_ledger(edit_session.ledger_path(root))
        for rel in design:
            if not os.path.isfile(os.path.join(root, rel)):
                continue
            versions = file_history.list_versions(root, rel)
            same = versions and file_history._same_bytes(
                os.path.join(root, rel), file_history.version_path(root, rel, versions[0]["timestamp"]))
            if not same:
                file_history.record_version(root, rel, "user", summary="before restoring a commit")
            entries.append({"seq": (entries[-1]["seq"] + 1) if entries else 1,
                            "name": "restore-commit", "op": "restore-commit",
                            "kind": "barrier", "barrier": True,
                            "target": os.path.basename(rel), "undone": False,
                            "ts": time.time(), "session": None, "forward": [],
                            "inverse": []})
        if design:
            edit_session.write_ledger(edit_session.ledger_path(root), entries)


def restore_commit(root, rev):
    """Bring the files a commit changed back to their state at that commit, in
    the working copy only: nothing is committed, and git keeps every commit."""
    _writable(root)
    sha = _rev(root, rev)
    if status(root).get("merging"):
        raise GitError("finish or abort the merge first")
    paths = [f["path"] for f in commit_files(root, sha)["files"] if f["state"] != "deleted"]
    if not paths:
        raise GitError("this commit has no files to restore")
    _fence_restore(root, [p for p in paths if p.endswith(DESIGN_EXTS)])
    _git(root, ["restore", "--source", sha, "--worktree", "--"] + paths)
    return dict(status(root), restored=paths)


def checkout(root, name):
    name = _branch(name)
    _writable(root)
    if name not in branches(root)["branches"]:
        raise GitError("no such branch: %s" % name, 404)
    _git(root, ["checkout", name, "--"])
    return status(root)


def merge(root, name):
    name = _branch(name)
    _writable(root)
    info = branches(root)
    if name not in info["branches"]:
        raise GitError("no such branch: %s" % name, 404)
    if name == info["current"]:
        raise GitError("%s is the branch you are on" % name)
    return _merge_in(root, name)


def _merge_in(root, target):
    """Merge `target` (a branch or a full commit id) into HEAD; stops on conflicts
    and says which files they are in."""
    rc, out, err = _git(root, ["merge", "--no-edit", target, "--"], check=False)
    st = status(root)
    conflicts = [f["path"] for f in st["files"] if f["state"] == "conflict"]
    if rc != 0 and not conflicts:
        raise GitError(_clean(err or out) or "merge failed")
    return dict(st, merged=rc == 0, conflicts=conflicts,
                note="" if rc == 0 else
                "The merge stopped on conflicts. KiCad files are not merged automatically: "
                "resolve them yourself, stage the files and commit, or abort the merge.")


def merge_abort(root):
    _writable(root)
    _git(root, ["merge", "--abort"])
    return status(root)


def _remote_names(root):
    _, out, _ = _git(root, ["remote"])
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _current_branch(root):
    _, out, _ = _git(root, ["branch", "--show-current"])
    return out.strip()


def _upstream(root, branch):
    """(remote name, full ref) of the branch's upstream; empty strings when it has none."""
    if not branch:
        return "", ""
    _, out, _ = _git(root, ["for-each-ref", "--format=%(upstream:remotename)%09%(upstream)",
                            "refs/heads/" + branch])
    remote, _, ref = out.strip().partition("\t")
    return remote, ref


def _pick_remote(root, wanted=None):
    """The remote to talk to: `wanted` (must be configured), else the branch's
    upstream remote, else origin. "" when there is none."""
    names = _remote_names(root)
    if wanted not in (None, ""):
        if not isinstance(wanted, str) or wanted.startswith("-") or wanted not in names:
            raise GitError("no such remote: %s" % str(wanted)[:60], 404)
        return wanted
    up = _upstream(root, _current_branch(root))[0]
    if up in names:
        return up
    return "origin" if "origin" in names else ""


def remotes(root):
    _writable(root)
    return {"ok": True, "remotes": _remote_names(root), "current": _pick_remote(root)}


def _need_remote(root, wanted):
    _writable(root)
    remote = _pick_remote(root, wanted)
    if not remote:
        raise GitError("No remote configured", 409)
    return remote


def fetch(root, wanted=None):
    """Update the remote-tracking refs; the work tree and the branches stay."""
    remote = _need_remote(root, wanted)
    _git(root, ["fetch", "--", remote], timeout=CLONE_TIMEOUT, net=True)
    return status(root)


REJECTED_RE = re.compile(r"rejected|non-fast-forward|fetch first", re.I)


def push(root, wanted=None):
    """Push the current branch to the same-named branch of the remote, never
    forced. The refspec is fully qualified so that a branch called "+main"
    cannot turn into a force refspec."""
    remote = _need_remote(root, wanted)
    branch = _current_branch(root)
    if not branch:
        raise GitError("no branch is checked out", 409)
    branch = _branch(branch)
    spec = "refs/heads/%s:refs/heads/%s" % (branch, branch)
    args = ["push"] + ([] if _upstream(root, branch)[1] else ["--set-upstream"]) + ["--", remote, spec]
    rc, out, err = _git(root, args, timeout=CLONE_TIMEOUT, check=False, net=True)
    if rc != 0:
        text = _clean(err or out) or "git push failed"
        if REJECTED_RE.search(err or out):
            text += " Fetch first to see what the remote has, then bring it in and push again."
        raise GitError(text, 409)
    return status(root)


def pull(root, sha):
    """Merge exactly the fetched upstream commit `sha` (the one reviewed in the
    incoming view), never a newer one. It must be the upstream commit or one of
    its ancestors. Goes through the same conflict handling as merge()."""
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{4,64}", sha):
        raise GitError("bad revision")
    _need_remote(root, None)
    ref = _upstream(root, _current_branch(root))[1]
    if not ref:
        raise GitError("the branch has no upstream to pull from", 409)
    tip = _resolve(root, ref)
    full = _resolve(root, sha)
    if not tip or not full:
        raise GitError("no such commit", 404)
    rc, _, _ = _git(root, ["merge-base", "--is-ancestor", full, tip], check=False)
    if rc != 0:
        raise GitError("that commit is not part of the fetched upstream", 409)
    return _merge_in(root, full)


def incoming(root):
    """The upstream commit and the files of the project folder it changes
    against HEAD (git diff --name-status HEAD...upstream)."""
    _writable(root)
    empty = {"ok": True, "upstream": "", "sha": "", "ahead": 0, "behind": 0, "files": []}
    ref = _upstream(root, _current_branch(root))[1]
    if not ref:
        return empty
    sha = _resolve(root, ref)
    if not sha:
        return empty
    st = status(root)
    _, out, _ = _git(root, ["diff", "--name-status", "--no-renames", "-z", "--relative",
                            "HEAD..." + sha, "--", "."], check=False)
    fields = out.split("\0")
    files = []
    for i in range(0, len(fields) - 1, 2):
        code, path = fields[i].strip(), fields[i + 1]
        if not code or path == ".netloom" or path.startswith(LOCAL_STATE):
            continue
        files.append({"path": path, "state": COMMIT_STATE.get(code[0], "modified")})
    return {"ok": True, "upstream": st.get("upstream", ""), "sha": sha, "ahead": st.get("ahead", 0),
            "behind": st.get("behind", 0), "files": files}


def clone(url, parent, name):
    """Clone a repository into parent/name -> its path (a new project folder)."""
    if not isinstance(url, str) or not URL_RE.fullmatch(url.strip()):
        raise GitError("the address must start with https://, ssh:// or git@host:")
    url = url.strip()
    if name in (None, ""):                 # no name given: the repository's own
        guess = re.sub(r"\.git$", "", url.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1])
        name = guess if NAME_RE.fullmatch(guess or "") else None
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise GitError("give the new folder a name (letters, digits, . _ -)")
    if not parent or not os.path.isdir(parent):
        raise GitError("no project folder to clone into", 500)
    dest = os.path.join(parent, name)
    if os.path.exists(dest):
        raise GitError("a folder named %s already exists there" % name, 409)
    try:
        _run(parent, ["clone", "--", url, dest], timeout=CLONE_TIMEOUT)
    except GitError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return {"ok": True, "path": dest, "name": name}


# ---- HTTP ------------------------------------------------------------------ #

def get(path, qs, root, api):
    one = lambda k: (qs.get(k) or [""])[0]
    if path == "/api/v1/git/status":
        return status(root)
    if path == "/api/v1/git/log":
        return log(root)
    if path == "/api/v1/git/branches":
        return branches(root)
    if path == "/api/v1/git/diff":
        return commit_documents(root, one("rev"), one("file"), api)
    if path == "/api/v1/git/commit":
        return commit_files(root, one("rev"))
    if path == "/api/v1/git/document":
        return document_at(root, one("rev"), one("file"), api)
    if path == "/api/v1/git/remotes":
        return remotes(root)
    if path == "/api/v1/git/incoming":
        return incoming(root)
    raise GitError("unknown git endpoint", 404)


def post(path, body, root):
    if path == "/api/v1/git/auto":
        return set_auto(root, body.get("on"))
    if path == "/api/v1/git/answer":
        return answer(root, body.get("answer"))
    if path == "/api/v1/git/init":
        return init(root)
    if path == "/api/v1/git/stage":
        return stage(root, body.get("paths"))
    if path == "/api/v1/git/unstage":
        return unstage(root, body.get("paths"))
    if path == "/api/v1/git/commit":
        return commit(root, body.get("message"))
    if path == "/api/v1/git/branch":
        return create_branch(root, body.get("name"), body.get("from"))
    if path == "/api/v1/git/restore":
        return restore_commit(root, body.get("rev"))
    if path == "/api/v1/git/checkout":
        return checkout(root, body.get("name"))
    if path == "/api/v1/git/merge":
        return merge_abort(root) if body.get("abort") else merge(root, body.get("name"))
    if path == "/api/v1/git/fetch":
        return fetch(root, body.get("remote"))
    if path == "/api/v1/git/pull":
        return pull(root, body.get("sha"))
    if path == "/api/v1/git/push":
        return push(root, body.get("remote"))
    if path == "/api/v1/git/clone":
        import view_projects
        roots = [r for r in view_projects.pane_roots() if os.path.isdir(r)]
        parent = os.path.dirname(os.path.realpath(root)) if root else (roots[0] if roots else "")
        if roots and not any(os.path.realpath(parent) == os.path.realpath(r)
                             or os.path.realpath(parent).startswith(os.path.realpath(r) + os.sep)
                             for r in roots):
            parent = roots[0]
        out = clone(body.get("url"), parent, body.get("name"))
        view_projects.invalidate()
        return out
    raise GitError("unknown git endpoint", 404)

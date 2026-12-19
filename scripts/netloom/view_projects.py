"""Project pane for the v6 client (/api/v1/projects, /api/v1/project/open).

Projects are folders under the NETLOOM_ROOTS roots (common.netloom_roots) that hold a
.kicad_pro, or KiCad schematic / board files at their top level, found a few
levels deep and cached briefly. Opening one switches the viewer to it
(viewer.project_dir, as "new project" does); only folders this scan found
can be opened, so the request cannot point the viewer anywhere else.

  GET  /api/v1/projects            {current, projects: [{name, path, root, sch, pcb, updated}],
                                    busy: why "new project" is refused now, or null}
  POST /api/v1/project/open        {path}
  POST /api/v1/project/draft       {prompt} -> {name, folder, description, base}
  POST /api/v1/project/new         {name, folder, prompt, mode?} -> {path, name}

A BoardRepo board opened through boardrepo.open_link can be the current project as a
preview: viewer.preview = {"boardrepo": {owner, board, version, license, author},
"return_to": the project open before}. Only a folder inside the BoardRepo cache root is
accepted that way; any other switch ends the preview. See open_preview / close_preview.
"""

import json
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import common  # noqa: E402
import project_new  # noqa: E402
import view_chat  # noqa: E402

MAX_DEPTH = 3
MAX_PROJECTS = 300
MAX_DIRS = 6000           # directories visited per scan (big Documents folders)
CACHE_S = 20.0
SKIP = {"node_modules", "Library", "Applications", "backups", "fab", "reports", "derived",
        "local-parts", "venv", ".venv", "__pycache__", "site-packages", "dist", "build"}
KICAD_EXTS = (".kicad_pro", ".kicad_sch", ".kicad_pcb")
DRAFT_TIMEOUT_S = 90
DRAFT_INSTRUCTION = (
    "Propose a KiCad project for the request below. Answer with one JSON object and "
    'nothing else: {"name": short project name using only letters, digits, - and _, '
    '"folder": folder name, same alphabet, "description": one or two sentences}.\n\n'
    "Request:\n")

CACHE_ROOT = None         # BoardRepo cache folder override (tests); None = boardrepo.root_path()
_CACHE = {"at": 0.0, "roots": None, "projects": []}
_LOCK = threading.Lock()


class ProjectError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _describe(path, root):
    try:
        names = os.listdir(path)
    except OSError:
        return None
    sch = sorted(n for n in names if n.endswith(".kicad_sch"))
    pcb = sorted(n for n in names if n.endswith(".kicad_pcb"))
    if not (sch or pcb or any(n.endswith(".kicad_pro") for n in names)):
        return None
    try:
        updated = max(os.stat(os.path.join(path, n)).st_mtime for n in sch + pcb) if sch or pcb else None
    except OSError:
        updated = None
    return {"name": common.project_label(path), "path": path, "root": root,
            "sch": len(sch), "pcb": len(pcb), "updated": updated}


def pane_roots():
    """NETLOOM_ROOTS for the pane: the temp dir (in the default roots for tool
    inputs) is full of throwaway test projects, so only when named."""
    tmp = os.path.realpath(tempfile.gettempdir())
    named = os.environ.get("NETLOOM_ROOTS", "")
    return [r for r in common.netloom_roots() if r != tmp or tmp in [os.path.realpath(p) for p in named.split(":") if p]]


def scan(roots=None):
    """KiCad project folders under the roots (cached CACHE_S seconds)."""
    roots = roots or pane_roots()
    with _LOCK:
        if _CACHE["roots"] == roots and time.monotonic() - _CACHE["at"] < CACHE_S:
            return list(_CACHE["projects"])
    found, seen, visited = [], set(), 0
    for root in roots:
        if not os.path.isdir(root):
            continue
        stack = [(root, 0)]
        while stack and visited < MAX_DIRS and len(found) < MAX_PROJECTS:
            path, depth = stack.pop()
            visited += 1
            real = os.path.realpath(path)
            if real in seen:
                continue
            seen.add(real)
            info = _describe(real, root)
            if info:
                found.append(info)
                continue            # a project's own subfolders are its business
            if depth >= MAX_DEPTH:
                continue
            try:
                kids = sorted(os.scandir(real), key=lambda e: e.name, reverse=True)
            except OSError:
                continue
            for e in kids:
                if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name not in SKIP:
                    stack.append((e.path, depth + 1))
    found.sort(key=lambda p: (-(p["updated"] or 0), p["name"].lower()))
    with _LOCK:
        _CACHE.update(at=time.monotonic(), roots=roots, projects=found)
    return list(found)


def listing(current, preview=None):
    current = os.path.realpath(current) if current else ""
    projects = scan()
    if current and not any(p["path"] == current for p in projects):
        here = _describe(current, os.path.dirname(current))   # outside the roots: still shown
        if here:
            # delete only takes projects under the roots: the pane shows no button for this one
            projects.insert(0, dict(here, outside=True))
    # busy is read per request (not from the scan cache): what POST /project/new would answer
    # roots: the folders a clone may go into (what clone_cached accepts), realpaths in order
    roots = [r for r in common.netloom_roots() if os.path.isdir(r)]
    return dict({"ok": True, "current": current, "projects": projects, "busy": busy_reason(current),
                 "roots": roots}, **preview_fields(preview))


def open_project(viewer, body):
    path = body.get("path")
    if not isinstance(path, str) or not path:
        raise ProjectError(400, "path missing")
    real = os.path.realpath(path)
    _refuse_unallowable(real)
    if not any(p["path"] == real for p in scan()):
        raise ProjectError(404, "not a project under NETLOOM_ROOTS")
    if viewer is None:
        raise ProjectError(503, "no viewer")
    return _switch(viewer, real)


TRASH_DIR = ".netloom-trash"     # per root; a dot folder, so the scan never lists it


def delete_project(viewer, body):
    """POST /api/v1/project/delete {path, name}: move a project folder into
    <root>/.netloom-trash/<folder>-<time>. Nothing is erased: the folder can be
    moved back by hand. `name` must repeat the project's name. A project with a
    running agent turn or board run is refused; deleting the open project opens
    the most recently changed other one, and the only project cannot go."""
    path, name = body.get("path"), body.get("name")
    if not isinstance(path, str) or not path:
        raise ProjectError(400, "path missing")
    real = os.path.realpath(path)
    invalidate()                                  # decide on what is on disk now
    projects = scan()
    hit = next((p for p in projects if p["path"] == real), None)
    if hit is None:
        raise ProjectError(404, "not a project under NETLOOM_ROOTS")
    if name != hit["name"]:
        raise ProjectError(400, "the name does not match: nothing was deleted")
    root = os.path.realpath(hit["root"])
    if real == root or os.path.dirname(real) == real or not real.startswith(root + os.sep):
        raise ProjectError(400, "%s is a projects folder itself and is not deleted" % real)
    reason = busy_reason(real)
    if reason:
        raise ProjectError(409, reason)
    current = os.path.realpath(viewer.project_dir) if viewer is not None and viewer.project_dir else ""
    is_open = current == real or current.startswith(real + os.sep)
    others = [p for p in projects if p["path"] != real]
    if is_open:
        if viewer is None or not others:
            raise ProjectError(409, "%s is open and the only project: create or open "
                                    "another one first" % hit["name"])
    trash = os.path.join(root, TRASH_DIR)
    dest = os.path.join(trash, "%s-%s" % (os.path.basename(real), time.strftime("%Y%m%d-%H%M%S")))
    base, n = dest, 1
    while os.path.exists(dest):
        n += 1
        dest = "%s-%d" % (base, n)
    opened = None
    if is_open:                                   # leave the folder before it moves
        opened = _switch(viewer, others[0]["path"])
    try:
        os.makedirs(trash, exist_ok=True)
        os.rename(real, dest)
    except OSError as exc:
        if opened is not None:
            _switch(viewer, real)
        raise ProjectError(500, "could not move %s to the trash: %s" % (real, str(exc)[:200]))
    invalidate()
    return {"ok": True, "name": hit["name"], "trash": dest,
            "opened": opened["path"] if opened else None}


def _refuse_unallowable(real):
    """A project that cannot become an extra NETLOOM_ROOTS entry is not opened."""
    reason = common.check_project_root(real)
    if reason:
        raise ProjectError(400, "cannot open %s: %s" % (real, reason))


def _in_cache(real):
    """True if the realpath `real` lies strictly inside the realpath of the BoardRepo cache."""
    import boardrepo
    cache = os.path.realpath(boardrepo.root_path(CACHE_ROOT))
    return real != cache and real.startswith(cache + os.sep)


def preview_fields(preview):
    """The preview / boardrepo fields of the project responses."""
    if not preview:
        return {"preview": False}
    return {"preview": True, "boardrepo": dict(preview["boardrepo"])}


PREVIEW_READONLY = "This board is a read-only preview; clone it to edit."
# POST routes (/api/v1 and legacy) that stay open while a preview is on: they leave the preview,
# or never write into the project (settings, move/cleanup/sync previews, checks, temp-dir exports).
PREVIEW_POST_OK = frozenset((
    "/api/v1/settings", "/api/v1/settings/test", "/api/v1/presence", "/api/v1/calc",
    "/api/v1/boardrepo/preview-open", "/api/v1/boardrepo/preview-close", "/api/v1/boardrepo/cache-clear",
    "/api/v1/boardrepo/clone", "/api/v1/boardrepo/clone-cached", "/api/v1/project/open", "/api/v1/project/draft", "/api/v1/project/new",
    "/api/v1/sch/preview-move", "/api/v1/sch/preview-auto-connect", "/api/v1/sch/preview-cleanup",
    "/api/v1/pcb/create-preview", "/api/v1/pcb/sync-preview", "/api/v1/sch/erc", "/api/v1/pcb/drc",
    "/api/v1/pcb/return-path",
    "/api/v1/pcb/export3d", "/api/v1/pcb/export-render",
    # the agent chat: every turn in a preview is forced read-only (netloom.start_agent_turn);
    # the routes that apply or undo edits (ghost, rewind, plan, switch-version, run) stay refused
    "/api/v1/chat/send", "/api/v1/chat/stop", "/api/v1/chat/dequeue", "/api/v1/chat/resume",
    "/api/v1/chat/answer", "/api/v1/chat/decline-project", "/api/v1/chat/attach",
    "/api/v1/chat/thread", "/api/v1/chat/summarize", "/api/v1/chat/rename",
    "/api/v1/chat/archive", "/api/v1/chat/delete"))


def preview_refusal(viewer, path):
    """The 409 body for a POST to `path` while the viewer's project is a preview, else None.
    Deny by default: only the routes in PREVIEW_POST_OK pass."""
    if viewer is None or not getattr(viewer, "preview", None) or path in PREVIEW_POST_OK:
        return None
    return {"ok": False, "code": "preview_readonly", "message": PREVIEW_READONLY, "reason": PREVIEW_READONLY}


def is_preview_dir(project_dir):
    """True if a turn on `project_dir` runs inside the BoardRepo cache (so it must stay read-only)."""
    return bool(project_dir) and _in_cache(os.path.realpath(project_dir))


def _switch(viewer, real, preview=None):
    """Point the viewer at a project folder the caller has already validated.

    Ends preview mode, unless `preview` ({"boardrepo": ..., "return_to": ...}) enters it:
    then the folder must be inside the BoardRepo cache. A cache folder is refused otherwise."""
    real = os.path.realpath(real)
    if preview is not None:
        if not _in_cache(real):
            raise ProjectError(400, "a preview must be a folder inside the BoardRepo cache")
    elif _in_cache(real):
        raise ProjectError(400, "the BoardRepo cache can only be opened as a preview")
    _refuse_unallowable(real)
    netloom_legacy.adopt_project(real)           # .eda-* files from before the rename
    viewer.project_dir = real
    viewer.preview = preview
    viewer._done.clear()        # rebuild renders / status for the new project
    return {"ok": True, "path": real, "name": common.project_label(real)}


_PREVIEW_STATUS = {"invalid_link": 400, "bad_url": 400, "web_disabled": 403, "not_found": 404}


def open_preview(viewer, body):
    """Open a BoardRepo link through the cached downloader as the viewer's preview project.

    -> (status, body); an error body is {ok: False, code, message}. A failure changes nothing."""
    import boardrepo
    import settings_store

    def fail(status, code, message):
        return status, {"ok": False, "code": code, "message": message, "reason": message}

    if viewer is None:
        return fail(503, "no_viewer", "no viewer")
    link = body.get("link")
    if not isinstance(link, str) or not link.strip():
        return fail(400, "invalid_link", "link missing")
    if not settings_store.web()["enabled"]:
        return fail(403, "web_disabled",
                    "web access is off; turn it on in the settings to open a BoardRepo board")
    res = boardrepo.open_link(link, cache_root=CACHE_ROOT)
    if not res.get("ok"):
        code = res.get("code") or "network"
        return fail(_PREVIEW_STATUS.get(code, 502), code, res.get("message") or "could not open the board")
    meta = res.get("metadata") or {}
    shown = {k: str(meta.get(k) or "") for k in ("owner", "board", "version", "license", "author")}
    before = getattr(viewer, "preview", None)
    return_to = before["return_to"] if before else viewer.project_dir
    try:
        out = _switch(viewer, res["path"], {"boardrepo": shown, "return_to": return_to})
    except ProjectError as exc:
        return fail(500, "open_failed", str(exc))
    return 200, dict(out, **shown)


_CLONE_CACHED_STATUS = {"invalid_link": 400, "not_cached": 404, "root_refused": 403, "name_taken": 409,
                        "busy": 409, "no_viewer": 503}


def clone_cached(viewer, body):
    """Clone a cached BoardRepo board (body: link?, name?, root?, git?) into <root>/<name>
    and open it as the current, editable project. Never uses the network.

    -> (status, body); an error body is {ok: False, code, message}. A failure leaves no folder."""
    import boardrepo

    def fail(code, message, status=None):
        return (status or _CLONE_CACHED_STATUS.get(code, 500)), {
            "ok": False, "code": code, "message": message, "reason": message}

    if viewer is None:
        return fail("no_viewer", "no viewer")
    link = body.get("link")
    if link is None:
        preview = getattr(viewer, "preview", None)
        shown = preview["boardrepo"] if preview else None
        if not shown:
            return fail("invalid_link", "link missing and no board is open as a preview")
        owner, board, version = shown["owner"], shown["board"], shown["version"]
    else:
        parsed = boardrepo.parse_link(link)
        if not parsed["ok"]:
            return fail("invalid_link", parsed["message"])
        owner, board, version = parsed["owner"], parsed["board"], parsed["version"]
    git = body.get("git", True)
    if not isinstance(git, bool):
        return fail("invalid_request", "git must be true or false", 400)
    root = body.get("root")
    if root is None:
        try:
            root = _base()
        except ProjectError as exc:
            return fail("root_refused", str(exc))
    allowed = set(common.netloom_roots())
    real = os.path.realpath(os.path.expanduser(root)) if isinstance(root, str) and root else ""
    if real not in allowed or not os.path.isdir(real):
        return fail("root_refused", "root must be an existing folder listed in NETLOOM_ROOTS")
    busy = busy_reason(viewer.project_dir)
    if busy:
        return fail("busy", busy)
    res = boardrepo.clone_cached(owner, board, version, body.get("name"), real, git, CACHE_ROOT)
    if not res.get("ok"):
        return fail(res["code"], res["message"])
    try:
        out = _switch(viewer, res["path"])
    except ProjectError as exc:
        shutil.rmtree(res["path"], ignore_errors=True)  # the open project stays as it was
        return fail("open_failed", str(exc))
    invalidate()
    return 200, dict(out, **{k: res[k] for k in ("owner", "board", "version", "license", "author")})


def close_preview(viewer):
    """Back to the project open before the preview (or to none). A no-op without a preview."""
    preview = getattr(viewer, "preview", None) if viewer is not None else None
    if not preview:
        return {"ok": True, "closed": False, "path": viewer.project_dir if viewer is not None else ""}
    back = preview["return_to"]
    if back and os.path.isdir(back):
        _switch(viewer, back)
    else:
        viewer.project_dir = back = ""
        viewer.preview = None
        viewer._done.clear()
    return {"ok": True, "closed": True, "path": back}


def clear_cache(viewer):
    """Empty the BoardRepo cache, closing a previewed cached board first."""
    import boardrepo
    closed = False
    preview = getattr(viewer, "preview", None) if viewer is not None else None
    if preview and _in_cache(os.path.realpath(viewer.project_dir)):
        close_preview(viewer)
        closed = True
    res = boardrepo.clear_cache(CACHE_ROOT)
    if not res.get("ok"):
        raise ProjectError(500, res.get("message") or "could not empty the cache")
    return {"ok": True, "files": res["files"], "bytes": res["bytes"], "closed_preview": closed}


def invalidate():
    with _LOCK:
        _CACHE["at"] = 0.0


# ---- new project from the welcome prompt ---------------------------------- #

def _prompt(body):
    text = body.get("prompt")
    text = text.strip() if isinstance(text, str) else ""
    if not text:
        raise ProjectError(400, "prompt missing")
    if len(text) > view_chat.TEXT_MAX:
        raise ProjectError(413, "prompt over 8 KB")
    return text


def _base():
    for root in pane_roots():
        if os.path.isdir(root):
            return os.path.realpath(root)
    raise ProjectError(409, "no existing NETLOOM_ROOTS location to create a project in")


def _complete(prompt):
    """One light LLM call on the chat's backend -> answer text. Tests replace this."""
    import agent_core
    import settings_store
    if settings_store.agent().get("harness") == "claude":
        import agent_claude
        exe = agent_claude.cli()
        if not exe:
            raise ProjectError(503, "Claude Code harness selected, but the claude CLI was not found")
        argv = [exe, "-p", "--tools", "", "--setting-sources", "", "--no-session-persistence"]
        if agent_claude.model_setting():
            argv += ["--model", agent_claude.model_setting()]
        try:
            proc = subprocess.run(argv, input=prompt, capture_output=True, text=True,
                                  timeout=DRAFT_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ProjectError(502, "Claude Code call failed: %s" % str(exc)[:120])
        if proc.returncode != 0:
            raise ProjectError(502, "Claude Code call failed: %s" % (proc.stderr or proc.stdout).strip()[-120:])
        return proc.stdout
    if agent_core.llm_config() is None:
        raise ProjectError(503, "no LLM backend configured: set a key in the settings")
    try:
        message = agent_core.chat_complete([{"role": "user", "content": prompt}], [])
    except agent_core.AgentError as exc:
        raise ProjectError(502, str(exc)[:200])
    return str(message.get("content") or "")


def _slug(value):
    text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9_-]+", "-", text)
    return re.sub(r"-{2,}", "-", text).strip("-_")[:64].strip("-_")


def draft(body):
    """Prompt -> {name, folder, description, base}; writes nothing."""
    text = _prompt(body)
    base = _base()
    _refuse_unallowable(base)
    try:
        answer = str(_complete(DRAFT_INSTRUCTION + text))
    except ProjectError:
        raise
    except Exception as exc:                    # any backend failure ends as a readable 502
        raise ProjectError(502, "LLM call failed: %s" % str(exc)[:200])
    start, end = answer.find("{"), answer.rfind("}")
    try:
        data = json.loads(answer[start:end + 1]) if 0 <= start < end else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("name"), str):
        raise ProjectError(502, "the LLM answer could not be read as a project proposal")
    name = _slug(data["name"]) or "new-project"
    folder = _slug(data["folder"]) if isinstance(data.get("folder"), str) else ""
    desc = data.get("description")
    return {"ok": True, "name": name, "folder": folder or name,
            "description": desc.strip()[:500] if isinstance(desc, str) else "", "base": base}


def busy_reason(project_dir):
    """Why a new project cannot be started while this one is open (None when free)."""
    if not project_dir:
        return None
    ev = view_chat._ev()
    label = common.project_label(project_dir)
    if ev.agent_project_busy(project_dir):
        return "an agent turn is running in %s; wait for it to finish or stop it" % label
    run = ev.read_json(os.path.join(ev.state_path(project_dir, "workflow"), "run.json"))
    if isinstance(run, dict) and run.get("status") in ("running", "waiting"):
        return ("a board run is %s in %s; wait for it to finish or stop it"
                % (run["status"], label))
    return None


def _refuse_if_busy(project_dir):
    """Opening another project must not cut off or redirect work in the open one."""
    reason = busy_reason(project_dir)
    if reason:
        raise ProjectError(409, reason)


def card_problem(name, folder):
    """The card's validation message for a name and folder, "" when both are fine."""
    if not isinstance(name, str) or not project_new.NAME_RE.fullmatch(name) or ".." in name:
        return "bad name: use letters, digits, . _ - (up to 64)"
    if (not isinstance(folder, str) or not folder or folder.startswith(".") or ".." in folder
            or "/" in folder or "\\" in folder or os.path.isabs(folder)):
        return "bad folder: one plain folder name, no path"
    return ""


def create_project(viewer, body):
    """Create <base>/<folder> with design files, open it, send the prompt as its first message."""
    text = _prompt(body)
    name, folder = body.get("name"), body.get("folder")
    problem = card_problem(name, folder)
    if problem:
        raise ProjectError(400, problem)
    proposal = body.get("proposal")
    if proposal is not None:          # accepting the agent's proposal: it must still be open
        if viewer is None or not view_chat.proposal_open(viewer.project_dir, proposal,
                                                         body.get("channel")):
            raise ProjectError(409, "that project proposal is no longer open")
    if viewer is None:
        raise ProjectError(503, "no viewer")
    _refuse_if_busy(viewer.project_dir)
    base = _base()
    target = os.path.join(base, folder)
    if os.path.dirname(os.path.realpath(target)) != base:
        raise ProjectError(400, "folder resolves outside the project location")
    existed = os.path.isdir(target)
    if os.path.lexists(target) and not existed:
        raise ProjectError(400, "folder exists and is not a directory")
    if existed and os.listdir(target):
        raise ProjectError(409, "folder already exists and is not empty")
    desc = body.get("description")
    desc = desc.strip()[:500] if isinstance(desc, str) else ""   # context for the agent: never the message
    mode = body.get("mode")
    if mode not in ("agent", "hermes"):
        mode = "agent"
    if mode == "agent" and not view_chat.agent_available()[0]:
        mode = "hermes"                          # what the server can offer
    try:
        os.makedirs(target, exist_ok=True)
        project_new.create(target, name=name)
        if desc:       # the agent's project context reads it; the prompt stays the message
            with open(os.path.join(target, "DESIGN-STATE.md"), "w", encoding="utf-8") as fh:
                fh.write("# DESIGN-STATE\n\nSTAGE: 0 Setup\n\nDESCRIPTION: %s\n"
                         % " ".join(desc.split()))
        view_chat.send(target, {"text": text, "mode": mode})
    except (OSError, ValueError, view_chat.ChatError) as exc:
        shutil.rmtree(target, ignore_errors=True)       # it held nothing before this request
        if existed:
            os.makedirs(target, exist_ok=True)
        raise ProjectError(getattr(exc, "code", 500), "could not create the project: %s" % str(exc)[:160])
    invalidate()                                 # the scan cache must not hide it
    if proposal is not None:
        view_chat.proposal_close(viewer.project_dir, proposal, body.get("channel"))
    # The folder was validated above and now holds the project, with the agent already
    # running: switch to it directly. open_project would look it up in scan(), which stops
    # at MAX_DIRS / MAX_PROJECTS and would answer 404 for a project that exists.
    return dict(_switch(viewer, os.path.realpath(target)), name=name, description=desc)


_CLONE_STATUS = {"bad_url": 400, "web_off": 403}


def clone_boardrepo(viewer, body):
    """Clone a BoardRepo board into a new folder under the project location and open it.

    The preview scratch copy named by body["preview_id"] (in the project open *before* the
    switch) is discarded; a missing or unknown id is not an error."""
    import boardrepo
    if viewer is None:
        raise ProjectError(503, "no viewer")
    _refuse_if_busy(viewer.project_dir)
    previous = viewer.project_dir
    res = boardrepo.clone(body.get("url"), _base())
    if not res.get("ok"):
        err = res.get("error", {})
        raise ProjectError(_CLONE_STATUS.get(err.get("code"), 502),
                           err.get("message") or "could not clone the board")
    path = os.path.realpath(res["data"]["path"])
    try:
        out = _switch(viewer, path)
    except ProjectError:
        shutil.rmtree(path, ignore_errors=True)         # the open project stays as it was
        raise
    invalidate()
    if previous and isinstance(body.get("preview_id"), str):
        boardrepo.discard(previous, body["preview_id"])
    data = res["data"]
    return dict(out, name=data["name"], version=data["version"], author=data["author"],
                license=data["license"], source_url=data["source_url"],
                title_block=data["title_block"])

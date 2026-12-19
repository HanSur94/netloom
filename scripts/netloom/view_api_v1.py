"""/api/v1 and /v6 for netloom (docs/design/netloom-v6-architecture.md).

The first piece of the netloom split: the v1 routes live here (plus
view_commands / view_parts / view_sim) and the Handler only dispatches to
`handle(handler, project_dir)` / `handle_post(...)`. Documents come from
netloomcore and are cached by file stat; changes are pushed over SSE.

  GET  /api/v1/project                 design files + revisions
  GET  /api/v1/sch?file=REL            resolved schematic document
  GET  /api/v1/pcb?file=REL            resolved board document (+ ratsnest)
  POST /api/v1/{sch,pcb}/commands      {file, actor?, client?, commands: [...]}
  POST /api/v1/sch/erc, /pcb/drc       {file} -> kicad-cli violations with positions
  POST /api/v1/pcb/return-path         {file} -> return-path plane-split findings (return_path.py --json)
                                       (the board DRC adds --schematic-parity)
  POST /api/v1/sch/review          {file?, llm?} -> review findings; /review/dismiss stores a
                                       dismissal in .netloom/review.json (view_review.py)
  POST /api/v1/sch/preview-move        {file, uuids, dx, dy} -> wires / junctions a drag would leave
  POST /api/v1/sch/preview-auto-connect {file, uuids} -> {proposals, reason}: pin pairs of the selected parts
                                         that auto-connect would join (kind wire | label | power); read-only
                                         apply with the /sch/commands op {op:"auto-connect", uuids, ids}
  POST /api/v1/sch/preview-cleanup {file} -> {groups, merges, count}: removable junk by category (dangling
                                         wires, labels used once, stray no-connects, unconnected power
                                         symbols) and collinear wire pieces that can be joined; read-only
                                         apply with the /sch/commands op {op:"cleanup", uuids, merge}
                                         (ids from this preview; one undo entry, refused as a whole otherwise)
  POST /api/v1/pcb/sync-preview        {file, delete_extra?, replace?} -> what Update PCB would change
  POST /api/v1/pcb/create-preview      {file?: SCH} -> {target, changes, nets, skipped:[{ref, reason}]}: the board
                                         <project>.kicad_pcb a schematic without one would get; writes nothing
  POST /api/v1/pcb/create              {file?: SCH, actor?} -> the same, written (409 when the board exists); one
                                         undo entry - a pcb/commands undo / redo removes / restores the file
  GET  /api/v1/fp/search?q=&lib=&filters=&pins=   footprint library search (CvPcb-style filters)
  GET  /api/v1/fp/libs                 footprint library nicknames
  GET  /api/v1/fp/footprint?id=        one library footprint (pads, graphics) at the origin
  GET  /api/v1/legacy/sch/svg?path=REL  SVG of a legacy KiCad 5 .sch (kicad-cli, temp folder); project info names it in `legacy_schematic`
  POST /api/v1/legacy/sch/open         {path} start KiCad's Schematic Editor on it (local viewer only, never guests)
  GET  /api/v1/sch/netlist?file=REL&format=F  netlist download (kicad-cli, any kicad_netlist format; temp folder, no project write)
  GET  /api/v1/pcb/3d?file=REL         binary glTF of the board (kicad-cli, cached)
  POST /api/v1/calc                    {kind: trace-width|trace-current|impedance|via-current, ...inputs} -> the
                                         calculator JSON (calc.run, as the calc.* agent tools); 400 {ok:false, error} on bad input
  POST /api/v1/boardrepo/search        {query} -> {ok, code, message, hits:[{link, owner, board, ...}]} (boardrepo.search;
                                         needs web access on; no project needed; failures keep the same envelope)
  POST /api/v1/boardrepo/preview       {url} -> read-only preview of a BoardRepo board (boardrepo.py; needs web
                                         access on; scratch copy under .netloom/boardrepo, nothing joins the project)
  POST /api/v1/boardrepo/preview-open  {link} -> opens the cached board (boardrepo.open_link) as the current project in
                                         preview mode: {ok, path, owner, board, version, license, author}; errors {ok:false, code, message}
  POST /api/v1/boardrepo/preview-close back to the project open before the preview -> {ok, closed, path}
  POST /api/v1/boardrepo/cache-clear   empties the BoardRepo cache (closing a cached preview first) -> {ok, files, bytes, closed_preview}
  POST /api/v1/boardrepo/clone-cached  {link?, name?, root?, git?} -> copies a cached board (never the network; link
                                         defaults to the open preview's board) into a free <root>/<name> under NETLOOM_ROOTS,
                                         with boardrepo.json and (git, default true) one commit; opens it as the current
                                         editable project; errors {ok:false, code: not_cached|root_refused|name_taken|
                                         git_identity_missing|git_failed|write_failed}
  POST /api/v1/boardrepo/clone         {url, preview_id?} -> new git-backed project folder under the first NETLOOM_ROOTS
                                         root, opened like project/new; needs web access on; discards that preview
  POST /api/v1/boardrepo/discard       {preview_id} -> deletes that preview's scratch copy
  GET  /api/v1/boardrepo/3d?id=ID&file=REL  binary glTF of a previewed board (same kicad-cli export as /pcb/3d)
  GET  /api/v1/pcb/3d-info?file=REL    footprints without a 3D body (and why)
  POST /api/v1/pcb/export3d            {file, format: step|vrml} -> job; GET .../export3d/ID[/download] (view_export)
  POST /api/v1/pcb/export-handoff      {file: .kicad_pro|.kicad_sch|.kicad_pcb} -> job; GET .../export-handoff/ID[/download]
       (view_export; <design>-handoff.zip: KiCad project, fab data, netlists, README; the job has `warnings`)
  POST /api/v1/pcb/export-render       {file: .kicad_sch|.kicad_pcb, format: pdf|svg, layers?} -> job;
       GET .../export-render/ID[/download]  (view_export; a board SVG or multi-sheet schematic SVG is a zip)
  POST /api/v1/pcb/outline/...         preset | dxf-preview | dxf-import | grow (view_outline)
  POST /api/v1/pcb/autoplace           {file?, only?, side?, effort?, ...} (view_outline.autoplace)
  POST /api/v1/pcb/stitch-vias         {file?, net?, mode?, pitch?, inset?, actor?, client?} -> design.stitch-vias:
                                       {ok, vias_added, dropped, violations, note, document}; 409 when it refuses
  GET/POST /api/v1/pcb/autoroute...    presets, job state, start | stop | keep | discard (view_autoroute)
  GET  /api/v1/pcb/setup?file=REL      rules, net classes, layers, stackup, mask, fab presets
  POST /api/v1/pcb/setup               {file?, patch} -> writes it (board_setup.py)
  POST /api/v1/fab/start               {house: jlcpcb, file?} -> job; GET /api/v1/fab/ID[/file?name=|/zip] (view_fab)
  GET  /api/v1/fab/<id>/layers         the job's Gerber/drill layers as cached SVGs + board-mm bounds (view_fab)
  POST /api/v1/prices, /prices/manual  LCSC price ladders (cached in .netloom/prices.json), manual prices (view_prices)
  GET  /api/v1/lib/search?q=           KiCad symbol library search
  GET  /api/v1/lib/symbol?lib_id=      resolved symbol at the origin (place ghost)
  GET  /api/v1/parts/search, POST /api/v1/parts/import   (view_parts)
  GET  /api/v1/parts/model?lcsc=C7593 | ?fp=Lib:Name -> the part's 3D body as model/vrml (.wrl)
  GET  /api/v1/share                   state of the LAN share (url, PIN and link per role, guests); host only
  POST /api/v1/share/start {role, hours, network lan|tailnet} | stop | access {role} | kick {name}   host only
                                         (share.py has the guest listener: PIN or link, roles view / comment / edit;
                                         network "tailnet" serves HTTPS on the Tailscale name; GET reports tailnet)
  GET  /api/v1/history?file=REL        versions of a design file, newest first ({timestamp, author user|agent,
                                         thread, summary}); every save records one, the last 50 are kept
  GET  /api/v1/history/version?file=REL&ts=STAMP   that version as a document (read-only preview / diff)
  POST /api/v1/history/restore {file, ts}          make it the file again (a new version; undo stops there)
  GET  /api/v1/autosave                drafts of unsaved work newer than their saved file (crash recovery)
  GET  /api/v1/autosave/draft?kind=&name=          one draft with its data
  POST /api/v1/autosave {kind, name, data, file?, summary?}   store a draft; POST /api/v1/autosave/clear {kind, name}
  GET  /api/v1/git/status | log | branches         the project folder's git state
  GET  /api/v1/git/remotes                         {remotes, current}: configured remotes + the one in use
  GET  /api/v1/git/incoming                        {upstream, sha, ahead, behind, files}: what the upstream has that HEAD lacks
  GET  /api/v1/git/diff?rev=SHA&file=REL           documents of a design file at a commit and at its parent
  GET  /api/v1/git/commit?rev=SHA                  files a commit changed (added|modified|deleted) + its first parent
  GET  /api/v1/git/document?rev=REV&file=REL       a schematic or board at a commit (empty when absent); REV = hex or HEAD, plus ^
  POST /api/v1/git/init | stage {paths} | unstage {paths} | commit {message} | branch {name} |
       checkout {name} | merge {name | abort} | clone {url, name} |
       fetch {remote?} | push {remote?} | pull {sha}   (push is never forced and sets the upstream of a new branch;
       pull merges exactly the fetched upstream commit sha or an ancestor of it, conflicts as merge)
  POST /api/v1/import/foreign {path | files:[{name, data}]} -> {project_dir, report}: EAGLE / Altium / EasyEDA
                                         design converted by KiCad into <name>-kicad/ next to the source
  POST /api/v1/parts/archive/stage {name, data(base64)} -> {id, symbols, footprints, models, warnings}: unpack a
                                         part file (.zip, .kicad_sym, .kicad_mod, legacy .lib/.mod, .step/.wrl) for
                                         review; nothing is added yet
  POST /api/v1/parts/archive/commit {id, choice:{symbols, footprints, models, overwrite}} -> added names
  POST /api/v1/parts/archive/discard {id}
  /api/v1/parts/gen/* (view_partgen), /api/v1/libedit/* (view_libedit: symbol and footprint editor)
  GET/POST /api/v1/sim/...                               (view_sim)
  POST /api/v1/presence                {actor, file, at?, note?} agent cursor
  GET  /api/v1/events                  SSE: hello, doc-changed, files-changed, presence, chat, autoroute, ping
  GET  /api/v1/chat, POST /api/v1/chat/*  agent chat, incl. POST /api/v1/chat/stop (view_chat.py)
  GET  /api/v1/projects, POST /api/v1/project/open, /project/draft, /project/new  project pane (view_projects.py)
  POST /api/v1/project/delete {path, name}  move a project folder into <root>/.netloom-trash (nothing is erased)
  GET/POST /api/v1/diagrams            list / create docs/diagrams/*.mmd {name, source} (view_diagrams.py)
  GET  /api/v1/diagrams/file?file=REL  one diagram's source
  POST /api/v1/diagrams/save           {file, source} overwrite an existing diagram
  GET/POST /api/v1/assembly...         several boards placed in 3D and joined by cables (view_assembly.py), incl.
                                       POST /api/v1/assembly/enclosure {file}: the enclosure plan,
                                       POST /api/v1/assembly/enclosure/export {file, format: step|stl|glb}: a job
                                       that builds it as a CAD file (GET .../export/<id>[/download])
  GET  /api/v1/search?q=               refs, values, fields, nets, labels in all files
  GET  /, /assets/..., /v6/...         the built web client (web/dist)
  GET  /api/v1/build                   is web/dist current? {stale, missing, message, ...}
"""

import glob
import hashlib
import json
import math
import mimetypes
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common  # noqa: E402
import kicad_netlist  # noqa: E402
import edit_session  # noqa: E402
import view_commands  # noqa: E402
import view_legacy_sch  # noqa: E402
import board_rules  # noqa: E402
import board_sync  # noqa: E402
import web_build  # noqa: E402
from netloomcore import footprints, library  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402
from netloomcore.board import document as pcb_document  # noqa: E402
from netloomcore.schematic import document as sch_document  # noqa: E402

V6_DIST = os.environ.get("NETLOOM_V6_DIST") or os.path.join(REPO, "web", "dist")
DESIGN_EXTS = (".kicad_sch", ".kicad_pcb")
SKIP_DIRS = {".git", ".netloom", "node_modules", "fab", "reports",
             "backups", "derived", "local-parts"}
EVENT_POLL_S = 0.5
FILES_POLL_S = 1.0       # the whole-tree scan for files-changed is slower than the doc scan
EVENT_PING_S = 15.0
MAX_SCAN = 400
BODY_CAP = 256 * 1024
SCH_BODY_CAP = 8 * 1024 * 1024   # schematic commands may carry an embedded PNG (≤ 5 MiB, base64)
PRESENCE_TTL_S = 20.0
ACTOR_WINDOW_S = 15.0
GLB_CACHE = os.path.join(os.path.expanduser("~"), ".netloom", "glb")

_CACHE = {}                    # (kind, realpath) -> (stat key, document)
_CACHE_LOCK = threading.Lock()
# ponytail: one process-wide lock for board writes and refills; per-file locks
# if concurrent boards ever matter (refill holds it ~1 s while kicad-cli runs).
_BOARD_LOCK = threading.Lock()
_PRESENCE = {}                 # actor -> {actor, file, at, note, ts}
_WRITERS = {}                  # rel file -> {actor, client, thread?, ts} of the last registered write
_STATE_LOCK = threading.Lock()
_STATE_VERSION = [0]


def find_tool(name):
    """common.<name>() without its exit-on-missing (the server must stay up)."""
    try:
        return getattr(common, name)()
    except SystemExit:
        return None


class ApiError(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code
        self.reason = reason


# ---- project files -------------------------------------------------------- #

def design_files(root):
    """Project-relative design files (sorted), skipping tool/backup dirs."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames
                             if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.endswith(DESIGN_EXTS) and not name.startswith(("~", "_autosave")):
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                out.append(rel.replace(os.sep, "/"))
                if len(out) >= MAX_SCAN:
                    return out
    return out


def default_file(root, ext):
    """The root sheet / board: <project><ext> next to a .kicad_pro, else
    the first such file found."""
    for name in sorted(os.listdir(root)):
        if name.endswith(".kicad_pro"):
            rel = name[:-len(".kicad_pro")] + ext
            if os.path.isfile(os.path.join(root, rel)):
                return rel
    files = [f for f in design_files(root) if f.endswith(ext)]
    if not files:
        raise ApiError(404, "no %s file in project" % ext)
    return files[0]


def _stat_key(path):
    st = os.stat(path)
    return (st.st_mtime_ns, st.st_size)


def resolve_rel(root, rel, ext):
    """Validated project-relative path -> absolute path inside root."""
    if not isinstance(rel, str) or not rel or len(rel) > 512 or not rel.endswith(ext):
        raise ApiError(400, "bad file")
    if rel.startswith(("/", "~")) or "\\" in rel or any(
            part in ("", ".", "..") for part in rel.split("/")):
        raise ApiError(400, "file must be project-relative")
    real_root = os.path.realpath(root)
    path = os.path.realpath(os.path.join(real_root, rel))
    if not path.startswith(real_root + os.sep):
        raise ApiError(400, "file outside project")
    if not os.path.isfile(path):
        raise ApiError(404, "no such file")
    return path


_LOADERS = {"sch": (".kicad_sch", sch_document.load_document),
            "pcb": (".kicad_pcb", pcb_document.load_document)}


def document(root, kind, rel):
    ext, loader = _LOADERS[kind]
    rel = rel or default_file(root, ext)
    path = resolve_rel(root, rel, ext)
    key = _stat_key(path)
    if kind == "pcb":                  # its rules come from the project and rule files
        key += tuple(sorted((n, os.stat(os.path.join(root, n)).st_mtime_ns)
                            for n in os.listdir(root) if n.endswith((".kicad_pro", ".kicad_dru"))))
        sch = os.path.splitext(path)[0] + ".kicad_sch"     # its section list comes from the sibling
        key += (_stat_key(sch) if os.path.isfile(sch) else None,)
    with _CACHE_LOCK:
        hit = _CACHE.get((kind, path))
        if hit and hit[0] == key:
            return hit[1]
    try:
        doc, _ = loader(path)
    except (ValueError, UnicodeDecodeError, KeyError, IndexError) as exc:
        raise ApiError(422, "cannot read %s: %s" % (rel, str(exc)[:160]))
    doc["file"] = rel
    if kind == "pcb":
        try:
            board_rules.attach(root, doc)
        except Exception:  # a broken rules file must not kill the doc API
            doc["rules"] = None
        import agent_board
        doc["sections"] = [s["name"] for s in agent_board._schematic_sections(path)]
    with _CACHE_LOCK:
        _CACHE[(kind, path)] = (key, doc)
    return doc


# kept for callers/tests of phase 1
def schematic_document(root, rel):
    return document(root, "sch", rel)


def cloned_from(root):
    """{text, url} from the project's boardrepo.json ("Cloned from owner/board v1" + the BoardRepo
    page), or None when the file is missing, malformed or incomplete. Read on every call."""
    try:
        with open(os.path.join(root, "boardrepo.json"), encoding="utf-8") as fh:
            rec = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    owner, board, ver, url = (rec.get(k) for k in ("owner", "board", "version", "upstream"))
    if not all(isinstance(v, str) and v.strip() for v in (owner, board, ver, url)):
        return None
    if not url.startswith(("https://", "http://")):
        return None
    ver = ver.strip()
    if not ver.startswith(("v", "V")):
        ver = "v" + ver
    return {"text": "Cloned from %s/%s %s" % (owner, board, ver), "url": url}


def project_info(root, preview=None):
    import view_projects
    files = []
    names = design_files(root)
    for rel in names:
        path = os.path.join(root, rel)
        try:
            mtime_ns, size = _stat_key(path)
        except OSError:
            continue
        files.append({"path": rel,
                      "kind": "sch" if rel.endswith(".kicad_sch") else "pcb",
                      "rev": "%x-%x" % (mtime_ns, size)})
    origin = cloned_from(root)
    legacy = None if any(n.endswith(".kicad_sch") for n in names) else view_legacy_sch.find_legacy(root, SKIP_DIRS)
    return {"ok": True, "project": common.project_label(root),
            "path": os.path.abspath(root), "files": files, "tools": {"kicad_cli": bool(find_tool("kicad_cli"))},
            "legacy_schematic": legacy,
            **({"cloned_from": origin} if origin else {}),
            **view_projects.preview_fields(preview)}


# ---- presence + actors ----------------------------------------------------- #

def _bump():
    _STATE_VERSION[0] += 1


def set_presence(body):
    actor = body.get("actor")
    if not isinstance(actor, str) or not 1 <= len(actor) <= 40:
        raise ApiError(400, "actor must be a short string")
    entry = {"actor": actor, "ts": time.time()}
    if body.get("file") is not None:
        if not isinstance(body["file"], str) or len(body["file"]) > 512:
            raise ApiError(400, "bad file")
        entry["file"] = body["file"]
    if body.get("at") is not None:
        at = body["at"]
        if (not isinstance(at, list) or len(at) != 2 or
                not all(isinstance(v, (int, float)) and math.isfinite(v) for v in at)):
            raise ApiError(400, "at must be [x, y]")
        entry["at"] = [float(at[0]), float(at[1])]
    if body.get("note") is not None:
        if not isinstance(body["note"], str):
            raise ApiError(400, "note must be a string")
        entry["note"] = body["note"][:120]
    if body.get("view") is not None:          # the sender's viewport, for follow mode
        view = body["view"]
        box = view.get("box") if isinstance(view, dict) else None
        if (not isinstance(view, dict) or view.get("ws") not in ("sch", "pcb")
                or not isinstance(box, list) or len(box) != 4
                or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                           and math.isfinite(v) for v in box)):
            raise ApiError(400, "view must be {ws, box: [x0, y0, x1, y1]}")
        entry["view"] = {"ws": view["ws"], "box": [float(v) for v in box]}
    if body.get("role") in ("view", "comment", "edit", "host"):
        entry["role"] = body["role"]
    if body.get("leave"):
        with _STATE_LOCK:
            _PRESENCE.pop(actor, None)
            _bump()
        return {"ok": True}
    with _STATE_LOCK:
        _PRESENCE[actor] = entry
        _bump()
    return {"ok": True}


def presence_list():
    now = time.time()
    with _STATE_LOCK:
        for actor in [a for a, e in _PRESENCE.items() if now - e["ts"] > PRESENCE_TTL_S]:
            del _PRESENCE[actor]
        return sorted(_PRESENCE.values(), key=lambda e: e["actor"])


def _activity_actor(root):
    """Agent named by a fresh line in PROJECT/.netloom/activity.jsonl."""
    path = common.netloom_paths(root)["activity"]
    try:
        if time.time() - os.path.getmtime(path) > ACTOR_WINDOW_S:
            return None
        with open(path, "rb") as fh:
            fh.seek(max(0, os.path.getsize(path) - 2048))
            last = fh.read().decode("utf-8", "replace").strip().splitlines()[-1]
        row = json.loads(last)
        return {"actor": str(row.get("agent") or row.get("tool") or "agent")[:40],
                "note": str(row.get("detail") or "")[:120]}
    except (OSError, ValueError, IndexError):
        return None


def change_actor(root, rel, key=None):
    """Who wrote rel just now: the registered writer (API client or the
    in-app agent) whose write left exactly this file state, a present agent
    on that file, else an external tool. Never a guess from timing."""
    now = time.time()
    with _STATE_LOCK:
        w = _WRITERS.get(rel)
        if w and (w.get("pending") or w.get("key") == key) and now - w["ts"] < ACTOR_WINDOW_S:
            return {k: w[k] for k in ("actor", "client", "thread") if k in w}
        for e in _PRESENCE.values():
            if e.get("file") == rel and now - e["ts"] < ACTOR_WINDOW_S:
                return {"actor": e["actor"], "note": e.get("note", "")}
    return {"actor": "external"}


# ---- SSE ------------------------------------------------------------------ #

def _snapshot(root):
    snap = {}
    for rel in design_files(root):
        try:
            snap[rel] = _stat_key(os.path.join(root, rel))
        except OSError:
            pass
    return snap


def _sse(handler, event, data):
    payload = "event: %s\ndata: %s\n\n" % (event, json.dumps(data))
    handler.wfile.write(payload.encode("utf-8"))
    handler.wfile.flush()


def stream_events(handler, root):
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Connection", "keep-alive")
    handler.end_headers()
    import activity
    import view_autoroute
    import view_chat
    import view_files
    route_seq = view_autoroute.cursor()
    act_sig = activity.signature()
    snap = _snapshot(root)
    files_snap = view_files.snapshot(root, MAX_SCAN)
    last_files_scan = time.monotonic()
    chat_sig = view_chat.signature(root)
    seen_version = _STATE_VERSION[0]
    hello = presence_list()
    last_sig = [(e["actor"], e.get("file"), e.get("at"), e.get("note")) for e in hello]
    last_ping = time.monotonic()
    try:
        _sse(handler, "hello", {"files": sorted(snap), "presence": hello})
        while True:
            time.sleep(EVENT_POLL_S)
            now = _snapshot(root)
            for rel in sorted(set(now) | set(snap)):
                if now.get(rel) != snap.get(rel):
                    _sse(handler, "doc-changed", dict({
                        "file": rel, "removed": rel not in now,
                        "kind": "sch" if rel.endswith(".kicad_sch") else "pcb"},
                        **change_actor(root, rel, now.get(rel))))
            snap = now
            if time.monotonic() - last_files_scan >= FILES_POLL_S:
                last_files_scan = time.monotonic()
                files_now = view_files.snapshot(root, MAX_SCAN)
                changed = sorted(r for r in set(files_now) | set(files_snap)
                                 if files_now.get(r) != files_snap.get(r))
                files_snap = files_now
                if changed:
                    _sse(handler, "files-changed", {"files": changed})
            viewer = getattr(handler, "viewer", None)
            if viewer is not None and os.path.realpath(viewer.project_dir) != os.path.realpath(root):
                _sse(handler, "project", {"path": viewer.project_dir})
                return
            sig_now = view_chat.signature(root)
            if sig_now != chat_sig:              # transcript, inbox, gate or ghosts
                chat_sig = sig_now
                _sse(handler, "chat", {})
            route_seq, route_events = view_autoroute.events_since(route_seq)
            for payload in route_events:
                _sse(handler, "autoroute", payload)
            sig_act = activity.signature()
            if sig_act != act_sig:
                act_sig = sig_act
                _sse(handler, "activity", activity.latest() or {})
            current = presence_list()           # also expires stale entries
            sig = [(e["actor"], e.get("file"), e.get("at"), e.get("note")) for e in current]
            if _STATE_VERSION[0] != seen_version or sig != last_sig:
                seen_version = _STATE_VERSION[0]
                last_sig = sig
                _sse(handler, "presence", {"presence": current})
            if time.monotonic() - last_ping > EVENT_PING_S:
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
                last_ping = time.monotonic()
    except (BrokenPipeError, ConnectionResetError, OSError):
        return


# ---- kicad-cli checks + 3D ------------------------------------------------ #

def _violations(report):
    out = []
    for group in ("violations", "unconnected_items", "schematic_parity"):
        for v in report.get(group, []) or []:
            items = [{"description": i.get("description", ""),
                      "pos": [i.get("pos", {}).get("x"), i.get("pos", {}).get("y")],
                      "uuid": i.get("uuid")} for i in v.get("items", [])]
            out.append({"group": group, "type": v.get("type", ""),
                        "severity": v.get("severity", ""),
                        "description": v.get("description", ""), "items": items})
    for sheet in report.get("sheets", []) or []:        # ERC report shape
        for v in sheet.get("violations", []) or []:
            items = [{"description": i.get("description", ""),
                      "pos": [i.get("pos", {}).get("x"), i.get("pos", {}).get("y")],
                      "uuid": i.get("uuid")} for i in v.get("items", [])]
            out.append({"group": "erc", "type": v.get("type", ""),
                        "severity": v.get("severity", ""),
                        "description": v.get("description", ""), "items": items,
                        "sheet": sheet.get("path", "")})
    return out


def run_check(root, kind, rel):
    cli = find_tool("kicad_cli")
    if not cli:
        raise ApiError(503, "kicad-cli not installed")
    ext = ".kicad_sch" if kind == "sch" else ".kicad_pcb"
    path = resolve_rel(root, rel or default_file(root, ext), ext)
    with tempfile.TemporaryDirectory(prefix="netloom-check-") as tmp:
        return _run_check(cli, tmp, kind, rel, path)


def _run_check(cli, tmp, kind, rel, path):
    out = os.path.join(tmp, "report.json")
    verb = ["sch", "erc"] if kind == "sch" else ["pcb", "drc"]
    if kind == "pcb" and os.path.isfile(os.path.splitext(path)[0] + ".kicad_sch"):
        verb.append("--schematic-parity")   # pcbnew's DRC default: board vs schematic
    proc = subprocess.run([cli] + verb + ["--format", "json", "--severity-all", "-o", out, path],
                          capture_output=True, text=True, timeout=300)
    try:
        with open(out, encoding="utf-8") as fh:
            report = json.load(fh)
    except (OSError, ValueError):
        raise ApiError(500, "check failed: %s" % (proc.stderr or proc.stdout)[-300:])
    violations = _violations(report)
    if kind == "sch":
        # kicad-cli < 10.0.7 labels ERC positions "mm" but writes schematic
        # internal units / 100 (81.28 mm -> 0.8128); 10.0.7+ writes real mm.
        # ponytail: string compare of the version, re-check if versions hit 10.1+.
        scale = (report.get("kicad_version") or "") < "10.0.7"
        if scale:
            for v in violations:
                for item in v["items"]:
                    if item["pos"][0] is not None and item["pos"][1] is not None:
                        item["pos"] = [round(item["pos"][0] * 100, 4), round(item["pos"][1] * 100, 4)]
    return {"ok": True, "file": rel, "violations": violations,
            "errors": sum(1 for v in violations if v["severity"] == "error"),
            "warnings": sum(1 for v in violations if v["severity"] == "warning")}


MODEL_RE = re.compile(r'\(model\s+"((?:[^"\\]|\\.)*)"')
MODEL_VAR_RE = re.compile(r"\$\{(?:KICAD\d*_3DMODEL_DIR|KISYS3DMOD)\}")
THIRD_PARTY_RE = re.compile(r"\$\{KICAD\d*_3RD_PARTY\}")


def resolve_models(text, board_dir):
    """Board text with every 3D model path made absolute and pointing at a
    file that exists: kicad-cli only knows its own
    ${KICAD<current>_3DMODEL_DIR} (footprints from KICAD6..9 / KISYS3DMOD
    lose their models), current libraries ship .step where old footprints
    name .wrl, and ${KIPRJMOD} / relative paths must survive the export
    from a temporary copy."""
    stock = library.model_dir()

    def fix(m):
        p = m.group(1)
        if stock:
            p = MODEL_VAR_RE.sub(stock.replace("\\", "/"), p)
        p = p.replace("${KIPRJMOD}", board_dir)
        if THIRD_PARTY_RE.search(p):   # plugin-manager libraries, newest KiCad first
            for d in sorted(glob.glob(os.path.expanduser("~/Documents/KiCad/*/3rdparty")), reverse=True):
                q = THIRD_PARTY_RE.sub(d, p)
                if os.path.exists(os.path.splitext(q)[0] + ".step") or os.path.exists(q):
                    p = q
                    break
        if not p.startswith(("/", "$")) and not re.match(r"[A-Za-z]:[\\/]", p):
            p = os.path.join(board_dir, p)
        if not os.path.isfile(p):
            # KiCad 10 ships STEP only; older footprints name the .wrl
            base = os.path.splitext(p)[0]
            p = next((base + e for e in (".step", ".stp", ".STEP", ".STP", ".wrl", ".WRL")
                      if os.path.isfile(base + e)), p)
        return '(model "%s"' % p.replace('"', '\\"')

    return MODEL_RE.sub(fix, text)


def _glb_paths(root, rel):
    rel = rel or default_file(root, ".kicad_pcb")
    path = resolve_rel(root, rel, ".kicad_pcb")
    return rel, path, _glb_cache_path(path)


def _glb_cache_path(path):
    with open(path, "rb") as fh:
        # v4: resolved model paths, board coordinates (user origin 0,0)
        digest = hashlib.sha1(fh.read() + b"glb-v4").hexdigest()
    return os.path.join(GLB_CACHE, digest + ".glb")


def board_glb(root, rel):
    """Binary glTF of the board in board coordinates: metres, X = x,
    Z = y (KiCad's Y-down), Y up from the bottom of the board."""
    _, path, _ = _glb_paths(root, rel)
    return _glb_bytes(path)


def _glb_bytes(path):
    cli = find_tool("kicad_cli")
    if not cli:
        raise ApiError(503, "kicad-cli not installed")
    out = _glb_cache_path(path)
    os.makedirs(GLB_CACHE, exist_ok=True)
    # one export at a time: two requests for the same revision (two tabs, a
    # reload during an export) would otherwise write the same temp file
    with _GLB_LOCK:
        _export_glb(cli, path, out)
    with open(out, "rb") as fh:
        return fh.read()


_GLB_LOCK = threading.Lock()

_BOARDREPO_STATUS = {"bad_url": 400, "web_off": 403, "unknown_preview": 404, "bad_path": 404}


def _preview(handler):
    """The viewer's open BoardRepo preview (view_projects), or None."""
    return getattr(getattr(handler, "viewer", None), "preview", None)


def _boardrepo_web_check():
    import settings_store
    if not settings_store.web()["enabled"]:
        raise ApiError(403, "web access is off; switch it on in the settings to preview a BoardRepo board")


def _boardrepo_result(res):
    """(status, body) of a boardrepo envelope: a failed one keeps its error body."""
    if res.get("ok"):
        return 200, res
    return _BOARDREPO_STATUS.get(res.get("error", {}).get("code"), 502), res


def boardrepo_glb(root, preview_id, rel):
    """Binary glTF of a previewed board, built from its scratch copy."""
    import boardrepo
    _boardrepo_web_check()
    if not isinstance(rel, str) or not rel.endswith(".kicad_pcb"):
        raise ApiError(400, "file must be a .kicad_pcb of the preview")
    found = boardrepo.resolve_file(root, preview_id, rel)
    if not found["ok"]:
        raise ApiError(_BOARDREPO_STATUS.get(found["error"]["code"], 404), found["error"]["message"])
    return _glb_bytes(found["path"])


def _export_glb(cli, path, out):
    if not os.path.isfile(out):
        work = tempfile.mkdtemp(prefix="netloom-glb-")
        try:
            board = os.path.join(work, os.path.basename(path))
            with open(path, encoding="utf-8") as fh:
                text = resolve_models(fh.read(), os.path.dirname(os.path.realpath(path)))
            with open(board, "w", encoding="utf-8") as fh:
                fh.write(text)
            tmp = out + ".%d.tmp" % os.getpid()
            proc = subprocess.run([cli, "pcb", "export", "glb", "--subst-models",
                                   "--include-tracks", "--include-pads", "--include-zones",
                                   "--include-silkscreen", "--include-soldermask",
                                   "--user-origin", "0x0mm", "-f", "-o", tmp, board],
                                  capture_output=True, text=True, timeout=600)
            if proc.returncode != 0 or not os.path.isfile(tmp):
                raise ApiError(500, "3D export failed: %s" % (proc.stderr or proc.stdout)[-300:])
            with open(out + ".log", "w", encoding="utf-8") as fh:
                fh.write((proc.stdout or "") + (proc.stderr or ""))
            os.replace(tmp, out)
        finally:
            shutil.rmtree(work, ignore_errors=True)


def glb_node_names(data):
    """Names of the glTF nodes (kicad-cli names a component's by its ref)."""
    import struct
    if len(data) < 20 or data[:4] != b"glTF":
        return set()
    n = struct.unpack("<I", data[12:16])[0]
    doc = json.loads(data[20:20 + n])
    return {x.get("name") for x in doc.get("nodes", []) if x.get("name")}


NO_BODY_LIBS = ("MountingHole", "TestPoint", "Fiducial", "Jumper:Solder", "NetTie")


MASK_COLORS = {"black": "#000000", "blue": "#1f3f9e", "red": "#c8201e", "green": "#2a7a3c",
               "white": "#f0f0f0", "yellow": "#e0c020", "purple": "#5a2a7a"}


def board_mask_color(tree):
    """'#rrggbb' of the stackup's solder mask (F.Mask wins over B.Mask), or
    None when the stackup names no known colour."""
    setup = ks.child(tree, "setup")
    stackup = ks.child(setup, "stackup") if setup else None
    found = {}
    for layer in ks.children(stackup, "layer") if stackup else []:
        color = ks.child(layer, "color")
        if len(layer) > 1 and layer[1].text in ("F.Mask", "B.Mask") and color and len(color) > 1:
            found[layer[1].text] = color[1].text.strip()
    for name in ("F.Mask", "B.Mask"):
        value = found.get(name, "")
        if re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", value):
            return value[:7].lower()
        if value.lower() in MASK_COLORS:
            return MASK_COLORS[value.lower()]
    return None


NETLIST_TIMEOUT = 120


def sch_netlist(root, rel, fmt):
    """(bytes, download name) of a schematic's netlist. kicad-cli writes into a
    temp folder outside the project that is removed again, so nothing lands in
    the project or its History."""
    fmt = fmt or "kicadsexpr"
    if fmt not in kicad_netlist.EXT:
        raise ApiError(400, "unknown format %r; supported: %s" % (fmt, ", ".join(sorted(kicad_netlist.EXT))))
    path = resolve_rel(root, rel or default_file(root, ".kicad_sch"), ".kicad_sch")
    cli = find_tool("kicad_cli")
    if not cli:
        raise ApiError(503, "kicad-cli missing: cannot export a netlist")
    name = os.path.splitext(os.path.basename(path))[0] + "." + kicad_netlist.EXT[fmt]
    work = tempfile.mkdtemp(prefix="netloom-netlist-")
    try:
        out = os.path.join(work, name)
        try:
            proc = subprocess.run([cli, "sch", "export", "netlist", "--format", fmt, "--output", out, path],
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  timeout=NETLIST_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise ApiError(504, "kicad-cli timed out exporting the netlist")
        if proc.returncode != 0:
            tail = ((proc.stderr or proc.stdout or "").strip()[-200:])
            raise ApiError(502, "kicad-cli failed (exit %d): %s" % (proc.returncode, tail))
        if not os.path.isfile(out) or os.path.getsize(out) == 0:
            raise ApiError(502, "kicad-cli produced an empty netlist")
        with open(out, "rb") as fh:
            return fh.read(), name
    finally:
        shutil.rmtree(work, ignore_errors=True)


def board_3d_info(root, rel):
    """Which footprints came out without a 3D body, and why: the client
    stands in a box for each so nothing on the board is invisible."""
    data = board_glb(root, rel)
    rel, path, out = _glb_paths(root, rel)
    names = glb_node_names(data)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    tree = ks.parse(text)
    models = {}
    for fp in ks.children(tree, "footprint") + ks.children(tree, "module"):
        ref = next((p[2].text for p in ks.children(fp, "property")
                    if len(p) > 2 and p[1].text == "Reference"), None)
        ref = ref or next((t[2].text for t in ks.children(fp, "fp_text")
                           if len(t) > 2 and t[1].text == "reference"), "")
        models[ref] = [m[1].text for m in ks.children(fp, "model") if len(m) > 1]
    doc = document(root, "pcb", rel)
    missing = []
    for fp in doc["footprints"]:
        if not fp["ref"] or fp["ref"] in names:
            continue
        paths = models.get(fp["ref"], [])
        physical = ("smd" in fp["attrs"] or "through_hole" in fp["attrs"]) and \
            "board_only" not in fp["attrs"] and not any(k in fp["lib"] for k in NO_BODY_LIBS)
        if not paths and not physical:
            continue
        box = fp.get("courtyard") or fp["bbox"]
        missing.append({"ref": fp["ref"], "side": fp["side"], "bbox": box,
                        "tht": "through_hole" in fp["attrs"],
                        "reason": "model file not found: %s" % paths[0] if paths else "no 3D model in footprint"})
    log = open(out + ".log", encoding="utf-8").read() if os.path.isfile(out + ".log") else ""
    thick = ks.values(ks.child(tree, "general") or ks.Node([ks.atom("general")]), "thickness")
    return {"ok": True, "with_model": sorted(n for n in names if n in models),
            "missing": missing, "thickness": float(thick[0]) if thick else 1.6,
            "mask_color": board_mask_color(tree),
            "log": log[-4000:]}


# ---- static client -------------------------------------------------------- #

def _plain(handler, code, text):
    body = text.encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "text/plain; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _bytes(handler, body, ctype, headers=()):
    handler.send_response(200)
    handler.send_header("Content-Type", ctype)
    for name, value in headers:
        handler.send_header(name, value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _send_bundle(handler, bundle):
    name, data = bundle
    _bytes(handler, data, "application/zip",
           [("Content-Disposition", 'attachment; filename="%s"' % name),
            ("X-Content-Type-Options", "nosniff")])


def _html(handler, code, body):
    data = body.encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _not_built(handler):
    _html(handler, 503, "<!doctype html><meta charset=\"utf-8\"><title>Netloom: v6 not built</title>"
          "<h1>The v6 client is not built</h1><p>Run this in the netloom checkout, "
          "then reload:</p><pre>%s</pre>" % web_build.INSTALL_COMMAND)


def build_status():
    return web_build.check(os.path.realpath(V6_DIST))


def log_build_state(log):
    """One log line when web/dist does not match the checkout; nothing otherwise."""
    state = build_status()
    if state["stale"]:
        log(state["message"])


def serve_root(handler):
    """GET / and /index.html: the web client itself, or how to build it."""
    return serve_v6(handler, "/v6/")


# the folders of web/dist that are also served at the root, for a client opened at /
DIST_ROOT = ("/assets/", "/pdfjs/")
# the install manifest and the icons it names: the only single files served at the root
DIST_ROOT_FILES = ("/manifest.webmanifest", "/icon-192.png", "/icon-512.png")


def _dist_path(path):
    """A request path as a path below /v6: /assets/x is /v6/assets/x."""
    return "/v6" + path if path.startswith(DIST_ROOT) or path in DIST_ROOT_FILES else path


def serve_v6(handler, path):
    """The built web client. It is served at / and, as before, below /v6/."""
    path = _dist_path(path)
    rel = urllib.parse.unquote(path[len("/v6"):].lstrip("/")) or "index.html"
    dist = os.path.realpath(V6_DIST)
    index = os.path.join(dist, "index.html")
    if not os.path.isfile(index):
        return _not_built(handler)
    target = os.path.realpath(os.path.join(dist, rel))
    if not target.startswith(dist + os.sep) or not os.path.isfile(target):
        # nothing outside dist is ever served; extensionless misses are
        # client-side routes and get the index
        if "." in os.path.basename(rel):
            return _plain(handler, 404, "not found\n")
        target = index
    if target == index:
        state = build_status()
        if state["stale"]:
            getattr(getattr(handler, "viewer", None), "log", lambda m: None)(state["message"])
    with open(target, "rb") as fh:
        body = fh.read()
    ctype = ("application/manifest+json" if target.endswith(".webmanifest")
             else mimetypes.guess_type(target)[0] or "application/octet-stream")
    if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
        ctype += "; charset=utf-8"
    _bytes(handler, body, ctype)


# ---- dispatch ------------------------------------------------------------- #

def handles(path):
    return path.startswith("/api/v1/") or path == "/v6" or path.startswith("/v6/") or path.startswith(DIST_ROOT) or path in DIST_ROOT_FILES


def _q(qs, name, default=""):
    return (qs.get(name) or [default])[0]


def handle(handler, root):
    """GET dispatcher; `handler` is netloom's request handler."""
    import view_chat
    import view_diagrams
    import view_export
    import view_libedit
    import view_parts
    import view_partgen
    import view_projects
    import sim_results
    import view_sim
    parsed = urllib.parse.urlparse(handler.path)
    path = parsed.path
    if path == "/v6" or path.startswith("/v6/") or path.startswith(DIST_ROOT) or path in DIST_ROOT_FILES:
        return serve_v6(handler, path)
    if path == "/api/v1/build":           # install-wide, no project needed
        return handler._json(200, build_status())
    if path == "/api/v1/settings":        # install-wide, no project needed
        return handler._json(200, get_settings())
    if path == "/api/v1/settings/models":
        try:
            return handler._json(200, settings_models(urllib.parse.parse_qs(parsed.query)))
        except ApiError as exc:
            return handler._json(exc.code, {"ok": False, "reason": exc.reason})
    if not root or not os.path.isdir(root):
        return handler._json(404, {"ok": False, "reason": "no project"})
    qs = urllib.parse.parse_qs(parsed.query)
    try:
        if path == "/api/v1/project":
            return handler._json(200, project_info(root, _preview(handler)))
        if path in ("/api/v1/sch", "/api/v1/pcb"):
            kind = path.rsplit("/", 1)[1]
            return handler._json(200, {"ok": True, "document": document(root, kind, _q(qs, "file"))})
        if path == "/api/v1/files":
            import view_files
            return handler._json(200, view_files.tree(root, MAX_SCAN))
        if path == "/api/v1/files/raw":
            import view_files
            try:
                data, ctype = view_files.raw(root, _q(qs, "file"))
            except view_files.FilesError as exc:
                raise ApiError(exc.status, str(exc))
            return _bytes(handler, data, ctype, [("X-Content-Type-Options", "nosniff")])
        if path == "/api/v1/pcb/3d":
            return _bytes(handler, board_glb(root, _q(qs, "file")), "model/gltf-binary")
        if path == "/api/v1/boardrepo/3d":
            return _bytes(handler, boardrepo_glb(root, _q(qs, "id"), _q(qs, "file")), "model/gltf-binary")
        if path == "/api/v1/sch/netlist":
            data, name = sch_netlist(root, _q(qs, "file"), _q(qs, "format"))
            return _bytes(handler, data, "application/octet-stream",
                          [("Content-Disposition", 'attachment; filename="%s"' % name),
                           ("X-Content-Type-Options", "nosniff")])
        if path == "/api/v1/legacy/sch/svg":
            if getattr(handler, "guest", None) is not None:
                raise ApiError(403, "not available to guests")
            try:
                data = view_legacy_sch.render_svg(root, _q(qs, "path"), find_tool)
            except view_legacy_sch.LegacyError as exc:
                raise ApiError(exc.status, str(exc))
            return _bytes(handler, data, "image/svg+xml", [("X-Content-Type-Options", "nosniff")])
        if path == "/api/v1/pcb/3d-info":
            return handler._json(200, board_3d_info(root, _q(qs, "file")))
        if path == "/api/v1/pcb/setup":
            import view_outline
            return handler._json(200, view_outline.setup_get(root, _q(qs, "file")))
        if path.startswith("/api/v1/pcb/autoroute"):
            import view_autoroute
            return handler._json(200, view_autoroute.get(path, qs, root))
        for prefix, kind in view_export.ROUTES:
            if path.startswith(prefix):
                jid, _, action = path[len(prefix):].partition("/")
                if action == "download":
                    data, ctype, name = view_export.download(jid, kind)
                    return _bytes(handler, data, ctype,
                                  [("Content-Disposition", 'attachment; filename="%s"' % name)])
                if not action:
                    return handler._json(200, view_export.status(jid, kind))
        if path == "/api/v1/fab/package":      # before the job-id routes below
            import view_fab_quote
            return handler._json(200, view_fab_quote.package(root, _q(qs, "file")))
        if path.startswith("/api/v1/fab/"):
            import view_fab
            jid, _, action = path[len(view_fab.PREFIX):].partition("/")
            attach = lambda name: [("Content-Disposition", 'attachment; filename="%s"'
                                    % name.replace('"', "")), ("X-Content-Type-Options", "nosniff")]
            if action == "file":
                data, name = view_fab.download(jid, _q(qs, "name"))
                return _bytes(handler, data, "application/octet-stream", attach(name))
            if action == "layers":
                return handler._json(200, view_fab.layers(jid))
            if action == "zip":
                data, name = view_fab.zip_bytes(jid)
                return _bytes(handler, data, "application/zip", attach(name))
            if not action:
                return handler._json(200, view_fab.status(jid))
        if path == "/api/v1/lib/search":
            return handler._json(200, {"ok": True, "results": library.search(_q(qs, "q"), root)})
        if path == "/api/v1/lib/symbol":
            try:
                try:
                    unit = int(_q(qs, "unit") or "1")
                except ValueError:
                    raise ApiError(400, "unit must be an integer")
                sym = view_commands.symbol_preview(_q(qs, "lib_id"), root, unit)
            except view_commands.CommandError as exc:
                raise ApiError(404, str(exc))
            return handler._json(200, {"ok": True, "symbol": sym})
        if path == "/api/v1/fp/search":
            try:
                pins = int(_q(qs, "pins") or "0")
                limit = min(max(int(_q(qs, "limit") or "80"), 1), 400)
            except ValueError:
                raise ApiError(400, "pins and limit must be integers")
            filters = [f for f in _q(qs, "filters").split() if f][:20]
            return handler._json(200, {"ok": True, "results": footprints.search(
                _q(qs, "q")[:120], root, _q(qs, "lib") or None, filters, pins or None, limit)})
        if path == "/api/v1/fp/libs":
            return handler._json(200, {"ok": True, "libs": sorted(footprints.libraries(root), key=str.lower)})
        if path == "/api/v1/fp/footprint":
            try:
                return handler._json(200, {"ok": True, "footprint": view_commands.footprint_preview(_q(qs, "id"), root)})
            except view_commands.CommandError as exc:
                raise ApiError(404, str(exc))
        if path == "/api/v1/events":
            return stream_events(handler, root)
        if path == "/api/v1/parts/svg":
            code = _q(qs, "lcsc")
            if not view_parts.LCSC_CODE.fullmatch(code):
                raise ApiError(400, "lcsc must look like C7593")
            data = view_parts.part_svg(code, _q(qs, "kind"))
            handler.send_response(200)
            handler.send_header("Content-Type", "image/svg+xml")
            handler.send_header("Content-Length", str(len(data)))
            # third-party markup: never let it run anything, even opened directly
            handler.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; img-src data:")
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.send_header("Cache-Control", "max-age=86400")
            handler.end_headers()
            handler.wfile.write(data)
            return None
        if path == "/api/v1/parts/model":
            code, fp = _q(qs, "lcsc"), _q(qs, "fp")
            if code:
                data = view_parts.lcsc_model(code)
            elif fp:
                data = view_parts.footprint_model(fp, root)
            else:
                raise ApiError(400, "lcsc or fp is required")
            handler.send_response(200)
            handler.send_header("Content-Type", "model/vrml")
            handler.send_header("Content-Length", str(len(data)))
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.end_headers()
            handler.wfile.write(data)
            return None
        if path == "/api/v1/parts/datasheet/file":
            data = view_parts.datasheet_file(root, _q(qs, "part"))
            handler.send_response(200)
            handler.send_header("Content-Type", "application/pdf")
            handler.send_header("Content-Length", str(len(data)))
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.send_header("Content-Disposition", "inline")
            handler.end_headers()
            handler.wfile.write(data)
            return None
        if path.startswith("/api/v1/libedit/"):
            return handler._json(200, view_libedit.get(path, qs, root))
        if path.startswith("/api/v1/parts/gen/"):
            return handler._json(200, view_partgen.get(path, qs, root))
        if path.startswith("/api/v1/parts/"):
            return handler._json(200, view_parts.get(path, qs, root))
        if path.startswith(sim_results.ROUTE_PREFIX):
            try:
                kind, body = sim_results.serve(root, path)
            except sim_results.NotFound:
                return handler._json(404, {"ok": False, "reason": "no such result"})
            if kind == "csv":
                return _bytes(handler, body.encode("utf-8"), "text/csv; charset=utf-8")
            return handler._json(200, body)
        if path.startswith("/api/v1/sim/"):
            return handler._json(200, view_sim.get(path, qs, root))
        if path == "/api/v1/chat/attachment":
            data, mime = view_chat.read_attachment(root, _q(qs, "channel") or None, _q(qs, "name"))
            handler.send_response(200)
            handler.send_header("Content-Type", mime)
            handler.send_header("Content-Length", str(len(data)))
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.end_headers()
            handler.wfile.write(data)
            return None
        if path == "/api/v1/chat" or path == "/api/v1/chat/skills":
            return handler._json(200, view_chat.get(path, qs, root))
        if path == "/api/v1/search":
            import view_search
            return handler._json(200, view_search.search(root, _q(qs, "q")[:120], sys.modules[__name__], _q(qs, "file")))
        if path == "/api/v1/projects":
            if _q(qs, "fresh") == "1":          # the pane's refresh button: look at the disk again
                view_projects.invalidate()
            return handler._json(200, view_projects.listing(root, _preview(handler)))
        if path in ("/api/v1/assembly", "/api/v1/assembly/file"):
            import view_assembly
            return handler._json(200, view_assembly.get(path, qs, root))
        if path == "/api/v1/diagrams":
            return handler._json(200, view_diagrams.listing(root))
        if path == "/api/v1/diagrams/file":
            return handler._json(200, view_diagrams.read(root, qs.get("file", [None])[0]))
        if path in ("/api/v1/share", "/api/v1/share/me"):
            import share
            if getattr(handler, "guest", None) is not None:
                raise ApiError(403, "not available to guests")
            if path == "/api/v1/share/me":
                return handler._json(200, {"ok": True, "guest": False, "role": "host",
                                           "shared": share.current() is not None})
            return handler._json(200, share.state())
        if path in ("/api/v1/history", "/api/v1/history/version"):
            import view_history
            try:
                rel = _q(qs, "file")
                if path == "/api/v1/history":
                    return handler._json(200, view_history.listing(root, rel))
                return handler._json(200, view_history.version_document(root, rel, _q(qs, "ts"), sys.modules[__name__]))
            except view_history.HistoryError as exc:
                raise ApiError(exc.status, str(exc))
        if path in ("/api/v1/autosave", "/api/v1/autosave/draft"):
            import view_autosave
            try:
                if path == "/api/v1/autosave":
                    return handler._json(200, view_autosave.listing(root))
                return handler._json(200, view_autosave.get(root, _q(qs, "kind"), _q(qs, "name")))
            except view_autosave.AutosaveError as exc:
                raise ApiError(exc.status, str(exc))
        if path.startswith("/api/v1/git/"):
            import view_git
            try:
                res = view_git.get(path, qs, root, sys.modules[__name__])
                if path == "/api/v1/git/status" and isinstance(res, dict) and view_projects.is_preview_dir(root):
                    res["ask"] = False      # a cached preview is never given a version history
                return handler._json(200, res)
            except view_git.GitError as exc:
                raise ApiError(exc.status, str(exc))
    except ApiError as exc:
        return handler._json(exc.code, {"ok": False, "reason": exc.reason})
    except (view_parts.PartsError, view_partgen.PartGenError, view_libedit.LibEditError, view_sim.SimError, view_chat.ChatError, view_projects.ProjectError,
            view_diagrams.DiagramError) as exc:
        return handler._json(exc.code, {"ok": False, "reason": str(exc)})
    return handler._json(404, {"ok": False, "reason": "unknown endpoint"})


def _body(handler, cap=BODY_CAP):
    try:
        n = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        n = 0
    if n <= 0:
        raise ApiError(400, "body missing")
    if n > cap:
        # read what was sent (up to a bound) so the client sees the 413
        # instead of a reset connection while it is still writing
        handler.close_connection = True
        left = min(n, 4 * SCH_BODY_CAP)
        while left > 0:
            chunk = handler.rfile.read(min(left, 64 * 1024))
            if not chunk:
                break
            left -= len(chunk)
        raise ApiError(413, "body over %d KiB" % (cap // 1024))
    try:
        body = json.loads(handler.rfile.read(n).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "bad json")
    if not isinstance(body, dict):
        raise ApiError(400, "body must be an object")
    return body


def write_attributed(rel, path, body, write):
    """Run write() with the change attributed to body's actor / client, so
    the push event names who made it (and the writing tab can skip it)."""
    # a guest of a shared session is named by the share's gate (share.py)
    actor = body.get("actor") or body.get("guest") or "you"
    client = body.get("client")
    if not isinstance(actor, str) or len(actor) > 40:
        raise ApiError(400, "bad actor")
    if client is not None and (not isinstance(client, str) or len(client) > 64):
        raise ApiError(400, "bad client")
    return _registered_write(rel, path, write, {"actor": actor, "client": client})


def write_as_agent(rel, path, write, thread=None):
    """Run write() as the in-app agent's write of design file rel; the
    thread of the turn is kept only when there is one."""
    entry = {"actor": "agent"}
    if thread:
        entry["thread"] = thread
    return _registered_write(rel, path, write, entry)


def _registered_write(rel, path, write, entry):
    writer = dict(entry, ts=time.time(), pending=True)
    with _STATE_LOCK:                 # the event poller may see the write early
        _WRITERS[rel] = writer
    try:
        return write()
    finally:
        with _STATE_LOCK:             # afterwards: attribute exactly this file state
            key = _stat_key(path) if os.path.exists(path) else None
            writer.update(pending=False, key=key, ts=time.time())


REFILL_TIMEOUT = 180            # kicad-cli refills a whole board in ~1 s


def _zone_fill_count(doc):
    return sum(len(z.get("fills") or []) for z in doc.get("zones") or [])


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _hostname(value):
    """Host part of a Host header or an Origin ('' when there is none)."""
    value = (value or "").strip()
    if "//" not in value:
        value = "//" + value
    try:
        return (urllib.parse.urlsplit(value).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _allowed_host(name):
    """Names this viewer answers to: loopback, a Tailscale serve name
    (*.ts.net resolves to tailnet addresses only, so it cannot be rebound to
    127.0.0.1), and whatever NETLOOM_VIEW_HOSTS lists (comma-separated)."""
    if name in LOOPBACK_HOSTS or name.endswith(".localhost") or name.endswith(".ts.net"):
        return True
    extra = (os.environ.get("NETLOOM_VIEW_HOSTS") or "").split(",")
    return name in {h.strip().lower() for h in extra if h.strip()}


def request_refusal(handler, write):
    """Why this request must not be served (None = go ahead).

    Every request: the Host header has to name this viewer, or a page that
    rebinds its own DNS name to 127.0.0.1 could read the project.
    Writes: a browser sends Origin on every cross-site POST - also on the
    text/plain "simple" ones that skip the CORS preflight - so a foreign
    Origin is refused. No Origin at all is a script (curl, an agent, a test).
    """
    host_header = (handler.headers.get("Host") or "").strip()
    host = _hostname(host_header)
    if host_header and not _allowed_host(host):
        return "unknown Host header: add the name to NETLOOM_VIEW_HOSTS to allow it"
    if not write:
        return None
    origin = (handler.headers.get("Origin") or "").strip()
    if not origin:
        if (handler.headers.get("Sec-Fetch-Site") or "").strip().lower() == "cross-site":
            return "cross-site write refused"
        return None
    origin_host = _hostname(origin)        # "null" (sandboxed frame, file://) -> ""
    if origin_host and (origin_host in LOOPBACK_HOSTS or origin_host == host):
        return None
    return "cross-site write refused"


def _same_origin(handler, own_origin=False):
    """Refuse cross-site writes: JSON content type, and the page's own Origin.

    A JSON body type forces a CORS preflight for any other origin (this server
    answers none), and the Origin check closes the text/plain fallback. The
    page's own origin is loopback, or the very name and port the request came
    to: a viewer opened from another machine (a Tailscale name, a name listed
    in NETLOOM_VIEW_HOSTS) writes its settings and its git state like a local
    one. request_refusal has already turned away any Host this viewer does
    not answer to. Only settings and git pass own_origin=True; sharing, reveal
    and the fab hand-off stay loopback-only (they act on the host machine).
    """
    ctype = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if ctype != "application/json":
        return False
    origin = (handler.headers.get("Origin") or "").strip()
    if not origin:
        return True                        # curl / same-origin without Origin
    try:
        parts = urllib.parse.urlsplit(origin)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return False
    if host in LOOPBACK_HOSTS:
        return True
    if not own_origin:
        return False
    own = (handler.headers.get("Host") or "").strip()
    try:
        own_parts = urllib.parse.urlsplit("//" + own)
        own_host, own_port = (own_parts.hostname or "").lower(), own_parts.port
    except ValueError:
        return False
    default = {"http": 80, "https": 443}.get(parts.scheme)
    # behind `tailscale serve` the page is https on 443 while Host carries no port
    return bool(host) and host == own_host and (port or default) == (own_port or default)


def get_settings():
    import agent_claude
    import agent_codex
    import agent_deep
    import settings_store
    return {"ok": True, **settings_store.public(),
            "harness_available": agent_deep.available(),
            "harnesses": {"native": True, "deepagents": agent_deep.available(),
                          "claude": agent_claude.available(),
                          "codex": agent_codex.available()},
            "claude_login": agent_claude.login(),
            "codex_login": agent_codex.login()}


def settings_models(qs):
    """Ask a local OpenAI-compatible server which models it has installed."""
    import agent_core
    import settings_store
    pid = _q(qs, "provider")
    preset = {p[0]: p for p in settings_store.PROVIDERS}.get(pid)
    if not preset:
        raise ApiError(422, "unknown provider")
    base = (_q(qs, "base_url") or preset[2] or "").rstrip("/")
    if not settings_store.URL_RE.fullmatch(base):
        raise ApiError(422, "base_url must be an http(s) URL")
    try:
        host = (urllib.parse.urlsplit(base).hostname or "").lower()
    except ValueError:
        host = ""
    if host not in settings_store.LOOPBACK:
        raise ApiError(422, "model discovery only talks to this machine (localhost)")
    name = {"ollama": "Ollama", "lmstudio": "LM Studio"}.get(pid, "the server")
    down = {"ok": False, "reachable": False,
            "error": "No server answered at %s — is %s running?" % (base, name)}
    try:
        resp = agent_core._urlopen(urllib.request.Request(base + "/models"), timeout=5)
        try:
            data = json.loads(resp.read().decode("utf-8"))
        finally:
            resp.close()
        ids = [m["id"] for m in data["data"]]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return down                        # URLError and timeouts are OSErrors
    if not all(isinstance(i, str) for i in ids):
        return down
    return {"ok": True, "reachable": True, "models": ids}


def post_settings(handler, body):
    import settings_store
    if not _same_origin(handler, own_origin=True):
        raise ApiError(403, "settings writes must come from the local viewer")
    try:
        settings_store.write(body)
    except settings_store.QuoteUrlError as exc:
        raise ApiError(400, str(exc)[:160])
    except ValueError as exc:
        raise ApiError(422, str(exc)[:160])
    return get_settings()                  # same shape as the read: the dialog re-renders from it


def test_settings(handler, body):
    import agent_core
    if not _same_origin(handler, own_origin=True):
        raise ApiError(403, "settings writes must come from the local viewer")
    return {"ok": True, **agent_core.probe()}


def run_return_path(root, rel):
    """Return-path check of a project board; the CLI's --json shape."""
    import return_path
    path = resolve_rel(root, rel or default_file(root, ".kicad_pcb"), ".kicad_pcb")
    out = return_path.report(path, os.path.splitext(path)[0] + ".kicad_pro")
    if out.get("error") == return_path.UNFILLED_ERROR:
        # a board state to act on (refill), not a failed check: same shape as
        # the other "nothing to check" answers so the panel shows the note
        return {"violations": [], "counts": {"error": 0, "warning": 0}, "message": out["error"]}
    if "error" in out:
        raise ApiError(400, out["error"])
    return out


def refill_board(root, body):
    """Refill every zone with kicad-cli and close the ledger for this board.

    Barrier semantics: the file before the refill survives as an
    unconditional .netloom/<board>.bak, the ledger gets a barrier entry for this board
    (undo refuses across it), and the rewritten board invalidates the cached
    document by its own stat. Whole-file rewrite: kicad-cli normalises the
    file, so this is not a byte-exact edit and must never pretend to be.
    """
    rel = body.get("file") or default_file(root, ".kicad_pcb")
    path = resolve_rel(root, rel, ".kicad_pcb")
    if not os.path.exists(path):
        raise ApiError(404, "no such board")
    tool = find_tool("kicad_cli")
    if not tool:
        raise ApiError(400, "kicad-cli not found")
    before = _zone_fill_count(document(root, "pcb", rel))
    tmp = tempfile.mkdtemp(prefix="refill-")
    report = os.path.join(tmp, "drc.json")
    try:
        # edits must not land mid-rewrite: no other PID (project lock),
        # no other thread of this viewer (board lock)
        with edit_session.project_lock(root), _BOARD_LOCK:
            bak = common.backup_path(root, path)   # unconditional, never backup_once
            os.makedirs(os.path.dirname(bak), exist_ok=True)
            shutil.copyfile(path, bak)
            proc = subprocess.run(
                [tool, "pcb", "drc", "--refill-zones", "--save-board",
                 "--format", "json", "-o", report, path],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                timeout=REFILL_TIMEOUT)
        if proc.returncode == 3 or not os.path.exists(report):
            raise ApiError(400, "refill failed: %s"
                           % (proc.stderr or proc.stdout)[-200:])
        try:
            with open(report, encoding="utf-8") as fh:
                rep = json.load(fh)
        except (OSError, ValueError):
            raise ApiError(400, "refill produced no readable DRC report")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    after = _zone_fill_count(document(root, "pcb", rel))
    entries = edit_session.read_ledger(edit_session.ledger_path(root))
    entries.append({"seq": (entries[-1]["seq"] + 1) if entries else 1,
                    "name": "refill-barrier", "op": "refill-barrier",
                    "kind": "barrier", "barrier": True,
                    "target": os.path.basename(path), "undone": False,
                    "ts": time.time(), "session": None, "forward": [],
                    "inverse": [], "fills_before": before,
                    "fills_after": after})
    edit_session.write_ledger(edit_session.ledger_path(root), entries)
    violations = rep.get("violations") or []
    return {"ok": True, "file": rel, "fills_before": before,
            "fills_after": after,
            "kicad_cli_version": rep.get("kicad_version"),
            "backup": common.backup_hint(root, path),
            **({"report": rep} if body.get("report") else {}),
            "drc": {"violations": len(violations),
                    "types": sorted({v.get("type") for v in violations})[:8]}}


def _redo_creation(root, body):
    """Redo of a board creation that was undone: the board is not on disk, so
    no model can be loaded for the usual path. The ledger entry, or None when
    this request is not that."""
    cmds = body.get("commands")
    rel = body.get("file")
    if not (isinstance(cmds, list) and len(cmds) == 1 and isinstance(cmds[0], dict)
            and cmds[0].get("op") == "redo" and isinstance(rel, str)
            and rel.endswith(".kicad_pcb") and 0 < len(rel) <= 512):
        return None
    if rel.startswith(("/", "~")) or "\\" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        raise ApiError(400, "file must be project-relative")
    if os.path.exists(os.path.join(root, rel)):
        return None
    try:
        with edit_session.project_lock(root), _BOARD_LOCK:
            return edit_session.step_creation(root, rel, False)
    except edit_session.BarrierError as exc:
        raise ApiError(400, str(exc))
    except OSError as exc:
        raise ApiError(500, "write failed: %s" % exc)


def create_board(root, body, write_it):
    """Preview (write_it False) or create the board of a schematic that has none."""
    rel = body.get("file") or default_file(root, ".kicad_sch")
    sch = resolve_rel(root, rel, ".kicad_sch")
    target = board_sync.board_for(sch)
    brel = os.path.relpath(target, os.path.realpath(root)).replace(os.sep, "/")
    if os.path.exists(target):
        raise ApiError(409, "%s already exists; Update PCB from the schematic updates it, "
                            "creating would overwrite it" % brel)
    if not write_it:
        try:
            return {"ok": True, **view_commands.preview_create(sch, root)}
        except view_commands.CommandError as exc:
            raise ApiError(400, str(exc))
    actor = body.get("actor")

    def write():
        try:
            with edit_session.project_lock(root), _BOARD_LOCK:
                return view_commands.create_board(
                    sch, root, actor if isinstance(actor, str) and 1 <= len(actor) <= 40 else None)
        except view_commands.CommandError as exc:
            raise ApiError(400, str(exc))
        except OSError as exc:
            raise ApiError(500, "cannot write %s: %s" % (brel, exc.strerror or exc))

    return {"ok": True, **write_attributed(brel, target, body, write)}


def apply_commands(root, kind, body):
    if kind == "pcb":
        entry = _redo_creation(root, body)
        if entry is not None:
            return {"ok": True, "results": [{"redone": view_commands._brief(entry)}],
                    "document": document(root, "pcb", body["file"])}
    ext = ".kicad_sch" if kind == "sch" else ".kicad_pcb"
    rel = body.get("file") or default_file(root, ext)
    path = resolve_rel(root, rel, ext)

    def write():
        actor = body.get("actor")
        try:
            with edit_session.project_lock(root), _BOARD_LOCK:
                return view_commands.apply(kind, path, root, body.get("commands"),
                                           actor=actor if isinstance(actor, str)
                                           and 1 <= len(actor) <= 40 else None)
        except view_commands.CommandError as exc:
            raise ApiError(400, str(exc))
        except OSError as exc:
            raise ApiError(500, "write failed: %s" % exc)

    results = write_attributed(rel, path, body, write)
    # an undone board creation leaves no document to return
    doc = document(root, kind, rel) if os.path.isfile(path) else None
    return {"ok": True, "results": results, "document": doc}


def handle_post(handler, root):
    import view_chat
    import view_diagrams
    import view_export
    import view_libedit
    import view_parts
    import view_partgen
    import view_projects
    import view_sim
    path = urllib.parse.urlparse(handler.path).path
    refusal = view_projects.preview_refusal(getattr(handler, "viewer", None), path.rstrip("/") or path)
    if refusal:
        return handler._json(409, refusal)
    try:
        if path in ("/api/v1/settings", "/api/v1/settings/test"):
            if not _same_origin(handler, own_origin=True):
                raise ApiError(403, "settings writes must come from the local viewer")
            if path == "/api/v1/settings/test":
                import agent_core
                return handler._json(200, {"ok": True, **agent_core.probe()})
            return handler._json(200, post_settings(handler, _body(handler, BODY_CAP)))
        if path == "/api/v1/calc":  # no project needed; the same handler as the calc.* agent tools
            import calc
            body = _body(handler, BODY_CAP)
            res = calc.run(body.get("kind"), {k: v for k, v in body.items() if k != "kind"})
            return handler._json(200 if res["ok"] else 400, res)
        if path == "/api/v1/boardrepo/search":  # no project needed
            import boardrepo
            return handler._json(200, boardrepo.search(_body(handler, BODY_CAP).get("query")))
        if path in ("/api/v1/boardrepo/preview-open", "/api/v1/boardrepo/preview-close",
                    "/api/v1/boardrepo/cache-clear", "/api/v1/boardrepo/clone-cached"):  # no project needed
            viewer = getattr(handler, "viewer", None)
            if path.endswith("-cached"):
                return handler._json(*view_projects.clone_cached(viewer, _body(handler, BODY_CAP)))
            if path.endswith("-open"):
                return handler._json(*view_projects.open_preview(viewer, _body(handler, BODY_CAP)))
            if path.endswith("-close"):
                return handler._json(200, view_projects.close_preview(viewer))
            return handler._json(200, view_projects.clear_cache(viewer))
        if not root or not os.path.isdir(root):
            return handler._json(404, {"ok": False, "reason": "no project"})
        if path in ("/api/v1/files/rename", "/api/v1/files/delete"):
            import file_ops
            try:
                return handler._json(200, file_ops.post(path, _body(handler, BODY_CAP), root))
            except file_ops.OpError as exc:
                raise ApiError(exc.status, str(exc))
        if path == "/api/v1/files/reveal":
            if not _same_origin(handler):
                raise ApiError(403, "reveal must come from the local viewer")
            import view_files
            try:
                return handler._json(200, view_files.reveal(root, _body(handler, BODY_CAP)))
            except view_files.FilesError as exc:
                raise ApiError(exc.status, str(exc))
        if path == "/api/v1/legacy/sch/open":
            if getattr(handler, "guest", None) is not None or not _same_origin(handler):
                raise ApiError(403, "opening KiCad must come from the local viewer")
            try:
                return handler._json(200, view_legacy_sch.open_in_editor(root, _body(handler, BODY_CAP), find_tool))
            except view_legacy_sch.LegacyError as exc:
                raise ApiError(exc.status, str(exc))
        if path == "/api/v1/fab/send-to-quote":
            if not _same_origin(handler):
                raise ApiError(403, "fab hand-off must come from the local viewer")
            import view_fab_quote
            return handler._json(200, view_fab_quote.send_to_quote(root, _body(handler, BODY_CAP)))
        if path == "/api/v1/fab/send-to-oshpark":
            if not _same_origin(handler):
                raise ApiError(403, "fab hand-off must come from the local viewer")
            import view_fab_quote
            return handler._json(200, view_fab_quote.send_to_oshpark(root, _body(handler, BODY_CAP)))
        if path in ("/api/v1/boardrepo/preview", "/api/v1/boardrepo/discard"):
            import boardrepo
            body = _body(handler, BODY_CAP)
            if path.endswith("/discard"):
                res = boardrepo.discard(root, body.get("preview_id"))
            else:
                _boardrepo_web_check()
                res = boardrepo.create_preview(body.get("url"), root)
            return handler._json(*_boardrepo_result(res))
        if path.startswith("/api/v1/libedit/"):
            return handler._json(200, view_libedit.post(path, _body(handler, SCH_BODY_CAP), root))
        if path.startswith("/api/v1/parts/archive/"):
            import part_archive
            staging = path.endswith("/stage")
            try:
                body = _body(handler, part_archive.UPLOAD_BODY_CAP if staging else BODY_CAP)
            except ApiError as exc:
                if exc.code == 413:
                    exc.reason = "file over %d MB" % (part_archive.UPLOAD_MAX >> 20)
                raise
            try:
                return handler._json(200, part_archive.post(path, body, root))
            except part_archive.ArchiveError as exc:
                raise ApiError(exc.status, str(exc))
        if path.startswith("/api/v1/parts/gen/"):
            cap = view_partgen.UPLOAD_BODY_CAP if path.endswith("/start") else SCH_BODY_CAP
            try:
                body = _body(handler, cap)
            except ApiError as exc:
                if exc.code == 413:
                    exc.reason = "file over %d MB" % (view_partgen.UPLOAD_MAX >> 20)
                raise
            if path == "/api/v1/parts/gen/bundle":
                return _send_bundle(handler, view_partgen.bundle(body, root))
            return handler._json(200, view_partgen.post(path, body, root))
        if path == "/api/v1/chat/attach":
            try:
                body = _body(handler, view_chat.ATTACH_BODY_CAP)
            except ApiError as exc:
                if exc.code == 413:
                    exc.reason = "file over 10 MB"
                raise
        elif path == "/api/v1/import/foreign":
            import view_import
            try:
                body = _body(handler, view_import.UPLOAD_BODY_CAP)
            except ApiError as exc:
                if exc.code == 413:
                    exc.reason = "files over %d MB" % (view_import.UPLOAD_MAX >> 20)
                raise
            try:
                return handler._json(200, view_import.run(root, body))
            except view_import.ImportError_ as exc:
                raise ApiError(exc.status, str(exc))
        elif path == "/api/v1/autosave":
            body = _body(handler, 3 * 1024 * 1024)
        elif path.startswith("/api/v1/pcb/outline/"):
            import view_outline
            body = _body(handler, view_outline.BODY_CAP)
            return handler._json(200, view_outline.post(path, body, root))
        else:
            body = _body(handler, SCH_BODY_CAP if path == "/api/v1/sch/commands" else
                         2 * BODY_CAP if path.startswith("/api/v1/diagrams") else BODY_CAP)
        if path in ("/api/v1/sch/commands", "/api/v1/pcb/commands"):
            return handler._json(200, apply_commands(root, path.split("/")[3], body))
        if path == "/api/v1/sch/preview-move":
            rel = body.get("file") or default_file(root, ".kicad_sch")
            try:
                return handler._json(200, {"ok": True, **view_commands.preview_move(
                    resolve_rel(root, rel, ".kicad_sch"), root, body.get("uuids"), body.get("dx"), body.get("dy"))})
            except view_commands.CommandError as exc:
                raise ApiError(400, str(exc))
        if path == "/api/v1/sch/preview-auto-connect":
            rel = body.get("file") or default_file(root, ".kicad_sch")
            try:
                return handler._json(200, {"ok": True, **view_commands.preview_auto_connect(
                    resolve_rel(root, rel, ".kicad_sch"), root, body.get("uuids"))})
            except view_commands.CommandError as exc:
                raise ApiError(400, str(exc))
        if path == "/api/v1/sch/preview-cleanup":
            rel = body.get("file") or default_file(root, ".kicad_sch")
            try:
                return handler._json(200, {"ok": True, **view_commands.preview_cleanup(
                    resolve_rel(root, rel, ".kicad_sch"), root)})
            except view_commands.CommandError as exc:
                raise ApiError(400, str(exc))
        if path in ("/api/v1/pcb/create-preview", "/api/v1/pcb/create"):
            return handler._json(200, create_board(root, body, path.endswith("/create")))
        if path == "/api/v1/pcb/sync-preview":
            rel = body.get("file") or default_file(root, ".kicad_pcb")
            try:
                return handler._json(200, {"ok": True, **view_commands.preview_sync(
                    resolve_rel(root, rel, ".kicad_pcb"), root, body)})
            except view_commands.CommandError as exc:
                raise ApiError(400, str(exc))
        if path == "/api/v1/pcb/refill":
            rel = body.get("file") or default_file(root, ".kicad_pcb")
            return handler._json(200, write_attributed(
                rel, resolve_rel(root, rel, ".kicad_pcb"), body,
                lambda: refill_board(root, body)))
        if path == "/api/v1/pcb/export3d":
            return handler._json(200, view_export.start(root, body))
        if path == "/api/v1/pcb/export-render":
            return handler._json(200, view_export.start_render(root, body))
        if path == "/api/v1/pcb/export-handoff":
            return handler._json(200, view_export.start_handoff(root, body))
        if path.startswith("/api/v1/assembly/"):
            import view_assembly
            return handler._json(200, view_assembly.post(path, body, root))
        if path == "/api/v1/pcb/setup":
            import view_outline
            return handler._json(200, view_outline.setup_post(body, root))
        if path.startswith("/api/v1/pcb/autoroute/"):
            import view_autoroute
            return handler._json(200, view_autoroute.post(path, body, root))
        if path.startswith("/api/v1/prices"):
            import view_prices
            return handler._json(200, view_prices.post(path, body, root))
        if path == "/api/v1/fab/start":
            import view_fab
            return handler._json(200, view_fab.start(root, body))
        if path == "/api/v1/pcb/autoplace":
            import view_outline
            return handler._json(200, view_outline.autoplace(body, root))
        if path == "/api/v1/pcb/stitch-vias":
            import view_outline
            return handler._json(200, view_outline.stitch_vias(body, root))
        if path in ("/api/v1/sch/erc", "/api/v1/pcb/drc"):
            return handler._json(200, run_check(root, path.split("/")[3], body.get("file")))
        if path == "/api/v1/pcb/return-path":
            return handler._json(200, run_return_path(root, body.get("file")))
        if path == "/api/v1/sch/review":
            import view_review
            rel =body.get("file") or default_file(root, ".kicad_sch")
            sch = resolve_rel(root, rel, ".kicad_sch")
            try:
                return handler._json(200, view_review.run(root, sch, rel, body.get("llm") is not False))
            except ApiError:
                raise
            except Exception as exc:
                raise ApiError(422, "cannot review %s: %s" % (rel, str(exc)[:200]))
        if path == "/api/v1/sch/review/dismiss":
            import view_review
            try:
                return handler._json(200, view_review.dismiss(root, body))
            except ValueError as exc:
                raise ApiError(400, str(exc))
        if path == "/api/v1/presence":
            return handler._json(200, set_presence(body))
        if path.startswith("/api/v1/parts/"):
            return handler._json(200, view_parts.post(path, body, root))
        if path.startswith("/api/v1/sim/"):
            return handler._json(200, view_sim.post(path, body, root))
        if path.startswith("/api/v1/chat/"):
            return handler._json(200, view_chat.post(path, body, root))
        if path == "/api/v1/project/open":
            return handler._json(200, view_projects.open_project(getattr(handler, "viewer", None), body))
        if path == "/api/v1/project/delete":
            return handler._json(200, view_projects.delete_project(getattr(handler, "viewer", None), body))
        if path == "/api/v1/project/draft":
            return handler._json(200, view_projects.draft(body))
        if path == "/api/v1/boardrepo/clone":
            _boardrepo_web_check()
            return handler._json(200, view_projects.clone_boardrepo(getattr(handler, "viewer", None), body))
        if path == "/api/v1/project/new":
            return handler._json(200, view_projects.create_project(getattr(handler, "viewer", None), body))
        if path == "/api/v1/diagrams":
            return handler._json(200, view_diagrams.create(root, body.get("name"), body.get("source")))
        if path == "/api/v1/diagrams/save":
            return handler._json(200, view_diagrams.save(root, body.get("file"), body.get("source")))
        if path.startswith("/api/v1/share/"):
            import share
            if getattr(handler, "guest", None) is not None or not _same_origin(handler):
                raise ApiError(403, "sharing is controlled from the host's own viewer")
            try:
                if path == "/api/v1/share/start":
                    share.start(type(handler), getattr(handler, "viewer", None),
                                getattr(handler, "directory", None),
                                role=body.get("role", "view"),
                                hours=body.get("hours", share.HOURS_DEFAULT),
                                network=body.get("network", "lan"))
                elif path == "/api/v1/share/stop":
                    share.stop()
                elif path in ("/api/v1/share/access", "/api/v1/share/kick"):
                    live = share.current()
                    if live is None:
                        raise ApiError(409, "this session is not shared")
                    if path.endswith("/access"):
                        live.add_access(body.get("role"))
                    else:
                        live.kick(str(body.get("name") or ""))
                else:
                    raise ApiError(404, "unknown share endpoint")
            except share.ShareError as exc:
                raise ApiError(exc.status, str(exc))
            return handler._json(200, share.state())
        if path == "/api/v1/history/restore":
            import view_history
            try:
                return handler._json(200, view_history.restore(
                    root, body.get("file"), body.get("ts"), sys.modules[__name__], body))
            except view_history.HistoryError as exc:
                raise ApiError(exc.status, str(exc))
        if path in ("/api/v1/autosave", "/api/v1/autosave/clear"):
            import view_autosave
            try:
                fn = view_autosave.put if path == "/api/v1/autosave" else view_autosave.clear
                return handler._json(200, fn(root, body))
            except view_autosave.AutosaveError as exc:
                raise ApiError(exc.status, str(exc))
        if path.startswith("/api/v1/git/"):
            import view_git
            if not _same_origin(handler, own_origin=True):
                raise ApiError(403, "git writes must come from the local viewer")
            try:
                return handler._json(200, view_git.post(path, body, root))
            except view_git.GitError as exc:
                raise ApiError(exc.status, str(exc))
    except ApiError as exc:
        return handler._json(exc.code, {"ok": False, "reason": exc.reason})
    except (view_parts.PartsError, view_partgen.PartGenError, view_libedit.LibEditError, view_sim.SimError, view_chat.ChatError, view_projects.ProjectError,
            view_diagrams.DiagramError) as exc:
        return handler._json(exc.code, {"ok": False, "reason": str(exc)})
    except subprocess.TimeoutExpired:
        return handler._json(504, {"ok": False, "reason": "tool timed out"})
    return handler._json(404, {"ok": False, "reason": "unknown endpoint"})

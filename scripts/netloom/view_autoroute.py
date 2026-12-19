"""Autoroute jobs of the v1 API: one background run per board, for the panel.

kicad_autoroute.py routes a COPY of the board in a temp folder; the board file
is never written by a run. Its output lines are pushed over /api/v1/events
("autoroute" events) while it runs. A finished run - or a stopped one the user
keeps - becomes ONE pending ghost in the ghost queue (.netloom/ghosts.json)
holding only the copper the router added; Apply / Dismiss go through the
ghost endpoint as for any agent edit. design.autoroute does not use this.

  GET  /api/v1/pcb/autoroute/presets?file=REL   presets, their options, the board's copper layers
  GET  /api/v1/pcb/autoroute?file=REL           the board's job (state, lines so far) or null
  POST /api/v1/pcb/autoroute/start    {file?, preset, layers?}  -> job (409 while one is active)
  POST /api/v1/pcb/autoroute/stop     {file?}   stop the run; it then waits for keep or discard
  POST /api/v1/pcb/autoroute/keep     {file?}   a stopped run's partial result -> ghost
  POST /api/v1/pcb/autoroute/discard  {file?}   drop a stopped run's partial result

Job states: running -> finished | error, or running -> stopping -> stopped
(awaiting keep / discard) -> kept | discarded.
"""

import atexit
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

import agent_board
import kicad_autoroute
import view_api_v1 as api
import view_commands

HERE = os.path.dirname(os.path.realpath(__file__))
PREFIX = "/api/v1/pcb/autoroute"
LINES_MAX = 400                 # progress lines kept per job
LINE_MAX = 300                  # characters of one line
EVENTS_MAX = 2000
ACTIVE = ("running", "stopping")

JOBS = {}                       # board realpath -> job
EVENTS = []                     # (seq, payload), the push channel's source
_SEQ = [0]
_LOCK = threading.Lock()


def _emit(job, **fields):
    payload = dict({"file": job["file"], "job": job["id"], "state": job["state"]}, **fields)
    with _LOCK:
        _SEQ[0] += 1
        EVENTS.append((_SEQ[0], payload))
        del EVENTS[:-EVENTS_MAX]


def cursor():
    return _SEQ[0]


def events_since(seq):
    """(new cursor, payloads pushed after `seq`) for the SSE loop."""
    with _LOCK:
        return _SEQ[0], [p for n, p in EVENTS if n > seq]


def public(job):
    with _LOCK:
        end = job["ended"] or time.time()
        out = {k: job[k] for k in ("id", "file", "state", "preset", "layers", "routed",
                                   "unrouted", "open_nets", "tracks", "vias", "ghost", "note",
                                   "error", "partial")}
        out["lines"] = list(job["lines"])
        out["elapsed_s"] = round(end - job["started"], 1)
        return out


def _line(job, text):
    text = text.rstrip("\r\n")[:LINE_MAX]
    if not text.strip():
        return
    with _LOCK:
        job["lines"].append(text)
        del job["lines"][:-LINES_MAX]
    _emit(job, line=text)


def _set(job, state, **fields):
    with _LOCK:
        job.update(state=state, **fields)
        if state not in ACTIVE:
            job["ended"] = job["ended"] or time.time()
    _emit(job, **{k: v for k, v in fields.items() if k in ("note", "error", "ghost", "routed",
                                                             "unrouted", "open_nets", "partial")})


def _cleanup(job):
    work, job["work"] = job.get("work"), None
    if work:
        shutil.rmtree(work, ignore_errors=True)


def _ghost(job, root, counts):
    """The routed copy's new copper as one pending ghost -> (ghost id | None, note).

    counts: agent_board.route_counts(report), the numbers the note repeats."""
    import netloom as ev
    path = job["path"]
    with view_commands._LOCK:
        model = view_commands._model("pcb", path, root)
        tracks, vias, widened = agent_board.new_copper(root, model, model.items(), job["routed_board"])
    if not tracks and not vias:
        return None, "the router added nothing"
    if len(tracks) + len(vias) > agent_board.ROUTE_ITEMS_CAP:
        raise ValueError("the router returned %d items, over the %d limit"
                         % (len(tracks) + len(vias), agent_board.ROUTE_ITEMS_CAP))
    request = ev.model_edit_request({"kind": "pcb", "file": job["file"], "op": "add-copper",
                                     "args": {"tracks": tracks, "vias": vias}})
    destructive, reason = ev.classify_request(request)
    diff = ev.model_edit_preview(root, request)
    entry = ev.ghost_add(root, request, diff, destructive=destructive, reason=reason)
    with _LOCK:
        job.update(tracks=len(tracks), vias=len(vias))
    note = agent_board.route_note(*counts, len(tracks), len(vias)) + ": apply or dismiss the ghost"
    if widened:
        note += " (%d segment(s) widened to their net's width)" % widened
    return entry["id"], note


def _run(job, root):
    try:
        proc = job["proc"]
        for line in proc.stderr:
            if line.startswith("{") or job.get("_json"):       # the script's own JSON error
                job["_json"] = job.get("_json", "") + line
                continue
            _line(job, line)
        out = proc.stdout.read()
        rc = proc.wait()
        try:
            report = json.loads(out or "null")
        except ValueError:
            report = None
        stopping = job["state"] == "stopping"
        have = isinstance(report, dict) and os.path.isfile(job["routed_board"])
        if stopping:
            if have and report.get("partial"):
                routed, unrouted, open_nets = agent_board.route_counts(report)
                return _set(job, "stopped", partial=True, routed=routed, unrouted=unrouted,
                            open_nets=open_nets,
                            note="stopped: keep the partial result or discard it")
            _cleanup(job)
            return _set(job, "stopped", partial=False,
                        note="stopped: the router left no partial result, nothing to keep")
        if rc not in (0, 5) or not have:
            detail = ""
            try:
                detail = json.loads(job.get("_json") or "null")["error"]["message"]
            except (ValueError, TypeError, KeyError):
                pass
            if not detail and isinstance(report, dict) and isinstance(report.get("error"), dict):
                detail = str(report["error"].get("message") or "")
            _cleanup(job)
            return _set(job, "error", error="autoroute failed: %s"
                        % (detail or "the router gave no result (exit %s)" % rc)[:400])
        if not (report.get("before") or {}).get("unconnected"):
            _cleanup(job)
            return _set(job, "finished", routed=0, unrouted=0, open_nets=[],
                        note="nothing to route: every net is already connected")
        counts = agent_board.route_counts(report)
        ghost, note = _ghost(job, root, counts)
        _cleanup(job)
        _set(job, "finished", routed=counts[0], unrouted=counts[1], open_nets=counts[2],
             ghost=ghost, note=note)
    except Exception as exc:             # a job must never stay active
        _cleanup(job)
        _set(job, "error", error="autoroute failed: %s" % str(exc)[:300])


def presets(root, rel):
    rel = rel or api.default_file(root, ".kicad_pcb")
    doc = api.document(root, "pcb", rel)
    copper = list(doc.get("copper") or ["F.Cu", "B.Cu"])
    rows = []
    for name, spec in kicad_autoroute.PRESETS.items():
        rows.append({"name": name, "label": spec["label"],
                     "layers": kicad_autoroute.default_layers(name, copper),
                     "max_layers": spec["max_layers"],
                     "options": {k: spec[k] for k in ("passes", "via_costs", "plane_via_costs",
                                                      "start_ripup_costs")}})
    return {"ok": True, "file": rel, "presets": rows, "copper": copper}


def _board(root, body):
    rel = body.get("file") or api.default_file(root, ".kicad_pcb")
    return rel, api.resolve_rel(root, rel, ".kicad_pcb")


def start(root, body):
    rel, path = _board(root, body)
    preset = body.get("preset")
    if preset not in kicad_autoroute.PRESETS:
        raise api.ApiError(400, "preset must be one of %s" % ", ".join(kicad_autoroute.PRESETS))
    copper = list(api.document(root, "pcb", rel).get("copper") or ["F.Cu", "B.Cu"])
    layers = body.get("layers")
    if layers is None:
        layers = kicad_autoroute.default_layers(preset, copper)
    if not isinstance(layers, list) or not all(isinstance(n, str) for n in layers):
        raise api.ApiError(400, "layers must be a list of copper layer names")
    why = kicad_autoroute.check_layers(preset, layers, copper)
    if why:
        raise api.ApiError(400, why)
    layers = [n for n in copper if n in layers]
    with view_commands._LOCK:
        refusal = agent_board.route_refusal(view_commands._model("pcb", path, root).items())
    if refusal:
        raise api.ApiError(409, refusal)
    work = None
    with _LOCK:
        old = JOBS.get(path)
        if old and old["state"] in ACTIVE:
            raise api.ApiError(409, "an autoroute run is already active for %s" % rel)
        if old and old["state"] == "stopped" and old.get("partial"):
            raise api.ApiError(409, "a stopped run of %s still waits: keep or discard it first" % rel)
        work = tempfile.mkdtemp(prefix="netloom-route-")
        job = {"id": uuid.uuid4().hex[:12], "file": rel, "path": path, "state": "running",
               "preset": preset, "layers": layers, "lines": [], "started": time.time(),
               "ended": None, "routed": None, "unrouted": None, "open_nets": [], "tracks": None, "vias": None,
               "ghost": None, "note": "", "error": "", "partial": False, "work": work}
        JOBS[path] = job
    src = os.path.join(work, os.path.basename(path))
    shutil.copyfile(path, src)
    agent_board.copy_rules(path, work)
    job["routed_board"] = os.path.join(work, "routed.kicad_pcb")
    cmd = [sys.executable, os.path.join(HERE, "kicad_autoroute.py"), src, "-o", job["routed_board"],
           "--json", "--preset", preset, "--layers", ",".join(layers),
           "--timeout", str(agent_board.ROUTE_TIMEOUT - 60)]
    try:
        job["proc"] = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, errors="replace",
                                       env=agent_board.route_env(work), start_new_session=True)
    except OSError as exc:
        _cleanup(job)
        _set(job, "error", error="autoroute failed: %s" % exc)
        return {"ok": True, "job": public(job)}
    _emit(job)
    threading.Thread(target=_run, args=(job, root), daemon=True).start()
    return {"ok": True, "job": public(job)}


def _job(root, body, states, what):
    rel, path = _board(root, body)
    job = JOBS.get(path)
    if not job or job["state"] not in states:
        raise api.ApiError(409, "no %s autoroute run for %s" % (what, rel))
    return job


def status(root, rel):
    rel = rel or api.default_file(root, ".kicad_pcb")
    job = JOBS.get(api.resolve_rel(root, rel, ".kicad_pcb"))
    return {"ok": True, "job": public(job) if job else None}


def stop(root, body):
    job = _job(root, body, ("running",), "running")
    _set(job, "stopping", note="stopping the router")
    try:
        job["proc"].send_signal(signal.SIGTERM)     # the script stops the router and imports what it left
    except (ProcessLookupError, OSError):
        pass
    return {"ok": True, "job": public(job)}


def keep(root, body):
    job = _job(root, body, ("stopped",), "stopped")
    if not job.get("partial") or not job.get("work"):
        _set(job, "discarded", note="nothing to keep: the router left no partial result")
        return {"ok": True, "job": public(job)}
    try:
        ghost, note = _ghost(job, root, (job["routed"] or 0, job["unrouted"] or 0, job["open_nets"]))
    except ValueError as exc:
        _cleanup(job)
        _set(job, "error", error="autoroute failed: %s" % str(exc)[:300], partial=False)
        return {"ok": True, "job": public(job)}
    _cleanup(job)
    _set(job, "kept", ghost=ghost, note=note, partial=False)
    return {"ok": True, "job": public(job)}


def discard(root, body):
    job = _job(root, body, ("stopped",), "stopped")
    _cleanup(job)
    _set(job, "discarded", note="partial result discarded", partial=False)
    return {"ok": True, "job": public(job)}


def get(path, qs, root):
    file = (qs.get("file") or [""])[0]
    if path == PREFIX + "/presets":
        return presets(root, file)
    if path == PREFIX:
        return status(root, file)
    raise api.ApiError(404, "unknown autoroute endpoint")


def post(path, body, root):
    action = {"start": start, "stop": stop, "keep": keep, "discard": discard}.get(
        path[len(PREFIX) + 1:])
    if not action:
        raise api.ApiError(404, "unknown autoroute endpoint")
    return action(root, body)


def wait(root, rel, timeout=120):
    """Block until the board's job is no longer active (tests, scripts)."""
    path = api.resolve_rel(root, rel, ".kicad_pcb")
    end = time.time() + timeout
    while time.time() < end:
        job = JOBS.get(path)
        if not job or job["state"] not in ACTIVE:
            return public(job) if job else None
        time.sleep(0.05)
    raise TimeoutError("autoroute job still active")


@atexit.register
def _kill_all():
    for job in list(JOBS.values()):
        proc = job.get("proc")
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if job.get("work"):
            shutil.rmtree(job["work"], ignore_errors=True)

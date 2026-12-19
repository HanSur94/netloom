"""Fabrication jobs of the v1 API: one click to a JLCPCB package and its audit.

A job runs four steps in a background thread, each with its own state:

    drc                the design rule check of the board (kicad_drc.py): unrouted
                       connections, errors, warnings -> job["drc"]. A board with
                       unrouted connections or errors stops the job in the state
                       "needs_confirmation" (no files, no ZIP) until the start request
                       carries confirm=true; the package is then marked not ready. A
                       check that cannot run (no kicad-cli, failure, timeout) never
                       stops the job and is reported as ran=false, never as a pass.
    kicad_fab          Gerbers, drill and the position file of the board
                       (kicad_fab.py), plus the BOM of the root schematic
                       (kicad_bom.py)
    translate_bom_pnp  the BOM and the positions in JLCPCB's upload format
    jlcpcb_audit       LCSC codes filled in, rotation offsets applied, parts
                       that are missing from the BOM dropped, basic / extended
                       parts counted -> the readiness rows

The files of a job live under ~/.netloom/fab/<id>/ (never inside the project,
so run.export-fab's fab/<stem>/ is untouched). A failing step ends the job;
the steps after it do not run and there is no ZIP.

  POST /api/v1/fab/start {house: "jlcpcb", file?, confirm?}   -> {job}  (a running job is returned as it is)
  GET  /api/v1/fab/<id>                             -> {job}
  GET  /api/v1/fab/<id>/file?name=REL               -> one generated file, as an attachment
  GET  /api/v1/fab/<id>/layers                      -> {layers: [{layer, file, bounds, url}]}: Gerber and drill
                                                       files as one SVG per layer (board mm), rendered on the
                                                       first request, cached in <job>/layers/ (needs gerbonara);
                                                       the SVGs are served by /file
  GET  /api/v1/fab/<id>/zip                        -> every generated file in one ZIP
"""

import csv
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile

import common
import fab_formats
import gerber_svg
import jlcpcb_audit
import kicad_fab
import kicad_sexpr as sx
import translate_bom_pnp as tb
import view_api_v1 as api

HERE = os.path.dirname(os.path.realpath(__file__))
FAB_DIR = os.path.join(os.path.expanduser("~"), ".netloom", "fab")
PREFIX = "/api/v1/fab/"
HOUSES = ("jlcpcb", "pcbway", "nextpcb")
DRC_STEP = "drc"
STEPS = ("kicad_fab", "translate_bom_pnp", "jlcpcb_audit")
HOUSE_STEPS = {"jlcpcb": STEPS, "pcbway": ("kicad_fab", "pcbway"),
               "nextpcb": ("kicad_fab", "nextpcb")}
STEP_TIMEOUT = 300
LCSC_COLUMNS = ("LCSC Part", "LCSC", "JLCPCB Part", "JLC Part")
BOM_FIELDS = "Reference,Value,Footprint,QUANTITY,DNP," + ",".join(LCSC_COLUMNS) + ",MPN,Manufacturer"
KINDS = (("gerbers/", "gerber"), ("drill/", "drill"))
JOBS_KEPT = 8
LAYERS_DIR = "layers"
NOT_CHECKED = {"ran": False, "unrouted": 0, "errors": 0, "warnings": 0, "reason": ""}

NO_ZONES = {"ran": False, "reason": "", "empty": []}

JOBS = {}                      # id -> job
_LOCK = threading.Lock()
_LAYERS_LOCK = threading.Lock()


class StepError(Exception):
    """A step failed; the message is what the pane shows."""


def public(job):
    with _LOCK:
        end = job["ended"] or time.time()
        out = {"id": job["id"], "state": job["state"], "house": job["house"],
               "file": job["file"], "current": job["current"],
               "steps": [dict(s) for s in job["steps"]], "drc": dict(job["drc"]),
               "zones": _zones_public(job["zones"]),
               "elapsed_s": round(end - job["started"], 1)}
        if job["state"] == "needs_confirmation":
            out["ready"] = False
        if job["state"] == "done":
            out["ready"] = _ready(job["drc"], job["zones"])
            base = PREFIX + job["id"]
            out["files"] = [dict(f, url="%s/file?name=%s" % (base, _quote(f["name"])))
                            for f in job["files"]]
            out["zip"] = base + "/zip"
            out["zip_name"] = job["zip_name"]
            out["audit"] = job["audit"]
            out["totals"] = job["totals"]
            out["warnings"] = list(job["warnings"])
        if job["state"] == "failed":
            out["failed_step"] = job["failed_step"]
            out["message"] = job["message"]
        return out


def _zones_public(zones):
    return None if zones is None else dict(zones, empty=[dict(z) for z in zones["empty"]])


def _zones_ok(zones):
    """No empty zone. None = the DRC runner did not report zones (only stubs do that)."""
    return zones is None or (bool(zones.get("ran")) and not zones.get("empty"))


def _ready(drc, zones=None):
    """Only a board that was checked and has no unrouted connection, error or empty zone."""
    return (bool(drc.get("ran")) and not drc.get("unrouted") and not drc.get("errors")
            and _zones_ok(zones))


def _quote(name):
    import urllib.parse
    return urllib.parse.quote(name, safe="")


# ---- the steps (replaceable in tests) ------------------------------------------- #

def _natural(ref):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]


def _tool(cmd, what):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=STEP_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise StepError("%s gave no result within %d s" % (what, STEP_TIMEOUT))
    except OSError as exc:
        raise StepError("%s could not be started: %s" % (what, exc))
    if proc.returncode != 0:
        detail = ""
        for stream in (proc.stderr, proc.stdout):
            at = (stream or "").rfind("{")
            try:
                detail = json.loads(stream[stream.index("{"):])["error"]["message"] if at >= 0 else ""
            except (ValueError, KeyError, TypeError):
                detail = ""
            if detail:
                break
        raise StepError("%s failed: %s" % (what, detail or (proc.stderr or proc.stdout
                                                             or "no output").strip()[-300:]))
    return proc


def _split_bom(full, out, with_mpn=False):
    """The exported BOM without its DNP rows and with one LCSC column
    (plus MPN and Manufacturer columns when with_mpn is set).

    -> the DNP parts [{designators, value, footprint}] that were left out.
    """
    with open(full, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise StepError("the schematic's BOM is empty: no part is marked 'In BOM'")
    keep, dnp = [], []
    for row in rows:
        refs = (row.get("Reference") or row.get("Refs") or "").strip()
        if not refs:
            continue
        code = next((row[c].strip() for c in LCSC_COLUMNS if (row.get(c) or "").strip()), "")
        item = {"Reference": refs, "Value": (row.get("Value") or "").strip(),
                "Footprint": (row.get("Footprint") or "").strip(),
                "Quantity": (row.get("QUANTITY") or row.get("Qty") or "").strip(), "LCSC": code,
                "MPN": (row.get("MPN") or "").strip(),
                "Manufacturer": (row.get("Manufacturer") or "").strip()}
        if (row.get("DNP") or "").strip():
            dnp.append({"designators": tb._expand_designators(refs), "value": item["Value"],
                        "footprint": item["Footprint"]})
        else:
            keep.append(item)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, ["Reference", "Value", "Footprint", "Quantity", "LCSC"]
                                + (["MPN", "Manufacturer"] if with_mpn else []),
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(keep)
    return dnp


def _drc_copy(job):
    """The board (and its .kicad_pro / .kicad_dru) copied into the job's work folder.

    The DRC refills and saves the copy; the user's files are never written.
    """
    src = job["board"]
    folder = os.path.join(job["work"], "drc")
    os.makedirs(folder, exist_ok=True)
    stem = os.path.splitext(src)[0]
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        if os.path.isfile(stem + ext):
            shutil.copy2(stem + ext, os.path.join(folder, os.path.basename(stem) + ext))
    return os.path.join(folder, os.path.basename(stem) + ".kicad_pcb")


def _copper_layers(root):
    layers = sx.child(root, "layers")
    return [n[1].text for n in (layers or [])
            if isinstance(n, sx.Node) and len(n) > 2 and str(n[2]) in ("signal", "power", "mixed", "jumper")]


def step_zones(job, board):
    """Copper zone layers with no fill in the refilled copy -> job["zones"]."""
    zones = job["zones"] = {"ran": False, "reason": "", "empty": []}
    try:
        with open(board, encoding="utf-8") as fh:
            root = sx.parse(fh.read())
        copper = _copper_layers(root)
        nets = {n[1].text: n[2].text for n in sx.children(root, "net") if len(n) > 2}
        empty = []
        for z in sx.children(root, "zone"):
            if sx.child(z, "keepout") is not None:
                continue
            names = sx.values(z, "layers") or sx.values(z, "layer")
            layers = []
            for name in names:
                layers += [c for c in copper if fnmatch.fnmatchcase(c, name)] \
                    if "*" in name else ([name] if name in copper else [])
            filled = {sx.value(f, "layer") for f in sx.children(z, "filled_polygon")}
            net = sx.value(z, "net_name") or sx.value(z, "net", "")
            net = nets.get(net, net)
            for layer in dict.fromkeys(layers):
                if layer not in filled:
                    empty.append({"uuid": sx.value(z, "uuid", ""), "name": sx.value(z, "name", ""),
                                  "net": net, "layer": layer})
        zones.update(ran=True, empty=empty)
    except Exception as exc:                   # an unreadable copy is "not checked", not a pass
        zones["reason"] = ("the refilled board could not be read: %s" % str(exc))[:200]


def step_drc(job):
    """The design rule check of a refilled copy of the board -> job["drc"], job["zones"].

    Never fails the job.
    """
    drc = job["drc"] = dict(NOT_CHECKED)
    zones = job["zones"] = dict(NO_ZONES, empty=[])
    try:
        board = _drc_copy(job) if os.path.isfile(job["board"]) else job["board"]
    except OSError as exc:
        drc["reason"] = zones["reason"] = "the board could not be copied: %s" % str(exc)[:150]
        return
    cmd = [sys.executable, os.path.join(HERE, "kicad_drc.py"), board,
           "--json", "--timeout", str(STEP_TIMEOUT)]
    if board != job["board"]:
        cmd += ["--refill-zones", "--save-board"]
    # the copy lives under ~/.netloom/fab, outside the user's NETLOOM_ROOTS: allow its folder
    env = common.helper_env(os.path.dirname(board))
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=STEP_TIMEOUT + 30,
                              env=env)
    except subprocess.TimeoutExpired:
        drc["reason"] = zones["reason"] = "the DRC gave no result within %d s" % STEP_TIMEOUT
        return
    except OSError as exc:
        drc["reason"] = zones["reason"] = "the DRC could not be started: %s" % str(exc)[:150]
        return
    try:
        report = json.loads(proc.stdout)
        violations = report["violations"]
        unrouted = int(report.get("unconnected_count") or 0)
    except (ValueError, KeyError, TypeError):
        report = None
    if proc.returncode not in (0, 5) or report is None:
        why = ""
        for stream in (proc.stderr, proc.stdout):
            at = (stream or "").find("{")
            try:
                why = json.loads(stream[at:])["error"]["message"] if at >= 0 else ""
            except (ValueError, KeyError, TypeError):
                why = ""
            if why:
                break
        drc["reason"] = zones["reason"] = (why or "the DRC failed (exit %s)" % proc.returncode)[:200]
        return
    own = [v for v in violations if v.get("group") != "unconnected_items"]
    drc.update(ran=True, reason="", unrouted=unrouted,
               errors=sum(1 for v in own if v.get("severity") == "error"),
               warnings=sum(1 for v in own if v.get("severity") == "warning"))
    if board != job["board"]:
        step_zones(job, board)
    else:
        zones["reason"] = "the board was not refilled"


def step_fab(job):
    """Gerbers, drill, positions (board) and the BOM (root schematic)."""
    out, work = job["out"], job["work"]
    _tool([sys.executable, os.path.join(HERE, "kicad_fab.py"), job["board"], "-o", work,
           "--steps", "gerbers,drill,pos", "--json"], "kicad_fab")
    for sub in ("gerbers", "drill"):
        shutil.move(os.path.join(work, sub), os.path.join(out, sub))
    if not job.get("schematic"):
        raise StepError("the project has no schematic to take the BOM from")
    full = os.path.join(work, "bom-full.csv")
    _tool([sys.executable, os.path.join(HERE, "kicad_bom.py"), job["schematic"],
           "--fields", BOM_FIELDS, "-o", full, "--json"], "kicad_bom")
    job["dnp"] = _split_bom(full, os.path.join(work, "bom.csv"),
                            with_mpn=job["house"] != "jlcpcb")


def _aux_origin(board):
    return kicad_fab.aux_origin(board)


def _mount_map(root, rel):
    """{ref -> "smt"|"tht"} from the footprints' smd / through_hole attributes."""
    out = {}
    for fp in api.document(root, "pcb", rel)["footprints"]:
        if fp["ref"]:
            out[fp["ref"]] = "tht" if "through_hole" in fp["attrs"] else "smt"
    return out


def _relative_to_origin(pos, out, origin):
    """pos.csv with the aux origin as zero point (kicad-cli's Y points up: -y of the board)."""
    with open(pos, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.reader(fh))
    header = rows[0]
    cx = tb._find_col(header, tb.PNP_X_FIELDS + ("posx",))
    cy = tb._find_col(header, tb.PNP_Y_FIELDS + ("posy",))
    if cx is None or cy is None:
        raise ValueError("positions file lacks PosX/PosY columns: %s" % header)
    ux, uy = tb._parse_units_from_header(header[cx]), tb._parse_units_from_header(header[cy])
    header[cx], header[cy] = "PosX", "PosY"
    for row in rows[1:]:
        if len(row) <= max(cx, cy):
            continue
        x, y = tb._coord_to_mm(row[cx], ux), tb._coord_to_mm(row[cy], uy)
        if x is not None and y is not None:
            row[cx], row[cy] = "%.6f" % (x - origin[0]), "%.6f" % (y + origin[1])
    with open(out, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)


def _step_house(job, call):
    work, out = job["work"], job["out"]
    pos = os.path.join(work, "pos.csv")
    try:
        origin = _aux_origin(job["board"])
        if origin != (0.0, 0.0):
            _relative_to_origin(pos, os.path.join(work, "pos-origin.csv"), origin)
            pos = os.path.join(work, "pos-origin.csv")
        mount = _mount_map(job["project"], job["file"])
        result = call(os.path.join(work, "bom.csv"), pos, mount, out)
    except (ValueError, OSError, api.ApiError) as exc:
        raise StepError(str(getattr(exc, "reason", exc))[:300])
    if result["missing_mpn"]:
        n = result["missing_mpn"]
        job["warnings"].append("%d part%s without an MPN: the fab house needs it to source them"
                               % (n, "" if n == 1 else "s"))


def step_pcbway(job):
    """BOM and positions -> PCBWay's PCBWay_bom.csv and PCBWay_positions.csv."""
    _step_house(job, lambda bom, pos, mount, out: fab_formats.write_pcbway(bom, pos, mount, out))


def step_nextpcb(job):
    """BOM and positions -> NextPCB's BOM-<board>.csv and CPL-<board>.csv."""
    stem = os.path.splitext(os.path.basename(job["file"]))[0]
    _step_house(job, lambda bom, pos, mount, out: fab_formats.write_nextpcb(bom, pos, mount, out, stem))


def step_translate(job):
    """BOM and positions -> JLCPCB's bom.csv and cpl.csv."""
    work, out = job["work"], job["out"]
    try:
        job["bom_stats"] = tb.translate_bom(os.path.join(work, "bom.csv"),
                                            os.path.join(out, "bom.csv"))
        job["pnp_stats"] = tb.translate_pnp(os.path.join(work, "pos.csv"),
                                            os.path.join(out, "cpl.csv"),
                                            bom_filter_path=os.path.join(out, "bom.csv"))
    except (ValueError, NotImplementedError, OSError) as exc:
        raise StepError(str(exc)[:300])


def enrich(code):
    """basic / extended lookup of one LCSC code (online; replaceable in tests)."""
    return jlcpcb_audit.part_search_enrich(code)


def step_audit(job):
    """LCSC codes, rotation offsets and the per-part readiness rows."""
    work, out = job["work"], job["out"]
    bom_in = os.path.join(work, "bom.csv")
    try:
        footprints, lcsc_of = jlcpcb_audit.read_bom_maps(bom_in)
        jlcpcb_audit.fill_lcsc(os.path.join(out, "bom.csv"), lcsc_of)
        adjusted, flagged = jlcpcb_audit.fix_cpl(os.path.join(out, "cpl.csv"), footprints)
    except (ValueError, OSError, IndexError) as exc:
        raise StepError(str(exc)[:300])
    values = {}
    with open(bom_in, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            for ref in tb._expand_designators(row["Reference"]):
                values[ref] = row["Value"]
    problems = {}                              # ref -> [problem]
    for ref in footprints:
        if not lcsc_of.get(ref):
            problems.setdefault(ref, []).append({"kind": "missing_lcsc"})
    for row in adjusted:
        problems.setdefault(row["designator"], []).append(
            {"kind": "rotation_offset", "from": row["from"], "to": row["to"]})
    for row in flagged:
        problems.setdefault(row["designator"], []).append({"kind": "rotation_manual"})
    rows = {}
    for ref, found in problems.items():
        key = (values.get(ref, ""), footprints.get(ref, ""), json.dumps(found, sort_keys=True))
        rows.setdefault(key, {"designators": [], "value": key[0], "footprint": key[1],
                              "problems": found})["designators"].append(ref)
    audit = list(rows.values())
    for part in job.get("dnp") or []:
        audit.append(dict(part, problems=[{"kind": "dnp"}]))
    for row in audit:
        row["designators"].sort(key=_natural)
    audit.sort(key=lambda row: _natural(row["designators"][0]))
    basic = extended = 0
    errors = []
    for code in sorted(set(lcsc_of.values())):
        try:
            found = enrich(code)
        except Exception as exc:               # the lookup alone never fails a job
            found = {"error": str(exc)}
        if found.get("error"):
            errors.append({"lcsc": code, "error": str(found["error"])[:200]})
        elif found.get("basic"):
            basic += 1
        else:
            extended += 1
    totals = {"bom_rows": job["bom_stats"]["rows_out"], "cpl_rows": job["pnp_stats"]["rows_out"],
              "filtered_orphans": job["pnp_stats"]["filtered_orphans"],
              "filtered_orphan_samples": job["pnp_stats"]["filtered_orphan_samples"],
              "basic_count": basic, "extended_count": extended,
              "extended_fee_usd": extended * jlcpcb_audit.EXTENDED_FEE_USD}
    if errors:
        totals["enrich_errors"] = errors
    job["audit"], job["totals"] = audit, totals


RUNNERS = {DRC_STEP: step_drc, "kicad_fab": step_fab, "translate_bom_pnp": step_translate,
           "jlcpcb_audit": step_audit, "pcbway": step_pcbway, "nextpcb": step_nextpcb}


# ---- the job --------------------------------------------------------------------- #

def _kind(name):
    for prefix, kind in KINDS:
        if name.startswith(prefix):
            return kind
    return {"bom.csv": "bom", "cpl.csv": "cpl"}.get(name, "other")


def _collect(job):
    files = []
    for dirpath, _dirs, names in os.walk(job["out"]):
        for name in names:
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, job["out"]).replace(os.sep, "/")
            files.append({"name": rel, "kind": _kind(rel), "size": os.path.getsize(path)})
    order = {"gerber": 0, "drill": 1, "bom": 2, "cpl": 3, "other": 4}
    files.sort(key=lambda f: (order[f["kind"]], f["name"]))
    zpath = os.path.join(job["dir"], "package.zip")
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(os.path.join(job["out"], f["name"]), arcname=f["name"])
    job["files"], job["zip_path"] = files, zpath


def _run(job):
    try:
        for step in job["steps"]:
            with _LOCK:
                step["state"] = "running"
                job["current"] = step["name"]
            try:
                RUNNERS[step["name"]](job)
            except Exception as exc:
                if step["name"] == DRC_STEP:   # an unchecked board is reported, not failed
                    job["drc"] = dict(NOT_CHECKED, reason=(str(exc) or type(exc).__name__)[:200])
                    job["zones"] = dict(NO_ZONES, empty=[], reason=job["drc"]["reason"])
                    with _LOCK:
                        step["state"] = "done"
                    continue
                message = (str(exc) if isinstance(exc, StepError)
                           else "%s: %s" % (type(exc).__name__, str(exc)[:300]))
            else:
                with _LOCK:
                    step["state"] = "done"
                drc = job["drc"]
                if (step["name"] == DRC_STEP and not job["confirm"]
                        and (drc.get("unrouted") or drc.get("errors")
                             or (job["zones"] or {}).get("empty"))):
                    with _LOCK:
                        job.update(state="needs_confirmation", current=None, ended=time.time())
                    return
                continue
            with _LOCK:
                step["state"] = "failed"
                job.update(state="failed", failed_step=step["name"], message=message,
                           current=None, ended=time.time())
            return
        _collect(job)
        with _LOCK:
            job.update(state="done", current=None, ended=time.time())
    except Exception as exc:
        with _LOCK:
            job.update(state="failed", failed_step=job["current"] or "package",
                       message=str(exc)[:300], current=None, ended=time.time())
    finally:
        shutil.rmtree(job["work"], ignore_errors=True)


def _prune():
    done = sorted((j for j in JOBS.values() if j["state"] != "running"),
                  key=lambda j: j["started"])
    for job in done[:-JOBS_KEPT]:
        JOBS.pop(job["id"], None)
        shutil.rmtree(job["dir"], ignore_errors=True)


def start(root, body):
    house = body.get("house")
    if house not in HOUSES:
        raise api.ApiError(400, "house must be one of: %s" % ", ".join(HOUSES))
    rel = body.get("file") or api.default_file(root, ".kicad_pcb")
    board = api.resolve_rel(root, rel, ".kicad_pcb")
    project = os.path.realpath(root)
    with _LOCK:
        for job in JOBS.values():
            if job["state"] == "running" and job["project"] == project:
                running = job
                break
        else:
            running = None
        if running is None:
            _prune()
            jid = uuid.uuid4().hex[:12]
            folder = os.path.join(FAB_DIR, jid)
            stem = os.path.splitext(os.path.basename(rel))[0]
            try:
                sch = api.resolve_rel(root, stem + ".kicad_sch", ".kicad_sch")
            except api.ApiError:
                try:
                    sch = api.resolve_rel(root, api.default_file(root, ".kicad_sch"), ".kicad_sch")
                except api.ApiError:
                    sch = None
            job = {"id": jid, "state": "running", "house": house, "file": rel, "board": board,
                   "schematic": sch, "project": project, "current": None,
                   "steps": [{"name": n, "state": "pending"} for n in (DRC_STEP,) + HOUSE_STEPS[house]],
                   "confirm": body.get("confirm") is True,
                   "drc": dict(NOT_CHECKED), "zones": None,
                   "started": time.time(), "ended": None, "dir": folder,
                   "work": os.path.join(folder, "work"), "out": os.path.join(folder, "out"),
                   "files": [], "audit": [], "totals": {}, "warnings": [], "failed_step": None, "message": "",
                   "zip_path": None, "zip_name": "%s-%s.zip" % (stem, house)}
            os.makedirs(job["work"])
            os.makedirs(job["out"])
            JOBS[jid] = job
    if running is not None:
        return {"ok": True, "job": public(running), "already_running": True}
    threading.Thread(target=_run, args=(job,), daemon=True).start()
    return {"ok": True, "job": public(job)}


def _state_text(state):
    return ("waiting for confirmation of the DRC result"
            if state == "needs_confirmation" else state)


def _find(jid):
    job = JOBS.get(jid)
    if not job:
        raise api.ApiError(404, "unknown fabrication job")
    return job


def status(jid):
    return {"ok": True, "job": public(_find(jid))}


def download(jid, name):
    """(bytes, file name) of one generated file of a finished job."""
    job = _find(jid)
    if job["state"] != "done":
        raise api.ApiError(409, "the job is %s: it has no files" % _state_text(job["state"]))
    if not isinstance(name, str):
        raise api.ApiError(404, "no such file in this job")
    folder = job["out"]
    if name not in {f["name"] for f in job["files"]}:
        if name not in {e["file"] for e in _cached_layers(job)}:
            raise api.ApiError(404, "no such file in this job")
        folder = os.path.join(job["dir"], LAYERS_DIR)
    with open(os.path.join(folder, name), "rb") as fh:
        return fh.read(), os.path.basename(name)


def _cached_layers(job):
    """The manifest's layer entries of a job, [] while nothing was rendered."""
    try:
        with open(os.path.join(job["dir"], LAYERS_DIR, "manifest.json"), encoding="utf-8") as fh:
            return json.load(fh)["layers"]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def layers(jid):
    """The rendered layers of a finished job; the first call renders them, later calls reuse the cache."""
    job = _find(jid)
    if job["state"] != "done":
        raise api.ApiError(409, "the job is %s: it has no layers" % _state_text(job["state"]))
    with _LAYERS_LOCK:
        entries = _cached_layers(job)
        if not entries:
            folder = os.path.join(job["dir"], LAYERS_DIR)
            tmp = folder + ".tmp"
            shutil.rmtree(tmp, ignore_errors=True)
            try:
                result = gerber_svg.render(job["out"], tmp, origin=kicad_fab.aux_origin(job["board"]))
                entries = [{"layer": e["layer"], "file": e["file"], "bounds": e["bounds"]}
                           for e in result["layers"]]
                with open(os.path.join(tmp, "manifest.json"), "w", encoding="utf-8") as fh:
                    json.dump({"layers": entries}, fh)
            except ImportError:
                shutil.rmtree(tmp, ignore_errors=True)
                raise api.ApiError(501, gerber_svg.MISSING_MESSAGE)
            except Exception as e:
                shutil.rmtree(tmp, ignore_errors=True)
                raise api.ApiError(500, str(e) if isinstance(e, ValueError)
                                   else "could not render the layers: %s" % e)
            shutil.rmtree(folder, ignore_errors=True)
            os.rename(tmp, folder)
    base = PREFIX + job["id"]
    return {"ok": True, "layers": [dict(e, url="%s/file?name=%s" % (base, _quote(e["file"])))
                                   for e in entries]}


def zip_bytes(jid):
    job = _find(jid)
    if job["state"] != "done" or not job["zip_path"]:
        raise api.ApiError(409, "the job is %s: it has no ZIP" % _state_text(job["state"]))
    with open(job["zip_path"], "rb") as fh:
        return fh.read(), job["zip_name"]


def wait(jid, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        if JOBS[jid]["state"] != "running":
            return public(JOBS[jid])
        time.sleep(0.02)
    raise TimeoutError("fabrication job still running")

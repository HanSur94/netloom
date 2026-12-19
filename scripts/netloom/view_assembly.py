"""Assembly routes of the v1 API (#426; the model is assembly.py).

  GET  /api/v1/assembly                    {files: [<name>.assembly.json], boards: [pcb files of the project]}
  GET  /api/v1/assembly/file?file=REL      the assembly with each board's outline, connectors,
                                           holes and revision, plus the checks across boards
  POST /api/v1/assembly/new                {name, boards?: [pcb]} -> the new file, resolved; without
                                           `boards` every board of the project is added, side by side
  POST /api/v1/assembly/save               {file, assembly} -> resolved (only the assembly file is written)
  POST /api/v1/assembly/add-board          {file, pcb | new: name, place?: beside|stacked|later, on?: board id}
                                           -> resolved; `new` writes <name>/<name>.kicad_{pro,sch,pcb} first
  POST /api/v1/assembly/suggest            {file, from: {board, ref}, to: {board, ref}}
                                           -> {wires, unmatched_from, unmatched_to}: a pin map by net names
  POST /api/v1/assembly/enclosure/export   {file, format: step|stl|glb} -> {job}: the enclosure built with
                                           build123d (optional, requirements-enclosure.txt) in a background job;
                                           GET /api/v1/assembly/enclosure/export/<id>[/download] -> <name>-gehaeuse.<format>
  POST /api/v1/assembly/enclosure          {file} -> the enclosure plan (enclosure.py): box, lid, standoffs and
                                           connector openings from the assembly's `enclosure` parameters;
                                           read-only, needs no CAD library
  POST /api/v1/assembly/export             {file, format: step} -> job; GET /api/v1/assembly/export/ID[/download]
                                           (view_export's registry). Each board is exported by kicad-cli with its
                                           outline centre as origin, then FreeCAD (freecadcmd, NETLOOM_FREECAD
                                           overrides) places them in one STEP; without FreeCAD the download is a
                                           zip of the boards' STEP files with the placements.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile

import assembly
import enclosure
import enclosure_cad
import view_api_v1 as api
import view_export

FREECAD_TIMEOUT = 600
FREECAD_CANDIDATES = ("freecadcmd", "FreeCADCmd")
FREECAD_APP = "/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd"

# Run by freecadcmd: import each board's STEP, place it, write one STEP.
FREECAD_SCRIPT = r'''
import json, os
import FreeCAD, Import
spec = json.load(open(os.environ["NETLOOM_ASM_SPEC"], encoding="utf-8"))
doc = FreeCAD.newDocument("assembly")
placed = []
for b in spec["boards"]:
    before = set(o.Name for o in doc.Objects)
    Import.insert(b["step"], doc.Name)
    new = [o for o in doc.Objects if o.Name not in before]
    roots = [o for o in new if not [p for p in o.InList if p.Name not in before]]
    # yaw about z, then pitch about y, then roll about x: assembly.rotation()
    pl = FreeCAD.Placement(FreeCAD.Vector(b["x"], b["y"], b["z"]),
                           FreeCAD.Rotation(b["rot"], b.get("ry", 0.0), b.get("rx", 0.0)))
    for o in roots:
        o.Placement = pl.multiply(o.Placement)
        o.Label = b["name"] if len(roots) == 1 else b["name"] + " " + o.Label
    placed += roots
doc.recompute()
Import.export(placed, spec["out"])
'''


def _load_board(root):
    def load(rel):
        doc = api.document(root, "pcb", rel)
        path = api.resolve_rel(root, rel, ".kicad_pcb")
        with open(path, encoding="utf-8", errors="replace") as fh:
            thickness = assembly.board_thickness(fh.read(20000))
        return doc, thickness
    return load


def resolved(root, rel):
    return assembly.resolve(root, rel, _load_board(root))


def _pcb_files(root):
    return [f for f in api.design_files(root) if f.endswith(".kicad_pcb")]


def get(path, qs, root):
    try:
        if path == "/api/v1/assembly":
            return {"ok": True, "files": assembly.files(root), "boards": _pcb_files(root),
                    "cable_types": assembly.cable_types()}
        if path == "/api/v1/assembly/file":
            return resolved(root, (qs.get("file") or [""])[0])
    except assembly.AssemblyError as exc:
        raise api.ApiError(exc.status, str(exc))
    raise api.ApiError(404, "unknown endpoint")


def _infos(root, data):
    load = _load_board(root)
    out = {}
    for b in data["boards"]:
        try:
            doc, t = load(b["pcb"])
            out[b["id"]] = assembly.board_info(doc, t)
        except Exception:
            out[b["id"]] = None
    return out


def _new(root, body):
    name = body.get("name")
    pcbs = body.get("boards")
    if pcbs is None:
        pcbs = _pcb_files(root)
    if not isinstance(pcbs, list) or len(pcbs) > assembly.MAX_BOARDS:
        raise api.ApiError(400, "boards must be a list of .kicad_pcb paths")
    load = _load_board(root)
    data = {"schema": assembly.SCHEMA, "name": name, "boards": [], "cables": []}
    infos = {}
    for pcb in pcbs:
        api.resolve_rel(root, pcb, ".kicad_pcb")
        doc, t = load(pcb)
        info = assembly.board_info(doc, t)
        bid = assembly.unique_id(assembly.board_id(pcb), data["boards"])
        place = assembly.next_to(data, infos, info)
        data["boards"].append({"id": bid, "name": assembly.board_name(pcb), "pcb": pcb, "place": place})
        infos[bid] = info
    rel = assembly.create(root, name, data["boards"])
    return resolved(root, rel)


def _new_board(root, name):
    """Write <name>/<name>.kicad_{pro,sch,pcb}; returns the board's path."""
    import project_new
    if not isinstance(name, str) or not project_new.NAME_RE.fullmatch(name) or name.startswith("."):
        raise api.ApiError(400, "board name: letters, digits, '.', '_' and '-' only")
    folder = os.path.join(root, name)
    if os.path.exists(folder):
        raise api.ApiError(409, "%s/ exists: add it as a board of the project instead" % name)
    os.makedirs(folder)
    project_new.create(folder, name=name)
    return "%s/%s.kicad_pcb" % (name, name)


def _add_board(root, body):
    rel = body.get("file")
    data = assembly.load(root, rel)
    if len(data["boards"]) >= assembly.MAX_BOARDS:
        raise api.ApiError(400, "an assembly holds at most %d boards" % assembly.MAX_BOARDS)
    pcb = _new_board(root, body["new"]) if body.get("new") else body.get("pcb")
    api.resolve_rel(root, pcb, ".kicad_pcb")
    if any(b["pcb"] == pcb for b in data["boards"]):
        raise api.ApiError(409, "%s is already in the assembly" % pcb)
    infos = _infos(root, data)
    doc, t = _load_board(root)(pcb)
    info = assembly.board_info(doc, t)
    mode = body.get("place") or "beside"
    if mode == "stacked":
        base = next((b for b in data["boards"] if b["id"] == body.get("on")), data["boards"][0] if data["boards"] else None)
        if base is None or infos.get(base["id"]) is None:
            raise api.ApiError(400, "stacked needs a board to stand on")
        place = assembly.stacked_on(base["place"], infos[base["id"]], info)
    elif mode == "later":
        box = [assembly.footprint_box(i, b["place"]) for b in data["boards"] for i in [infos.get(b["id"])] if i]
        low = min((bx[1] for bx in box), default=0.0)
        place = {"x": 0.0, "y": low - 20.0 - info["size"][1] / 2, "z": 0.0, "rot": 0.0}
    elif mode == "beside":
        place = assembly.next_to(data, infos, info)
    else:
        raise api.ApiError(400, "place must be beside, stacked or later")
    entry = {"id": assembly.unique_id(assembly.board_id(pcb), data["boards"]),
             "name": _name(body.get("name")) or assembly.board_name(pcb), "pcb": pcb, "place": place}
    if body.get("source"):
        entry["source"] = body["source"]
    data["boards"].append(entry)
    assembly.save(root, rel, data)
    return resolved(root, rel)


def _name(v):
    return v.strip()[:80] if isinstance(v, str) else ""


def _suggest(root, body):
    data = assembly.load(root, body.get("file"))
    load = _load_board(root)
    pads, conns = {}, {}
    for side in ("from", "to"):
        end = body.get(side) or {}
        board = next((b for b in data["boards"] if b["id"] == end.get("board")), None)
        if board is None:
            raise api.ApiError(400, "%s.board must name a board of the assembly" % side)
        doc, thickness = load(board["pcb"])
        found = assembly.footprint_pads(doc, end.get("ref"))
        if found is None:
            raise api.ApiError(404, "%s has no part %s" % (board["name"], end.get("ref")))
        pads[side] = found
        info = assembly.board_info(doc, thickness)
        conns[side] = next((c for c in info["connectors"] if c["ref"] == end.get("ref")), None)
    out = assembly.suggest_wires(pads["from"], pads["to"])
    out["ok"] = True
    out["from_pads"], out["to_pads"] = pads["from"], pads["to"]
    out["type"] = assembly.suggest_type(conns["from"], conns["to"])
    return out


def post(path, body, root):
    try:
        if path == "/api/v1/assembly/new":
            return _new(root, body)
        if path == "/api/v1/assembly/save":
            rel = body.get("file")
            assembly.load(root, rel)             # only an existing assembly is overwritten
            assembly.save(root, rel, body.get("assembly"))
            return resolved(root, rel)
        if path == "/api/v1/assembly/add-board":
            return _add_board(root, body)
        if path == "/api/v1/assembly/suggest":
            return _suggest(root, body)
        if path == "/api/v1/assembly/enclosure":
            rel = body.get("file")
            return enclosure.plan(assembly.load(root, rel), _load_board(root))
        if path == "/api/v1/assembly/enclosure/export":
            return start_enclosure_export(root, body)
        if path == "/api/v1/assembly/export":
            return start_export(root, body)
    except assembly.AssemblyError as exc:
        raise api.ApiError(exc.status, str(exc))
    except (KeyError, TypeError) as exc:
        raise api.ApiError(400, "bad request: %s" % exc)
    raise api.ApiError(404, "unknown endpoint")


# ---- enclosure export --------------------------------------------------------- #

ENCLOSURE_CTYPES = {"step": "model/step", "stl": "model/stl", "glb": "model/gltf-binary"}


def start_enclosure_export(root, body):
    """Start a job that builds the enclosure of an assembly with build123d and writes it."""
    fmt = body.get("format")
    if not isinstance(fmt, str) or fmt not in ENCLOSURE_CTYPES:
        raise api.ApiError(400, "format must be step, stl or glb")
    try:
        enclosure_cad.available()
    except enclosure_cad.EnclosureCadError as exc:
        raise api.ApiError(501, str(exc))
    rel = body.get("file")
    plan = enclosure.plan(assembly.load(root, rel), _load_board(root))
    stem = os.path.basename(rel[:-len(assembly.SUFFIX)])
    job = view_export._new_job("enclosure", view_export.ENCLOSURE_PREFIX, fmt, rel,
                               "%s-gehaeuse.%s" % (stem, fmt), ENCLOSURE_CTYPES[fmt])
    threading.Thread(target=_run_enclosure_export, args=(job, plan), daemon=True).start()
    return {"ok": True, "job": view_export.public(job)}


def _run_enclosure_export(job, plan):
    try:
        os.makedirs(view_export.EXPORT_DIR, exist_ok=True)
        out = os.path.join(view_export.EXPORT_DIR, "%s-gehaeuse.%s" % (job["id"], job["format"]))
        view_export._phase(job, "building the enclosure")
        enclosure_cad.write(plan, out, job["format"])
        view_export._finish(job, "done", path=out)
    except Exception as exc:  # the job must never stay running
        view_export._finish(job, "failed", "enclosure export failed: %s" % exc)


# ---- STEP export -------------------------------------------------------------- #

def find_freecad():
    env = os.environ.get("NETLOOM_FREECAD")
    if env:
        return env if os.path.isfile(env) else None
    for name in FREECAD_CANDIDATES:
        hit = shutil.which(name)
        if hit:
            return hit
    return FREECAD_APP if os.path.isfile(FREECAD_APP) else None


def step_placement(info, place):
    """FreeCAD placement of a board's STEP exported with its outline centre as origin.
    KiCad's STEP has y pointing up, so the assembly y flips and a turn keeps its sense."""
    return {"x": place["x"], "y": -place["y"], "z": place["z"], "rot": place["rot"],
            "rx": place.get("rx", 0.0), "ry": place.get("ry", 0.0)}


def start_export(root, body):
    if body.get("format", "step") != "step":
        raise api.ApiError(400, "format must be step (the GLB is made in the browser)")
    rel = body.get("file")
    res = resolved(root, rel)
    boards = [(b, res["boards"][b["id"]]) for b in res["assembly"]["boards"] if res["boards"].get(b["id"])]
    if not boards:
        raise api.ApiError(400, "no readable board in the assembly")
    stem = rel[:-len(assembly.SUFFIX)]
    job = view_export._new_job("assembly", view_export.ASSEMBLY_PREFIX, "step", rel,
                               stem + ".step", "model/step")
    paths = [(b, info, api.resolve_rel(root, b["pcb"], ".kicad_pcb")) for b, info in boards]
    threading.Thread(target=_run_export, args=(job, paths, stem), daemon=True).start()
    return {"ok": True, "job": view_export.public(job)}


def _run_export(job, boards, stem):
    work = tempfile.mkdtemp(prefix="netloom-asm-")
    try:
        cli = api.find_tool("kicad_cli")
        if not cli:
            return view_export._finish(job, "failed", "kicad-cli not installed")
        spec = {"boards": [], "out": os.path.join(work, stem + ".step")}
        for n, (b, info, path) in enumerate(boards, 1):
            view_export._phase(job, "exporting %s (%d of %d)" % (b["name"], n, len(boards)))
            copy = os.path.join(work, "b%d-%s" % (n, os.path.basename(path)))
            with open(path, encoding="utf-8") as fh:
                text = api.resolve_models(fh.read(), os.path.dirname(os.path.realpath(path)))
            with open(copy, "w", encoding="utf-8") as fh:
                fh.write(text)
            out = os.path.join(work, "%s.step" % re.sub(r"[^A-Za-z0-9_-]", "_", b["id"]))
            origin = "%.4fx%.4fmm" % tuple(info["center"])
            cmd = [cli, "pcb", "export", "step", "--subst-models", "--user-origin", origin,
                   "-f", "-o", out, copy]
            if not view_export._exec(job, cmd, "STEP export of %s" % b["name"], out):
                return
            spec["boards"].append(dict(step=out, name=b["name"], **step_placement(info, b["place"])))
        os.makedirs(view_export.EXPORT_DIR, exist_ok=True)
        freecad = find_freecad()
        if freecad:
            view_export._phase(job, "joining the boards in FreeCAD")
            spec_path = os.path.join(work, "spec.json")
            script = os.path.join(work, "join.py")
            with open(spec_path, "w", encoding="utf-8") as fh:
                json.dump(spec, fh)
            with open(script, "w", encoding="utf-8") as fh:
                fh.write(FREECAD_SCRIPT)
            env = dict(os.environ, NETLOOM_ASM_SPEC=spec_path)
            try:
                proc = subprocess.run([freecad, script], capture_output=True, text=True,
                                      timeout=FREECAD_TIMEOUT, env=env, cwd=work)
            except subprocess.TimeoutExpired:
                return view_export._finish(job, "failed", "FreeCAD took longer than %ds" % FREECAD_TIMEOUT)
            if proc.returncode == 0 and os.path.isfile(spec["out"]) and os.path.getsize(spec["out"]):
                final = os.path.join(view_export.EXPORT_DIR, job["id"] + ".step")
                shutil.move(spec["out"], final)
                job["path"] = final
                return view_export._finish(job, "done")
            tail = (proc.stderr or proc.stdout or "")[-300:]
            return view_export._finish(job, "failed", "FreeCAD could not join the boards: %s" % tail)
        view_export._phase(job, "packing the boards (FreeCAD not installed)")
        final = os.path.join(view_export.EXPORT_DIR, job["id"] + ".zip")
        with zipfile.ZipFile(final, "w", zipfile.ZIP_DEFLATED) as z:
            for b in spec["boards"]:
                z.write(b["step"], os.path.basename(b["step"]))
            z.writestr("placements.json", json.dumps(
                {"note": "Each STEP has its board's outline centre as origin. Move it by x, y, z (mm) "
                         "and turn it by rot degrees about z to put it in place. Install FreeCAD to get "
                         "one STEP of the whole assembly.",
                 "boards": [{k: b[k] for k in ("name", "x", "y", "z", "rot")} | {"file": os.path.basename(b["step"])}
                            for b in spec["boards"]]}, indent=2))
        job["path"] = final
        job["filename"] = stem + "-step.zip"
        job["ctype"] = "application/zip"
        view_export._finish(job, "done")
    except Exception as exc:  # the job must never stay running
        view_export._finish(job, "failed", "assembly export failed: %s" % exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)

"""Export jobs of the v1 API through kicad-cli: a board as STEP or VRML (3D), and a
schematic or board as PDF or SVG (render), and a board as DXF.

kicad-cli runs in a background thread; the client starts a job, polls its
state and downloads the file. Jobs live in this process only, and the
exported files sit under ~/.netloom (never inside the project, so they are
neither design files nor a doc-changed event).

  POST /api/v1/pcb/export3d {file, format: step|vrml}   -> {job}
  GET  /api/v1/pcb/export3d/<id>                        -> {job}
  GET  /api/v1/pcb/export3d/<id>/download               -> the file

  POST /api/v1/pcb/export-render {file, format: pdf|svg|dxf, layers?} -> {job}
       (dxf: boards only, millimetres; layers default Edge.Cuts, per_layer? true with
       several layers downloads <design>-dxf.zip, drill_holes? adds the drill shapes)
  GET  /api/v1/pcb/export-render/<id>[/download]        (same; a board SVG and a
       multi-sheet schematic SVG download as <design>-svg.zip)

  POST /api/v1/pcb/export-handoff {file: .kicad_pro|.kicad_sch|.kicad_pcb} -> {job}
  GET  /api/v1/pcb/export-handoff/<id>[/download]       (a whole design as
       <design>-handoff.zip for another EDA tool; the job record has `warnings`)

The enclosure export (view_assembly.py) adds POST /api/v1/assembly/enclosure/export and
GET /api/v1/assembly/enclosure/export/<id>[/download] to the same registry.

All kinds share one job registry; each route only answers for jobs of its own kind.
"""

import glob
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile

import fab_layers
import view_api_v1 as api

EXPORT_DIR = os.path.join(os.path.expanduser("~"), ".netloom", "exports")
EXPORT_TIMEOUT = 600
FORMATS = {"step": ".step", "vrml": ".wrl"}
CTYPES = {"step": "model/step", "vrml": "model/vrml"}
PREFIX = "/api/v1/pcb/export3d/"
RENDER_PREFIX = "/api/v1/pcb/export-render/"
ASSEMBLY_PREFIX = "/api/v1/assembly/export/"     # jobs started by view_assembly
HANDOFF_PREFIX = "/api/v1/pcb/export-handoff/"
ENCLOSURE_PREFIX = "/api/v1/assembly/enclosure/export/"   # jobs started by view_assembly
ROUTES = ((PREFIX, "3d"), (RENDER_PREFIX, "render"), (ASSEMBLY_PREFIX, "assembly"),
          (HANDOFF_PREFIX, "handoff"), (ENCLOSURE_PREFIX, "enclosure"))
# KiCad's fixed layer names (the inner copper layers come from the board itself)
STD_LAYER_NAMES = frozenset(
    ["F.Cu", "B.Cu", "F.Adhes", "B.Adhes", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS",
     "F.Mask", "B.Mask", "Dwgs.User", "Cmts.User", "Eco1.User", "Eco2.User", "Edge.Cuts",
     "Margin", "F.CrtYd", "B.CrtYd", "F.Fab", "B.Fab"] + ["User.%d" % n for n in range(1, 10)])
DXF_CTYPE = "image/vnd.dxf"
RENDER_DEFAULT_TAIL = ["F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]

JOBS = {}                      # id -> job record
_LOCK = threading.Lock()


def public(job):
    """The client's view of a job record (elapsed time is the progress)."""
    with _LOCK:
        end = job["ended"] or time.time()
        out = {"id": job["id"], "state": job["state"], "format": job["format"],
               "file": job["file"], "phase": job["phase"],
               "elapsed_s": round(end - job["started"], 1)}
        if job["state"] == "done":
            out["download"] = job["prefix"] + job["id"] + "/download"
            out["filename"] = job["filename"]
        if "warnings" in job:
            out["warnings"] = list(job["warnings"])
        if job["state"] == "failed":
            out["message"] = job["message"]
        return out


def _finish(job, state, message="", **fields):
    with _LOCK:
        job.update(state=state, message=message, phase=state, ended=time.time(), **fields)


def _phase(job, phase):
    with _LOCK:
        job["phase"] = phase


def _exec(job, cmd, label, out=None):
    """Run kicad-cli. On a timeout, a non-zero exit or (when `out` is a file path) a
    missing file, fail the job with a message that says which and return False."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=EXPORT_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        tail = exc.stderr or exc.stdout or b""
        tail = tail.decode("utf-8", "replace") if isinstance(tail, bytes) else tail
        _finish(job, "failed", "%s exceeded the time limit (%ds): %s"
                % (label, EXPORT_TIMEOUT, tail[-300:]))
        return False
    if proc.returncode != 0 or (out and not os.path.isfile(out)):
        why = "kicad-cli exit %d" % proc.returncode if proc.returncode else "no file produced"
        _finish(job, "failed", "%s failed (%s): %s"
                % (label, why, (proc.stderr or proc.stdout or "")[-300:]))
        return False
    return True


def _run(job, path):
    work = tempfile.mkdtemp(prefix="netloom-export-")
    try:
        cli = api.find_tool("kicad_cli")
        if not cli:
            return _finish(job, "failed", "kicad-cli not installed")
        _phase(job, "preparing models")
        board = os.path.join(work, os.path.basename(path))
        with open(path, encoding="utf-8") as fh:
            text = api.resolve_models(fh.read(), os.path.dirname(os.path.realpath(path)))
        with open(board, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.makedirs(EXPORT_DIR, exist_ok=True)
        out = os.path.join(EXPORT_DIR, job["id"] + FORMATS[job["format"]])
        cmd = [cli, "pcb", "export", job["format"], "-f", "-o", out]
        if job["format"] == "step":
            cmd.insert(4, "--subst-models")
        _phase(job, "kicad-cli exporting")
        if not _exec(job, cmd + [board], "3D export", out):
            return
        job["path"] = out
        _finish(job, "done")
    except Exception as exc:  # the job must never stay running
        _finish(job, "failed", "3D export failed: %s" % exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _new_job(kind, prefix, fmt, rel, filename, ctype):
    job = {"id": uuid.uuid4().hex, "kind": kind, "prefix": prefix, "state": "running",
           "format": fmt, "file": rel, "phase": "queued", "started": time.time(),
           "ended": None, "message": "", "filename": filename, "ctype": ctype}
    with _LOCK:
        JOBS[job["id"]] = job
    return job


def start(root, body):
    fmt = body.get("format")
    if fmt not in FORMATS:
        raise api.ApiError(400, "format must be step or vrml")
    rel = body.get("file")
    path = api.resolve_rel(root, rel, ".kicad_pcb")
    job = _new_job("3d", PREFIX, fmt, rel,
                   os.path.basename(rel)[:-len(".kicad_pcb")] + FORMATS[fmt], CTYPES[fmt])
    threading.Thread(target=_run, args=(job, path), daemon=True).start()
    return {"ok": True, "job": public(job)}


def board_layers(board_path, requested, default=None):
    """Layers of a board render: `requested` (list or comma string) checked against the
    board, else `default`, else copper (inner layers included), silkscreen, mask and
    Edge.Cuts."""
    inner = fab_layers.inner_layers(board_path)
    if not requested:
        if default:
            return list(default)
        return ["F.Cu"] + inner + ["B.Cu"] + RENDER_DEFAULT_TAIL
    names = requested.split(",") if isinstance(requested, str) else requested
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise api.ApiError(400, "layers must be a list of layer names")
    names = [n.strip() for n in names]
    for name in names:
        if name not in STD_LAYER_NAMES and name not in inner:
            raise api.ApiError(400, "unknown layer: %s" % name)
    return names


def _is_copper(layer):
    return layer in ("F.Cu", "B.Cu") or (layer.startswith("In") and layer.endswith(".Cu"))


def _render_cmd(cli, job, path, work, layers, dxf=None):
    """(command, output) of one render; the output is a file (pdf, dxf in one file) or a
    directory (svg, dxf per layer). `dxf` is {"per_layer", "drill_holes"} for a DXF."""
    sch = layers is None
    if job["format"] == "dxf":
        cmd = [cli, "pcb", "export", "dxf", "--ou", "mm", "--layers", ",".join(layers),
               "--drill-shape-opt", "2" if dxf["drill_holes"] else "0"]
        if any(_is_copper(n) for n in layers):
            cmd.append("--use-contours")
        if dxf["per_layer"] and len(layers) > 1:
            out = os.path.join(work, "dxf")
            return cmd + ["--mode-multi", "-o", out, path], out
        out = os.path.join(work, "out.dxf")
        return cmd + ["--mode-single", "-o", out, path], out
    cmd = [cli, "sch" if sch else "pcb", "export", job["format"]]
    if job["format"] == "pdf":
        out = os.path.join(EXPORT_DIR, job["id"] + ".pdf")
        if not sch:
            cmd += ["--mode-multipage", "--layers", ",".join(layers)]
    else:
        out = os.path.join(work, "svg")
        if not sch:
            cmd += ["--mode-multi", "--layers", ",".join(layers)]
    return cmd + ["-o", out, path], out


def _package_svgs(job, svgs, single):
    """The SVG files of a render as the download: one file, or a zip of them all."""
    if single and len(svgs) == 1:
        out = os.path.join(EXPORT_DIR, job["id"] + ".svg")
        shutil.copyfile(svgs[0], out)
        return out
    out = os.path.join(EXPORT_DIR, job["id"] + "-svg.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for svg in svgs:
            zf.write(svg, os.path.basename(svg))
    return out


def _package_dxfs(job, dxfs):
    """The per-layer DXF files of a render as one zip."""
    out = os.path.join(EXPORT_DIR, job["id"] + "-dxf.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for dxf in dxfs:
            zf.write(dxf, os.path.basename(dxf))
    return out


def _run_render(job, path, layers, design, dxf=None):
    """`layers` is None for a schematic."""
    work = tempfile.mkdtemp(prefix="netloom-export-")
    try:
        cli = api.find_tool("kicad_cli")
        if not cli:
            return _finish(job, "failed", "kicad-cli not installed")
        os.makedirs(EXPORT_DIR, exist_ok=True)
        cmd, out = _render_cmd(cli, job, path, work, layers, dxf)
        _phase(job, "kicad-cli exporting")
        single_file = job["format"] == "pdf" or (job["format"] == "dxf" and out.endswith(".dxf"))
        if not _exec(job, cmd, "render export", out if single_file else None):
            return
        fields = {}
        if job["format"] == "dxf":
            dxfs = [out] if single_file else sorted(glob.glob(os.path.join(out, "*.dxf")))
            if not dxfs:
                return _finish(job, "failed", "render export failed (no file produced)")
            _phase(job, "packaging")
            if single_file:
                final = os.path.join(EXPORT_DIR, job["id"] + ".dxf")
                shutil.copyfile(out, final)
            else:
                final = _package_dxfs(job, dxfs)
                fields = {"filename": design + "-dxf.zip", "ctype": "application/zip"}
            return _finish(job, "done", path=final, **fields)
        if job["format"] == "svg":
            svgs = sorted(glob.glob(os.path.join(out, "*.svg")))
            if not svgs:
                return _finish(job, "failed", "render export failed (no file produced)")
            _phase(job, "packaging")
            out = _package_svgs(job, svgs, single=layers is None)
            if out.endswith(".zip"):
                fields = {"filename": design + "-svg.zip", "ctype": "application/zip"}
        _finish(job, "done", path=out, **fields)
    except Exception as exc:  # the job must never stay running
        _finish(job, "failed", "render export failed: %s" % exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def start_render(root, body):
    """A schematic (.kicad_sch) or board (.kicad_pcb) as PDF or SVG, a board as DXF."""
    fmt = body.get("format")
    msg = "format must be pdf, svg or dxf (dxf for boards only)"
    if fmt not in ("pdf", "svg", "dxf"):
        raise api.ApiError(400, msg)
    rel = body.get("file")
    ext = ".kicad_sch" if isinstance(rel, str) and rel.endswith(".kicad_sch") else ".kicad_pcb"
    if fmt == "dxf" and ext != ".kicad_pcb":
        raise api.ApiError(400, msg)
    path = api.resolve_rel(root, rel, ext)
    layers = (board_layers(path, body.get("layers"), ["Edge.Cuts"] if fmt == "dxf" else None)
              if ext == ".kicad_pcb" else None)
    design = os.path.basename(rel)[:-len(ext)]
    dxf = {"per_layer": body.get("per_layer") is True,
           "drill_holes": body.get("drill_holes") is True} if fmt == "dxf" else None
    # a multi-sheet schematic SVG turns into a zip once kicad-cli has run
    job = _new_job("render", RENDER_PREFIX, fmt, rel, design + "." + fmt,
                   {"svg": "image/svg+xml", "dxf": DXF_CTYPE}.get(fmt, "application/pdf"))
    threading.Thread(target=_run_render, args=(job, path, layers, design, dxf), daemon=True).start()
    return {"ok": True, "job": public(job)}


# ---- hand-off: a whole design as one ZIP for another EDA tool ---------------- #

NETLIST_FORMATS = (("cadstar", "cdf"), ("orcadpcb2", "net"), ("pads", "net"), ("allegro", "net"))
SHEETFILE_RE = re.compile(r'"Sheet\s?file"\s+"([^"]+)"')
LIB_SUFFIXES = (".kicad_sym", ".kicad_dbl", ".kicad_mod")

README = """\
Hand-off of design "%(name)s" (exported by Netloom)

All design files are in KiCad 10 format.

Which file to open
------------------
- Altium Designer: open kicad/%(name)s.kicad_pro with Altium's KiCad Import Wizard
  (File > Import Wizard > KiCad Design Files).
- Fusion Electronics: uses its KiCad importer on the kicad/ folder.
- Other EDA/CAM tools: import the fab data in fab/ (IPC-2581, ODB++ or GenCAD) together
  with the matching netlist from netlists/ (cadstar, orcadpcb2, pads or allegro).

Notes
-----
- IPC-2581 and ODB++ are fab data (layers, nets, components), not an editable schematic.
- kicad-cli has no EDIF schematic export, so the netlist is the nearest equivalent of
  the schematic for tools that cannot read KiCad files.
- 3D models are copied to kicad/3dmodels/ and the board refers to them relative to the
  project (${KIPRJMOD}).

Contents
--------
%(contents)s
%(problems)s"""


def _cli_step(cmd, out_dir):
    """Run one kicad-cli export. (files written under out_dir, None) or ([], error text)."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=EXPORT_TIMEOUT,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return [], "exceeded the time limit (%ds)" % EXPORT_TIMEOUT
    if proc.returncode != 0:
        return [], "kicad-cli exit %d: %s" % (proc.returncode,
                                             (proc.stderr or proc.stdout or "").strip()[-300:])
    files = [os.path.join(d, f) for d, _, fs in os.walk(out_dir) for f in sorted(fs)]
    return (files, None) if files else ([], "no file produced")


def _sheet_files(sch_path, base, seen):
    """Absolute paths of the sub-sheets (recursively) of a schematic, inside `base` only."""
    try:
        with open(sch_path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return []
    out = []
    for rel in SHEETFILE_RE.findall(text):
        path = os.path.realpath(os.path.join(os.path.dirname(sch_path), rel))
        if path in seen or not path.startswith(base + os.sep) or not os.path.isfile(path):
            continue
        seen.add(path)
        out.append(path)
        out += _sheet_files(path, base, seen)
    return out


def _bundle_models(text, board_dir, models, warnings):
    """Board text with each resolvable 3D model referenced as ${KIPRJMOD}/3dmodels/<file>;
    `models` gets archive name (below kicad/) -> source file."""
    by_src = {}

    def fix(m):
        raw = m.group(1)
        resolved = api.MODEL_RE.match(api.resolve_models('(model "%s"' % raw, board_dir)).group(1)
        if not os.path.isfile(resolved):
            warnings.append("3D model not found, left as %s" % raw)
            return m.group(0)
        if resolved not in by_src:
            name = os.path.basename(resolved)
            while "3dmodels/" + name in models:
                name = "%d_%s" % (len(models), os.path.basename(resolved))
            models["3dmodels/" + name] = resolved
            by_src[resolved] = name
        return '(model "${KIPRJMOD}/3dmodels/%s"' % by_src[resolved]

    return api.MODEL_RE.sub(fix, text)


def _project_files(sch, pcb, pro, base, warnings=None):
    """Archive name (below kicad/) -> source file of the project files, library tables,
    local libraries and sub-sheets; the board's source is filled in by the caller."""
    files = {}
    if pro:
        files[os.path.basename(pro)] = pro
    if sch:
        files[os.path.basename(sch)] = sch
        for sheet in _sheet_files(sch, base, {sch}):
            files[os.path.relpath(sheet, base).replace(os.sep, "/")] = sheet
    dirpath = os.path.dirname(pcb or sch)
    for name in sorted(os.listdir(dirpath)):
        full = os.path.join(dirpath, name)
        if os.path.isfile(full) and (name in ("fp-lib-table", "sym-lib-table")
                                     or name.endswith(LIB_SUFFIXES)):
            files[name] = full
        elif os.path.isdir(full) and name.endswith(".pretty"):
            for d, _, fs in os.walk(full):
                for f in sorted(fs):
                    files[os.path.relpath(os.path.join(d, f), dirpath).replace(os.sep, "/")] = \
                        os.path.join(d, f)
    _table_libraries(dirpath, base, files, warnings if warnings is not None else [])
    return files


URI_RE = re.compile(r'\(uri\s+"((?:[^"\\]|\\.)*)"')


def _table_libraries(dirpath, base, files, warnings):
    """Libraries named by fp-lib-table / sym-lib-table (${KIPRJMOD} or relative paths): those
    inside the design folder join `files` under the same relative path, others get a warning."""
    for table in ("fp-lib-table", "sym-lib-table"):
        try:
            with open(os.path.join(dirpath, table), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        for uri in URI_RE.findall(text):
            if uri.startswith("${KIPRJMOD}"):
                rel = uri[len("${KIPRJMOD}"):].lstrip("/\\")
            elif "${" in uri or "$(" in uri:
                continue        # global library through a KiCad path variable: not ours
            else:
                rel = uri
            path = os.path.realpath(os.path.join(dirpath, rel))
            if not (path == base or path.startswith(base + os.sep)):
                warnings.append("library %s (%s) lies outside the project and was not bundled"
                                % (uri, table))
            elif os.path.isdir(path):
                for d, _, fs in os.walk(path):
                    for f in sorted(fs):
                        full = os.path.join(d, f)
                        files[os.path.relpath(full, base).replace(os.sep, "/")] = full
            elif os.path.isfile(path):
                files[os.path.relpath(path, base).replace(os.sep, "/")] = path
            else:
                warnings.append("library %s (%s) was not found and could not be bundled"
                                % (uri, table))


def _kicad_cli():
    """kicad-cli only if it can really be run (NETLOOM_KICAD_CLI may point nowhere)."""
    cli = api.find_tool("kicad_cli")
    if cli and (shutil.which(cli) or (os.path.isfile(cli) and os.access(cli, os.X_OK))):
        return cli
    return None


def _run_handoff(job, name, sch, pcb, pro):
    work = tempfile.mkdtemp(prefix="netloom-handoff-")
    try:
        cli = _kicad_cli()
        if not cli:
            return _finish(job, "failed", "kicad-cli (KiCad 10) is not installed: install it to export a hand-off")
        warnings, notes, entries = [], [], {}       # entries: archive name -> source file
        models = {}
        design_dir = os.path.dirname(pcb or sch)
        kicad = _project_files(sch, pcb, pro, os.path.realpath(design_dir), warnings)
        if not pro:
            warnings.append("no %s.kicad_pro next to the design: open the schematic or board "
                            "directly" % name)
        if pcb:
            _phase(job, "preparing models")
            with open(pcb, encoding="utf-8") as fh:
                original = fh.read()
            packed = os.path.join(work, "packed", os.path.basename(pcb))
            os.makedirs(os.path.dirname(packed))
            with open(packed, "w", encoding="utf-8") as fh:
                fh.write(_bundle_models(original, os.path.dirname(os.path.realpath(pcb)),
                                        models, warnings))
            kicad[os.path.basename(pcb)] = packed
            # kicad-cli reads a copy whose models are absolute (as the 3D export does)
            board = os.path.join(work, os.path.basename(pcb))
            with open(board, "w", encoding="utf-8") as fh:
                fh.write(api.resolve_models(original, os.path.dirname(os.path.realpath(pcb))))
        notes += ["- " + w for w in warnings]
        entries.update(("kicad/" + n, src) for n, src in kicad.items())
        entries.update(("kicad/" + n, src) for n, src in models.items())

        def step(label, folder, out_name, args):
            _phase(job, label)
            out_dir = os.path.join(work, "out", label.replace(" ", "_"))
            os.makedirs(out_dir)
            files, err = _cli_step(
                [cli] + [out_dir + "/" + out_name if a is None else a for a in args], out_dir)
            if err:
                warnings.append("%s failed: %s" % (label, err))
                notes.append("- Missing %s/%s (%s failed): %s" % (folder, out_name, label, err))
                return
            # kicad-cli may write side files (netlists: part lists); the named one is the export
            files = [f for f in files if os.path.basename(f) == out_name] or files
            entries.update(("%s/%s" % (folder, os.path.basename(f)), f) for f in files)

        if pcb:
            step("IPC-2581 export", "fab", name + "-ipc2581.zip",
                 ["pcb", "export", "ipc2581", "--compress", "-o", None, board])
            step("ODB++ export", "fab", name + "-odb.zip", ["pcb", "export", "odb", "-o", None, board])
            step("GenCAD export", "fab", name + "-gencad.cad",
                 ["pcb", "export", "gencad", "-o", None, board])
            step("STEP export", "fab", name + ".step",
                 ["pcb", "export", "step", "--subst-models", "-f", "-o", None, board])
        else:
            notes.append("- The board files (and fab data) were skipped: the design has no .kicad_pcb.")
        if sch:
            for fmt, ext in NETLIST_FORMATS:
                step("%s netlist" % fmt, "netlists", "%s-%s.%s" % (name, fmt, ext),
                     ["sch", "export", "netlist", "--format", fmt, "--output", None, sch])
        else:
            notes.append("- The netlists were skipped: the design has no .kicad_sch.")

        _phase(job, "packaging")
        text = README % {"name": name, "contents": "\n".join("  " + n for n in sorted(entries)),
                         "problems": "\nProblems\n--------\n" + "\n".join(notes) + "\n" if notes else ""}
        os.makedirs(EXPORT_DIR, exist_ok=True)
        out = os.path.join(EXPORT_DIR, job["id"] + "-handoff.zip")
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("README.txt", text)
            for arc, src in sorted(entries.items()):
                zf.write(src, arc)
        _finish(job, "done", path=out, warnings=warnings)
    except Exception as exc:  # the job must never stay running
        _finish(job, "failed", "hand-off export failed: %s" % exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def start_handoff(root, body):
    """A whole design (given by its .kicad_pro, .kicad_sch or .kicad_pcb) as one ZIP."""
    rel = body.get("file")
    ext = next((e for e in (".kicad_pro", ".kicad_sch", ".kicad_pcb")
                if isinstance(rel, str) and rel.endswith(e)), None)
    if not ext:
        raise api.ApiError(400, "file must be a .kicad_pro, .kicad_sch or .kicad_pcb")
    stem = api.resolve_rel(root, rel, ext)[:-len(ext)]
    found = {e: stem + e if os.path.isfile(stem + e) else None
             for e in (".kicad_pro", ".kicad_sch", ".kicad_pcb")}
    if not found[".kicad_sch"] and not found[".kicad_pcb"]:
        raise api.ApiError(404, "design has neither a .kicad_pcb nor a .kicad_sch")
    if not _kicad_cli():
        raise api.ApiError(503, "kicad-cli (KiCad 10) is not installed: install it to export a hand-off")
    name = os.path.basename(stem)
    job = _new_job("handoff", HANDOFF_PREFIX, "zip", rel, name + "-handoff.zip", "application/zip")
    job["warnings"] = []
    threading.Thread(target=_run_handoff,
                     args=(job, name, found[".kicad_sch"], found[".kicad_pcb"], found[".kicad_pro"]),
                     daemon=True).start()
    return {"ok": True, "job": public(job)}


def _find(jid, kind):
    job = JOBS.get(jid)
    if not job or job["kind"] != kind:
        raise api.ApiError(404, "unknown export job")
    return job


def status(jid, kind="3d"):
    return {"ok": True, "job": public(_find(jid, kind))}


def download(jid, kind="3d"):
    """(bytes, content type, file name) of a finished export."""
    job = _find(jid, kind)
    if job["state"] != "done":
        raise api.ApiError(409, "export is %s, not done" % job["state"])
    with open(job["path"], "rb") as fh:
        return fh.read(), job["ctype"], job["filename"]

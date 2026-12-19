"""Part generator API (v1): datasheet -> draft -> preview -> project library.

  POST /api/v1/parts/gen/start    {part, url} | {part, name, data: base64}
                                  -> {job}            (extraction runs in the background)
  GET  /api/v1/parts/gen/status?job=ID
                                  -> {status: running|done|failed, log: [{step, text}],
                                      draft?, errors, warnings, reason?}
  POST /api/v1/parts/gen/revise   {draft, revision} -> {job}  (like start; revision = field
                                  corrections, or pages / package_hint plus a datasheet
                                  source for a fresh extraction of those pages)
  POST /api/v1/parts/gen/preview  {draft} -> {symbol, footprint, errors, warnings, package}
                                  (writes nothing)
  POST /api/v1/parts/gen/save     {draft[, url | name+data | cached]}
                                  -> {lib_id, symbol, footprint}; a datasheet source
                                  is cached in .netloom/datasheets/ and set as Datasheet

The draft is part data in the `part_schema.json` format (`part_data`).
"""

import base64
import os
import re
import secrets
import shutil
import io
import tempfile
import threading
import time
import zipfile

import datasheet
import part_data
import kicad_sexpr as ks
import part_archive
import part_extract
import part_gen
import part_packages

UPLOAD_BODY_CAP = 28 * 1024 * 1024       # a 20 MiB file as base64 plus the JSON frame
UPLOAD_MAX = 20 * 1024 * 1024
UPLOAD_TYPES = (".pdf", ".png", ".jpg", ".jpeg")
JOB_TTL = 3600                           # s a finished job stays readable
JOBS = {}
LOCK = threading.Lock()
HINT_MAX = 300
PAGES_MAX = 20
SOURCE_KEYS = ("url", "data", "cached")
CONTROL_KEYS = ("package_hint", "pages", "name") + SOURCE_KEYS
JOB_RE = re.compile(r"[0-9a-f]{12}")


class PartGenError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _sweep():
    now = time.time()
    for jid in [j for j, job in JOBS.items()
                if job["status"] != "running" and now - job["ended"] > JOB_TTL]:
        del JOBS[jid]


def _run(jid, work, folder):
    def progress(row):
        with LOCK:
            JOBS[jid]["log"].append({"step": row["step"], "text": row["text"]})
    try:
        out = work(progress)
    except Exception as exc:                 # extract() reports, this is the last net
        out = {"ok": False, "error": "extraction failed: %s" % str(exc)[:200]}
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    with LOCK:
        job = JOBS[jid]
        job["ended"] = time.time()
        if out.get("ok"):
            job.update(status="done", draft=out["draft"], errors=out["errors"],
                       warnings=out["warnings"])
        else:
            job.update(status="failed", reason=out.get("error") or "extraction failed")


def _spawn(part, work, folder):
    jid = secrets.token_hex(6)
    with LOCK:
        _sweep()
        JOBS[jid] = {"status": "running", "log": [], "part": part, "ended": 0.0}
    threading.Thread(target=_run, args=(jid, work, folder),
                     name="netloom-partgen", daemon=True).start()
    return {"ok": True, "job": jid}


def _source(body, root=None):
    """(source for extract(), temp folder or None) of a request; `root` also
    allows a cached datasheet reference."""
    url, data, cached = body.get("url"), body.get("data"), body.get("cached")
    if isinstance(data, str) and data:
        name = os.path.basename(str(body.get("name") or ""))
        ext = os.path.splitext(name)[1].lower()
        if ext not in UPLOAD_TYPES:
            raise PartGenError(400, "upload a PDF or a PNG/JPEG image")
        try:
            blob = base64.b64decode(data, validate=True)
        except ValueError:
            raise PartGenError(400, "data is not valid base64")
        if len(blob) > UPLOAD_MAX:
            raise PartGenError(413, "file over %d MB" % (UPLOAD_MAX >> 20))
        folder = tempfile.mkdtemp(prefix="netloom-partgen-")
        source = os.path.join(folder, "source" + ext)
        with open(source, "wb") as fh:
            fh.write(blob)
        return source, folder
    if isinstance(url, str) and url.strip():
        source = url.strip()
        if not re.match(r"^https?://", source, re.I) or len(source) > 600:
            raise PartGenError(400, "url must be an http(s) link")
        return source, None
    if root is not None and isinstance(cached, str) and cached.strip():
        try:
            return datasheet.pdf_path(root, cached), None
        except datasheet.DatasheetError as exc:
            raise PartGenError(exc.status, str(exc))
    raise PartGenError(400, "give a datasheet url or upload a PDF or image")


def _hints(body):
    """Optional extract() arguments of a request: package_hint, pages."""
    out, hint, pages = {}, body.get("package_hint"), body.get("pages")
    if hint is not None:
        if not isinstance(hint, str) or len(hint) > HINT_MAX:
            raise PartGenError(400, "package_hint: text up to %d characters" % HINT_MAX)
        if hint.strip():
            out["package_hint"] = hint.strip()
    if pages is not None:
        if (not isinstance(pages, list) or not 0 < len(pages) <= PAGES_MAX
                or any(type(n) is not int or n < 1 for n in pages)):
            raise PartGenError(400, "pages: up to %d page numbers, each 1 or more" % PAGES_MAX)
        out["pages"] = pages
    return out


def start(body, root=None):
    part = body.get("part")
    if not isinstance(part, str) or not part.strip() or len(part) > 80:
        raise PartGenError(400, "part: give the part a name (up to 80 characters)")
    hints = _hints(body)
    source, folder = _source(body, root)
    part = part.strip()
    return _spawn(part, lambda progress: part_extract.extract(
        part, source, progress=progress, **hints), folder)


def _keep_pages(new, old):
    """Pins of `new` without a page take it from the pin of `old` with the
    same number, name and type."""
    known = {p["number"]: p for p in old.get("pins") or [] if isinstance(p, dict)
             and "page" in p and "number" in p}
    pins = []
    for pin in new.get("pins") if isinstance(new.get("pins"), list) else []:
        was = known.get(pin.get("number")) if isinstance(pin, dict) else None
        if (was and "page" not in pin and was.get("name") == pin.get("name")
                and was.get("type") == pin.get("type")):
            pin = dict(pin, page=was["page"])
        pins.append(pin)
    return dict(new, pins=pins)


def _findings(draft):
    draft = part_data.normalize(draft)
    report = part_data.validate(draft)
    return {"ok": True, "draft": draft, "errors": report["errors"],
            "warnings": report["warnings"]}


def revise(body, root):
    """Job: corrections laid over a draft, or a fresh extraction of the given pages."""
    old = _draft(body)
    rev = body.get("revision")
    if not isinstance(rev, dict):
        raise PartGenError(400, "revision must be an object")
    part = old.get("part")
    if not isinstance(part, str) or not part.strip():
        raise PartGenError(400, "draft: part is missing")
    hints = _hints(rev)
    carrier = next((b for b in (rev, body) if any(b.get(k) for k in SOURCE_KEYS)), None)
    if hints and carrier is None:
        raise PartGenError(400, "pages / package_hint need a datasheet url, upload or cached file")
    if carrier is not None:
        source, folder = _source(carrier, root)

        def work(progress):
            out = part_extract.extract(part.strip(), source, progress=progress, **hints)
            if not out.get("ok"):
                return out
            return _findings(_keep_pages(out["draft"], old))
        return _spawn(part.strip(), work, folder)
    changes = {k: v for k, v in rev.items() if k not in CONTROL_KEYS}

    def work(progress):
        new = dict(old, **changes)
        return _findings(_keep_pages(new, old))
    return _spawn(part.strip(), work, None)


def status(jid):
    if not isinstance(jid, str) or not JOB_RE.fullmatch(jid):
        raise PartGenError(400, "bad job id")
    with LOCK:
        job = JOBS.get(jid)
        if job is None:
            raise PartGenError(404, "unknown job")
        out = {"ok": True, "job": jid, "status": job["status"], "part": job["part"],
               "log": list(job["log"]), "errors": list(job.get("errors") or []),
               "warnings": list(job.get("warnings") or [])}
        if job["status"] == "done":
            out["draft"] = job["draft"]
        if job["status"] == "failed":
            out["reason"] = job["reason"]
        return out


def _draft(body):
    draft = body.get("draft")
    if not isinstance(draft, dict):
        raise PartGenError(400, "draft must be an object")
    return part_data.normalize(draft)


def _origins(draft):
    """Datasheet origins of a draft: pin pages and dimension sources (only those given)."""
    out = {}
    pages = {str(p["number"]): p["page"] for p in draft.get("pins") or []
             if isinstance(p, dict) and "page" in p and "number" in p}
    if pages:
        out["pin_pages"] = pages
    sources = (draft.get("dims") or {}).get("sources") if isinstance(draft.get("dims"), dict) else None
    if isinstance(sources, dict) and sources:
        out["dim_sources"] = {k: ("standard table" if v.get("standard_table") else v.get("page"))
                              for k, v in sources.items() if isinstance(v, dict)}
    return out


def preview(body, root):
    """Drawing data of a draft and its findings; nothing is written."""
    import view_commands
    from netloomcore import sexpr as ks
    draft = _draft(body)
    report = part_data.validate(draft)
    out = {"ok": True, "errors": report["errors"], "warnings": report["warnings"],
           "symbol": None, "footprint": None,
           "package": part_packages.canonical(draft.get("package")) or ""}
    dims, source, _problem = (part_data.package_dims(draft)
                              if isinstance(draft.get("pins"), list) else (None, None, None))
    out["dims_source"] = source or ""
    out.update(_origins(draft))
    if dims:
        out["dims"] = {"layout": dims.get("layout") or "single", "pad_count": dims["pad_count"],
                       "pitch_mm": dims.get("pitch"), "pad_size_mm": [dims["pad_w"], dims["pad_h"]],
                       "body_size_mm": [dims["body_w"], dims["body_h"]],
                       "row_span_mm": dims.get("span"), "smd": dims["smd"],
                       "exposed_pad_mm": dims.get("ep")}
    schema_ok = not any(not e.startswith(("package ", "dims is missing", "a dual", "a quad"))
                        and not e.startswith("duplicate pin") for e in report["errors"])
    if not schema_ok:
        return out
    facts = {"mpn": draft["part"], "lcsc": "", "manufacturer": "", "datasheet": "",
             "package": out["package"] or str(draft.get("package") or ""),
             "pins": sorted(draft["pins"], key=lambda p: p["number"]), "dims": dims}
    try:
        name, text = part_gen.gen_symbol(facts, "")
        out["symbol"] = view_commands.symbol_preview_node(ks.parse(text), "parts:" + name)
        if dims:
            fp_name, fp_text = part_gen.gen_footprint(facts)
            out["footprint"] = view_commands.footprint_preview_node(
                ks.parse(fp_text), "parts:" + fp_name)
    except Exception as exc:
        out["errors"] = out["errors"] + ["preview failed: %s" % str(exc)[:160]]
    return out


def _stage_sheet(body, root, folder):
    """Local PDF of the datasheet source of a save request (or None) and the
    Datasheet property it earns; nothing is written into the project."""
    url, data, cached = body.get("url"), body.get("data"), body.get("cached")
    try:
        if isinstance(data, str) and data:
            try:
                blob = base64.b64decode(data, validate=True)
            except ValueError:
                raise PartGenError(400, "data is not valid base64")
            if len(blob) > UPLOAD_MAX:
                raise PartGenError(413, "file over %d MB" % (UPLOAD_MAX >> 20))
            path = os.path.join(folder, "upload.pdf")
            with open(path, "wb") as fh:
                fh.write(blob)
            prop = None
        elif isinstance(url, str) and url.strip():
            url = url.strip()
            if len(url) > 300:
                raise PartGenError(400, "url is too long")
            path = os.path.join(folder, "download.pdf")
            datasheet.download(url, path)
            prop = url
        elif isinstance(cached, str) and cached.strip():
            path, prop = datasheet.pdf_path(root, cached), None
        else:
            return None, None
        datasheet.check_pdf(path)
    except datasheet.DatasheetError as exc:
        raise PartGenError(exc.status, str(exc))
    return path, prop


def save(body, root):
    draft = _draft(body)
    folder = tempfile.mkdtemp(prefix="netloom-partgen-")
    try:
        sheet, prop = _stage_sheet(body, root, folder)
        if sheet:
            try:
                name = datasheet.store_name(draft.get("part"))
            except datasheet.DatasheetError as exc:
                raise PartGenError(422, str(exc))
            draft["datasheet"] = prop or "%s/%s" % (datasheet.SHEET_DIR, name)
        try:
            done = part_gen.save_draft(root, draft)
        except part_gen.PartError as exc:
            raise PartGenError(409 if "already exists" in str(exc) else 422, str(exc))
        if sheet:
            try:
                datasheet.store(root, draft["part"], sheet)
            except datasheet.DatasheetError as exc:
                raise PartGenError(exc.status, str(exc))
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    part = done["part"]
    return dict({"ok": True, "lib_id": "parts:" + part["symbol"], "symbol": part["symbol"],
                 "footprint": "parts:" + part["footprint"]}, **_origins(draft))

README = """%(sym)s - part bundle exported from Netloom
=============================================

Files
  %(sym)s.kicad_sym   the schematic symbol (KiCad symbol library, one symbol)
%(files)s  README.txt          this file

Altium Designer
  1. File > Import Wizard, choose "KiCad Design Files" and press Next.
  2. Add %(sym)s.kicad_sym (and the .kicad_mod footprint) and follow the wizard.
  3. Save the resulting SchLib / PcbLib and place the part from it.

Fusion Electronics (Autodesk Fusion / EAGLE)
  1. Open the Electronics library editor and use the KiCad importer
     (File > Import > KiCad library).
  2. Pick the .kicad_sym and .kicad_mod files from this bundle.
  3. Check the result and save it as a Fusion library.
  Note: Fusion may not take the symbol; if the importer rejects it, import
  the footprint only and draw the symbol again.
  Fusion needs KiCad 7 or newer for footprints (.kicad_mod format).

Netloom
  Import the whole zip in the part import dialog; it lists the symbol and
  the footprint for review.
"""


def _model_file(root, ref):
    """Absolute path of a 3D model the footprint names, when it is a model
    file inside the project; else None. Nothing outside the project is read."""
    ref = ref.replace("\\", "/")
    if ref.startswith("${KIPRJMOD}"):
        ref = ref[len("${KIPRJMOD}"):].lstrip("/")
    elif "${" in ref or "$(" in ref:
        return None
    base = os.path.realpath(root)
    path = ref if os.path.isabs(ref) else os.path.join(root, ref)
    path = os.path.realpath(path)
    try:
        inside = os.path.commonpath([base, path]) == base
    except ValueError:                        # another drive
        inside = False
    if not inside or not os.path.isfile(path):
        return None
    if os.path.splitext(path)[1].lower() not in part_archive.MODEL_EXT:
        return None
    if os.path.getsize(path) > part_archive.ENTRY_MAX:
        return None
    return path


def bundle(body, root):
    """{symbol} -> (download name, zip bytes): the part's symbol, footprint and
    project-local 3D model, readable by part_archive.stage and by other EDA tools."""
    symbol = body.get("symbol") if isinstance(body, dict) else None
    if not isinstance(symbol, str) or not symbol.strip():
        raise PartGenError(400, "symbol must be the name of a part")
    symbol = symbol.strip()
    local = os.path.join(root, "local-parts")
    lib = os.path.join(local, "parts.kicad_sym")
    node = None
    if os.path.isfile(lib):
        try:
            for name, found, _ in part_archive.symbols_in(lib):
                if name == symbol:
                    node = found
                    break
        except (ValueError, IndexError, AttributeError):
            raise PartGenError(422, "the parts library cannot be read")
    if node is None:
        raise PartGenError(404, "no symbol %s in the parts library" % symbol)
    safe = re.sub(r"[^A-Za-z0-9_.+\-]", "_", symbol)
    entries = [(safe + ".kicad_sym",
                '(kicad_symbol_lib (version 20211014) (generator "netloom")\n  %s\n)\n'
                % ks.dumps(node))]
    fp_name = part_archive._prop(node, "Footprint").split(":")[-1]
    fp_file = os.path.join(local, "parts.pretty", fp_name + ".kicad_mod")
    models = []
    if fp_name and os.path.basename(fp_name) == fp_name and os.path.isfile(fp_file):
        fp_text = part_archive._read(fp_file)
        entries.append((fp_name + ".kicad_mod", fp_text))
        try:
            refs = part_archive._models_of(ks.parse(fp_text))
        except (ValueError, IndexError, AttributeError):
            refs = []
        for ref in refs:
            path = _model_file(root, ref)
            if path and os.path.basename(path) not in [m[0] for m in models]:
                models.append((os.path.basename(path), path))
    files = "".join("  %-18s %s\n" % (n, "the footprint" if n.endswith(".kicad_mod") else "")
                    for n, _ in entries[1:])
    files += "".join("  %-18s the 3D model\n" % n for n, _ in models)
    entries.append(("README.txt", README % {"sym": symbol, "files": files}))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in entries:
            zf.writestr(name, text)
        for name, path in models:
            with open(path, "rb") as fh:
                zf.writestr(name, fh.read())
    return safe + "-bundle.zip", buf.getvalue()


def get(path, qs, root):
    if path == "/api/v1/parts/gen/status":
        return status((qs.get("job") or [""])[0])
    raise PartGenError(404, "unknown parts endpoint")


def post(path, body, root):
    if path == "/api/v1/parts/gen/start":
        return start(body, root)
    if path == "/api/v1/parts/gen/revise":
        return revise(body, root)
    if path == "/api/v1/parts/gen/preview":
        return preview(body, root)
    if path == "/api/v1/parts/gen/save":
        return save(body, root)
    raise PartGenError(404, "unknown parts endpoint")

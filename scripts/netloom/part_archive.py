"""Import part files from disk into the project library, with a review step.

Accepts a `.zip` part package (SnapEDA / Ultra Librarian style), a
`.kicad_sym` library, a `.kicad_mod` footprint, legacy `.lib` / `.mod`
files and 3D models (`.step`, `.stp`, `.wrl`).

Two steps, so nothing reaches the project unseen:

  stage(root, name, data)    unpack into a scratch folder inside the project's
                             workflow folder, convert legacy files with
                             kicad-cli, and list every symbol, footprint and
                             3D model found (with previews)
  commit(root, stage_id, choice)
                             add the chosen items to local-parts/ and register
                             the library like part_fetch does

The upload is untrusted: sizes and counts are capped, an entry that would
leave the scratch folder (absolute path, "..", drive letter, symlink) is
refused, and only known file types are unpacked.
"""

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for p in (HERE, ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import common  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
import part_fetch  # noqa: E402

UPLOAD_MAX = 24 * 1024 * 1024          # bytes of the uploaded file
UPLOAD_BODY_CAP = 34 * 1024 * 1024     # the same file as base64 in a JSON body
ENTRY_MAX = 40 * 1024 * 1024           # one unpacked file
TOTAL_MAX = 96 * 1024 * 1024           # everything unpacked
ENTRIES_MAX = 400
ITEMS_MAX = 200                        # symbols / footprints listed for review
STAGE_TTL = 6 * 3600                   # scratch folders older than this are removed

SYMBOL_EXT = (".kicad_sym",)
FOOTPRINT_EXT = (".kicad_mod",)
LEGACY_SYMBOL_EXT = (".lib",)
LEGACY_FOOTPRINT_EXT = (".mod",)
MODEL_EXT = (".step", ".stp", ".wrl")
KEEP_EXT = SYMBOL_EXT + FOOTPRINT_EXT + LEGACY_SYMBOL_EXT + LEGACY_FOOTPRINT_EXT + MODEL_EXT
NAME_RE = re.compile(r"[A-Za-z0-9_.+\-() ]{1,120}")
ID_RE = re.compile(r"[0-9a-f]{16}")
MODELS_DIR = "parts.3dshapes"


class ArchiveError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---- unpack ---------------------------------------------------------------- #

def safe_member(name):
    """Archive entry name -> relative path parts, or None when it must not be
    unpacked (absolute, drive letter, '..', empty, hidden resource fork)."""
    name = name.replace("\\", "/")
    if not name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    if parts[0] == "__MACOSX" or parts[-1].startswith("._"):
        return None
    return parts


def _flat_name(parts, taken):
    """One safe file name for an entry (folders are flattened, clashes numbered)."""
    base = re.sub(r"[^A-Za-z0-9_.+\-() ]", "_", parts[-1])[:120] or "file"
    stem, ext = os.path.splitext(base)
    name, n = base, 1
    while name.lower() in taken:
        n += 1
        name = "%s-%d%s" % (stem, n, ext)
    taken.add(name.lower())
    return name


def unpack(data, name, dest):
    """Write the upload's usable files into `dest` -> (file names, warnings)."""
    warnings, taken, written = [], set(), []
    if len(data) > UPLOAD_MAX:
        raise ArchiveError("the file is larger than %d MB" % (UPLOAD_MAX // (1024 * 1024)), 413)
    ext = os.path.splitext(name)[1].lower()
    if ext != ".zip":
        if ext not in KEEP_EXT:
            raise ArchiveError("not a part file: use .zip, .kicad_sym, .kicad_mod, .lib, .mod, "
                               ".step or .wrl")
        out = _flat_name([os.path.basename(name)], taken)
        with open(os.path.join(dest, out), "wb") as fh:
            fh.write(data)
        return [out], warnings
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ArchiveError("the file is not a readable zip archive")
    infos = zf.infolist()
    if len(infos) > ENTRIES_MAX:
        raise ArchiveError("the archive has more than %d entries" % ENTRIES_MAX)
    total = 0
    for info in infos:
        if info.is_dir():
            continue
        parts = safe_member(info.filename)
        mode = info.external_attr >> 16
        if parts is None or stat.S_ISLNK(mode):
            if not info.filename.startswith("__MACOSX") and "/._" not in "/" + info.filename:
                warnings.append("skipped an unsafe entry: %s" % info.filename[:80])
            continue
        if os.path.splitext(parts[-1])[1].lower() not in KEEP_EXT:
            continue
        if info.file_size > ENTRY_MAX:
            warnings.append("skipped %s: larger than %d MB" % (parts[-1], ENTRY_MAX // (1024 * 1024)))
            continue
        total += info.file_size
        if total > TOTAL_MAX:
            raise ArchiveError("the archive unpacks to more than %d MB" % (TOTAL_MAX // (1024 * 1024)))
        out = _flat_name(parts, taken)
        # read with a hard cap: the size in the header is only a claim
        with zf.open(info) as src:
            blob = src.read(ENTRY_MAX + 1)
        if len(blob) > ENTRY_MAX:
            warnings.append("skipped %s: larger than %d MB" % (parts[-1], ENTRY_MAX // (1024 * 1024)))
            continue
        with open(os.path.join(dest, out), "wb") as fh:
            fh.write(blob)
        written.append(out)
    return written, warnings


# ---- convert legacy files -------------------------------------------------- #

def _kicad_cli():
    return os.environ.get("NETLOOM_KICAD_CLI") or shutil.which("kicad-cli") or \
        next((p for p in ("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",)
              if os.path.isfile(p)), None)


def _run(cmd):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    return proc.returncode, (proc.stderr or proc.stdout or "").strip()


def convert_legacy(folder, names):
    """Legacy .lib -> .kicad_sym and .mod -> .kicad_mod next to them, through
    kicad-cli. Returns (new file names, warnings)."""
    cli = _kicad_cli()
    made, warnings = [], []
    for name in names:
        ext = os.path.splitext(name)[1].lower()
        src = os.path.join(folder, name)
        if ext in LEGACY_SYMBOL_EXT:
            if cli is None:
                warnings.append("%s is a legacy library; kicad-cli is needed to convert it" % name)
                continue
            out = os.path.splitext(name)[0] + ".converted.kicad_sym"
            rc, msg = _run([cli, "sym", "upgrade", "--force", "-o", os.path.join(folder, out), src])
            if rc == 0 and os.path.isfile(os.path.join(folder, out)):
                made.append(out)
            else:
                warnings.append("could not convert %s: %s" % (name, msg[:200] or "kicad-cli failed"))
        elif ext in LEGACY_FOOTPRINT_EXT:
            if cli is None:
                warnings.append("%s is a legacy footprint file; kicad-cli is needed to convert it" % name)
                continue
            out_dir = os.path.join(folder, os.path.splitext(name)[0] + ".converted.pretty")
            rc, msg = _run([cli, "fp", "upgrade", "--force", "-o", out_dir, src])
            found = sorted(f for f in os.listdir(out_dir)) if os.path.isdir(out_dir) else []
            found = [f for f in found if f.endswith(".kicad_mod")]
            if rc == 0 and found:
                for f in found:
                    flat = os.path.splitext(name)[0] + "." + f
                    os.replace(os.path.join(out_dir, f), os.path.join(folder, flat))
                    made.append(flat)
            else:
                warnings.append("could not convert %s: %s" % (name, msg[:200] or "kicad-cli failed"))
            shutil.rmtree(out_dir, ignore_errors=True)
    return made, warnings


# ---- find ------------------------------------------------------------------ #

def _read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _prop(node, name):
    for p in ks.children(node, "property"):
        if len(p) > 2 and p[1].text == name:
            return ks.unescape(p[2].text)
    return ""


def _pin_count(node):
    numbers = set()
    for unit in [node] + ks.children(node, "symbol"):
        for pin in ks.children(unit, "pin"):
            num = ks.child(pin, "number")
            if num is not None and len(num) > 1:
                numbers.add(num[1].text)
    return len(numbers)


def symbols_in(path):
    """[(name, node, extends)] of a .kicad_sym library."""
    tree = ks.parse(_read(path))
    if tree.head != "kicad_symbol_lib":
        raise ValueError("not a KiCad symbol library")
    out = []
    for node in ks.children(tree, "symbol"):
        if len(node) > 1:
            out.append((ks.unescape(node[1].text), node, ks.value(node, "extends") or ""))
    return out


def footprint_in(path):
    """(name, node) of a .kicad_mod file."""
    tree = ks.parse(_read(path))
    if tree.head not in ("footprint", "module") or len(tree) < 2:
        raise ValueError("not a KiCad footprint")
    name = ks.unescape(tree[1].text).split(":")[-1]
    return name, tree


def _models_of(node):
    return [ks.unescape(m[1].text) for m in ks.children(node, "model") if len(m) > 1]


def scan(folder, names):
    """Everything importable in the scratch folder -> (found, warnings)."""
    import view_commands
    warnings = []
    found = {"symbols": [], "footprints": [], "models": []}
    for name in sorted(names):
        ext = os.path.splitext(name)[1].lower()
        path = os.path.join(folder, name)
        if ext in MODEL_EXT:
            found["models"].append({"name": name, "file": name, "size": os.path.getsize(path)})
        elif ext in SYMBOL_EXT:
            try:
                rows = symbols_in(path)
            except (ValueError, IndexError, AttributeError) as exc:
                warnings.append("%s: %s" % (name, str(exc)[:160] or "cannot be read"))
                continue
            by_name = {n: node for n, node, _ in rows}
            for sym_name, node, extends in rows:
                row = {"name": sym_name, "file": name, "extends": extends,
                       "pins": _pin_count(by_name.get(extends, node) if extends else node),
                       "footprint": _prop(node, "Footprint"), "value": _prop(node, "Value"),
                       "preview": None}
                try:
                    if not extends:
                        row["preview"] = view_commands.symbol_preview_node(node, "import:" + sym_name)
                except Exception as exc:              # a preview must not block the list
                    row["note"] = "no preview: %s" % str(exc)[:120]
                found["symbols"].append(row)
        elif ext in FOOTPRINT_EXT:
            try:
                fp_name, node = footprint_in(path)
            except (ValueError, IndexError, AttributeError) as exc:
                warnings.append("%s: %s" % (name, str(exc)[:160] or "cannot be read"))
                continue
            row = {"name": fp_name, "file": name, "pads": len(ks.children(node, "pad")),
                   "models": _models_of(node), "preview": None}
            try:
                row["preview"] = view_commands.footprint_preview_node(node, "import:" + fp_name)
            except Exception as exc:
                row["note"] = "no preview: %s" % str(exc)[:120]
            found["footprints"].append(row)
    for kind in ("symbols", "footprints"):
        if len(found[kind]) > ITEMS_MAX:
            warnings.append("%d %s found; the first %d are listed" % (len(found[kind]), kind, ITEMS_MAX))
            found[kind] = found[kind][:ITEMS_MAX]
    return found, warnings


# ---- stage ----------------------------------------------------------------- #

def _stage_root(root):
    return os.path.join(common.netloom_paths(root)["workflow"], "part-import")


def _stage_path(root, stage_id):
    if not isinstance(stage_id, str) or not ID_RE.fullmatch(stage_id):
        raise ArchiveError("unknown import")
    path = os.path.join(_stage_root(root), stage_id)
    if not os.path.isdir(path):
        raise ArchiveError("this import is no longer staged; choose the file again", 404)
    return path


def _sweep(root, now=None):
    base = _stage_root(root)
    now = time.time() if now is None else now
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        path = os.path.join(base, name)
        try:
            if ID_RE.fullmatch(name) and now - os.path.getmtime(path) > STAGE_TTL:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def _existing(root):
    local = os.path.join(root, "local-parts")
    sym = os.path.join(local, "parts.kicad_sym")
    symbols = set(part_fetch.symbol_names(sym)) if os.path.isfile(sym) else set()
    return symbols, set(part_fetch.footprint_names(os.path.join(local, "parts.pretty")))


def stage(root, name, data):
    """Unpack and list an upload -> the review payload (nothing is added yet)."""
    if not isinstance(name, str) or not name.strip():
        raise ArchiveError("the upload needs a file name")
    _sweep(root)
    stage_id = uuid.uuid4().hex[:16]
    folder = os.path.join(_stage_root(root), stage_id)
    os.makedirs(folder)
    try:
        names, warnings = unpack(data, os.path.basename(name.replace("\\", "/")), folder)
        made, more = convert_legacy(folder, names)
        warnings += more
        found, more = scan(folder, names + made)
        warnings += more
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    if not (found["symbols"] or found["footprints"] or found["models"]):
        shutil.rmtree(folder, ignore_errors=True)
        raise ArchiveError("no KiCad symbol, footprint or 3D model found in %s%s"
                           % (os.path.basename(name), ("; " + warnings[0]) if warnings else ""))
    have_sym, have_fp = _existing(root)
    for row in found["symbols"]:
        row["exists"] = row["name"] in have_sym
    for row in found["footprints"]:
        row["exists"] = row["name"] in have_fp
    with open(os.path.join(folder, "found.json"), "w", encoding="utf-8") as fh:
        json.dump({k: [{kk: vv for kk, vv in r.items() if kk != "preview"} for r in v]
                   for k, v in found.items()}, fh)
    return {"ok": True, "id": stage_id, "name": os.path.basename(name), "warnings": warnings, **found}


def discard(root, stage_id):
    shutil.rmtree(_stage_path(root, stage_id), ignore_errors=True)
    return {"ok": True}


# ---- commit ---------------------------------------------------------------- #

def _names(value, what):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > ITEMS_MAX or \
            not all(isinstance(v, str) and len(v) <= 200 for v in value):
        raise ArchiveError("%s must be a list of names" % what)
    return list(dict.fromkeys(value))


def _write(path, text):
    tmp = path + ".tmp-%d" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _set_prop(node, name, value):
    for p in ks.children(node, "property"):
        if len(p) > 2 and p[1].text == name:
            p[2] = ks.atom(value, quoted=True)
            return True
    return False


def _link_models(node, chosen_models):
    """Point the footprint's models at the copies in local-parts, and give a
    footprint without a model the one whose name matches."""
    by_stem = {os.path.splitext(m)[0].lower(): m for m in chosen_models}
    linked = []
    for m in ks.children(node, "model"):
        if len(m) < 2:
            continue
        base = os.path.basename(ks.unescape(m[1].text).replace("\\", "/"))
        pick = by_stem.get(os.path.splitext(base)[0].lower())
        if pick:
            m[1] = ks.atom("${KIPRJMOD}/local-parts/%s/%s" % (MODELS_DIR, pick), quoted=True)
            linked.append(pick)
    if not ks.children(node, "model") and len(node) > 1:
        pick = by_stem.get(ks.unescape(node[1].text).split(":")[-1].lower())
        if pick is None and len(chosen_models) == 1:
            pick = chosen_models[0]
        if pick:
            node.append(ks.parse('(model "${KIPRJMOD}/local-parts/%s/%s" (offset (xyz 0 0 0)) '
                                 '(scale (xyz 1 1 1)) (rotate (xyz 0 0 0)))' % (MODELS_DIR, pick)))
            linked.append(pick)
    return linked


def commit(root, stage_id, choice):
    """Add the chosen staged items to local-parts/ and register the library."""
    folder = _stage_path(root, stage_id)
    if not isinstance(choice, dict):
        raise ArchiveError("choose what to add")
    want_sym = _names(choice.get("symbols"), "symbols")
    want_fp = _names(choice.get("footprints"), "footprints")
    want_models = _names(choice.get("models"), "models")
    if not (want_sym or want_fp or want_models):
        raise ArchiveError("nothing chosen to add")
    with open(os.path.join(folder, "found.json"), encoding="utf-8") as fh:
        found = json.load(fh)
    staged_models = {m["name"] for m in found["models"]}
    unknown = [m for m in want_models if m not in staged_models]
    fp_rows = {r["name"]: r for r in found["footprints"]}
    unknown += [f for f in want_fp if f not in fp_rows]
    sym_rows = {r["name"]: r for r in found["symbols"]}
    unknown += [s for s in want_sym if s not in sym_rows]
    if unknown:
        raise ArchiveError("not in this import: %s" % ", ".join(unknown[:4]))

    have_sym, have_fp = _existing(root)
    clash = [s for s in want_sym if s in have_sym] + [f for f in want_fp if f in have_fp]
    if clash and not choice.get("overwrite"):
        raise ArchiveError("already in the project library: %s. Tick Replace to overwrite."
                           % ", ".join(clash[:4]), 409)

    local = os.path.join(root, "local-parts")
    fp_dir = os.path.join(local, "parts.pretty")
    model_dir = os.path.join(local, MODELS_DIR)
    os.makedirs(fp_dir, exist_ok=True)

    for name in want_models:
        if not NAME_RE.fullmatch(name):
            raise ArchiveError("unsafe model file name: %s" % name[:60])
        os.makedirs(model_dir, exist_ok=True)
        shutil.copyfile(os.path.join(folder, name), os.path.join(model_dir, name))

    added_fp = []
    for name in want_fp:
        if not NAME_RE.fullmatch(name):
            raise ArchiveError("unsafe footprint name: %s" % name[:60])
        _, node = footprint_in(os.path.join(folder, fp_rows[name]["file"]))
        node[1] = ks.atom(name, quoted=True)
        _link_models(node, want_models)
        _write(os.path.join(fp_dir, name + ".kicad_mod"), ks.dumps(node) + "\n")
        added_fp.append(name)

    added_sym = []
    if want_sym:
        sym_path = os.path.join(local, "parts.kicad_sym")
        if os.path.isfile(sym_path):
            lib = ks.parse(_read(sym_path))
        else:
            lib = ks.parse('(kicad_symbol_lib (version 20231120) (generator "netloom"))')
        nodes_by_file = {}
        need = list(want_sym)
        for name in want_sym:                     # a derived symbol brings its parent
            parent = sym_rows[name].get("extends")
            if parent and parent in sym_rows and parent not in need and parent not in have_sym:
                need.insert(0, parent)
        for name in need:
            row = sym_rows[name]
            if row["file"] not in nodes_by_file:
                nodes_by_file[row["file"]] = {n: node for n, node, _ in
                                              symbols_in(os.path.join(folder, row["file"]))}
            node = nodes_by_file[row["file"]][name]
            fp_name = (row.get("footprint") or "").split(":")[-1]
            if fp_name in added_fp or fp_name in have_fp:
                _set_prop(node, "Footprint", "parts:" + fp_name)
            elif not fp_name and len(added_fp) == 1:
                _set_prop(node, "Footprint", "parts:" + added_fp[0])
            for old in [n for n in ks.children(lib, "symbol")
                        if len(n) > 1 and ks.unescape(n[1].text) == name]:
                lib.remove(old)
            lib.append(node)
            added_sym.append(name)
        backup = _read(sym_path) if os.path.isfile(sym_path) else None
        _write(sym_path, ks.dumps(lib) + "\n")
        cli = _kicad_cli()
        if cli:                                   # one format for old and new entries
            rc, msg = _run([cli, "sym", "upgrade", "--force", sym_path])
            if rc != 0:
                if backup is None:
                    os.remove(sym_path)
                else:
                    _write(sym_path, backup)
                raise ArchiveError("KiCad does not accept the merged symbol library: %s"
                                   % (msg[:200] or "kicad-cli failed"), 422)

    part_fetch.register(root)
    _update_index(root, added_sym, added_fp)
    shutil.rmtree(folder, ignore_errors=True)
    return {"ok": True, "symbols": added_sym, "footprints": added_fp, "models": want_models,
            "lib_ids": ["parts:" + s for s in added_sym]}


def _update_index(root, symbols, footprints):
    idx_path = os.path.join(root, "local-parts", "parts-index.json")
    try:
        with open(idx_path, encoding="utf-8") as fh:
            idx = json.load(fh)
    except (OSError, ValueError):
        idx = {}
    for i, name in enumerate(symbols):
        idx["import:" + name] = {"lcsc": "", "mpn": name, "lib": "parts", "symbols": [name],
                                 "footprints": footprints if len(symbols) == 1 else footprints[i:i + 1]}
    if not symbols and footprints:
        for name in footprints:
            idx["import:" + name] = {"lcsc": "", "mpn": name, "lib": "parts", "symbols": [],
                                     "footprints": [name]}
    with open(idx_path, "w", encoding="utf-8") as fh:
        json.dump(idx, fh, indent=1, sort_keys=True)


# ---- HTTP ------------------------------------------------------------------ #

def post(path, body, root):
    import base64
    import binascii
    if path == "/api/v1/parts/archive/stage":
        data = body.get("data")
        if not isinstance(data, str):
            raise ArchiveError("data must be the file as base64")
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise ArchiveError("data is not valid base64")
        return stage(root, body.get("name"), raw)
    if path == "/api/v1/parts/archive/commit":
        return commit(root, body.get("id"), body.get("choice"))
    if path == "/api/v1/parts/archive/discard":
        return discard(root, body.get("id"))
    raise ArchiveError("unknown parts endpoint", 404)

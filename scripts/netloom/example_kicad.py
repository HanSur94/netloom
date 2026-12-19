"""Read a KiCad schematic / project, or a foreign EDA project, into plain data (#312).

    read_kicad(path)    -> dict   .kicad_sch, .kicad_pro or a project folder
    read_foreign(path)  -> dict   EAGLE / Altium / EasyEDA source, converted by foreign_import

Success result (json.dumps works as is):

    {"schema": "example_kicad/1", "ok": True, "source": <file name>,
     "sheets": [{"file", "path"}],
     "parts": [{"reference", "value", "lib_id", "footprint", "sheet", "confidence", "reason"?}],
     "nets": [{"name", "connections": [{"reference", "pin"}], "confidence", "reason"?}],
     "warnings": [...]}                                         (warnings: foreign sources only)

Error result (no exception escapes):
    {"schema": "example_kicad/1", "ok": False, "source": <file name>,
     "error": {"code", "message"}}

Reading is pure Python (netloomcore schematic loader); no kicad-cli. Nothing is written next to
the source: a foreign source is copied into a fresh temporary directory, converted there, read,
and the directory is removed. Net connectivity is computed per sheet; nets of different sheets
are merged only by name (global labels, power), so nets named by a hierarchical label are
"medium" confidence.
"""

import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))

import foreign_import  # noqa: E402
from netloomcore.schematic import connectivity  # noqa: E402
from netloomcore.schematic import load as sch_load  # noqa: E402
from netloomcore.schematic.resolve import resolve_symbol  # noqa: E402

SCHEMA = "example_kicad/1"
MAX_DEPTH = 8


class _ReadError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


def _error(source, code, message):
    return {"schema": SCHEMA, "ok": False, "source": os.path.basename(str(source)),
            "error": {"code": code, "message": message}}


def _root_schematic(path):
    """The root .kicad_sch of a file, .kicad_pro or folder."""
    path = os.path.realpath(os.path.expanduser(str(path)))
    if os.path.isfile(path):
        if path.lower().endswith(".kicad_sch"):
            return path
        if not path.lower().endswith(".kicad_pro"):
            raise _ReadError("unsupported_type", "not a KiCad schematic or project: %s" % os.path.basename(path))
        directory, stem = os.path.split(path)
        stem = os.path.splitext(stem)[0]
        same = os.path.join(directory, stem + ".kicad_sch")
        if os.path.isfile(same):
            return same
        return _guess_root(directory)
    if os.path.isdir(path):
        pros = sorted(n for n in os.listdir(path) if n.lower().endswith(".kicad_pro"))
        for n in pros:
            same = os.path.join(path, os.path.splitext(n)[0] + ".kicad_sch")
            if os.path.isfile(same):
                return same
        return _guess_root(path)
    raise _ReadError("source_missing", "source not found: %s" % path)


def _guess_root(directory):
    """The schematic in `directory` that no other schematic there includes as a sheet."""
    names = sorted(n for n in os.listdir(directory) if n.lower().endswith(".kicad_sch"))
    if not names:
        raise _ReadError("no_schematic", "no .kicad_sch found in %s" % directory)
    included = set()
    for n in names:
        try:
            for s in sch_load.load(os.path.join(directory, n)).sheets:
                included.add(os.path.basename(s.file))
        except (OSError, ValueError):
            pass
    roots = [n for n in names if n not in included] or names
    return os.path.join(directory, roots[0])


def _sheet_files(root):
    """[(file path, sheet path, Schematic)] depth first, root first."""
    base = os.path.dirname(root)
    out = []

    def visit(path, sheet_path, depth):
        try:
            sch = sch_load.load(path)
        except (OSError, ValueError) as exc:
            raise _ReadError("unreadable", "cannot read %s: %s" % (os.path.basename(path), exc))
        out.append((path, sheet_path, sch))
        if depth >= MAX_DEPTH:
            return
        for sheet in sch.sheets:
            child = os.path.realpath(os.path.join(os.path.dirname(path), sheet.file))
            inside = os.path.commonpath([base, child]) == base
            if sheet.file and inside and os.path.isfile(child):
                visit(child, "%s%s/" % (sheet_path, sheet.name or os.path.splitext(sheet.file)[0]), depth + 1)

    visit(root, "/", 0)
    return out


def _read_sheet(sch, sheet_path, parts, nets):
    symbols = [resolve_symbol(s, sch.lib_symbols.get(s.cache_key)) for s in sch.symbols]
    seen = {p["reference"] for p in parts if p["sheet"] == sheet_path}
    for sym, res in zip(sch.symbols, symbols):
        ref = sym.reference
        if res.get("power") or not ref or ref.startswith("#") or ref in seen:
            continue                                  # power symbols; later units of a part
        seen.add(ref)
        value, footprint = sym.field("Value"), sym.field("Footprint")
        part = {"reference": ref, "value": value.text if value else "", "lib_id": sym.lib_id,
                "footprint": footprint.text if footprint else "", "sheet": sheet_path,
                "confidence": "high"}
        if res.get("missing"):
            part.update(confidence="medium", reason="library symbol is not in the schematic; pins unknown")
        parts.append(part)

    conn = connectivity.build(sch, symbols, sheet_path)
    hier = {lab.uuid for lab in sch.labels if lab.kind == "hier"}
    for net in conn.nets:
        pins = [(r, n) for r, n in net["pins"] if not r.startswith("#")]
        if not pins or not net["name"]:
            continue
        entry = nets.setdefault(net["name"], {"name": net["name"], "connections": [],
                                              "confidence": "high"})
        for r, n in pins:
            c = {"reference": r, "pin": n}
            if c not in entry["connections"]:
                entry["connections"].append(c)
        if hier & set(net["items"]):
            entry.update(confidence="medium",
                         reason="named by a hierarchical label; links to other sheets are not followed")


def read_kicad(path):
    """Read a .kicad_sch, .kicad_pro or project folder (sub-sheets included)."""
    try:
        root = _root_schematic(path)
        parts, nets, sheets = [], {}, []
        for file, sheet_path, sch in _sheet_files(root):
            sheets.append({"file": os.path.basename(file), "path": sheet_path})
            _read_sheet(sch, sheet_path, parts, nets)
    except _ReadError as exc:
        return _error(path, exc.code, exc.message)
    return {"schema": SCHEMA, "ok": True, "source": os.path.basename(str(path)), "sheets": sheets,
            "parts": parts, "nets": list(nets.values()), "warnings": []}


def read_foreign(path):
    """Convert an EAGLE / Altium / EasyEDA source in a scratch directory and read the result."""
    source = os.path.realpath(os.path.expanduser(str(path)))
    if not os.path.isfile(source):
        return _error(path, "source_missing", "source file not found: %s" % source)
    scratch = tempfile.mkdtemp(prefix="netloom-example-")
    try:
        # import_design writes <stem>-kicad next to its source, so give it a copy to work beside
        directory, name = os.path.split(source)
        stem = os.path.splitext(name)[0]
        for n in sorted(os.listdir(directory)):
            if os.path.splitext(n)[0] == stem and os.path.isfile(os.path.join(directory, n)):
                shutil.copy2(os.path.join(directory, n), os.path.join(scratch, n))
        try:
            report = foreign_import.import_design(os.path.join(scratch, name))
        except foreign_import.ForeignImportError as exc:
            return _error(path, exc.code, str(exc))
        result = read_kicad(report["project_dir"])
        result["source"] = name
        if result["ok"]:
            result["warnings"] = list(report.get("warnings") or [])
        return result
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

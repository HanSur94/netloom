"""Import a foreign EDA design (EAGLE, Altium, EasyEDA, KiCad 5) as a KiCad project.

    import_design(source) -> report

turns `<name>.brd` / `<name>.sch` (EAGLE), `.PcbDoc` / `.SchDoc` (Altium) or an
EasyEDA export into `<name>-kicad/` next to the source: `<name>.kicad_pro`, the
converted documents and `import-report.json`. Only KiCad's own importers do the
conversion: `kicad-cli pcb import` (and `sch import` where a kicad-cli has it)
first, pcbnew's plugin IO under KiCad's python for boards when kicad-cli has no
board importer. docs/foreign-import.md records which path works per format.

A KiCad 5 project (its `.pro` or legacy `.sch`) is upgraded instead: `kicad-cli
pcb upgrade` for the board, `sch upgrade` for each schematic (kept as legacy
`.sch` when kicad-cli cannot upgrade it) and part_archive.convert_legacy for the
`-cache.lib` / `-rescue.lib` / `.mod` libraries, wired into the copy's
sym-lib-table / fp-lib-table.

Nothing here exits the process: every failure is a ForeignImportError with a
`code` (see CODES). The source directory is never written except for the final
`<name>-kicad/`; work happens in a scratch directory and is moved into place
only when every conversion succeeded.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402  (repo convention: sibling import after sys.path)

DEFAULT_KICAD_CLI = common.DEFAULT_KICAD_CLI
DEFAULT_KICAD_PYTHON = common.DEFAULT_KICAD_PYTHON
REPORT_NAME = "import-report.json"
TIMEOUT_S = 300

CODES = ("source_missing", "unsupported_type", "kicad_cli_not_found", "pcbnew_unavailable",
         "converter_failed", "no_output", "target_exists")

FORMAT_LABEL = {"eagle": "EAGLE", "altium": "Altium", "easyeda": "EasyEDA", "easyeda_pro": "EasyEDA Pro",
                "kicad5": "KiCad 5"}
# `kicad-cli ... import --format`; EasyEDA is recognised from content (auto)
CLI_FORMAT = {"eagle": "eagle", "altium": "altium"}
PCBNEW_FORMAT = {"eagle": "EAGLE", "altium": "ALTIUM_DESIGNER", "easyeda": "EASYEDA", "easyeda_pro": "EASYEDAPRO"}
# formats whose board and schematic are separate files sharing a stem
PAIRS = {"eagle": {"board": ".brd", "schematic": ".sch"},
         "altium": {"board": ".pcbdoc", "schematic": ".schdoc"}}
# (format, kind) KiCad cannot import at all
NEVER = {("easyeda_pro", "schematic")}
KIND_EXT = {"board": ".kicad_pcb", "schematic": ".kicad_sch"}
KIND_SUB = {"board": "pcb", "schematic": "sch"}

_PCBNEW_SNIPPET = """\
import os, sys
import pcbnew
fmt, src, out = sys.argv[1:4]
board = pcbnew.PCB_IO_MGR.Load(getattr(pcbnew.PCB_IO_MGR, fmt), src)
pcbnew.PCB_IO_MGR.Save(pcbnew.PCB_IO_MGR.KICAD_SEXP, out, board)
sys.stdout.flush()
os._exit(0)   # skip the interpreter teardown: KiCad's python aborts there without a wxApp
"""


class ForeignImportError(Exception):
    """An import that failed for a named cause (`code`, one of CODES)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- detection

def _head(path, n=4096):
    with open(path, "rb") as fh:
        return fh.read(n).decode("utf-8", "replace")


def _json_doc(path):
    try:
        with open(path, "rb") as fh:
            return json.loads(fh.read(64 * 1024 * 1024).decode("utf-8"))
    except (OSError, ValueError):
        return None


def _unsupported(path, why):
    return ForeignImportError("unsupported_type",
                              "unsupported file type, not supported for import: %s (%s)"
                              % (os.path.basename(path), why))


def detect(path):
    """(format, kind) of a foreign design file, from its extension and content."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pro":
        return "kicad5", "project"
    if ext in (".brd", ".sch"):
        head = _head(path)
        if "<eagle" in head:
            return "eagle", "board" if ext == ".brd" else "schematic"
        if ext == ".sch" and head.startswith("EESchema Schematic File Version"):
            return "kicad5", "schematic"
        raise _unsupported(path, "no EAGLE content" if ext == ".brd"
                           else "neither EAGLE nor KiCad 5 schematic")
    if ext == ".pcbdoc":
        return "altium", "board"
    if ext == ".schdoc":
        return "altium", "schematic"
    if ext in (".epro", ".epro2"):
        return "easyeda_pro", "board"
    if ext == ".json":
        head = _head(path, 256).lstrip()
        if head.startswith('["DOCTYPE"'):
            first = head.splitlines()[0]
            try:
                doc = json.loads(first)[1]
            except (ValueError, IndexError):
                doc = ""
            if doc in ("PCB", "SCH"):
                return "easyeda_pro", "board" if doc == "PCB" else "schematic"
            raise _unsupported(path, "EasyEDA Pro %s document" % doc)
        data = _json_doc(path)
        if isinstance(data, dict):
            head_obj = data.get("head") if isinstance(data.get("head"), dict) else {}
            doc_type = str(data.get("docType", head_obj.get("docType", "")))
            if doc_type and ("editorVersion" in data or "editorVersion" in head_obj or "shape" in data):
                if doc_type == "3":
                    return "easyeda", "board"
                if doc_type == "1":
                    return "easyeda", "schematic"
                raise _unsupported(path, "EasyEDA docType %s" % doc_type)
        raise _unsupported(path, "JSON is not an EasyEDA export")
    raise _unsupported(path, "unknown extension %r" % ext)


# ------------------------------------------------------------------- tools

def _find(explicit, env, which, default, code, what):
    for cand in (explicit, os.environ.get(env)):
        if cand:
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
            raise ForeignImportError(code, "%s not found: %s (from %s)" % (what, cand, env))
    cand = shutil.which(which)
    if cand:
        return cand
    default = os.path.expanduser(default)
    if os.path.isfile(default) and os.access(default, os.X_OK):
        return default
    raise ForeignImportError(code, "%s not found - install KiCad or set %s" % (what, env))


def find_kicad_cli(explicit=None):
    return _find(explicit, "NETLOOM_KICAD_CLI", "kicad-cli", DEFAULT_KICAD_CLI,
                 "kicad_cli_not_found", "kicad-cli")


def find_kicad_python(explicit=None):
    return _find(explicit, "NETLOOM_KICAD_PYTHON", "kicad-python3", DEFAULT_KICAD_PYTHON,
                 "pcbnew_unavailable", "KiCad python (pcbnew)")


def _run(cmd, cwd=None):
    try:
        return subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise ForeignImportError("converter_failed", "converter timed out after %ss: %s" % (TIMEOUT_S, cmd[0]))
    except OSError as exc:
        raise ForeignImportError("converter_failed", "could not run %s: %s" % (cmd[0], exc))


def cli_has_import(cli, kind):
    """Does this kicad-cli have an `import` subcommand for boards ("pcb") / schematics ("sch")?

    Only a help text that lists subcommands without `import` says no, so an
    odd or silent kicad-cli is still tried (and fails with its own error).
    """
    try:
        proc = _run([cli, kind, "--help"])
    except ForeignImportError:
        return True
    text = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0 or "Subcommands" not in text:
        return True
    return re.search(r"^\s*import\b", text.split("Subcommands", 1)[1], re.M) is not None


# ------------------------------------------------------------- conversion

def _warnings(report_path, proc):
    """Warnings KiCad emitted: from its JSON report (file or stdout), else warning lines."""
    docs = []
    if os.path.isfile(report_path):
        try:
            docs.append(json.load(open(report_path, encoding="utf-8")))
        except (OSError, ValueError):
            pass
    out = proc.stdout or ""
    if not docs and "{" in out and "}" in out:
        try:
            docs.append(json.loads(out[out.index("{"):out.rindex("}") + 1]))
        except ValueError:
            pass
    for doc in docs:
        if isinstance(doc, dict) and isinstance(doc.get("warnings"), list):
            return [w if isinstance(w, str) else str(w.get("message", w)) if isinstance(w, dict) else str(w)
                    for w in doc["warnings"]]
    return [m.group(1).strip() for m in
            (re.match(r"\s*warning\s*:?\s*(.+)", ln, re.I) for ln in (out + "\n" + (proc.stderr or "")).splitlines())
            if m]


def _convert_cli(cli, fmt, kind, src, out, scratch):
    report = os.path.join(scratch, "kicad-report-%s.json" % kind)
    cmd = [cli, KIND_SUB[kind], "import"]
    if fmt in CLI_FORMAT:
        cmd += ["--format", CLI_FORMAT[fmt]]
    cmd += ["-o", out, "--report-format", "json", "--report-file", report, src]
    proc = _run(cmd)
    if proc.returncode != 0:
        raise ForeignImportError("converter_failed", "kicad-cli could not import %s (rc=%d): %s"
                                 % (os.path.basename(src), proc.returncode,
                                    common.tail((proc.stderr or "") + "\n" + (proc.stdout or ""), 1500)))
    return _warnings(report, proc)


def _convert_pcbnew(python, fmt, src, out, scratch):
    script = os.path.join(scratch, "pcbnew_import.py")
    with open(script, "w") as fh:
        fh.write(_PCBNEW_SNIPPET)
    proc = _run([python, script, PCBNEW_FORMAT[fmt], src, out])
    if proc.returncode != 0:
        raise ForeignImportError("converter_failed", "pcbnew could not import %s (rc=%d): %s"
                                 % (os.path.basename(src), proc.returncode,
                                    common.tail((proc.stderr or "") + "\n" + (proc.stdout or ""), 1500)))
    return []


def _companions(source, fmt, kind):
    """{kind: path} of the source and, for pair formats, the same-stem sibling."""
    docs = {kind: source}
    exts = PAIRS.get(fmt)
    if not exts:
        return docs
    directory, base = os.path.split(source)
    stem = os.path.splitext(base)[0]
    other = "schematic" if kind == "board" else "board"
    for n in sorted(os.listdir(directory)):
        s, e = os.path.splitext(n)
        if s == stem and e.lower() == exts[other]:
            path = os.path.join(directory, n)
            try:
                if os.path.isfile(path) and detect(path) == (fmt, other):
                    docs[other] = path
            except (ForeignImportError, OSError):
                pass
    return docs


def _sheet_files(path):
    """File names of the hierarchical sub-sheets a legacy .sch refers to (`F1 "x.sch" 60`)."""
    names, in_sheet = [], False
    try:
        lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return names
    for ln in lines:
        if ln.startswith("$Sheet"):
            in_sheet = True
        elif ln.startswith("$EndSheet"):
            in_sheet = False
        elif in_sheet:
            m = re.match(r'F1\s+"([^"]+)"', ln)
            if m and os.path.basename(m.group(1)) == m.group(1):
                names.append(m.group(1))
    return names


def _kicad5_files(directory, name):
    """The files of a KiCad 5 project, found by its stem in `directory`."""
    files = {n.lower(): n for n in os.listdir(directory) if os.path.isfile(os.path.join(directory, n))}
    schematics, queue = [], [files.get(name.lower() + ".sch")]
    while queue:
        n = queue.pop(0)
        if n and n not in schematics:
            schematics.append(n)
            queue.extend(files.get(x.lower()) for x in _sheet_files(os.path.join(directory, n)))
    return {
        "pro": files.get(name.lower() + ".pro"),
        "board": files.get(name.lower() + ".kicad_pcb"),
        "schematics": schematics,
        "libs": [n for n in (files.get(name.lower() + "-cache.lib"), files.get(name.lower() + "-rescue.lib")) if n],
        "mods": sorted(n for low, n in files.items() if low.endswith(".mod") and low.startswith(name.lower())),
    }


def _upgrade(cli, kind, path, scratch):
    """`kicad-cli pcb|sch upgrade` in place on a scratch copy; (ok, message)."""
    cmd = [cli, KIND_SUB[kind], "upgrade"] + (["--force"] if kind == "board" else []) + [path]
    proc = _run(cmd, cwd=scratch)
    msg = common.tail((proc.stderr or "") + "\n" + (proc.stdout or ""), 1500).strip()
    return proc.returncode == 0, msg


def _convert_libraries(cli, libs_dir, names):
    """Convert legacy libraries in `libs_dir`; returns (symbol libs, footprint libs, warnings).

    Each lib is (nickname, path relative to the project). part_archive finds its
    kicad-cli through NETLOOM_KICAD_CLI, so the one chosen here is passed that way.
    """
    import part_archive
    old = os.environ.get("NETLOOM_KICAD_CLI")
    os.environ["NETLOOM_KICAD_CLI"] = cli
    try:
        made, warnings = part_archive.convert_legacy(libs_dir, names)
    finally:
        if old is None:
            os.environ.pop("NETLOOM_KICAD_CLI", None)
        else:
            os.environ["NETLOOM_KICAD_CLI"] = old
    symbols, footprints = [], {}
    for n in made:
        if n.endswith(".kicad_sym"):
            symbols.append((n.split(".converted.")[0] if ".converted." in n else n[:-len(".kicad_sym")],
                            "libs/" + n))
        elif n.endswith(".kicad_mod"):
            # "<mod stem>.<footprint>.kicad_mod"; the stem may itself contain dots
            lib = max((os.path.splitext(m)[0] for m in names
                       if m.lower().endswith(".mod") and n.startswith(os.path.splitext(m)[0] + ".")),
                      key=len, default=n.partition(".")[0])
            fp = n[len(lib) + 1:]
            pretty = os.path.join(libs_dir, lib + ".pretty")
            os.makedirs(pretty, exist_ok=True)
            os.replace(os.path.join(libs_dir, n), os.path.join(pretty, fp))
            footprints[lib] = "libs/" + lib + ".pretty"
    for n in names:                           # only the converted libraries go into the copy
        os.remove(os.path.join(libs_dir, n))
    return symbols, sorted(footprints.items()), warnings


def _lib_table(kind, libs):
    rows = "".join('  (lib (name "%s")(type "KiCad")(uri "${KIPRJMOD}/%s")(options "")(descr ""))\n'
                   % (nick, uri) for nick, uri in libs)
    return "(%s\n%s)\n" % (kind, rows)


def _upgrade_schematic(cli, src, stage, scratch):
    """Try `sch upgrade` on a copy of one legacy schematic; (entry, warning or None)."""
    n = os.path.basename(src)
    legacy = os.path.join(stage, n)
    upgraded = os.path.join(stage, os.path.splitext(n)[0] + KIND_EXT["schematic"])
    shutil.copy2(src, legacy)
    ok, msg = _upgrade(cli, "schematic", legacy, scratch)
    if ok and not os.path.isfile(upgraded) and os.path.isfile(legacy) \
            and _head(legacy, 32).startswith("(kicad_sch"):
        os.replace(legacy, upgraded)                  # upgraded in place under the old name
    if ok and os.path.isfile(upgraded) and os.path.getsize(upgraded) > 0:
        if os.path.isfile(legacy):
            os.remove(legacy)
        return {"source": src, "output": os.path.basename(upgraded), "outcome": "upgraded"}, None
    if os.path.isfile(upgraded):
        os.remove(upgraded)
    shutil.copy2(src, legacy)                         # whatever the failed upgrade left is replaced
    reason = msg or "kicad-cli sch upgrade wrote no %s" % KIND_EXT["schematic"]
    return ({"source": src, "output": n, "outcome": "legacy", "reason": reason},
            "%s kept as legacy schematic: %s" % (n, common.tail(reason, 200)))


def _import_kicad5(source, kicad_cli):
    """Upgrade a KiCad 5 project (its .pro or legacy .sch) into `<name>-kicad/`."""
    name = os.path.splitext(os.path.basename(source))[0]
    directory = os.path.dirname(source)
    target = os.path.join(directory, name + "-kicad")
    if os.path.lexists(target):
        raise ForeignImportError("target_exists", "target directory already exists: %s" % target)
    cli = find_kicad_cli(kicad_cli)
    found = _kicad5_files(directory, name)

    scratch = tempfile.mkdtemp(prefix="netloom-foreign-")
    try:
        stage = os.path.join(scratch, name + "-kicad")
        libs_dir = os.path.join(scratch, "libs")
        os.makedirs(stage)
        os.makedirs(libs_dir)
        documents, warnings, sources = {}, [], []
        if found["pro"]:
            sources.append(os.path.join(directory, found["pro"]))

        if found["board"]:
            src = os.path.join(directory, found["board"])
            out = os.path.join(stage, name + KIND_EXT["board"])
            shutil.copy2(src, out)
            ok, msg = _upgrade(cli, "board", out, scratch)
            if not ok:
                raise ForeignImportError("converter_failed", "kicad-cli could not upgrade %s: %s"
                                         % (found["board"], msg))
            if not os.path.isfile(out) or os.path.getsize(out) == 0:
                raise ForeignImportError("no_output", "kicad-cli reported success but left no %s for %s"
                                         % (KIND_EXT["board"], found["board"]))
            documents["board"] = {"source": src, "converter": "kicad-cli", "output": os.path.basename(out),
                                  "warnings": []}
            sources.append(src)

        schematics = []
        for n in found["schematics"]:
            src = os.path.join(directory, n)
            entry, warning = _upgrade_schematic(cli, src, stage, scratch)
            schematics.append(entry)
            sources.append(src)
            if warning:
                warnings.append(warning)
        if schematics:
            documents["schematic"] = {"source": schematics[0]["source"], "converter": "kicad-cli",
                                      "output": schematics[0]["output"], "warnings": []}

        lib_names = found["libs"] + found["mods"]
        for n in lib_names:
            shutil.copy2(os.path.join(directory, n), os.path.join(libs_dir, n))
        sym_libs, fp_libs, lib_warnings = _convert_libraries(cli, libs_dir, lib_names)
        warnings += lib_warnings
        if sym_libs or fp_libs:
            shutil.copytree(libs_dir, os.path.join(stage, "libs"))
        if sym_libs:
            with open(os.path.join(stage, "sym-lib-table"), "w", encoding="utf-8") as fh:
                fh.write(_lib_table("sym_lib_table", sym_libs))
        if fp_libs:
            with open(os.path.join(stage, "fp-lib-table"), "w", encoding="utf-8") as fh:
                fh.write(_lib_table("fp_lib_table", fp_libs))
        sources += [os.path.join(directory, n) for n in lib_names]

        pro = name + ".kicad_pro"
        with open(os.path.join(stage, pro), "w", encoding="utf-8") as fh:
            json.dump({"meta": {"filename": pro, "version": 3}}, fh, indent=2)
            fh.write("\n")
        report = {
            "name": name,
            "format": "kicad5",
            "project_dir": target,
            "sources": sources,
            "documents": documents,
            "schematics": schematics,
            "libraries": {"symbols": [n for n, _ in sym_libs], "footprints": [n for n, _ in fp_libs]},
            "missing": [k for k in ("board", "schematic") if k not in documents],
            "warnings": warnings,
        }
        with open(os.path.join(stage, REPORT_NAME), "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
            fh.write("\n")
        if os.path.lexists(target):
            raise ForeignImportError("target_exists", "target directory already exists: %s" % target)
        try:
            shutil.move(stage, target)
        except OSError as exc:
            shutil.rmtree(target, ignore_errors=True)
            raise ForeignImportError("converter_failed", "could not create %s: %s" % (target, exc))
        return report
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def import_design(source, kicad_cli=None, kicad_python=None):
    """Import `source` (and its same-stem companion) into `<name>-kicad/`; returns the report."""
    source = os.path.realpath(os.path.expanduser(str(source)))
    if not os.path.isfile(source):
        raise ForeignImportError("source_missing", "source file not found: %s" % source)
    fmt, kind = detect(source)
    label = FORMAT_LABEL[fmt]
    if fmt == "kicad5":
        return _import_kicad5(source, kicad_cli)
    docs = _companions(source, fmt, kind)
    if not any((fmt, k) not in NEVER for k in docs):
        raise ForeignImportError("unsupported_type", "%s %s import is not supported for import: %s"
                                 % (label, kind, os.path.basename(source)))
    name = os.path.splitext(os.path.basename(source))[0]
    directory = os.path.dirname(source)
    target = os.path.join(directory, name + "-kicad")
    if os.path.lexists(target):
        raise ForeignImportError("target_exists", "target directory already exists: %s" % target)
    cli = find_kicad_cli(kicad_cli)

    plan = {}                     # kind -> "kicad-cli" | "pcbnew" | None (no importer)
    for k in docs:
        if (fmt, k) in NEVER:
            plan[k] = None
        elif cli_has_import(cli, KIND_SUB[k]):
            plan[k] = "kicad-cli"
        else:
            plan[k] = "pcbnew" if k == "board" else None
    if not any(plan.values()):
        raise ForeignImportError("unsupported_type", "%s %s import is not supported for import by this KiCad: %s"
                                 % (label, kind, os.path.basename(source)))
    python = find_kicad_python(kicad_python) if "pcbnew" in plan.values() else None

    scratch = tempfile.mkdtemp(prefix="netloom-foreign-")
    try:
        inputs = os.path.join(scratch, "in")
        stage = os.path.join(scratch, name + "-kicad")
        os.makedirs(inputs)
        os.makedirs(stage)
        documents = {}
        for k in ("board", "schematic"):
            if k not in docs:
                continue
            doc = {"source": docs[k], "converter": plan[k], "output": None, "warnings": []}
            documents[k] = doc
            if not plan[k]:
                doc["skipped"] = "%s %s import is not supported by this KiCad" % (label, k)
                continue
            src = os.path.join(inputs, os.path.basename(docs[k]))
            shutil.copy2(docs[k], src)
            out = os.path.join(stage, name + KIND_EXT[k])
            if plan[k] == "kicad-cli":
                doc["warnings"] = _convert_cli(cli, fmt, k, src, out, scratch)
            else:
                doc["warnings"] = _convert_pcbnew(python, fmt, src, out, scratch)
            if not os.path.isfile(out) or os.path.getsize(out) == 0:
                raise ForeignImportError("no_output", "%s reported success but wrote no %s for %s"
                                         % (plan[k], KIND_EXT[k], os.path.basename(docs[k])))
            doc["output"] = os.path.basename(out)
        pro = name + ".kicad_pro"
        with open(os.path.join(stage, pro), "w", encoding="utf-8") as fh:
            json.dump({"meta": {"filename": pro, "version": 3}}, fh, indent=2)
            fh.write("\n")
        report = {
            "name": name,
            "format": fmt,
            "project_dir": target,
            "sources": [docs[k] for k in ("board", "schematic") if k in docs],
            "documents": documents,
            "missing": [k for k in PAIRS.get(fmt, {}) if k not in docs],
            "warnings": [w for d in documents.values() for w in d["warnings"]],
        }
        with open(os.path.join(stage, REPORT_NAME), "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
            fh.write("\n")
        if os.path.lexists(target):
            raise ForeignImportError("target_exists", "target directory already exists: %s" % target)
        try:
            shutil.move(stage, target)
        except OSError as exc:
            shutil.rmtree(target, ignore_errors=True)
            raise ForeignImportError("converter_failed", "could not create %s: %s" % (target, exc))
        return report
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


# --------------------------------------------------------------------- CLI

# ForeignImportError.code -> common.py error code (which picks the exit code)
_COMMON_CODE = {"source_missing": "file_not_found", "unsupported_type": "usage", "target_exists": "usage",
                "kicad_cli_not_found": "tool_missing", "pcbnew_unavailable": "tool_missing",
                "converter_failed": "tool_error", "no_output": "tool_error"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="foreign design file: EAGLE .brd/.sch, Altium .PcbDoc/.SchDoc, EasyEDA export, KiCad 5 .pro/.sch")
    ap.add_argument("--json", action="store_true", help="accepted for consistency; output is always JSON")
    ap.add_argument("--kicad-cli", dest="kicad_cli")
    ap.add_argument("--kicad-python", dest="kicad_python")
    a = ap.parse_args(argv)
    common.set_json(True)
    source = common.resolve_input(a.source)
    try:
        report = import_design(source, kicad_cli=a.kicad_cli, kicad_python=a.kicad_python)
    except ForeignImportError as exc:
        common.error(_COMMON_CODE[exc.code], exc.message)
    common.emit({"project_dir": report["project_dir"], "report": report}, True)


if __name__ == "__main__":
    main()

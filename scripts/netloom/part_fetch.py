#!/usr/bin/env python3
"""part_fetch - LCSC part -> project-local KiCad libs + lib-table registration.

Usage:
  part_fetch.py --lcsc_id C2040 --project DIR [--json]
  part_fetch.py --register-only --project DIR [--json]

Runs easyeda2kicad (eda venv) into
  <project>/local-parts/parts.{kicad_sym,pretty,3dshapes}/
ensures the project sym-lib-table / fp-lib-table carry exactly one "parts"
entry (project-local, ${KIPRJMOD}), and records the mapping in
<project>/local-parts/parts-index.json (consumed by kicad_bom.py --join).

Exit codes: 0 ok | 1 tool error | 2 usage | 4 easyeda2kicad/venv missing

--json prints: {"project": ..., "part": {"lcsc", "symbols", "footprints", ...}}
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

TABLES = {  # table file -> (s-expr header, project-local uri)
    "sym-lib-table": ("sym_lib_table", "${KIPRJMOD}/local-parts/parts.kicad_sym"),
    "fp-lib-table": ("fp_lib_table", "${KIPRJMOD}/local-parts/parts.pretty"),
}


def ensure_entry(project, table, header, uri):
    """Insert the single "parts" lib entry before the table's closing paren."""
    path = os.path.join(project, table)
    text = open(path).read() if os.path.exists(path) \
        else "(%s\n\t(version 7)\n)\n" % header
    if '(name "parts")' in text:
        return False
    text = text.rstrip()
    if not text.endswith(")"):
        common.error("tool_error", "malformed lib table: " + path)
    line = ('\t(lib (name "parts")(type "KiCad")(uri "%s")(options "")'
            '(descr "local parts (easyeda2kicad)"))\n' % uri)
    with open(path, "w") as fh:
        fh.write(text[:-1].rstrip() + "\n" + line + ")\n")
    return True


def register(project):
    return {t: ensure_entry(project, t, hdr, uri)
            for t, (hdr, uri) in TABLES.items()}


def symbol_names(kicad_sym_path):
    """Top-level symbol names (unit sub-symbols like NAME_1_1 are skipped)."""
    with open(kicad_sym_path) as fh:
        names = re.findall(r'\(symbol "([^"]+)"', fh.read())
    return [n for n in names if not re.search(r"_\d+_\d+$", n)]


def top_level_symbols(text):
    """[(name, block)] for the library-level symbols only.

    KiCad writes library symbols at two-space indent and their unit
    sub-symbols ("NAME_0_1") deeper inside, so the split is on that indent.
    """
    out = []
    parts = re.split(r"\n  \(symbol\s+\"", text)
    for chunk in parts[1:]:
        name, _, rest = chunk.partition('"')
        out.append((name, rest))
    return out


def symbol_for_lcsc(kicad_sym_path, lcsc_id):
    """The symbol that belongs to this LCSC id, matched on its LCSC Part property.

    easyeda2kicad appends into (or replaces inside) one shared library, so a
    position in the library says nothing about which part was just fetched -
    ``symbols[-1]`` returned the wrong part as soon as the library held more
    than one symbol (measured: C25804 -> C57541 -> C25804 gave C57541's symbol).
    """
    with open(kicad_sym_path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    needle = re.compile(r'"LCSC Part"\s*"' + re.escape(lcsc_id) + r'"')
    for name, block in top_level_symbols(text):
        if needle.search(block):
            return name
    return ""


def footprint_for_symbol(kicad_sym_path, symbol):
    """The Footprint property of one symbol ("" when it has none)."""
    if not symbol:
        return ""
    with open(kicad_sym_path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    for name, block in top_level_symbols(text):
        if name == symbol:
            m = re.search(r'\(property\s+"Footprint"\s+"([^"]*)"', block)
            return (m.group(1) if m else "").strip()
    return ""


def footprint_names(pretty_dir):
    if not os.path.isdir(pretty_dir):
        return []
    return sorted(os.path.splitext(f)[0] for f in os.listdir(pretty_dir)
                  if f.endswith(".kicad_mod"))


def fetch(lcsc_id, project):
    tool = os.path.join(os.path.dirname(common.netloom_python()), "easyeda2kicad")
    if not os.path.isfile(tool):
        common.error("missing_dependency", "easyeda2kicad not found: " + tool,
                     exit_code=common.EXIT_MISSING)
    out = os.path.join(project, "local-parts", "parts")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    pretty = os.path.join(project, "local-parts", "parts.pretty")
    # the library is shared by every imported part: what was there before is not this part's
    had_syms = set(symbol_names(out + ".kicad_sym")) if os.path.isfile(out + ".kicad_sym") else set()
    had_fps = set(footprint_names(pretty))
    proc = common.run([tool, "--full", "--lcsc_id=" + lcsc_id,
                       "--output", out, "--overwrite"], timeout=180)
    if proc.returncode != 0 or not os.path.isfile(out + ".kicad_sym"):
        common.error("tool_error", "easyeda2kicad failed for " + lcsc_id,
                     stderr_tail=common.tail((proc.stdout or "") + "\n"
                                             + (proc.stderr or "")))
    register(project)
    sym_path = out + ".kicad_sym"
    symbol = symbol_for_lcsc(sym_path, lcsc_id)
    footprint = footprint_for_symbol(sym_path, symbol)
    part = {"lcsc": lcsc_id, "lib": "parts",
            "symbol": symbol,
            "footprint": footprint,
            "symbols": sorted((set(symbol_names(sym_path)) - had_syms) | ({symbol} if symbol else set())),
            "footprints": sorted((set(footprint_names(pretty)) - had_fps)
                                 | ({footprint.split(":", 1)[-1]} if footprint else set()))}
    idx_path = os.path.join(project, "local-parts", "parts-index.json")
    idx = json.load(open(idx_path)) if os.path.exists(idx_path) else {}
    idx[lcsc_id] = part
    with open(idx_path, "w") as fh:
        json.dump(idx, fh, indent=1, sort_keys=True)
    return part


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lcsc_id", help="LCSC part number, e.g. C2040")
    ap.add_argument("--project", required=True, help="KiCad project directory")
    ap.add_argument("--register-only", action="store_true",
                    help="only ensure the lib-table entries")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    project = os.path.abspath(a.project)
    if not os.path.isdir(project):
        common.error("file_not_found", "project dir not found: " + project)
    if a.register_only:
        payload = {"project": project, "registered": register(project)}
    elif a.lcsc_id:
        if not re.fullmatch(r"C\d+", a.lcsc_id):
            common.error("usage", "lcsc_id must look like C2040")
        payload = {"project": project, "part": fetch(a.lcsc_id, project)}
    else:
        return common.EXIT_USAGE
    common.emit(payload, a.json,
                "parts ready in %s" % os.path.join(project, "local-parts"))
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

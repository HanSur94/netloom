"""PDF spike measuring command (#54): how well do we rebuild a schematic from a PDF?

    python3 tools/pdf-spike/spike.py [--json] [--mismatches]

Reads the corpus PDFs with pdfplumber, clusters graphics into symbols around designator
texts, matches symbol bodies against a fixed set of KiCad library parts and scores the
result against the label files (scoring.py). Read-only: it writes no files. It refuses to
run when pdfplumber or the KiCad symbol libraries are missing. See README.md.
"""

import argparse
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cluster  # noqa: E402
import scoring  # noqa: E402

CORPUS = ("divider-power", "dual-opamp-multiunit", "dense-grid")
DIGITS = 4

# Candidate parts the bodies are compared with: stock KiCad libraries Device and power,
# plus the two parts of the corpus that live elsewhere (Amplifier_Operational, Connector).
CANDIDATES = (
    "Device:R", "Device:R_Small", "Device:R_Potentiometer", "Device:C", "Device:C_Small",
    "Device:C_Polarized", "Device:L", "Device:D", "Device:LED", "Device:Fuse", "Device:Crystal",
    "Device:Q_NPN_BCE", "Device:Q_PNP_BCE",
    "power:GND", "power:+3V3", "power:+5V", "power:+12V", "power:VCC", "power:-5V",
    "Amplifier_Operational:LM358", "Connector:Conn_01x02",
)
MATCH_MAX_DISTANCE = 0.15   # aspect difference, plus PIN_WEIGHT per pin of difference
PIN_WEIGHT = 0.25


def missing_dependencies():
    """Names of what the command needs and cannot find (empty when it can run)."""
    missing = []
    try:
        importlib.import_module("pdfplumber")
    except ImportError:
        missing.append("pdfplumber (pip install -r tools/pdf-spike/requirements.txt)")
    try:
        from netloomcore import library
        if library.system_dir() is None:
            missing.append("KiCad symbol libraries (set NETLOOM_KICAD_SYMBOL_DIR)")
    except ImportError:
        missing.append("netloomcore")
    return missing


# ---- extraction (pdfplumber) --------------------------------------------- #

def extract(pdf_path):
    """First page of a PDF -> (words, rects, lines) as plain dicts (read only)."""
    pdfplumber = importlib.import_module("pdfplumber")
    with pdfplumber.open(pdf_path) as pdf:
        page = pdf.pages[0]
        words = [{k: w[k] for k in ("text", "x0", "x1", "top", "bottom")}
                 for w in page.extract_words()]
        rects = [{k: r[k] for k in ("x0", "x1", "top", "bottom")} for r in page.rects]
        lines = []
        for ln in page.lines:
            (x1, y1), (x2, y2) = ln["pts"][0], ln["pts"][-1]  # already top-down
            lines.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2})
    return words, rects, lines


# ---- library matching (netloomcore, read only) --------------------------- #

def _graphic_points(g):
    d = g.data
    if g.kind == "rect":
        return [d["start"], d["end"]]
    if g.kind in ("poly", "bezier"):
        return list(d["pts"])
    if g.kind == "circle":
        (cx, cy), r = d["center"], d["radius"]
        return [(cx - r, cy - r), (cx + r, cy + r)]
    if g.kind == "arc":
        return [d["start"], d["mid"], d["end"]]
    return []


def load_candidates(names=CANDIDATES):
    """{lib_id: {"aspect", "pins"}} for the candidate parts the libraries have.

    Uses library.find_symbol without a project, so nothing is written. Each library file
    is read once per part; unit 1 (and the shared unit 0) stands for the part.
    """
    from netloomcore import library
    from netloomcore.schematic.load import load_lib_symbol
    out = {}
    for lib_id in names:
        node = library.find_symbol(lib_id)
        if node is None:
            continue
        sym = load_lib_symbol(node)
        pts = [p for g in sym.graphics if g.unit in (0, 1) and g.style in (0, 1)
               for p in _graphic_points(g)]
        pins = [p for p in sym.pins if p.unit in (0, 1) and p.style in (0, 1)]
        aspect = None
        if pts:
            w = max(x for x, _ in pts) - min(x for x, _ in pts)
            h = max(y for _, y in pts) - min(y for _, y in pts)
            aspect = min(w, h) / max(w, h) if max(w, h) else None
        out[lib_id] = {"aspect": aspect, "pins": len(pins)}
    return out


def match_library(sym, candidates):
    """Library part for a found symbol, or None.

    Power symbols match by net name. Others match the candidate whose body aspect ratio and
    pin count are closest, when within MATCH_MAX_DISTANCE (first candidate wins a tie).
    """
    if sym["net"] is not None:
        part = "power:" + sym["net"]
        return part if part in candidates else None
    if sym["aspect"] is None:
        return None
    best, best_d = None, MATCH_MAX_DISTANCE
    for lib_id, c in candidates.items():
        if c["aspect"] is None or lib_id.startswith("power:"):
            continue
        d = abs(sym["aspect"] - c["aspect"]) + PIN_WEIGHT * abs(sym["pins"] - c["pins"])
        if d <= best_d and (best is None or d < best_d):
            best, best_d = lib_id, d
    return best


# ---- one PDF -------------------------------------------------------------- #

def _round(value):
    return round(value, DIGITS) if isinstance(value, float) else value


def measure(name, words, rects, lines, labels, candidates):
    """Cluster, match and score one PDF; returns the result dict (numbers rounded)."""
    found = cluster.cluster(words, rects, lines)
    items = [{"id": s["id"], "texts": s["texts"], "net": s["net"],
              "library_part": match_library(s, candidates)} for s in found["symbols"]]
    sym_m, sym_mm = scoring.score_symbols(items, labels["symbols"])
    txt_m, txt_mm = scoring.score_references(found["texts"], labels["symbols"])
    result = {
        "pdf": name,
        "symbols_found": len(found["symbols"]),
        "texts_found": len(found["texts"]),
        "wires_found": found["wires"],
        "wire_count": labels["wire_count"],
        "symbols": sym_m,
        "texts": txt_m,
        "library_matches": sym_m["library_matches"],
        "mismatches": sym_mm + txt_mm,
    }
    return {k: ({a: _round(b) for a, b in v.items()} if isinstance(v, dict) else _round(v))
            for k, v in result.items()}


def run(corpus_dir=HERE):
    """Measure every corpus PDF. Needs pdfplumber and the KiCad libraries."""
    candidates = load_candidates()
    results = []
    for stem in CORPUS:
        words, rects, lines = extract(os.path.join(corpus_dir, stem + ".pdf"))
        with open(os.path.join(corpus_dir, stem + ".labels.json"), encoding="utf-8") as fh:
            labels = json.load(fh)
        results.append(measure(stem + ".pdf", words, rects, lines, labels, candidates))
    return {"candidates": sorted(candidates), "results": results}


# ---- output ---------------------------------------------------------------- #

def _prf(m):
    return "TP %d  precision %.2f  recall %.2f" % (m["tp"], m["precision"], m["recall"])


def format_table(report, show_mismatches=False):
    out = []
    for r in report["results"]:
        out += [
            r["pdf"],
            "  symbols found     %d  (labelled %d)   %s" % (r["symbols_found"], r["symbols"]["labelled"], _prf(r["symbols"])),
            "  reference texts   %d  (labelled %d)   %s" % (r["texts_found"], r["texts"]["labelled"], _prf(r["texts"])),
            "  wires found       %d  (labelled wire_count %d)" % (r["wires_found"], r["wire_count"]),
            "  library matches   %d of %d found symbols matched the labelled library_part"
            % (r["library_matches"], r["symbols_found"]),
        ]
        if show_mismatches:
            out.append("  mismatches (%d):" % len(r["mismatches"]))
            out += ["    %-14s %-6s %s  %s" % (m["kind"], m["scope"], m["reference"], m["detail"])
                    for m in r["mismatches"]]
        out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Measure PDF-to-schematic extraction on the spike corpus.")
    ap.add_argument("--json", action="store_true", help="print JSON (with mismatches) instead of the table")
    ap.add_argument("--mismatches", action="store_true", help="also list the mismatches in the table")
    args = ap.parse_args(argv)
    missing = missing_dependencies()
    if missing:
        sys.stderr.write("pdf-spike cannot run, missing dependency: %s\n" % "; ".join(missing))
        return 2
    report = run()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(format_table(report, args.mismatches))
    return 0


if __name__ == "__main__":
    sys.exit(main())

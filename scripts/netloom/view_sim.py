"""SPICE workspace backend for /api/v1/sim/* (v6 simulation editor).

  GET  /api/v1/sim/decks              .cir/.sp/.net decks of the project
  GET  /api/v1/sim/deck?file=REL      deck text + parsed components/nets
  POST /api/v1/sim/save               {file, text}       write a deck
  POST /api/v1/sim/from-schematic     {file?}            kicad-cli spice netlist -> sim/<name>.cir
  POST /api/v1/sim/run                {file | text, analysis: {type, ...}}
  POST /api/v1/sim/schematic-run      {file, analysis, currents?: [ref]}
                                      simulate a .kicad_sch; traces carry net/ref
  POST /api/v1/sim/thermal            {file, ambient_c?, parts?: {REF: {power_w?, theta_ja?}}}
                                      Tj screening per footprint of a .kicad_pcb as checks-panel findings
  POST /api/v1/sim/new                {name}             empty sim/<name>.kicad_sch
  GET  /api/v1/sim/firmware/availability   LabWired found? version, chips, install hint
  GET  /api/v1/sim/firmware/setup          the saved firmware-run setup (null when none)
  POST /api/v1/sim/firmware/setup     {setup, choices?}  validate + save (400 when invalid)
  POST /api/v1/sim/firmware/run       {file, time_limit?} run the saved setup with labwired;
                                      the result object, or {ok: false, message}

A run never touches the deck on disk: the analysis the user picked replaces
the deck's own directives in a scratch copy, ngspice runs in batch mode once
with a raw file (vectors for the plot) and, when the deck has .meas lines,
once without (ngspice cannot measure while writing raw in batch mode).
Vectors are thinned to MAX_POINTS for the browser.
"""

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common  # noqa: E402
import firmware_run  # noqa: E402
import spice_run  # noqa: E402
import thermal  # noqa: E402

DECK_EXTS = (".cir", ".sp", ".spice", ".net")
MAX_POINTS = 4000
MAX_DECK = 512 * 1024
RUN_TIMEOUT = 120
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?[a-zA-Z]*"


def _tool(name):
    try:
        return getattr(common, name)()
    except SystemExit:                     # common exits when a tool is missing
        return None


class SimError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _rel_path(root, rel, must_exist=True):
    if not isinstance(rel, str) or not rel or len(rel) > 300 or not rel.lower().endswith(DECK_EXTS):
        raise SimError(400, "deck must be a project-relative %s file" % "/".join(DECK_EXTS))
    if rel.startswith(("/", "~")) or "\\" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        raise SimError(400, "deck must be project-relative")
    real_root = os.path.realpath(root)
    path = os.path.realpath(os.path.join(real_root, rel))
    if not path.startswith(real_root + os.sep):
        raise SimError(400, "deck outside project")
    if must_exist and not os.path.isfile(path):
        raise SimError(404, "no such deck")
    return path


def list_decks(root):
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".")
                             and d not in ("derived", "node_modules", "fab", "backups"))
        for name in sorted(filenames):
            if name.lower().endswith(DECK_EXTS):
                rel = os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/")
                out.append(rel)
        if len(out) > 200:
            break
    return out


def deck_info(text):
    comps, nets = spice_run.parse_deck(text)
    analyses = [m.group(0).strip() for m in re.finditer(
        r"^\s*\.(tran|ac|dc|op)\b.*$", text, re.I | re.M)]
    sources = [c["ref"] for c in comps if c["ref"][:1].upper() in "VI"]
    return {"components": comps, "nets": nets, "analyses": analyses, "sources": sources,
            "has_meas": bool(re.search(r"^\s*\.meas", text, re.I | re.M))}


# ---- analysis directive ---------------------------------------------------- #

def _val(params, key, default=None):
    v = params.get(key, default)
    if v is None:
        raise SimError(400, "analysis needs %s" % key)
    v = str(v).strip()
    if not re.fullmatch(_NUM, v):
        raise SimError(400, "%s must be a SPICE number (e.g. 10u, 1k)" % key)
    return v


def directive(analysis):
    if not isinstance(analysis, dict):
        raise SimError(400, "analysis must be an object")
    kind = analysis.get("type", "deck")
    if kind == "deck":
        return kind, None
    if kind == "tran":
        start = analysis.get("start")
        return kind, ".tran %s %s%s" % (_val(analysis, "step"), _val(analysis, "stop"),
                                        " " + _val(analysis, "start") if start not in (None, "", "0") else "")
    if kind == "ac":
        ppd = int(analysis.get("ppd", 20))
        if not 1 <= ppd <= 1000:
            raise SimError(400, "ppd must be 1..1000")
        return kind, ".ac dec %d %s %s" % (ppd, _val(analysis, "fstart", "1"), _val(analysis, "fstop", "1Meg"))
    if kind == "dc":
        src = str(analysis.get("source") or "")
        if not re.fullmatch(r"[VvIi][\w]{0,30}", src):
            raise SimError(400, "dc sweep needs a V/I source name")
        return kind, ".dc %s %s %s %s" % (src, _val(analysis, "start"), _val(analysis, "stop"),
                                          _val(analysis, "step"))
    if kind == "op":
        return kind, ".op"
    raise SimError(400, "unknown analysis %r" % kind)


def derived_deck(text, kind, line):
    """Deck text with the chosen analysis replacing the deck's own."""
    if line is None:
        return text
    out = []
    for raw in text.splitlines():
        if spice_run.DIRECTIVE_RE.match(raw):
            continue
        if kind != "tran" and spice_run.MEASLINE_RE.match(raw):
            continue
        out.append(raw)
    return before_end("\n".join(out), line)


def before_end(text, line):
    """Deck text with one more line just before its .end."""
    out = text.splitlines()
    for i, raw in enumerate(out):
        if spice_run.END_RE.match(raw):
            out.insert(i, line)
            break
    else:
        out += [line, ".end"]
    return "\n".join(out) + "\n"


# ---- run -------------------------------------------------------------------- #

def _thin(xs, cols):
    n = len(xs)
    if n <= MAX_POINTS:
        return xs, cols
    step = n / float(MAX_POINTS)
    idx = sorted(set(int(k * step) for k in range(MAX_POINTS)) | {n - 1})
    return [xs[i] for i in idx], {k: [v[i] for i in idx] for k, v in cols.items()}


def _unit(name):
    n = name.lower()
    if n.startswith("i(") or n.endswith("#branch") or n.startswith("@"):
        return "A"
    return "V"


def _finite(v):
    return v if isinstance(v, float) and math.isfinite(v) else None


def run(root, body):
    text = body.get("text")
    if text is None:
        text = open(_rel_path(root, body.get("file")), encoding="utf-8", errors="replace").read()
    if not isinstance(text, str) or len(text) > MAX_DECK:
        raise SimError(400, "deck text missing or too big")
    kind, line = directive(body.get("analysis") or {"type": "deck"})
    # decks include models relative to themselves: run next to the original
    cwd = os.path.dirname(_rel_path(root, body["file"])) if body.get("file") else root
    deck = derived_deck(text, kind, line)
    out = _ngspice(deck, kind, line, cwd)
    out["auto_sources"], out["unreadable_power_nets"] = [], []
    out["summary"] = summarize(out, deck)
    return out


def _ngspice(deck_text, kind, line, cwd):
    ngs = _tool("ngspice")
    if not ngs:
        raise SimError(503, "ngspice not installed (brew install ngspice)")
    work = tempfile.mkdtemp(prefix="netloom-sim-")
    deck = os.path.join(work, "deck.cir")
    with open(deck, "w", encoding="utf-8") as fh:
        fh.write(deck_text)
    raw, log = os.path.join(work, "out.raw"), os.path.join(work, "out.log")
    try:
        proc = subprocess.run([ngs, "-b", "-o", log, "-r", raw, deck], cwd=cwd,
                              capture_output=True, text=True, timeout=RUN_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise SimError(504, "ngspice timed out after %d s" % RUN_TIMEOUT)
    log_text = open(log, encoding="utf-8", errors="replace").read() if os.path.isfile(log) else ""
    log_text += (proc.stdout or "") + (proc.stderr or "")
    measures, errors = spice_run.parse(log_text)
    if re.search(r"^\s*\.meas", deck_text, re.I | re.M):
        log2 = os.path.join(work, "meas.log")
        subprocess.run([ngs, "-b", "-o", log2, deck], cwd=cwd, capture_output=True,
                       text=True, timeout=RUN_TIMEOUT)
        if os.path.isfile(log2):
            m2, e2 = spice_run.parse(open(log2, encoding="utf-8", errors="replace").read())
            measures.update(m2)
            errors += [e for e in e2 if e not in errors]
    out = {"ok": proc.returncode == 0 and os.path.isfile(raw), "analysis": kind,
           "directive": line, "returncode": proc.returncode,
           "measures": {k: _finite(float(v)) for k, v in measures.items()},
           "errors": errors[:40], "log": log_text[-6000:], "x": None, "traces": []}
    parsed = spice_run.read_raw(raw) if os.path.isfile(raw) else None
    if parsed and _is_op(kind, deck_text):
        # an operating point has no scale vector: every vector is a value
        xname, xs, cols = parsed
        out["op"] = {name: _finite(float(abs(v[0]) if isinstance(v[0], complex) else v[0]))
                     for name, v in [(xname, xs)] + list(cols.items()) if v}
        parsed = None
    if parsed:
        xname, xs, cols = parsed
        xs = [x.real if isinstance(x, complex) else x for x in xs]
        xs, cols = _thin(xs, cols)
        complex_data = any(isinstance(v, complex) for s in cols.values() for v in s[:1])
        out["x"] = {"name": xname, "values": xs,
                    "unit": "Hz" if xname.lower().startswith("freq") else
                            ("s" if xname.lower() == "time" else "V"),
                    "log": complex_data}
        for name, series in cols.items():
            if complex_data:
                mags = [abs(v) for v in series]
                out["traces"].append({
                    "name": name, "unit": _unit(name),
                    "values": [_finite(20 * math.log10(m)) if m > 0 else None for m in mags],
                    "phase": [_finite(math.degrees(math.atan2(v.imag, v.real))) for v in series],
                    "db": True})
            else:
                out["traces"].append({"name": name, "unit": _unit(name),
                                      "values": [_finite(float(v)) for v in series]})
    shutil.rmtree(work, ignore_errors=True)
    if not out["ok"] and not out["errors"]:
        out["errors"] = [l for l in log_text.splitlines() if "rror" in l][:20] or \
            ["ngspice exited %d" % proc.returncode]
    return out


def _is_op(kind, deck_text):
    if kind == "op":
        return True
    found = [m.group(1).lower() for m in re.finditer(
        r"^\s*\.(tran|ac|dc|op)\b", deck_text, re.I | re.M)]
    return kind == "deck" and found == ["op"]


# ---- simulation schematics ---------------------------------------------------- #
#
# A simulation schematic is an ordinary .kicad_sch with Simulation_SPICE parts
# (or any parts with Sim.* fields). kicad-cli writes its SPICE netlist; the
# chosen analysis and probes are added here, and vectors are mapped back to
# the schematic's nets so the client can colour wires and annotate them.

GROUND_NETS = ("0", "GND", "GNDA", "AGND", "DGND")
EMPTY_SCH = """(kicad_sch
\t(version 20250114)
\t(generator "eeschema")
\t(generator_version "9.0")
\t(uuid "%s")
\t(paper "A4")
\t(lib_symbols)
\t(sheet_instances
\t\t(path "/"
\t\t\t(page "1")
\t\t)
\t)
\t(embedded_fonts no)
)
"""


def spice_net(name):
    """eeschema net name -> the vector name ngspice reports (lowercased)."""
    for ch in "() ":
        name = name.replace(ch, "_")
    return name.lower()


def _api():
    import view_api_v1
    return view_api_v1


def export_netlist(root, rel):
    """kicad-cli SPICE netlist of a schematic, ground nets renamed to 0."""
    cli = _tool("kicad_cli")
    if not cli:
        raise SimError(503, "kicad-cli not installed")
    path = _api().resolve_rel(root, rel, ".kicad_sch")
    work = tempfile.mkdtemp(prefix="netloom-simnet-")
    out = os.path.join(work, "net.cir")
    try:
        proc = subprocess.run([cli, "sch", "export", "netlist", "--format", "spice", "-o", out, path],
                              capture_output=True, text=True, timeout=120,
                              cwd=os.path.realpath(root))      # project-relative Sim.Library paths
        if proc.returncode != 0 or not os.path.isfile(out):
            raise SimError(500, "netlist export failed: %s" % (proc.stderr or proc.stdout)[-300:])
        text = open(out, encoding="utf-8", errors="replace").read()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    lines = []
    for raw in text.splitlines():
        if raw[:1].isalpha():
            raw = " ".join("0" if tok.upper() in GROUND_NETS else tok for tok in raw.split(" "))
        lines.append(raw)
    return "\n".join(lines) + "\n", path


# terminal whose current a probe reports: R/C/L/D the second (current flows
# pin 1 -> pin 2), transistors the first (collector / drain)
AMMETER_NODE = {"r": 2, "c": 2, "l": 2, "d": 2, "q": 1, "m": 1, "j": 1}


def add_ammeters(deck, refs, names=None):
    """Splice a 0 V source in series with each part: i(vprobe_<ref>) is then
    its current in every analysis (ngspice has no AC device currents).
    Returns (deck, {vector: ref}); V sources report i(v) as they are.
    `names` maps a deck element to the part it stands for (a MOSFET with the
    reference Q2 is the element MQ2)."""
    wanted = {str(r).lower(): str(r) for r in refs if re.fullmatch(r"[A-Za-z][\w]{0,30}", str(r))}
    for element, part in (names or {}).items():
        if part.lower() in wanted and element != part.lower():
            wanted[element] = wanted.pop(part.lower())
    vectors, lines = {}, []
    for raw in deck.splitlines():
        toks = raw.split()
        ref = toks[0].lower() if toks and raw[:1].isalpha() else ""
        if ref in wanted and ref[0] == "v":
            vectors["i(%s)" % ref] = wanted[ref]
        elif ref in wanted and ref[0] in AMMETER_NODE and len(toks) > AMMETER_NODE[ref[0]] + 1:
            k = AMMETER_NODE[ref[0]]
            outer, inner = toks[k], "%s__probe" % ref
            toks[k] = inner
            src = "vprobe_%s" % ref
            # + side is where current enters the probe: from the part (pin 2)
            # or from the circuit (collector / drain)
            plus, minus = (inner, outer) if k == 2 else (outer, inner)
            lines += [" ".join(toks), "%s %s %s 0" % (src, plus, minus)]
            vectors["i(%s)" % src] = wanted[ref]
            continue
        lines.append(raw)
    return "\n".join(lines) + "\n", vectors


# ---- automatic supplies and the plain-text summary ---------------------------- #

_RAIL_RE = re.compile(r"(?:VCC_|\+)?(\d+)V(\d*)", re.I)


def rail_voltage(name):
    """Volts a power net name stands for ('+3V3', '5V', 'VCC_3V3'), else None."""
    m = _RAIL_RE.fullmatch(name or "")
    return float(m.group(1) + ("." + m.group(2) if m.group(2) else "")) if m else None


def _volts(v):
    return int(v) if v == int(v) else v


def _is_vsource(raw):
    return raw[:1] in ("V", "v") and len(raw.split()) >= 3


def add_supplies(netlist, power_nets):
    """Ideal DC source from every readable power net without a placed voltage
    source to node 0. Returns (netlist, [{net, volts, source}], unreadable)."""
    driven = set()
    for raw in netlist.splitlines():
        if _is_vsource(raw):
            driven.update(t.lower() for t in raw.split()[1:3])
    added, unreadable, text = [], [], netlist
    for name in power_nets:
        if spice_net(name) in driven:
            continue
        volts = rail_voltage(name)
        if volts is None:
            unreadable.append(name)
            continue
        src = "vsupply_%d" % (len(added) + 1)
        text = before_end(text, "%s %s 0 DC %g" % (src, name, volts))
        added.append({"net": name, "volts": _volts(volts), "source": src})
    return text, added, unreadable


def _stats(values, db):
    vals = [10 ** (v / 20.0) if db else v for v in values if v is not None]
    return (sum(vals) / len(vals), min(vals), max(vals)) if vals else None


def summarize(result, netlist, auto_sources=(), unreadable=()):
    """Plain text: one line per rail (mean/min/max volts) and one per voltage
    source (current it delivers). Sources the backend added are marked."""
    series = {}
    for t in result.get("traces") or []:
        series[t["name"].lower()] = _stats(t.get("values") or [], t.get("db"))
    for k, v in (result.get("op") or {}).items():
        series[k.lower()] = None if v is None else (v, v, v)
    auto = {a["source"].lower(): a for a in auto_sources}
    rails, sources = [], []
    for raw in netlist.splitlines():
        toks = raw.split()
        if not _is_vsource(raw) or toks[0].lower().startswith("vprobe_"):
            continue
        mark = " [automatic]" if toks[0].lower() in auto else ""
        cur = series.get("i(%s)" % toks[0].lower())
        if cur:      # ngspice counts current into the + terminal; flip to "delivered"
            sources.append("source %s delivers %.4g A (mean)%s" % (toks[0], -cur[0], mark))
        for node in toks[1:3]:
            st = series.get("v(%s)" % spice_net(node))
            if node != "0" and st and not any(r[0] == node for r in rails):
                rails.append((node, "rail %s: mean %.4g V, min %.4g V, max %.4g V%s" %
                              ((node,) + st + (mark,))))
    lines = [r[1] for r in rails] + sources
    for a in auto_sources:
        lines.append("automatic source %s supplies %s with %g V" % (a["source"], a["net"], a["volts"]))
    for name in unreadable:
        lines.append("power net %s: voltage not readable from its name, no source added; "
                     "add a source by hand" % name)
    return "\n".join(lines)


def power_nets(doc):
    """Names of the non-ground nets a power symbol sits on."""
    power = {s["ref"] for s in doc["symbols"] if str(s.get("lib_id", "")).startswith("power:")}
    return [n["name"] for n in doc["nets"]
            if n["name"] not in GROUND_NETS and any(p[0] in power for p in n["pins"])]


MODEL_DIR = "sim/models"
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,79}")


def _model_header(sheet, res, points):
    pages = sorted({p["page"] for p in points if isinstance(p.get("page"), int)})
    lines = ["* Diode model fitted by Netloom to the forward-voltage points of its datasheet",
             "* Datasheet: %s" % sheet,
             "* Pages of the points used: %s" % (", ".join(map(str, pages)) or "unknown"),
             "* Max error against the datasheet: %.1f mV (limit %.0f mV)"
             % (res["max_error_v"] * 1e3, res["max_error_limit_v"] * 1e3)]
    if any(p.get("from_curve") for p in points):
        lines.append("* Some points were read from a curve in the datasheet, not from a table: "
                     "points read from a curve are less exact")
    return "\n".join(lines)


def generate_model(root, path, doc, part):
    """Fit a diode model to the Vf points of the part's cached datasheet, write
    sim/models/<value>.lib and point the symbol at it (one undo step).

    -> {"ok": True, "library", "model", "max_error_v"} or {"ok": False, "error",
    "max_error_v"?, "worst_point"?}. A refusal writes and changes nothing."""
    import datasheet
    import part_extract
    import sim_models
    import spice_fit
    import view_commands
    value = part["value"]
    if not FILE_NAME.fullmatch(value) or value.endswith("."):
        return {"ok": False, "error": "the value %r cannot be a model file name" % value}
    entry = sim_models.datasheet_of(part, root)
    if not entry:
        return {"ok": False, "error": "fetch the datasheet first"}
    got = part_extract.extract(value, os.path.join(datasheet.sheet_dir(root), entry["name"]))
    if not got.get("ok"):
        return {"ok": False, "error": got.get("error") or "the datasheet could not be read"}
    points = [p for p in ((got["draft"].get("spice") or {}).get("vf_points") or [])
              if isinstance(p, dict)]
    if not points:
        return {"ok": False, "error": "no forward-voltage points found in the datasheet"}
    name = "D" + re.sub(r"\W", "_", value)
    try:
        res = spice_fit.fit([{"current_a": p.get("if_a"), "vf_v": p.get("vf_v")}
                             for p in points], name)
    except spice_fit.InputError as exc:
        return {"ok": False, "error": "unusable datasheet points: %s" % exc}
    check = res["ngspice_check"]
    if res["refused"] or check["status"] == "failed":
        return {"ok": False, "error": res.get("message") or "ngspice check failed: %s"
                % check.get("message", "the model does not reproduce the points"),
                "max_error_v": res["max_error_v"], "worst_point": res["worst_point"]}
    rel = "%s/%s.lib" % (MODEL_DIR, value)
    target = os.path.join(os.path.realpath(root), *rel.split("/"))
    existed = os.path.exists(target)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(_model_header(entry["name"], res, points) + "\n" + res["model"] + "\n")
    ids = [s["uuid"] for s in doc["symbols"] if s.get("ref") == part["ref"]]
    try:
        view_commands.apply("sch", path, root, [
            {"op": "set-fields", "uuids": ids, "fields": {"Sim.Library": rel, "Sim.Name": name}}])
    except view_commands.CommandError as exc:
        if not existed:
            os.unlink(target)
        return {"ok": False, "error": "cannot set the model on %s: %s" % (part["ref"], exc)}
    return {"ok": True, "library": rel, "model": name, "max_error_v": res["max_error_v"]}


def build_circuit(root, rel, choices, precheck=None, hide=(), keep_nets=()):
    """The circuit of a schematic as a netlist, the part a schematic run and a
    firmware run share: export, ground check, model choices (standin /
    exclude), built-in models, automatic supplies.

    precheck(netlist) runs after the ground check (request validation of the
    caller). `hide` are references left out of the netlist in memory only (a
    microcontroller); `keep_nets` are nets that get no automatic supply.
    Returns {"needs_choice": response} while parts wait for a choice, else the
    circuit: netlist, doc, path, folder, aliases, models, auto_sources,
    unreadable."""
    netlist, path = export_netlist(root, rel)
    from netloomcore.schematic import document
    doc, _ = document.load_document(path)
    if not any(n["name"] in GROUND_NETS for n in doc["nets"]):
        raise SimError(400, "the circuit has no ground: place a GND or 0 symbol")
    if precheck:
        precheck(netlist)
    # every part needs a model before ngspice starts: built-in ones are wired
    # in, the rest wait for a choice per part (sim_models.py)
    import sim_models
    if not isinstance(choices, dict) or len(choices) > 200:
        raise SimError(400, "choices must be an object: reference -> standin | exclude")
    for ref, choice in choices.items():
        if choice not in sim_models.CHOICES:
            raise SimError(400, "choice for %s must be standin or exclude" % ref)
    folder = os.path.dirname(path)
    hidden = {str(r).lower() for r in hide}

    def without_hidden(netlist, doc):
        if not hidden:
            return netlist, doc
        for sym in doc["symbols"]:
            if str(sym.get("ref", "")).lower() in hidden:
                sym["exclude_from_sim"] = True
        keep = [l for l in netlist.splitlines()
                if not (l[:1].isalpha() and l.split()[0].lower() in hidden | {"x" + h for h in hidden})]
        return "\n".join(keep) + "\n", doc

    netlist, doc = without_hidden(netlist, doc)
    parts = sim_models.plan(doc, netlist, folder)
    opts = {p["ref"]: sim_models.options(p, root) for p in parts if p["status"] == "unmodelled"}
    for ref, choice in choices.items():
        if choice == "generate" and ref in opts:
            gen = next(o for o in opts[ref] if o["id"] == "generate")
            if not gen["available"]:
                raise SimError(400, "cannot generate a model for %s: %s" % (ref, gen["reason"]))

    def allowed(ref):
        return any(o["id"] == choices.get(ref) and o["available"] for o in opts[ref])
    open_parts = [p for p in parts if p["status"] == "unmodelled" and not allowed(p["ref"])]
    if open_parts:
        # ok: the request was understood; ran: ngspice did not start
        return {"needs_choice": {
            "ok": True, "ran": False, "needs_choice": True, "file": rel,
            "parts": [{"ref": p["ref"], "value": p["value"], "lib_id": p["lib_id"],
                       "kind": p["kind"], "kind_label": sim_models.KIND_LABELS.get(p["kind"], ""),
                       "options": opts[p["ref"]]} for p in open_parts],
            "note": "%d part(s) have no simulation model: choose per part" % len(open_parts)}}
    generated = {}
    for p in parts:
        if p["status"] == "unmodelled" and choices.get(p["ref"]) == "generate":
            generated[p["ref"]] = generate_model(root, path, doc, p)
    if generated:
        refused = sorted(r for r, g in generated.items() if not g["ok"])
        if refused:                           # the run does not start; written models stay
            return {"needs_choice": {
                "ok": True, "ran": False, "needs_choice": False, "file": rel, "parts": [],
                "generate": generated,
                "note": "no model generated for %s: see 'generate'" % ", ".join(refused)}}
        netlist, path = export_netlist(root, rel)
        doc, _ = document.load_document(path)
        netlist, doc = without_hidden(netlist, doc)
        parts = sim_models.plan(doc, netlist, folder)
    excluded = sorted(p["ref"] for p in parts if p["status"] == "unmodelled"
                      and choices.get(p["ref"]) == "exclude")
    if excluded:
        import view_commands
        ids = [s["uuid"] for s in doc["symbols"] if s.get("ref") in excluded]
        try:
            view_commands.apply("sch", path, root, [
                {"op": "set-props", "uuid": u, "flags": {"exclude_from_sim": True}} for u in ids])
        except view_commands.CommandError as exc:
            raise SimError(400, "cannot exclude %s: %s" % (", ".join(excluded), exc))
        netlist, path = export_netlist(root, rel)
        doc, _ = document.load_document(path)
        netlist, doc = without_hidden(netlist, doc)
        parts = sim_models.plan(doc, netlist, folder)
    standins = {p["ref"] for p in parts if p["status"] == "unmodelled"
                and choices.get(p["ref"]) == "standin"}
    try:
        netlist, handled, aliases = sim_models.rewrite(netlist, doc, parts, standins, GROUND_NETS)
    except ValueError as exc:
        raise SimError(400, "cannot wire a model in: %s" % exc)
    models = dict(handled)
    for ref in excluded:
        models[ref] = {"how": "excluded"}
    for ref, g in generated.items():
        models[ref] = {"how": "generated", "model": g["model"], "kind": "diode",
                       "library": g["library"]}
    skip = {spice_net(n) for n in keep_nets}
    netlist, auto_sources, unreadable = add_supplies(
        netlist, [n for n in power_nets(doc) if spice_net(n) not in skip])
    return {"netlist": netlist, "doc": doc, "path": path, "folder": folder, "aliases": aliases,
            "models": models, "auto_sources": auto_sources, "unreadable": unreadable,
            "generated": generated}


def run_schematic(root, body):
    rel = body.get("file") or _api().default_file(root, ".kicad_sch")
    state = {}

    def precheck(netlist):
        state["kind"], state["line"] = directive(body.get("analysis") or {"type": "deck"})
        if state["line"] is None and not re.search(r"^\s*\.(tran|ac|dc|op)\b", netlist, re.I | re.M):
            raise SimError(400, "pick an analysis (the schematic has no .tran/.ac/.dc/.op text)")
        currents = body.get("currents") or []
        if not isinstance(currents, list) or len(currents) > 32:
            raise SimError(400, "currents must be a list of references")
        state["currents"] = currents

    built = build_circuit(root, rel, body.get("choices") or {}, precheck)
    if "needs_choice" in built:
        return built["needs_choice"]
    kind, line, currents = state["kind"], state["line"], state["currents"]
    netlist, doc, folder, aliases = built["netlist"], built["doc"], built["folder"], built["aliases"]
    models, auto_sources, unreadable = built["models"], built["auto_sources"], built["unreadable"]
    deck, ammeters = add_ammeters(derived_deck(netlist, kind, line), currents, aliases)
    out = _ngspice(deck, kind, line, folder)
    out["auto_sources"], out["unreadable_power_nets"] = auto_sources, unreadable
    out["models"] = models
    if built["generated"]:
        out["generate"] = built["generated"]
    # the ammeters' inner nodes are ours, not the user's
    out["traces"] = [t for t in out["traces"] if "__probe" not in t["name"]]
    if out.get("op"):
        out["op"] = {k: v for k, v in out["op"].items() if "__probe" not in k}
    # vector -> net id, and the inverse for probes
    by_vec, names = {}, {}
    for n in doc["nets"]:
        if n["name"] in GROUND_NETS:
            continue
        by_vec["v(%s)" % spice_net(n["name"])] = n["id"]
        names[n["id"]] = n["name"]
    refs = {s["ref"].lower(): s["ref"] for s in doc["symbols"]}

    def ref_of(vec):
        vec = vec.lower()
        if vec in ammeters:
            return ammeters[vec]
        m = re.fullmatch(r"i\((v\w*)\)", vec)
        return refs.get(m.group(1)) if m else None

    for t in out["traces"]:
        t["net"] = by_vec.get(t["name"].lower())
        t["ref"] = ref_of(t["name"])
        t["net_name"] = names.get(t["net"])
        t["label"] = ("V(%s)" % names[t["net"]].lstrip("/") if t["net"] is not None else
                      "I(%s)" % t["ref"] if t["ref"] else t["name"])
    if out.get("op"):
        out["op_nets"] = {str(by_vec[k]): v for k, v in out["op"].items() if k in by_vec}
        out["op_refs"] = {ref_of(k): v for k, v in out["op"].items() if ref_of(k)}
        for n in doc["nets"]:
            if n["name"] in GROUND_NETS:
                out["op_nets"][str(n["id"])] = 0.0
    out["file"] = rel
    out["netlist"] = deck
    out["summary"] = summarize(out, deck, auto_sources, unreadable)
    return out


def new_schematic(root, body):
    name = str(body.get("name") or "")
    if not re.fullmatch(r"[A-Za-z0-9][\w\-]{0,60}", name):
        raise SimError(400, "name: letters, digits, - and _ only")
    rel = "sim/%s.kicad_sch" % name
    path = os.path.join(root, rel)
    if os.path.exists(path):
        raise SimError(409, "%s already exists" % rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    template = body.get("template") or "empty"
    if template not in ("empty", "rc"):
        raise SimError(400, "template: empty or rc")

    def write():
        import uuid
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(EMPTY_SCH % uuid.uuid4())
        if template == "rc":
            import view_commands
            view_commands.apply("sch", path, root, RC_LOWPASS)

    _api().write_attributed(rel, path, body, write)
    return {"ok": True, "file": rel}


# first-order RC low-pass (fc = 1.59 kHz) driven by a 1 kHz sine
RC_LOWPASS = [
    {"op": "place-symbol", "lib_id": "Simulation_SPICE:VSIN", "at": [50.8, 63.5]},
    {"op": "place-symbol", "lib_id": "Device:R", "at": [63.5, 55.88], "angle": 90, "value": "1k"},
    {"op": "place-symbol", "lib_id": "Device:C", "at": [76.2, 63.5], "value": "100n"},
    {"op": "place-symbol", "lib_id": "power:GND", "at": [50.8, 76.2]},
    {"op": "place-symbol", "lib_id": "power:GND", "at": [76.2, 76.2]},
    {"op": "add-wire", "points": [[50.8, 58.42], [50.8, 55.88], [59.69, 55.88]]},
    {"op": "add-wire", "points": [[67.31, 55.88], [76.2, 55.88], [76.2, 59.69]]},
    {"op": "add-wire", "points": [[50.8, 68.58], [50.8, 76.2]]},
    {"op": "add-wire", "points": [[76.2, 67.31], [76.2, 76.2]]},
    {"op": "add-label", "text": "in", "at": [50.8, 55.88]},
    {"op": "add-label", "text": "out", "at": [76.2, 55.88]},
]


def from_schematic(root, body):
    cli = _tool("kicad_cli")
    if not cli:
        raise SimError(503, "kicad-cli not installed")
    view_api_v1 = _api()
    rel = body.get("file") or view_api_v1.default_file(root, ".kicad_sch")
    path = view_api_v1.resolve_rel(root, rel, ".kicad_sch")
    base = os.path.splitext(os.path.basename(rel))[0]
    out_rel = "sim/%s.cir" % base
    out = os.path.join(root, out_rel)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    proc = subprocess.run([cli, "sch", "export", "netlist", "--format", "spice", "-o", out, path],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not os.path.isfile(out):
        raise SimError(500, "netlist export failed: %s" % (proc.stderr or proc.stdout)[-300:])
    text = open(out, encoding="utf-8", errors="replace").read()
    return {"ok": True, "file": out_rel, "text": text, "info": deck_info(text)}


# ---- dispatch --------------------------------------------------------------- #

def get(path, qs, root):
    if path == "/api/v1/sim/decks":
        return {"ok": True, "decks": list_decks(root),
                "ngspice": bool(_tool("ngspice"))}
    if path == "/api/v1/sim/deck":
        rel = (qs.get("file") or [""])[0]
        text = open(_rel_path(root, rel), encoding="utf-8", errors="replace").read()
        return {"ok": True, "file": rel, "text": text, "info": deck_info(text)}
    if path == "/api/v1/sim/firmware/availability":
        return firmware_availability()
    if path == "/api/v1/sim/firmware/setup":
        saved = firmware_run.load_setup(root)
        return {"ok": True, "setup": saved.get("setup"), "choices": saved.get("choices", {})}
    raise SimError(404, "unknown sim endpoint")


def firmware_availability():
    found = common.labwired()
    if not found["available"]:
        return {"ok": True, "available": False, "hint": found["hint"]}
    chips = firmware_run.list_chips()
    return {"ok": True, "available": True,
            "version": firmware_run._version(found["path"], None),
            "chips": chips.get("chips", [])}


def save_firmware_setup(root, body):
    raw = body.get("setup")
    choices = body.get("choices") or {}
    if not isinstance(raw, dict) or not isinstance(choices, dict):
        raise SimError(400, "setup must be an object")
    chips = firmware_run.list_chips()
    if not chips["ok"]:
        raise SimError(400, chips["error"]["message"])
    try:
        firmware_run.validate_setup(raw, root, chips["chips"])
    except firmware_run.SetupError as exc:
        raise SimError(400, str(exc))
    firmware_run.save_setup(root, raw, choices)
    return {"ok": True}


def _number(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SimError(400, "%s must be a finite number" % what)
    return float(value)


NO_OP_MESSAGE = ("no operating point available: install ngspice and kicad-cli "
                 "(and keep the .kicad_sch next to the board) to derive power from the circuit, "
                 "or enter P per part (parts: {REF: {power_w}})")


def thermal_estimate(root, body):
    rel = body.get("file")
    if not isinstance(rel, str) or not rel.endswith(".kicad_pcb"):
        raise SimError(400, "file must be a project-relative .kicad_pcb")
    if rel.startswith(("/", "~")) or "\\" in rel or any(p in ("", ".", "..") for p in rel.split("/")):
        raise SimError(400, "file must be project-relative")
    real_root = os.path.realpath(root)
    pcb = os.path.realpath(os.path.join(real_root, rel))
    if not pcb.startswith(real_root + os.sep) or not os.path.isfile(pcb):
        raise SimError(400, "no such board in the project")
    ambient = body.get("ambient_c")
    if ambient is not None:
        ambient = _number(ambient, "ambient_c")
    given = body.get("parts")
    if given is None:
        given = {}
    if not isinstance(given, dict):
        raise SimError(400, "parts must be an object: reference -> {power_w, theta_ja}")
    overrides = {}
    for ref, vals in given.items():
        if not isinstance(vals, dict):
            raise SimError(400, "parts.%s must be an object" % ref)
        overrides[ref] = {k: _number(vals[k], "%s.%s" % (ref, k))
                          for k in ("power_w", "theta_ja") if vals.get(k) is not None}
    try:
        parts = thermal.parts_from_board(pcb)
        positions = thermal.board_positions(pcb)
    except (OSError, ValueError, IndexError) as exc:
        raise SimError(400, "cannot read the board: %s" % exc)
    for part in parts:
        part.update(overrides.get(part["ref"], {}))
    # No operating point is derived yet: power comes from the entered values.
    # Were one present, an entered power_w would replace that part's entry.
    rows = thermal.estimate(parts, None, ambient)
    findings = []
    for row in rows:
        pos = positions.get(row["ref"])
        if row["tj_c"] is not None:
            what = "Tj %.1f °C (limit %.0f °C)" % (row["tj_c"], row["tj_max_c"])
        else:
            what = "Tj not estimated: %s" % row["reason"]
        desc = "%s: %s" % (row["ref"], what)
        finding = {"type": "thermal", "severity": row["severity"], "description": desc,
                   "group": "thermal", "position": pos,
                   "items": [{"description": "%s %s" % (row["ref"], row["footprint"]), "pos": pos}]}
        finding.update({k: row[k] for k in (
            "ref", "ta_c", "ta_source", "power_w", "power_source", "theta_ja",
            "theta_ja_source", "tj_c", "tj_max_c", "tj_max_label", "reason", "note")})
        findings.append(finding)
    return {"ok": True, "file": rel, "findings": findings,
            "errors": sum(f["severity"] == "error" for f in findings),
            "warnings": sum(f["severity"] == "warning" for f in findings),
            "operating_point": {"available": False, "message": NO_OP_MESSAGE}}


def post(path, body, root):
    if path == "/api/v1/sim/thermal":
        return thermal_estimate(root, body)
    if path == "/api/v1/sim/run":
        return run(root, body)
    if path == "/api/v1/sim/save":
        path_abs = _rel_path(root, body.get("file"), must_exist=False)
        text = body.get("text")
        if not isinstance(text, str) or len(text) > MAX_DECK:
            raise SimError(400, "text missing or too big")
        os.makedirs(os.path.dirname(path_abs), exist_ok=True)
        tmp = path_abs + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path_abs)
        return {"ok": True, "file": body["file"], "info": deck_info(text)}
    if path == "/api/v1/sim/from-schematic":
        return from_schematic(root, body)
    if path == "/api/v1/sim/schematic-run":
        return run_schematic(root, body)
    if path == "/api/v1/sim/new":
        return new_schematic(root, body)
    if path == "/api/v1/sim/firmware/setup":
        return save_firmware_setup(root, body)
    if path == "/api/v1/sim/firmware/run":
        if not isinstance(body.get("file"), str) or not body["file"].endswith(".kicad_sch"):
            raise SimError(400, "file must be a project-relative .kicad_sch")
        return firmware_run.run_saved(root, body["file"], body.get("time_limit"))
    raise SimError(404, "unknown sim endpoint")

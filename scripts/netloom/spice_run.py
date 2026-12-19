#!/usr/bin/env python3
"""spice_run - run a SPICE netlist through ngspice (batch) and parse results.

Usage:
  spice_run.py NETLIST.cir [--json] [--want-raw] [--timeout 60] [--ngspice PATH]
  spice_run.py NETLIST.cir --analysis {tran,ac,dc,op} [analysis flags]
  spice_run.py NETLIST.cir --set R1=2.2k [--set C3=100n ...]
  spice_run.py NETLIST.cir --sweep R1=1k:10k:5
  spice_run.py NETLIST.cir --list-nets
  spice_run.py --demo

Batch mode: `ngspice -b -o LOG [-r OUT.raw] NETLIST`.
Caveat (ngspice-47): with -r (--want-raw) ngspice cannot run .measure in
batch mode, so measures will be empty in that mode - the raw file is yours.

Measurement parsing: (1) 'name = value' lines (from .meas / print) win;
else (2) rows of the operating-point 'Node Voltage' table ('name value').
Failed .meas lines are not fatal (rc=0) - they come back in "errors".

Interactive-view backend (derived decks; the original .cir is never touched):
* --analysis tran (default: the deck's own .tran, unchanged) | ac | dc | op.
  ac/dc/op write the matching directive into sim/derived/<base>_<analysis>.cir
  (old analysis + .meas lines dropped) and run that. ac = decade sweep
  --fstart..--fstop (defaults 1Hz..1MHz, --ppd points per decade, default 10),
  json gets magnitude+phase per net; dc = .dc sweep of --vsource over
  --vstart/--vstop/--vsteps; op = operating point table in "op".
* --set REF=value (repeatable, SPICE suffixes ok: R1=2.2k) rewrites that
  component's value in the derived deck; unknown/uneditable refs exit 1.
* --sweep REF=start:stop:steps runs N sequential sims with that component
  stepped (N <= 12), one .raw per step in sim/derived/ plus a combined json
  (<base>_<analysis>_sweep.json) with parameter values + per-run measures.
* --list-nets prints the nets/components found in the deck (probe picker).

--json keeps its old keys (returncode, measures, log_path, errors, raw_path)
and adds: analysis, parameters, nets, components, sweep (when sweeping),
ac | dc | op (per-analysis data).

Exit codes: 0 ok | 1 tool error (ngspice rc != 0, bad --set ref)
            | 2 usage | 3 timeout | 4 ngspice missing
"""

import argparse
import contextlib
import io
import json
import math
import os
import netloom_legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common

_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
MEAS_RE = re.compile(r"^\s*([A-Za-z_][\w.#()\[\]]*)\s*=\s*(%s)(?:\s+.*)?$" % _NUM)
OP_RE = re.compile(r"^\s+([A-Za-z_][\w.#()\[\]]*)\s+(%s)\s*$" % _NUM)
ERR_RE = re.compile(r"^\s*Error:|\bfailed!|out of interval", re.I)
COMP_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_]*)\s+(.*)$")
DIRECTIVE_RE = re.compile(r"^\s*\.(tran|ac|dc|op|noise|tf|sens|four|pz|disto)\b", re.I)
MEASLINE_RE = re.compile(r"^\s*\.meas\b", re.I)
END_RE = re.compile(r"^\s*\.end\b", re.I)
VAL_RE = re.compile(r"^\s*(%s)(meg|[tgkmunpf]?)\s*$" % _NUM, re.I)
SUFFIX = {"t": 1e12, "g": 1e9, "meg": 1e6, "k": 1e3, "m": 1e-3,
          "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
TWO_TERMINAL = "RCLVID"   # ponytail: 2-terminal node/value parse; extend for
                          # M/Q/X refs when a deck actually needs it


def suffix_value(tok):
    """'2.2k' -> 2200.0, '100n' -> 1e-7; None when unparseable."""
    m = VAL_RE.match(tok)
    return float(m.group(1)) * SUFFIX.get(m.group(2).lower(), 1.0) if m else None


def _num_arg(tok):
    v = suffix_value(tok)
    if v is None:
        raise argparse.ArgumentTypeError("not a number: %r" % tok)
    return v


def _op_table(text):
    """Rows of the first 'Node Voltage' table (op-point results)."""
    out = {}
    active = False
    for line in text.splitlines():
        if not active:
            stripped = line.strip()
            if stripped.startswith("Node") and "Voltage" in stripped:
                active = True
            continue
        stripped = line.strip()
        if stripped.startswith("-"):
            continue
        match = OP_RE.match(line)
        if match:
            out[match.group(1)] = float(match.group(2))
        elif out:
            break
    return out


def parse(text):
    """Return (measures, errors). 'name = value' lines win over op tables."""
    equals = {}
    errors = []
    for line in text.splitlines():
        if line.lstrip().startswith("*"):
            continue
        if ERR_RE.search(line):
            errors.append(line.strip())
            continue
        match = MEAS_RE.match(line)
        if match:
            try:
                equals[match.group(1)] = float(match.group(2))
            except ValueError:
                pass
    return (equals or _op_table(text)), errors


def parse_deck(text):
    """-> (components [{ref,nodes,value}], nets in first-seen order)."""
    comps, nets = [], []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("*") or s.startswith("."):
            continue
        m = COMP_RE.match(line)
        if not m:
            continue
        ref, rest = m.group(1), m.group(2).split()
        if ref[0].upper() in TWO_TERMINAL and len(rest) >= 2:
            nodes, value = rest[:2], (" ".join(rest[2:]) or None)
        else:
            nodes, value = [], None      # ponytail: ref-only for other shapes
        comps.append({"ref": ref, "nodes": nodes, "value": value})
        for node in nodes:
            if node not in nets:
                nets.append(node)
    return comps, nets


def edit_value(lines, ref, new):
    """Rewrite component `ref`'s value in deck lines; None if not found/editable."""
    out, done = [], False
    for line in lines:
        m = COMP_RE.match(line) if not done else None
        if (m and m.group(1).lower() == ref.lower()
                and m.group(1)[0].upper() in TWO_TERMINAL):
            toks = m.group(2).split(None, 2)       # node1 node2 value...
            if len(toks) >= 3:
                indent = line[:len(line) - len(line.lstrip())]
                out.append("%s%s %s %s %s" % (indent, m.group(1),
                                              toks[0], toks[1], new))
                done = True
                continue
        out.append(line)
    return out if done else None


def derive_deck(lines, analysis, directive):
    """Derived deck lines: drop old analysis (+ .meas for non-tran), add directive."""
    out = []
    for line in lines:
        if analysis != "tran" and (DIRECTIVE_RE.match(line) or MEASLINE_RE.match(line)):
            continue
        out.append(line)
    if directive:
        for i, line in enumerate(out):
            if END_RE.match(line):
                out.insert(i, directive)
                break
        else:
            out.append(directive)
    return out


def read_raw(path):
    """Minimal ngspice/LTspice .raw reader (layout per netloom.parse_rawfile).
    -> (xname, xvals, {name: [complex|float]}) or None."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    low = data.lower()
    i_bin, i_val = low.find(b"binary:"), low.find(b"values:")
    if i_bin < 0 and i_val < 0:
        return None

    def after(i):
        b = data[i + 7:]
        if b.startswith(b"\r\n"):
            return b[2:]
        return b[1:] if b[:1] in (b"\n", b"\r") else b

    if i_bin >= 0 and (i_val < 0 or i_bin < i_val):
        header, body, ascii_mode = data[:i_bin], after(i_bin), False
    else:
        header, body, ascii_mode = data[:i_val], after(i_val), True
    text = header.decode("utf-8", "replace")

    def field(name):
        m = re.search(r"^%s\s*:\s*(.*)$" % re.escape(name), text, re.I | re.M)
        return m.group(1).strip() if m else ""

    try:
        nvars = int(field("No. Variables") or 0)
        npts = int(field("No. Points") or 0)
    except ValueError:
        return None
    if not nvars or not npts:
        return None
    cplx = "complex" in field("Flags").lower()
    names = []
    vtext = re.split(r"Variables:", text, flags=re.I)[-1]
    for vline in vtext.splitlines():
        parts = vline.split()
        if len(parts) >= 3 and parts[0].isdigit():
            names.append(parts[1])
    names += ["v%d" % k for k in range(len(names), nvars)]
    per = 2 if cplx else 1
    need = nvars * per
    vals = []
    if ascii_mode:
        toks, i = body.split(), 0
        while i < len(toks) and len(vals) < npts * need:
            i += 1                      # skip the point index token
            chunk = toks[i:i + need]
            if len(chunk) < need:
                break
            vals.extend(float(t) for t in chunk)
            i += need
        npts = len(vals) // need or 1
        vals = vals[:npts * need]
    else:
        try:
            vals = list(struct.unpack("<%dd" % (npts * need),
                                      body[:npts * need * 8]))
        except struct.error:
            return None
    x = [vals[p * need] for p in range(npts)]
    cols = {}
    for k in range(1, nvars):
        series = []
        for p in range(npts):
            base = p * need + k * per
            series.append(complex(vals[base], vals[base + 1]) if cplx
                          else vals[base])
        cols[names[k]] = series
    return names[0], x, cols


def ac_section(raw_path, fstart, fstop, ppd):
    """magnitude+phase(deg) per net from an ac .raw -> json section | None."""
    rr = read_raw(raw_path)
    if not rr:
        return None
    _xname, freqs, cols = rr
    nets = {}
    for name, series in cols.items():
        mag, phase = [], []
        for v in series:
            c = v if isinstance(v, complex) else complex(v, 0.0)
            mag.append(abs(c))
            phase.append(math.degrees(math.atan2(c.imag, c.real)))
        nets[name] = {"magnitude": mag, "phase": phase}
    return {"fstart": fstart, "fstop": fstop, "points_per_decade": ppd,
            "frequency": freqs, "nets": nets}


def dc_section(raw_path, source, vstart, vstop, vsteps):
    """swept values + per-net values from a dc .raw -> json section | None."""
    rr = read_raw(raw_path)
    if not rr:
        return None
    _xname, xs, cols = rr
    nets = {}
    for name, series in cols.items():
        nets[name] = [(v.real if isinstance(v, complex) else v) for v in series]
    return {"source": source, "start": vstart, "stop": vstop, "steps": vsteps,
            "sweep": xs, "nets": nets}


def run_deck(ngs, deck, log, raw, timeout, want_raw):
    """One ngspice batch run -> log text (exits on tool error)."""
    cmd = [ngs, "-b", "-o", log]
    if want_raw:
        cmd += ["-r", raw]
    cmd.append(deck)
    proc = common.run(cmd, timeout)
    text = ""
    if os.path.isfile(log):
        with open(log, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    text += "\n" + (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        common.error("tool_error", "ngspice exited rc=%d" % proc.returncode,
                     stderr_tail=common.tail(text))
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netlist", nargs="?", help="SPICE deck (.cir)")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--want-raw", action="store_true", help="keep ngspice raw file (-r)")
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--ngspice", dest="ngspice")
    ap.add_argument("--demo", action="store_true",
                    help="assert self-check on demos/live-demo/sim/led_pulse.cir")
    ap.add_argument("--analysis", choices=("tran", "ac", "dc", "op"), default="tran")
    ap.add_argument("--fstart", type=_num_arg, default=1.0,
                    help="ac: sweep start Hz (default 1)")
    ap.add_argument("--fstop", type=_num_arg, default=1e6,
                    help="ac: sweep stop Hz (default 1Meg)")
    ap.add_argument("--ppd", type=int, default=10, help="ac: points per decade")
    ap.add_argument("--vsource", help="dc: source ref to sweep (e.g. V1)")
    ap.add_argument("--vstart", type=_num_arg, default=0.0)
    ap.add_argument("--vstop", type=_num_arg, default=1.0)
    ap.add_argument("--vsteps", type=int, default=11)
    ap.add_argument("--set", dest="sets", action="append", default=[],
                    metavar="REF=VALUE", help="edit a component value (repeatable)")
    ap.add_argument("--sweep", metavar="REF=START:STOP:STEPS",
                    help="run N sims with REF stepped")
    ap.add_argument("--list-nets", action="store_true",
                    help="print nets/components in the deck and exit")
    a = ap.parse_args(argv)
    if a.demo:
        return demo()
    if not a.netlist:
        ap.error("netlist required")
    common.set_json(a.json)

    cir = common.resolve_input(a.netlist)
    with open(cir, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    comps, nets = parse_deck("\n".join(lines))

    if a.list_nets:
        payload = {"nets": nets, "components": comps}
        if a.json:
            print(json.dumps(payload, indent=2))
        else:
            print("nets: %s" % " ".join(nets))
            for c in comps:
                print("%-6s %-10s %s" % (c["ref"], " ".join(c["nodes"]),
                                         c["value"] or ""))
        return common.EXIT_OK

    sets = []
    for item in a.sets:
        ref, eq, val = item.partition("=")
        if not eq or not ref.strip() or not val.strip():
            common.error("usage", "--set expects REF=VALUE, got %r" % item)
        sets.append((ref.strip(), val.strip()))

    sweep = None
    if a.sweep:
        ref, eq, spec = a.sweep.partition("=")
        parts = spec.split(":")
        start = suffix_value(parts[0]) if len(parts) == 3 else None
        stop = suffix_value(parts[1]) if len(parts) == 3 else None
        try:
            steps = int(parts[2]) if len(parts) == 3 else 0
        except ValueError:
            steps = 0
        if not eq or not ref.strip() or start is None or stop is None or steps < 1:
            common.error("usage",
                         "--sweep expects REF=START:STOP:STEPS, got %r" % a.sweep)
        # ponytail: sweep cap 12 runs/request (interactive-spice-view ceiling);
        # raise the cap if users ask for longer families
        if steps > 12:
            common.error("usage", "--sweep steps %d exceeds the cap of 12" % steps)
        sweep = (ref.strip(), start, stop, steps)

    if a.analysis == "dc":
        if not a.vsource:
            common.error("usage", "--analysis dc needs --vsource NAME")
        if a.vsteps < 1:
            common.error("usage", "--vsteps must be >= 1")

    # validate/apply --set + sweep ref before touching the engine (exit 1)
    work = lines
    for ref, val in sets:
        edited = edit_value(work, ref, val)
        if edited is None:
            common.error("tool_error",
                         "cannot set %s=%s: unknown or uneditable component %s "
                         "(value-editable refs: R/C/L/V/I/D, one per line)"
                         % (ref, val, ref))
        work = edited
    if sweep and edit_value(work, sweep[0], "0") is None:
        common.error("tool_error",
                     "cannot sweep %s: unknown or uneditable component %s"
                     % (sweep[0], sweep[0]))

    def directive_for():
        if a.analysis == "tran":
            return None            # the deck's own .tran stays as-is
        if a.analysis == "ac":
            return ".ac dec %d %g %g" % (a.ppd, a.fstart, a.fstop)
        if a.analysis == "dc":
            # ngspice .dc takes an increment, not a step count
            incr = ((a.vstop - a.vstart) / (a.vsteps - 1) if a.vsteps > 1
                    else (abs(a.vstop - a.vstart) or 1.0))
            return ".dc %s %g %g %g" % (a.vsource, a.vstart, a.vstop, incr)
        return ".op"

    ngs = common.ngspice(a.ngspice)
    scratch = common.scratch("spice-run")
    derived = os.path.join(os.path.dirname(cir), "derived")
    base = os.path.splitext(os.path.basename(cir))[0]
    try:
        log = os.path.join(scratch, "ngspice.log")
        raw = os.path.join(scratch, "out.raw")
        payload = {"returncode": 0, "measures": {}, "log_path": log,
                   "errors": [], "analysis": a.analysis,
                   "parameters": dict(sets), "nets": nets, "components": comps}

        if sweep:
            ref, start, stop, steps = sweep
            os.makedirs(derived, exist_ok=True)
            vals = ([start] if steps == 1 else
                    [start + (stop - start) * i / (steps - 1) for i in range(steps)])
            results = []
            for i, val in enumerate(vals):
                tag = "%s_s%02d" % (a.analysis, i + 1)
                deck = os.path.join(derived, "%s_%s.cir" % (base, tag))
                dlines = edit_value(work, ref, "%g" % val)
                dlines = derive_deck(dlines, a.analysis, directive_for())
                with open(deck, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(dlines) + "\n")
                raw_i = os.path.join(derived, "%s_%s.raw" % (base, tag))
                log_i = os.path.join(scratch, "ngspice_%02d.log" % (i + 1))
                text = run_deck(ngs, deck, log_i, raw_i, a.timeout, True)
                measures, errors = parse(text)
                results.append({"step": i + 1, "value": val,
                                "measures": measures, "errors": errors,
                                "deck_path": deck, "log_path": log_i,
                                "raw_path": raw_i if os.path.isfile(raw_i) else None})
            payload["measures"] = results[-1]["measures"]
            payload["errors"] = results[-1]["errors"]
            payload["sweep"] = {"ref": ref, "start": start, "stop": stop,
                                "steps": steps, "results": results}
            combined = os.path.join(derived, "%s_%s_sweep.json" % (base, a.analysis))
            payload["sweep_json_path"] = combined
            with open(combined, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
        else:
            deck = cir
            if sets or a.analysis != "tran":
                os.makedirs(derived, exist_ok=True)
                deck = os.path.join(derived, "%s_%s.cir" % (base, a.analysis))
                dlines = derive_deck(work, a.analysis, directive_for())
                with open(deck, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(dlines) + "\n")
            want_raw = a.want_raw or a.analysis in ("ac", "dc")
            text = run_deck(ngs, deck, log, raw, a.timeout, want_raw)
            measures, errors = parse(text)
            payload["measures"], payload["errors"] = measures, errors
            if a.want_raw and os.path.isfile(raw):
                payload["raw_path"] = raw
            if a.analysis == "ac":
                sec = ac_section(raw, a.fstart, a.fstop, a.ppd) \
                    if os.path.isfile(raw) else None
                if sec:
                    payload["ac"] = sec
            elif a.analysis == "dc":
                sec = dc_section(raw, a.vsource, a.vstart, a.vstop, a.vsteps) \
                    if os.path.isfile(raw) else None
                if sec:
                    payload["dc"] = sec
            elif a.analysis == "op":
                payload["op"] = _op_table(text)

        if a.json:
            print(json.dumps(payload, indent=2))
        elif sweep:
            for r in payload["sweep"]["results"]:
                print("step %d/%d %s = %g" % (r["step"], steps, ref, r["value"]))
                for name in sorted(r["measures"]):
                    print("  %s = %g" % (name, r["measures"][name]))
            print("sweep json: %s" % payload["sweep_json_path"])
        else:
            for name in sorted(payload["measures"]):
                print("%s = %g" % (name, payload["measures"][name]))
            for err in payload["errors"]:
                print("! %s" % err)
            if not payload["measures"]:
                print("no measurements parsed; log: %s" % log)
        return common.EXIT_OK
    finally:
        # --want-raw = "keep ngspice raw file": keep the scratch dir when
        # the raw the payload points at actually exists
        if not (a.want_raw and os.path.isfile(os.path.join(scratch, "out.raw"))):
            common.cleanup(scratch)


def demo():
    """assert self-check on demos/live-demo/sim/led_pulse.cir; exit != 0 on failure."""
    cir = os.path.realpath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..",
        "demos", "live-demo", "sim", "led_pulse.cir"))
    assert os.path.isfile(cir), "demo deck missing: %s" % cir
    os.environ["NETLOOM_ROOTS"] = os.path.dirname(cir) + ":" + \
        os.environ.get("NETLOOM_ROOTS", "")    # demo file is repo-internal

    def run_cli(*args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = main([cir, "--json"] + list(args))
        return rc, json.loads(buf.getvalue())

    # 1) plain tran run = current behavior
    rc, p = run_cli()
    assert rc == 0 and p["analysis"] == "tran" and p["measures"], p
    for key in ("parameters", "nets", "components", "errors"):
        assert key in p, "missing json section %r" % key
    assert "R1" in [c["ref"] for c in p["components"]] and p["nets"], p

    # 2) --set edit run
    rc, p = run_cli("--set", "R1=2.2k", "--want-raw")
    derived_cir = os.path.join(os.path.dirname(cir), "derived", "led_pulse_tran.cir")
    assert rc == 0 and p["parameters"] == {"R1": "2.2k"}, p
    assert os.path.isfile(derived_cir), derived_cir
    assert "2.2k" in open(derived_cir, encoding="utf-8").read(), derived_cir
    assert os.path.isfile(p.get("raw_path", "")), p.get("raw_path")

    # 3) 3-step sweep on R1
    rc, p = run_cli("--sweep", "R1=1k:3k:3")
    assert rc == 0 and p["sweep"]["steps"] == 3, p
    assert [r["value"] for r in p["sweep"]["results"]] == [1000.0, 2000.0, 3000.0], p
    for r in p["sweep"]["results"]:
        assert os.path.isfile(r["raw_path"]) and os.path.isfile(r["deck_path"]), r
    assert os.path.isfile(p["sweep_json_path"]), p["sweep_json_path"]
    combined = json.load(open(p["sweep_json_path"], encoding="utf-8"))
    assert combined["sweep"]["results"][0]["measures"] is not None
    print("demo: PASS")
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

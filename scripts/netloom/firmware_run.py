#!/usr/bin/env python3
"""Firmware-in-the-loop run with LabWired: chip list and setup validation.

validate_setup(raw, project_dir, chips) returns a normalised setup dict or
raises SetupError (a ValueError) with a message naming the offending value.

Raw setup / normalised setup fields (times in seconds, voltages in volts):

  elf          path to the firmware ELF; must exist and its realpath must lie
               inside the project folder. Normalised: that realpath.
  chip         a name from the labwired chip list.
  reference    schematic reference of the microcontroller itself (e.g. "U1").
  coupling_step  co-simulation step, 1e-6 .. 1e-3 inclusive, default 10e-6.
  cpu_hz       CPU clock in Hz, > 0, default 16e6; only bounds the run length
               (max_cycles = run_length * cpu_hz).
  run_length   simulated duration, > 0.
  pins         list (default empty) of entries, each exactly one of
                 {"pad": str, "drives": net, "high": volts > 0}  pin drives net
                 {"reads": net, "adc": channel int >= 0}         pin reads net

build(root, rel, setup, choices) turns a validated setup into a fresh run
folder <project>/sim/firmware-runs/<time>-<id>/ holding three files (LabWired
format, string values JSON-quoted, which is valid YAML):

  circuit.cir      the circuit netlist, built like a schematic run (choices,
                   exclusions, automatic rails) without the microcontroller;
                   per driven pin: `Vpin_<pad> pin_<pad> 0 dc 0` and
                   `S<pad> pin_<pad> <net> ctl_<pad> ron=25 roff=1e12`.
  system.yaml      manifest: name, chip, cpu_hz, cosim_models [{id: circuit,
                   adapter: analog, step_ns, inputs {drv_<pad>:
                   board.gpio.<pad>, ctl_<pad>: board.gpio_output.<pad>},
                   outputs {v_<net>: adc.adc.<ch>_volts}, config {netlist,
                   vdd, sources {drv_<pad>: Vpin_<pad>}, probes {v_<net>:
                   "v(<net lower case>)"}}}]. One vdd per model: driven pins
                   with different high levels are refused.
  test.yaml        test script: schema_version "1.0", inputs {firmware,
                   system}, limits {max_steps, max_cycles}, assertions [].
                   run_length is recorded as a leading `# run_length_s:` comment (it only
                   bounds max_steps/max_cycles).

Circuits with subcircuits, .include/.lib lines or Netloom's built-in op-amp
model cannot be co-simulated and are rejected before any file is written.
"""

import math
import json
import os
import re
import signal
import subprocess
import time
import uuid

import common

COUPLING_DEFAULT = 10e-6
COUPLING_MIN = 1e-6
COUPLING_MAX = 1e-3
CPU_HZ_DEFAULT = 16e6


class SetupError(ValueError):
    """The firmware-run setup is not acceptable."""


def _report_error(code, message):
    return {"ok": False, "error": {"code": code, "message": message}}


def list_chips(explicit=None, timeout=20):
    """Run `labwired chips`; never exits. {"ok": True, "chips": [...]} or
    {"ok": False, "error": {"code", "message"}}."""
    found = common.labwired(explicit)
    if not found["available"]:
        return _report_error("tool_missing", found["hint"])
    try:
        proc = subprocess.run([found["path"], "chips"],
                              stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return _report_error("timeout", "labwired chips timed out after %ss"
                             % timeout)
    except OSError as exc:
        return _report_error("tool_missing",
                             "cannot run labwired: %s" % exc)
    if proc.returncode != 0:
        return _report_error(
            "tool_error", "labwired chips failed (rc=%d): %s"
            % (proc.returncode, common.tail(proc.stderr or proc.stdout, 300)))
    chips = [ln.split()[0] for ln in proc.stdout.splitlines() if ln.strip()]
    return {"ok": True, "chips": chips}


# ---- saved setup, run ----------------------------------------------------------

TIME_LIMIT_DEFAULT = 30.0
TIME_LIMIT_MAX = 300.0
SETUP_FILE = os.path.join("sim", "firmware-run.json")


def save_setup(root, setup, choices=None):
    """Store the raw setup (and model choices) as <project>/sim/firmware-run.json."""
    path = os.path.join(os.path.realpath(root), SETUP_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"setup": setup, "choices": choices or {}}, fh, indent=2)
    return path


def load_setup(root):
    """{"setup", "choices"} as saved, or {} when nothing (readable) was saved."""
    try:
        with open(os.path.join(os.path.realpath(root), SETUP_FILE), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("setup"), dict):
        return {}
    ch = data.get("choices")
    return {"setup": data["setup"], "choices": ch if isinstance(ch, dict) else {}}


def _fail(message):
    return {"ok": False, "message": message}


def _read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _version(path, cwd):
    try:
        proc = subprocess.run([path, "--version"], cwd=cwd, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    text = proc.stdout.strip().splitlines()
    return text[0].strip() if proc.returncode == 0 and text else "unknown"


def _series(entry):
    """One output's samples as {"t": [...], "v": [...]}; accepts that object or
    a list of [t, v] pairs."""
    if isinstance(entry, dict):
        t, v = entry.get("t", []), entry.get("v", [])
        if isinstance(t, list) and isinstance(v, list) and len(t) == len(v):
            return {"t": t, "v": v}
    elif isinstance(entry, list) and all(isinstance(p, (list, tuple)) and len(p) == 2
                                         for p in entry):
        return {"t": [p[0] for p in entry], "v": [p[1] for p in entry]}
    raise ValueError("series is neither {t, v} nor a list of [t, v] pairs")


def parse_result(text, outputs):
    """LabWired's result.json -> (sim_time_reached, {net: series}, notes).
    Documented shape: {"sim_time_s": number, "outputs": {output id: series},
    "notes": [text]}; absent optional fields become empty values. Raises
    ValueError naming the problem."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError("result.json is not valid JSON (%s)" % exc)
    if not isinstance(data, dict):
        raise ValueError("result.json must hold an object")
    reached = data.get("sim_time_s", 0.0)
    if _number(reached) is None:
        raise ValueError("result.json: sim_time_s must be a number, got %r" % (reached,))
    raw = data.get("outputs", {})
    notes = data.get("notes", [])
    if not isinstance(raw, dict):
        raise ValueError("result.json: outputs must be an object")
    if not isinstance(notes, list):
        raise ValueError("result.json: notes must be a list")
    series = {}
    for oid, net in outputs.items():
        try:
            series.setdefault(net, _series(raw.get(oid, {"t": [], "v": []})))
        except ValueError as exc:
            raise ValueError("result.json: output %s: %s" % (oid, exc))
    return float(reached), series, [str(n) for n in notes]


def _kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    proc.communicate()


def execute(built, setup, explicit=None, time_limit=None):
    """Run `labwired test` on a built run folder. -> the result object, or
    {"ok": False, "message"}. Never raises for tool or result problems."""
    found = common.labwired(explicit)
    if not found["available"]:
        return _fail(found["hint"])
    limit = TIME_LIMIT_DEFAULT if time_limit is None else _number(time_limit)
    if limit is None or limit <= 0:
        return _fail("time limit must be a positive number of seconds, got %r" % (time_limit,))
    limit = min(limit, TIME_LIMIT_MAX)
    run_dir = built["dir"]
    try:
        proc = subprocess.Popen([found["path"], "test", "--script", built["test"]],
                                cwd=run_dir, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, start_new_session=True)
    except OSError as exc:
        return _fail("cannot run labwired: %s" % exc)
    try:
        out, err = proc.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        return _fail("labwired timed out after %g s and was stopped" % limit)
    uart = _read_text(os.path.join(run_dir, "uart.log"))
    if proc.returncode != 0:
        detail = common.tail(err or uart or out, 600)
        return _fail("labwired failed (exit %d): %s" % (proc.returncode, detail or "no output"))
    path = os.path.join(run_dir, "result.json")
    if not os.path.isfile(path):
        return _fail("labwired finished but wrote no result.json")
    try:
        reached, series, notes = parse_result(_read_text(path), built["outputs"])
    except ValueError as exc:
        return _fail(str(exc))
    return {"ok": True, "serial_text": uart, "net_series": series,
            "fidelity_notes": notes, "sim_time_reached": reached,
            "coupling_step": setup["coupling_step"],
            "labwired_version": _version(found["path"], run_dir)}


def run(root, rel, setup, choices=None, time_limit=None, explicit=None):
    """Rebuild the run folder from the current schematic and run it. `setup`
    comes from validate_setup. Starts no process when labwired is missing."""
    found = common.labwired(explicit)
    if not found["available"]:
        return _fail(found["hint"])
    from view_sim import SimError
    try:
        built = build(root, rel, setup, choices)
    except (SetupError, SimError) as exc:
        return _fail(str(exc))
    if not built.get("ok"):
        return built
    return execute(built, setup, explicit, time_limit)


def run_saved(root, rel, time_limit=None, explicit=None):
    """Validate and run the saved setup."""
    saved = load_setup(root)
    if not saved:
        return _fail("no firmware-run setup saved")
    chips = list_chips(explicit)
    if not chips["ok"]:
        return _fail(chips["error"]["message"])
    try:
        setup = validate_setup(saved["setup"], root, chips["chips"])
    except SetupError as exc:
        return _fail(str(exc))
    return run(root, rel, setup, saved["choices"], time_limit, explicit)


def _number(value):
    ok = (isinstance(value, (int, float)) and not isinstance(value, bool)
          and math.isfinite(value))
    return float(value) if ok else None


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _pin(entry, where):
    if not isinstance(entry, dict):
        raise SetupError("%s must be an object, got %r" % (where, entry))
    keys = set(entry)
    if keys == {"pad", "drives", "high"}:
        pad, net = _text(entry["pad"]), _text(entry["drives"])
        high = _number(entry["high"])
        if not pad or not net:
            raise SetupError("%s: pad and net must be non-empty text" % where)
        if high is None or high <= 0:
            raise SetupError("%s: high level must be a positive number of "
                             "volts, got %r" % (where, entry["high"]))
        return {"pad": pad, "drives": net, "high": high}
    if keys == {"reads", "adc"}:
        net, adc = _text(entry["reads"]), entry["adc"]
        if not net:
            raise SetupError("%s: net must be non-empty text" % where)
        if not isinstance(adc, int) or isinstance(adc, bool) or adc < 0:
            raise SetupError("%s: ADC channel must be an integer >= 0, got %r"
                             % (where, adc))
        return {"reads": net, "adc": adc}
    raise SetupError("%s must have exactly the fields pad/drives/high or "
                     "reads/adc, got %s" % (where, sorted(keys)))


def validate_setup(raw, project_dir, chips):
    if not isinstance(raw, dict):
        raise SetupError("setup must be an object")
    root = os.path.realpath(project_dir)

    elf = raw.get("elf")
    if not _text(elf):
        raise SetupError("elf path is required")
    real = os.path.realpath(elf if os.path.isabs(elf)
                            else os.path.join(root, elf))
    if os.path.commonpath([root, real]) != root:
        raise SetupError("elf %s is outside the project folder" % elf)
    if not os.path.isfile(real):
        raise SetupError("elf file not found: %s" % elf)

    chip = raw.get("chip")
    if chip not in chips:
        raise SetupError("chip %r is not supported by labwired (known: %s)"
                         % (chip, ", ".join(chips) or "none"))

    reference = _text(raw.get("reference"))
    if not reference:
        raise SetupError("reference of the microcontroller is required")

    step = raw.get("coupling_step", COUPLING_DEFAULT)
    num = _number(step)
    if num is None or not COUPLING_MIN <= num <= COUPLING_MAX:
        raise SetupError("coupling step must be between 1 us and 1 ms "
                         "(seconds), got %r" % (step,))

    length = raw.get("run_length")
    run_length = _number(length)
    if run_length is None or run_length <= 0:
        raise SetupError("run_length must be a positive number of seconds, "
                         "got %r" % (length,))

    hz = raw.get("cpu_hz", CPU_HZ_DEFAULT)
    cpu_hz = _number(hz)
    if cpu_hz is None or cpu_hz <= 0:
        raise SetupError("cpu_hz must be a positive number of hertz, got %r" % (hz,))

    pins = raw.get("pins", [])
    if not isinstance(pins, list):
        raise SetupError("pins must be a list")
    return {"elf": real, "chip": chip, "reference": reference,
            "coupling_step": num, "cpu_hz": cpu_hz, "run_length": run_length,
            "pins": [_pin(p, "pins[%d]" % i) for i, p in enumerate(pins)]}


# ---- build -------------------------------------------------------------------

_PAD_RE = re.compile(r"\w+")


def _net_name(doc, wanted):
    """The schematic's own spelling of a net named `wanted`."""
    from view_sim import GROUND_NETS
    names = [n["name"] for n in doc["nets"]]
    for match in (lambda a: a == wanted, lambda a: a.lower() == wanted.lower(),
                  lambda a: a.lstrip("/").lower() == wanted.lstrip("/").lower()):
        found = [n for n in names if match(n)]
        if found:
            if found[0] in GROUND_NETS:
                raise SetupError("net %s is ground and cannot be driven or read" % wanted)
            return found[0]
    raise SetupError("net %s is not in the schematic" % wanted)


def _users_of_include(netlist, models):
    """References of the parts whose model is not defined in the netlist
    itself, so it must come from an included file."""
    defined = {l.split()[1].lower() for l in netlist.splitlines()
               if l.lower().startswith(".model") and len(l.split()) > 1}
    refs = set()
    for line in netlist.splitlines():
        toks = line.split()
        if not toks or line.lstrip().startswith((".", "*", "+")):
            continue
        ref = toks[0]
        if ref[0].lower() in "dqjm" and len(toks) >= 4:
            model = toks[-1] if "=" not in toks[-1] else next(
                (t for t in reversed(toks) if "=" not in t), "")
            if model.lower() not in defined and not re.fullmatch(r"[-+.\d][\w.+-]*", model):
                refs.add(ref)
    for ref, m in models.items():
        model = (m.get("model") or "").lower()
        if m.get("how") in ("builtin", "standin") and model and model not in defined and any(
                model in l.lower().split() for l in netlist.splitlines()
                if l.strip() and not l.lstrip().startswith((".", "*"))):
            refs.add(ref)
    return sorted(refs)


def _check_cosimulatable(netlist, models):
    """Reject what the co-simulation cannot take, naming the part or line."""
    from view_sim import SimError
    opamps = sorted(r for r, m in models.items() if m.get("kind") == "opamp")
    if opamps:
        raise SimError(400, "cannot co-simulate: the built-in op-amp model of %s is a subcircuit"
                       % ", ".join(opamps))
    for raw in netlist.splitlines():
        toks = raw.split()
        if not toks:
            continue
        head = toks[0].lower()
        if raw[:1] in ("x", "X"):
            what = "subcircuit instance %s" % toks[0]
        elif head in (".subckt", ".include", ".inc", ".lib"):
            what = "line %r" % raw.strip()
            users = _users_of_include(netlist, models)
            if users:
                what += " (model of %s)" % ", ".join(users)
        else:
            continue
        raise SimError(400, "cannot co-simulate: %s (LabWired takes no subcircuits, "
                            ".include or .lib)" % what)


def _q(value):
    return json.dumps(value)


def _num(value):
    """A float as a YAML number (2e-05 alone would read as text)."""
    text = repr(float(value))
    if "e" in text and "." not in text:
        mantissa, exp = text.split("e")
        text = "%s.0e%s" % (mantissa, exp)
    return text


def build(root, rel, setup, choices=None):
    """Write circuit, manifest and test script of a firmware run into a new
    folder in the project. `setup` comes from validate_setup. Runs nothing.
    -> {"ok": True, "dir", "netlist", "manifest", "test", "file"}, or the
    needs-choice response of the schematic run while parts need a model."""
    import view_sim
    from view_sim import SimError
    driven, reads = [], []
    for pin in setup["pins"]:
        (driven if "drives" in pin else reads).append(pin)
    for pin in driven:
        if not _PAD_RE.fullmatch(pin["pad"]):
            raise SetupError("pad %r may only hold letters, digits and _" % pin["pad"])
    if len({p["pad"] for p in driven}) != len(driven):
        raise SetupError("a pad drives more than one net")

    vdds = sorted({p["high"] for p in driven})
    if len(vdds) > 1:
        raise SetupError(
            "pins drive with different high levels (%s): LabWired takes one high level "
            "per circuit model, so give all driven pins the same level"
            % ", ".join("%s=%gV" % (p["pad"], p["high"]) for p in driven))
    # supplies must not be placed on driven nets: resolve their names first
    from netloomcore.schematic import document
    path = view_sim._api().resolve_rel(root, rel, ".kicad_sch")
    doc = document.load_document(path)[0]
    names = {p["pad"]: _net_name(doc, p["drives"]) for p in driven}
    names.update({p["reads"]: _net_name(doc, p["reads"]) for p in reads})
    built = view_sim.build_circuit(root, rel, choices or {}, hide=[setup["reference"]],
                                   keep_nets=[names[p["pad"]] for p in driven])
    if "needs_choice" in built:
        refs = [p["ref"] for p in built["needs_choice"]["parts"]]
        raise SimError(400, "parts need a model choice before the firmware run: %s"
                       % ", ".join(refs))
    netlist = built["netlist"]
    _check_cosimulatable(netlist, built["models"])
    for pin in driven:
        pad, net = pin["pad"], names[pin["pad"]]
        netlist = view_sim.before_end(netlist, "Vpin_%s pin_%s 0 dc 0" % (pad, pad))
        netlist = view_sim.before_end(
            netlist, "S%s pin_%s %s ctl_%s ron=25 roff=1e12" % (pad, pad, net, pad))

    base = os.path.join(os.path.realpath(root), "sim", "firmware-runs")
    os.makedirs(base, exist_ok=True)
    while True:
        run_dir = os.path.join(base, "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:8]))
        try:
            os.mkdir(run_dir)
            break
        except FileExistsError:
            continue
    files = {"netlist": os.path.join(run_dir, "circuit.cir"),
             "manifest": os.path.join(run_dir, "system.yaml"),
             "test": os.path.join(run_dir, "test.yaml")}
    step_ns = int(round(setup["coupling_step"] * 1e9))
    cpu_hz = setup["cpu_hz"]
    cycles = int(math.ceil(setup["run_length"] * cpu_hz))
    manifest = ["name: netloom-firmware-run",
                "chip: %s" % _q(setup["chip"]),
                "cpu_hz: %d" % int(round(cpu_hz)),
                "cosim_models:",
                "  - id: circuit",
                "    adapter: analog",
                "    step_ns: %d" % step_ns,
                "    inputs:" if driven else "    inputs: {}"]
    for pin in driven:
        pad = pin["pad"]
        manifest += ["      %s: %s" % (_q("drv_" + pad), _q("board.gpio.%s" % pad)),
                     "      %s: %s" % (_q("ctl_" + pad), _q("board.gpio_output.%s" % pad))]
    outputs = {}
    for pin in reads:
        base = "v_" + (re.sub(r"\W", "_", names[pin["reads"]].strip("/").lower()) or "net")
        oid = base if base not in outputs else "%s_%d" % (base, pin["adc"])
        outputs[oid] = pin
    manifest.append("    outputs:" if outputs else "    outputs: {}")
    for oid, pin in outputs.items():
        manifest.append("      %s: %s" % (_q(oid), _q("adc.adc.%d_volts" % pin["adc"])))
    manifest += ["    config:",
                 "      netlist: \"./circuit.cir\""]
    if driven:
        manifest.append("      vdd: %s" % _num(vdds[0]))
    manifest.append("      sources:" if driven else "      sources: {}")
    for pin in driven:
        manifest.append("        %s: %s" % (_q("drv_" + pin["pad"]), _q("Vpin_" + pin["pad"])))
    manifest.append("      probes:" if outputs else "      probes: {}")
    for oid, pin in outputs.items():
        manifest.append("        %s: %s" % (_q(oid), _q("v(%s)" % names[pin["reads"]].lower())))
    test = ["# run_length_s: %s" % _num(setup["run_length"]),
            'schema_version: "1.0"',
            "inputs:",
            "  firmware: %s" % _q(setup["elf"]),
            "  system: %s" % _q(files["manifest"]),
            "limits:",
            "  max_steps: %d" % cycles,
            "  max_cycles: %d" % cycles,
            "assertions: []"]
    for key, text in (("netlist", netlist), ("manifest", "\n".join(manifest) + "\n"),
                      ("test", "\n".join(test) + "\n")):
        with open(files[key], "w", encoding="utf-8") as fh:
            fh.write(text)
    return dict(files, ok=True, dir=run_dir, file=rel,
                outputs={oid: names[pin["reads"]] for oid, pin in outputs.items()})

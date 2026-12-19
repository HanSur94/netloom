"""Which parts of a circuit can ngspice simulate, and how the others are handled.

Before a schematic run every part is one of:

    native      KiCad's netlist line already names a model the deck defines
                (R, C, L, sources, a part with its own Sim.* model)
    builtin     the part is in spice_models/models.json: its built-in model is
                wired in automatically
    unmodelled  neither - the user picks per part: an ideal stand-in of its
                kind, exclude it from the simulation, or (a diode with a cached
                datasheet) generate a model from the datasheet

plan() sorts the parts, rewrite() returns the deck with the built-in models
and the chosen stand-ins wired in. Terminals are found by pin name (a diode's
A / K, a transistor's C B E or D G S, an op-amp's + / -), with the usual pin
numbers as a fallback where KiCad's symbols leave the names empty.
"""

import json
import os
import re

import spice_library

CHOICES = ("standin", "exclude", "generate")
KIND_LABELS = {"diode": "diode", "npn": "NPN transistor", "pnp": "PNP transistor",
               "nmos": "N-channel MOSFET", "pmos": "P-channel MOSFET", "opamp": "op-amp",
               "regulator": "linear regulator", "optocoupler": "optocoupler"}
IDEAL = {                       # kind -> (model name, its text)
    "diode": ("NL_IDEAL_D", ".model NL_IDEAL_D D(Is=1e-14 N=1)"),
    "npn": ("NL_IDEAL_NPN", ".model NL_IDEAL_NPN NPN(Bf=100)"),
    "pnp": ("NL_IDEAL_PNP", ".model NL_IDEAL_PNP PNP(Bf=100)"),
    "nmos": ("NL_IDEAL_NMOS", ".model NL_IDEAL_NMOS NMOS(Level=1 Vto=1 Kp=1)"),
    "pmos": ("NL_IDEAL_PMOS", ".model NL_IDEAL_PMOS PMOS(Level=1 Vto=-1 Kp=1)"),
}
IDEAL_FILES = {"opamp": ("opamp.lib", "OPAMP_IDEAL"), "optocoupler": ("pc817.lib", "PC817")}
ELEMENT = {"diode": "D", "npn": "Q", "pnp": "Q", "nmos": "M", "pmos": "M"}
NATIVE_LETTERS = set("rclvibefghkstw")
PIN_NAMES = {                   # terminal -> pin names that mean it (upper case)
    "A": ("A", "ANODE"), "K": ("K", "C", "CATHODE"),
    "C": ("C", "COLLECTOR"), "B": ("B", "BASE"), "E": ("E", "EMITTER"),
    "D": ("D", "DRAIN"), "G": ("G", "GATE"), "S": ("S", "SOURCE"),
    "VIN": ("VI", "VIN", "IN", "INPUT"), "VOUT": ("VO", "VOUT", "OUT", "OUTPUT"),
    "GND": ("GND", "ADJ", "VSS", "COM"),
    "VCC": ("V+", "VCC", "VDD", "VCC+"), "VEE": ("V-", "VEE", "VSS", "VCC-", "GND"),
}
PIN_NUMBERS = {"diode": {"K": "1", "A": "2"},
               "optocoupler": {"A": "1", "K": "2", "E": "3", "C": "4"}}
ASSUMED_RAIL = 15.0             # V, an op-amp whose supply pins are not on the sheet


def _token(name, ground):
    """The node name KiCad's SPICE export writes for a net."""
    return "0" if name.upper() in ground else re.sub(r"[() ]", "_", name)


def kind_of(sym, fields=None):
    """The simulation kind of a symbol, or None when it has no stand-in."""
    lib_id, value = str(sym.get("lib_id") or ""), str(sym.get("value") or "")
    lib, _, name = lib_id.partition(":")
    sim = str((fields or {}).get("Sim.Device") or "").upper()
    names = {str(p.get("name") or "").upper() for p in sym.get("pins") or []}
    text = (name + " " + value).upper()
    if sim in ("NPN", "PNP", "NMOS", "PMOS"):
        return sim.lower()
    if sim == "D" or lib == "Diode" or name.startswith(("D_", "LED")) or name in ("D", "LED"):
        return "diode"
    if lib == "Transistor_BJT" or {"C", "B", "E"} <= names:
        return "pnp" if "PNP" in text else "npn"
    if lib == "Transistor_FET" or {"D", "G", "S"} <= names:
        return "pmos" if re.search(r"PMOS|P[-_ ]?CH|P[-_ ]?MOS", text) else "nmos"
    if lib == "Amplifier_Operational" or ({"+", "-"} <= names and len(names) <= 5):
        return "opamp"
    if lib == "Regulator_Linear":
        return "regulator"
    if lib == "Isolator" and len(sym.get("pins") or []) == 4:
        return "optocoupler"
    return None


def _defined(netlist, folder):
    """Model and subcircuit names the deck defines, itself or through its includes."""
    names, texts = set(), [netlist]
    for m in re.finditer(r'^\s*\.(?:include|lib)\s+"?([^"\s]+)"?', netlist, re.I | re.M):
        path = m.group(1) if os.path.isabs(m.group(1)) else os.path.join(folder, m.group(1))
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                texts.append(fh.read())
        except OSError:
            return None                       # cannot look inside: assume it defines what is used
    for text in texts:
        names |= {m.group(1).lower() for m in
                  re.finditer(r"^\s*\.(?:model|subckt)\s+(\S+)", text, re.I | re.M)}
    return names


def plan(doc, netlist, folder="."):
    """One entry per simulated part: {ref, value, lib_id, kind, status, entry?}."""
    defined = _defined(netlist, folder)
    lines = {}
    for raw in netlist.splitlines():
        if raw[:1].isalpha():
            lines.setdefault(raw.split()[0].lower(), raw.split())
    parts, seen = [], set()
    for sym in doc["symbols"]:
        ref = sym.get("ref") or ""
        if not ref or ref.startswith("#") or str(sym.get("lib_id", "")).startswith("power:") \
                or sym.get("exclude_from_sim") or ref in seen:
            continue
        seen.add(ref)
        toks = lines.get(ref.lower())
        if toks is None:
            continue                          # KiCad left it out of the netlist
        fields = {f["name"]: f["text"] for f in sym.get("fields") or []}
        part = {"ref": ref, "value": sym.get("value") or "", "lib_id": sym.get("lib_id") or "",
                "kind": kind_of(sym, fields), "lcsc": fields.get("LCSC") or ""}
        letter = ref[0].lower()
        model = toks[-1].lower() if len(toks) > 2 else ""
        native = len(toks) > 2 and (letter in NATIVE_LETTERS or defined is None
                                    or (letter in "dqmjx" and model in defined))
        # KiCad's own placeholder (.model __D1 D, no parameters) is a generic
        # part: a built-in model of the real one wins over it
        placeholder = model == "__" + ref.lower()
        entry = spice_library.find_entry(part["value"], part["lib_id"]) \
            if (placeholder or not native) else None
        if entry:
            native = False
        if native:
            part["status"] = "native"
        elif entry:
            part.update(status="builtin", entry=entry, kind=entry.get("kind") or part["kind"])
        else:
            part["status"] = "unmodelled"
        parts.append(part)
    return parts


def datasheet_of(part, project_dir):
    """The cached datasheet entry of a part (its value is the MPN), or None."""
    if not project_dir or not part.get("value"):
        return None
    import datasheet
    return datasheet.cached(project_dir, mpn=part["value"], lcsc=part.get("lcsc") or None)


def options(part, project_dir=None):
    """The choices a part without a model has, each available or not (and why).

    `project_dir` is where cached datasheets are looked up; without it no
    datasheet counts as cached."""
    kind = part.get("kind")
    if kind != "diode":
        gen = {"available": False, "reason": "only diodes can be generated from a datasheet"}
    elif datasheet_of(part, project_dir):
        gen = {"available": True}
    else:
        gen = {"available": False, "reason": "fetch the datasheet first"}
    ok = kind in IDEAL or kind in IDEAL_FILES or (kind == "regulator"
                                                  and regulator_volts(part["value"]) is not None)
    why = ("" if ok else "its output voltage is not in its value" if kind == "regulator"
           else "no ideal stand-in for this kind of part")
    return [{"id": "standin", "label": "ideal stand-in", "available": ok,
             **({} if ok else {"reason": why})},
            {"id": "exclude", "label": "exclude from simulation", "available": True},
            {"id": "generate", "label": "generate from datasheet", **gen}]


def regulator_volts(value):
    """Output voltage read from a regulator's value (AMS1117-3.3, LM7805, 78L05), or None."""
    m = re.search(r"-(\d+(?:\.\d+)?)\s*V?$", value or "", re.I)
    if m:
        return float(m.group(1))
    m = re.search(r"(?:78|79)[A-Z]?(\d\d)$", (value or "").upper())
    return float(m.group(1)) if m else None


class _Wiring:
    def __init__(self, doc, ground):
        self.ground = ground
        self.net = {}                          # (ref, pin number) -> node token
        for n in doc["nets"]:
            for ref, pin in n["pins"]:
                self.net[(ref, str(pin))] = _token(n["name"], ground)
        self.units = {}                        # ref -> [symbol, ...]
        for sym in doc["symbols"]:
            self.units.setdefault(sym.get("ref"), []).append(sym)
        self.extra = []                        # lines for nodes we had to invent

    def node(self, ref, pin):
        hit = self.net.get((ref, str(pin)))
        if hit is None:
            hit = "nc_%s_%s" % (ref.lower(), pin)
            self.extra.append("Rnc_%s_%s %s 0 1G" % (ref.lower(), pin, hit))
        return hit

    def pin(self, ref, terminal, kind=None, units=None):
        """Pin number of a terminal: by name, else the kind's usual number."""
        want = PIN_NAMES.get(terminal, (terminal,))
        for sym in units or self.units.get(ref, []):
            for p in sym.get("pins") or []:
                if str(p.get("name") or "").upper() in want:
                    return str(p["number"])
        return PIN_NUMBERS.get(kind, {}).get(terminal)

    def nodes(self, ref, kind, terminals):
        out = []
        for t in terminals:
            number = self.pin(ref, t, kind)
            if number is None:
                raise ValueError("%s has no pin for %s" % (ref, t))
            out.append(self.node(ref, number))
        return out


def _file_text(name):
    with open(os.path.join(spice_library.MODEL_DIR, name), encoding="utf-8") as fh:
        return fh.read().strip()


def _instance(w, part, kind, model):
    """Deck lines of one part wired to `model` -> (lines, element names -> ref)."""
    ref = part["ref"]
    if kind in ELEMENT:
        letter = ELEMENT[kind]
        name = ref if ref[0].upper() == letter else letter + ref
        terms = {"D": ("A", "K"), "Q": ("C", "B", "E"), "M": ("D", "G", "S", "S")}[letter]
        return ["%s %s %s" % (name, " ".join(w.nodes(ref, kind, terms)), model)], {name.lower(): ref}
    if kind == "optocoupler":
        return ["X%s %s %s" % (ref, " ".join(w.nodes(ref, kind, ("A", "K", "C", "E"))), model)], {}
    if kind == "regulator":
        return ["X%s %s %s" % (ref, " ".join(w.nodes(ref, kind, ("VIN", "VOUT", "GND"))), model)], {}
    if kind == "opamp":
        lines = []
        rails = []
        for terminal, volts in (("VCC", ASSUMED_RAIL), ("VEE", -ASSUMED_RAIL)):
            number = w.pin(ref, terminal)
            if number is not None:
                rails.append(w.node(ref, number))
            else:                               # the supply unit is not on the sheet
                node = "nl_%s_%s" % (ref.lower(), terminal.lower())
                lines.append("Vnl_%s_%s %s 0 DC %g" % (ref.lower(), terminal.lower(), node, volts))
                rails.append(node)
        sections = 0
        for sym in w.units.get(ref, []):
            pins = {str(p.get("name") or "").upper(): p for p in sym.get("pins") or []}
            if "+" not in pins or "-" not in pins:
                continue
            out = next((p for p in sym["pins"] if p.get("type") == "output"), None) or \
                next((p for p in sym["pins"] if str(p.get("name") or "").upper() in ("", "~", "OUT")), None)
            if out is None:
                raise ValueError("%s unit %s has no output pin" % (ref, sym.get("unit")))
            sections += 1
            suffix = "" if sections == 1 and len(w.units[ref]) == 1 else "_%s" % sym.get("unit", sections)
            lines.append("X%s%s %s %s %s %s %s %s" % (
                ref, suffix, w.node(ref, pins["+"]["number"]), w.node(ref, pins["-"]["number"]),
                rails[0], rails[1], w.node(ref, out["number"]), model))
        if not sections:
            raise ValueError("%s has no amplifier unit on the sheet" % ref)
        return lines, {}
    raise ValueError("%s: no wiring for kind %s" % (ref, kind))


def rewrite(netlist, doc, parts, standins, ground):
    """The deck with built-in models and stand-ins wired in.

    -> (deck, {ref: {how, model, kind, note?}}, {element name: ref} for current probes)
    """
    w = _Wiring(doc, ground)
    handled, lines, models, report, aliases = set(), [], {}, {}, {}
    for part in parts:
        ref, kind = part["ref"], part.get("kind")
        if part["status"] == "builtin":
            entry = part["entry"]
            how, model = "builtin", entry["name"]
            models[entry["file"]] = _file_text(entry["file"])
        elif part["status"] == "unmodelled" and ref in standins:
            how = "standin"
            if kind in IDEAL:
                model, text = IDEAL[kind]
                models["ideal:" + kind] = text
            elif kind in IDEAL_FILES:
                file, model = IDEAL_FILES[kind]
                models[file] = _file_text(file)
            elif kind == "regulator":
                volts = regulator_volts(part["value"])
                model = "NL_REG_%s" % re.sub(r"\W", "_", ref)
                models["reg:" + ref] = (
                    ".subckt %s vin vout gnd\n"
                    "Bm m gnd V = 0.5*((%g + v(vin,gnd)) - sqrt((%g - v(vin,gnd))*(%g - v(vin,gnd)) + 1e-4))\n"
                    "Bo int gnd V = 0.5*(v(m,gnd) + sqrt(v(m,gnd)*v(m,gnd) + 1e-4))\n"
                    "Ro int vout 50m\nRq vin gnd 1Meg\n.ends %s" % (model, volts, volts, volts, model))
            else:
                raise ValueError("%s: no ideal stand-in for this part" % ref)
        else:
            continue
        made, names = _instance(w, part, kind, model)
        lines += made
        aliases.update(names)
        handled.add(ref.lower())
        report[ref] = {"how": how, "model": model, "kind": kind}
        if kind == "opamp" and any(l.startswith("Vnl_") for l in made):
            report[ref]["note"] = "no supply pins on the sheet: +/-%g V assumed" % ASSUMED_RAIL
    if not handled:
        return netlist, report, aliases
    out = []
    for raw in netlist.splitlines():
        toks = raw.split()
        if toks and raw[:1].isalpha() and toks[0].lower() in handled:
            continue
        m = re.match(r"\s*\.model\s+__(\S+)", raw, re.I)
        if m and m.group(1).lower() in handled:
            continue
        if raw.strip().lower() == ".end":
            continue
        out.append(raw)
    out += ["* built-in models and stand-ins (Netloom)"] + list(models.values()) + lines + w.extra
    return "\n".join(out + [".end"]) + "\n", report, aliases

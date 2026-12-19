#!/usr/bin/env python3
"""sch_review - deterministic design review of one KiCad schematic.

Read-only: the schematic is loaded through netloomcore and nothing is written
next to it. Findings come from heuristics on data in the document (pin types,
reference prefixes, lib_id/value, net names); no datasheet is consulted.

Usage:
  sch_review.py SCHEMATIC.kicad_sch|PROJECT.kicad_pro|PROJECT_DIR [--json]

A project directory or .kicad_pro selects the project's root schematic
(<project name>.kicad_sch); sub-sheets are not followed.

Exit codes: 0 no findings | 5 findings | 1 tool error | 2 usage

Python: review_schematic(path) -> list of findings,
        review_document(document) -> list of findings.

--json prints:
  {"file": "x.kicad_sch", "findings": [FINDING, ...],
   "counts": {"error": N, "warning": N}}

FINDING fields:
  check              "decoupling" | "pullup" | "floating_input" | "led_resistor"
                     | "regulator_caps" | "single_pin_net"
  ref                reference designator (component findings) or net name
                     (net findings: pullup, single_pin_net)
  severity           "error" (decoupling, floating_input) | "warning" (others)
  text               what is wrong
  fix_prompt         instruction for an agent to fix it; names the ref
  datasheet_checked  always false (no datasheet is read)
  file               schematic file name
  items              non-empty list of uuids of the affected symbols
  net                net name the finding concerns, or null
"""

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
import common  # noqa: E402

GROUND_RE = re.compile(r"^(?:[ADPCS]?GND[A-Z0-9_]*|VSS[A-Z0-9_]*|0V|0)$", re.I)
SUPPLY_RE = re.compile(r"^(?:[+-]?\d+V\d*|[+-]\d+(?:\.\d+)?V?|V\+|VCC\w*|VDD\w*|VBUS|VIN|VBAT)$",
                       re.I)
I2C_RE = re.compile(r"(?:^|[^A-Z])(?:SDA|SCL)(?:[^A-Z]|$)", re.I)
REGULATOR_RE = re.compile(r"LDO|AMS1117|LM1117|LM78|LM317|MCP1700|AP2112|REGULATOR", re.I)
OPEN_DRAIN = ("open_collector", "open_emitter")


def prefix(ref):
    m = re.match(r"[A-Za-z]+", ref)
    return m.group(0).upper() if m else ""


def base_name(net_name):
    return (net_name or "").rsplit("/", 1)[-1]


class Review:
    def __init__(self, doc):
        self.doc = doc
        self.file = doc.get("file", "")
        self.nets = {n["id"]: n for n in doc.get("nets", [])}
        self.real = [s for s in doc.get("symbols", [])
                     if not s["ref"].startswith("#") and not s.get("power")]
        self.by_ref = {s["ref"]: s for s in self.real}
        self.nc_points = [tuple(n["at"]) for n in doc.get("no_connects", [])]
        # power symbols (not PWR_FLAG) tie a net to a rail
        self.tied = set()
        for s in doc.get("symbols", []):
            if (s["ref"].startswith("#") or s.get("power")) and \
                    "PWR_FLAG" not in (s.get("lib_id", "") + s.get("value", "")):
                self.tied.update(p["net"] for p in s["pins"] if p["net"] is not None)
        self.findings = []

    # --- helpers ---
    def net_name(self, nid):
        return self.nets[nid]["name"] if nid is not None else None

    def is_ground(self, nid):
        return nid is not None and bool(GROUND_RE.match(base_name(self.net_name(nid))))

    def is_supply(self, nid):
        if nid is None or self.is_ground(nid):
            return False
        return bool(SUPPLY_RE.match(base_name(self.net_name(nid)))) or nid in self.tied

    def has_nc(self, pin):
        x, y = pin["at"]
        return any(abs(x - a) < 0.01 and abs(y - b) < 0.01 for a, b in self.nc_points)

    def real_pins(self, nid):
        """Pins of real (non-power) symbols on a net: (symbol, pin)."""
        out = []
        for ref, number in self.nets[nid]["pins"]:
            s = self.by_ref.get(ref)
            if s:
                out += [(s, p) for p in s["pins"] if p["number"] == number]
        return out

    def parts_on(self, nid, pref):
        return [s for s, _ in self.real_pins(nid) if prefix(s["ref"]) == pref]

    def cap_to_ground(self, nid):
        for c in self.parts_on(nid, "C"):
            if any(self.is_ground(p["net"]) for p in c["pins"]):
                return True
        return False

    def is_regulator(self, s):
        types = {p["type"] for p in s["pins"]}
        return prefix(s["ref"]) == "U" and (
            {"power_in", "power_out"} <= types
            or bool(REGULATOR_RE.search(s.get("lib_id", "") + " " + s.get("value", ""))))

    def add(self, check, ref, severity, text, fix, items, net=None):
        self.findings.append({
            "check": check, "ref": ref, "severity": severity, "text": text,
            "fix_prompt": fix, "datasheet_checked": False, "file": self.file,
            "items": items, "net": net})

    # --- checks ---
    def decoupling(self):
        for s in self.real:
            if prefix(s["ref"]) != "U" or self.is_regulator(s):
                continue
            done = set()
            for p in s["pins"]:
                n = p["net"]
                if p["type"] != "power_in" or n is None or self.is_ground(n) or n in done:
                    continue
                done.add(n)
                if not self.cap_to_ground(n):
                    name = self.net_name(n)
                    self.add("decoupling", s["ref"], "error",
                             "%s power pin %s (net %s) has no decoupling capacitor to ground"
                             % (s["ref"], p["number"], name),
                             "Add a 100 nF decoupling capacitor between net %s and GND "
                             "close to %s pin %s." % (name, s["ref"], p["number"]),
                             [s["uuid"]], name)

    def pullup(self):
        for nid, net in self.nets.items():
            pins = self.real_pins(nid)
            od = [s for s, p in pins if p["type"] in OPEN_DRAIN]
            if not (od or I2C_RE.search(base_name(net["name"]))) or not pins:
                continue
            if any(self.is_supply(q["net"]) for r in self.parts_on(nid, "R")
                   for q in r["pins"] if q["net"] != nid):
                continue
            items = sorted({s["uuid"] for s, _ in pins})
            self.add("pullup", net["name"], "warning",
                     "net %s is open-drain/I2C but has no pull-up resistor to a supply"
                     % net["name"],
                     "Add a pull-up resistor from net %s to the supply rail." % net["name"],
                     items, net["name"])

    def connected_elsewhere(self, s, p):
        n = p["net"]
        if n is None:
            return False
        return n in self.tied or any(q is not p for _, q in self.real_pins(n))

    def floating_inputs(self):
        self.floating = set()
        for s in self.real:
            for p in s["pins"]:
                if p["type"] == "input" and not self.has_nc(p) \
                        and not self.connected_elsewhere(s, p):
                    self.floating.add((s["ref"], p["number"]))
                    self.add("floating_input", s["ref"], "error",
                             "input pin %s %s of %s is not connected"
                             % (p["number"], p["name"], s["ref"]),
                             "Connect input pin %s of %s to a driver or tie it to a "
                             "defined level, or mark it no-connect if unused."
                             % (p["number"], s["ref"]),
                             [s["uuid"]], self.net_name(p["net"]))

    def led_resistor(self):
        for s in self.real:
            if not (prefix(s["ref"]) in ("D", "LED")
                    and "LED" in (s.get("lib_id", "") + " " + s.get("value", "")).upper()):
                continue
            if not any(self.parts_on(p["net"], "R") for p in s["pins"]
                       if p["net"] is not None):
                self.add("led_resistor", s["ref"], "warning",
                         "LED %s has no series resistor" % s["ref"],
                         "Add a current-limiting series resistor to LED %s." % s["ref"],
                         [s["uuid"]])

    def regulator_caps(self):
        for s in self.real:
            if not self.is_regulator(s):
                continue
            for p in s["pins"]:
                n = p["net"]
                if n is None or self.is_ground(n) or p["type"] not in ("power_in", "power_out"):
                    continue
                if not self.cap_to_ground(n):
                    side = "output" if p["type"] == "power_out" else "input"
                    name = self.net_name(n)
                    self.add("regulator_caps", s["ref"], "warning",
                             "regulator %s has no capacitor to ground on its %s (net %s)"
                             % (s["ref"], side, name),
                             "Add a capacitor from net %s to GND at the %s of regulator %s."
                             % (name, side, s["ref"]),
                             [s["uuid"]], name)

    def single_pin_nets(self):
        for nid, net in self.nets.items():
            pins = self.real_pins(nid)
            if len(pins) != 1 or nid in self.tied:
                continue
            s, p = pins[0]
            if self.has_nc(p) or p["type"] == "no_connect" \
                    or (s["ref"], p["number"]) in self.floating:
                continue
            self.add("single_pin_net", net["name"], "warning",
                     "net %s has only one pin (%s pin %s)" % (net["name"], s["ref"], p["number"]),
                     "Connect net %s (%s pin %s) to another pin or remove the stub."
                     % (net["name"], s["ref"], p["number"]),
                     [s["uuid"]], net["name"])

    def unconnected_pins(self):
        """Pins without any net entry: one single-pin finding each (not inputs)."""
        for s in self.real:
            for p in s["pins"]:
                if p["net"] is None and p["type"] not in ("input", "no_connect") \
                        and not self.has_nc(p) and (s["ref"], p["number"]) not in self.floating:
                    name = "unconnected-(%s-Pad%s)" % (s["ref"], p["number"])
                    self.add("single_pin_net", name, "warning",
                             "pin %s of %s is not connected to anything" % (p["number"], s["ref"]),
                             "Connect %s pin %s (%s) or mark it no-connect."
                             % (s["ref"], p["number"], name),
                             [s["uuid"]], name)

    def run(self):
        self.decoupling()
        self.pullup()
        self.floating_inputs()
        self.led_resistor()
        self.regulator_caps()
        self.single_pin_nets()
        self.unconnected_pins()
        return self.findings


def review_document(doc):
    """Findings for a netloomcore schematic document."""
    return Review(doc).run()


def review_schematic(path):
    """Load one .kicad_sch read-only and review it."""
    from netloomcore.schematic.document import load_document
    doc, _ = load_document(path)
    return review_document(doc)


def review(path, project_dir=None, llm=True, complete=None, execute=None):
    """Both layers: {"findings", "errors", "llm"}. The deterministic findings
    (source "check") always come back; the model pass over each IC (source
    "llm", see sch_review_llm) adds to them and reports its failures as
    errors. llm=False, or no configured model, leaves it out ("off" / "skipped")."""
    from netloomcore.schematic.document import load_document
    doc, _ = load_document(path)
    findings = [dict(f, source="check") for f in review_document(doc)]
    out = {"findings": findings, "errors": [], "llm": "off"}
    if llm:
        import sch_review_llm
        try:
            more, errors, status = sch_review_llm.review(
                doc, project_dir or os.path.dirname(os.path.abspath(path)), complete, execute)
        except Exception as exc:           # the first layer never depends on the second
            more, errors, status = [], [{"ref": "", "reason": str(exc)[:200]}], "ok"
        out.update(findings=findings + more, errors=errors, llm=status)
    return out


def project_schematic(path):
    """Map a project directory / .kicad_pro to its root schematic path."""
    real = os.path.realpath(os.path.expanduser(path))
    if os.path.isdir(real):
        d = real
        stems = sorted(f[:-10] for f in os.listdir(d) if f.endswith(".kicad_pro"))
        name = stems[0] if stems else os.path.basename(d)
        cand = os.path.join(d, name + ".kicad_sch")
        if not os.path.isfile(cand):
            sch = sorted(f for f in os.listdir(d) if f.endswith(".kicad_sch"))
            if len(sch) != 1:
                common.error("usage", "no root schematic found in %s" % path)
            cand = os.path.join(d, sch[0])
        return cand
    if real.endswith(".kicad_pro"):
        return real[:-len(".kicad_pro")] + ".kicad_sch"
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", help="path to .kicad_sch, .kicad_pro or project directory")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    sch = common.resolve_input(project_schematic(a.path), ".kicad_sch")
    try:
        findings = review_schematic(sch)
    except Exception as exc:  # unreadable or malformed schematic
        common.error("parse_error", "cannot review %s: %s" % (a.path, exc))
    counts = {"error": 0, "warning": 0}
    for f in findings:
        counts[f["severity"]] += 1
    text = "\n".join("%s %s: %s" % (f["severity"], f["ref"], f["text"]) for f in findings)
    common.emit({"file": os.path.basename(sch), "findings": findings, "counts": counts},
                a.json, text or "no findings")
    return common.EXIT_VIOLATIONS if findings else common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

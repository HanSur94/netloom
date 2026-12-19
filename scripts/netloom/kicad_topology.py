#!/usr/bin/env python3
"""kicad_topology - functional-block / bus / decoupling topology of a KiCad project.

Usage:
  kicad_topology.py PROJECT_DIR [--json]
  kicad_topology.py            # run the demo() self-check

Writes PROJECT_DIR/reports/topology.json:
  {"blocks": [{"name","kind","components":[refs]}],
   "decoupling": [{"ic","caps":[refs]}],
   "buses": [{"name","nets":[],"components":[]}],
   "signal_flow": [{"from","to","signals":[]}],
   "components": [{"ref","value","footprint","x","y"}]}

Connectivity comes from the kicad-cli netlist exported via kicad_netlist.py;
x/y are the schematic symbol (at ...) coordinates (null when not found).
Power rails (GND/VCC/+3V3/VDD/...) are global connectors: they never join
blocks. A block is a connected component of the component graph over signal
nets only; ground nets are likewise excluded from signal_flow.

Exit codes: 0 ok | 1 self-check failed | 2 usage | rest per common.py.
"""

import argparse
import contextlib
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import kicad_netlist

# ---------------------------------------------------------------------------
# minimal s-expression reader (netlist + schematic are both sexpr)

def sexpr(text):
    stack = [[]]
    for tok in re.findall(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()]+', text):
        if tok == "(":
            stack.append([])
        elif tok == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(tok[1:-1] if tok.startswith('"') else tok)
    return stack[0]


def _tags(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def _val(node, name, default=None):
    kids = _tags(node, name)
    return kids[0][1] if kids and len(kids[0]) > 1 else default


def _first(node, name):
    kids = _tags(node, name)
    return kids[0] if kids else []


# ---------------------------------------------------------------------------
# power-rail heuristics
# ponytail: name-based rail detection; rename-check a netclass export if a
# project uses non-standard rail names (VLOGIC, VLED, ...)

POWER_RE = re.compile(
    r"^(GND\w*|AGND|DGND|VCC\w*|VDD\w*|VSS\w*|VEE\w*|VAA\w*|AVDD\w*|AVSS\w*"
    r"|VBAT\w*|VBUS\w*|VPWR\w*|[+-]?\d+(\.\d+)?V(\d+)?)$", re.I)

GROUND_NAMES = {"AGND", "DGND", "GNDA", "GNDD", "VSS", "VSSA", "VSSD", "0V"}


def net_base(name):
    return name.rsplit("/", 1)[-1]


def is_power(name):
    return bool(POWER_RE.match(net_base(name)))


def is_ground(name):
    b = net_base(name).upper()
    return b.startswith("GND") or b in GROUND_NAMES


# ---------------------------------------------------------------------------
# netlist + schematic input

def load_netlist(sch):
    """Export + parse the netlist via kicad_netlist.py (kicad-cli)."""
    scratch = common.scratch("kicad-topology")
    out = os.path.join(scratch, "topology.net")
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            kicad_netlist.main([sch, "-o", out, "--json"])
        root = sexpr(open(out).read())[0]
    except (IndexError, ValueError) as exc:
        common.error("parse_error", "cannot read netlist for %s: %s" % (sch, exc))
    finally:
        common.cleanup(scratch)

    comps = {}
    for comp in _tags(_first(root, "components"), "comp"):
        ref = _val(comp, "ref")
        if ref:
            comps[ref] = {"value": _val(comp, "value", "") or "",
                          "footprint": _val(comp, "footprint", "") or ""}
    nets = {}
    for net in _tags(_first(root, "nets"), "net"):
        name = _val(net, "name")
        if name is None:
            continue
        nets[name] = [{"ref": _val(n, "ref"), "pin": _val(n, "pin"),
                       "pintype": _val(n, "pintype", "") or ""}
                      for n in _tags(net, "node")]
    return comps, nets


def sch_positions(sch):
    """{ref: (x, y)} from schematic symbol (at ...) coords."""
    try:
        root = sexpr(open(sch).read())[0]
    except (IndexError, ValueError) as exc:
        common.error("parse_error", "cannot read schematic %s: %s" % (sch, exc))
    pos = {}
    for sym in _tags(root, "symbol"):
        if not _tags(sym, "lib_id"):
            continue  # library definition, not a placed instance
        ref = None
        for prop in _tags(sym, "property"):
            if len(prop) > 2 and prop[1] == "Reference":
                ref = prop[2]
        at = _tags(sym, "at")
        if ref and at and len(at[0]) >= 3:
            try:
                pos[ref] = (float(at[0][1]), float(at[0][2]))
            except ValueError:
                pass
    return pos


# ---------------------------------------------------------------------------
# (1) functional blocks: connected components over signal nets

def detect_blocks(comps, nets):
    parent = {r: r for r in comps}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for name, nodes in nets.items():
        if is_power(name):
            continue  # power rails are global connectors
        refs = [n["ref"] for n in nodes if n["ref"] in parent]
        for r in refs[1:]:
            parent[find(refs[0])] = find(r)

    groups = {}
    for r in comps:
        groups.setdefault(find(r), []).append(r)
    return [sorted(v, key=ref_key) for v in
            sorted(groups.values(), key=lambda g: ref_key(min(g, key=ref_key)))]


def ref_key(ref):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]


KIND_RES = [
    ("power_supply/regulator",
     re.compile(r"(?i)(\b(lm|lt|mp|tps|tlv|ams|ap|ldo|reg)\s?\d|1117|7805|7812"
                r"|78\d\d|regulator|\bldo\b)")),
    ("mcu", re.compile(r"(?i)(atmega|attiny|stm32|rp2040|esp32|esp8266|pic1\d"
                       r"|nrf5\d|samd|arduino|mcu|microcontroller)")),
    ("sensor", re.compile(r"(?i)(bme\d|bmp\d|lsm\d|lis\d|mpu\d|mma\d|sht\d|si70"
                          r"|sensor|acceler|gyro|\bimu\b)")),
]

CONNECTOR_RE = re.compile(r"^(J|P|CN|X|CON)\d", re.I)
LED_RE = re.compile(r"^D\d|^LED", re.I)
PASSIVE_RE = re.compile(r"^(R|C|L|FB|RN)\d", re.I)


def block_kind(refs, comps):
    texts = [" ".join((comps[r]["value"], comps[r]["footprint"])) for r in refs]
    for kind, pat in KIND_RES:
        if any(pat.search(t) for t in texts):
            return kind
    if all(CONNECTOR_RE.match(r) for r in refs):
        return "connector"
    if any(LED_RE.match(r) and re.search(r"(?i)led", t)
           for r, t in zip(refs, texts)):
        return "led_indicator"
    if all(PASSIVE_RE.match(r) for r in refs):
        return "passive"
    return "unknown"


def block_name(refs, nets, used):
    name = None
    for r in refs:  # dominant IC first
        if r.upper().startswith("U"):
            name = r
            break
    if name is None:  # else net prefix of the block's signal nets
        stems = []
        for net, nodes in nets.items():
            if not is_power(net) and any(n["ref"] in refs for n in nodes):
                stems.append(net_base(net).split("_")[0])
        if stems:
            name = os.path.commonprefix(sorted(set(stems))).rstrip("_-") or stems[0]
    if not name:
        name = refs[0]
    base, n = name, 2
    while name in used:
        name = "%s_%d" % (base, n)
        n += 1
    return name


# ---------------------------------------------------------------------------
# (2) decoupling: caps across an IC's power-pin nets (and ground)

def find_decoupling(comps, nets):
    net_of = {r: set() for r in comps}
    for net, nodes in nets.items():
        for n in nodes:
            if n["ref"] in net_of:
                net_of[n["ref"]].add(net)

    out = []
    for ic in sorted((r for r in comps if r.upper().startswith("U")), key=ref_key):
        power_nets = {net for net, nodes in nets.items()
                      if any(n["ref"] == ic and n["pintype"] == "power_in"
                             for n in nodes)}
        if not power_nets:  # fallback: any power rail on the IC
            power_nets = {net for net, nodes in nets.items() if is_power(net)
                          and any(n["ref"] == ic for n in nodes)}
        vcc = {p for p in power_nets if not is_ground(p)}
        caps = sorted((r for r in comps
                       if r.upper().startswith("C")
                       and net_of[r] & vcc
                       and any(is_ground(n) for n in net_of[r])), key=ref_key)
        if caps:
            out.append({"ic": ic, "caps": caps})
    return out


# ---------------------------------------------------------------------------
# (3) buses: nets grouped by name stem

BUS_STEMS = [
    ("I2C", re.compile(r"^(SDA\d*|SCL\d*)$", re.I)),
    ("SPI", re.compile(r"^(SCK\d*|SCLK\d*|MOSI\d*|MISO\d*|CS\d*|SS\d*"
                       r"|SSEL\d*|COPI\d*|CIPO\d*)$", re.I)),
    ("D", re.compile(r"^D\d{1,2}$", re.I)),
    ("A", re.compile(r"^A\d{1,2}$", re.I)),
    ("UART", re.compile(r"^(UART_)?(TX|RX|TXD|RXD)\d*$", re.I)),
]


def find_buses(nets):
    out = []
    for name, pat in BUS_STEMS:
        members, comps = [], set()
        for net in sorted(nets):
            if pat.match(net_base(net)):
                members.append(net)
                comps.update(n["ref"] for n in nets[net] if n["ref"])
        if len(members) >= 2:
            out.append({"name": name, "nets": members,
                        "components": sorted(comps, key=ref_key)})
    return out


# ---------------------------------------------------------------------------
# (4) signal_flow: block-level directed edges from net adjacency

DRIVER_PINTYPES = {"output", "power_out", "tri_state", "open_collector",
                   "open_emitter", "bidirectional"}
# ponytail: ref/pintype driver heuristics; swap for a pin-electrical-type
# table if designs produce backwards edges


def _score(refs, nodes):
    if any(n["pintype"] in DRIVER_PINTYPES for n in nodes):
        return 3
    if any(r.upper().startswith("U") for r in refs):
        return 2
    if any(CONNECTOR_RE.match(r) for r in refs):
        return 1
    return 0


def find_signal_flow(nets, blocks, names):
    block_of = {r: i for i, b in enumerate(blocks) for r in b}
    edges = {}
    for net in sorted(nets):
        if is_ground(net):  # global return, joins everything - not flow
            continue
        touching = {}
        for n in nets[net]:
            b = block_of.get(n["ref"])
            if b is not None:
                touching.setdefault(b, []).append(n)
        blks = sorted(touching)
        if len(blks) == 2:
            pairs = [tuple(blks)]
        elif len(blks) > 2:  # multi-drop: only driver-ish blocks source edges
            drivers = [b for b in blks if _score(blocks[b], touching[b]) >= 1]
            pairs = [(d, o) for d in drivers for o in blks if o != d]
        else:
            continue
        for a, b in pairs:
            if _score(blocks[b], touching[b]) > _score(blocks[a], touching[a]):
                a, b = b, a
            key = (names[a], names[b])
            edges.setdefault(key, {"from": names[a], "to": names[b],
                                   "signals": []})["signals"].append(net)
    return sorted(edges.values(), key=lambda e: (e["from"], e["to"]))


# ---------------------------------------------------------------------------
# top level

def find_schematic(project_dir):
    schs = sorted(f for f in os.listdir(project_dir) if f.endswith(".kicad_sch"))
    if not schs:
        common.error("usage", "no .kicad_sch in %s" % project_dir)
    for pro in sorted(f for f in os.listdir(project_dir)
                      if f.endswith(".kicad_pro")):
        if pro[:-len(".kicad_pro")] + ".kicad_sch" in schs:
            return pro[:-len(".kicad_pro")] + ".kicad_sch"
    return schs[0]


def analyze(project_dir):
    sch = common.resolve_input(
        os.path.join(project_dir, find_schematic(project_dir)), ".kicad_sch")
    comps, nets = load_netlist(sch)
    pos = sch_positions(sch)

    blocks_raw = detect_blocks(comps, nets)
    used, blocks = set(), []
    for refs in blocks_raw:
        name = block_name(refs, nets, used)
        used.add(name)
        blocks.append({"name": name, "kind": block_kind(refs, comps),
                       "components": refs})

    flow = find_signal_flow(nets, blocks_raw, [b["name"] for b in blocks])
    return {
        "blocks": blocks,
        "decoupling": find_decoupling(comps, nets),
        "buses": find_buses(nets),
        "signal_flow": flow,
        "components": [{"ref": r, "value": comps[r]["value"],
                        "footprint": comps[r]["footprint"],
                        "x": pos.get(r, (None, None))[0],
                        "y": pos.get(r, (None, None))[1]}
                       for r in sorted(comps, key=ref_key)],
    }


def summarize(data):
    lines = ["%d components, %d blocks, %d buses, %d decoupling groups, "
             "%d signal-flow edges"
             % (len(data["components"]), len(data["blocks"]), len(data["buses"]),
                len(data["decoupling"]), len(data["signal_flow"]))]
    for b in data["blocks"]:
        lines.append("  block %-10s %-22s %s"
                     % (b["name"], b["kind"], ",".join(b["components"])))
    for d in data["decoupling"]:
        lines.append("  decoupling %s: %s" % (d["ic"], ",".join(d["caps"])))
    for bus in data["buses"]:
        lines.append("  bus %-5s nets=%s components=%s"
                     % (bus["name"], ",".join(bus["nets"]),
                        ",".join(bus["components"])))
    for e in data["signal_flow"]:
        lines.append("  flow %s -> %s (%s)"
                     % (e["from"], e["to"], ",".join(e["signals"])))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# self-check on demos/live-demo (rc_led: R1-3, D1-3, C1, J1)

def demo():
    demo_dir = os.path.normpath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "..",
        "demos", "live-demo"))
    data = analyze(demo_dir)

    assert set(data) == {"blocks", "decoupling", "buses", "signal_flow",
                         "components"}, data.keys()
    refs = {c["ref"] for c in data["components"]}
    assert refs == {"R1", "R2", "R3", "D1", "D2", "D3", "C1", "J1"}, refs

    covered = [r for b in data["blocks"] for r in b["components"]]
    assert sorted(covered) == sorted(refs), "blocks must partition the refs"

    kinds = {}
    for b in data["blocks"]:
        assert b["kind"] in {"power_supply/regulator", "mcu", "sensor",
                             "connector", "passive", "led_indicator",
                             "unknown"}, b
        kinds[tuple(b["components"])] = b["kind"]
    assert sum(1 for k in kinds.values() if k == "led_indicator") == 3, kinds
    assert kinds[("J1",)] == "connector", kinds
    assert kinds[("C1",)] == "passive", kinds

    assert data["decoupling"] == [], data["decoupling"]  # no IC in the demo
    assert data["buses"] == [], data["buses"]            # no bus nets either

    assert data["signal_flow"], "expected power flow from J1"
    assert all(e["from"] == "J1" for e in data["signal_flow"]), data["signal_flow"]
    assert all(set(e) == {"from", "to", "signals"} and e["signals"]
               for e in data["signal_flow"])

    assert all(c["x"] is not None and c["y"] is not None
               for c in data["components"]), data["components"]
    assert all(set(c) == {"ref", "value", "footprint", "x", "y"}
               for c in data["components"])

    print("demo self-check passed")
    print(summarize(data))
    return data


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project_dir", nargs="?",
                    help="KiCad project directory (omit to run the demo self-check)")
    ap.add_argument("--json", action="store_true",
                    help="print the topology JSON on stdout")
    a = ap.parse_args(argv)
    common.set_json(a.json)

    if not a.project_dir:
        try:
            demo()
        except AssertionError as exc:
            print("demo self-check FAILED: %s" % exc, file=sys.stderr)
            return 1
        return common.EXIT_OK

    if not os.path.isdir(a.project_dir):
        common.error("usage", "not a directory: %s" % a.project_dir)
    data = analyze(a.project_dir)
    out_dir = os.path.join(a.project_dir, "reports")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "topology.json")
    with open(out, "w") as fh:
        json.dump(data, fh, indent=2)
    common.emit(data, a.json,
                summarize(data) + "\ntopology written to %s" % out)
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""ir_drop - build the copper resistor network of one net and write an ngspice deck.

Usage:
  ir_drop.py BOARD.kicad_pcb --net NET --source PAD --volts V
             --load PAD=AMPS [--load PAD=AMPS ...] [--deck-only] [--json]

PAD is REF.NUMBER (e.g. J1.1). Tracks (segments and arcs, by arc length) become resistors rho*L/(w*t), via barrels
become resistors over the annulus pi((d+2t)^2-d^2)/4, the source pad a voltage
source and every load pad a current source. Pads and vias are resistance-free
nodes. Copper zones are not part of the network (reported in the notes).
Copper thickness comes from the board stackup, else 35 um (flagged as fallback).

Without --deck-only the deck is solved with ngspice (required; exit 4 if missing):
each load's voltage and drop is reported, drops above 2 % of --volts are flagged,
and the smallest width (0.05 mm steps, up to 10 mm) that, applied to every track on the
copper path from the source to the worst load, brings the worst drop under the limit
is proposed as one set-track-width operation; its new drop comes from a fresh solve.
The copper (track or via) with the highest current density is reported as well.

--deck-only prints the deck (thickness and notes as * comment lines) and needs no
ngspice. Exit codes: 0 ok | 1 tool error | 2 usage.
"""

import argparse
import collections
import math
import re
import json
import heapq
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common
import kicad_sexpr as ks
import spice_run

RHO_COPPER = 1.72e-8          # ohm*m
FALLBACK_COPPER_MM = 0.035    # 35 um
DROP_LIMIT = 0.02             # flag drops above 2 % of --volts
WIDTH_STEP = 0.05
WIDTH_MAX = 10.0              # set-track-width upper bound (netloom.MODEL_EDIT_TRACK_WIDTH)
ZONE_NOTE = "zones not included: the drop shown is an upper bound"


class IrDropError(Exception):
    """Bad input; `code` is a common.error code (usage, tool_error)."""

    def __init__(self, message, code="usage"):
        Exception.__init__(self, message)
        self.code = code


def track_resistance(length_mm, width_mm, thickness_mm):
    """rho*L/(w*t) in ohm for a track of the given size (mm)."""
    return RHO_COPPER * (length_mm * 1e-3) / ((width_mm * 1e-3) * (thickness_mm * 1e-3))


def via_resistance(drill_mm, plating_mm, length_mm):
    """Resistance of a plated via barrel: annulus pi((d+2t)^2-d^2)/4 over its length."""
    area_mm2 = math.pi * ((drill_mm + 2 * plating_mm) ** 2 - drill_mm ** 2) / 4
    return RHO_COPPER * (length_mm * 1e-3) / (area_mm2 * 1e-6)


def _num(node, name, default=0.0):
    c = ks.child(node, name)
    try:
        return float(c[1].text) if c is not None and len(c) > 1 else default
    except ValueError:
        return default


def _xy(node, name="at"):
    c = ks.child(node, name)
    if c is None or len(c) < 3:
        return 0.0, 0.0, 0.0
    ang = float(c[3].text) if len(c) > 3 else 0.0
    return float(c[1].text), float(c[2].text), ang


def _net_name(node, table):
    """Net name from (net "N"), (net 2 "N") or (net 2) with a top-level table."""
    c = ks.child(node, "net")
    if c is None or len(c) < 2:
        return None
    if len(c) > 2:
        return c[2].text
    return table.get(c[1].text, c[1].text)


def _stackup(root):
    out = {}
    setup = ks.child(root, "setup")
    st = ks.child(setup, "stackup") if setup is not None else None
    for lay in ks.children(st, "layer") if st is not None else []:
        t = ks.child(lay, "thickness")
        if ks.value(lay, "type") == "copper" and len(lay) > 1 and t is not None and len(t) > 1:
            out[lay[1].text] = float(t[1].text)
    return out


def _rot(lx, ly, deg):
    """Footprint-local offset -> board offset (KiCad angles: CCW, y down)."""
    t = math.radians(deg)
    return (lx * math.cos(t) + ly * math.sin(t),
            -lx * math.sin(t) + ly * math.cos(t))


def parse_board(text):
    """Extract tracks, vias, pads, zones and stackup from .kicad_pcb text."""
    root = ks.parse(text)
    table = {n[1].text: n[2].text for n in ks.children(root, "net") if len(n) > 2}
    layers_node = ks.child(root, "layers")
    copper = [l[1].text for l in layers_node[1:]
              if isinstance(l, ks.Node) and len(l) > 2 and l[2].text in ("signal", "power", "mixed")
              ] if layers_node is not None else []
    copper = copper or ["F.Cu", "B.Cu"]
    tracks, vias, pads = [], [], []
    for s in ks.children(root, "segment"):
        tracks.append({"uuid": ks.value(s, "uuid") or ks.value(s, "tstamp"), "layer": ks.value(s, "layer"),
                       "width": _num(s, "width"), "start": _xy(s, "start")[:2],
                       "end": _xy(s, "end")[:2], "net": _net_name(s, table)})
    for a in ks.children(root, "arc"):
        tracks.append({"uuid": ks.value(a, "uuid") or ks.value(a, "tstamp"), "layer": ks.value(a, "layer"),
                       "width": _num(a, "width"), "start": _xy(a, "start")[:2],
                       "mid": _xy(a, "mid")[:2], "end": _xy(a, "end")[:2],
                       "net": _net_name(a, table)})
    for v in ks.children(root, "via"):
        vias.append({"uuid": ks.value(v, "uuid") or ks.value(v, "tstamp"), "at": _xy(v)[:2], "size": _num(v, "size"),
                     "drill": _num(v, "drill"), "layers": ks.values(v, "layers"),
                     "net": _net_name(v, table)})
    for fp in list(ks.children(root, "footprint")) + list(ks.children(root, "module")):
        fx, fy, fang = _xy(fp)
        ref = None
        for p in ks.children(fp, "property"):
            if len(p) > 2 and p[1].text == "Reference":
                ref = p[2].text
        for p in ks.children(fp, "fp_text"):    # KiCad 5/6: (fp_text reference R1 ...)
            if ref is None and len(p) > 2 and p[1].text == "reference":
                ref = p[2].text
        for pad in ks.children(fp, "pad"):
            lx, ly, pang = _xy(pad)
            dx, dy = _rot(lx, ly, fang)
            size = [float(s) for s in ks.values(pad, "size")] or [0.0]
            pads.append({"id": "%s.%s" % (ref, pad[1].text), "at": (fx + dx, fy + dy),
                         "half": (size[0] / 2, size[-1] / 2), "angle": pang,
                         "layers": ks.values(pad, "layers"), "net": _net_name(pad, table)})
    zones = [{"net": _net_name(z, table)} for z in ks.children(root, "zone")]
    general = ks.child(root, "general")
    return {"copper_layers": copper, "tracks": tracks, "vias": vias, "pads": pads,
            "zones": zones, "stackup": _stackup(root),
            "board_thickness": _num(general, "thickness", 1.6) if general is not None else 1.6}


def _physical_order(copper):
    """Copper layers top to bottom: F.Cu, In1..InN, B.Cu (file order is not physical)."""
    def key(l):
        if l == "F.Cu":
            return (0, 0)
        if l == "B.Cu":
            return (2, 0)
        m = re.match(r"In(\d+)\.Cu$", l)
        return (1, int(m.group(1)) if m else 0)
    return sorted(copper, key=key)


def _via_layers(via, copper):
    """Every copper layer a via touches: all layers between its two end layers."""
    order = _physical_order(copper)
    ends = [l for l in via["layers"] if l in order] or [order[0], order[-1]]
    i0 = min(order.index(l) for l in ends)
    i1 = max(order.index(l) for l in ends)
    return order[i0:i1 + 1]


def _pad_layers(pad, copper):
    out = []
    for l in pad["layers"]:
        if l == "*.Cu":
            out.extend(copper)
        elif l.endswith(".Cu"):
            out.append(l)
    return out


class _Union:
    """Union-find over hashable nodes."""

    def __init__(self):
        self.parent = {}

    def find(self, k):
        self.parent.setdefault(k, k)
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _pt(layer, p):
    return (layer, round(p[0], 4), round(p[1], 4))


def _arc(t):
    """(cx, cy, r, a0, sweep) of an arc track, or None for a straight one (or collinear arc)."""
    if "mid" not in t:
        return None
    if "_arc" not in t:
        (x1, y1), (x2, y2), (x3, y3) = t["start"], t["mid"], t["end"]
        d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
        geom = None
        if abs(d) > 1e-12:
            ux = ((x1 ** 2 + y1 ** 2) * (y2 - y3) + (x2 ** 2 + y2 ** 2) * (y3 - y1)
                  + (x3 ** 2 + y3 ** 2) * (y1 - y2)) / d
            uy = ((x1 ** 2 + y1 ** 2) * (x3 - x2) + (x2 ** 2 + y2 ** 2) * (x1 - x3)
                  + (x3 ** 2 + y3 ** 2) * (x2 - x1)) / d
            a0 = math.atan2(y1 - uy, x1 - ux)
            dm = (math.atan2(y2 - uy, x2 - ux) - a0) % (2 * math.pi)
            de = (math.atan2(y3 - uy, x3 - ux) - a0) % (2 * math.pi)
            geom = (ux, uy, math.hypot(x1 - ux, y1 - uy), a0, de if dm < de else de - 2 * math.pi)
        t["_arc"] = geom
    return t["_arc"]


def _lerp(t, s):
    """Point at parameter s (0..1) along the track (straight or arc)."""
    g = _arc(t)
    if g is None:
        return (t["start"][0] + s * (t["end"][0] - t["start"][0]),
                t["start"][1] + s * (t["end"][1] - t["start"][1]))
    a = g[3] + s * g[4]
    return g[0] + g[2] * math.cos(a), g[1] + g[2] * math.sin(a)


def _piece_len(t, s0, s1):
    """Copper length (mm) of the part of a track between parameters s0 and s1."""
    g = _arc(t)
    if g is None:
        return math.dist(_lerp(t, s0), _lerp(t, s1))
    return g[2] * abs(g[4]) * (s1 - s0)


def _project(t, p):
    """(s, distance) of the point of track t closest to p; s is clamped to 0..1."""
    g = _arc(t)
    if g is None:
        dx, dy = t["end"][0] - t["start"][0], t["end"][1] - t["start"][1]
        s = ((p[0] - t["start"][0]) * dx + (p[1] - t["start"][1]) * dy) / (dx * dx + dy * dy)
    else:
        full = 2 * math.pi
        rel = ((math.atan2(p[1] - g[1], p[0] - g[0]) - g[3]) * (1 if g[4] > 0 else -1)) % full
        sw = abs(g[4])
        # outside the swept angle: snap to the nearer end
        s = rel / sw if rel <= sw else (1.0 if rel - sw < full - rel else 0.0)
    s = min(max(s, 0.0), 1.0)
    return s, math.dist(p, _lerp(t, s))


def _along(t, p):
    """Parameter (0..1, exclusive) where point p lies on the body of track t, else None."""
    s, d = _project(t, p)
    return s if 1e-9 < s < 1 - 1e-9 and d <= 1e-3 else None


def _inside_pad(pad, p):
    lx, ly = _rot(p[0] - pad["at"][0], p[1] - pad["at"][1], -pad["angle"])
    return abs(lx) <= pad["half"][0] + 1e-6 and abs(ly) <= pad["half"][1] + 1e-6


def parse_load(text):
    """'PAD=AMPS' -> (pad, amps); IrDropError when malformed."""
    pad, sep, amps = text.partition("=")
    try:
        value = float(amps)
    except ValueError:
        value = -1.0
    if not sep or not pad or not value >= 0:
        raise IrDropError("--load must be PAD=AMPS with AMPS >= 0 (got %r)" % text)
    return pad, value


def build_deck(pcb_text, net, source, volts, loads, widths=None):
    """Build the resistor network of `net` and the ngspice deck.

    loads: {pad_id: amps}; widths: {track uuid: mm} overriding track widths.
    Returns a dict with deck, copper (thickness and its
    origin), resistors and notes. Raises IrDropError for bad input.
    """
    board = parse_board(pcb_text)
    known = {i["net"] for k in ("tracks", "pads", "vias", "zones") for i in board[k]} - {None, ""}
    if net not in known:
        raise IrDropError("unknown net %r (nets on this board: %s)"
                          % (net, ", ".join(sorted(known)) or "none"))
    pads = {p["id"]: p for p in board["pads"] if p["net"] == net}
    if source not in pads:
        raise IrDropError("source pad %s is not on net %s" % (source, net))
    for pad_id in loads:
        if pad_id not in pads:
            raise IrDropError("load pad %s is not on net %s" % (pad_id, net))
    if source in loads:
        raise IrDropError("source pad %s cannot also be a load" % source)

    tracks = [dict(t, width=(widths or {}).get(t["uuid"], t["width"]))
              for t in board["tracks"] if t["net"] == net]
    vias = [v for v in board["vias"] if v["net"] == net]
    copper = board["copper_layers"]
    stack = board["stackup"]
    used = sorted({t["layer"] for t in tracks} | {l for v in vias for l in _via_layers(v, board["copper_layers"])}) \
        or list(copper)
    per_layer = {l: stack.get(l, FALLBACK_COPPER_MM) for l in used}
    from_stackup = all(l in stack for l in used)
    notes = []
    if not from_stackup:
        notes.append("copper thickness: no stackup value for %s; using the %d um fallback"
                     % (", ".join(l for l in used if l not in stack),
                        round(FALLBACK_COPPER_MM * 1000)))

    uf = _Union()
    resistors = []   # (node, node, ohms, label)
    for t in tracks:
        if _piece_len(t, 0.0, 1.0) < 1e-6:
            uf.union(_pt(t["layer"], t["start"]), _pt(t["layer"], t["end"]))
            continue
        if t["width"] <= 0:
            raise IrDropError("track %s has no width" % t["uuid"], "tool_error")
        # other tracks ending on this one's body (T-junction), and pads or vias sitting on
        # its body, split it into pieces; attach[s] lists the nodes joined at that point
        cuts = {0.0, 1.0}
        attach = collections.defaultdict(list)
        for o in tracks:
            if o is not t and o["layer"] == t["layer"]:
                for e in (o["start"], o["end"]):
                    s = _along(t, e)
                    if s is not None:
                        cuts.add(s)
        for p in pads.values():
            if t["layer"] in _pad_layers(p, copper):
                s, d = _project(t, p["at"])
                if 1e-9 < s < 1 - 1e-9 and (d <= 1e-3 or _inside_pad(p, _lerp(t, s))):
                    cuts.add(s)
                    attach[s].append(("pad", p["id"]))
        for v in vias:
            if t["layer"] in _via_layers(v, copper):
                s, d = _project(t, v["at"])
                if 1e-9 < s < 1 - 1e-9 and d <= v["size"] / 2 + 1e-6:
                    cuts.add(s)
                    attach[s].append(("via", v["uuid"], t["layer"]))
        for s, nodes in attach.items():
            for n in nodes:
                uf.union(n, _pt(t["layer"], _lerp(t, s)))
        cuts = sorted(cuts)
        for s0, s1 in zip(cuts, cuts[1:]):
            p0, p1 = _lerp(t, s0), _lerp(t, s1)
            length = _piece_len(t, s0, s1)
            if length < 1e-6:
                continue
            resistors.append((_pt(t["layer"], p0), _pt(t["layer"], p1),
                              track_resistance(length, t["width"], per_layer[t["layer"]]),
                              "track %s %s" % (t["uuid"], t["layer"]),
                              {"track": t["uuid"], "width": t["width"],
                               "thickness_mm": per_layer[t["layer"]]}))
    for p in pads.values():
        node = ("pad", p["id"])
        for l in _pad_layers(p, copper):
            uf.union(node, _pt(l, p["at"]))
            for t in tracks:
                if t["layer"] == l:
                    for e in (t["start"], t["end"]):
                        if _inside_pad(p, e):
                            uf.union(node, _pt(l, e))
    for v in vias:
        lay = _via_layers(v, copper)
        for l in lay:
            node = ("via", v["uuid"], l)
            uf.union(node, _pt(l, v["at"]))
            for t in tracks:
                if t["layer"] == l:
                    for e in (t["start"], t["end"]):
                        if math.dist(e, v["at"]) <= v["size"] / 2 + 1e-6:
                            uf.union(node, _pt(l, e))
            for p in pads.values():
                if l in _pad_layers(p, copper) and _inside_pad(p, v["at"]):
                    uf.union(node, ("pad", p["id"]))
        if v["drill"] > 0:
            # one barrel segment per layer gap; the full stack spans the board thickness
            gap = board["board_thickness"] / max(len(_physical_order(copper)) - 1, 1)
            plating = sum(per_layer[l] for l in lay) / len(lay)    # barrel wall = copper thickness t
            r = via_resistance(v["drill"], plating, gap)
            for top, bot in zip(lay, lay[1:]):
                resistors.append((("via", v["uuid"], top), ("via", v["uuid"], bot), r,
                                  "via %s %s-%s" % (v["uuid"], top, bot),
                                  {"via": v["uuid"], "area_mm2": math.pi * (
                                      (v["drill"] + 2 * plating) ** 2 - v["drill"] ** 2) / 4}))
    if any(z["net"] == net for z in board["zones"]):
        notes.append(ZONE_NOTE)

    edges = [(uf.find(a), uf.find(b), r, lab, extra) for a, b, r, lab, extra in resistors]
    edges = [e for e in edges if e[0] != e[1]]
    adj = collections.defaultdict(set)
    for a, b, _, _, _ in edges:
        adj[a].add(b)
        adj[b].add(a)
    src = uf.find(("pad", source))
    seen, todo = {src}, [src]
    while todo:
        for n in adj[todo.pop()]:
            if n not in seen:
                seen.add(n)
                todo.append(n)
    for pad_id in loads:
        if uf.find(("pad", pad_id)) not in seen:
            raise IrDropError("load pad %s has no copper path to source pad %s on net %s"
                              % (pad_id, source, net), "tool_error")
    edges = [e for e in edges if e[0] in seen]

    names = {src: "src"}

    def name(node):
        return names.setdefault(node, "n%d" % len(names))

    lines = ["* ir_drop net %s source %s %g V" % (net, source, volts),
             "* copper thickness: %s (%s)" % (
                 ", ".join("%s %g um" % (l, round(per_layer[l] * 1000, 3)) for l in used),
                 "from stackup" if from_stackup else "35 um FALLBACK")]
    lines += ["* note: " + n for n in notes]
    lines.append("Vsrc src 0 DC %.9g" % volts)
    for i, (a, b, r, lab, _) in enumerate(edges, 1):
        lines += ["* " + lab, "R%d %s %s %.9g" % (i, name(a), name(b), r)]
    for i, (pad_id, amps) in enumerate(sorted(loads.items()), 1):
        lines += ["* load " + pad_id, "I%d %s 0 DC %.9g" % (i, name(uf.find(("pad", pad_id))), amps)]
    # ngspice prints 6 significant digits: also print each node's drop below the source,
    # so tiny drops keep their precision (branch currents come from drop differences)
    lines += ["Bd_%s d_%s 0 V=V(src)-V(%s)" % (n, n, n)
              for n in sorted(set(names.values())) if n != "src"]
    lines += [".options klu", ".op", ".end"]
    return {"deck": "\n".join(lines) + "\n",
            "copper": {"thickness_um": {l: round(per_layer[l] * 1000, 3) for l in used},
                       "source": "stackup" if from_stackup else "fallback"},
            "resistors": [dict(e[4], name="R%d" % i, ohms=e[2], item=e[3],
                               nodes=[names[e[0]], names[e[1]]])
                          for i, e in enumerate(edges, 1)],
            "load_nodes": {p: names[uf.find(("pad", p))] for p in loads},
            "notes": notes}


def analyze(pcb_path, net, source, volts, loads, widths=None):
    """Read the board file and build the deck (no solving)."""
    with open(pcb_path, encoding="utf-8") as fh:
        result = build_deck(fh.read(), net, source, volts, loads, widths)
    result.update({"net": net, "source": source, "volts": volts, "loads": dict(loads)})
    return result


def _find_ngspice(explicit=None):
    """Path of ngspice; IrDropError('tool_missing') when it is not installed."""
    cand = explicit or os.environ.get("NETLOOM_NGSPICE") or shutil.which("ngspice")
    if not cand:
        raise IrDropError("ngspice not found. ir_drop needs ngspice for the full run; install "
                          "it with 'brew install ngspice' (or set NETLOOM_NGSPICE), "
                          "or use --deck-only to write the deck without it", "tool_missing")
    return cand


def solve_deck(deck, ngs, scratch):
    """Run the deck through ngspice -> {node: volts}; IrDropError if it cannot be solved."""
    path = os.path.join(scratch, "ir_drop.cir")
    log = os.path.join(scratch, "ngspice.log")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(deck)
    try:
        proc = subprocess.run([ngs, "-b", "-o", log, path], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise IrDropError("ngspice could not be run: %s" % exc, "tool_error")
    text = ""
    if os.path.isfile(log):
        with open(log, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    text += "\n" + (proc.stdout or "") + "\n" + (proc.stderr or "")
    # The deck has no .meas: read the op table directly. parse()'s 'name = number'
    # lines (Debian's resource summary, e.g. 'Stack = 0 bytes') would win over it.
    _, errors = spice_run.parse(text)
    volts = spice_run._op_table(text)
    if proc.returncode != 0 or errors or "src" not in volts:
        raise IrDropError("ngspice could not solve the deck: %s"
                          % (errors[0] if errors else "rc=%d, no operating point" % proc.returncode),
                          "tool_error")
    return volts


def _evaluate(result, ngs, scratch):
    """Solve one built network -> (per-load rows, {copper uuid: density}, {node: volts}).

    density = (A/mm2, amps, width_mm, kind); kind is "track" or "via"."""
    raw = solve_deck(result["deck"], ngs, scratch)
    nodes = {"src": result["volts"]}
    nodes.update((k[2:], result["volts"] - v) for k, v in raw.items() if k.startswith("d_"))
    limit = DROP_LIMIT * result["volts"]
    rows = []
    for pad, node in sorted(result["load_nodes"].items()):
        v = nodes.get(node, 0.0)
        drop = result["volts"] - v
        rows.append({"pad": pad, "current_a": result["loads"][pad], "volts": v,
                     "drop_mv": drop * 1000, "over_limit": drop > limit})
    dens = {}   # per track / via the highest density over its pieces
    for r in result["resistors"]:
        kind = "track" if "track" in r else "via" if "via" in r else None
        if kind is None:
            continue
        a, b = (nodes.get(n, 0.0) for n in r["nodes"])
        amps = abs(a - b) / r["ohms"]
        area = r["width"] * r["thickness_mm"] if kind == "track" else r["area_mm2"]
        d = amps / area
        if d > dens.get(r[kind], (-1,))[0]:
            dens[r[kind]] = (d, amps, r.get("width"), kind)
    return rows, dens, nodes


def _path_tracks(result, target):
    """Tracks (uuid -> width, in path order) on the lowest-resistance copper path from the
    source to node `target`."""
    adj = collections.defaultdict(list)
    for r in result["resistors"]:
        a, b = r["nodes"]
        adj[a].append((b, r))
        adj[b].append((a, r))
    best, prev, todo = {"src": 0.0}, {}, [(0.0, "src")]
    while todo:
        cost, n = heapq.heappop(todo)
        if cost > best.get(n, math.inf):
            continue
        for m, r in adj[n]:
            if cost + r["ohms"] < best.get(m, math.inf):
                best[m] = cost + r["ohms"]
                prev[m] = (n, r)
                heapq.heappush(todo, (best[m], m))
    out, n = {}, target
    while n in prev:
        n, r = prev[n]
        if "track" in r:
            out[r["track"]] = r["width"]
    return dict(reversed(list(out.items())))


def solve(pcb_path, net, source, volts, loads, ngspice=None):
    """Importable full run: solve with ngspice, flag drops over 2 %, propose a width fix.

    Returns the report dict (the --json output). Raises IrDropError for bad input
    (code "usage"/"tool_error") and when ngspice is missing (code "tool_missing");
    it never exits the process.
    """
    base = analyze(pcb_path, net, source, volts, loads)
    ngs = _find_ngspice(ngspice)
    notes = list(base["notes"])
    limit_mv = DROP_LIMIT * volts * 1000
    with tempfile.TemporaryDirectory(prefix="ir_drop-") as scratch:
        rows, dens, _ = _evaluate(base, ngs, scratch)
        worst = max(rows, key=lambda r: r["drop_mv"])
        report = {"net": net, "source": source, "volts": volts, "limit_mv": limit_mv,
                  "loads": rows, "worst_load": worst["pad"], "copper": base["copper"],
                  "highest_current_density": None, "correction": None, "notes": notes}
        if dens:
            uuid, (d, amps, width, kind) = max(dens.items(), key=lambda kv: kv[1][0])
            top = {"kind": kind, kind: uuid, "a_per_mm2": d, "current_a": amps}
            if width is not None:
                top["width_mm"] = width
            report["highest_current_density"] = top
        if not worst["over_limit"]:
            return report
        path = _path_tracks(base, base["load_nodes"][worst["pad"]])
        if not path:
            notes.append("drop is over the limit but no track lies on the path to %s; "
                         "no width correction possible" % worst["pad"])
            return report

        def widen(w):
            """Widths to apply when every track on the path is widened to w (never narrowed)."""
            return {u: w for u, old in path.items() if old < w}

        def drop_at(w):
            res = analyze(pcb_path, net, source, volts, loads, widen(w))
            return max(r["drop_mv"] for r in _evaluate(res, ngs, scratch)[0])

        old = min(path.values())
        lo = int(math.floor(old / WIDTH_STEP + 1e-9)) + 1       # first grid step above the thinnest
        hi = int(round(WIDTH_MAX / WIDTH_STEP))
        if lo > hi or drop_at(hi * WIDTH_STEP) > limit_mv:
            notes.append("no width up to %g mm brings the drop under the %.1f mV limit; "
                         "no suggestion" % (WIDTH_MAX, limit_mv))
            return report
        while lo < hi:      # drop falls as the copper widens: bisect the 0.05 mm grid
            mid = (lo + hi) // 2
            if drop_at(round(mid * WIDTH_STEP, 2)) <= limit_mv:
                hi = mid
            else:
                lo = mid + 1
        new_width = round(lo * WIDTH_STEP, 2)
        report["correction"] = {
            "op": "set-track-width", "args": {"ids": list(widen(new_width)), "width": new_width},
            "old_width_mm": old, "new_drop_mv": drop_at(new_width)}
    return report


def _mv(x):
    """Millivolts: whole numbers from 10 mV up, two decimals below (tiny drops stay visible)."""
    return "%.0f mV" % x if abs(x) >= 10 else "%.2f mV" % x


def format_report(rep):
    c = rep["copper"]
    origin = "from stackup" if c["source"] == "stackup" else "35 um FALLBACK (not in stackup)"
    lines = ["net %s from %s at %g V; copper thickness %s: %s" % (
        rep["net"], rep["source"], rep["volts"], origin,
        ", ".join("%s %g um" % kv for kv in c["thickness_um"].items()))]
    lines += ["note: " + n for n in rep["notes"]]
    for r in rep["loads"]:
        lines.append("%-8s %g A  %.3f V  drop %s%s" % (
            r["pad"], r["current_a"], r["volts"], _mv(r["drop_mv"]),
            "  OVER LIMIT (limit %g mV = 2%%)" % round(rep["limit_mv"], 4) if r["over_limit"] else ""))
    lines.append("worst load: %s" % rep["worst_load"])
    d = rep["highest_current_density"]
    if d and d.get("kind") == "via":
        lines.append("copper with highest current density: via %s, %.2f A/mm2 (%.3f A)"
                     % (d["via"], d["a_per_mm2"], d["current_a"]))
    elif d:
        lines.append("copper with highest current density: track %s, %.2f A/mm2 (%.3f A, %g mm wide)"
                     % (d["track"], d["a_per_mm2"], d["current_a"], d["width_mm"]))
    k = rep["correction"]
    if k:
        # two decimals always: 65.98 mV must not read as "66 mV" against a 66 mV limit
        lines.append("suggested fix: width %g mm on %d track(s) (drop %.2f mV after re-solve)"
                     % (k["args"]["width"], len(k["args"]["ids"]), k["new_drop_mv"]))
        lines.append("  " + json.dumps({"op": k["op"], "args": k["args"]}))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", help="path to .kicad_pcb")
    ap.add_argument("--net", required=True)
    ap.add_argument("--source", required=True, help="source pad REF.NUMBER")
    ap.add_argument("--volts", required=True, type=float, help="rail voltage at the source")
    ap.add_argument("--load", action="append", default=[], metavar="PAD=AMPS",
                    help="load pad and its current (repeatable)")
    ap.add_argument("--deck-only", action="store_true",
                    help="print the ngspice deck and stop (no ngspice needed)")
    ap.add_argument("--json", action="store_true", help="print JSON on stdout")
    a = ap.parse_args(argv)
    common.set_json(a.json)
    pcb = common.resolve_input(a.pcb, ".kicad_pcb")
    try:
        if not a.volts > 0:
            raise IrDropError("--volts must be positive")
        if not a.load:
            raise IrDropError("at least one --load PAD=AMPS is needed")
        loads = {}
        for text in a.load:
            pad, amps = parse_load(text)
            loads[pad] = loads.get(pad, 0.0) + amps
        result = analyze(pcb, a.net, a.source, a.volts, loads)
    except IrDropError as exc:
        common.error(exc.code, str(exc))
    if not a.deck_only:
        try:
            rep = solve(pcb, a.net, a.source, a.volts, loads)     # exit 4 when ngspice is missing
        except IrDropError as exc:
            common.error(exc.code, str(exc))
        common.emit(rep, a.json, format_report(rep))
        return common.EXIT_OK
    # the deck already carries thickness (with its origin) and notes as '*' comment lines,
    # so the printed text is a valid ngspice deck as is
    common.emit(result, a.json, result["deck"])
    return common.EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""return_path - flag fast tracks that run over a gap in their reference plane.

Usage:
  return_path.py BOARD.kicad_pcb [--json] [--project BOARD.kicad_pro]

The project file defaults to the board's stem with `.kicad_pro`. Fast nets are
the nets of the net classes listed in its top-level
  "netloom": {"fast_net_classes": ["Clock", ...]}
(net -> class from net_settings.netclass_assignments / netclass_patterns).
A missing project file or key means "no net class is marked fast".

Method: every segment of a fast net is sampled every 0.1 mm. The reference
layer is the nearest other copper layer (by stackup order) that carries a
GND/power fill. A sample is a gap sample when no such fill lies within 0.5 mm of
it on that layer. Each contiguous run of gap samples inside one segment becomes
one warning, placed at the run's middle. GND/power nets are recognised by name:
GND-like names (GND, AGND, DGND, VSS, GNDA, ...) and supply names (VCC, VDD,
VBAT, VIN, +3V3, +5V, 3V3, ...). Only filled polygons count, so zones must be
filled. If a capacitor with one pad on each of two different plane nets sits
within 2 mm of the run's middle, the warning says it may be acceptable.

--json prints (violation shape of kicad_drc, without "group"/"position"):
  {"violations": [{"type": "return_path_gap", "severity": "warning",
                   "description": "...", "items": [{"description": "...",
                   "pos": {"x": mm, "y": mm}}]}],
   "counts": {"error": 0, "warning": N}, "message": "..."}
On exit 2 it prints {"error": "..."} instead (no "violations" key).

Exit codes: 0 clean | 1 findings | 2 usage/parse error or unfilled zones

Clean reimplementation of the return-path idea of the kicad-happy project
(MIT license, https://github.com/aklofas/kicad-happy); stdlib only.
"""

import argparse
import fnmatch
import json
import math
import os
import re
import sys

STEP = 0.1          # mm between samples
GAP_DIST = 0.5      # mm: no plane fill within this distance -> gap sample
CAP_DIST = 2.0      # mm: stitching capacitor search radius around the run's middle

_GND_RE = re.compile(r"^[~/]?(?:[ADPCSE]?GND[A-Z0-9_]*|VSS[A-Z0-9_]*|0V|GROUND)$", re.I)
_PWR_RE = re.compile(
    r"^[~/]?(?:[+-]?\d+(?:V\d*|\.\d+V)[A-Z0-9_]*|[+-]?V(?:CC|DD|BAT|IN|BUS|REF|IO)[A-Z0-9_.+-]*"
    r"|[+-]?\d+V\d*|[+-]?(?:AVCC|AVDD|DVDD|DVCC)[A-Z0-9_]*)$", re.I)


class PcbError(Exception):
    pass


def is_plane_net(name):
    name = (name or "").strip()
    return bool(name) and bool(_GND_RE.match(name) or _PWR_RE.match(name))


# ---- s-expression reader (nested lists of str) -------------------------------

_TOKEN = re.compile(r'\(|\)|"((?:[^"\\]|\\.)*)"|[^\s()"]+')


def parse_sexpr(text):
    root, stack = [], []
    cur = root
    for m in _TOKEN.finditer(text):
        tok = m.group(0)
        if tok == "(":
            new = []
            cur.append(new)
            stack.append(cur)
            cur = new
        elif tok == ")":
            if not stack:
                raise PcbError("unbalanced parentheses")
            cur = stack.pop()
        elif m.group(1) is not None:
            cur.append(re.sub(r"\\(.)", r"\1", m.group(1)))
        else:
            cur.append(tok)
    if stack:
        raise PcbError("unbalanced parentheses")
    if not root or not isinstance(root[0], list):
        raise PcbError("not a KiCad s-expression file")
    return root[0]


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def kid(node, name):
    r = kids(node, name)
    return r[0] if r else None


def kval(node, name, default=None):
    c = kid(node, name)
    return c[1] if c is not None and len(c) > 1 else default


def xy(node, name):
    c = kid(node, name)
    if c is None or len(c) < 3:
        return None
    return float(c[1]), float(c[2])


# ---- project / board ---------------------------------------------------------

def load_fast_classes(pro_path):
    if not pro_path or not os.path.isfile(pro_path):
        return set(), {}, []
    try:
        with open(pro_path, encoding="utf-8") as f:
            pro = json.load(f)
    except (OSError, ValueError) as e:
        raise PcbError("cannot read project file %s: %s" % (pro_path, e))
    nl = pro.get("netloom") if isinstance(pro, dict) else None
    fast = nl.get("fast_net_classes") if isinstance(nl, dict) else None
    fast = {str(c) for c in fast} if isinstance(fast, list) else set()
    ns = pro.get("net_settings") if isinstance(pro.get("net_settings"), dict) else {}
    assign = ns.get("netclass_assignments") or {}
    patterns = ns.get("netclass_patterns") or []
    return fast, assign if isinstance(assign, dict) else {}, patterns if isinstance(patterns, list) else []


def net_classes(name, assign, patterns):
    out = []
    a = assign.get(name)
    if isinstance(a, str):
        out.append(a)
    elif isinstance(a, list):
        out.extend(str(x) for x in a)
    for p in patterns:
        if isinstance(p, dict) and p.get("pattern") and fnmatch.fnmatchcase(name, p["pattern"]):
            out.append(str(p.get("netclass")))
    return out or ["Default"]


def parse_board(text):
    root = parse_sexpr(text)
    if root[0] != "kicad_pcb":
        raise PcbError("not a .kicad_pcb file")
    layers = []
    lay = kid(root, "layers")
    for e in (lay[1:] if lay else []):
        if isinstance(e, list) and len(e) >= 2 and str(e[1]).endswith(".Cu"):
            layers.append(e[1])
    nets = {}
    for n in kids(root, "net"):
        if len(n) >= 3:
            nets[n[1]] = n[2]
    return root, layers, nets


def net_name(node, nets):
    n = kid(node, "net")
    if n is None or len(n) < 2:
        return None
    if len(n) >= 3:
        return n[2]
    return nets.get(n[1], n[1])


# ---- geometry ----------------------------------------------------------------

class Poly:
    def __init__(self, pts):
        self.pts = pts
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.bbox = (min(xs), min(ys), max(xs), max(ys))

    def near(self, x, y, d):
        b = self.bbox
        return b[0] - d <= x <= b[2] + d and b[1] - d <= y <= b[3] + d

    def contains(self, x, y):
        inside = False
        pts = self.pts
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
        return inside

    def within(self, x, y, d):
        """True when (x, y) is inside the fill or within d mm of its boundary."""
        if not self.near(x, y, d):
            return False
        if self.contains(x, y):
            return True
        pts = self.pts
        d2 = d * d
        j = len(pts) - 1
        for i in range(len(pts)):
            ax, ay = pts[j]
            bx, by = pts[i]
            j = i
            dx, dy = bx - ax, by - ay
            L = dx * dx + dy * dy
            t = 0.0 if L == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L))
            px, py = ax + t * dx - x, ay + t * dy - y
            if px * px + py * py <= d2:
                return True
        return False


def collect_fills(root, nets):
    """-> (plane zone count, {layer: [Poly]} of GND/power fills, plane nets)."""
    fills, zones, plane_nets = {}, 0, set()
    for z in kids(root, "zone"):
        nm = kval(z, "net_name") or net_name(z, nets)
        if not is_plane_net(nm):
            continue
        zones += 1
        plane_nets.add(nm)
        for fp in kids(z, "filled_polygon"):
            layer = kval(fp, "layer")
            pts_node = kid(fp, "pts")
            if layer is None or pts_node is None:
                continue
            pts = [(float(p[1]), float(p[2])) for p in kids(pts_node, "xy")]
            if len(pts) >= 3:
                fills.setdefault(layer, []).append(Poly(pts))
    return zones, fills, plane_nets


def reference_layer(layer, copper, fills):
    """Nearest other copper layer (stackup order) carrying a plane fill."""
    if layer not in copper:
        return None
    i = copper.index(layer)
    for k in range(1, len(copper)):
        for j in (i + k, i - k):   # tie: the layer further down the stack first
            if 0 <= j < len(copper) and fills.get(copper[j]):
                return copper[j]
    return None


def pad_positions(root, nets):
    """-> list of (ref, x, y, net) for pads of capacitor footprints (reference C*)."""
    out = []
    for fp in kids(root, "footprint") + kids(root, "module"):
        ref = None
        for p in kids(fp, "property"):
            if len(p) >= 3 and p[1] == "Reference":
                ref = p[2]
        if ref is None:
            for t in kids(fp, "fp_text"):
                if len(t) >= 3 and t[1] == "reference":
                    ref = t[2]
        if not ref or not re.match(r"^C\d", ref):
            continue
        at = kid(fp, "at")
        fx, fy = float(at[1]), float(at[2])
        ang = math.radians(float(at[3])) if len(at) > 3 else 0.0
        c, s = math.cos(ang), math.sin(ang)
        for pad in kids(fp, "pad"):
            pa = kid(pad, "at")
            if pa is None:
                continue
            px, py = float(pa[1]), float(pa[2])
            out.append((ref, fx + px * c + py * s, fy - px * s + py * c, net_name(pad, nets)))
    return out


def stitching_cap(pads, x, y):
    by_ref = {}
    for ref, px, py, net in pads:
        if math.hypot(px - x, py - y) <= CAP_DIST and is_plane_net(net):
            by_ref.setdefault(ref, set()).add(net)
    for ref in sorted(by_ref):
        if len(by_ref[ref]) >= 2:
            return ref
    return None


# ---- analysis ----------------------------------------------------------------

def analyse(pcb_path, pro_path):
    """-> dict with "error" or ("message", "violations")."""
    try:
        with open(pcb_path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        return {"error": "cannot read %s: %s" % (pcb_path, e)}
    try:
        root, copper, nets = parse_board(text)
        fast, assign, patterns = load_fast_classes(pro_path)
        zones, fills, _ = collect_fills(root, nets)
        pads = pad_positions(root, nets)
    except (PcbError, ValueError, IndexError) as e:
        return {"error": "cannot parse %s: %s" % (pcb_path, e)}

    if not fast:
        return {"message": "no net class is marked fast (netloom.fast_net_classes is empty "
                           "or missing in the project file); nothing to check",
                "violations": []}
    if zones and not any(fills.values()):
        return {"error": UNFILLED_ERROR}
    if not zones:
        return {"message": "the board has no GND/power zones; no reference plane to check",
                "violations": []}

    violations = []
    # Fast tracks grouped by (net, layer); KiCad splits a track at every
    # vertex, so segments joined at shared endpoints are walked as one chain.
    groups = {}
    for seg in kids(root, "segment"):
        name = net_name(seg, nets)
        if not name or not (set(net_classes(name, assign, patterns)) & fast):
            continue
        layer = kval(seg, "layer")
        a, b = xy(seg, "start"), xy(seg, "end")
        if a is None or b is None or reference_layer(layer, copper, fills) is None:
            continue
        groups.setdefault((name, layer), []).append((a, b))
    for (name, layer), segs in groups.items():
        ref_layer = reference_layer(layer, copper, fills)
        polys = fills[ref_layer]
        for chain in build_chains(segs):
            ts, pts = sample_chain(chain)
            gap = [not any(p.within(x, y, GAP_DIST) for p in polys) for x, y in pts]
            report_gaps(violations, name, layer, ref_layer, pads, pts, gap)
    violations.sort(key=lambda v: (v["items"][0]["pos"]["x"], v["items"][0]["pos"]["y"]))
    return {"violations": violations}


def _key(pt):
    return (round(pt[0], 4), round(pt[1], 4))


def build_chains(segs):
    """Join segments sharing endpoints into polylines; split at junctions (degree > 2)."""
    adj = {}
    for idx, (a, b) in enumerate(segs):
        adj.setdefault(_key(a), []).append((idx, a, b))
        adj.setdefault(_key(b), []).append((idx, b, a))
    used, chains = set(), []

    def walk(start_pt, idx, other):
        pts = [start_pt, other]
        used.add(idx)
        while True:
            nxt = adj[_key(pts[-1])]
            if len(nxt) != 2:
                return pts
            cont = [t for t in nxt if t[0] not in used]
            if not cont:
                return pts
            pts.append(cont[0][2])
            used.add(cont[0][0])

    # chains start at open ends / junctions first, then any closed loops
    for k, lst in adj.items():
        if len(lst) == 2:
            continue
        for idx, here, other in lst:
            if idx not in used:
                chains.append(walk(here, idx, other))
    for idx, (a, b) in enumerate(segs):
        if idx not in used:
            chains.append(walk(a, idx, b))
    return chains


def sample_chain(pts):
    """Sample a polyline every STEP mm of arc length (plus its end) -> (arc positions, points)."""
    cum = [0.0]
    for p, q in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.hypot(q[0] - p[0], q[1] - p[1]))
    length = cum[-1]
    ts = [k * STEP for k in range(int(math.floor(length / STEP + 1e-9)) + 1)]
    if length - ts[-1] > 1e-9:
        ts.append(length)
    out, seg = [], 0
    for t in ts:
        while seg < len(pts) - 2 and cum[seg + 1] < t:
            seg += 1
        d = cum[seg + 1] - cum[seg]
        f = 0.0 if d == 0 else min(1.0, max(0.0, (t - cum[seg]) / d))
        out.append((pts[seg][0] + (pts[seg + 1][0] - pts[seg][0]) * f,
                    pts[seg][1] + (pts[seg + 1][1] - pts[seg][1]) * f))
    return ts, out


def report_gaps(violations, name, layer, ref_layer, pads, pts, gap):
    i = 0
    while i < len(gap):
        if not gap[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(gap) and gap[j + 1]:
            j += 1
        run_len = (j - i + 1) * STEP
        mx = (pts[i][0] + pts[j][0]) / 2
        my = (pts[i][1] + pts[j][1]) / 2
        desc = ("Fast net %s on %s runs %.1f mm over a gap in its %s reference plane"
                % (name, layer, run_len, ref_layer))
        cap = stitching_cap(pads, mx, my)
        if cap:
            desc += ("; nearby stitching capacitor %s may make it acceptable" % cap)
        violations.append({
            "type": "return_path_gap",
            "severity": "warning",
            "description": desc,
            "items": [{"description": "Track [%s] on %s" % (name, layer),
                       "pos": {"x": round(mx, 4), "y": round(my, 4)}}],
        })
        i = j + 1


UNFILLED_ERROR = ("the GND/power zones have no filled polygons; please refill zones "
                  "(press B in the PCB editor) and run the check again")


def report(pcb_path, pro_path):
    """-> {"error"} or the --json report {"violations", "counts"[, "message"]}."""
    res = analyse(pcb_path, pro_path)
    if "error" in res:
        return {"error": res["error"]}
    v = res["violations"]
    out = {"violations": v, "counts": {"error": 0, "warning": len(v)}}
    if res.get("message"):
        out["message"] = res["message"]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pcb", help="path to .kicad_pcb")
    ap.add_argument("--json", action="store_true", help="print JSON report on stdout")
    ap.add_argument("--project", help="path to .kicad_pro (default: next to the board)")
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    pro = a.project or os.path.splitext(a.pcb)[0] + ".kicad_pro"
    out = report(a.pcb, pro)
    if "error" in out:
        if a.json:
            print(json.dumps(out, indent=2))
        else:
            print(out["error"], file=sys.stderr)
        return 2
    v = out["violations"]
    if a.json:
        print(json.dumps(out, indent=2))
    else:
        if out.get("message"):
            print(out["message"])
        for x in v:
            p = x["items"][0]["pos"]
            print("warning: %s (at %.2f, %.2f)" % (x["description"], p["x"], p["y"]))
        if not v and not out.get("message"):
            print("no return-path gaps found")
    return 1 if v else 0


if __name__ == "__main__":
    sys.exit(main())

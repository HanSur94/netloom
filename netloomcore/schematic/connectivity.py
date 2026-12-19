"""Nets of one schematic sheet (pure; validated against kicad-cli netlists).

Rules (eeschema's):
  * items connect where their connection points coincide: wire ends, pin
    ends, label anchors, junctions, sheet pins;
  * a connection point lying on the interior of a wire connects to that wire
    (T-joins); two wires merely crossing do not, unless a junction sits there;
  * labels with the same text join their nets (local/hierarchical within the
    sheet, global labels everywhere);
  * a power symbol's power_in pins join the global net named by its Value;
    a hidden power_in pin of an ordinary part joins the global net named by
    the pin (PWR_FLAG's power_out pin names nothing);
  * unlabelled nets get eeschema's default name: the candidate pin names are
    ranked like eeschema does (names without "-Pad" first, then alphabetic).

Hierarchical connectivity across sheets is out of scope for phase 1.
"""

from __future__ import annotations

import re

from .. import geom


class _DSU:
    def __init__(self):
        self.parent = []

    def add(self):
        self.parent.append(len(self.parent))
        return len(self.parent) - 1

    def find(self, i):
        root = i
        while self.parent[root] != root:
            root = self.parent[root]
        while self.parent[i] != root:
            self.parent[i], i = root, self.parent[i]
        return root

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def _natural(text):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text or "")]


# name priority: lower wins (eeschema: power > global label > local/hier)
_PRIO = {"power": 0, "implicit-power": 1, "global": 2, "local": 3, "hier": 4}


class Connectivity:
    """Result: nets plus lookups from items and pins to net ids."""

    def __init__(self, nets, pin_net, item_net):
        self.nets = nets              # [{"id", "name", "pins": [[ref, num]], "items": [uuid]}]
        self.pin_net = pin_net        # (symbol uuid, pin index) -> net id
        self.item_net = item_net      # wire/label/junction uuid -> net id

    def partition(self, skip_hash_refs=True):
        """Nets as a set of frozensets of (ref, pin) — the netlist oracle shape."""
        out = set()
        for net in self.nets:
            group = frozenset((r, p) for r, p in net["pins"]
                              if not (skip_hash_refs and r.startswith("#")))
            if group:
                out.add(group)
        return out


def build(sch, symbols, sheet_path="/"):
    """sch: model.Schematic; symbols: resolved symbol dicts (resolve_symbol)."""
    dsu = _DSU()
    node_info = []                    # node id -> (kind, payload)
    at_point = {}                     # geom.key -> [node ids]

    def node(kind, payload, points=()):
        nid = dsu.add()
        node_info.append((kind, payload))
        for p in points:
            at_point.setdefault(geom.key(p), []).append(nid)
        return nid

    segments = []                     # (a, b, wire node id)
    for w in sch.wires:
        if w.kind != "wire" or len(w.pts) < 2:
            continue
        nid = node("wire", w.uuid, w.pts)
        for a, b in zip(w.pts, w.pts[1:]):
            segments.append((a, b, nid))

    pin_nodes = {}
    for sym in symbols:
        for i, pin in enumerate(sym["pins"]):
            pin_nodes[(sym["uuid"], i)] = node("pin", (sym, i), [tuple(pin["at"])])

    label_nodes = []
    for lab in sch.labels:
        if lab.kind == "directive":
            continue
        label_nodes.append((lab, node("label", lab.uuid, [lab.at])))
    for j in sch.junctions:
        node("junction", j.uuid, [j.at])
    for sheet in sch.sheets:
        for pin in sheet.pins:
            node("sheet-pin", pin.uuid, [pin.at])

    # 1) coincident connection points
    for ids in at_point.values():
        for other in ids[1:]:
            dsu.union(ids[0], other)

    # 2) points on wire interiors (T-joins); on_segment's bbox test keeps
    #    the all-pairs scan cheap at sheet sizes
    for k, ids in at_point.items():
        p = (k[0] / 10000.0, k[1] / 10000.0)
        for a, b, wid in segments:
            if geom.on_segment(p, a, b):
                dsu.union(ids[0], wid)

    # 3) names: labels and power
    by_name = {}                      # (scope, text) -> first node id
    names = {}                        # node id -> [(prio, text)]

    def name_node(nid, scope, text, prio):
        keyname = (scope, text)
        if keyname in by_name:
            dsu.union(by_name[keyname], nid)
        else:
            by_name[keyname] = nid
        names.setdefault(nid, []).append((prio, text))

    for lab, nid in label_nodes:
        if lab.kind == "global":
            name_node(nid, "global", lab.text, _PRIO["global"])
        else:
            name_node(nid, "sheet", lab.text, _PRIO[lab.kind])
    for sym in symbols:
        for i, pin in enumerate(sym["pins"]):
            nid = pin_nodes[(sym["uuid"], i)]
            if pin["type"] != "power_in":
                continue              # e.g. PWR_FLAG (power_out) names nothing
            if sym["power"]:
                name_node(nid, "global", sym["value"], _PRIO["power"])
            elif pin["hidden"] and pin["name"]:
                name_node(nid, "global", pin["name"], _PRIO["implicit-power"])

    # 4) collect components
    groups = {}
    for nid in range(len(node_info)):
        groups.setdefault(dsu.find(nid), []).append(nid)

    nets, pin_net, item_net = [], {}, {}
    for root in sorted(groups):
        members = groups[root]
        pins, items, labels = [], [], []
        for nid in members:
            kind, payload = node_info[nid]
            if kind == "pin":
                sym, i = payload
                pins.append((sym, i))
            else:
                items.append(payload)
            labels.extend(names.get(nid, []))
        if not pins and not labels:
            if not any(node_info[n][0] == "wire" for n in members):
                continue              # lone junction / sheet pin
        net_id = len(nets)
        refs = sorted(((s["ref"], s["pins"][i]["number"], s["pins"][i]["name"])
                       for s, i in pins),
                      key=lambda t: (_natural(t[0]), _natural(t[1])))
        nets.append({"id": net_id, "name": _net_name(labels, refs, sheet_path),
                     "pins": [[r, n] for r, n, _ in refs],
                     "items": sorted(i for i in items if i)})
        for sym, i in pins:
            pin_net[(sym["uuid"], i)] = net_id
        for uuid in items:
            if uuid:
                item_net[uuid] = net_id
    return Connectivity(nets, pin_net, item_net)


def _pin_names(ref, num, name, single):
    named = bool(name) and name != "~"
    if single:
        return "unconnected-(%s-%sPad%s)" % (ref, name + "-" if named else "", num)
    return "Net-(%s-%s)" % (ref, name if named else "Pad" + num)


def _net_name(labels, refs, sheet_path):
    if labels:
        prio, text = min(labels, key=lambda t: (t[0], t[1]))
        if prio in (_PRIO["local"], _PRIO["hier"]):
            return sheet_path + text
        return text
    real = [r for r in refs if not r[0].startswith("#")] or refs
    if not real:
        return ""
    single = len(real) == 1
    candidates = [_pin_names(ref, num, name, single) for ref, num, name in real]
    return min(candidates, key=lambda n: ("-Pad" in n, n))

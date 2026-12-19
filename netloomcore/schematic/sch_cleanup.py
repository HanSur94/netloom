"""Removable junk of one schematic sheet (pure: nothing is written or changed).

`find_junk` is the single source of truth for "nothing connected may be
removed". It reports four categories, each only when removal cannot change
which pins are connected (or how a net is named):

  * dangling_wires           wires with a free end whose removal leaves the
                             pin partition and net names unchanged;
  * single_use_labels        local/global labels whose text is used by no
                             other label, power symbol or hidden power pin
                             and whose net has no pin (hierarchical labels
                             are never reported);
  * stray_no_connects        no-connect markers that sit on no pin;
  * unconnected_power_symbols  power symbols none of whose pins touch a
                             wire, another pin, a label or a junction.

One pass, no cascading: what only becomes junk after another removal is not
reported. Buses are never reported. Connectivity does not model no-connects
or bus entries, so contacts are found here with the same point matching
(geom.key, geom.on_segment).
"""

from __future__ import annotations

import dataclasses

from .. import geom
from . import connectivity
from .resolve import resolve_symbol

DANGLING_WIRES = "dangling_wires"
SINGLE_USE_LABELS = "single_use_labels"
STRAY_NO_CONNECTS = "stray_no_connects"
UNCONNECTED_POWER = "unconnected_power_symbols"


def find_junk(sch, external_names=None):
    """Removable junk of one sheet -> list of plain dicts.

    external_names: net names used outside this sheet; a global label with
    such a name is not junk. Each item has uuid, category and position;
    labels add "text", power symbols "name".
    """
    external = set(external_names or ())
    symbols = [resolve_symbol(s, sch.lib_symbols.get(s.cache_key)) for s in sch.symbols]
    conn = connectivity.build(sch, symbols)
    contacts = _Contacts(sch, symbols)
    return (_dangling_wires(sch, symbols, contacts)
            + _single_use_labels(sch, symbols, conn, external)
            + _stray_no_connects(sch, contacts)
            + _unconnected_power(sch, symbols, contacts))


class _Contacts:
    """Where things touch, by geom.key."""

    def __init__(self, sch, symbols):
        self.pins = {}                    # key -> number of pins
        for sym in symbols:
            for pin in sym["pins"]:
                k = geom.key(pin["at"])
                self.pins[k] = self.pins.get(k, 0) + 1
        self.points = set()               # labels, junctions, sheet pins, bus entry ends, no-connects
        self.points.update(geom.key(lab.at) for lab in sch.labels if lab.kind != "directive")
        self.points.update(geom.key(j.at) for j in sch.junctions)
        self.points.update(geom.key(n.at) for n in sch.no_connects)
        self.points.update(geom.key(p.at) for s in sch.sheets for p in s.pins)
        for e in sch.bus_entries:
            self.points.update((geom.key(e.at), geom.key(geom.add(e.at, e.size))))
        self.wires = [w for w in sch.wires if w.kind == "wire" and len(w.pts) >= 2]

    def on_wire(self, point, skip=None):
        return any(w is not skip and any(geom.on_segment(point, a, b)
                                         for a, b in zip(w.pts, w.pts[1:]))
                   for w in self.wires)

    def touches(self, point, skip=None):
        k = geom.key(point)
        return k in self.pins or k in self.points or self.on_wire(point, skip)


def _partition_and_names(sch, symbols):
    conn = connectivity.build(sch, symbols)
    names = {frozenset((r, p) for r, p in net["pins"] if not r.startswith("#")): net["name"]
             for net in conn.nets}
    names.pop(frozenset(), None)
    return names


def _dangling_wires(sch, symbols, contacts):
    candidates = []
    for w in contacts.wires:
        ends = (w.pts[0], w.pts[-1])
        if any(not contacts.touches(p, skip=w) for p in ends):
            candidates.append(w)
    if not candidates:
        return []
    reference = _partition_and_names(sch, symbols)
    removed, out = set(), []
    for w in candidates:
        trial = removed | {w.uuid}
        rest = [x for x in sch.wires if x.uuid not in trial]
        if _partition_and_names(dataclasses.replace(sch, wires=rest), symbols) == reference:
            removed = trial
            out.append({"uuid": w.uuid, "category": DANGLING_WIRES,
                        "position": [geom.pt(p) for p in w.pts]})
    return out


def _single_use_labels(sch, symbols, conn, external):
    used = {}                             # text -> number of name uses
    for lab in sch.labels:
        if lab.kind != "directive":
            used[lab.text] = used.get(lab.text, 0) + 1
    for sym in symbols:
        if sym["power"]:
            used[sym["value"]] = used.get(sym["value"], 0) + 1
        for pin in sym["pins"]:
            if pin["hidden"] and pin["type"] == "power_in" and pin["name"]:
                used[pin["name"]] = used.get(pin["name"], 0) + 1
    sheet_pins = {p.uuid for s in sch.sheets for p in s.pins}
    nets = {net["id"]: net for net in conn.nets}
    out = []
    for lab in sch.labels:
        if lab.kind not in ("local", "global") or used[lab.text] != 1:
            continue
        if lab.kind == "global" and lab.text in external:
            continue
        net = nets.get(conn.item_net.get(lab.uuid))
        if net and (net["pins"] or sheet_pins & set(net["items"])):
            continue
        out.append({"uuid": lab.uuid, "category": SINGLE_USE_LABELS,
                    "position": geom.pt(lab.at), "text": lab.text})
    return out


def _stray_no_connects(sch, contacts):
    return [{"uuid": n.uuid, "category": STRAY_NO_CONNECTS, "position": geom.pt(n.at)}
            for n in sch.no_connects if geom.key(n.at) not in contacts.pins]


def _unconnected_power(sch, symbols, contacts):
    out = []
    for sym in symbols:
        if not sym["power"]:
            continue
        own = {}
        for pin in sym["pins"]:
            k = geom.key(pin["at"])
            own[k] = own.get(k, 0) + 1
        free = all(contacts.pins[k] == n and k not in contacts.points
                   and not contacts.on_wire(_unkey(k)) for k, n in own.items())
        if free:
            out.append({"uuid": sym["uuid"], "category": UNCONNECTED_POWER,
                        "position": sym["at"], "name": sym["value"]})
    return out


def _unkey(k):
    return (k[0] / 10000.0, k[1] / 10000.0)


def plan_wire_merges(sch):
    """Collinear wire pieces that can be joined into one -> list of plain dicts.

    Two pieces join at a shared endpoint only if they continue in a straight
    line and nothing else touches that point (no third wire, pin, label,
    junction, no-connect, sheet pin or bus entry); chains join into one wire.
    Each entry has uuid (the piece first in sheet order, which survives),
    removed (the other uuids, in sheet order) and start/end (the outer ends
    of the run, ordered by geom.key). Entries follow the sheet order of their
    survivors. The sheet is not modified.
    """
    symbols = [resolve_symbol(s, sch.lib_symbols.get(s.cache_key)) for s in sch.symbols]
    contacts = _Contacts(sch, symbols)
    wires = contacts.wires
    parent = list(range(len(wires)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ends = {}                             # key -> indexes of wires ending there
    for i, w in enumerate(wires):
        for p in (w.pts[0], w.pts[-1]):
            ends.setdefault(geom.key(p), []).append(i)
    for k, idx in ends.items():
        if len(idx) != 2 or idx[0] == idx[1]:
            continue
        a, b = wires[idx[0]], wires[idx[1]]
        p = _unkey(k)
        if len(a.pts) != 2 or len(b.pts) != 2 or k in contacts.pins or k in contacts.points:
            continue
        if any(i not in idx and any(geom.on_segment(p, s, e) for s, e in zip(w.pts, w.pts[1:]))
               for i, w in enumerate(wires)):
            continue
        if _straight_through(a, b, k):
            parent[find(idx[1])] = find(idx[0])

    runs = {}
    for i in range(len(wires)):
        runs.setdefault(find(i), []).append(i)
    out = []
    for members in sorted(runs.values(), key=min):
        if len(members) < 2:
            continue
        count = {}
        for i in members:
            for p in wires[i].pts:
                count[geom.key(p)] = count.get(geom.key(p), 0) + 1
        outer = sorted(k for k, n in count.items() if n == 1)
        out.append({"uuid": wires[members[0]].uuid,
                    "removed": [wires[i].uuid for i in members[1:]],
                    "start": geom.pt(_unkey(outer[0])), "end": geom.pt(_unkey(outer[-1]))})
    return out


def _straight_through(a, b, k):
    """True if wires a and b, both ending at key k, continue in a line."""
    far_a = [p for p in a.pts if geom.key(p) != k]
    far_b = [p for p in b.pts if geom.key(p) != k]
    if len(far_a) != 1 or len(far_b) != 1:
        return False
    u, v = geom.sub(_unkey(k), far_a[0]), geom.sub(far_b[0], _unkey(k))
    cross = u[0] * v[1] - u[1] * v[0]
    dot = u[0] * v[0] + u[1] * v[1]
    return dot > 0 and abs(cross) <= 1e-6 * dot

"""Net-aware schematic edit ops.

The plain ops (add-wire, add-label, ...) work on points. The ops here work on
what the points mean: a pin by name (R1.2), a net by name, a part with what
hangs on it. Each one reads the sheet's connectivity, plans a list of the
model's primitive ops, checks the plan on a throwaway copy (which pins share a
net afterwards) and only then runs it as ONE model edit: one ghost, one undo
step. A plan that would connect or split something it should not is refused
and nothing is written.

    add-no-connect   {at}                       marker on a free pin / wire end
    rename-net       {from, to}                 labels and power symbols of a net
    connect-pins     {a, b}                     wire when near, labels when far
    disconnect-pin   {pin}                      take one pin off its net
    insert-series    {net_at, ref_value}        cut a wire, put a 2-pin part in
    delete-part      {ref, with_helpers, rejoin}
    swap-symbol      {ref, lib_id}              pin-compatible symbol, same wiring
    cleanup-dangling {}                         dangling wires, unused labels
"""

import copy
import math
import re

import sch_model
from netloomcore import library
from netloomcore.schematic import document

ks = sch_model.ks

OPS = ("add-no-connect", "rename-net", "connect-pins", "disconnect-pin",
       "insert-series", "delete-part", "swap-symbol", "cleanup-dangling")
WIRE_MAX = 25.4                 # connect-pins: pins farther apart get labels, not a wire
PASSIVE = re.compile(r"(R|C|L|FB)\d+")
SERIES_LIBS = {"R": "Device:R", "C": "Device:C", "L": "Device:L", "D": "Device:D",
               "FB": "Device:FerriteBead"}
_SERIES_RE = re.compile(r"\s*(?:(FB|[RCLD])\s*[:= ]\s*)?(\S.*?)\s*", re.I)


def _k(point):
    return (round(float(point[0]), 2), round(float(point[1]), 2))


def _fmt(point):
    return "(%g, %g)" % (point[0], point[1])


def _on(p, a, b, strict=False):
    """p on the segment a-b (strict: not at an end)."""
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    if abs(cross) > 1e-6:
        return False
    if not (min(a[0], b[0]) - 1e-6 <= p[0] <= max(a[0], b[0]) + 1e-6
            and min(a[1], b[1]) - 1e-6 <= p[1] <= max(a[1], b[1]) + 1e-6):
        return False
    return not strict or (p != a and p != b)


class Sheet:
    """One schematic's items and nets, as the document builder connects them."""

    def __init__(self, model):
        doc = document.build(document.loader.load_text(model.dumps(), model.path))
        self.symbols = doc["symbols"]
        self.names = {n["id"]: n["name"] for n in doc["nets"]}
        self.pins = [{"ref": sym["ref"], "number": str(pin["number"]),
                      "name": pin.get("name") or "", "at": _k(pin["at"]),
                      "net": pin.get("net"), "sym": sym}
                     for sym in self.symbols for pin in sym.get("pins") or []]
        self.wires = [{"uuid": w["uuid"], "a": _k(w["pts"][0]), "b": _k(w["pts"][-1]),
                       "net": w.get("net")} for w in doc["wires"]]
        self.labels = [{"uuid": lb["uuid"], "text": lb["text"], "at": _k(lb["at"]),
                        "net": lb.get("net")} for lb in doc["labels"]]
        self.ncs = [{"uuid": n["uuid"], "at": _k(n["at"])} for n in doc["no_connects"]]
        self.junctions = [_k(j["at"]) for j in doc["junctions"]]

    # ---- lookups --------------------------------------------------------- #

    def pin(self, text, arg):
        ref, number = text.split(".", 1)
        for pin in self.pins:
            if pin["ref"] == ref and pin["number"] == number:
                return pin
        raise ValueError("%s: no pin %s on this sheet" % (arg, text))

    def at(self, point, wires=None):
        """everything that touches a point."""
        wires = self.wires if wires is None else wires
        return {"pins": [p for p in self.pins if p["at"] == point],
                "ends": [w for w in wires if point in (w["a"], w["b"])],
                "through": [w for w in wires if _on(point, w["a"], w["b"], strict=True)],
                "labels": [lb for lb in self.labels if lb["at"] == point],
                "ncs": [n for n in self.ncs if n["at"] == point],
                "junction": point in self.junctions}

    def connected(self, pin):
        here = self.at(pin["at"])
        return bool(len(here["pins"]) > 1 or here["ends"] or here["through"] or here["labels"])

    def net_pins(self, net):
        """(ref, number) of every pin on a net id."""
        return {(p["ref"], p["number"]) for p in self.pins
                if net is not None and p["net"] == net}

    def mates(self, pin):
        """(ref, number) of the pins connected to this one, itself included."""
        if not self.connected(pin):
            return {(pin["ref"], pin["number"])}
        return self.net_pins(pin["net"]) | {(pin["ref"], pin["number"])}

    def membership(self):
        """the sheet's connectivity: which pins share a net."""
        return {frozenset(self.mates(p)) for p in self.pins}

    def net_name(self, pin):
        """(name, 'power' | 'label') of the pin's net when something names it."""
        if not self.connected(pin):
            return None
        for other in self.pins:
            if other["net"] == pin["net"] and other["sym"].get("power") \
                    and other["sym"]["value"] not in sch_model.FLAG_NAMES:
                return other["sym"]["value"], "power"
        for label in self.labels:
            if label["net"] == pin["net"]:
                return label["text"], "label"
        return None

    def by_ref(self, ref):
        return [s for s in self.symbols if s["ref"] == ref]

    def next_ref(self, prefix):
        used = {s["ref"] for s in self.symbols}
        n = 1
        while "%s%d" % (prefix, n) in used:
            n += 1
        return "%s%d" % (prefix, n)


def _sim(model, ops, libs=()):
    """the sheet as it would be after `ops`; nothing is written."""
    scratch = sch_model.SchModel.load(model.path)
    with scratch.dry():
        for lib in libs:
            scratch.add_lib_symbol(copy.deepcopy(lib))
        scratch.edit("check", copy.deepcopy(ops))
    return Sheet(scratch)


def _name(pin):
    return "%s.%s" % (pin["ref"], pin["number"])


def _wire(a, b):
    return {"kind": "wire", "points": [[a[0], a[1]], [b[0], b[1]]]}


def _label(text, at):
    return {"kind": "label", "label_kind": "local", "shape": None, "text": text,
            "at": [at[0], at[1], 0.0]}


def _symbol(lib_id, lib_symbol, at, rot, reference, value, fields=None):
    spec = {"kind": "symbol", "lib_id": lib_id, "at": [at[0], at[1], float(rot)],
            "reference": reference, "value": value,
            "properties": {"Reference": reference, "Value": value},
            "pins": sch_model.pin_numbers(lib_symbol), "unit": 1}
    if fields:
        spec["fields"] = fields
    return spec


# ---- the ops: each returns (primitive ops, lib symbols they need) ---------- #

def add_no_connect(model, sheet, args):
    point = _k(args["at"])
    here = sheet.at(point)
    if here["ncs"]:
        raise ValueError("at: %s already has a no-connect marker" % _fmt(point))
    wired = here["ends"] or here["through"]
    free_pin = len(here["pins"]) == 1 and not wired and not here["labels"]
    free_end = (not here["pins"] and len(here["ends"]) == 1 and not here["through"]
                and not here["labels"])
    if not (free_pin or free_end):
        raise ValueError("at: %s is not the end of an unconnected pin or a free "
                         "wire end" % _fmt(point))
    return [{"kind": "add-noconnects",
             "noconnects": [{"kind": "no_connect", "at": [point[0], point[1]]}]}], []


def _net_key(name):
    return str(name).lstrip("/")


def rename_net(model, sheet, args):
    old, new = args["from"], args["to"]
    nets = [nid for nid, name in sheet.names.items() if _net_key(name) == _net_key(old)]
    if not nets:
        raise ValueError("from: no net named %s on this sheet" % old)
    if _net_key(old) == _net_key(new):
        raise ValueError("to: the net is already named %s" % new)
    if any(_net_key(name) == _net_key(new) for name in sheet.names.values()):
        raise ValueError("to: a net %s already exists; renaming would join the "
                         "two nets" % new)
    ops, seen = [], set()
    for label in sheet.labels:
        if label["net"] in nets and _net_key(label["text"]) == _net_key(old):
            ops.append({"kind": "set-label-text", "uuid": label["uuid"], "text": new})
    for pin in sheet.pins:
        sym = pin["sym"]
        if (pin["net"] in nets and sym.get("power") and sym["uuid"] not in seen
                and _net_key(sym["value"]) == _net_key(old)):
            seen.add(sym["uuid"])
            ops.append({"kind": "set-symbol-field", "uuid": sym["uuid"],
                        "name": "Value", "value": new})
    if not ops:
        raise ValueError("from: net %s has no label or power symbol to rename (it "
                         "is named after its pins); add a label instead" % old)
    before = sheet.membership()
    if _sim(model, ops).membership() != before:
        raise ValueError("to: renaming %s to %s would change which pins are "
                         "connected" % (old, new))
    return ops, []


def _routes(a, b):
    if a[0] == b[0] or a[1] == b[1]:
        return [[_wire(a, b)]]
    return [[_wire(a, c), _wire(c, b)] for c in ((b[0], a[1]), (a[0], b[1]))]


def connect_pins(model, sheet, args):
    pa, pb = sheet.pin(args["a"], "a"), sheet.pin(args["b"], "b")
    if pa is pb:
        raise ValueError("b: %s is the same pin as a" % args["b"])
    want = sheet.mates(pa) | sheet.mates(pb)
    if (pb["ref"], pb["number"]) in sheet.mates(pa):
        raise ValueError("b: %s and %s are already on one net" % (args["a"], args["b"]))
    na, nb = sheet.net_name(pa), sheet.net_name(pb)
    if na and nb and _net_key(na[0]) != _net_key(nb[0]):
        raise ValueError("b: %s is on net %s and %s on net %s; joining two named "
                         "nets is a rename-net" % (args["a"], na[0], args["b"], nb[0]))

    known = {(p["ref"], p["number"]) for p in sheet.pins}

    def good(ops, libs=()):
        after = _sim(model, ops, libs)      # a new power symbol's own pin does not count
        return after.mates(after.pin(args["a"], "a")) & known == want

    if math.dist(pa["at"], pb["at"]) <= WIRE_MAX:
        for wires in _routes(pa["at"], pb["at"]):
            ops = [{"kind": "add-wires", "wires": wires}]
            if good(ops):
                return ops, []
    named = na or nb
    if named and named[1] == "power":
        target = pb if na else pa           # the pin that is not on the rail yet
        lib = sch_model.power_lib_symbol(named[0], model.project)
        spec = _symbol("power:%s" % named[0], lib, target["at"], 0.0,
                       model.next_reference("#PWR"), named[0],
                       sch_model.power_fields(lib, list(target["at"]), 0.0))
        ops, libs = [{"kind": "add-symbols", "symbols": [spec]}], [lib]
    else:
        if named:
            text, ends = named[0], [pb if na else pa]
        else:
            text, n = "%s_%s" % (pa["ref"], pa["number"]), 1
            taken = {_net_key(name) for name in sheet.names.values()}
            while text in taken:
                n += 1
                text = "%s_%s_%d" % (pa["ref"], pa["number"], n)
            ends = [pa, pb]
        ops, libs = [{"kind": "add-labels",
                      "labels": [_label(text, p["at"]) for p in ends]}], []
    if not good(ops, libs):
        raise ValueError("b: no wire or label joins %s and %s without touching "
                         "another net; wire them by hand" % (args["a"], args["b"]))
    return ops, libs


def disconnect_pin(model, sheet, args):
    pin = sheet.pin(args["pin"], "pin")
    if not sheet.connected(pin):
        raise ValueError("pin: %s is not connected to anything" % args["pin"])
    here = sheet.at(pin["at"])
    delete, adds = [lb["uuid"] for lb in here["labels"]], []
    for other in here["pins"]:
        if other is pin:
            continue
        if not other["sym"].get("power"):
            raise ValueError("pin: %s touches %s directly; move one of the parts"
                             % (args["pin"], _name(other)))
        delete.append(other["sym"]["uuid"])
    if here["through"]:
        raise ValueError("pin: a wire runs through %s; rewire it first" % args["pin"])
    for wire in here["ends"]:
        near, cur, gone = pin["at"], wire, set()
        while True:
            gone.add(cur["uuid"])
            far = cur["b"] if cur["a"] == near else cur["a"]
            inside = [p["at"] for p in sheet.pins if _on(p["at"], near, far, strict=True)]
            inside += [end for w in sheet.wires if w["uuid"] not in gone
                       for end in (w["a"], w["b"]) if _on(end, near, far, strict=True)]
            inside += [lb["at"] for lb in sheet.labels if _on(lb["at"], near, far, strict=True)]
            delete.append(cur["uuid"])
            if inside:                      # keep the part of the wire others hang on
                adds.append(_wire(min(inside, key=lambda p: math.dist(p, near)), far))
                break
            there = sheet.at(far)
            more = [w for w in there["ends"] if w["uuid"] not in gone]
            if (there["pins"] or there["labels"] or there["ncs"] or there["through"]
                    or len(more) != 1):
                break
            near, cur = far, more[0]        # a bare corner: the stub goes on
    ops = [{"kind": "delete", "uuids": delete}]
    if adds:
        ops.append({"kind": "add-wires", "wires": adds})
    removed = {(o["ref"], o["number"]) for o in here["pins"] if o is not pin}
    rest = sheet.mates(pin) - {(pin["ref"], pin["number"])} - removed
    after = _sim(model, ops)
    if len(after.mates(after.pin(args["pin"], "pin"))) != 1:
        raise ValueError("pin: %s is still connected after removing what is on "
                         "it; rewire it by hand" % args["pin"])
    groups = {frozenset(g) for g in after.membership() if g & rest}
    if len(groups) > 1:
        raise ValueError("pin: the net passes through %s; taking it off would "
                         "split the net - rewire first" % args["pin"])
    return ops, []


def series_part(text):
    """'10k', 'R 10k', 'C=100n', 'FB:600R' -> (prefix, value)."""
    found = _SERIES_RE.fullmatch(text or "")
    if not found or not found.group(2):
        raise ValueError("ref_value: give a value, optionally with the part "
                         "letter in front (10k, 'C 100n', 'L 10u')")
    prefix, value = found.group(1), found.group(2)
    if not prefix:
        if re.fullmatch(r"[\d.]+\s*[pnuµm]?[Hh]", value):
            prefix = "L"
        elif re.fullmatch(r"[\d.]+\s*[pnuµm]?[Ff]?", value) and re.search(r"[pnuµFf]", value):
            prefix = "C"
        else:
            prefix = "R"
    return prefix.upper(), value


def insert_series(model, sheet, args):
    prefix, value = series_part(args["ref_value"])
    point = _k(sch_model.snap(args["net_at"]))
    wire = next((w for w in sheet.wires if _on(point, w["a"], w["b"])), None)
    if wire is None:
        raise ValueError("net_at: no wire at %s" % _fmt(point))
    a, b = wire["a"], wire["b"]
    if a[0] != b[0] and a[1] != b[1]:
        raise ValueError("net_at: the wire at %s is diagonal" % _fmt(point))
    lib_id = SERIES_LIBS[prefix]
    lib = library.find_symbol(lib_id, model.project)
    if lib is None:
        raise ValueError("ref_value: symbol %s not found in the libraries" % lib_id)
    reference = sheet.next_ref(prefix)
    whole = sheet.net_pins(wire["net"])
    need = 0.0
    for rot in (0.0, 90.0):
        spec = _symbol(lib_id, lib, point, rot, reference, value)
        placed = _sim(model, [{"kind": "add-symbols", "symbols": [spec]}], [lib])
        ends = sorted((p["at"] for p in placed.pins if p["ref"] == reference),
                      key=lambda p: math.dist(p, a))
        if len(ends) != 2:
            raise ValueError("ref_value: %s is not a 2-pin part" % lib_id)
        need = math.dist(ends[0], ends[1])
        if not all(_on(p, a, b) for p in ends):
            continue
        wires = [_wire(s, e) for s, e in ((a, ends[0]), (ends[1], b)) if s != e]
        ops = [{"kind": "delete", "uuids": [wire["uuid"]]},
               {"kind": "add-symbols", "symbols": [spec]}]
        if wires:
            ops.append({"kind": "add-wires", "wires": wires})
        after = _sim(model, ops, [lib])
        one = after.mates(after.pin(reference + ".1", "ref_value"))
        two = after.mates(after.pin(reference + ".2", "ref_value"))
        new = {(reference, "1"), (reference, "2")}
        if one & two or (one | two) - new != whole:
            raise ValueError("net_at: the net at %s is still joined around the "
                             "new part (a loop), so it would not be in series"
                             % _fmt(point))
        return ops, [lib]
    raise ValueError("net_at: the wire segment at %s is too short or not along "
                     "the part (it needs %.2f mm of straight wire)" % (_fmt(point), need))


def delete_part(model, sheet, args):
    ref = args["ref"]
    units = sheet.by_ref(ref)
    if not units:
        raise ValueError("ref: no part %s on this sheet" % ref)
    if any(s.get("power") for s in units):
        raise ValueError("ref: %s is a power symbol; remove it with delete-items" % ref)
    pins = [p for p in sheet.pins if p["ref"] == ref]
    live = [p for p in pins if sheet.connected(p)]
    delete, ops = [s["uuid"] for s in units], []
    if args["with_helpers"]:
        nets = {p["net"] for p in live}
        two_pin = {r for r in {p["ref"] for p in sheet.pins}
                   if PASSIVE.fullmatch(r) and r != ref
                   and len([p for p in sheet.pins if p["ref"] == r]) == 2}
        # a net only the part and passives are on: what hangs there serves the part
        private = {n for n in nets
                   if all(r == ref or r in two_pin for r, _num in sheet.net_pins(n))}
        for helper in sorted(two_pin):
            on = [p["net"] for p in sheet.pins if p["ref"] == helper and sheet.connected(p)]
            if on and set(on) <= nets and set(on) & private:
                delete += [s["uuid"] for s in sheet.by_ref(helper)]
    ops.append({"kind": "delete", "uuids": delete})
    if args["rejoin"]:
        if len(pins) != 2 or len(live) != 2:
            raise ValueError("rejoin: %s is not a 2-pin part with both pins "
                             "connected" % ref)
        ops.append({"kind": "add-wires", "wires": [_wire(pins[0]["at"], pins[1]["at"])]})
        gone = {(p["ref"], p["number"]) for p in sheet.pins
                if p["sym"]["uuid"] in delete}
        sides = [sheet.mates(p) - gone for p in pins]
        after = _sim(model, ops)
        joined = [g for g in after.membership() if g & (sides[0] | sides[1])]
        if sides[0] and sides[1] and len(joined) != 1:
            raise ValueError("rejoin: a wire between the pads of %s does not join "
                             "its two nets; wire them by hand" % ref)
    return ops, []


def lib_pins(lib_symbol):
    """{(number, name)} of a lib_symbols entry."""
    out = set()
    for kid in sch_model._walk(lib_symbol):
        if kid.head != "pin":
            continue
        vals = []
        for field in ("number", "name"):
            node = ks.child(kid, field)
            atoms = [a.text for a in (node[1:] if node else []) if isinstance(a, ks.Atom)]
            vals.append(atoms[0] if atoms else "")
        out.add(tuple(vals))
    return out


def swap_symbol(model, sheet, args):
    ref, lib_id = args["ref"], args["lib_id"]
    units = sheet.by_ref(ref)
    if not units:
        raise ValueError("ref: no part %s on this sheet" % ref)
    if any(s.get("power") for s in units):
        raise ValueError("ref: %s is a power symbol" % ref)
    old_id = units[0]["lib_id"]
    if old_id == lib_id:
        raise ValueError("lib_id: %s already uses %s" % (ref, lib_id))
    new = library.find_symbol(lib_id, model.project)
    if new is None:
        raise ValueError("lib_id: symbol %s not found in the libraries" % lib_id)
    old = model._lib_entry(old_id)
    if old is None:
        raise ValueError("ref: the symbol of %s (%s) is not in the sheet's "
                         "library cache" % (ref, old_id))
    have, want = lib_pins(old), lib_pins(new)
    if have != want:
        def show(pins):
            return ", ".join("%s%s" % (n, (" " + name) if name not in ("", "~") else "")
                             for n, name in sorted(pins)) or "none"
        raise ValueError("lib_id: the pins differ - only on %s: %s; only on %s: %s"
                         % (old_id, show(have - want), lib_id, show(want - have)))
    ops = []
    for sym in units:
        node = ks.parse(ks.dumps(model.find(sym["uuid"])))
        ks.child(node, "lib_id")[1] = ks.atom(lib_id, quoted=True)
        stale = ks.child(node, "lib_name")
        if stale is not None:
            node.remove(stale)
        ops.append({"kind": "replace", "uuid": sym["uuid"], "sexpr": ks.dumps(node)})
    if _sim(model, ops, [new]).membership() != sheet.membership():
        raise ValueError("lib_id: the pins of %s sit at other places than those of "
                         "%s, so the wiring would not follow" % (lib_id, old_id))
    return ops, [new]


def cleanup_dangling(model, sheet, args):
    """Dangling wires, labels used once and stray no-connects, found by the
    finder the editor's review list uses (view_cleanup). Passes repeat until
    nothing new turns up: a wire held only by a stray no-connect goes in the
    next pass. A power symbol is a part with a pin and this op never deletes
    parts, so unconnected power symbols stay with the review list."""
    import view_cleanup
    skip = view_cleanup.sch_cleanup.UNCONNECTED_POWER
    gone = []
    scratch = sch_model.SchModel.load(model.path)
    with scratch.dry():
        for _ in range(8):
            more = [item["uuid"] for item in view_cleanup.junk(scratch)
                    if item["category"] != skip and item["uuid"] not in gone]
            if not more:
                break
            scratch.edit("check", [{"kind": "delete", "uuids": list(more)}])
            gone += more
    if not gone:
        raise ValueError("nothing to clean up: no dangling wire and no unused label")
    ops = [{"kind": "delete", "uuids": gone}]
    if _sim(model, ops).membership() != sheet.membership():
        raise ValueError("cleanup would change which pins are connected; nothing done")
    return ops, []


PLANNERS = {"add-no-connect": add_no_connect, "rename-net": rename_net,
            "connect-pins": connect_pins, "disconnect-pin": disconnect_pin,
            "insert-series": insert_series, "delete-part": delete_part,
            "swap-symbol": swap_symbol, "cleanup-dangling": cleanup_dangling}


def run(model, op, args):
    """plan, check and apply one net-aware op as a single model edit."""
    ops, libs = PLANNERS[op](model, Sheet(model), args)
    for lib in libs:
        model.add_lib_symbol(lib)
    return model.edit(op, ops)

"""board_sync - Update PCB from Schematic, the way pcbnew's netlist updater does.

The schematic side comes from kicad-cli's own netlist export (components with
their footprint, fields, flags and sheet path; nets with their pins), so net
names, hierarchy and excluded symbols are exactly eeschema's. The board side
is a PcbModel; the update is one ledger entry of exact-text ops (replace /
add-items / delete, plus set-nets on boards that still declare net codes), so
undo restores the board byte for byte.

Per symbol on the board (matched by its symbol path, else by reference):
  * footprint added from the library when missing, placed in a row below
    the board outline;
  * footprint swapped for the library one when the symbol names another
    (position, side, angle and lock kept; only the library nickname
    missing counts as the same footprint);
  * reference, value, every symbol field (as hidden properties), DNP and
    exclude-from-BOM, and the path / sheetname / sheetfile link updated;
  * pad nets, pin functions and pin types set from the netlist;
and footprints no symbol claims are removed (not locked or board-only ones).
Tracks, vias and zones of a net follow when all of its pads moved to one new
net (a rename). kicad-cli's schematic-parity DRC is the oracle in the tests.
"""

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid as _uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import common  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
import view_bulk  # noqa: E402
from netloomcore import footprints as fplib  # noqa: E402

STD_FIELDS = ("Reference", "Value", "Footprint")
COPPER_HEADS = ("segment", "arc", "via", "zone")
ITEM_KIDS = ("property", "fp_text", "fp_text_box", "fp_line", "fp_rect", "fp_circle",
             "fp_arc", "fp_poly", "fp_curve", "pad", "zone", "group", "dimension")
ATTR_ORDER = ("smd", "through_hole", "board_only", "exclude_from_pos_files",
              "exclude_from_bom", "allow_missing_courtyard", "allow_soldermask_bridges", "dnp")
ROW_GAP = 2.0                    # mm between new footprints
BELOW_BOARD = 8.0                # mm from the board's lower edge to the first row


class SyncError(ValueError):
    pass


# ---- schematic side: kicad-cli's netlist ----------------------------------- #

def _text_after(node, skip=1):
    """Quoted / bare atoms of a node after `skip` leading items."""
    return [a.text for a in node[skip:] if isinstance(a, ks.Atom)]


def _named(node):
    """(field (name "X") "value") / (property (name "X") (value "Y")) -> (X, value)."""
    name = ks.value(node, "name") or ""
    val = ks.value(node, "value")
    if val is None:
        rest = _text_after(node)
        val = rest[0] if rest else ""
    return ks.unescape(name), ks.unescape(val)


def parse_netlist(text):
    root = ks.parse(text)
    comps = []
    for c in ks.children(ks.child(root, "components") or ks.Node([]), "comp"):
        fields = {}
        for f in ks.children(ks.child(c, "fields") or ks.Node([]), "field"):
            name, val = _named(f)
            fields[name] = val
        props = {}
        for p in ks.children(c, "property"):
            name, val = _named(p)
            props[name] = val
        sheet = ks.child(c, "sheetpath")
        lib = ks.child(c, "libsource")
        stamps = []
        for t in ks.children(c, "tstamps"):
            for a in _text_after(t):
                stamps.extend(a.split())
        comps.append({
            "ref": ks.unescape(ks.value(c, "ref") or ""),
            "value": ks.unescape(ks.value(c, "value") or ""),
            "footprint": ks.unescape(ks.value(c, "footprint") or ""),
            "fields": fields, "props": props,
            "sheet_names": ks.unescape(ks.value(sheet, "names") or "/") if sheet else "/",
            "sheet_stamps": ks.unescape(ks.value(sheet, "tstamps") or "/") if sheet else "/",
            "stamps": stamps,
            "lib": (ks.unescape(ks.value(lib, "lib") or ""), ks.unescape(ks.value(lib, "part") or "")) if lib else ("", ""),
        })
    pins = {}
    for lp in ks.children(ks.child(root, "libparts") or ks.Node([]), "libpart"):
        key = (ks.unescape(ks.value(lp, "lib") or ""), ks.unescape(ks.value(lp, "part") or ""))
        pins[key] = {ks.unescape(ks.value(p, "num") or ""): (ks.unescape(ks.value(p, "name") or ""),
                                                            ks.unescape(ks.value(p, "type") or ""))
                     for p in ks.children(ks.child(lp, "pins") or ks.Node([]), "pin")}
    nets = []
    for n in ks.children(ks.child(root, "nets") or ks.Node([]), "net"):
        nodes = [(ks.unescape(ks.value(x, "ref") or ""), ks.unescape(ks.value(x, "pin") or ""),
                  ks.unescape(ks.value(x, "pinfunction") or ""), ks.unescape(ks.value(x, "pintype") or ""))
                 for x in ks.children(n, "node")]
        nets.append({"name": ks.unescape(ks.value(n, "name") or ""), "nodes": nodes})
    return {"components": comps, "pins": pins, "nets": nets}


def read_netlist(sch_path, cli=None):
    """kicad-cli sch export netlist (kicadsexpr) -> parse_netlist()."""
    try:
        kcli = cli or common.kicad_cli(None)
    except SystemExit:                          # common.find_tool exits when missing
        kcli = None
    if not kcli:
        raise SyncError("kicad-cli not found: Update PCB needs KiCad's netlist export")
    tmp = tempfile.mkdtemp(prefix="netloom-sync-")
    out = os.path.join(tmp, "board.net")
    try:
        run = subprocess.run([kcli, "sch", "export", "netlist", "--format", "kicadsexpr", "-o", out, sch_path],
                             capture_output=True, text=True, timeout=120)
        if run.returncode != 0 or not os.path.isfile(out):
            raise SyncError("netlist export failed: %s" % (run.stderr or run.stdout or "no output").strip()[:300])
        with open(out, encoding="utf-8") as fh:
            return parse_netlist(fh.read())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def schematic_for(board_path):
    """The root schematic of the board's project: <stem>.kicad_sch beside it."""
    stem = os.path.splitext(board_path)[0]
    sch = stem + ".kicad_sch"
    if not os.path.isfile(sch):
        raise SyncError("no schematic %s next to the board" % os.path.basename(sch))
    return sch


# ---- footprint node helpers -------------------------------------------------- #

def _node(head, *kids):
    return ks.Node([ks.atom(head)] + list(kids))


def _q(text):
    return ks.atom(text, quoted=True)


def _new_uuid():
    return str(_uuid.uuid4())


def _prop(fp, name):
    for p in ks.children(fp, "property"):
        if len(p) > 1 and isinstance(p[1], ks.Atom) and ks.unescape(p[1].text) == name:
            return p
    return None


def _prop_value(fp, name):
    p = _prop(fp, name)
    return ks.unescape(p[2].text) if p is not None and len(p) > 2 and isinstance(p[2], ks.Atom) else None


def _set_prop_value(p, value):
    p[2] = _q(value)


def _back(fp):
    return (ks.value(fp, "layer") or "F.Cu").startswith("B.")


def _field_prop(name, value, back):
    """A synced symbol field: hidden, on the Fab layer, at the origin
    (pcbnew's own layout for fields it copies onto a footprint)."""
    return _node("property", _q(name), _q(value),
                 _node("at", ks.atom(0), ks.atom(0), ks.atom(0)),
                 _node("layer", _q("B.Fab" if back else "F.Fab")),
                 _node("hide", ks.atom("yes")),
                 _node("uuid", _q(_new_uuid())),
                 _node("effects", _node("font", _node("size", ks.atom(1.27), ks.atom(1.27)))))


def _insert_after_props(fp, node):
    """Insert after the last property (or after tags / descr / at)."""
    idx = None
    for i, kid in enumerate(fp):
        if isinstance(kid, ks.Node) and kid.head in ("at", "descr", "tags", "property"):
            idx = i
    fp.insert((idx if idx is not None else 1) + 1, node)


def _set_link(fp, head, value):
    """(path ...), (sheetname ...), (sheetfile ...) — kept in that order
    right after the properties."""
    node = ks.child(fp, head)
    if node is not None:
        if ks.unescape(node[1].text) == value:
            return False
        node[1] = _q(value)
        return True
    order = ("path", "sheetname", "sheetfile")
    prev = [ks.child(fp, h) for h in order[:order.index(head)]]
    prev = [p for p in prev if p is not None]
    if prev:
        fp.insert(fp.index(prev[-1]) + 1, _node(head, _q(value)))
    else:
        idx = max((i for i, k in enumerate(fp) if isinstance(k, ks.Node) and k.head == "property"),
                  default=None)
        if idx is None:
            _insert_after_props(fp, _node(head, _q(value)))
        else:
            fp.insert(idx + 1, _node(head, _q(value)))
    return True


def _set_attrs(fp, dnp, no_bom):
    """Sync the dnp / exclude_from_bom attributes; True when changed."""
    attr = ks.child(fp, "attr")
    have = [a.text for a in (attr[1:] if attr is not None else []) if isinstance(a, ks.Atom)]
    want = [t for t in have if t not in ("dnp", "exclude_from_bom")]
    if no_bom:
        want.append("exclude_from_bom")
    if dnp:
        want.append("dnp")
    want.sort(key=lambda t: ATTR_ORDER.index(t) if t in ATTR_ORDER else len(ATTR_ORDER))
    if want == have:
        return False
    if attr is None:
        attr = _node("attr")
        sheetfile = ks.child(fp, "sheetfile") or ks.child(fp, "sheetname") or ks.child(fp, "path")
        if sheetfile is not None:
            fp.insert(fp.index(sheetfile) + 1, attr)
        else:
            _insert_after_props(fp, attr)
    del attr[1:]
    attr.extend(ks.atom(t) for t in want)
    return True


def _pad_number(pad):
    return ks.unescape(pad[1].text) if len(pad) > 1 and isinstance(pad[1], ks.Atom) else ""


def _pad_net(pad):
    net = ks.child(pad, "net")
    if net is None:
        return ""
    atoms = [a for a in net[1:] if isinstance(a, ks.Atom)]
    quoted = [a for a in atoms if a.quoted]
    return ks.unescape(quoted[0].text) if quoted else ""


def _set_pad(pad, net_node, function, pintype):
    """Replace a pad's net / pinfunction / pintype (pcbnew's slot: where the
    net was, else just before the uuid)."""
    slot = None
    for head in ("net", "pinfunction", "pintype"):
        old = ks.child(pad, head)
        if old is not None:
            i = pad.index(old)
            slot = i if slot is None else min(slot, i)
            pad.remove(old)
    if slot is None:
        uid = ks.child(pad, "uuid")
        slot = pad.index(uid) if uid is not None else len(pad)
    new = []
    if net_node is not None:
        new.append(net_node)
        if function:
            new.append(_node("pinfunction", _q(function)))
        if pintype:
            new.append(_node("pintype", _q(pintype)))
    pad[slot:slot] = new


def _stamp_uuids(fp):
    """Give a library footprint the uuids pcbnew gives a placed one."""
    for kid in fp[1:]:
        if not isinstance(kid, ks.Node) or kid.head not in ITEM_KIDS or ks.child(kid, "uuid") is not None:
            continue
        effects = ks.child(kid, "effects")
        uid = _node("uuid", _q(_new_uuid()))
        if kid.head in ("property", "fp_text") and effects is not None:
            kid.insert(kid.index(effects), uid)
        else:
            kid.append(uid)


def _modern_fields(node):
    """Footprints written in the old format (easyeda2kicad, the part generator)
    carry `(fp_text reference "REF**" ...)` and `(fp_text value ...)`. The board
    sync names a part through its Reference property, so such a footprint kept
    "REF**" on the board. Turn the two texts into the properties KiCad itself
    would make of them."""
    for kid in list(node[1:]):
        if not (isinstance(kid, ks.Node) and kid.head == "fp_text" and len(kid) > 2
                and isinstance(kid[1], ks.Atom) and isinstance(kid[2], ks.Atom)):
            continue
        which = ks.unescape(kid[1].text).lower()
        if which not in ("reference", "value"):
            continue
        name = which.capitalize()
        if _prop(node, name) is not None:
            node.remove(kid)                       # the property is there already
            continue
        kid[0] = ks.atom("property")
        kid[1] = _q(name)
        kid[2] = _q(ks.unescape(kid[2].text))


def _placeholder_ref(fp):
    """True for a footprint whose only reference is the library placeholder in an fp_text."""
    if _prop(fp, "Reference") is not None:
        return False
    return any(isinstance(k, ks.Node) and k.head == "fp_text" and len(k) > 2
               and isinstance(k[1], ks.Atom) and isinstance(k[2], ks.Atom)
               and ks.unescape(k[1].text).lower() == "reference"
               and ks.unescape(k[2].text) == "REF**" for k in fp[1:])


def _from_library(lib_id, project, fp_uuid, at):
    node = fplib.load(lib_id, project)
    if node is None:
        return None
    for head in ("version", "generator", "generator_version"):
        while ks.child(node, head) is not None:
            node.remove(ks.child(node, head))
    _modern_fields(node)
    _stamp_uuids(node)
    layer = ks.child(node, "layer")
    if layer is None:
        layer = _node("layer", _q("F.Cu"))
        node.insert(2, layer)
    i = node.index(layer)
    node.insert(i + 1, _node("uuid", _q(fp_uuid)))
    node.insert(i + 2, _node("at", ks.atom(ks.fmt_num(at[0])), ks.atom(ks.fmt_num(at[1]))))
    return node


def _local_extent(fp):
    """Footprint-local bbox (courtyard, else pads), for placing new ones."""
    xs, ys = [], []
    for kid in fp[1:]:
        if not isinstance(kid, ks.Node):
            continue
        if kid.head.startswith("fp_") and "CrtYd" in (ks.value(kid, "layer") or ""):
            for h in ("start", "end", "center", "mid"):
                v = ks.values(kid, h)
                if len(v) >= 2:
                    xs.append(float(v[0]))
                    ys.append(float(v[1]))
            if kid.head == "fp_circle" and ks.values(kid, "center") and ks.values(kid, "end"):
                c, e = ks.values(kid, "center"), ks.values(kid, "end")
                r = math.hypot(float(e[0]) - float(c[0]), float(e[1]) - float(c[1]))
                xs += [float(c[0]) - r, float(c[0]) + r]
                ys += [float(c[1]) - r, float(c[1]) + r]
            for xy in ks.children(ks.child(kid, "pts") or ks.Node([]), "xy"):
                xs.append(float(xy[1].text))
                ys.append(float(xy[2].text))
    if not xs:
        for pad in ks.children(fp, "pad"):
            at, size = ks.values(pad, "at"), ks.values(pad, "size")
            if len(at) >= 2 and len(size) >= 2:
                r = max(float(size[0]), float(size[1])) / 2
                xs += [float(at[0]) - r, float(at[0]) + r]
                ys += [float(at[1]) - r, float(at[1]) + r]
    if not xs:
        return (-1.0, -1.0, 1.0, 1.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _board_box(tree):
    """Board outline (Edge.Cuts) bbox, else the footprints' spread."""
    xs, ys = [], []
    for node in tree[1:]:
        if isinstance(node, ks.Node) and node.head.startswith("gr_") and ks.value(node, "layer") == "Edge.Cuts":
            for h in ("start", "end", "center", "mid"):
                v = ks.values(node, h)
                if len(v) >= 2:
                    xs.append(float(v[0]))
                    ys.append(float(v[1]))
            for xy in ks.children(ks.child(node, "pts") or ks.Node([]), "xy"):
                xs.append(float(xy[1].text))
                ys.append(float(xy[2].text))
    if not xs:
        for fp in ks.children(tree, "footprint"):
            v = ks.values(fp, "at")
            xs.append(float(v[0]))
            ys.append(float(v[1]))
    if not xs:
        return (100.0, 100.0, 160.0, 140.0)
    return (min(xs), min(ys), max(xs), max(ys))


# ---- the update ------------------------------------------------------------ #

class _Nets:
    """Net references in the board's own format: KiCad 10 boards name nets
    on the items; older ones declare (net <code> "<name>") up front."""

    def __init__(self, m):
        self.legacy = m._has_declarations()
        self.decls = [d for d in ks.children(m.tree, "net")]
        self.codes = {}
        for d in self.decls:
            vals = _text_after(d)
            self.codes[ks.unescape(vals[1]) if len(vals) > 1 else ""] = int(vals[0])
        self.added = []

    def code(self, name):
        if name not in self.codes:
            self.codes[name] = max(self.codes.values(), default=0) + 1
            self.added.append(name)
        return self.codes[name]

    def pad_node(self, name):
        if not name:
            return None
        if self.legacy:
            return _node("net", ks.atom(self.code(name)), _q(name))
        return _node("net", _q(name))

    def set_item(self, node, name):
        """Point a track / via / zone at another net (both formats)."""
        net = ks.child(node, "net")
        if net is None:
            return
        if self.legacy:
            net[1:] = [ks.atom(self.code(name))]
            nn = ks.child(node, "net_name")
            if nn is not None:
                nn[1] = _q(name)
        else:
            net[1:] = [_q(name)]

    def item_name(self, node):
        net = ks.child(node, "net")
        if net is None:
            return ""
        atoms = [a for a in net[1:] if isinstance(a, ks.Atom)]
        if not atoms:
            return ""
        if atoms[0].quoted:
            return ks.unescape(atoms[0].text)
        code = int(atoms[0].text)
        return next((n for n, c in self.codes.items() if c == code), "")

    def declarations(self):
        """The (net ...) list after the update, or None when unchanged."""
        if not self.legacy or not self.added:
            return None
        return [ks.dumps(d) for d in self.decls] + [
            ks.dumps(_node("net", ks.atom(self.codes[n]), _q(n))) for n in self.added]


def _same_footprint(have, want):
    """Board lib id vs the symbol's: equal, or the board one lacks only the
    library nickname (boards written without it)."""
    if have == want:
        return True
    return ":" not in have and want.split(":", 1)[-1] == have


def plan(m, netlist, project, delete_extra=True, replace=True):
    """Compute the update -> (ops, changes, warnings). Pure: works on copies."""
    tree = m.tree
    nets = _Nets(m)
    by_pin = {}
    for net in netlist["nets"]:
        for ref, pin, function, pintype in net["nodes"]:
            by_pin[(ref, pin)] = (net["name"], function, pintype)
    comps = netlist["components"]
    changes, warnings, ops = [], [], []

    fps = [n for n in tree[1:] if isinstance(n, ks.Node) and n.head == "footprint"]
    ref_of = {id(fp): m._fp_ref(fp) for fp in fps}
    by_path = {}
    for fp in fps:
        p = ks.value(fp, "path")
        if p:
            by_path.setdefault(ks.unescape(p), fp)
    matched, claimed = [], set()
    pending = []
    for comp in comps:
        paths = [comp["sheet_stamps"] + s for s in comp["stamps"]]
        hit = next((by_path[p] for p in paths if p in by_path and id(by_path[p]) not in claimed), None)
        if hit is None:
            pending.append(comp)
            continue
        claimed.add(id(hit))
        matched.append((comp, hit))
    for comp in pending:                       # relink by reference
        hit = next((fp for fp in fps if id(fp) not in claimed and ref_of[id(fp)] == comp["ref"]), None)
        if hit is None:
            matched.append((comp, None))
        else:
            claimed.add(id(hit))
            matched.append((comp, hit))

    old_pad_nets = {}                          # (fp uuid, pad index) -> name
    new_pad_nets = {}
    for fp in fps:
        u = ks.value(fp, "uuid")
        for i, pad in enumerate(ks.children(fp, "pad")):
            old_pad_nets[(u, i)] = _pad_net(pad)

    def sync(comp, fp, label):
        """Fields, flags, link and pads of one footprint -> list of change texts."""
        notes = []
        ref, val = comp["ref"], comp["value"]
        back = _back(fp)
        rp = _prop(fp, "Reference")
        if rp is not None and _prop_value(fp, "Reference") != ref:
            notes.append("reference %s → %s" % (_prop_value(fp, "Reference"), ref))
            _set_prop_value(rp, ref)
        vp = _prop(fp, "Value")
        if vp is not None and _prop_value(fp, "Value") != val:
            notes.append("value %s → %s" % (_prop_value(fp, "Value"), val))
            _set_prop_value(vp, val)
        last = vp if vp is not None else rp
        for name, value in comp["fields"].items():
            if name in STD_FIELDS:
                continue
            p = _prop(fp, name)
            if p is None:
                p = _field_prop(name, value, back)
                fp.insert(fp.index(last) + 1 if last is not None else 2, p)
                if value:
                    notes.append("%s = %s" % (name, value))
            elif _prop_value(fp, name) != value:
                notes.append("%s %s → %s" % (name, _prop_value(fp, name) or '""', value or '""'))
                _set_prop_value(p, value)
            last = p
        filt = comp["props"].get("ki_fp_filters")
        if filt is not None:
            p = _prop(fp, "ki_fp_filters")
            if p is None:
                fp.insert(fp.index(last) + 1 if last is not None else 2,
                          _node("property", ks.atom("ki_fp_filters"), _q(filt)))
            elif _prop_value(fp, "ki_fp_filters") != filt:
                _set_prop_value(p, filt)
        path = comp["sheet_stamps"] + comp["stamps"][0] if comp["stamps"] else None
        # sheetname / sheetfile follow the link; a board from an older KiCad
        # keeps its own spelling ("Root") while the link itself holds
        linked = bool(path) and _set_link(fp, "path", path)
        for head, val in (("sheetname", comp["sheet_names"]), ("sheetfile", comp["props"].get("Sheetfile", ""))):
            if path and (linked or ks.child(fp, head) is None):
                _set_link(fp, head, val)
        if linked and label != "add":
            notes.append("linked to its symbol")
        if _set_attrs(fp, "dnp" in comp["props"], "exclude_from_bom" in comp["props"]):
            notes.append("DNP / BOM flags")
        u = ks.value(fp, "uuid")
        pad_notes = []
        for i, pad in enumerate(ks.children(fp, "pad")):
            num = _pad_number(pad)
            # pcbnew copies the netlist's pin function verbatim (KiCad 10: "K_1")
            name, function, pintype = by_pin.get((ref, num), ("", "", "")) if num else ("", "", "")
            new_pad_nets[(u, i)] = name
            had = _pad_net(pad)
            _set_pad(pad, nets.pad_node(name), function, pintype)
            if had != name:
                pad_notes.append("pad %s %s → %s" % (num, had or "(no net)", name or "(no net)"))
        notes += pad_notes
        return notes

    new_items, adds = [], []
    for comp, fp in matched:
        ref = comp["ref"]
        want = comp["footprint"]
        if fp is None:
            if not want:
                warnings.append("%s has no footprint assigned" % ref)
                continue
            node = _from_library(want, project, _new_uuid(), (0.0, 0.0))
            if node is None:
                warnings.append("%s: footprint %s not found in the libraries" % (ref, want))
                continue
            sync(comp, node, "add")
            adds.append((comp, node))
            continue
        new = ks.parse(ks.dumps(fp))
        if _placeholder_ref(new):    # a part placed before the references were fixed: REF** -> its name
            _modern_fields(new)      # (a KiCad 7 board's real fp_text references stay as they are)
        notes, replaced = [], False
        have = ks.unescape(new[1].text)
        if want and not _same_footprint(have, want):
            locked = view_bulk.fp_locked(new)
            if not replace:
                warnings.append("%s: footprint %s differs from the symbol's %s (replace is off)" % (ref, have, want))
            elif locked:
                warnings.append("%s is locked: footprint %s kept (symbol says %s)" % (ref, have, want))
            else:
                at = ks.values(new, "at")
                rot = float(at[2]) if len(at) > 2 else 0.0
                lib = _from_library(want, project, ks.value(new, "uuid"), (float(at[0]), float(at[1])))
                if lib is None:
                    warnings.append("%s: footprint %s not found in the libraries" % (ref, want))
                else:
                    if _back(new):
                        m._flip_fp_children(lib)
                        lay = ks.child(lib, "layer")
                        lay[1] = _q("B.Cu")
                    m._rotate_children(lib, rot)
                    m._set_at(lib, float(at[0]), float(at[1]), rot)
                    for p in ks.children(new, "property"):    # keep moved texts where they were
                        name = ks.unescape(p[1].text) if isinstance(p[1], ks.Atom) else ""
                        lp = _prop(lib, name)
                        if lp is not None and name in ("Reference", "Value"):
                            lp[lp.index(ks.child(lp, "at"))] = ks.parse(ks.dumps(ks.child(p, "at")))
                    new, replaced = lib, True
                    changes.append({"kind": "replace", "ref": ref, "uuid": ks.value(new, "uuid"),
                                    "text": "%s: footprint %s → %s" % (ref, have, want)})
        elif want and have != want:
            new[1] = _q(want)
            notes.append("footprint id %s → %s" % (have, want))
        notes += sync(comp, new, "update")
        if replaced:                 # the replace entry says it; library defaults aren't news
            notes = []
        if ks.dumps(new) != ks.dumps(fp):
            ops.append({"kind": "replace", "uuid": ks.value(fp, "uuid"), "sexpr": ks.dumps(new)})
            if notes:
                changes.append({"kind": "update", "ref": ref, "uuid": ks.value(fp, "uuid"),
                                "text": "%s: %s" % (ref, "; ".join(notes))})

    removed = set()
    for fp in fps:
        if id(fp) in claimed:
            continue
        ref = ref_of[id(fp)]
        attrs = [a.text for a in (ks.child(fp, "attr") or ks.Node([]))[1:] if isinstance(a, ks.Atom)]
        locked = view_bulk.fp_locked(fp)
        if "board_only" in attrs:
            continue
        ref = ref or "(no reference)"
        if not delete_extra:
            warnings.append("%s is not in the schematic (kept: removing is off)" % ref)
            continue
        if locked:
            warnings.append("%s is not in the schematic but locked: kept" % ref)
            continue
        removed.add(ks.value(fp, "uuid"))
        changes.append({"kind": "remove", "ref": ref, "uuid": ks.value(fp, "uuid"),
                        "text": "remove %s%s: not in the schematic"
                                % (ref, " (%s)" % ks.unescape(fp[1].text) if fp[1].text else "")})
    if removed:
        ops.append({"kind": "delete", "uuids": sorted(removed)})

    # new footprints: one row (wrapping) below the board
    if adds:
        x0, y0, x1, y1 = _board_box(tree)
        width = max(x1 - x0, 60.0)
        x, y, row_h = x0, y1 + BELOW_BOARD, 0.0
        for comp, node in sorted(adds, key=lambda t: _natural(t[0]["ref"])):
            ex = _local_extent(node)
            w, h = ex[2] - ex[0], ex[3] - ex[1]
            if x > x0 and x + w > x0 + width:
                x, y, row_h = x0, y + row_h + ROW_GAP, 0.0
            m._set_at(node, round(x - ex[0], 4), round(y - ex[1], 4), 0.0)
            x += w + ROW_GAP
            row_h = max(row_h, h)
            new_items.append({"sexpr": ks.dumps(node)})
            changes.append({"kind": "add", "ref": comp["ref"], "uuid": ks.value(node, "uuid"),
                            "text": "add %s (%s)" % (comp["ref"], comp["footprint"])})
        ops.append({"kind": "add-items", "items": new_items})

    # tracks, vias and zones follow a net whose pads all moved to one new net
    moved = {}
    for key, old in old_pad_nets.items():
        if key[0] in removed or not old:
            continue
        moved.setdefault(old, set()).add(new_pad_nets.get(key, old))
    renames = {old: next(iter(new)) for old, new in moved.items()
               if len(new) == 1 and next(iter(new)) and next(iter(new)) != old}
    # nets some pad carries now and none carries after the update (not renamed)
    kept = {ks.value(fp, "uuid") for fp in fps if id(fp) not in claimed} - removed
    still = {name for key, name in old_pad_nets.items() if key[0] in kept} | set(new_pad_nets.values())
    gone = {old for old in old_pad_nets.values() if old and old not in still and old not in renames}
    if renames or gone:
        counts, taken = {}, {}
        for node in tree[1:]:
            if not isinstance(node, ks.Node) or node.head not in COPPER_HEADS:
                continue
            old = nets.item_name(node)
            if old in renames:
                new = ks.parse(ks.dumps(node))
                nets.set_item(new, renames[old])
                ops.append({"kind": "replace", "uuid": ks.value(node, "uuid"), "sexpr": ks.dumps(new)})
                counts[old] = counts.get(old, 0) + 1
            elif old in gone:
                kinds = taken.setdefault(old, {"track": 0, "via": 0, "zone": 0})
                kinds["via" if node.head == "via" else "zone" if node.head == "zone" else "track"] += 1
        for old, n in sorted(counts.items()):
            changes.append({"kind": "net", "ref": "", "text": "net %s → %s (%d track%s / via%s / zone%s)"
                            % (old, renames[old], n, "s" if n != 1 else "", "s" if n != 1 else "", "s" if n != 1 else "")})
        for old, kinds in sorted(taken.items()):
            changes.append({"kind": "unroute", "ref": "", "text": "net %s loses its pads: %s stay on it" % (
                old, ", ".join("%d %s%s" % (n, k, "s" if n != 1 else "") for k, n in kinds.items()))})
    decl = nets.declarations()
    if decl is not None:
        ops.insert(0, {"kind": "set-nets", "sexprs": decl})
    return ops, changes, warnings


def _natural(text):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text or "")]


def update(m, project, delete_extra=True, replace=True, netlist=None, save=True):
    """Run the update on a model -> {seq, changes, warnings}."""
    if netlist is None:
        netlist = read_netlist(schematic_for(m.path))
    ops, changes, warnings = plan(m, netlist, project, delete_extra, replace)
    seq = m.edit("update-from-schematic", ops, save=save) if ops else None
    return {"seq": seq, "changes": changes, "warnings": warnings}


# ---- a board for a schematic that has none ------------------------------------ #

def board_for(sch_path):
    """Where a schematic's board goes: <stem>.kicad_pcb beside it."""
    return os.path.splitext(sch_path)[0] + ".kicad_pcb"


def build_new_board(sch_path, project):
    """The update on an empty board made from the project_new template, in memory.

    Returns {text, changes, warnings, nets, skipped}: the board's text, what the
    update added, and every symbol left off with its reference and the reason.
    Nothing touches the project folder (the scratch board lives in a temp dir).
    """
    import pcb_model
    import project_new
    netlist = read_netlist(sch_path)
    with tempfile.TemporaryDirectory(prefix="netloom-newboard-") as tmp:
        scratch = os.path.join(tmp, os.path.basename(board_for(sch_path)))
        with open(scratch, "w", encoding="utf-8") as fh:
            fh.write(project_new.PCB)
        m = pcb_model.PcbModel.load(scratch, project=project)
        ops, changes, warnings = plan(m, netlist, project)
        if ops:
            m.apply_ops(ops)
        text = m.dumps()
        decls = [_text_after(d) for d in ks.children(m.tree, "net")]
        nets = [ks.unescape(v[1]) for v in decls if len(v) > 1 and v[1]]
    placed = {c["ref"] for c in changes if c["kind"] == "add"}
    skipped = []
    for comp in sorted(netlist["components"], key=lambda c: _natural(c["ref"])):
        if comp["ref"] in placed:
            continue
        reason = ("no footprint assigned" if not comp["footprint"]
                  else "footprint %s not found in the libraries" % comp["footprint"])
        skipped.append({"ref": comp["ref"], "reason": reason})
    return {"text": text, "changes": changes, "warnings": warnings, "nets": nets, "skipped": skipped}

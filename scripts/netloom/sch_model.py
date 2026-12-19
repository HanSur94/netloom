#!/usr/bin/env python3
"""sch_model - in-memory schematic model for the hybrid editing engine (v5 M2).

Loads a .kicad_sch into an s-expression tree (parsed with kicad_sexpr -
kiutils is only the verify authority, see kicad_file_summary.py) and edits it
in memory: place/move/rotate/delete symbols, power/ground symbols, draw/delete
wires, add/rename net labels, no-connects. Every change lands in a ghost diff
(added/removed/changed geometry with old+new coords) for UI previews and on
the .netloom/workflow/edit-undo.jsonl ledger for undo/redo; write-back is
temp + os.replace with one .bak per session (pcb_edit.py semantics: an omitted
session continues the active one) and reproduces eeschema's formatting, so an
unedited file is never rewritten.

Usage (library):
    from sch_model import SchModel
    m = SchModel.load("schematic.kicad_sch")
    m.place_symbol("Device:R", (63.5, 55.88), reference="R9", value="1k")
    m.draw_wire((63.5, 55.88), (63.5, 60))
    m.undo()
    m.save(validate=True)
"""

import math
import os
import sys
import time
import uuid as _uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402, F401  (kept: verify pipeline convention)
import kicad_sexpr as ks  # noqa: E402  (also puts the repo root on sys.path)
from netloomcore import geom  # noqa: E402
from netloomcore.schematic import comments as sch_comments  # noqa: E402
from netloomcore.schematic import load as sch_load  # noqa: E402
from netloomcore.schematic.resolve import resolve_symbol, sheet_graphic  # noqa: E402
from edit_session import (  # noqa: E402
    SESSION_FILE, UNDO_FILE, EditModel, backup_once, ledger_path,
    push_entry, read_json, read_ledger, redo_target, undo_target,
    validate_file, workflow_dir, write_json, write_ledger)

ITEM_HEADS = ("symbol", "wire", "label", "no_connect", "junction", "global_label",
              "hierarchical_label", "bus", "bus_entry", "sheet", "text", "text_box",
              "polyline", "rectangle", "circle", "arc", "image")
ADD_KEYS = {"add-symbols": "symbols", "add-wires": "wires",
            "add-labels": "labels", "add-noconnects": "noconnects"}
DELETE_ADD = {"symbol": "add-symbols", "wire": "add-wires",
              "label": "add-labels", "no_connect": "add-noconnects"}
DEFAULT_TEXT_SIZE = "1.27"
LABEL_HEADS = {"local": "label", "global": "global_label", "hier": "hierarchical_label"}
LABEL_KINDS = {v: k for k, v in LABEL_HEADS.items()}
COMMENT_MARGIN = 10.0                 # mm beyond the page corner where carriers sit
# A section is a rectangle plus a title text whose effects carry an href
# "<SECTION_MARKER><rectangle uuid>" (kicad-cli refuses a property on a text
# item; an href is read by KiCad and ignored here).
SECTION_MARKER = "netloom-section:"
SECTION_PADDING = 2.54          # mm, free space between a member's box and the section box
SECTION_TITLE_BAND = 5.08       # mm, extra room at the top for the title
SECTION_TITLE_SIZE = 1.27
# where a section's title sits: (vertical edge, horizontal justify)
SECTION_TITLES = {"top-left": ("top", "left"), "top-center": ("top", None),
                  "top-right": ("top", "right"), "bottom-left": ("bottom", "left"),
                  "bottom-center": ("bottom", None), "bottom-right": ("bottom", "right")}


def _pt(vals):
    return [float(v) for v in vals[:2]]


def _node(head, *kids):
    return ks.Node([ks.atom(head)] + list(kids))


def _num(value):
    return ks.atom(ks.fmt_num(value))


def _at_node(at):
    kids = [_num(at[0]), _num(at[1])]
    if len(at) > 2:
        kids.append(_num(at[2]))
    return _node("at", *kids)


def _font_effects(justify=None, hide=False):
    kids = [_node("font", _node("size", _num(DEFAULT_TEXT_SIZE),
                                _num(DEFAULT_TEXT_SIZE)))]
    if justify:
        kids.append(_node("justify", *[ks.atom(j) for j in justify]))
    if hide:
        kids.append(_node("hide", ks.atom("yes")))
    return _node("effects", *kids)


def _uuid_node(value=None):
    return _node("uuid", ks.atom(value or str(_uuid.uuid4()), quoted=True))


def wire_node(spec):
    pts = spec.get("points") or [spec.get("start"), spec.get("end")]
    return _node("wire",
                 _node("pts", *[_node("xy", _num(p[0]), _num(p[1]))
                                for p in pts]),
                 _node("stroke", _node("width", _num(0)),
                       _node("type", ks.atom("solid"))),
                 _uuid_node(spec.get("uuid")))


def label_node(spec):
    kind = spec.get("label_kind") or LABEL_KINDS.get(spec.get("kind"), "local")
    head = LABEL_HEADS[kind]
    kids = [ks.atom(spec["text"], quoted=True)]
    if spec.get("shape") and head != "label":
        kids.append(_node("shape", ks.atom(spec["shape"])))
    kids += [_at_node(spec["at"]), _font_effects(justify=["left", "bottom"]),
             _uuid_node(spec.get("uuid"))]
    return _node(head, *kids)


def no_connect_node(spec):
    return _node("no_connect", _at_node(spec["at"]),
                 _uuid_node(spec.get("uuid")))


def drawing_node(spec):
    """Build one sheet drawing / bus / image node from validated JSON."""
    kind = spec["kind"]
    uid = _uuid_node(spec.get("uuid"))
    stroke = _node("stroke", _node("width", _num(0)), _node("type", ks.atom("solid")))
    if kind in ("text", "text_box"):
        kids = [ks.atom(spec["text"], quoted=True), _at_node(spec["at"])]
        if kind == "text_box":
            kids.append(_node("size", _num(spec["size"][0]), _num(spec["size"][1])))
        kids += [_font_effects(), uid]
        return _node(kind, *kids)
    if kind in ("polyline", "bus"):
        pts = _node("pts", *[_node("xy", _num(p[0]), _num(p[1])) for p in spec["points"]])
        return _node(kind, pts, stroke, uid)
    if kind == "rectangle":
        return _node(kind, _node("start", _num(spec["start"][0]), _num(spec["start"][1])),
                     _node("end", _num(spec["end"][0]), _num(spec["end"][1])), stroke,
                     _node("fill", _node("type", ks.atom("none"))), uid)
    if kind == "circle":
        return _node(kind, _node("center", _num(spec["center"][0]), _num(spec["center"][1])),
                     _node("radius", _num(spec["radius"])), stroke,
                     _node("fill", _node("type", ks.atom("none"))), uid)
    if kind == "arc":
        return _node(kind, *[_node(name, _num(spec[name][0]), _num(spec[name][1]))
                             for name in ("start", "mid", "end")], stroke, uid)
    if kind == "bus_entry":
        return _node(kind, _at_node(spec["at"]),
                     _node("size", _num(spec["size"][0]), _num(spec["size"][1])), stroke, uid)
    if kind == "image":
        return _node(kind, _at_node(spec["at"]), _node("scale", _num(spec.get("scale", 1))), uid,
                     _node("data", ks.atom(spec["data"], quoted=True)))
    raise ValueError("unknown drawing kind: %s" % kind)


def symbol_node(spec, project="", sheet=""):
    """A sheet-level symbol instance in eeschema's canonical shape."""
    at = list(spec["at"])
    while len(at) < 3:
        at.append(0.0)
    reference = spec.get("reference") or ""
    value = spec.get("value") or ""
    props = dict(spec.get("properties") or {})
    props.setdefault("Reference", reference)
    props.setdefault("Value", value)
    if "Footprint" in props or spec.get("footprint") is not None:
        props.setdefault("Footprint", spec.get("footprint") or "")
    kids = [_node("lib_id", ks.atom(spec["lib_id"], quoted=True)),
            _at_node(at),
            _node("unit", ks.atom(int(spec.get("unit", 1)))),
            _node("exclude_from_sim", ks.atom("no")),
            _node("in_bom", ks.atom("yes")),
            _node("on_board", ks.atom("yes")),
            _node("dnp", ks.atom("no")),
            _uuid_node(spec.get("uuid"))]
    hidden = {"Footprint", "Datasheet"}
    fields = spec.get("fields") or {}     # optional {name: {"at", "hide", "justify"}}
    for name, val in props.items():
        place = fields.get(name) or {}
        text_at = list(place.get("at") or at)
        prop_kids = [_at_node(text_at)]
        if place.get("hide", name in hidden or name not in ("Reference", "Value")):
            prop_kids.append(_font_effects(hide=True))
        else:
            prop_kids.append(_font_effects(justify=place.get("justify", ["left"])))
        kids.append(_node("property", ks.atom(name, quoted=True),
                          ks.atom(val, quoted=True), *prop_kids))
    if "Datasheet" not in props:
        kids.append(_node("property", ks.atom("Datasheet", quoted=True),
                          ks.atom("~", quoted=True), _at_node(at),
                          _font_effects(hide=True)))
    for number in spec.get("pins") or []:
        kids.append(_node("pin", ks.atom(str(number), quoted=True),
                          _uuid_node()))
    inst = _node("path", ks.atom("/" + sheet, quoted=True),
                 _node("reference", ks.atom(reference, quoted=True)),
                 _node("unit", ks.atom(int(spec.get("unit", 1)))))
    kids.append(_node("instances",
                      _node("project", ks.atom(project, quoted=True), inst)))
    return _node("symbol", *kids)


POWER_GND_GLYPH = ("(polyline (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) "
                   "(xy 0 -2.54) (xy -1.27 -1.27) (xy 0 -1.27)) "
                   "(stroke (width 0) (type default)) (fill (type none)))")
POWER_RAIL_GLYPH = ("(polyline (pts (xy -1.27 1.27) (xy 1.27 1.27)) "
                    "(stroke (width 0) (type default)) (fill (type none)))")


GRID = 1.27                      # mm; KiCad's schematic connection grid
FLAG_NAMES = ("PWR_FLAG",)       # a flag drives a net, it does not name one


def snap(point, grid=GRID):
    """A point on the schematic grid (pins of stock symbols sit on it)."""
    return [round(round(float(v) / grid) * grid, 4) for v in point[:2]]


def power_lib_symbol(name, project=None):
    """power:<name> lib_symbols entry for a schematic that lacks one.

    The installed KiCad library is the source when it has the symbol: only
    it knows that PWR_FLAG is an output pin on no net of its own, and a made-up
    stand-in would tie every flagged net together. Without a library, GND-ish
    names get the ground glyph, everything else a rail bar; every entry
    carries the single power pin the instance needs to resolve.
    """
    try:
        from netloomcore import library
        real = library.find_symbol("power:%s" % name, project)
    except (OSError, ValueError, ImportError):
        real = None
    if real is not None:
        return real
    ground = name.upper().startswith(("GND", "VSS", "AGND", "DGND", "0V"))
    glyph = POWER_GND_GLYPH if ground else POWER_RAIL_GLYPH
    text = ('(symbol "power:%s" (power) (pin_numbers hide) '
            '(pin_names (offset 0) hide) (exclude_from_sim no) (in_bom yes) '
            '(on_board yes) '
            '(property "Reference" "#PWR" (at 0 -6.35 0) '
            '(effects (font (size 1.27 1.27)) hide)) '
            '(property "Value" "%s" (at 0 3.556 0) '
            '(effects (font (size 1.27 1.27)))) '
            '(property "Footprint" "" (at 0 0 0) '
            '(effects (font (size 1.27 1.27)) hide)) '
            '(property "Datasheet" "" (at 0 0 0) '
            '(effects (font (size 1.27 1.27)) hide)) '
            '(symbol "%s_0_1" %s) '
            '(symbol "%s_1_1" (pin %s line (at 0 0 %d) (length 0) '
            '(name "%s" (effects (font (size 1.27 1.27)))) '
            '(number "1" (effects (font (size 1.27 1.27)))))))'
            % (name, name, name, glyph, name,
               "power_out" if name in FLAG_NAMES else "power_in",
               90 if ground else 270, name))
    return ks.parse(text)
def spec_node(spec, project="", sheet=""):
    """Rebuild an item node from a removed spec: exact text when the spec was
    captured by the model (sexpr), freshly built otherwise."""
    if spec.get("sexpr"):
        return ks.parse(spec["sexpr"])
    if spec["kind"] == "symbol":
        return symbol_node(spec, project=project, sheet=sheet)
    if spec["kind"] == "wire":
        return wire_node(spec)
    if spec["kind"] in LABEL_KINDS:
        return label_node(spec)
    return no_connect_node(spec)


def _walk(node):
    for kid in node:
        if isinstance(kid, ks.Node):
            yield kid
            yield from _walk(kid)


def power_fields(lib_symbol, at, rot=0.0):
    """Reference / Value of a power symbol where its library entry puts them.

    The reference (#PWR01) is hidden, as eeschema does: left visible it sits
    on top of the value and every rail reads as a smear of two texts."""
    lib = sch_load.load_lib_symbol(lib_symbol)
    mat = geom.symbol_matrix(rot, None)
    out = {}
    for name in ("Reference", "Value"):
        field = next((f for f in lib.fields if f.name == name), None)
        if field is None:
            continue
        off = geom.apply(mat, geom.lib_to_local(field.at))
        out[name] = {"at": [round(at[0] + off[0], 4), round(at[1] + off[1], 4), field.angle],
                     "hide": bool(field.hidden or name == "Reference"),
                     "justify": ([field.effects.justify_h]
                                 if field.effects.justify_h != "center" else [])}
    return out


def pin_types(lib_symbol):
    """Electrical types of a lib_symbols entry's pins (power_in, passive, ...)."""
    return {kid[1].text for kid in _walk(lib_symbol)
            if kid.head == "pin" and len(kid) > 1 and isinstance(kid[1], ks.Atom)}


def pin_numbers(lib_symbol):
    """Pin numbers of a lib_symbols entry (for generated instances)."""
    out = []
    for kid in _walk(lib_symbol):
        if kid.head == "pin":
            number = ks.child(kid, "number")
            vals = [a.text for a in (number[1:] if number else [])
                    if isinstance(a, ks.Atom)]
            if vals and vals[0] not in out:
                out.append(vals[0])
    return out


# --------------------------------------------------------------------------- #
# ledger op vocabulary (forward/inverse lists, JSON-serializable)
# --------------------------------------------------------------------------- #

def rewrite_ops(ops, applied):
    """Re-stamp op uuid references with the uuids the model assigned."""
    out = []
    for op, rep in zip(ops, applied):
        kind = op["kind"]
        if kind in ADD_KEYS:
            key = ADD_KEYS[kind]
            specs = [dict(s) for s in op.get(key) or []]
            uuids = list(rep.get("uuids", []))
            for spec, u in zip(specs, uuids):
                spec["uuid"] = u
            out.append({"kind": kind, key: specs, "uuids": uuids})
        elif kind == "delete":
            out.append({"kind": kind,
                        "uuids": [r["uuid"] for r in rep.get("removed", [])]})
        else:
            out.append(dict(op))
    return out


def inverse_of(applied):
    """Apply report -> the op list that reverts it (also the redo of an undo)."""
    inv = []
    for rep in applied:
        kind = rep["kind"]
        if kind in ADD_KEYS:
            inv.append({"kind": "delete", "uuids": list(rep.get("uuids", []))})
        elif kind == "delete":
            # each spec's index is where it sat when it was removed, so the
            # exact file comes back by re-inserting the last removed first
            removed = rep.get("removed", [])
            if removed:
                inv.append({"kind": "add-items", "items": list(reversed(removed))})
        elif kind == "add-items":
            inv.append({"kind": "delete", "uuids": list(rep.get("uuids", []))})
        elif kind == "replace":
            inv.append({"kind": "replace", "uuid": rep["uuid"], "sexpr": rep["old_sexpr"]})
        elif kind == "add-lib-symbol":
            if rep["added"]:
                inv.append({"kind": "remove-lib-symbol", "name": rep["name"]})
        elif kind == "remove-lib-symbol":
            inv.append({"kind": "add-lib-symbol", "sexpr": rep["sexpr"]})
        elif kind == "set-page":
            inv.append({"kind": "set-page", "paper": rep["old_paper"], "title_block": rep["old_title"]})
        elif kind == "set-symbol-at":
            inv.append({"kind": "set-symbol-at", "uuid": rep["uuid"],
                        "at": list(rep["old_at"]),
                        "mirror": rep.get("old_mirror")})
        elif kind == "set-label-text":
            inv.append({"kind": "set-label-text", "uuid": rep["uuid"],
                        "text": rep["old_text"]})
        elif kind == "set-symbol-field":
            inv.append({"kind": "set-symbol-field", "uuid": rep["uuid"],
                        "name": rep["name"], "value": rep["old_value"]})
        elif kind == "set-field-at":
            inv.append({"kind": "set-field-at", "uuid": rep["uuid"],
                        "name": rep["name"], "at": rep["old_at"]})
    inv.reverse()
    return inv


# --------------------------------------------------------------------------- #
# schematic model
# --------------------------------------------------------------------------- #

class SchModel(EditModel):
    """In-memory .kicad_sch model: symbol/wire/label/no-connect editing."""

    def parse(self, text):
        return ks.parse(text)

    def dumps(self):
        return ks.dumps_sch(self.tree) + "\n"

    def inverse_of(self, applied):
        return inverse_of(applied)

    def rewrite_ops(self, ops, applied):
        return rewrite_ops(ops, applied)

    def edit(self, name, forward, save=True):
        """Apply an edit and its junction upkeep as one undoable operation."""
        forward = list(forward)
        before = self._junction_analysis()
        applied = self.apply_ops(forward)["applied"]
        upkeep = self._junction_ops(before)
        if upkeep:
            forward += upkeep
            applied += self.apply_ops(upkeep)["applied"]
        seq = self.record(name, forward, applied)
        if save:
            self.save()
        return seq

    @staticmethod
    def _strictly_on(p, a, b):
        return geom.on_segment(p, a, b) and geom.key(p) not in (geom.key(a), geom.key(b))

    def _junction_analysis(self):
        """(needed(key), candidate keys, {key: junction node}) for the sheet as
        it is now, with eeschema's rule (SCH_SCREEN::IsExplicitJunctionNeeded):
        count the distinct directions in which wire ends leave a point, one
        per pin, and two per wire running through it; three or more need a
        junction. Candidates are wire ends and pins (a bare crossing never
        gets a junction by itself)."""
        wires = []
        for node in ks.children(self.tree, "wire"):
            pts = [(float(p[1].text), float(p[2].text))
                   for p in ks.children(ks.child(node, "pts"), "xy")]
            if len(pts) >= 2:
                wires.append(pts)
        segments = [(a, b) for pts in wires for a, b in zip(pts, pts[1:])]
        sch = sch_load.load_tree(self.tree)
        pin_count = {}
        for sym in sch.symbols:
            for pin in resolve_symbol(sym, sch.lib_symbols.get(sym.cache_key))["pins"]:
                k = geom.key(pin["at"])
                pin_count[k] = pin_count.get(k, 0) + 1
        for sheet in sch.sheets:
            for sp in getattr(sheet, "pins", []) or []:
                k = geom.key(sp.at)
                pin_count[k] = pin_count.get(k, 0) + 1
        exits = {}
        for pts in wires:
            for end, nxt in ((pts[0], pts[1]), (pts[-1], pts[-2])):
                dx, dy = nxt[0] - end[0], nxt[1] - end[1]
                n = math.hypot(dx, dy) or 1.0
                exits.setdefault(geom.key(end), set()).add((round(dx / n, 3), round(dy / n, 3)))
        cache = {}

        def needed(key):
            if key not in cache:
                p = (key[0] / 10000.0, key[1] / 10000.0)
                mids = sum(1 for a, b in segments if self._strictly_on(p, a, b))
                cache[key] = len(exits.get(key, ())) + pin_count.get(key, 0) + 2 * mids >= 3
            return cache[key]

        junctions = {geom.key(_pt(ks.values(j, "at"))): j for j in ks.children(self.tree, "junction")}
        return needed, set(exits) | set(pin_count), junctions

    def _junction_ops(self, before):
        """Junctions the edit made necessary or unnecessary, like eeschema's
        cleanup after an edit: only points whose need changed are touched, so
        the rest of a sheet (even one KiCad left without some junctions)
        comes through unchanged."""
        need0, _, _ = before
        need1, candidates, junctions = self._junction_analysis()
        remove = [ks.value(j, "uuid") for key, j in junctions.items()
                  if not need1(key) and need0(key)]
        add = sorted(k for k in candidates - set(junctions) if need1(k) and not need0(k))
        ops = []
        if remove:
            ops.append({"kind": "delete", "uuids": remove})
        items = []
        for key in add:
            at = [key[0] / 10000.0, key[1] / 10000.0]
            node = _node("junction", _at_node(at), _node("diameter", _num(0)),
                         _node("color", *[_num(0)] * 4), _uuid_node())
            items.append({"sexpr": ks.dumps(node)})
        if items:
            ops.append({"kind": "add-items", "items": items})
        return ops

    # ---- index --------------------------------------------------------- #

    def item_nodes(self):
        """uuid -> node for symbol/wire/label/no_connect items."""
        out = {}
        for node in self.tree[1:]:
            if isinstance(node, ks.Node) and node.head in ITEM_HEADS:
                item_uuid = ks.value(node, "uuid")
                if item_uuid:
                    out[item_uuid] = node
        return out

    def find(self, item_uuid):
        return self.item_nodes().get(item_uuid)

    def items(self):
        """Item geometry as JSON (the shape the UI overlay consumes)."""
        out = {"symbols": [], "wires": [], "labels": [], "no_connects": []}
        for node in self.tree[1:]:
            if not isinstance(node, ks.Node):
                continue
            spec = self._geom_spec(node)
            if spec is None:
                continue
            out[{"symbol": "symbols", "wire": "wires", "label": "labels",
                 "global_label": "labels", "hierarchical_label": "labels",
                 "no_connect": "no_connects"}[node.head]].append(spec)
        return out

    def _geom(self, node):
        if node.head == "symbol":
            vals = ks.values(node, "at")
            return {"at": _pt(vals),
                    "rot": float(vals[2]) if len(vals) > 2 else 0.0,
                    "lib_id": ks.value(node, "lib_id"),
                    "reference": self._prop(node, "Reference"),
                    "value": self._prop(node, "Value")}
        if node.head == "wire":
            pts = [_pt([a.text for a in p[1:] if isinstance(a, ks.Atom)])
                   for p in ks.children(ks.child(node, "pts"), "xy")]
            return {"points": pts, "start": pts[0], "end": pts[-1]}
        if node.head in LABEL_KINDS:
            vals = ks.values(node, "at")
            return {"text": node[1].text, "at": _pt(vals),
                    "rot": float(vals[2]) if len(vals) > 2 else 0.0}
        if node.head == "no_connect":
            return {"at": _pt(ks.values(node, "at"))}
        raise ValueError("no geometry for %s" % node.head)

    def _geom_spec(self, node):
        try:
            geom = self._geom(node)
        except ValueError:
            return None
        return {"kind": node.head, "uuid": ks.value(node, "uuid"), **geom}

    @staticmethod
    def _prop(node, name):
        for prop in ks.children(node, "property"):
            vals = [a.text for a in prop[1:] if isinstance(a, ks.Atom)]
            if vals and vals[0] == name:
                return vals[1] if len(vals) > 1 else ""
        return ""

    def item_spec(self, node):
        """Removed-item spec: geometry fields + exact node text + tree index."""
        spec = self._geom_spec(node) or {"kind": node.head, "uuid": ks.value(node, "uuid")}
        spec["index"] = self.tree.index(node)
        spec["sexpr"] = ks.dumps(node)
        return spec

    # ---- low-level op replay (the ledger vocabulary) --------------------- #

    def apply_ops(self, ops):
        applied = []
        for op in ops:
            kind = op["kind"]
            if kind in ADD_KEYS:
                applied.append(self._apply_add(op, kind))
            elif kind == "delete":
                applied.append(self._apply_delete(op))
            elif kind == "set-symbol-at":
                applied.append(self._apply_set_symbol_at(op))
            elif kind == "set-label-text":
                applied.append(self._apply_set_label_text(op))
            elif kind == "set-symbol-field":
                applied.append(self._apply_set_symbol_field(op))
            elif kind == "set-field-at":
                applied.append(self._apply_set_field_at(op))
            elif kind == "add-items":
                applied.append(self._apply_add_items(op))
            elif kind == "replace":
                applied.append(self._apply_replace(op))
            elif kind == "set-page":
                applied.append(self._apply_set_page(op))
            elif kind == "add-lib-symbol":
                applied.append(self._apply_add_lib_symbol(op))
            elif kind == "remove-lib-symbol":
                applied.append(self._apply_remove_lib_symbol(op))
            else:
                raise ValueError("unknown schematic op kind: %s" % kind)
        return {"applied": applied}

    def _apply_add(self, op, kind):
        key = ADD_KEYS[kind]
        heads = {"add-symbols": "symbol", "add-wires": "wire",
                 "add-labels": "label", "add-noconnects": "no_connect"}
        uuids = []
        for spec in op.get(key) or []:
            if spec.get("sexpr"):
                node = ks.parse(spec["sexpr"])
            else:
                node = spec_node(spec, project=self.project_name(),
                                 sheet=self.sheet_uuid())
            item_uuid = ks.value(node, "uuid")
            spec["uuid"] = item_uuid
            pos = spec.get("index")
            if pos is None or pos > len(self.tree):
                self.tree.append(node)
            else:
                self.tree.insert(pos, node)
            uuids.append(item_uuid)
            self.ghost.add(heads[kind], item_uuid, self._geom(node))
        return {"kind": kind, "uuids": uuids}

    def _apply_delete(self, op):
        removed = []
        for item_uuid in op["uuids"]:
            node = self.find(item_uuid)
            if node is None:
                continue
            spec = self.item_spec(node)
            removed.append(spec)
            self._ghost("remove", node, item_uuid)
            self.tree.remove(node)
        return {"kind": "delete", "uuids": [r["uuid"] for r in removed],
                "removed": removed}

    def _ghost(self, how, node, item_uuid, before=None):
        """Ghost-diff bookkeeping for items that have a geometry summary
        (symbols, wires, labels, no-connects); other kinds are skipped."""
        try:
            geom = self._geom(node)
        except ValueError:
            return
        if how == "add":
            self.ghost.add(node.head, item_uuid, geom)
        elif how == "remove":
            self.ghost.remove(node.head, item_uuid, geom)
        elif before is not None:
            self.ghost.change(node.head, item_uuid, before, geom)

    def _apply_add_items(self, op):
        """Insert items from their exact text (paste, duplicate, undo of a
        delete of kinds without a dedicated add op)."""
        uuids = []
        for spec in op.get("items") or []:
            node = ks.parse(spec["sexpr"])
            if node.head not in ITEM_HEADS:
                raise ValueError("cannot add a %s here" % node.head)
            item_uuid = ks.value(node, "uuid")
            if not item_uuid or self.find(item_uuid) is not None:
                raise ValueError("item uuid missing or already used: %s" % item_uuid)
            pos = spec.get("index")
            if pos is None or pos > len(self.tree):
                self.tree.append(node)
            else:
                self.tree.insert(pos, node)
            uuids.append(item_uuid)
            self._ghost("add", node, item_uuid)
        return {"kind": "add-items", "uuids": uuids}

    def _apply_add_lib_symbol(self, op):
        """Embed a lib_symbols entry unless the schematic has it; the report
        says whether it did, so only an entry added here is removed on undo."""
        node = ks.parse(op["sexpr"])
        name = node[1].text
        if self._lib_entry(name) is not None:
            return {"kind": "add-lib-symbol", "name": name, "added": False}
        self.lib_symbols().append(node)
        return {"kind": "add-lib-symbol", "name": name, "added": True}

    def _apply_remove_lib_symbol(self, op):
        node = self._lib_entry(op["name"])
        if node is None:
            raise ValueError("no library symbol %s" % op["name"])
        sexpr = ks.dumps(node)
        self.lib_symbols().remove(node)
        return {"kind": "remove-lib-symbol", "name": op["name"], "sexpr": sexpr}

    def _apply_replace(self, op):
        """Swap one item for new text with the same uuid (moves, rotations,
        property edits); the old text rides along for the inverse."""
        node = self.find(op["uuid"])
        if node is None:
            raise ValueError("no item %s" % op["uuid"])
        new = ks.parse(op["sexpr"])
        if new.head != node.head or ks.value(new, "uuid") != op["uuid"]:
            raise ValueError("replacement must keep the item's kind and uuid")
        try:
            before = self._geom(node)
        except ValueError:
            before = None
        old_sexpr = ks.dumps(node)
        self.tree[self.tree.index(node)] = new
        self._ghost("change", new, op["uuid"], before)
        return {"kind": "replace", "uuid": op["uuid"], "sexpr": op["sexpr"], "old_sexpr": old_sexpr}

    def _apply_set_page(self, op):
        old_paper = ks.child(self.tree, "paper")
        old_title = ks.child(self.tree, "title_block")
        old = {"paper": old_paper, "title_block": old_title}
        for head, key in (("paper", "paper"), ("title_block", "title_block")):
            current = old[head]
            text = op.get(key)
            if text is None:
                if current is not None:
                    self.tree.remove(current)
                continue
            new = ks.parse(text)
            if new.head != head:
                raise ValueError("expected %s" % head)
            if current is not None:
                self.tree[self.tree.index(current)] = new
            elif head == "title_block" and ks.child(self.tree, "paper") is not None:
                self.tree.insert(self.tree.index(ks.child(self.tree, "paper")) + 1, new)
            elif ks.child(self.tree, "lib_symbols") is not None:
                self.tree.insert(self.tree.index(ks.child(self.tree, "lib_symbols")), new)
            else:
                self.tree.append(new)
        return {"kind": "set-page", "paper": op.get("paper"), "title_block": op.get("title_block"),
                "old_paper": ks.dumps(old_paper) if old_paper is not None else None,
                "old_title": ks.dumps(old_title) if old_title is not None else None}

    def set_page(self, paper, title_block):
        return self.edit("set-page", [{"kind": "set-page",
                                       "paper": ks.dumps(paper) if paper is not None else None,
                                       "title_block": ks.dumps(title_block) if title_block is not None else None}])

    def replace_items(self, name, nodes, save=True):
        """One undo step replacing several items by edited copies."""
        ops = [{"kind": "replace", "uuid": ks.value(n, "uuid"), "sexpr": ks.dumps(n)} for n in nodes]
        return self.edit(name, ops, save=save)

    def add_items(self, name, nodes, save=True):
        ops = [{"kind": "add-items", "items": [{"sexpr": ks.dumps(n)} for n in nodes]}]
        return self.edit(name, ops, save=save)

    def _apply_set_symbol_at(self, op):
        node = self.find(op["uuid"])
        if node is None or node.head != "symbol":
            raise ValueError("not a symbol uuid: %s" % op["uuid"])
        before = self._geom(node)
        at = list(op["at"])
        while len(at) < 3:
            at.append(0.0)
        old_at = [before["at"][0], before["at"][1], before["rot"]]
        kid = ks.child(node, "at")
        kid[1] = _num(at[0])
        kid[2] = _num(at[1])
        if len(kid) > 3:
            kid[3] = _num(at[2])
        self._carry_fields(node, old_at, at)
        self.ghost.change("symbol", op["uuid"], before, self._geom(node))
        return {"kind": "set-symbol-at", "uuid": op["uuid"], "at": at,
                "old_at": old_at, "old_mirror": op.get("mirror"),
                "mirror": op.get("mirror")}

    def _apply_set_field_at(self, op):
        """Move one property's text to an absolute [x, y, angle]; the old
        atoms are kept verbatim for the inverse (byte-exact undo)."""
        node = self.find(op["uuid"])
        if node is None or node.head != "symbol":
            raise ValueError("not a symbol uuid: %s" % op["uuid"])
        prop = next((p for p in ks.children(node, "property")
                     if len(p) > 2 and p[1].text == op["name"]), None)
        kid = ks.child(prop, "at") if prop is not None else None
        if kid is None:
            raise ValueError("%s has no %s field" % (op["uuid"], op["name"]))
        old_at = [a.text for a in kid[1:] if isinstance(a, ks.Atom)]
        before = self._geom(node)
        for i, v in enumerate(op["at"][:3]):
            atom = ks.atom(v) if isinstance(v, str) else _num(v)
            if i + 1 < len(kid):
                kid[i + 1] = atom
            else:
                kid.append(atom)
        self.ghost.change("symbol", op["uuid"], before, self._geom(node))
        return {"kind": "set-field-at", "uuid": op["uuid"], "name": op["name"],
                "at": list(op["at"]), "old_at": old_at}

    @staticmethod
    def _carry_fields(node, old, new):
        """Field positions are absolute in the file (their angles are relative
        to the symbol): move and turn them with the symbol, as eeschema does."""
        if list(old) == list(new[:3]):
            return
        mirror = (ks.values(node, "mirror") or [None])[0]
        m = geom.matmul(geom.symbol_matrix(new[2], mirror),
                        geom.invert(geom.symbol_matrix(old[2], mirror)))
        for prop in ks.children(node, "property"):
            kid = ks.child(prop, "at")
            if kid is None or len(kid) < 3:
                continue
            x, y = geom.apply(m, (float(kid[1].text) - old[0], float(kid[2].text) - old[1]))
            kid[1] = _num(round(new[0] + x, 6))
            kid[2] = _num(round(new[1] + y, 6))

    def _apply_set_label_text(self, op):
        node = self.find(op["uuid"])
        if node is None or node.head not in LABEL_KINDS:
            raise ValueError("not a label uuid: %s" % op["uuid"])
        before = self._geom(node)
        old_text = node[1].text
        node[1] = ks.atom(str(op["text"]), quoted=True)
        self.ghost.change("label", op["uuid"], before, self._geom(node))
        return {"kind": "set-label-text", "uuid": op["uuid"],
                "text": str(op["text"]), "old_text": old_text}

    def symbol_field_names(self, item_uuid):
        """The names of a symbol's properties, as written; [] for an unknown uuid."""
        node = self.find(item_uuid)
        if node is None or node.head != "symbol":
            return []
        return [p[1].text for p in ks.children(node, "property") if len(p) > 2]

    def _apply_set_symbol_field(self, op):
        """Set (value str) or remove (value None) one symbol property; a new
        property is hidden and sits on the symbol anchor."""
        node = self.find(op["uuid"])
        if node is None or node.head != "symbol":
            raise ValueError("not a symbol uuid: %s" % op["uuid"])
        before = self._geom(node)
        name, value = str(op["name"]), op.get("value")
        props = ks.children(node, "property")
        prop = next((p for p in props if len(p) > 2 and p[1].text == name), None)
        old_value = prop[2].text if prop is not None else None
        if value is None:
            if prop is not None:
                node.remove(prop)
        elif prop is not None:
            prop[2] = ks.atom(str(value), quoted=True)
        else:
            vals = ks.values(node, "at")
            prop = _node("property", ks.atom(name, quoted=True),
                         ks.atom(str(value), quoted=True),
                         _at_node([float(v) for v in vals[:3]]),
                         _font_effects(hide=True))
            node.insert(node.index(props[-1]) + 1 if props else len(node), prop)
        self.ghost.change("symbol", op["uuid"], before, self._geom(node))
        return {"kind": "set-symbol-field", "uuid": op["uuid"], "name": name,
                "value": value, "old_value": old_value}

    # ---- schematic context ---------------------------------------------- #

    def sheet_uuid(self):
        return ks.value(self.tree, "uuid", "") or ""

    def project_name(self):
        return os.path.basename(self.project)

    def lib_symbols(self):
        return ks.child(self.tree, "lib_symbols")

    def add_lib_symbol(self, lib_symbol):
        """Register a lib_symbols entry so placed instances resolve."""
        lib = self.lib_symbols()
        if lib is None:
            raise ValueError("schematic has no lib_symbols block")
        name = (lib_symbol[1].text if len(lib_symbol) > 1 else "")
        for i, kid in enumerate(lib):
            if isinstance(kid, ks.Node) and kid.head == "symbol" and len(kid) > 1 and kid[1].text == name:
                # a flag cached with an input pin (written by older versions)
                # shorts every net it sits on: the library's entry replaces it
                if (name.split(":")[-1] in FLAG_NAMES and "power_out" not in pin_types(kid)
                        and "power_out" in pin_types(lib_symbol)):
                    lib[i] = lib_symbol
                    return lib_symbol
                return kid
        lib.append(lib_symbol)
        return lib_symbol

    # ---- sections ----------------------------------------------------- #

    def _symbol_boxes(self):
        """[(reference, bbox)] of every placed symbol, as the reader computes it."""
        sch = sch_load.load_tree(self.tree)
        return [(s.reference, resolve_symbol(s, sch.lib_symbols.get(s.cache_key))["bbox"])
                for s in sch.symbols]

    def sections(self):
        """Named boxes on the sheet: [{id, name, title_id, rect, members}].

        A title text with the section marker whose rectangle exists makes a
        section; members are the parts whose box centre lies inside the
        rectangle (membership is geometry, the file stores none)."""
        rects = {ks.value(n, "uuid"): n for n in ks.children(self.tree, "rectangle")}
        boxes = None
        out = []
        for node in ks.children(self.tree, "text"):
            href = ks.value(ks.child(node, "effects"), "href", "") or ""
            rect = rects.get(href[len(SECTION_MARKER):]) if href.startswith(SECTION_MARKER) else None
            if rect is None:
                continue
            a, b = (_pt(ks.values(rect, h)) for h in ("start", "end"))
            x0, y0, x1, y1 = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
            if boxes is None:
                boxes = self._symbol_boxes()
            members = [ref for ref, bb in boxes
                       if x0 <= (bb[0] + bb[2]) / 2 <= x1 and y0 <= (bb[1] + bb[3]) / 2 <= y1]
            out.append({"id": ks.value(rect, "uuid"), "name": node[1].text,
                        "title_id": ks.value(node, "uuid"), "rect": [x0, y0, x1, y1],
                        "members": members})
        return out

    def add_section(self, name, refs, save=True, title="top-left"):
        """One undo step: a rectangle around the listed parts and its title.
        `title` says where the title sits (SECTION_TITLES)."""
        refs = [str(r) for r in refs]
        if title not in SECTION_TITLES:
            raise ValueError("title must be one of: %s" % ", ".join(SECTION_TITLES))
        if not str(name).strip():
            raise ValueError("a section needs a name")
        boxes = {}
        for ref, bb in self._symbol_boxes():          # every unit of a part counts
            old = boxes.get(ref)
            boxes[ref] = bb if old is None else [min(old[0], bb[0]), min(old[1], bb[1]),
                                                 max(old[2], bb[2]), max(old[3], bb[3])]
        unknown = [r for r in refs if r not in boxes]
        if unknown:
            raise ValueError("no part %s on this sheet" % ", ".join(unknown))
        if not refs:
            raise ValueError("a section needs at least one ref")
        edge, justify = SECTION_TITLES[title]
        pad = SECTION_PADDING
        x0 = min(boxes[r][0] for r in refs) - pad
        y0 = min(boxes[r][1] for r in refs) - pad - (SECTION_TITLE_BAND if edge == "top" else 0)
        x1 = max(boxes[r][2] for r in refs) + pad
        y1 = max(boxes[r][3] for r in refs) + pad + (SECTION_TITLE_BAND if edge == "bottom" else 0)
        rect = drawing_node({"kind": "rectangle", "start": [x0, y0], "end": [x1, y1]})
        size = _num(SECTION_TITLE_SIZE)
        tx = {"left": x0 + SECTION_TITLE_SIZE, None: (x0 + x1) / 2,
              "right": x1 - SECTION_TITLE_SIZE}[justify]
        ty = y0 + SECTION_TITLE_SIZE if edge == "top" else y1 - SECTION_TITLE_SIZE
        just = [ks.atom(j) for j in (justify, edge) if j]
        title_node = _node("text", ks.atom(str(name).strip(), quoted=True),
                           _at_node([tx, ty, 0]),
                           _node("effects", _node("font", _node("size", size, size)),
                                 _node("justify", *just),
                                 _node("href", ks.atom(SECTION_MARKER + ks.value(rect, "uuid"),
                                                       quoted=True))),
                           _uuid_node())
        return self.add_items("add-section", [rect, title_node], save=save)

    def section_move_ops(self, section_id, dx, dy):
        """Ops that shift a section's box, its title and its member parts."""
        sec = next((s for s in self.sections() if s["id"] == section_id), None)
        if sec is None:
            return None
        ops = []
        for uid, head, shift in ((sec["id"], "rectangle", ("start", "end")),
                                 (sec["title_id"], "text", ())):
            node = ks.parse(ks.dumps(self.find(uid)))
            for key in shift:
                kid = ks.child(node, key)
                kid[1], kid[2] = _num(float(kid[1].text) + dx), _num(float(kid[2].text) + dy)
            if head == "text":
                kid = ks.child(node, "at")
                kid[1], kid[2] = _num(float(kid[1].text) + dx), _num(float(kid[2].text) + dy)
            ops.append({"kind": "replace", "uuid": uid, "sexpr": ks.dumps(node)})
        for spec in self.items()["symbols"]:
            if spec["reference"] in sec["members"]:
                ops.append({"kind": "set-symbol-at", "uuid": spec["uuid"],
                            "at": [spec["at"][0] + dx, spec["at"][1] + dy, spec["rot"]]})
        return ops

    # ---- model-level edit ops (task M2 vocabulary) ----------------------- #

    def place_symbol(self, lib_id, at, rot=0.0, reference="", value=None,
                     properties=None, pins=None, lib_symbol=None,
                     unit=1, fields=None, save=True):
        if lib_symbol is not None:
            self.add_lib_symbol(lib_symbol)
        if pins is None and lib_symbol is not None:
            pins = pin_numbers(lib_symbol)
        if pins is None and self._lib_entry(lib_id) is not None:
            pins = pin_numbers(self._lib_entry(lib_id))
        spec = {"kind": "symbol", "lib_id": lib_id,
                "at": [float(at[0]), float(at[1]), float(rot)],
                "reference": reference,
                "value": value if value is not None else lib_id.split(":")[-1],
                "properties": dict(properties or {}), "pins": list(pins or []),
                "unit": unit}
        if fields:
            spec["fields"] = fields
        seq = self.edit("place-symbol",
                        [{"kind": "add-symbols", "symbols": [spec]}],
                        save=save)
        if save and not self._dry and self.project and ":" in lib_id:
            # ERC resolves the symbol's library through the project table
            try:
                import project_new
                project_new.ensure_library(self.project, lib_id.split(":", 1)[0])
                project_new.ensure_for_footprint(self.project, (properties or {}).get("Footprint"))
            except (OSError, ValueError, ImportError):
                pass                        # a table problem never fails a placement
        return seq

    def next_reference(self, prefix):
        """First free <prefix><n> among the placed symbols (#PWR01, #FLG02)."""
        used = {self._prop(node, "Reference") for node in ks.children(self.tree, "symbol")}
        n = 1
        while "%s%02d" % (prefix, n) in used:
            n += 1
        return "%s%02d" % (prefix, n)

    def place_power_symbol(self, name, at, rot=0.0, reference=None,
                           lib_symbol=None, fields=None, save=True):
        """Power/ground symbol: a power:<name> symbol with Value = name.

        Without a reference it takes the next free #PWRnn (#FLGnn for a
        flag), as eeschema's annotation would."""
        if reference is None:
            reference = self.next_reference("#FLG" if name in FLAG_NAMES else "#PWR")
        if lib_symbol is None:
            lib_symbol = power_lib_symbol(name, self.project)
        return self.place_symbol("power:%s" % name, at, rot=rot,
                                 reference=reference, value=name,
                                 properties={"Reference": reference,
                                             "Value": name},
                                 lib_symbol=lib_symbol,
                                 fields=fields if fields is not None
                                 else power_fields(lib_symbol, at, rot),
                                 save=save)

    def _lib_entry(self, lib_id):
        lib = self.lib_symbols()
        for kid in (ks.children(lib, "symbol") if lib is not None else []):
            if len(kid) > 1 and kid[1].text == lib_id:
                return kid
        return None

    def move_symbol(self, item_uuid, to=None, dx=0.0, dy=0.0, save=True):
        node = self._item(item_uuid, "symbol")
        geom = self._geom(node)
        at = list(geom["at"]) + [geom["rot"]]
        if to is not None:
            at[0], at[1] = float(to[0]), float(to[1])
        else:
            at[0] += float(dx)
            at[1] += float(dy)
        return self.edit("move-symbol",
                         [{"kind": "set-symbol-at", "uuid": item_uuid,
                           "at": at}], save=save)

    def rotate_symbol(self, item_uuid, degrees, save=True):
        node = self._item(item_uuid, "symbol")
        geom = self._geom(node)
        rot = (geom["rot"] + float(degrees)) % 360.0
        return self.edit("rotate-symbol",
                         [{"kind": "set-symbol-at", "uuid": item_uuid,
                           "at": [geom["at"][0], geom["at"][1], rot]}],
                         save=save)

    def delete_symbol(self, item_uuid, save=True):
        return self.delete_items([item_uuid], save=save)

    def draw_wire(self, start, end, save=True):
        spec = {"kind": "wire", "points": [[float(start[0]), float(start[1])],
                                          [float(end[0]), float(end[1])]]}
        return self.edit("draw-wire", [{"kind": "add-wires", "wires": [spec]}],
                         save=save)

    def delete_wire(self, item_uuid, save=True):
        return self.delete_items([item_uuid], save=save)

    def add_net_label(self, text, at, rot=0.0, kind="local", shape=None, save=True):
        spec = {"kind": "label", "label_kind": kind, "shape": shape, "text": str(text),
                "at": [float(at[0]), float(at[1]), float(rot)]}
        return self.edit("add-net-label",
                         [{"kind": "add-labels", "labels": [spec]}], save=save)

    def add_drawing(self, kind, spec, save=True):
        return self.add_items("add-" + kind, [drawing_node(dict(spec, kind=kind))], save=save)

    def set_item_text(self, item_uuid, text, save=True):
        node = self.find(item_uuid)
        if node is None or node.head not in ("text", "text_box", "label", "global_label", "hierarchical_label"):
            raise ValueError("not a text item: %s" % item_uuid)
        new = ks.parse(ks.dumps(node))
        new[1] = ks.atom(str(text), quoted=True)
        return self.replace_items("set-text", [new], save=save)

    # ---- comments (carrier format: netloomcore/schematic/comments.py) ---- #

    def _comment_box(self, anchors):
        """Bounding box of anchored items, measured like the document does."""
        sch = sch_load.load_tree(self.tree)
        box = geom.BBox()
        wanted = set(anchors)
        for sym in sch.symbols:
            if sym.uuid in wanted:
                resolved = resolve_symbol(sym, sch.lib_symbols.get(sym.cache_key))
                b = resolved["bbox"]
                box.add((b[0], b[1])).add((b[2], b[3]))
                for f in resolved["fields"]:
                    if not f["hidden"]:
                        box.add(tuple(f["at"]))
        for w in sch.wires:
            if w.uuid in wanted:
                for p in w.pts:
                    box.add(p)
        for e in sch.bus_entries:
            if e.uuid in wanted:
                box.add(e.at).add(geom.add(e.at, e.size))
        for item in sch.labels + sch.texts:
            if item.uuid in wanted:
                box.add(item.at, 1.27)
        for g in sch.graphics:
            if g.uuid in wanted:
                box.merge(sheet_graphic(g)[1])
        for s in sch.sheets:
            if s.uuid in wanted:
                box.add(s.at).add(geom.add(s.at, s.size))
        for item in sch.junctions + sch.no_connects + sch.images:
            if item.uuid in wanted:
                box.add(item.at)
        if box.empty:
            raise ValueError("anchors have no extent")
        return box.to_list()

    def _comment(self, comment_id):
        """(carrier node, payload) of a readable comment."""
        for carrier in sch_load.load_tree(self.tree).carriers:
            payload = sch_comments.decode(carrier.text)
            if payload and payload["id"] == comment_id:
                return carrier.node, payload
        raise ValueError("no comment %s" % comment_id)

    @staticmethod
    def _message(text, author="user"):
        if not isinstance(text, str) or not text.strip():
            raise ValueError("a comment message needs text")
        if author not in ("user", "agent"):
            raise ValueError("a comment author is user or agent")
        out = {"text": text, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if author == "agent":                 # a message without an author is the user's
            out["author"] = "agent"
        return out

    def add_comment(self, anchors, text, save=True):
        """New comment on `anchors`; returns (seq, comment id)."""
        message = self._message(text)
        if not isinstance(anchors, list) or not anchors:
            raise ValueError("a comment needs at least one anchor")
        loaded = sch_load.load_tree(self.tree)
        carriers = {c.uuid for c in loaded.carriers}
        known = self.item_nodes()
        for a in anchors:
            if a not in known or a in carriers:
                raise ValueError("cannot anchor a comment to %s" % a)
        payload = {"id": str(_uuid.uuid4()), "anchors": list(anchors),
                   "bbox": self._comment_box(anchors), "thread": [message],
                   "resolved": False}
        paper = loaded.paper
        kids = [ks.atom(sch_comments.sexpr_quote(sch_comments.encode(payload)), quoted=True)]
        if int(ks.value(self.tree, "version") or 0) >= 20231120:
            kids.append(_node("exclude_from_sim", ks.atom("no")))
        kids += [_at_node([paper["w"] + COMMENT_MARGIN, paper["h"] + COMMENT_MARGIN, 0]),
                 _font_effects(hide=True), _uuid_node()]
        node = _node("text", *kids)
        item = {"sexpr": ks.dumps(node)}
        tail = ks.child(self.tree, "sheet_instances")
        if tail is not None:
            item["index"] = self.tree.index(tail)
        seq = self.edit("add-comment", [{"kind": "add-items", "items": [item]}], save=save)
        return seq, payload["id"]

    def _update_comment(self, name, comment_id, change, save):
        node, payload = self._comment(comment_id)
        change(payload)
        new = ks.parse(ks.dumps(node))
        new[1] = ks.atom(sch_comments.sexpr_quote(sch_comments.encode(payload)), quoted=True)
        return self.replace_items(name, [new], save=save)

    def reply_comment(self, comment_id, text, save=True, author="user"):
        message = self._message(text, author)
        return self._update_comment("comment-reply", comment_id,
                                    lambda p: p["thread"].append(message), save)

    def set_comment_resolved(self, comment_id, resolved, save=True):
        return self._update_comment(
            "comment-resolve" if resolved else "comment-reopen", comment_id,
            lambda p: p.__setitem__("resolved", resolved), save)

    def rename_net_label(self, item_uuid, text, save=True):
        return self.edit("rename-net-label",
                         [{"kind": "set-label-text", "uuid": item_uuid,
                           "text": str(text)}], save=save)

    def set_symbol_fields(self, item_uuid, fields, save=True):
        """{name: value | None} in one undo step (None removes the field)."""
        self._item(item_uuid, "symbol")
        ops = [{"kind": "set-symbol-field", "uuid": item_uuid, "name": k,
                "value": v} for k, v in fields.items()]
        return self.edit("set-fields", ops, save=save)

    def set_symbols_fields(self, uuids, fields, save=True):
        """The same {name: value | None} on several symbols, in one undo step."""
        for item_uuid in uuids:
            self._item(item_uuid, "symbol")
        ops = [{"kind": "set-symbol-field", "uuid": u, "name": k, "value": v}
               for u in uuids for k, v in fields.items()]
        return self.edit("set-fields", ops, save=save)

    def set_field_positions(self, item_uuid, positions, save=True):
        """{name: [x, y, angle]} in one undo step."""
        self._item(item_uuid, "symbol")
        ops = [{"kind": "set-field-at", "uuid": item_uuid, "name": k, "at": list(v)}
               for k, v in positions.items()]
        return self.edit("reset-fields", ops, save=save)

    def add_no_connect(self, at, save=True):
        spec = {"kind": "no_connect",
                "at": [float(at[0]), float(at[1])]}
        return self.edit("add-no-connect",
                         [{"kind": "add-noconnects", "noconnects": [spec]}],
                         save=save)

    def delete_no_connect(self, item_uuid, save=True):
        return self.delete_items([item_uuid], save=save)

    def delete_items(self, uuids, save=True):
        return self.edit("delete-items", [{"kind": "delete",
                                           "uuids": list(uuids)}], save=save)

    def _item(self, item_uuid, head):
        node = self.find(item_uuid)
        if node is None or node.head != head:
            raise ValueError("not a %s uuid: %s" % (head, item_uuid))
        return node

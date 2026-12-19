"""The scope of one agent turn: which parts and nets the user named.

A turn's scope is a set of ref designators and net names taken from the
selected item ids, the @-mentions and the refs / net names in the prompt that
exist in the design. An edit that touches a part or net outside a non-empty
scope is parked as a flagged ghost instead of being auto-applied
(agent_core._edit); an empty scope changes nothing.
"""

import os
import re

import netloom as ev

# sentence punctuation and quotes separate words; + - / . _ # ~ stay in a name
# "R", "LED" or "Battery" in a sentence is no library part; "BH1750FVI-TR" is: a
# type number has a digit in it and some length
PART_NAME_MIN = 5
_WORD = re.compile(r"[^\s,;:!?()\[\]{}\"'<>=]+")
_VERBS = {"move-items": "moves", "rotate-items": "rotates", "delete-items": "deletes",
          "move-track-endpoint": "reroutes", "set-track-width": "changes",
          "set-value": "changes", "set-footprint": "changes",
          "set-part-flags": "changes", "set-field": "changes", "move-field": "moves",
          "move-text": "moves", "hide-texts": "changes",
          "rename-net": "renames", "connect-pins": "connects",
          "disconnect-pin": "disconnects", "delete-part": "deletes",
          "swap-symbol": "changes", "set-zone-outline": "reshapes",
          "set-footprint-props": "changes", "set-footprint-model": "changes"}
_REASON_NAMES = 3


def key(name):
    """canonical form for comparing refs / net names ('/GND' == 'gnd')."""
    return str(name).strip().lstrip("/").upper()


def _pt(point):
    return (round(float(point[0]), 2), round(float(point[1]), 2))


class _Index:
    """refs, nets, item owners and pin locations of a project's design files."""

    def __init__(self, project_dir):
        self.refs, self.nets, self.owner, self.points = {}, {}, {}, {}
        self.parts = {}                 # library part name -> the references that use it
        for name in sorted(os.listdir(project_dir)):
            path = os.path.join(project_dir, name)
            try:
                if name.endswith(".kicad_sch"):
                    self._sch(name, path)
                elif name.endswith(".kicad_pcb"):
                    self._pcb(name, path)
            except Exception:           # an unreadable file only narrows the scope
                continue

    def _ref(self, ref, uuid=None):
        self.refs[key(ref)] = ref
        if uuid:
            self.owner[uuid] = ref

    def _net(self, net, uuid=None):
        if net:
            self.nets.setdefault(key(net), net)
            if uuid:
                self.owner[uuid] = net

    def _at(self, file, point, ref, net):
        self.points.setdefault(file, {}).setdefault(_pt(point), []).append((ref, net))

    def _sch(self, file, path):
        from netloomcore.schematic import document
        doc, _ = document.load_document(path)
        for net in doc.get("nets") or []:
            for uuid in net.get("items") or []:
                self._net(net.get("name"), uuid)
            self._net(net.get("name"))
        names = {net["id"]: net["name"] for net in doc.get("nets") or []}
        for sym in doc.get("symbols") or []:
            self._ref(sym["ref"], sym["uuid"])
            part = str(sym.get("lib_id") or "").split(":")[-1]
            if len(part) >= PART_NAME_MIN and any(c.isdigit() for c in part) \
                    and not sym.get("power"):
                self.parts.setdefault(key(part), set()).add(sym["ref"])
            for pin in sym.get("pins") or []:
                self._at(file, pin["at"], sym["ref"], names.get(pin.get("net"), ""))

    def _pcb(self, file, path):
        model = ev.model_edit_model("pcb", path)
        for fp in model.footprints():
            self._ref(fp["reference"], fp["uuid"])
        items = model.items()
        for pad in items.get("pads") or []:
            self._ref(pad["ref"], pad["uuid"])
            self._net(pad.get("net"))
            self._at(file, pad["at"], pad["ref"], pad.get("net"))
        for seg in items.get("segments") or []:
            self._net(seg.get("net"), seg["uuid"])
            for end in ("start", "end"):
                self._at(file, seg[end], None, seg.get("net"))
        for via in items.get("vias") or []:
            self._net(via.get("net"), via["uuid"])
            self._at(file, via["at"], None, via.get("net"))


def _words(text):
    for word in _WORD.findall(str(text or "")):
        word = word.lstrip("@")
        yield word
        yield word.strip(".-")
        yield word.split(".")[0]
        yield from re.split(r"[-/]", word)


# How the prompt of a resumed run starts (view_chat.resume). Its handoff notes
# name parts and nets in passing: they are the agent's own words, not the
# user's choice of what may change, so such a turn has no scope.
RESUME_LEAD = "Your previous run on this thread paused before it was finished."


def build_scope(project_dir, text, items=None, mentions=None):
    """prompt text + selected ids + @-mentions ({"kind", "name"})
    -> {ref / net names that exist in the design}."""
    if str(text or "").startswith(RESUME_LEAD):
        return set()
    index = _Index(project_dir)
    scope = set()
    named = [m.get("name") for m in mentions or () if isinstance(m, dict)]
    for word in list(_words(text)) + [n for n in named if n]:
        k = key(word)
        for known in (index.refs, index.nets):
            if k and k in known:
                scope.add(known[k])
        scope.update(index.parts.get(k, ()))    # a library part by name: the parts that use it
    for uuid in items or ():
        if str(uuid) in index.owner:
            scope.add(index.owner[str(uuid)])
    return scope


def _claims(project_dir, request):
    """what an edit touches: a list of tuples; naming any one of a tuple's
    names covers it (a pin a new wire ends on is covered by its part or net)."""
    index = _Index(project_dir)
    args = request.get("args") or {}
    out = []

    def owned(uuid):
        if uuid in index.owner:
            out.append((index.owner[uuid],))

    for uuid in args.get("ids") or []:
        ref = index.refs.get(key(str(uuid)))       # hide-texts also takes references
        if ref:
            out.append((ref,))
        else:
            owned(uuid)
    if args.get("segment"):
        owned(args["segment"])
    for name in ("ref", "pin", "a", "b"):          # the net-aware sch ops name parts
        ref = index.refs.get(key(str(args.get(name) or "").split(".")[0]))
        if ref:
            out.append((ref,))
    for name in ("from", "to", "net"):             # "net": a board via or zone on it
        if args.get(name) and key(args[name]) in index.nets:
            out.append((index.nets[key(args[name])],))
    if args.get("id"):
        ref = index.refs.get(key(args["id"]))
        if ref:
            out.append((ref,))
        else:
            owned(args["id"])
    net = args.get("name") if request["op"] == "add-power" else \
        args.get("text") if request["op"] == "add-label" else None
    if net and key(net) in index.nets:
        out.append((index.nets[key(net)],))
    points = args.get("points") or ([args["at"]] if request["op"] == "add-via" else [])
    if request["op"] in ("add-wire", "add-track", "add-via"):
        for point in points:
            for ref, net in index.points.get(request["file"], {}).get(_pt(point), []):
                claim = tuple(n for n in (net, ref) if n)
                if claim:
                    out.append(claim)
    return out


def touched(project_dir, request):
    """names of the parts / nets a validated edit request touches."""
    return {claim[0] for claim in _claims(project_dir, request)}


def violation(project_dir, request, scope):
    """one-line reason when the edit leaves the scope, else None."""
    if not scope:
        return None
    wanted = {key(n) for n in scope}
    outside = []
    for claim in _claims(project_dir, request):
        if not any(key(n) in wanted for n in claim) and claim[0] not in outside:
            outside.append(claim[0])
    if not outside:
        return None
    shown = ", ".join(outside[:_REASON_NAMES])
    if len(outside) > _REASON_NAMES:
        shown += " +%d more" % (len(outside) - _REASON_NAMES)
    verb = _VERBS.get(request["op"], "adds to" if request["op"].startswith("add-")
                      else "touches")
    return "%s %s, not named in this request" % (verb, shown)

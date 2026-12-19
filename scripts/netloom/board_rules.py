"""Board rules: net classes from .kicad_pro + the routing subset of .kicad_dru.

Feeds the router and the live-DRC preview, and the server-side route
validation. This is a *resolver*, not an editor: board setup UI stays with
phase 5 (board shapes / setup).

Supported custom-rule surface (the constraints a router needs):
    clearance, track_width, via_diameter, via_drill  (min / opt)
    conditions over A.NetClass, A.NetName, A.Layer, A.Type (track|via)
    operators: && || ! == != parentheses, string literals

KiCad precedence: a custom rule overrides the net class; among custom rules
the last one that matches wins per constraint (ponytail: not KiCad's full
specificity ladder - that ladder is rare in real boards, revisit when a
board's DRC disagrees with the preview).
"""

import fnmatch
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import board_dru  # noqa: E402
import kicad_sexpr as ks  # noqa: E402

DEFAULTS = {
    "name": "Default",
    "clearance": 0.2,
    "track_width": 0.2,
    "via_diameter": 0.6,
    "via_drill": 0.3,
}

CONSTRAINTS = {
    "clearance": "clearance",
    "track_width": "track_width",
    "via_diameter": "via_diameter",
    "via_drill": "via_drill",
}

_IDENT_RE = re.compile(r"A\.(NetClass|NetName|Layer|Type)\b")


class _CondError(ValueError):
    pass


def _tokenize(text):
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
            continue
        if c in "()":
            out.append(c)
            i += 1
            continue
        if text.startswith("&&", i) or text.startswith("||", i):
            out.append(text[i:i + 2])
            i += 2
            continue
        if text.startswith("==", i) or text.startswith("!=", i):
            out.append(text[i:i + 2])
            i += 2
            continue
        if c == "!":
            out.append(c)
            i += 1
            continue
        if c in "'\"":
            j = i + 1
            while j < n and text[j] != c:
                j += 1
            out.append(("str", text[i + 1:j]))
            i = j + 1
            continue
        m = _IDENT_RE.match(text, i)
        if m:
            out.append(("field", m.group(1)))
            i = m.end()
            continue
        raise _CondError("unexpected %r in condition" % c)
    return out


class _CondParser:
    def __init__(self, toks):
        self.toks = toks
        self.i = 0

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self):
        t = self.peek()
        self.i += 1
        return t

    def parse(self):
        v = self.or_()
        if self.i != len(self.toks):
            raise _CondError("trailing tokens in condition")
        return v

    def or_(self):
        v = self.and_()
        while self.peek() == "||":
            self.take()
            v = ("||", v, self.and_())
        return v

    def and_(self):
        v = self.not_()
        while self.peek() == "&&":
            self.take()
            v = ("&&", v, self.not_())
        return v

    def not_(self):
        if self.peek() == "!":
            self.take()
            return ("!", self.not_())
        return self.primary()

    def primary(self):
        if self.peek() == "(":
            self.take()
            v = self.or_()
            if self.take() != ")":
                raise _CondError("missing ) in condition")
            return v
        field = self.take()
        op = self.take()
        val = self.take()
        if not (isinstance(field, tuple) and field[0] == "field"
                and op in ("==", "!=") and isinstance(val, tuple)
                and val[0] == "str"):
            raise _CondError("expected A.Field == value in condition")
        return ("cmp", field[1], op, val[1])


def parse_condition(text):
    """Condition string -> evaluable tree."""
    if not text:
        return True
    return _CondParser(_tokenize(text)).parse()


def eval_condition(tree, ctx):
    if tree is True:
        return True
    if tree is None:
        return False
    kind = tree[0]
    if kind == "cmp":
        _, field, op, val = tree
        got = ctx.get(field, "")
        return got == val if op == "==" else got != val
    if kind == "!":
        return not eval_condition(tree[1], ctx)
    if kind in ("&&", "||"):
        left = eval_condition(tree[1], ctx)
        if kind == "&&" and not left:
            return False
        if kind == "||" and left:
            return True
        return eval_condition(tree[2], ctx)
    raise _CondError("bad tree %r" % (tree,))


# --------------------------------------------------------------------------- #
# net classes (.kicad_pro JSON)
# --------------------------------------------------------------------------- #

def _classes(pro):
    settings = pro.get("net_settings") or {}
    out = []
    for c in settings.get("classes") or []:
        out.append({
            "name": str(c.get("name") or "Default"),
            "clearance": float(c.get("clearance", DEFAULTS["clearance"])),
            "track_width": float(c.get("track_width", DEFAULTS["track_width"])),
            "via_diameter": float(c.get("via_diameter", DEFAULTS["via_diameter"])),
            "via_drill": float(c.get("via_drill", DEFAULTS["via_drill"])),
        })
    if not out:
        out.append(dict(DEFAULTS))
    return out


def _patterns(pro):
    """[(pattern, class name)] from KiCad 8/9 netclass_patterns or a
    netclass_assignments dict (net name -> class) or list."""
    settings = pro.get("net_settings") or {}
    out = []
    for p in settings.get("netclass_patterns") or []:
        if isinstance(p, dict):
            pat, nc = p.get("pattern"), p.get("netclass")
            if pat and nc:
                out.append((str(pat), str(nc)))
    assignments = settings.get("netclass_assignments")
    if isinstance(assignments, dict):
        for net, nc in assignments.items():
            out.append((str(net), str(nc)))
    elif isinstance(assignments, list):
        for p in assignments:
            if isinstance(p, dict) and p.get("pattern") and p.get("netclass"):
                out.append((str(p["pattern"]), str(p["netclass"])))
    return out


def _class_for(class_map, patterns, net):
    for pat, nc in patterns:
        if fnmatch.fnmatchcase(net or "", pat):
            return class_map.get(nc)
    return None


# --------------------------------------------------------------------------- #
# custom rules (.kicad_dru s-expressions)
# --------------------------------------------------------------------------- #

def _dru_rules(text):
    """([(name, {kind: min_value}, condition_tree)], [(name, reason)]) in
    file order; the second list records rules dropped as unsupported."""
    out, dropped = [], []
    text = board_dru.strip(text)       # Netloom's marked diff-pair rules never touch clearance
    try:
        tree = ks.parse("(rules %s)" % text)
    except Exception:
        return out, [("(file)", "unparsable dru")]
    for node in tree[1:] if isinstance(tree, ks.Node) else []:
        if not isinstance(node, ks.Node) or node.head != "rule":
            continue
        name = next((a.text for a in node[1:]
                     if isinstance(a, ks.Atom) and a.quoted), "")
        if name.startswith("netloom-fab-"):
            continue                    # fab minimums are for KiCad's DRC only
        constraints, condition, unsupported = {}, True, []
        for kid in node[1:]:
            if not isinstance(kid, ks.Node):
                continue
            if kid.head == "constraint":
                kind = kid[1].text if len(kid) > 1 and isinstance(kid[1], ks.Atom) else ""
                val = None
                for c in kid[1:]:
                    if isinstance(c, ks.Node) and c.head in ("min", "opt"):
                        try:
                            val = float(c[1].text)
                        except (IndexError, ValueError, AttributeError):
                            val = None
                        break
                key = CONSTRAINTS.get(kind)
                if key and val is not None:
                    constraints[key] = val
                elif kind:
                    unsupported.append(kind)
            elif kid.head == "condition":
                atoms = [a.text for a in kid[1:] if isinstance(a, ks.Atom)]
                try:
                    condition = parse_condition(atoms[0] if atoms else "")
                except _CondError:
                    condition = None
        if unsupported:
            dropped.append((name, "unsupported constraints: %s" % ", ".join(unsupported)))
            continue
        if not constraints:
            continue
        if condition is None:
            dropped.append((name, "unparsable condition"))
            continue
        out.append((name, constraints, condition))
    return out, dropped


# --------------------------------------------------------------------------- #
# resolver
# --------------------------------------------------------------------------- #

class RuleSet:
    """Resolved rules of one project; cached by file mtimes."""

    def __init__(self, project_dir):
        self.project = project_dir
        self.classes = [dict(DEFAULTS)]
        self.patterns = []
        self.custom = []
        self.dropped = []
        self.sources = {"pro": False, "dru": False}
        self._class_map = {}
        self._load()

    def _load(self):
        hits = sorted(glob.glob(os.path.join(self.project, "*.kicad_pro")))
        pro_path = hits[0] if hits else None
        if pro_path:
            try:
                with open(pro_path, encoding="utf-8") as fh:
                    pro = json.load(fh)
                self.classes = _classes(pro)
                self.patterns = _patterns(pro)
                self.sources["pro"] = True
            except (OSError, ValueError):
                pass
        self._class_map = {c["name"]: c for c in self.classes}
        base = os.path.splitext(pro_path)[0] if pro_path else None
        dru_path = (base + ".kicad_dru") if base else None
        if not dru_path or not os.path.isfile(dru_path):
            found = sorted(glob.glob(os.path.join(self.project, "*.kicad_dru")))
            dru_path = found[0] if found else None
        if dru_path:
            try:
                with open(dru_path, encoding="utf-8") as fh:
                    self.custom, self.dropped = _dru_rules(fh.read())
                self.sources["dru"] = True
            except OSError:
                pass

    def class_of(self, net):
        return _class_for(self._class_map, self.patterns, net) or self.classes[0]

    def defaults(self):
        return dict(self.classes[0])

    def for_net(self, net, layer=None, kind="track"):
        """Per-net resolved values: class defaults + matching custom rules
        (last one wins per constraint)."""
        base = self.class_of(net) or self.classes[0]
        out = dict(base)
        out.setdefault("class", out.get("name"))
        for _name, constraints, tree in self.custom:
            ctx = {"NetClass": out["name"], "NetName": net or "",
                   "Layer": layer or "", "Type": kind}
            if eval_condition(tree, ctx):
                out.update(constraints)
        return out

    def clearance(self, net, layer=None, kind="track"):
        return float(self.for_net(net, layer, kind)["clearance"])

    def pair_clearance(self, net_a, net_b, layer=None, kind="track"):
        """KiCad pair semantics: max of both nets' resolved clearances."""
        return max(self.clearance(net_a or "", layer, kind),
                   self.clearance(net_b or "", layer, kind))

    def summary(self, nets, copper=None):
        """The API payload: classes, custom rules, defaults and one
        server-resolved per-(net,layer) table. `approx` is set when any
        custom rule was dropped (the client shows it; the server refuses
        non-force edits while it is set)."""
        keys = ("class", "clearance", "track_width", "via_diameter", "via_drill")
        classes = [{k: c[k] for k in ("name", "clearance", "track_width",
                                      "via_diameter", "via_drill")}
                   for c in self.classes]
        custom = [{"name": name, "condition": _tree_text(tree),
                   "constraints": dict(constraints)}
                  for name, constraints, tree in self.custom]
        by_net_layer = {}
        for net in nets:
            net = net or ""
            via_vals = self.for_net(net, kind="via")
            via = {k: via_vals[k] for k in ("via_diameter", "via_drill")}
            per_layer = {}
            for layer in copper or ("F.Cu", "B.Cu"):
                vals = self.for_net(net, layer=layer, kind="track")
                per_layer[layer] = {k: vals[k] for k in keys}
                per_layer[layer].update(via)
            by_net_layer[net] = per_layer
        defaults = dict(self.defaults())
        defaults.setdefault("class", defaults.get("name"))
        return {"classes": classes, "custom": custom, "by_net_layer": by_net_layer,
                "defaults": {k: defaults[k] for k in keys},
                "sources": dict(self.sources),
                "approx": bool(self.dropped),
                "dropped": [{"name": n, "reason": r} for n, r in self.dropped]}


def _tree_text(tree):
    if tree is True:
        return ""
    if tree[0] == "cmp":
        return "A.%s %s %s" % (tree[1], tree[2], repr(tree[3]))
    if tree[0] == "!":
        return "!%s" % _tree_text(tree[1])
    return "%s %s %s" % (_tree_text(tree[1]), tree[0], _tree_text(tree[2]))


# --------------------------------------------------------------------------- #
# cache + public helpers
# --------------------------------------------------------------------------- #

_CACHE = {}


def rules_for(project_dir):
    key = os.path.realpath(project_dir)
    stamps = []
    for pat in ("*.kicad_pro", "*.kicad_dru"):
        for path in sorted(glob.glob(os.path.join(key, pat))):
            try:
                st = os.stat(path)
                stamps.append((path, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
    entry = _CACHE.get(key)
    if entry is not None and entry[0] == stamps:
        return entry[1]
    rs = RuleSet(key)
    _CACHE[key] = (stamps, rs)
    return rs


def attach(project_dir, doc):
    """Add `rules` (classes, custom, defaults, by_net_layer, approx) to a
    resolved board document dict."""
    rs = rules_for(project_dir)
    doc["rules"] = rs.summary(doc.get("nets") or [], doc.get("copper"))
    return doc


def clearance_for(project_dir, net, net_b=None, layer=None, kind="track"):
    """Clearance for one net, or KiCad pair semantics when net_b is given."""
    rs = rules_for(project_dir)
    if net_b is None:
        return rs.clearance(net or "", layer, kind)
    return rs.pair_clearance(net or "", net_b or "", layer, kind)


def defaults_for(project_dir, net, layer=None, kind="track"):
    return rules_for(project_dir).for_net(net or "", layer, kind)

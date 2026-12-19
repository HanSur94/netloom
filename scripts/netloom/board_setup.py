"""Board setup: design rules, net classes, layer count, stackup, mask and paste.

One model for the Board Setup dialog and the agent's design.set-* tools:

    read(pcb_path)                    -> what the project and the board say now
    validate(patch)                   -> the patch, checked and normalised
    apply(model, patch)               -> writes it; {changed, seq, pro}

Where things live (as KiCad keeps them):
    <name>.kicad_pro  board.design_settings.rules   the minimums DRC checks
                      net_settings.classes          net classes (incl. diff pair width / gap)
                      net_settings.netclass_patterns  which nets belong to a class
    <name>.kicad_dru  Netloom-marked rules          confirmed differential pairs (board_dru.py)
    <name>.kicad_pcb  (layers ...)                  the copper layers
                      (setup (stackup ...) ...)     stackup, mask and paste
                      (general (thickness ...))     board thickness

The board part is ONE ledger entry (one undo in the editor). The project file
is not on the undo ledger: its previous text is kept as .netloom/<name>.kicad_pro.bak.
board_rules.py stays the reader that DRC previews and the router use.

A patch (every key optional):
    {"preset": "jlcpcb-2l",
     "rules": {"min_clearance": 0.15, ...},
     "classes": [{name, clearance, track_width, via_diameter, via_drill,
                  diff_pair_width?, diff_pair_gap?, nets: [patterns]}],   whole list
     "netclass": {...one class as above...},                               add or update one
     "pairs": [{base, positive?, negative?, gap?, uncoupled_max?, skew_max?}],   whole confirmed set
     "layers": 2 | 4 | 6 | 8,
     "stackup": [{"name": "F.Cu", "thickness": 0.035, "material"?, "epsilon_r"?}],
     "mask": {"pad_to_mask_clearance": 0.05, "solder_mask_min_width": 0.1,
              "pad_to_paste_clearance": 0, "pad_to_paste_clearance_ratio": 0}}
"""

import copy
import fnmatch
import glob
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, REPO):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import board_dru  # noqa: E402
import board_rules  # noqa: E402
import common  # noqa: E402
import fab_rules  # noqa: E402
import diff_pairs  # noqa: E402
from netloomcore import sexpr as ks  # noqa: E402

# ours -> (key in board.design_settings.rules, KiCad's default, upper bound mm)
RULES = {
    "min_clearance": ("min_clearance", 0.0, 10.0),
    "min_track_width": ("min_track_width", 0.0, 10.0),
    "min_via_diameter": ("min_via_diameter", 0.5, 10.0),
    "min_via_drill": ("min_through_hole_diameter", 0.3, 10.0),
    "min_annular_width": ("min_via_annular_width", 0.1, 5.0),
    "min_hole_to_hole": ("min_hole_to_hole", 0.25, 10.0),
    "min_hole_clearance": ("min_hole_clearance", 0.25, 10.0),
    "min_copper_edge_clearance": ("min_copper_edge_clearance", 0.5, 10.0),
}
CLASS_NUMS = {                 # field -> (lowest, highest) mm
    "clearance": (0.0, 10.0), "track_width": (0.01, 25.0),
    "via_diameter": (0.1, 25.0), "via_drill": (0.05, 25.0),
    "diff_pair_width": (0.01, 25.0), "diff_pair_gap": (0.0, 25.0),
}
CLASS_REQUIRED = ("clearance", "track_width", "via_diameter", "via_drill")
CLASS_TEMPLATE = {
    "bus_width": 12, "clearance": 0.2, "diff_pair_gap": 0.25, "diff_pair_via_gap": 0.25,
    "diff_pair_width": 0.2, "line_style": 0, "microvia_diameter": 0.3, "microvia_drill": 0.1,
    "name": "Default", "pcb_color": "rgba(0, 0, 0, 0.000)", "priority": 2147483647,
    "schematic_color": "rgba(0, 0, 0, 0.000)", "track_width": 0.2, "tuning_profile": "",
    "via_diameter": 0.6, "via_drill": 0.3, "wire_width": 6,
}
CLASS_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.+-]{0,39}")
PATTERN_RE = re.compile(r"[A-Za-z0-9_.+\-/*?\[\]~{}()]{1,80}")
CLASSES_MAX, PATTERNS_MAX = 32, 64
PAIRS_MAX = 64
PAIR_NUMS = {"gap": (0.01, 10.0), "uncoupled_max": (0.0, 1000.0), "skew_max": (0.0, 100.0)}
PAIR_DEFAULTS = {"uncoupled_max": 5.0, "skew_max": 0.5}   # mm, when the pair gives none

LAYER_COUNTS = (2, 4, 6, 8)
MASK = {                       # (setup ...) child -> (lowest, highest)
    "pad_to_mask_clearance": (0.0, 1.0), "solder_mask_min_width": (0.0, 1.0),
    "pad_to_paste_clearance": (-1.0, 1.0), "pad_to_paste_clearance_ratio": (-0.5, 0.5),
}
STACK_THICKNESS = (0.001, 10.0)
STACK_EPS = (1.0, 20.0)

# Conservative starting values, not a guarantee: the fabs change their tables
# and their own pages disagree in places - check the page before ordering.
PRESETS = {
    "jlcpcb-2l": {
        "label": "JLCPCB, 1-2 layers, 1 oz", "layers": 2,
        "source": "https://jlcpcb.com/capabilities/pcb-capabilities", "checked": "2026-11",
        "rules": {"min_clearance": 0.127, "min_track_width": 0.127, "min_via_diameter": 0.6,
                  "min_via_drill": 0.3, "min_annular_width": 0.13, "min_hole_to_hole": 0.5,
                  "min_hole_clearance": 0.25, "min_copper_edge_clearance": 0.3}},
    "jlcpcb-4l": {
        "label": "JLCPCB, 4 layers, 1 oz outer", "layers": 4,
        "source": "https://jlcpcb.com/capabilities/pcb-capabilities", "checked": "2026-11",
        "rules": {"min_clearance": 0.1, "min_track_width": 0.1, "min_via_diameter": 0.5,
                  "min_via_drill": 0.2, "min_annular_width": 0.13, "min_hole_to_hole": 0.5,
                  "min_hole_clearance": 0.25, "min_copper_edge_clearance": 0.3}},
    "jlcpcb-6l": {
        "label": "JLCPCB, 6 layers, 1 oz outer", "layers": 6,
        "source": "https://jlcpcb.com/capabilities/pcb-capabilities", "checked": "2026-12",
        "rules": {"min_clearance": 0.1, "min_track_width": 0.1, "min_via_diameter": 0.5,
                  "min_via_drill": 0.2, "min_annular_width": 0.13, "min_hole_to_hole": 0.5,
                  "min_hole_clearance": 0.25, "min_copper_edge_clearance": 0.3}},
    "jlcpcb-8l": {
        "label": "JLCPCB, 8 layers, 1 oz outer", "layers": 8,
        "source": "https://jlcpcb.com/capabilities/pcb-capabilities", "checked": "2026-12",
        "rules": {"min_clearance": 0.1, "min_track_width": 0.1, "min_via_diameter": 0.5,
                  "min_via_drill": 0.2, "min_annular_width": 0.13, "min_hole_to_hole": 0.5,
                  "min_hole_clearance": 0.25, "min_copper_edge_clearance": 0.3}},
    "pcbway-2l": {
        "label": "PCBWay, standard, 1-2 layers", "layers": 2,
        "source": "https://www.pcbway.com/capabilities.html", "checked": "2026-11",
        "rules": {"min_clearance": 0.127, "min_track_width": 0.127, "min_via_diameter": 0.5,
                  "min_via_drill": 0.2, "min_annular_width": 0.15, "min_hole_to_hole": 0.28,
                  "min_hole_clearance": 0.15, "min_copper_edge_clearance": 0.3}},
}

STACK_2 = """(stackup
  (layer "F.SilkS" (type "Top Silk Screen"))
  (layer "F.Paste" (type "Top Solder Paste"))
  (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.035))
  (layer "dielectric 1" (type "core") (thickness 1.51) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "B.Cu" (type "copper") (thickness 0.035))
  (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
  (layer "B.Paste" (type "Bottom Solder Paste"))
  (layer "B.SilkS" (type "Bottom Silk Screen"))
  (copper_finish "None")
  (dielectric_constraints no))"""
STACK_4 = """(stackup
  (layer "F.SilkS" (type "Top Silk Screen"))
  (layer "F.Paste" (type "Top Solder Paste"))
  (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.035))
  (layer "dielectric 1" (type "prepreg") (thickness 0.2) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In1.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 2" (type "core") (thickness 1.075) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In2.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 3" (type "prepreg") (thickness 0.2) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "B.Cu" (type "copper") (thickness 0.035))
  (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
  (layer "B.Paste" (type "Bottom Solder Paste"))
  (layer "B.SilkS" (type "Bottom Silk Screen"))
  (copper_finish "None")
  (dielectric_constraints no))"""
# 1.6 mm, symmetric: SIG / GND / SIG / SIG / PWR / SIG is the usual use of it
STACK_6 = """(stackup
  (layer "F.SilkS" (type "Top Silk Screen"))
  (layer "F.Paste" (type "Top Solder Paste"))
  (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.035))
  (layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In1.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 2" (type "core") (thickness 0.5) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In2.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 3" (type "prepreg") (thickness 0.24) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In3.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 4" (type "core") (thickness 0.5) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In4.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 5" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "B.Cu" (type "copper") (thickness 0.035))
  (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
  (layer "B.Paste" (type "Bottom Solder Paste"))
  (layer "B.SilkS" (type "Bottom Silk Screen"))
  (copper_finish "None")
  (dielectric_constraints no))"""
# 1.6 mm, symmetric: SIG / GND / SIG / PWR / GND / SIG / GND / SIG. A starting
# point, not a fab stackup: the fab's own stackup table decides.
STACK_8 = """(stackup
  (layer "F.SilkS" (type "Top Silk Screen"))
  (layer "F.Paste" (type "Top Solder Paste"))
  (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
  (layer "F.Cu" (type "copper") (thickness 0.035))
  (layer "dielectric 1" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In1.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 2" (type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In2.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 3" (type "prepreg") (thickness 0.15) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In3.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 4" (type "core") (thickness 0.505) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In4.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 5" (type "prepreg") (thickness 0.15) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In5.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 6" (type "core") (thickness 0.2) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "In6.Cu" (type "copper") (thickness 0.0175))
  (layer "dielectric 7" (type "prepreg") (thickness 0.1) (material "FR4") (epsilon_r 4.5) (loss_tangent 0.02))
  (layer "B.Cu" (type "copper") (thickness 0.035))
  (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
  (layer "B.Paste" (type "Bottom Solder Paste"))
  (layer "B.SilkS" (type "Bottom Silk Screen"))
  (copper_finish "None")
  (dielectric_constraints no))"""
STACKS = {2: STACK_2, 4: STACK_4, 6: STACK_6, 8: STACK_8}


def inner_names(count):
    """The inner copper layers of a board with `count` copper layers: In1.Cu ..."""
    return ["In%d.Cu" % i for i in range(1, count - 1)]


class SetupError(ValueError):
    """A setup request that cannot be applied; the message says why."""


# ---- the project file -------------------------------------------------------- #

def pro_path(pcb_path):
    """The .kicad_pro of a board: same name, else the only one in the folder."""
    base = os.path.splitext(pcb_path)[0] + ".kicad_pro"
    if os.path.isfile(base):
        return base
    hits = sorted(glob.glob(os.path.join(os.path.dirname(pcb_path), "*.kicad_pro")))
    return hits[0] if len(hits) == 1 else base


def _load_pro(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError:
        return {}
    except ValueError:
        raise SetupError("%s is not valid JSON: fix or remove it first" % os.path.basename(path))
    if not isinstance(data, dict):
        raise SetupError("%s is not a KiCad project file" % os.path.basename(path))
    return data


def _write_pro(path, data):
    return _write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def _write_text(path, text):
    """Atomic write, the previous text kept as a backup; False when nothing changes."""
    old = None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            old = fh.read()
    if old == text:
        return False
    folder = os.path.dirname(path)
    if old is not None:
        bak = common.backup_path(folder, path)
        os.makedirs(os.path.dirname(bak), exist_ok=True)
        with open(bak, "w", encoding="utf-8") as fh:
            fh.write(old)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return True


def _num(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise SetupError("%s must be a number" % name)
    if not lo <= value <= hi:
        raise SetupError("%s must be %g..%g mm" % (name, lo, hi))
    return round(float(value), 6)


def _fast_of(pro):
    """The names in netloom.fast_net_classes (empty unless it is a list of strings)."""
    lab = pro.get("netloom") if isinstance(pro.get("netloom"), dict) else {}
    names = lab.get("fast_net_classes")
    if isinstance(names, list) and all(isinstance(n, str) for n in names):
        return set(names)
    return set()


def _classes_of(pro):
    """The net classes as the dialog shows them (Default first, always there)."""
    net = pro.get("net_settings") if isinstance(pro.get("net_settings"), dict) else {}
    patterns = {}
    for p in net.get("netclass_patterns") or []:
        if isinstance(p, dict) and p.get("pattern") and p.get("netclass"):
            patterns.setdefault(str(p["netclass"]), []).append(str(p["pattern"]))
    assignments = net.get("netclass_assignments")
    if isinstance(assignments, dict):
        for name, cls in assignments.items():
            for one in (cls if isinstance(cls, list) else [cls]):
                patterns.setdefault(str(one), []).append(str(name))
    fast = _fast_of(pro)
    out = []
    for c in net.get("classes") or []:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "Default")
        row = {"name": name, "nets": patterns.get(name, []), "fast": name in fast}
        for key in CLASS_NUMS:
            row[key] = float(c.get(key, CLASS_TEMPLATE[key]))
        out.append(row)
    if not any(c["name"] == "Default" for c in out):
        out.insert(0, dict({k: CLASS_TEMPLATE[k] for k in CLASS_NUMS}, name="Default", nets=[],
                                fast="Default" in fast))
    out.sort(key=lambda c: c["name"] != "Default")
    return out


def _rules_of(pro):
    board = pro.get("board") if isinstance(pro.get("board"), dict) else {}
    design = board.get("design_settings") if isinstance(board.get("design_settings"), dict) else {}
    have = design.get("rules") if isinstance(design.get("rules"), dict) else {}
    return {ours: float(have.get(key, default)) for ours, (key, default, _hi) in RULES.items()}


# ---- the board file ----------------------------------------------------------- #

def _top(tree, head):
    return next((n for n in tree[1:] if isinstance(n, ks.Node) and n.head == head), None)


def _copper(tree):
    """[(number, name)] of the board's copper layers, front to back."""
    layers = _top(tree, "layers")
    out = []
    for node in (layers[1:] if layers is not None else []):
        if isinstance(node, ks.Node) and len(node) > 1 and str(node[1].text).endswith(".Cu"):
            out.append((int(node.head), node[1].text))
    return out


def _stackup_rows(setup):
    stack = ks.child(setup, "stackup") if setup is not None else None
    rows = []
    for layer in (ks.children(stack, "layer") if stack is not None else []):
        row = {"name": layer[1].text, "type": ks.value(layer, "type") or ""}
        for key in ("thickness", "epsilon_r"):
            if ks.value(layer, key) is not None:
                row[key] = float(ks.value(layer, key))
        if ks.value(layer, "material") is not None:
            row["material"] = ks.value(layer, "material")
        rows.append(row)
    return rows


def _board_state(tree):
    setup, general = _top(tree, "setup"), _top(tree, "general")
    copper = [name for _n, name in _copper(tree)]
    mask = {}
    for key in MASK:
        value = ks.value(setup, key) if setup is not None else None
        mask[key] = float(value) if value is not None else 0.0
    thickness = ks.value(general, "thickness") if general is not None else None
    return {"layers": {"count": len(copper), "copper": copper},
            "stackup": _stackup_rows(setup),
            "thickness": float(thickness) if thickness is not None else 1.6,
            "mask": mask}


def dru_path(pcb_path):
    """The .kicad_dru next to the project file (same name as the .kicad_pro)."""
    return os.path.splitext(pro_path(pcb_path))[0] + ".kicad_dru"


def _read_dru(path):
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return fh.read()
    except OSError:
        return ""


def _net_names(tree):
    """Net names of a parsed board, from its declarations or else from the copper that uses them."""
    import pcb_model
    reader = pcb_model.PcbModel.__new__(pcb_model.PcbModel)     # nets() reads only the tree
    reader.tree = tree
    return [n["name"] for n in reader.nets() if n["name"]]


def _class_gap(classes, net):
    """The diff_pair_gap of the class `net` belongs to (Default when no class names it)."""
    for c in classes:
        if c["name"] != "Default" and any(fnmatch.fnmatchcase(net, p) for p in c["nets"]):
            return c["diff_pair_gap"]
    return next(c["diff_pair_gap"] for c in classes if c["name"] == "Default")


def _diff_pairs(names, dru_text):
    candidates = diff_pairs.detect(names)
    by_base = {c["base"]: c for c in candidates}
    confirmed = []
    for row in board_dru.read(dru_text):
        hit = by_base.get(row["base"], {})
        confirmed.append(dict(row, positive=hit.get("positive"), negative=hit.get("negative")))
    return {"candidates": candidates, "confirmed": confirmed}


def _resolve_pairs(rows, names, classes):
    """The patch's pairs as {base, gap, uncoupled_max, skew_max}; every net must be on the board."""
    have = set(names)
    by_base = {c["base"]: c for c in diff_pairs.detect(names)}
    out, seen = [], set()
    for row in rows:
        base = row.get("base")
        if base is None:
            base = diff_pairs.detect([row["positive"], row["negative"]])
            if not base:
                raise SetupError("%s and %s are not a differential pair"
                                 % (row["positive"], row["negative"]))
            base = base[0]["base"]
        cand = by_base.get(base, {})
        pos = row.get("positive") or cand.get("positive") or base + "+"
        neg = row.get("negative") or cand.get("negative") or base + "-"
        for net in (pos, neg):
            if net not in have:
                raise SetupError("pair %s: net %s is not on the board" % (base, net))
        match = board_dru.kicad_base(pos, neg)
        if match is None:
            raise SetupError("pair %s: KiCad only pairs nets ending in +/- or upper-case P/N "
                             "(%s, %s)" % (base, pos, neg))
        if base in seen:
            raise SetupError("pair %s is given twice" % base)
        seen.add(base)
        gap = row["gap"] if "gap" in row else _class_gap(classes, pos)
        out.append({"base": base, "kicad_base": match, "gap": gap,
                    "uncoupled_max": row.get("uncoupled_max", PAIR_DEFAULTS["uncoupled_max"]),
                    "skew_max": row.get("skew_max", PAIR_DEFAULTS["skew_max"])})
    return out


def _follow_class_gaps(dru_text, names, old_classes, new_classes):
    """The confirmed pairs as patch rows, gaps moved to the new class where the pair had its old
    class's gap; None when there is nothing to move."""
    cands = {c["base"]: c for c in diff_pairs.detect(names)}
    rows, moved = [], False
    for row in board_dru.read(dru_text):
        cand = cands.get(row["base"])
        item = {"base": row["base"]}
        item.update({k: row[k] for k in ("uncoupled_max", "skew_max") if row.get(k) is not None})
        if cand is None:
            return None     # the pair no longer matches the board: leave the rule file alone
        item["positive"], item["negative"] = cand["positive"], cand["negative"]
        gap = row["gap"]
        new = _class_gap(new_classes, cand["positive"])
        if gap is not None and abs(gap - _class_gap(old_classes, cand["positive"])) < 1e-9 and gap != new:
            gap, moved = new, True
        if gap is not None:
            item["gap"] = gap
        rows.append(item)
    return rows if moved else None


def read(pcb_path):
    """Everything the Board Setup dialog shows for one board."""
    with open(pcb_path, encoding="utf-8") as fh:
        tree = ks.parse(fh.read())
    path = pro_path(pcb_path)
    pro = _load_pro(path)
    out = {"rules": _rules_of(pro), "classes": _classes_of(pro),
           "net_patterns": [{"pattern": pat, "netclass": nc} for pat, nc in board_rules._patterns(pro)],
           "project_file": os.path.basename(path), "has_project_file": os.path.isfile(path),
           "presets": [{"id": k, "label": v["label"], "layers": v["layers"], "rules": v["rules"],
                        "source": v["source"], "checked": v["checked"]}
                       for k, v in PRESETS.items()]}
    out.update(_board_state(tree))
    out["diff_pairs"] = _diff_pairs(_net_names(tree), _read_dru(dru_path(pcb_path)))
    return out


# ---- validation ---------------------------------------------------------------- #

def _class(row, where):
    if not isinstance(row, dict):
        raise SetupError("%s must be an object" % where)
    extra = sorted(set(row) - set(CLASS_NUMS) - {"name", "nets", "fast"})
    if extra:
        raise SetupError("%s: unknown field %s" % (where, ", ".join(extra)))
    name = row.get("name")
    if not isinstance(name, str) or not CLASS_NAME_RE.fullmatch(name):
        raise SetupError("%s: name must be 1..40 letters, digits, space or _ . + -" % where)
    out = {"name": name}
    for key, (lo, hi) in CLASS_NUMS.items():
        if row.get(key) is not None:
            out[key] = _num(row[key], "%s %s" % (name, key), lo, hi)
    drill, dia = out.get("via_drill"), out.get("via_diameter")
    if drill is not None and dia is not None and drill >= dia:
        raise SetupError("%s: via_drill must be smaller than via_diameter" % name)
    if "fast" in row:
        if not isinstance(row["fast"], bool):
            raise SetupError("%s: fast must be true or false" % name)
        out["fast"] = row["fast"]
    nets = row.get("nets")
    if nets is not None:
        if not isinstance(nets, list) or len(nets) > PATTERNS_MAX \
                or not all(isinstance(n, str) and PATTERN_RE.fullmatch(n) for n in nets):
            raise SetupError("%s: nets must be up to %d net names or patterns (* and ? match)"
                             % (name, PATTERNS_MAX))
        if name == "Default" and nets:
            raise SetupError("Default takes every net no other class names: give it no nets")
        out["nets"] = list(dict.fromkeys(nets))
    return out


def _pairs(rows):
    if not isinstance(rows, list) or len(rows) > PAIRS_MAX:
        raise SetupError("pairs must be a list of up to %d differential pairs" % PAIRS_MAX)
    out = []
    for i, row in enumerate(rows):
        where = "pair %d" % (i + 1)
        if not isinstance(row, dict):
            raise SetupError("%s must be an object" % where)
        extra = sorted(set(row) - set(PAIR_NUMS) - {"base", "positive", "negative"})
        if extra:
            raise SetupError("%s: unknown field %s" % (where, ", ".join(extra)))
        one = {}
        for key in ("base", "positive", "negative"):
            if row.get(key) is not None:
                if not isinstance(row[key], str) or not board_dru.check_base(row[key]):
                    raise SetupError("%s: %s must be a net name without quotes or spaces" % (where, key))
                one[key] = row[key]
        if "base" not in one and not ("positive" in one and "negative" in one):
            raise SetupError("%s: give the base name, or both nets" % where)
        for key, (lo, hi) in PAIR_NUMS.items():
            if row.get(key) is not None:
                one[key] = _num(row[key], "%s %s" % (where, key), lo, hi)
        out.append(one)
    return out


def validate(patch):
    """A patch as apply() takes it, or SetupError naming what is wrong."""
    if not isinstance(patch, dict) or not patch:
        raise SetupError("nothing to change")
    extra = sorted(set(patch) - {"preset", "rules", "classes", "netclass", "pairs", "layers",
                                 "stackup", "mask"})
    if extra:
        raise SetupError("unknown setting: %s" % ", ".join(extra))
    out = {}
    rules = {}
    if patch.get("preset") is not None:
        if patch["preset"] not in PRESETS:
            raise SetupError("preset must be one of %s" % ", ".join(sorted(PRESETS)))
        out["preset"] = patch["preset"]
        rules.update(PRESETS[patch["preset"]]["rules"])
    if patch.get("rules") is not None:
        if not isinstance(patch["rules"], dict):
            raise SetupError("rules must be an object")
        for key, value in patch["rules"].items():
            if key not in RULES:
                raise SetupError("unknown rule %s (known: %s)" % (key, ", ".join(RULES)))
            rules[key] = _num(value, key, 0.0, RULES[key][2])
    if rules:
        out["rules"] = rules
    if patch.get("classes") is not None:
        rows = patch["classes"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= CLASSES_MAX:
            raise SetupError("classes must be a list of 1..%d net classes" % CLASSES_MAX)
        rows = [_class(r, "class %d" % (i + 1)) for i, r in enumerate(rows)]
        names = [r["name"] for r in rows]
        if len(set(names)) != len(names):
            raise SetupError("two net classes have the same name")
        if "Default" not in names:
            raise SetupError("the Default net class cannot be removed")
        for r in rows:
            missing = [k for k in CLASS_REQUIRED if k not in r]
            if missing:
                raise SetupError("%s: %s missing" % (r["name"], ", ".join(missing)))
        out["classes"] = rows
    if patch.get("netclass") is not None:
        if "classes" in out:
            raise SetupError("give classes (the whole list) or netclass (one), not both")
        out["netclass"] = _class(patch["netclass"], "netclass")
    if patch.get("pairs") is not None:
        out["pairs"] = _pairs(patch["pairs"])
    if patch.get("layers") is not None:
        if isinstance(patch["layers"], bool) or patch["layers"] not in LAYER_COUNTS:
            raise SetupError("layers must be 2, 4, 6 or 8")
        out["layers"] = int(patch["layers"])
    if patch.get("stackup") is not None:
        rows = patch["stackup"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= 40:
            raise SetupError("stackup must be a list of layers")
        clean = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str) \
                    or not 1 <= len(row["name"]) <= 40 or '"' in row["name"]:
                raise SetupError("every stackup row needs the name of its layer")
            one = {"name": row["name"]}
            if row.get("thickness") is not None:
                one["thickness"] = _num(row["thickness"], "%s thickness" % row["name"], *STACK_THICKNESS)
            if row.get("epsilon_r") is not None:
                one["epsilon_r"] = _num(row["epsilon_r"], "%s epsilon_r" % row["name"], *STACK_EPS)
            if row.get("material") is not None:
                if not isinstance(row["material"], str) or not 1 <= len(row["material"]) <= 40 \
                        or any(c in row["material"] for c in '"\\\n'):
                    raise SetupError("%s: material must be a short name" % row["name"])
                one["material"] = row["material"]
            clean.append(one)
        out["stackup"] = clean
    if patch.get("mask") is not None:
        if not isinstance(patch["mask"], dict):
            raise SetupError("mask must be an object")
        mask = {}
        for key, value in patch["mask"].items():
            if key not in MASK:
                raise SetupError("unknown mask setting %s (known: %s)" % (key, ", ".join(MASK)))
            mask[key] = _num(value, key, *MASK[key])
        out["mask"] = mask
    if not out:
        raise SetupError("nothing to change")
    return out


# ---- applying ------------------------------------------------------------------ #

def _merge_pro(pro, patch):
    """The project file with the patch's rules and classes; -> what changed."""
    changed = []
    if patch.get("rules"):
        board = pro.setdefault("board", {})
        design = board.setdefault("design_settings", {})
        rules = design.setdefault("rules", {})
        for ours, value in patch["rules"].items():
            key = RULES[ours][0]
            if rules.get(key) != value:
                rules[key] = value
                changed.append(ours)
    rows = patch.get("classes")
    if patch.get("netclass"):
        one = patch["netclass"]
        rows = [dict(c) for c in _classes_of(pro)]
        hit = next((c for c in rows if c["name"] == one["name"]), None)
        if hit is None:
            base = next((c for c in rows if c.get("name") == "Default"), {})
            one = dict({k: base[k] for k in CLASS_REQUIRED     # what is not given: as in Default
                        if k not in one and base.get(k) is not None}, **one)
            missing = [k for k in CLASS_REQUIRED if k not in one]
            if missing:
                raise SetupError("new net class %s: %s missing" % (one["name"], ", ".join(missing)))
            rows.append(dict(one, nets=one.get("nets", []), fast=one.get("fast", False)))
        else:
            hit.update(one)
        drill, dia = (hit or one).get("via_drill"), (hit or one).get("via_diameter")
        if drill is not None and dia is not None and drill >= dia:
            raise SetupError("%s: via_drill must be smaller than via_diameter" % one["name"])
    if rows is not None:
        net = pro.setdefault("net_settings", {})
        old = {str(c.get("name")): c for c in net.get("classes") or [] if isinstance(c, dict)}
        new, patterns = [], []
        ranked = [r for r in rows if r["name"] != "Default"]
        for row in rows:
            entry = copy.deepcopy(old.get(row["name"]) or CLASS_TEMPLATE)
            entry["name"] = row["name"]
            for key in CLASS_NUMS:
                if key in row:
                    entry[key] = row[key]
            entry["priority"] = 2147483647 if row["name"] == "Default" else ranked.index(row)
            new.append(entry)
            patterns += [{"netclass": row["name"], "pattern": p} for p in row.get("nets") or []]
        if new != (net.get("classes") or []):
            changed.append("classes")
        if patterns != (net.get("netclass_patterns") or []) or net.get("netclass_assignments"):
            changed.append("net assignments")
        fast = {r["name"] for r in rows if r.get("fast")}
        if fast != _fast_of(pro):
            lab = pro.get("netloom")
            if not isinstance(lab, dict):
                lab = pro["netloom"] = {}
            lab["fast_net_classes"] = sorted(fast)
            changed.append("fast nets")
        net["classes"] = new
        net["netclass_patterns"] = patterns
        net["netclass_assignments"] = None      # KiCad 8+: the patterns carry them
        net.setdefault("meta", {"version": 4})
    return changed


def _inner_in_use(tree, names):
    """(what, layer) of the first track, via or zone on one of `names`, else None.

    A via counts by its two end layers: a through via (F.Cu to B.Cu), or a
    buried one whose ends stay, only gets shorter when the layers between go.
    """
    names = set(names)
    order = [n for _num, n in _copper(tree)]
    for node in tree[1:]:
        if not isinstance(node, ks.Node):
            continue
        if node.head in ("segment", "arc", "via", "zone"):
            used = [str(n) for n in [ks.value(node, "layer")] + list(ks.values(node, "layers") or [])
                    if n]
            if node.head == "zone" and any(u in ("*.Cu", "*In.Cu") for u in used):
                used = order
            hit = next((u for u in used if u in names), None)
            if hit:
                return node.head, hit
    return None


def _set_scalar(node, key, value):
    child = ks.child(node, key)
    atom = ks.atom(ks.fmt_num(value))
    if child is None:
        if value == 0:                 # KiCad leaves a zero setting out
            return False
        node.insert(1, ks.Node([ks.atom(key), atom]))
        return True
    if len(child) > 1 and float(child[1].text) == value:
        return False
    child[1:] = [atom]
    return True


def _board_ops(tree, patch):
    """Ledger ops ({kind: set-head}) for the board part of a patch; -> (ops, changed)."""
    changed, heads = [], {}

    def node_of(head):
        if head not in heads:
            have = _top(tree, head)
            heads[head] = ks.parse(ks.dumps(have)) if have is not None else ks.Node([ks.atom(head)])
        return heads[head]

    count = patch.get("layers")
    copper = _copper(tree)
    if count is not None and count != len(copper):
        names = [name for _n, name in copper]
        if len(copper) not in LAYER_COUNTS or names[1:-1] != inner_names(len(copper)):
            raise SetupError("the board has %d copper layers: only boards with 2, 4, 6 or 8 can be "
                             "changed here" % len(copper))
        layers = node_of("layers")
        if count > len(copper):
            back = next(n for n in layers[1:] if isinstance(n, ks.Node) and n[1].text == "B.Cu")
            legacy = int(back.head) == 31                 # KiCad 8 and older number them 0..31
            at = layers.index(back)
            for name in inner_names(count)[len(copper) - 2:]:
                k = int(name[2:-3])
                number = k if legacy else 2 + 2 * k      # KiCad 9: In1 4, In2 6 ... In6 14
                layers.insert(at, ks.Node([ks.atom(str(number)), ks.atom(name, quoted=True),
                                           ks.atom("signal")]))
                at += 1
        else:
            gone = inner_names(len(copper))[count - 2:]
            used = _inner_in_use(tree, gone)
            if used:
                raise SetupError("inner layer %s still carries a %s: remove the copper on %s "
                                 "before going down to %d layers"
                                 % (used[1], used[0], ", ".join(gone), count))
            layers[1:] = [n for n in layers[1:] if not (isinstance(n, ks.Node) and len(n) > 1
                                                        and n[1].text in gone)]
        setup = node_of("setup")
        stack = ks.parse(STACKS[count])
        old = ks.child(setup, "stackup")
        if old is not None:
            setup[setup.index(old)] = stack
        else:
            setup.insert(1, stack)
        changed.append("layers")
    if patch.get("stackup"):
        setup = node_of("setup")
        stack = ks.child(setup, "stackup")
        if stack is None:
            n_now = count or len(copper)
            if n_now not in LAYER_COUNTS:
                raise SetupError("the board has no stackup and %d copper layers: set the "
                                 "stackup up in KiCad first" % n_now)
            stack = ks.parse(STACKS[n_now])
            setup.insert(1, stack)
        by_name = {layer[1].text: layer for layer in ks.children(stack, "layer")}
        touched = False
        for row in patch["stackup"]:
            layer = by_name.get(row["name"])
            if layer is None:
                raise SetupError("the stackup has no layer %s (it has: %s)"
                                 % (row["name"], ", ".join(by_name)))
            for key in ("thickness", "epsilon_r"):
                if key in row:
                    child = ks.child(layer, key)
                    if child is None:
                        layer.append(ks.Node([ks.atom(key), ks.atom(ks.fmt_num(row[key]))]))
                        touched = True
                    elif float(child[1].text) != row[key]:
                        child[1:] = [ks.atom(ks.fmt_num(row[key]))]
                        touched = True
            if "material" in row:
                child = ks.child(layer, "material")
                if child is None:
                    layer.append(ks.Node([ks.atom("material"), ks.atom(row["material"], quoted=True)]))
                    touched = True
                elif child[1].text != row["material"]:
                    child[1:] = [ks.atom(row["material"], quoted=True)]
                    touched = True
        if touched:
            changed.append("stackup")
    if "layers" in changed or "stackup" in changed:
        # the board is as thick as its stackup
        setup = node_of("setup")
        total = sum(float(ks.value(layer, "thickness") or 0.0)
                    for layer in ks.children(ks.child(setup, "stackup"), "layer")
                    if (ks.value(layer, "type") or "") in ("copper", "core", "prepreg")
                    or "Mask" in (ks.value(layer, "type") or ""))
        if total > 0 and _set_scalar(node_of("general"), "thickness", round(total, 4)):
            changed.append("thickness")
    if patch.get("mask"):
        setup = node_of("setup")
        if any([_set_scalar(setup, key, value) for key, value in patch["mask"].items()]):
            changed.append("mask")
    ops = []
    for head, node in heads.items():
        have = _top(tree, head)
        text = ks.dumps(node)
        if have is None or ks.dumps(have) != text:
            ops.append({"kind": "set-head", "head": head, "sexpr": text})
    return ops, changed


def apply(model, patch):
    """Write a validated patch through `model` (the board's PcbModel).

    In a dry model (a ghost preview) everything is checked and nothing is
    written. -> {"changed": [...], "seq": ledger seq | None, "pro": bool}
    """
    patch = validate(patch)
    path = pro_path(model.path)
    pro = _load_pro(path)
    old_classes = _classes_of(pro)
    changed = _merge_pro(pro, patch)
    dru_text = new_dru = None
    dru = dru_path(model.path)
    names = [n["name"] for n in model.nets() if n["name"]]
    if "pairs" not in patch and ("classes" in changed or "net assignments" in changed):
        # A confirmed pair whose gap was its class's follows the class when that changes;
        # a pair with its own gap keeps it.
        follow = _follow_class_gaps(_read_dru(dru), names, old_classes, _classes_of(pro))
        if follow is not None:
            patch = dict(patch, pairs=follow)
    if "pairs" in patch:
        pairs = _resolve_pairs(patch["pairs"], names, _classes_of(pro))
        dru_text = _read_dru(dru)
        if not dru_text and not pairs:
            new_dru = dru_text
        else:
            new_dru = board_dru.rewrite(dru_text or board_dru.HEADER, pairs)
        if new_dru != dru_text:
            changed.append("diff_pairs")
    ops, board_changed = _board_ops(model.tree, patch)
    dry = getattr(model, "_dry", False)
    seq = model.edit("board-setup", ops) if ops else None
    wrote = False
    if changed and not dry:
        wrote = _write_pro(path, pro)
    dru_wrote = False
    if new_dru is not None and new_dru != dru_text and not dry:
        dru_wrote = _write_text(dru, new_dru)
    if patch.get("preset") and not dry:
        fab_rules.apply_preset(model.path, patch["preset"])
    out = {"changed": changed + board_changed, "seq": seq, "pro": wrote}
    if "pairs" in patch:
        out["dru"] = dru_wrote
    if patch.get("preset"):
        out["preset"] = patch["preset"]
    if wrote and os.path.isfile(common.backup_path(os.path.dirname(path), path)):
        out["backup"] = common.backup_hint(os.path.dirname(path), path)
    return out

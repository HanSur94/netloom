"""Assemblies: several boards of one project placed in 3D and joined by cables (#426).

An assembly is one file, `<name>.assembly.json`, at the top of the project folder.
Each board in it is an ordinary KiCad board of the project (usually one folder per
board: `main-board/main-board.kicad_pcb`); the assembly only places the boards and
describes the cables between their connectors. Nothing here writes a board file.

    {"schema": "netloom-assembly/1", "name": "weather-station",
     "boards": [{"id": "main", "name": "Main board", "pcb": "main-board/main-board.kicad_pcb",
                 "place": {"x": 0, "y": 0, "z": 0, "rot": 0},
                 "power": {"supplies_ma": {"+3V3": 500}, "draws_ma": {}}}],
     "cables": [{"id": "W1", "from": {"board": "main", "ref": "J3"},
                 "to": {"board": "sensor", "ref": "J1"}, "length_mm": 150,
                 "type": "JST-SH 4-pin", "wires": [{"n": 1, "from": "1", "to": "1"}]}]}

Placement, in assembly millimetres (x right, y down as in KiCad, z up): the centre of
the board's outline goes to (x, y); the board is turned by `rot` degrees about that
centre (positive turns it counter-clockwise on screen, as KiCad does); `z` is the
height of the board's bottom face. `power` is optional: what a board supplies and
draws per net, in mA, for the supply check.

    files(root)                         assembly files of the project
    load(root, rel) / save(root, rel, data) / create(root, name, boards)
    validate(data)                      normalised copy, AssemblyError when malformed
    board_info(doc, thickness)          outline, connectors and holes of one board document
    suggest_wires(from_pads, to_pads)   a pin map from matching net names
    checks(data, infos)                 findings across boards (cables, overlap, holes, supply)
    resolve(root, rel, load_board)      the assembly with its boards' data and the checks

Every function that can fail raises AssemblyError with an HTTP-like `status`.
"""

import json
import math
import os
import re

SCHEMA = "netloom-assembly/1"
SUFFIX = ".assembly.json"
ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
MAX_BOARDS = 16
MAX_CABLES = 64
MAX_WIRES = 128
CONNECTOR_REF = re.compile(r"(J|P|CN|CON|X|XS|XP)\d+[A-Za-z]?", re.I)
CONNECTOR_LIB = re.compile(r"conn|pinheader|pinsocket|jst|molex|header|usb|terminal", re.I)
HOLE_REF = re.compile(r"(H|MH)\d+", re.I)
HOLE_TOL_MM = 0.3                 # stacked boards: a hole counts as lined up within this
NO_OUTLINE_MM = 20.0              # the stand-in square of a board without an outline
OVERLAP_EPS_MM = 0.01
# Where a cable leaves its connector, in the board's own frame as the PCB editor shows it:
# up out of the board, down through it, or along it toward an edge. "auto": up (down for
# a connector on the back), or toward the nearest edge for a right-angle connector.
EXITS = ("auto", "up", "down", "right", "left", "top", "bottom")
PLUGS = ("auto", "female", "male")   # the cable's plug at that end
MALE_LIB = re.compile(r"PinHeader|JST|Molex|PicoBlade|IDC|BoxHeader|Box_Header|Header", re.I)
FEMALE_LIB = re.compile(r"PinSocket|Socket|Receptacle|USB_C_Receptacle|Female", re.I)
TILT_EPS_DEG = 0.01

# Cable types the user picks from. `match` finds the family in a connector's footprint
# library name or value; `pitch_mm` is checked when the family cannot be read (None:
# any connector). `max_a` is a typical rating per wire, for the current check;
# `dia_mm` is how thick a wire is drawn. A cable's "type" is one of these ids, or free
# text for anything else (then nothing is checked).
CABLE_TYPES = (
    {"id": "jst-sh", "part": "a JST-SH connector", "label": "JST-SH 1.0 mm (Qwiic, STEMMA QT)", "pitch_mm": 1.0, "max_a": 1.0,
     "awg": 28, "dia_mm": 0.9, "match": r"JST[_ -]?SH|Qwiic|STEMMA"},
    {"id": "jst-gh", "part": "a JST-GH connector", "label": "JST-GH 1.25 mm", "pitch_mm": 1.25, "max_a": 1.0,
     "awg": 26, "dia_mm": 1.0, "match": r"JST[_ -]?GH"},
    {"id": "picoblade", "part": "a Molex PicoBlade connector", "label": "Molex PicoBlade 1.25 mm", "pitch_mm": 1.25, "max_a": 1.0,
     "awg": 28, "dia_mm": 0.9, "match": r"PicoBlade"},
    {"id": "jst-ph", "part": "a JST-PH connector", "label": "JST-PH 2.0 mm", "pitch_mm": 2.0, "max_a": 2.0,
     "awg": 24, "dia_mm": 1.2, "match": r"JST[_ -]?PH"},
    {"id": "jst-xh", "part": "a JST-XH connector", "label": "JST-XH 2.5 mm", "pitch_mm": 2.5, "max_a": 3.0,
     "awg": 22, "dia_mm": 1.5, "match": r"JST[_ -]?XH"},
    {"id": "dupont", "part": "a 2.54 mm pin header", "label": "Dupont jumpers 2.54 mm", "pitch_mm": 2.54, "max_a": 2.0,
     "awg": 26, "dia_mm": 1.3, "match": r"Dupont|PinHeader_1x|PinSocket_1x"},
    {"id": "idc-ribbon", "part": "a two-row 2.54 mm header", "label": "IDC ribbon 2.54 mm (two rows)", "pitch_mm": 2.54, "max_a": 1.0,
     "awg": 28, "dia_mm": 0.8, "match": r"IDC|BoxHeader|Box_Header|PinHeader_2x|PinSocket_2x"},
    {"id": "wires", "part": "any connector", "label": "Loose wires (soldered or screw terminal)", "pitch_mm": None, "max_a": 3.0,
     "awg": 22, "dia_mm": 1.5, "match": None},
)
CABLE_TYPE = {t["id"]: t for t in CABLE_TYPES}
PITCH_RE = re.compile(r"[_-]P(\d+(?:\.\d+)?)mm", re.I)
PITCH_TOL_MM = 0.05
GND_NAMES = {"GND", "GNDD", "GNDA", "AGND", "DGND", "PGND", "VSS", "0V", "GROUND", "EARTH"}
POWER_NAMES = {"VCC", "VDD", "VIN", "VBUS", "VBAT", "VSYS", "VPP", "VDDIO", "VIO", "PWR"}
VOLT_RE = re.compile(r"^\+?(\d+)(?:V(\d+)|\.(\d+)V?|V)$")


class AssemblyError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ---- files ------------------------------------------------------------------ #

def files(root):
    """Assembly files at the top of the project folder, sorted."""
    try:
        return sorted(n for n in os.listdir(root)
                      if n.endswith(SUFFIX) and not n.startswith("."))
    except OSError:
        return []


def _path(root, rel):
    if not isinstance(rel, str) or "/" in rel or "\\" in rel or not rel.endswith(SUFFIX) \
            or not NAME_RE.fullmatch(rel[:-len(SUFFIX)]):
        raise AssemblyError(400, "an assembly file is <name>.assembly.json at the top of the project")
    return os.path.join(root, rel)


def load(root, rel):
    path = _path(root, rel)
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        raise AssemblyError(404, "no assembly %s" % rel)
    except (OSError, ValueError) as exc:
        raise AssemblyError(422, "cannot read %s: %s" % (rel, str(exc)[:160]))
    return validate(raw)


def save(root, rel, data):
    """Validate and write atomically; returns the normalised data."""
    data = validate(data)
    path = _path(root, rel)
    tmp = path + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)
    return data


def create(root, name, boards=()):
    """Write a new `<name>.assembly.json` with these boards ({pcb, name?, place?});
    refused when the file exists. Returns the file name."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise AssemblyError(400, "name: letters, digits, '.', '_' and '-' only (at most 64)")
    rel = name + SUFFIX
    path = _path(root, rel)
    if os.path.exists(path):
        raise AssemblyError(409, "%s exists" % rel)
    data = {"schema": SCHEMA, "name": name, "boards": [], "cables": []}
    for b in boards:
        data["boards"].append({"id": unique_id(board_id(b["pcb"]), data["boards"]),
                               "name": b.get("name") or board_name(b["pcb"]),
                               "pcb": b["pcb"], "place": b.get("place") or {}})
    save(root, rel, data)
    return rel


def board_id(pcb):
    stem = os.path.basename(pcb)[:-len(".kicad_pcb")] if pcb.endswith(".kicad_pcb") else pcb
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", stem).strip("-_")[:32]
    return slug if slug and slug[0].isalpha() else ("b-" + slug)[:32] if slug else "board"


def board_name(pcb):
    stem = os.path.basename(pcb)[:-len(".kicad_pcb")] if pcb.endswith(".kicad_pcb") else pcb
    words = re.sub(r"[-_.]+", " ", stem).strip()
    return (words[:1].upper() + words[1:]) if words else "Board"


def unique_id(base, items):
    taken = {i["id"] for i in items}
    if base not in taken:
        return base
    n = 2
    while ("%s-%d" % (base, n))[:32] in taken:
        n += 1
    return ("%s-%d" % (base, n))[:32]


# ---- validation ------------------------------------------------------------- #

def _num(v, what, lo=-1e5, hi=1e5):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise AssemblyError(400, "%s must be a number between %g and %g" % (what, lo, hi))
    return float(v)


def _text(v, what, cap=120, allow_empty=True):
    if v is None and allow_empty:
        return ""
    if not isinstance(v, str) or len(v) > cap or (not allow_empty and not v.strip()):
        raise AssemblyError(400, "%s must be text (at most %d characters)" % (what, cap))
    return v.strip()


def _pcb_rel(v, what):
    if not isinstance(v, str) or not v.endswith(".kicad_pcb") or len(v) > 512 \
            or v.startswith(("/", "~")) or "\\" in v \
            or any(p in ("", ".", "..") for p in v.split("/")):
        raise AssemblyError(400, "%s must be a project-relative .kicad_pcb path" % what)
    return v


def _ma_map(v, what):
    if v is None:
        return {}
    if not isinstance(v, dict) or len(v) > 32:
        raise AssemblyError(400, "%s must map net names to mA" % what)
    return {_text(k, what + " net", 64, False): _num(x, what + " mA", 0, 1e6) for k, x in v.items()}


ENCLOSURE_NUMBERS = (            # key, default, low, high (mm)
    ("wall", 2, 0.5, 10), ("clearance", 1, 0, 5), ("floor", 2, 0.5, 10), ("lid", 2, 0.5, 10),
    ("standoff", 6, 3, 15), ("opening_margin", 1, 0, 5), ("connector_height", 5, 1, 50))
ENCLOSURE_SCREWS = ("M2", "M2.5", "M3", "M4")


def _enclosure(v):
    if not isinstance(v, dict):
        raise AssemblyError(400, "enclosure must be an object")
    out = {}
    for key, default, lo, hi in ENCLOSURE_NUMBERS:
        out[key] = _num(v[key], "enclosure." + key, lo, hi) if key in v else default
    screw = v.get("screw", "M3")
    if screw not in ENCLOSURE_SCREWS or not isinstance(screw, str):
        raise AssemblyError(400, "enclosure.screw must be one of %s" % ", ".join(ENCLOSURE_SCREWS))
    out["screw"] = screw
    return out


def validate(data):
    """A normalised copy of an assembly; AssemblyError(400) names what is wrong."""
    if not isinstance(data, dict):
        raise AssemblyError(400, "an assembly is a JSON object")
    if data.get("schema", SCHEMA) != SCHEMA:
        raise AssemblyError(400, "unknown schema %r" % data.get("schema"))
    boards_in = data.get("boards") or []
    cables_in = data.get("cables") or []
    if not isinstance(boards_in, list) or len(boards_in) > MAX_BOARDS:
        raise AssemblyError(400, "boards must be a list of at most %d" % MAX_BOARDS)
    if not isinstance(cables_in, list) or len(cables_in) > MAX_CABLES:
        raise AssemblyError(400, "cables must be a list of at most %d" % MAX_CABLES)
    boards, ids = [], set()
    for i, b in enumerate(boards_in):
        what = "boards[%d]" % i
        if not isinstance(b, dict):
            raise AssemblyError(400, what + " must be an object")
        bid = b.get("id")
        if not isinstance(bid, str) or not ID_RE.fullmatch(bid):
            raise AssemblyError(400, what + ".id must start with a letter (letters, digits, - and _)")
        if bid in ids:
            raise AssemblyError(400, "board id %s is used twice" % bid)
        ids.add(bid)
        place = b.get("place") or {}
        if not isinstance(place, dict):
            raise AssemblyError(400, what + ".place must be an object")
        power = b.get("power") or {}
        if not isinstance(power, dict):
            raise AssemblyError(400, what + ".power must be an object")
        out = {"id": bid, "name": _text(b.get("name"), what + ".name", 80) or bid,
               "pcb": _pcb_rel(b.get("pcb"), what + ".pcb"),
               "place": {k: _num(place.get(k, 0), "%s.place.%s" % (what, k))
                         for k in ("x", "y", "z")}}
        for k in ("rot", "rx", "ry"):     # turn about z, then tilt about y and x (degrees)
            out["place"][k] = _num(place.get(k, 0), "%s.place.%s" % (what, k), -360, 360)
        supplies = _ma_map(power.get("supplies_ma"), what + ".power.supplies_ma")
        draws = _ma_map(power.get("draws_ma"), what + ".power.draws_ma")
        if supplies or draws:
            out["power"] = {"supplies_ma": supplies, "draws_ma": draws}
        if b.get("source") is not None:
            out["source"] = _text(b.get("source"), what + ".source", 300)
        boards.append(out)
    cables, cids = [], set()
    for i, c in enumerate(cables_in):
        what = "cables[%d]" % i
        if not isinstance(c, dict):
            raise AssemblyError(400, what + " must be an object")
        cid = c.get("id")
        if not isinstance(cid, str) or not ID_RE.fullmatch(cid):
            raise AssemblyError(400, what + ".id must start with a letter (letters, digits, - and _)")
        if cid in cids:
            raise AssemblyError(400, "cable id %s is used twice" % cid)
        cids.add(cid)
        ends = {}
        for side in ("from", "to"):
            end = c.get(side)
            if not isinstance(end, dict) or end.get("board") not in ids:
                raise AssemblyError(400, "%s.%s.board must name a board of the assembly" % (what, side))
            ref = _text(end.get("ref"), "%s.%s.ref" % (what, side), 32, False)
            ends[side] = {"board": end["board"], "ref": ref}
            exit_ = end.get("exit", "auto")
            if exit_ not in EXITS:
                raise AssemblyError(400, "%s.%s.exit must be one of %s" % (what, side, ", ".join(EXITS)))
            plug = end.get("plug", "auto")
            if plug not in PLUGS:
                raise AssemblyError(400, "%s.%s.plug must be auto, female or male" % (what, side))
            if exit_ != "auto":
                ends[side]["exit"] = exit_
            if plug != "auto":
                ends[side]["plug"] = plug
        wires_in = c.get("wires") or []
        if not isinstance(wires_in, list) or len(wires_in) > MAX_WIRES:
            raise AssemblyError(400, "%s.wires must be a list of at most %d" % (what, MAX_WIRES))
        wires, used = [], set()
        for j, w in enumerate(wires_in):
            ww = "%s.wires[%d]" % (what, j)
            if not isinstance(w, dict):
                raise AssemblyError(400, ww + " must be an object")
            n = w.get("n", j + 1)
            if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_WIRES or n in used:
                raise AssemblyError(400, ww + ".n must be a wire number used once")
            used.add(n)
            wires.append({"n": n, "from": _text(w.get("from"), ww + ".from", 16, False),
                          "to": _text(w.get("to"), ww + ".to", 16, False)})
        wires.sort(key=lambda w: w["n"])
        length = c.get("length_mm")
        cables.append({"id": cid, "from": ends["from"], "to": ends["to"],
                       "length_mm": None if length is None else _num(length, what + ".length_mm", 0, 1e5),
                       "type": _text(c.get("type"), what + ".type", 80),
                       "wires": wires})
    out = {"schema": SCHEMA, "name": _text(data.get("name"), "name", 80) or "assembly",
           "boards": boards, "cables": cables}
    if "enclosure" in data:
        out["enclosure"] = _enclosure(data["enclosure"])
    return out


# ---- one board -------------------------------------------------------------- #

THICKNESS_RE = re.compile(r"\(general\s[^)]*?\(thickness\s+([0-9.]+)\)", re.S)


def board_thickness(text):
    m = THICKNESS_RE.search(text[:20000])
    try:
        return float(m.group(1)) if m else 1.6
    except ValueError:
        return 1.6


def _drill(pad):
    d = pad.get("drill")
    if isinstance(d, (list, tuple)) and d:
        return float(max(x for x in d if isinstance(x, (int, float))) or 0)
    return float(d) if isinstance(d, (int, float)) else 0.0


def _pad_sort(number):
    m = re.match(r"([A-Za-z]*)(\d+)", number or "")
    return (m.group(1), int(m.group(2)), number) if m else (number or "", 0, number or "")


def is_connector(fp):
    return bool(CONNECTOR_REF.fullmatch(fp.get("ref") or "")) or bool(CONNECTOR_LIB.search(fp.get("lib") or ""))


def board_info(doc, thickness=1.6):
    """What the assembly needs of one board document: its outline box, the
    connectors with their pads and nets, the mounting holes and every footprint
    reference (so a cable end can name any part)."""
    box = doc.get("outline_bbox")
    missing = not box
    if missing:   # no Edge.Cuts yet (a new board): a small square on its parts, or at 0,0
        at = [fp["at"] for fp in doc.get("footprints", []) if fp.get("at")]
        cx = sum(float(a[0]) for a in at) / len(at) if at else 0.0
        cy = sum(float(a[1]) for a in at) / len(at) if at else 0.0
        h = NO_OUTLINE_MM / 2
        box = [cx - h, cy - h, cx + h, cy + h]
    x0, y0, x1, y1 = [float(v) for v in box]
    connectors, holes, refs = [], [], []
    for fp in doc.get("footprints", []):
        ref = fp.get("ref") or ""
        if ref:
            refs.append(ref)
        pads = fp.get("pads") or []
        lib = fp.get("lib") or ""
        if "MountingHole" in lib or (HOLE_REF.fullmatch(ref) and pads and all(_drill(p) for p in pads)):
            d = max([_drill(p) for p in pads] or [0])
            if d:
                holes.append({"ref": ref, "at": [float(fp["at"][0]), float(fp["at"][1])], "d": d})
            continue
        if ref and pads and is_connector(fp):
            seen = {}
            for p in pads:
                num = str(p.get("number") or "")
                if num and num not in seen:
                    seen[num] = {"number": num, "net": p.get("net") or "",
                                 "at": [float(p["at"][0]), float(p["at"][1])]}
            connectors.append({"ref": ref, "value": fp.get("value") or "", "lib": lib,
                               "side": fp.get("side") or "F", "rot": float(fp.get("rot") or 0.0),
                               "gender": connector_gender(lib),
                               "at": [float(fp["at"][0]), float(fp["at"][1])],
                               "pads": sorted(seen.values(), key=lambda p: _pad_sort(p["number"]))})
    connectors.sort(key=lambda c: _pad_sort(c["ref"]))
    return {"outline": [x0, y0, x1, y1], "center": [(x0 + x1) / 2, (y0 + y1) / 2],
            "size": [x1 - x0, y1 - y0], "thickness": float(thickness), "outline_missing": missing,
            "connectors": connectors, "holes": holes, "refs": sorted(set(refs))}


def footprint_pads(doc, ref):
    """Pads (number, net, at) of any footprint by reference, or None when absent."""
    for fp in doc.get("footprints", []):
        if fp.get("ref") == ref:
            seen = {}
            for p in fp.get("pads") or []:
                num = str(p.get("number") or "")
                if num and num not in seen:
                    seen[num] = {"number": num, "net": p.get("net") or "",
                                 "at": [float(p["at"][0]), float(p["at"][1])]}
            return sorted(seen.values(), key=lambda p: _pad_sort(p["number"]))
    return None


def rotation(place):
    """The board's turn as a 3x3 matrix in a right-handed frame with y up the screen
    (x, -y, z of the assembly): rot about z, then ry about y, then rx about x, the
    yaw-pitch-roll order FreeCAD's Rotation(yaw, pitch, roll) uses."""
    a, b, c = (math.radians(place.get(k, 0.0)) for k in ("rot", "ry", "rx"))
    ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
    return ((ca * cb, ca * sb * sc - sa * cc, ca * sb * cc + sa * sc),
            (sa * cb, sa * sb * sc + ca * cc, sa * sb * cc - ca * sc),
            (-sb, cb * sc, cb * cc))


def _apply(m, v):
    return tuple(m[i][0] * v[0] + m[i][1] * v[1] + m[i][2] * v[2] for i in range(3))


def to_assembly(info, place, x, y, z=0.0):
    """Board millimetres (and height above the board's bottom) -> assembly millimetres
    (y down as in KiCad). The board turns about its outline centre on its bottom face."""
    cx, cy = info["center"]
    rx, ry, rz = _apply(rotation(place), (x - cx, cy - y, z))
    return (place.get("x", 0.0) + rx, place.get("y", 0.0) - ry, place.get("z", 0.0) + rz)


def tilted(place):
    return any(abs(math.remainder(place.get(k, 0.0), 360.0)) > TILT_EPS_DEG for k in ("rx", "ry"))


def board_box(info, place):
    """Axis-aligned assembly box of the board (outline and thickness): (x0, y0, z0, x1, y1, z1)."""
    x0, y0, x1, y1 = info["outline"]
    pts = [to_assembly(info, place, x, y, z) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
           for z in (0.0, info["thickness"])]
    return tuple(f(p[k] for p in pts) for f in (min,) for k in range(3)) + \
        tuple(max(p[k] for p in pts) for k in range(3))


def footprint_box(info, place):
    """Axis-aligned assembly box of the board's outline, seen from above: (x0, y0, x1, y1)."""
    b = board_box(info, place)
    return (b[0], b[1], b[3], b[4])


# ---- nets ------------------------------------------------------------------- #

def unconnected(net):
    return not net or net.lower().startswith("unconnected-")


def unnamed(net):
    return net.startswith("Net-(")


def net_key(net):
    """('gnd', None) | ('power', volts or None) | ('signal', NAME) for a net name."""
    name = net.strip().rsplit("/", 1)[-1].upper()
    bare = name.lstrip("+")
    if bare in GND_NAMES or name in GND_NAMES:
        return ("gnd", None)
    m = VOLT_RE.match(name)
    if m:
        frac = m.group(2) or m.group(3) or ""
        return ("power", float(m.group(1) + ("." + frac if frac else "")))
    if bare in POWER_NAMES or name.startswith("+"):
        return ("power", None)
    return ("signal", name)


def _signal_tokens(name):
    return [t for t in re.split(r"[_\-./ ]+", name) if t]


def nets_match(a, b):
    """'ok' | 'mismatch' | 'unconnected' | 'unnamed' for the nets on a wire's two ends."""
    if unconnected(a) or unconnected(b):
        return "unconnected"
    if unnamed(a) or unnamed(b):
        return "unnamed"
    ka, kb = net_key(a), net_key(b)
    if ka[0] != kb[0]:
        return "mismatch"
    if ka[0] == "gnd":
        return "ok"
    if ka[0] == "power":
        return "mismatch" if ka[1] is not None and kb[1] is not None and abs(ka[1] - kb[1]) > 1e-6 else "ok"
    na, nb = ka[1], kb[1]
    if na == nb:
        return "ok"
    ta, tb = _signal_tokens(na), _signal_tokens(nb)
    if ta and tb and (ta[-1] == tb[-1] or ta[-len(tb):] == tb or tb[-len(ta):] == ta):
        return "ok"
    return "mismatch"


def suggest_wires(from_pads, to_pads):
    """A pin map joining pads whose nets match by name, one wire per pair, numbered
    in the order of the first connector's pins. Returns {wires, unmatched_from,
    unmatched_to} (pad numbers left over on each end)."""
    free = [p for p in to_pads if not unconnected(p["net"]) and not unnamed(p["net"])]
    wires, left_from = [], []
    for p in from_pads:
        if unconnected(p["net"]) or unnamed(p["net"]):
            left_from.append(p["number"])
            continue
        exact = next((q for q in free if q["net"].upper() == p["net"].upper()), None)
        pick = exact or next((q for q in free if nets_match(p["net"], q["net"]) == "ok"), None)
        if pick is None:
            left_from.append(p["number"])
            continue
        free.remove(pick)
        wires.append({"n": len(wires) + 1, "from": p["number"], "to": pick["number"]})
    used_to = {w["to"] for w in wires}
    return {"wires": wires, "unmatched_from": left_from,
            "unmatched_to": [q["number"] for q in to_pads if q["number"] not in used_to]}


# ---- checks ----------------------------------------------------------------- #

def _finding(kind, severity, message, **extra):
    f = {"kind": kind, "severity": severity, "message": message}
    f.update(extra)
    return f


def _cable_checks(cable, boards, infos, pads_of):
    out = []
    names = {b["id"]: b["name"] for b in boards}
    ends = {}
    for side in ("from", "to"):
        end = cable[side]
        info = infos.get(end["board"])
        if info is None:
            return out          # the board itself is reported missing
        pads = pads_of(end["board"], end["ref"])
        if pads is None:
            out.append(_finding("connector-missing", "error",
                                "%s: %s has no part %s." % (cable["id"], names[end["board"]], end["ref"]),
                                cable=cable["id"], boards=[end["board"]]))
            continue
        ends[side] = {p["number"]: p["net"] for p in pads}
    if len(ends) < 2:
        return out
    fa, fb = names[cable["from"]["board"]], names[cable["to"]["board"]]
    rows = []
    for w in cable["wires"]:
        a = ends["from"].get(w["from"])
        b = ends["to"].get(w["to"])
        if a is None or b is None:
            side, pin, ref, board = (("from", w["from"], cable["from"]["ref"], fa) if a is None
                                     else ("to", w["to"], cable["to"]["ref"], fb))
            out.append(_finding("pin-missing", "error",
                                "%s wire %d: %s %s has no pin %s." % (cable["id"], w["n"], board, ref, pin),
                                cable=cable["id"], wire=w["n"]))
            continue
        rows.append((w, a, b, nets_match(a, b)))
    crossed = set()
    for i, (w1, a1, b1, s1) in enumerate(rows):
        if s1 != "mismatch" or w1["n"] in crossed:
            continue
        for w2, a2, b2, s2 in rows[i + 1:]:
            if s2 == "mismatch" and w2["n"] not in crossed and \
                    nets_match(a1, b2) == "ok" and nets_match(a2, b1) == "ok":
                crossed.update((w1["n"], w2["n"]))
                out.append(_finding(
                    "crossed", "warning",
                    "%s wires %d and %d are crossed: %s on %s meets %s on %s."
                    % (cable["id"], w1["n"], w2["n"], a1, fa, b1, fb),
                    cable=cable["id"], wires=[w1["n"], w2["n"]],
                    boards=[cable["from"]["board"], cable["to"]["board"]],
                    fix={"action": "swap", "cable": cable["id"], "wires": [w1["n"], w2["n"]],
                         "label": "Swap wires %d and %d" % (w1["n"], w2["n"])}))
                break
    for w, a, b, state in rows:
        if state == "mismatch" and w["n"] not in crossed:
            out.append(_finding("net-mismatch", "warning",
                                "%s wire %d: %s on %s meets %s on %s." % (cable["id"], w["n"], a, fa, b, fb),
                                cable=cable["id"], wire=w["n"],
                                boards=[cable["from"]["board"], cable["to"]["board"]]))
        elif state == "unconnected":
            side_board, ref, pin = ((fa, cable["from"]["ref"], w["from"]) if unconnected(a)
                                    else (fb, cable["to"]["ref"], w["to"]))
            out.append(_finding("pin-unconnected", "warning",
                                "%s wire %d: %s pin %s on %s is not connected to anything."
                                % (cable["id"], w["n"], ref, pin, side_board),
                                cable=cable["id"], wire=w["n"]))
        elif state == "unnamed":
            out.append(_finding("net-unnamed", "info",
                                "%s wire %d: a net without a name (%s, %s) cannot be compared; "
                                "name it in the schematic." % (cable["id"], w["n"], a, b),
                                cable=cable["id"], wire=w["n"]))
    if not cable["wires"]:
        out.append(_finding("no-wires", "info", "%s has no pin map yet." % cable["id"], cable=cable["id"]))
    return out


# ---- cable types -------------------------------------------------------------- #

def cable_types():
    """The catalog as the client and the agent see it."""
    return [{k: t[k] for k in ("id", "label", "pitch_mm", "max_a", "awg", "dia_mm")} for t in CABLE_TYPES]


PIN_ROW_RE = re.compile(r"PinHeader|PinSocket", re.I)


def connector_family(conn):
    """(cable type id or None, pitch in mm or None) read from a connector's footprint.
    A family named in the footprint counts only when its pitch agrees: a 1.27 mm or
    2.00 mm pin header is not a Dupont or IDC connector."""
    text = "%s %s" % (conn.get("lib") or "", conn.get("value") or "")
    m = PITCH_RE.search(conn.get("lib") or "")
    pitch = float(m.group(1)) if m else None
    fam = next((t["id"] for t in CABLE_TYPES if t["match"] and re.search(t["match"], text, re.I)
                and (pitch is None or abs(pitch - t["pitch_mm"]) <= PITCH_TOL_MM)), None)
    return fam, pitch


def _fits(type_id, conn):
    """None when the cable type fits this connector, else why not."""
    t = CABLE_TYPE[type_id]
    if t["pitch_mm"] is None:
        return None
    fam, pitch = connector_family(conn)
    if fam == type_id or (type_id == "dupont" and fam == "idc-ribbon"):   # jumpers fit a 2-row header
        return None
    if fam is not None:
        return CABLE_TYPE[fam]["part"]
    if pitch is not None and abs(pitch - t["pitch_mm"]) > PITCH_TOL_MM:
        return "a %g mm pitch" % pitch
    return None


def suggest_type(conn_a, conn_b):
    """The cable type that fits both connectors, or None."""
    fits = [t["id"] for t in CABLE_TYPES
            if t["pitch_mm"] is not None and all(c and _fits(t["id"], c) is None for c in (conn_a, conn_b))]
    fams = {connector_family(c)[0] for c in (conn_a, conn_b) if c}
    known = [f for f in fits if f in fams]
    if known:
        return known[0]
    pitches = {connector_family(c)[1] for c in (conn_a, conn_b) if c}
    # by pitch alone, but not for pin rows: a 2.00 mm pin header takes no JST-PH plug
    rows = any(c and PIN_ROW_RE.search(c.get("lib") or "") for c in (conn_a, conn_b))
    if not rows and not fams - {None} and len(pitches) == 1 and None not in pitches:
        pitch = pitches.pop()
        return next((f for f in fits if abs(CABLE_TYPE[f]["pitch_mm"] - pitch) <= PITCH_TOL_MM), None)
    return None


def connector_gender(lib):
    """male (pins: a pin header, most wire-to-board headers), female (a socket or a
    receptacle) or None when the footprint does not say."""
    if FEMALE_LIB.search(lib or ""):
        return "female"
    if MALE_LIB.search(lib or ""):
        return "male"
    return None


def plug_of(end, conn):
    """The cable's plug at this end: as set, else the opposite of the board's connector."""
    if end.get("plug") in ("female", "male"):
        return end["plug"]
    g = (conn or {}).get("gender")
    return {"male": "female", "female": "male"}.get(g)


def _plug_checks(cable, boards, infos):
    names = {b["id"]: b["name"] for b in boards}
    out = []
    for side in ("from", "to"):
        end = cable[side]
        conn = _connector(infos, end)
        if not conn or end.get("plug") not in ("female", "male") or conn.get("gender") != end["plug"]:
            continue
        other = "male" if end["plug"] == "female" else "female"
        what = "a pin header" if "pinheader" in conn["lib"].lower() else \
            "a socket" if end["plug"] == "female" else "a %s connector" % end["plug"]
        out.append(_finding("plug-gender", "warning",
                            "%s: a %s plug cannot mate with %s %s, %s: it needs a %s plug."
                            % (cable["id"], end["plug"], names[end["board"]], end["ref"], what, other),
                            cable=cable["id"], boards=[end["board"]],
                            fix={"action": "set-plug", "cable": cable["id"], "end": side, "plug": other,
                                 "label": "Use a %s plug" % other}))
    return out


def _connector(infos, end):
    info = infos.get(end["board"]) or {}
    return next((c for c in info.get("connectors", []) if c["ref"] == end["ref"]), None)


def _type_checks(cable, boards, infos):
    t = CABLE_TYPE.get(cable.get("type") or "")
    if t is None:
        return []
    names = {b["id"]: b["name"] for b in boards}
    out = []
    conns = {side: _connector(infos, cable[side]) for side in ("from", "to")}
    for side in ("from", "to"):
        conn = conns[side]
        why = conn and _fits(t["id"], conn)
        if why:
            fix_id = suggest_type(conns["from"], conns["to"])
            extra = {}
            if fix_id and fix_id != t["id"]:
                extra["fix"] = {"action": "set-type", "cable": cable["id"], "type": fix_id,
                                "label": "Use %s" % CABLE_TYPE[fix_id]["label"].split(" (")[0]}
            out.append(_finding("cable-type", "warning",
                                "%s is %s, but %s %s is %s." % (cable["id"], t["label"].split(" (")[0],
                                                                names[cable[side]["board"]], cable[side]["ref"], why),
                                cable=cable["id"], boards=[cable[side]["board"]], **extra))
            break
    if t["id"] == "idc-ribbon" and len(cable["wires"]) % 2:
        out.append(_finding("cable-type", "info", "%s: an IDC ribbon has an even number of wires; %d are mapped."
                            % (cable["id"], len(cable["wires"])), cable=cable["id"]))
    return out


def _current_checks(data, infos, pads_of):
    """Each cable's power wires against the type's rating: the current on a net is
    what the board at the far end draws from the board that supplies it."""
    power = {b["id"]: b.get("power") or {} for b in data["boards"]}
    out = []
    for c in data["cables"]:
        t = CABLE_TYPE.get(c.get("type") or "")
        if t is None:
            continue
        na = {p["number"]: p["net"] for p in pads_of(c["from"]["board"], c["from"]["ref"]) or []}
        nb = {p["number"]: p["net"] for p in pads_of(c["to"]["board"], c["to"]["ref"]) or []}
        nets = {}
        for w in c["wires"]:
            a, b = na.get(w["from"]), nb.get(w["to"])
            if a and b and net_key(a)[0] == "power" and nets_match(a, b) == "ok":
                nets.setdefault((a, b), 0)
                nets[(a, b)] += 1
        for (a, b), n in nets.items():
            pa, pb = power[c["from"]["board"]], power[c["to"]["board"]]
            if a in pa.get("supplies_ma", {}):
                ma = pb.get("draws_ma", {}).get(b)
            elif b in pb.get("supplies_ma", {}):
                ma = pa.get("draws_ma", {}).get(a)
            else:
                continue
            if ma is None:
                continue
            cap = t["max_a"] * 1000 * n
            if ma > cap:
                out.append(_finding("cable-current", "warning",
                                    "%s carries about %g mA on %s over %d wire%s; a %s wire takes about %g mA."
                                    % (c["id"], ma, a, n, "" if n == 1 else "s", t["label"].split(" (")[0],
                                       t["max_a"] * 1000), cable=c["id"]))
    return out


def _overlap_checks(boards, infos):
    """Boxes around each board: a tilted board counts by the box it fills, so the check
    may warn about boards that pass close by each other at an angle."""
    out = []
    placed = [(b, infos[b["id"]]) for b in boards
              if infos.get(b["id"]) and not infos[b["id"]].get("outline_missing")]

    def meet(a, b, k):
        return a[k] < b[k + 3] - OVERLAP_EPS_MM and b[k] < a[k + 3] - OVERLAP_EPS_MM

    for i, (b1, i1) in enumerate(placed):
        f1 = board_box(i1, b1["place"])
        z1 = (f1[2], f1[5])
        for b2, i2 in placed[i + 1:]:
            f2 = board_box(i2, b2["place"])
            z2 = (f2[2], f2[5])
            if not (meet(f1, f2, 0) and meet(f1, f2, 1)):
                continue
            if meet(f1, f2, 2):
                out.append(_finding("overlap", "error",
                                    "%s and %s overlap: move one of them." % (b1["name"], b2["name"]),
                                    boards=[b1["id"], b2["id"]]))
                continue
            if tilted(b1["place"]) or tilted(b2["place"]):
                continue          # standoffs line up only between boards lying flat
            low, high = ((b1, i1), (b2, i2)) if z1[0] <= z2[0] else ((b2, i2), (b1, i1))
            out.extend(_hole_checks(low, high))
    return out


def _hole_checks(low, high):
    (lb, li), (hb, hi) = low, high
    if not hi["holes"]:
        return []
    lower = [to_assembly(li, lb["place"], *h["at"]) for h in li["holes"]]
    out = []
    for h in hi["holes"]:
        x, y, _ = to_assembly(hi, hb["place"], *h["at"])
        if not any(math.hypot(x - p[0], y - p[1]) <= HOLE_TOL_MM for p in lower):
            near = min((math.hypot(x - p[0], y - p[1]) for p in lower), default=None)
            why = ("%.1f mm from the nearest hole below" % near) if near is not None else \
                "%s has no mounting holes" % lb["name"]
            out.append(_finding("hole-misaligned", "warning",
                                "%s %s sits over %s but does not line up with a hole there (%s)."
                                % (hb["name"], h["ref"] or "hole", lb["name"], why),
                                boards=[hb["id"], lb["id"]]))
    return out


def _supply_checks(data, infos, pads_of):
    """Power nets joined through cables form groups; each group's draws must stay
    within what its boards supply. Only boards with a `power` entry take part."""
    parent = {}

    def find(k):
        while parent.setdefault(k, k) != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a, b):
        parent[find(a)] = find(b)

    for c in data["cables"]:
        pa = pads_of(c["from"]["board"], c["from"]["ref"]) or []
        pb = pads_of(c["to"]["board"], c["to"]["ref"]) or []
        na = {p["number"]: p["net"] for p in pa}
        nb = {p["number"]: p["net"] for p in pb}
        for w in c["wires"]:
            a, b = na.get(w["from"]), nb.get(w["to"])
            if a and b and net_key(a)[0] == "power" and net_key(b)[0] == "power":
                union((c["from"]["board"], a), (c["to"]["board"], b))
    groups = {}
    for b in data["boards"]:
        power = b.get("power")
        if not power:
            continue
        for kind in ("supplies_ma", "draws_ma"):
            for net, ma in power[kind].items():
                g = groups.setdefault(find((b["id"], net)), {"supplies": [], "draws": [], "net": net})
                g[kind.split("_")[0]].append((b["name"], ma))
    out = []
    for g in groups.values():
        if not g["supplies"] or not g["draws"]:
            continue
        have = sum(ma for _, ma in g["supplies"])
        need = sum(ma for _, ma in g["draws"])
        who = ", ".join("%s %g mA" % (n, ma) for n, ma in g["draws"])
        if need > have:
            out.append(_finding("supply", "error", "%s supply: the boards draw %g mA (%s) of %g mA."
                                % (g["net"], need, who, have)))
        else:
            out.append(_finding("supply", "ok", "%s supply: %g mA drawn (%s) of %g mA."
                                % (g["net"], need, who, have)))
    return out


def checks(data, infos, pads_of):
    """Findings across the boards: {kind, severity (error|warning|info|ok), message,
    cable?, wire?, wires?, boards?, fix?}. `infos` maps board id -> board_info or
    None (board file missing); `pads_of(board, ref)` gives a footprint's pads or None."""
    out = []
    for b in data["boards"]:
        if infos.get(b["id"]) is None:
            out.append(_finding("board-missing", "error", "%s: cannot read %s." % (b["name"], b["pcb"]),
                                boards=[b["id"]]))
        elif infos[b["id"]].get("outline_missing"):
            out.append(_finding("outline-missing", "info",
                                "%s has no board outline yet: draw it on Edge.Cuts in its PCB." % b["name"],
                                boards=[b["id"]]))
    for c in data["cables"]:
        out.extend(_cable_checks(c, data["boards"], infos, pads_of))
        out.extend(_type_checks(c, data["boards"], infos))
        out.extend(_plug_checks(c, data["boards"], infos))
    out.extend(_overlap_checks(data["boards"], infos))
    out.extend(_supply_checks(data, infos, pads_of))
    out.extend(_current_checks(data, infos, pads_of))
    rank = {"error": 0, "warning": 1, "info": 2, "ok": 3}
    out.sort(key=lambda f: rank[f["severity"]])
    return out


def resolve(root, rel, load_board):
    """The assembly, each board's data and the checks. `load_board(pcb_rel)` returns
    (document, thickness) or raises; a board that cannot be read is reported, not fatal."""
    data = load(root, rel)
    return resolve_data(data, load_board, rel)


def resolve_data(data, load_board, rel=None):
    infos, docs, problems = {}, {}, {}
    for b in data["boards"]:
        try:
            doc, thickness = load_board(b["pcb"])
        except Exception as exc:     # one broken board must not hide the others
            infos[b["id"]] = None
            problems[b["id"]] = str(exc)[:200]
            continue
        docs[b["id"]] = doc
        info = board_info(doc, thickness)
        info["rev"] = doc.get("rev") or ""
        infos[b["id"]] = info

    def pads_of(board, ref):
        doc = docs.get(board)
        return footprint_pads(doc, ref) if doc else None

    return {"ok": True, "file": rel, "assembly": data, "boards": infos, "problems": problems,
            "checks": checks(data, infos, pads_of), "cable_types": cable_types()}


def next_to(data, infos, info, gap=10.0):
    """Placement beside the boards already placed: to the right, same height."""
    right = None
    for b in data["boards"]:
        i = infos.get(b["id"])
        if i:
            box = footprint_box(i, b["place"])
            right = box[2] if right is None else max(right, box[2])
    if right is None:
        return {"x": 0.0, "y": 0.0, "z": 0.0, "rot": 0.0, "rx": 0.0, "ry": 0.0}
    return {"x": right + gap + info["size"][0] / 2, "y": 0.0, "z": 0.0, "rot": 0.0, "rx": 0.0, "ry": 0.0}


def stacked_on(base_place, base_info, info, height=11.0):
    """Placement above a board on standoffs: same centre and turn, `height` mm above its
    top along the base's own up, so it follows a tilted base."""
    dx, dy, dz = _apply(rotation(base_place), (0.0, 0.0, base_info["thickness"] + height))
    return {"x": round(base_place["x"] + dx, 3), "y": round(base_place["y"] - dy, 3),
            "z": round(base_place["z"] + dz, 3), "rot": base_place["rot"],
            "rx": base_place.get("rx", 0.0), "ry": base_place.get("ry", 0.0)}

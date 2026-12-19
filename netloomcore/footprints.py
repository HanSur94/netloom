"""KiCad footprint libraries: find, load and search footprints.

Libraries are the project's fp-lib-table entries (${KIPRJMOD} and the KiCad
footprint-dir variables expanded) plus every .pretty directory of KiCad's
installed footprint library; a project entry wins over a stock library of the
same nickname. A footprint is one .kicad_mod file inside a .pretty directory,
named "<nickname>:<file stem>" (its lib id).

The search index (name, description, tags, pad count per footprint) comes
from a fast text scan of each file's head, cached per library directory, so
the ~150 stock libraries are only read once per KiCad install.
"""

from __future__ import annotations

import json
import math
import os

from . import legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re

from . import sexpr as ks

SYSTEM_FOOTPRINT_DIRS = [
    os.environ.get("NETLOOM_KICAD_FOOTPRINT_DIR", ""),
    os.environ.get("KICAD10_FOOTPRINT_DIR", ""),
    os.environ.get("KICAD9_FOOTPRINT_DIR", ""),
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints",
    "/usr/share/kicad/footprints",
    "/usr/local/share/kicad/footprints",
]
INDEX_DIR = os.path.join(os.path.expanduser("~"), ".netloom", "fpindex")

_LIB_ENTRY = re.compile(r'\(lib\s+\(name\s+"?([^")\s]+)"?\)\s*\(type\s+"?(\w+)"?\)\s*\(uri\s+"([^"]+)"\)')
_DESCR = re.compile(r'\(descr "((?:[^"\\]|\\.)*)"')
_TAGS = re.compile(r'\(tags "((?:[^"\\]|\\.)*)"')
_PAD = re.compile(r'^\t\(pad "((?:[^"\\]|\\.)*)"', re.M)
_LIB_ID = re.compile(r"^[^:/\\]{1,120}:[^/\\]{1,200}$")


def system_dir():
    for d in SYSTEM_FOOTPRINT_DIRS:
        if d and os.path.isdir(d):
            return d
    return None


def _expand(uri, project):
    sysdir = system_dir() or ""
    out = uri.replace("${KIPRJMOD}", project)
    out = re.sub(r"\$\{KICAD\d*_FOOTPRINT_DIR\}", sysdir, out)
    return os.path.expanduser(out)


def libraries(project=None):
    """{nickname: .pretty dir} — project table entries win over stock ones."""
    libs = {}
    sysdir = system_dir()
    if sysdir:
        for name in sorted(os.listdir(sysdir)):
            if name.endswith(".pretty"):
                libs[name[:-len(".pretty")]] = os.path.join(sysdir, name)
    if project:
        table = os.path.join(project, "fp-lib-table")
        if os.path.isfile(table):
            with open(table, encoding="utf-8") as fh:
                text = fh.read()
            for nick, kind, uri in _LIB_ENTRY.findall(text):
                if kind.lower() == "kicad":
                    path = _expand(uri, project)
                    if os.path.isdir(path):
                        libs[nick] = path
    return libs


def split(lib_id):
    """'Lib:Name' -> (lib, name); raises ValueError on anything else."""
    if not isinstance(lib_id, str) or not _LIB_ID.match(lib_id) or ".." in lib_id:
        raise ValueError("footprint ids look like Library:Name")
    nick, name = lib_id.split(":", 1)
    return nick, name


def path_of(lib_id, project=None):
    """lib id -> .kicad_mod path, or None when the library or file is missing."""
    try:
        nick, name = split(lib_id)
    except ValueError:
        return None
    lib = libraries(project).get(nick)
    if not lib:
        return None
    path = os.path.join(lib, name + ".kicad_mod")
    return path if os.path.isfile(path) else None


def load(lib_id, project=None):
    """lib id -> parsed (footprint ...) node (named lib_id), or None."""
    path = path_of(lib_id, project)
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        node = ks.parse(fh.read())
    if not isinstance(node, ks.Node) or node.head not in ("footprint", "module"):
        return None
    node[0] = ks.atom("footprint")
    node[1] = ks.atom(lib_id, quoted=True)
    modern_arcs(node)
    return node


def _arc_points(center, start, angle):
    """KiCad 5 arc (centre, start point, sweep in degrees) -> (start, mid, end).

    The sweep turns the standard way in KiCad's y-down coordinates, which is
    clockwise on screen; `kicad-cli fp upgrade` gives the same points."""
    cx, cy = center
    dx, dy = start[0] - cx, start[1] - cy

    def turn(deg):
        r = math.radians(deg)
        return (cx + dx * math.cos(r) - dy * math.sin(r),
                cy + dx * math.sin(r) + dy * math.cos(r))
    return tuple(start), turn(angle / 2.0), turn(angle)


def modern_arcs(node):
    """Rewrite KiCad 5 arcs (`(start CENTRE) (end START) (angle DEG)`) in place
    as start/mid/end arcs, the only form a KiCad 6+ board accepts. easyeda2kicad
    and other old libraries still write the legacy form; copied unchanged into a
    board, one such arc stops kicad-cli from loading the whole file
    ("Expecting 'mid'"). Covers fp_arc and the gr_arc primitives of custom pads.
    -> number of arcs converted."""
    done = 0
    for kid in node:
        if not isinstance(kid, ks.Node):
            continue
        done += modern_arcs(kid)
        if kid.head not in ("fp_arc", "gr_arc") or ks.child(kid, "mid") is not None:
            continue
        c, s, a = ks.values(kid, "start"), ks.values(kid, "end"), ks.values(kid, "angle")
        if len(c) < 2 or len(s) < 2 or not a:
            continue
        start, mid, end = _arc_points((float(c[0]), float(c[1])),
                                      (float(s[0]), float(s[1])), float(a[0]))

        def pt(head, xy):
            return ks.Node([ks.atom(head), ks.atom(ks.fmt_num(round(xy[0], 6))),
                            ks.atom(ks.fmt_num(round(xy[1], 6)))])
        i = kid.index(ks.child(kid, "start"))
        kid[i] = pt("start", start)
        kid.insert(i + 1, pt("mid", mid))
        kid[kid.index(ks.child(kid, "end"))] = pt("end", end)
        ks.remove_child(kid, "angle")
        done += 1
    return done


# ---- search index ---------------------------------------------------------- #

def _scan(lib_dir):
    """Fast text scan of one .pretty -> [{name, desc, tags, pads}]."""
    out = []
    for fname in sorted(os.listdir(lib_dir)):
        if not fname.endswith(".kicad_mod"):
            continue
        try:
            with open(os.path.join(lib_dir, fname), encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        head = text[:4000]
        d, t = _DESCR.search(head), _TAGS.search(head)
        pads = {ks.unescape(p) for p in _PAD.findall(text)} - {""}
        out.append({"name": fname[:-len(".kicad_mod")],
                    "desc": ks.unescape(d.group(1)) if d else "",
                    "tags": ks.unescape(t.group(1)) if t else "",
                    "pads": len(pads)})
    return out


def index_for(nick, lib_dir):
    try:
        st = os.stat(lib_dir)
    except OSError:
        return []
    key = "%s-%x.json" % (re.sub(r"[^\w.-]", "_", nick), st.st_mtime_ns)
    cache = os.path.join(INDEX_DIR, key)
    try:
        with open(cache, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        pass
    rows = _scan(lib_dir)
    try:
        os.makedirs(INDEX_DIR, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(rows, fh)
    except OSError:
        pass
    return rows


def _filter_re(pattern):
    """A symbol's ki_fp_filters glob ('R_*', 'LED_SMD:*') -> regex over lib ids."""
    rx = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
    return re.compile(("^%s$" if ":" in pattern else "^(?:.*:)?%s$") % rx, re.I)


def search(query="", project=None, lib=None, filters=None, pins=None, limit=60):
    """Rank footprints by query words over lib / name / description / tags.

    lib limits the search to one library; filters (a symbol's ki_fp_filters
    globs) and pins (the symbol's pin count) narrow it the way CvPcb does.
    With no query, every match is returned in library order (up to limit)."""
    words = [w for w in re.split(r"\s+", (query or "").lower().strip()) if w]
    rxs = [_filter_re(f) for f in (filters or []) if f]
    hits = []
    for nick, lib_dir in libraries(project).items():
        if lib and nick != lib:
            continue
        for row in index_for(nick, lib_dir):
            lib_id = "%s:%s" % (nick, row["name"])
            if rxs and not any(r.match(lib_id) or r.match(row["name"]) for r in rxs):
                continue
            if pins and row["pads"] and row["pads"] != pins:
                continue
            name = row["name"].lower()
            hay = " ".join((nick.lower(), name, row["desc"].lower(), row["tags"].lower()))
            if not all(w in hay for w in words):
                continue
            score = 0
            for w in words:
                if name == w:
                    score += 100
                elif name.startswith(w):
                    score += 40
                elif w in name:
                    score += 20
                elif w in nick.lower():
                    score += 10
                elif w in row["tags"].lower():
                    score += 8
                else:
                    score += 2
            hits.append((-score, len(hits), dict(row, lib=nick, lib_id=lib_id)))
            if not words and len(hits) >= limit:
                break
        if not words and len(hits) >= limit:
            break
    hits.sort(key=lambda t: t[:2])
    return [h for _, _, h in hits[:limit]]

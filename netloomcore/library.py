"""KiCad symbol libraries: find, flatten and search symbols.

Libraries come from the project's sym-lib-table (with ${KIPRJMOD} and the
KiCad symbol-dir variables expanded) and from KiCad's installed library
directory. A symbol that `extends` another is flattened the way eeschema
does before it goes into a schematic's lib_symbols cache.

The search index (name, description, keywords per symbol) is built with a
fast text scan and cached per library file, so the 200+ stock libraries are
only scanned once per KiCad install.
"""

from __future__ import annotations

import copy
import json
import os

from . import legacy  # noqa: F401  (old EDA_* names, ~/.eda-view)
import re

from . import sexpr as ks

SYSTEM_SYMBOL_DIRS = [
    os.environ.get("NETLOOM_KICAD_SYMBOL_DIR", ""),
    os.environ.get("KICAD10_SYMBOL_DIR", ""),
    os.environ.get("KICAD9_SYMBOL_DIR", ""),
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols",
    "/usr/share/kicad/symbols",
    "/usr/local/share/kicad/symbols",
]
INDEX_DIR = os.path.join(os.path.expanduser("~"), ".netloom", "symindex")

_LIB_ENTRY = re.compile(r'\(lib\s+\(name\s+"?([^")\s]+)"?\)\s*\(type\s+"?(\w+)"?\)\s*\(uri\s+"([^"]+)"\)')
_SYMBOL_HEAD = re.compile(r'^\t\(symbol "((?:[^"\\]|\\.)*)"', re.M)
_PROP = re.compile(r'\(property "(Description|ki_description|ki_keywords|Reference|Value|Footprint)" "((?:[^"\\]|\\.)*)"')


def system_dir():
    for d in SYSTEM_SYMBOL_DIRS:
        if d and os.path.isdir(d):
            return d
    return None


def model_dir():
    """KiCad's stock 3D model library (next to the symbols), if installed."""
    env = os.environ.get("NETLOOM_KICAD_3DMODEL_DIR", "")
    if env and os.path.isdir(env):
        return env
    sysdir = system_dir()
    d = os.path.join(os.path.dirname(sysdir), "3dmodels") if sysdir else ""
    return d if os.path.isdir(d) else None


def _expand(uri, project):
    sysdir = system_dir() or ""
    out = uri.replace("${KIPRJMOD}", project)
    out = re.sub(r"\$\{KICAD\d*_SYMBOL_DIR\}", sysdir, out)
    return os.path.expanduser(out)


def libraries(project=None):
    """{nickname: path} — project table entries win over stock libraries."""
    libs = {}
    sysdir = system_dir()
    if sysdir:
        for name in sorted(os.listdir(sysdir)):
            if name.endswith(".kicad_sym"):
                libs[name[:-len(".kicad_sym")]] = os.path.join(sysdir, name)
    if project:
        table = os.path.join(project, "sym-lib-table")
        if os.path.isfile(table):
            text = open(table, encoding="utf-8").read()
            for nick, kind, uri in _LIB_ENTRY.findall(text):
                if kind.lower() == "kicad":
                    path = _expand(uri, project)
                    if os.path.isfile(path):
                        libs[nick] = path
    return libs


def _load_lib(path):
    with open(path, encoding="utf-8") as fh:
        return ks.parse(fh.read())


def _flatten(node, by_name):
    parent_name = ks.value(node, "extends")
    if not parent_name:
        return node
    parent = by_name.get(ks.unescape(parent_name))
    if parent is None:
        return node
    parent = _flatten(parent, by_name)
    child_name = node[1].text
    flat = copy.deepcopy(parent)
    flat[1] = ks.atom(child_name, quoted=True)
    # child properties override the parent's
    props = {p[1].text: p for p in ks.children(node, "property")}
    for i, item in enumerate(flat):
        if isinstance(item, ks.Node) and item.head == "property" and item[1].text in props:
            flat[i] = copy.deepcopy(props.pop(item[1].text))
    insert_at = max((i for i, it in enumerate(flat) if isinstance(it, ks.Node) and it.head == "property"),
                    default=1) + 1
    for p in props.values():
        flat.insert(insert_at, copy.deepcopy(p))
        insert_at += 1
    old = parent[1].text
    for sub in ks.children(flat, "symbol"):
        name = sub[1].text
        if name.startswith(old + "_"):
            sub[1] = ks.atom(child_name + name[len(old):], quoted=True)
    return flat


def find_symbol(lib_id, project=None):
    """lib_id 'Lib:Name' -> flattened symbol node renamed to lib_id, or None."""
    if ":" not in lib_id:
        return None
    nick, name = lib_id.split(":", 1)
    path = libraries(project).get(nick)
    if not path:
        return None
    tree = _load_lib(path)
    by_name = {ks.unescape(n[1].text): n for n in ks.children(tree, "symbol")}
    node = by_name.get(name)
    if node is None:
        return None
    flat = _flatten(node, by_name)
    flat = copy.deepcopy(flat)
    flat[1] = ks.atom(lib_id, quoted=True)
    return flat


# ---- search index ---------------------------------------------------------- #

def _scan(path):
    """Fast text scan of one .kicad_sym -> [{name, ref, value, footprint, desc, keywords}]."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    heads = list(_SYMBOL_HEAD.finditer(text))
    out = []
    for i, m in enumerate(heads):
        chunk = text[m.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        props = dict(_PROP.findall(chunk[:6000]))
        out.append({"name": ks.unescape(m.group(1)),
                    "ref": props.get("Reference", ""),
                    "value": props.get("Value", ""),
                    "footprint": props.get("Footprint", ""),
                    "desc": props.get("Description") or props.get("ki_description", ""),
                    "keywords": props.get("ki_keywords", "")})
    return out


def _index_for(nick, path):
    try:
        st = os.stat(path)
    except OSError:
        return []
    key = "%s-%x-%x.json" % (nick, st.st_mtime_ns, st.st_size)
    cache = os.path.join(INDEX_DIR, key)
    try:
        with open(cache, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        pass
    rows = _scan(path)
    try:
        os.makedirs(INDEX_DIR, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(rows, fh)
    except OSError:
        pass
    return rows


def search(query, project=None, limit=40):
    """Rank symbols by query words over name / description / keywords."""
    words = [w for w in re.split(r"\s+", (query or "").lower().strip()) if w]
    if not words:
        return []
    hits = _ranked(words, project, len(words))
    if not hits and len(words) > 1:
        # "red LED 0603": library symbols are generic, so no symbol carries every
        # word. The symbols that carry the most of them, best first.
        hits = _ranked(words, project, 1)
    return [row for _, row in hits[:limit]]


def _ranked(words, project, need):
    """(score, row) of the symbols that carry at least `need` of the words, best first."""
    hits = []
    for nick, path in libraries(project).items():
        for row in _index_for(nick, path):
            name = row["name"].lower()
            hay = " ".join((name, row["desc"].lower(), row["keywords"].lower(), nick.lower()))
            found = [w for w in words if w in hay]
            if len(found) < need:
                continue
            score = 60 * (len(found) - need)
            for w in found:
                if name == w:
                    score += 100
                elif name.startswith(w):
                    score += 40
                elif w in name:
                    score += 20
                elif w in row["keywords"].lower():
                    score += 8
                else:
                    score += 2
            score -= len(name) * 0.1
            hits.append((score, dict(row, lib=nick, lib_id="%s:%s" % (nick, row["name"]))))
    hits.sort(key=lambda t: -t[0])
    return hits

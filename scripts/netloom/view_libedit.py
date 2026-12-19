"""Library editor API (v1): symbols and footprints of the project library.

Symbols (local-parts/parts.kicad_sym, library "parts"):
  GET  /api/v1/libedit/symbols                      -> {symbols: [{name, pins, units, ...}]}
  GET  /api/v1/libedit/symbol?id=Lib:Name           -> {symbol, checks, local}
  POST /api/v1/libedit/symbol/check   {symbol, unit?} -> {checks, preview}
  POST /api/v1/libedit/symbol/save    {symbol, original?} -> {lib_id, checks}

Footprints (local-parts/parts.pretty, library "parts"):
  GET  /api/v1/libedit/footprints                   -> {footprints: [{name, pads}]}
  GET  /api/v1/libedit/footprint?id=Lib:Name        -> {footprint, checks, local}
  POST /api/v1/libedit/footprint/check    {footprint} -> {checks, preview}
  POST /api/v1/libedit/footprint/save     {footprint, original?, overwrite?} -> {lib_id, checks}
  GET  /api/v1/libedit/footprint/packages           -> {ok, packages: [name, ...]}  (names kind 'package' accepts)
  GET  /api/v1/libedit/footprint/packages/<name>/stock -> {ok, name, lib_id: "Lib:Name" | null}
       (stock KiCad footprint of the same family, pin count, body size and pitch; open it with
       GET /footprint?id=<lib_id>; null when none matches or no KiCad footprint library is installed)
  POST /api/v1/libedit/footprint/generate {kind: chip|soic|bga|package, ...} -> {footprint, checks}
       (package: {name}, one of the names listed by /footprint/packages; anything else is a 400)
  POST /api/v1/libedit/footprint/array    {kind: grid|circular, pad, ...} -> {pads}

Any library's part can be opened; saving always writes the project library
(a part from another library becomes a copy there). Checks never block a save.
"""

import os
import re
from urllib.parse import unquote

import part_fetch
from netloomcore import footprint_edit as fpe
from netloomcore import footprints, library
from netloomcore import sexpr as ks
from netloomcore import symbol_edit as sye

LIB = "parts"


class LibEditError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def sym_path(root):
    return os.path.join(root, "local-parts", "parts.kicad_sym")


def fp_dir(root):
    return os.path.join(root, "local-parts", "parts.pretty")


def _id(value, what):
    if not isinstance(value, str) or ":" not in value or len(value) > 200 or ".." in value:
        raise LibEditError(400, "%s must look like Library:Name" % what)
    return value.split(":", 1)


# ---- symbols ---------------------------------------------------------------- #

def symbols(root):
    try:
        return {"ok": True, "lib": LIB, "symbols": sye.names(sym_path(root))}
    except (sye.SymbolError, OSError, ValueError) as exc:
        raise LibEditError(422, "cannot read the project symbol library: %s" % str(exc)[:200])


def _symbol_node(root, lib_id):
    nick, name = _id(lib_id, "id")
    if nick == LIB and os.path.isfile(sym_path(root)):
        try:
            node = sye.load(sym_path(root), name)
        except (sye.SymbolError, ValueError) as exc:
            raise LibEditError(422, str(exc)[:200])
        if node is not None:
            return node, True
    node = library.find_symbol(lib_id, root)        # flattened: a derived symbol is whole
    if node is None:
        raise LibEditError(404, "no symbol %s in the libraries" % lib_id)
    return node, False


def symbol(root, lib_id):
    node, local = _symbol_node(root, lib_id)
    desc = sye.describe(node)
    if not local:
        desc["extends"] = None                      # the copy stands on its own
    return {"ok": True, "symbol": desc, "checks": sye.check(desc), "local": local,
            "types": list(sye.PIN_TYPES), "shapes": list(sye.PIN_SHAPES), "grid": sye.GRID}


def _clean_symbol(body):
    try:
        return sye.clean(body.get("symbol"))
    except sye.SymbolError as exc:
        raise LibEditError(400, str(exc))


def symbol_check(root, body):
    import view_commands
    desc = _clean_symbol(body)
    unit = body.get("unit", 1)
    if isinstance(unit, bool) or not isinstance(unit, int) or not 1 <= unit <= desc["units"]:
        unit = 1
    preview = None
    try:
        preview = view_commands.symbol_preview_node(sye.build(desc), LIB + ":" + desc["name"], unit)
    except Exception:
        preview = None                              # a drawing is a convenience
    return {"ok": True, "checks": sye.check(desc), "preview": preview}


def symbol_save(root, body):
    desc = _clean_symbol(body)
    original = body.get("original")
    if original is not None and (not isinstance(original, str) or len(original) > 80):
        raise LibEditError(400, "original must be a symbol name")
    try:
        sye.save(sym_path(root), desc, original or None)
    except sye.SymbolError as exc:
        raise LibEditError(409 if "already exists" in str(exc) else 422, str(exc))
    part_fetch.register(root)
    return {"ok": True, "lib_id": "%s:%s" % (LIB, desc["name"]), "checks": sye.check(desc)}


# ---- footprints ------------------------------------------------------------- #

def footprint_list(root):
    out = []
    folder = fp_dir(root)
    if os.path.isdir(folder):
        for entry in sorted(os.listdir(folder), key=str.lower):
            if not entry.endswith(".kicad_mod"):
                continue
            try:
                desc = fpe.describe(fpe.load(os.path.join(folder, entry)))
            except (fpe.FootprintError, OSError, ValueError, IndexError):
                continue
            out.append({"name": entry[:-len(".kicad_mod")], "pads": len(desc["pads"])})
    return {"ok": True, "lib": LIB, "footprints": out}


def _fp_node(root, lib_id):
    nick, name = _id(lib_id, "id")
    path = os.path.join(fp_dir(root), name + ".kicad_mod")
    if nick == LIB and os.sep not in name and os.path.isfile(path):
        try:
            return fpe.load(path), True
        except (fpe.FootprintError, ValueError) as exc:
            raise LibEditError(422, str(exc)[:200])
    try:
        node = footprints.load(lib_id, root)
    except ValueError as exc:
        raise LibEditError(400, str(exc))
    if node is None:
        raise LibEditError(404, "no footprint %s in the libraries" % lib_id)
    return node, False


def _fp_meta():
    return {"pad_types": list(fpe.PAD_TYPES), "pad_shapes": list(fpe.PAD_SHAPES),
            "pad_props": list(fpe.PAD_PROPS), "chip_sizes": list(fpe.CHIP),
            "packages": list(fpe.PACKAGES)}


def footprint(root, lib_id):
    node, local = _fp_node(root, lib_id)
    desc = fpe.describe(node)
    return dict({"ok": True, "footprint": desc, "checks": fpe.check(desc), "local": local},
                **_fp_meta())


def _clean_fp(body):
    try:
        return fpe.clean(body.get("footprint"))
    except fpe.FootprintError as exc:
        raise LibEditError(400, str(exc))


def _fp_base(root, body):
    """The node whose texts, models and kept shapes the edit builds on."""
    original = body.get("original")
    if not original:
        return None
    if not isinstance(original, str):
        raise LibEditError(400, "original must be a footprint id")
    return _fp_node(root, original if ":" in original else "%s:%s" % (LIB, original))[0]


def footprint_check(root, body):
    import view_commands
    desc = _clean_fp(body)
    preview = None
    try:
        node = fpe.build(desc, _fp_base(root, body))
        preview = view_commands.footprint_preview_node(node, LIB + ":" + desc["name"])
    except Exception:
        preview = None
    return {"ok": True, "checks": fpe.check(desc), "preview": preview}


def footprint_save(root, body):
    desc = _clean_fp(body)
    base = _fp_base(root, body)
    original = str(body.get("original") or "")
    same = original in (desc["name"], "%s:%s" % (LIB, desc["name"]))
    try:
        fpe.save(fp_dir(root), desc, base, overwrite=same or bool(body.get("overwrite")))
    except fpe.FootprintError as exc:
        raise LibEditError(409 if "already exists" in str(exc) else 422, str(exc))
    part_fetch.register(root)
    return {"ok": True, "lib_id": "%s:%s" % (LIB, desc["name"]), "checks": fpe.check(desc)}


def footprint_generate(body):
    """Generate a footprint: kind chip {size}, soic {pins, wide}, bga {rows, cols, pitch, ball}
    or package {name}; the package names are: %s."""
    try:
        desc = fpe.clean(fpe.generate(body.get("kind"), body))
    except fpe.FootprintError as exc:
        raise LibEditError(400, str(exc))
    return dict({"ok": True, "footprint": dict(desc, kept=0), "checks": fpe.check(desc)},
                **_fp_meta())


footprint_generate.__doc__ = footprint_generate.__doc__ % ", ".join(fpe.PACKAGES)


def footprint_packages():
    return {"ok": True, "packages": list(fpe.PACKAGES)}


_STOCK_NAME = re.compile(r"^(?P<family>[A-Z]+)-(?P<pins>\d+)(?P<ep>-\dEP)?"
                         r"(?:_(?P<w>\d+(?:\.\d+)?)x(?P<h>\d+(?:\.\d+)?)mm)?"
                         r"(?:_P(?P<pitch>\d+(?:\.\d+)?)mm)?(?P<rest>.*)$")
_STOCK_SOT = {"SOT-23-3": ("SOT-23", "SOT-23-3"), "SOT-23-5": ("SOT-23-5",),
              "SOT-223": ("SOT-223",)}


def _stock_rank(name, canon, dims):
    """None when the stock footprint `name` is not the package, else a sort key (lower is closer)."""
    if canon in _STOCK_SOT:
        return _STOCK_SOT[canon].index(name) if name in _STOCK_SOT[canon] else None
    m = _STOCK_NAME.match(name)
    family = canon.split("-")[0]
    if not m or m.group("family") != family or int(m.group("pins")) != dims["pad_count"]:
        return None
    pitch = m.group("pitch")
    if family == "DIP":     # DIP-8_W7.62mm: pitch is implicit, the row spacing is the size
        return 0 if re.fullmatch(r"_W%s" % re.escape("%g" % dims["span"]) + "mm", m.group("rest")
                                 ) and name.count("_") == 1 else None
    if m.group("ep") and family != "QFN":    # exposed-pad variants have other pads
        return None
    if pitch is None or abs(float(pitch) - dims["pitch"]) > 1e-6 or not m.group("w"):
        return None
    w, h = float(m.group("w")), float(m.group("h"))
    if family == "TSSOP":   # body length follows the pin count; the width pins the variant
        return 0 if abs(w - dims["body_w"]) < 1e-6 and not m.group("rest") else None
    if abs(w - dims["body_w"]) > 1e-6 or abs(h - dims["body_h"]) > 1e-6:
        return None
    if family == "QFN":
        ep = re.fullmatch(r"_EP(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)mm.*", m.group("rest") or "")
        if not m.group("ep") or not ep:
            return None
        return abs(float(ep.group(1)) - dims["ep"][0]) + abs(float(ep.group(2)) - dims["ep"][1])
    return 0 if not m.group("rest") else None


_STOCK_LIBS = ("Package_DFN_QFN", "Package_QFP", "Package_TO_SOT_SMD", "Package_SO", "Package_DIP")


def footprint_stock(root, name):
    """Lib id of the stock KiCad footprint matching a supported package, or None."""
    try:
        canon = fpe.canonical_package(name)
    except fpe.FootprintError as exc:
        raise LibEditError(400, str(exc))
    import part_packages
    dims = part_packages.resolve(canon)
    out = {"ok": True, "name": canon, "lib_id": None}
    if not footprints.system_dir():
        return out
    query = canon.split("-")[0] + "-"
    if canon in _STOCK_SOT:
        query = _STOCK_SOT[canon][0]
    cands = []
    try:
        for row in footprints.search(query, root, limit=100000):
            if row["lib"] in _STOCK_LIBS:
                rank = _stock_rank(row["name"], canon, dims)
                if rank is not None:
                    cands.append((rank, row["lib_id"]))
        if cands:
            out["lib_id"] = min(cands)[1]
    except OSError:
        pass
    return out


def footprint_array(body):
    try:
        pad = fpe.clean_pad(dict(body.get("pad") or {}, at=[0, 0], number=""), "pad")
        center = body.get("center") or [0, 0]
        center = fpe._pt(center, "center")
        if body.get("kind") == "grid":
            spots = [(n, x, y, pad["angle"]) for n, x, y in fpe.grid_array(
                body.get("rows"), body.get("cols"), body.get("pitch_x"),
                body.get("pitch_y", body.get("pitch_x")), body.get("numbering", "numeric"),
                body.get("start", 1), center)]
        elif body.get("kind") == "circular":
            spots = fpe.circular_array(body.get("count"), body.get("radius"),
                                       body.get("start_angle", 0),
                                       body.get("clockwise", True) is not False,
                                       body.get("start", 1), center)
            if not body.get("rotate"):
                spots = [(n, x, y, pad["angle"]) for n, x, y, _a in spots]
        else:
            raise fpe.FootprintError("kind must be grid or circular")
    except fpe.FootprintError as exc:
        raise LibEditError(400, str(exc))
    if len(spots) > fpe.MAX_PADS:
        raise LibEditError(400, "an array has at most %d pads" % fpe.MAX_PADS)
    return {"ok": True, "pads": [dict(pad, number=n, at=[x, y], angle=a) for n, x, y, a in spots]}


# ---- dispatch --------------------------------------------------------------- #

def get(path, qs, root):
    one = lambda key: (qs.get(key) or [""])[0]
    if path == "/api/v1/libedit/symbols":
        return symbols(root)
    if path == "/api/v1/libedit/symbol":
        return symbol(root, one("id"))
    if path == "/api/v1/libedit/footprints":
        return footprint_list(root)
    if path == "/api/v1/libedit/footprint":
        return footprint(root, one("id"))
    if path == "/api/v1/libedit/footprint/packages":
        return footprint_packages()
    m = re.fullmatch(r"/api/v1/libedit/footprint/packages/([^/]+)/stock", path)
    if m:
        return footprint_stock(root, unquote(m.group(1)))
    raise LibEditError(404, "unknown library endpoint")


def post(path, body, root):
    if path == "/api/v1/libedit/symbol/check":
        return symbol_check(root, body)
    if path == "/api/v1/libedit/symbol/save":
        return symbol_save(root, body)
    if path == "/api/v1/libedit/footprint/check":
        return footprint_check(root, body)
    if path == "/api/v1/libedit/footprint/save":
        return footprint_save(root, body)
    if path == "/api/v1/libedit/footprint/generate":
        return footprint_generate(body)
    if path == "/api/v1/libedit/footprint/array":
        return footprint_array(body)
    raise LibEditError(404, "unknown library endpoint")

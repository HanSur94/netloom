"""parts.edit-part: correct a part of the project's own library after an import.

An imported symbol (easyeda2kicad) has every pin as `unspecified`, so ERC
cannot tell a supply pin from an output, and its footprint may carry a pad the
datasheet says to leave off (an exposed pad that must not be soldered). This
sets pin types and removes pins / pads in the library files under the project
and refreshes the copy every schematic of the project holds. Stock KiCad
libraries are never written.
"""

import hashlib
import json
import os
import re
import secrets

import kicad_sexpr as ks
from netloomcore import footprints as fplib
from netloomcore import library

PIN_TYPES = ("input", "output", "bidirectional", "tri_state", "passive", "free",
             "unspecified", "power_in", "power_out", "open_collector",
             "open_emitter", "no_connect")


def _inside(project_dir, path):
    root = os.path.realpath(project_dir)
    real = os.path.realpath(path)
    return real == root or real.startswith(root + os.sep)


def _pins(symbol):
    """Every (pin ...) node of a symbol, its units included."""
    out = [k for k in symbol[1:] if isinstance(k, ks.Node) and k.head == "pin"]
    for unit in ks.children(symbol, "symbol"):
        out += [(k) for k in unit[1:] if isinstance(k, ks.Node) and k.head == "pin"]
    return out


def _pin_key(pin):
    return (ks.unescape(ks.value(pin, "number") or ""), ks.unescape(ks.value(pin, "name") or ""))


def _match(pins, key):
    """Pins named by a number ("3") or a pin name ("VCC"); the number wins."""
    key = str(key)
    return [p for p in pins if _pin_key(p)[0] == key] or [p for p in pins if _pin_key(p)[1] == key]


def _change(symbol, pin_types, remove_pins):
    """Apply to one symbol node -> (changed pin numbers, removed pin numbers)."""
    changed, removed = [], []
    for key, kind in pin_types.items():
        hits = _match(_pins(symbol), key)
        if not hits:
            raise ValueError("no pin %s; the pins: %s" % (key, ", ".join(
                "%s %s" % k for k in sorted(_pin_key(p) for p in _pins(symbol)))))
        for pin in hits:
            if pin[1].text != kind:
                pin[1] = ks.atom(kind)
                changed.append(_pin_key(pin)[0])
    for key in remove_pins:
        hits = _match(_pins(symbol), key)
        if not hits:
            raise ValueError("no pin %s to remove" % key)
        for pin in hits:
            removed.append(_pin_key(pin)[0])
            for holder in [symbol] + list(ks.children(symbol, "symbol")):
                if pin in holder:
                    holder.remove(pin)
    return changed, removed


def _schematics(project_dir):
    for dirpath, dirnames, names in os.walk(project_dir):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "local-parts"]
        for name in sorted(names):
            if name.endswith(".kicad_sch"):
                yield os.path.relpath(os.path.join(dirpath, name), project_dir)


def _backup_path(project_dir, lib_id):
    # readable, and never shared by two lib_ids that differ in a folded character
    name = "%s-%s.json" % (re.sub(r"[^A-Za-z0-9._-]", "_", str(lib_id))[:80],
                           hashlib.sha1(str(lib_id).encode("utf-8")).hexdigest()[:10])
    return os.path.join(project_dir, ".netloom", "part-edit", name)


def backup_id(project_dir, lib_id):
    """The id of the change a restore would take back, or None when none is kept."""
    try:
        with open(_backup_path(project_dir, lib_id), encoding="utf-8") as fh:
            return json.load(fh).get("id")
    except (OSError, ValueError):
        return None


def has_backup(project_dir, lib_id):
    return backup_id(project_dir, lib_id) is not None


def users(project_dir, lib_id, model_of, top_only=False):
    """References of the symbols that use `lib_id`, over every schematic of the project
    (`top_only`: the sheets in the project folder itself, which is what a turn's scope
    knows)."""
    refs = []
    for rel in _schematics(project_dir):
        if top_only and os.path.dirname(rel):
            continue
        try:
            symbols = model_of(rel).items().get("symbols") or []
        except Exception:              # a sheet that does not load names no user
            continue
        refs += [s["reference"] for s in symbols
                 if s.get("lib_id") == lib_id and s.get("reference")]
    return sorted(set(refs))


def _refresh(project_dir, lib_id, model_of, write):
    """Give every schematic that holds the symbol the library's current copy."""
    fresh = library.find_symbol(lib_id, project_dir)
    updated = []
    for rel in _schematics(project_dir) if model_of else ():
        model = model_of(rel)
        if model._lib_entry(lib_id) is None:
            continue
        write(rel, lambda m=model: m.edit("edit-part", [
            {"kind": "remove-lib-symbol", "name": lib_id},
            {"kind": "add-lib-symbol", "sexpr": ks.dumps(fresh)}]))
        updated.append(rel)
    return updated


def _write(project_dir, target, text, write, files):
    rel = os.path.relpath(target, project_dir)

    def put():
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
    write(rel, put) if write else put()        # the caller's write names who changed it
    files.append(rel)


def _library_symbol(project_dir, lib_id):
    """(library path, its tree, the symbol node or None) of a project library part."""
    nick, name = lib_id.split(":", 1)
    path = library.libraries(project_dir).get(nick)
    if not path or not _inside(project_dir, path):
        raise ValueError("%s is not a library of this project: only parts under the project "
                         "(local-parts) can be changed" % nick)
    with open(path, encoding="utf-8") as fh:
        tree = ks.parse(fh.read())
    symbol = next((n for n in ks.children(tree, "symbol") if ks.unescape(n[1].text) == name), None)
    return path, tree, symbol


def restore(project_dir, lib_id, model_of=None, write=None, of=None):
    """Take the last parts.edit-part change of `lib_id` back: that one symbol in its
    library (the other symbols of the file stay as they are now) and its footprint
    as they were before it, and every schematic with that symbol again. `of` names
    the change a waiting card was made for: a newer one is not taken back by it."""
    keep = _backup_path(project_dir, lib_id)
    if not os.path.isfile(keep):
        raise ValueError("nothing to take back for %s: no earlier change of it is kept" % lib_id)
    with open(keep, encoding="utf-8") as fh:
        kept = json.load(fh)
    if of and kept.get("id") != of:
        raise ValueError("%s was changed again since this was staged: nothing taken back" % lib_id)
    files = []
    if kept.get("symbol"):
        path, tree, symbol = _library_symbol(project_dir, lib_id)
        if symbol is None:
            raise ValueError("no symbol %s in its library any more" % lib_id)
        tree[tree.index(symbol)] = ks.parse(kept["symbol"])
        _write(project_dir, path, ks.dumps(tree), write, files)
    for rel, nodes in sorted((kept.get("pads") or {}).items()):
        # the removed pads go back into the footprint as it is now: whatever else
        # was changed in it since (another part may share it) stays
        target = os.path.join(project_dir, rel)
        if not _inside(project_dir, target) or not os.path.isfile(target):
            raise ValueError("%s is not a footprint of this project any more" % rel)
        with open(target, encoding="utf-8") as fh:
            fp = ks.parse(fh.read())
        have = {ks.unescape(p[1].text) for p in ks.children(fp, "pad")
                if len(p) > 1 and isinstance(p[1], ks.Atom)}
        back = [ks.parse(text) for text in nodes]
        back = [p for p in back if ks.unescape(p[1].text) not in have]
        if back:
            fp.extend(back)
            _write(project_dir, target, ks.dumps(fp), write, files)
    updated = _refresh(project_dir, lib_id, model_of, write)
    os.remove(keep)
    return {"ok": True, "lib_id": lib_id, "restored": files, "schematics_updated": updated,
            "note": "the part is as before its last change (other parts of the library are "
                    "untouched); run design.update-pcb with replace if the footprint was changed"}


def edit(project_dir, lib_id, pin_types=None, remove_pins=None, footprint=None,
         model_of=None, write=None):
    """Change the library symbol `lib_id` (and footprint) -> a result dict.

    `model_of(rel)` gives the schematic model of a project file and `write(rel, fn)`
    runs a write to it (the agent's guarded write); both come from the caller."""
    pin_types = dict(pin_types or {})
    remove_pins = [str(p) for p in (remove_pins or [])]
    if not pin_types and not remove_pins:
        raise ValueError("nothing to do: give pin_types and / or remove_pins")
    bad = sorted({t for t in pin_types.values() if t not in PIN_TYPES})
    if bad:
        raise ValueError("pin type %s; the types: %s" % (", ".join(map(str, bad)), ", ".join(PIN_TYPES)))
    if not isinstance(lib_id, str) or ":" not in lib_id:
        raise ValueError("lib_id must look like Library:Name")
    path, tree, symbol = _library_symbol(project_dir, lib_id)
    if symbol is None:
        raise ValueError("no symbol %s in %s" % (lib_id.split(":", 1)[1],
                                                 os.path.relpath(path, project_dir)))
    was = ks.dumps(symbol)                     # kept, so the change can be taken back
    changed, removed = _change(symbol, pin_types, remove_pins)
    fp_path = None
    if footprint:                  # checked before anything is written: no half-done change
        fp_path = fplib.path_of(footprint, project_dir)
        if not fp_path or not _inside(project_dir, fp_path) or not os.path.isfile(fp_path):
            raise ValueError("%s is not a footprint of this project's own library" % footprint)
    files, old_pads, pads, fp = [], {}, [], None
    if fp_path and removed:
        with open(fp_path, encoding="utf-8") as fh:
            fp = ks.parse(fh.read())
        for pad in list(ks.children(fp, "pad")):
            number = ks.unescape(pad[1].text) if len(pad) > 1 and isinstance(pad[1], ks.Atom) else ""
            if number in removed:
                old_pads.setdefault(os.path.relpath(fp_path, project_dir), []).append(ks.dumps(pad))
                fp.remove(pad)
                pads.append(number)
    if changed or removed:
        # what a restore needs is kept before the first write: a write that fails
        # half way still leaves the way back
        keep = _backup_path(project_dir, lib_id)
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        with open(keep, "w", encoding="utf-8") as fh:
            json.dump({"lib_id": lib_id, "id": secrets.token_hex(6), "symbol": was,
                       "pads": old_pads}, fh)
        _write(project_dir, path, ks.dumps(tree), write, files)
    if pads:
        _write(project_dir, fp_path, ks.dumps(fp), write, files)
    updated = _refresh(project_dir, lib_id, model_of, write) if (changed or removed) else []
    out = {"ok": True, "lib_id": lib_id, "pin_types_set": sorted(set(changed)),
           "pins_removed": sorted(set(removed)), "pads_removed": sorted(set(pads)),
           "files": files, "schematics_updated": updated,
           "pins": [{"number": k[0], "name": k[1], "type": p[1].text}
                    for p in _pins(symbol) for k in [_pin_key(p)]]}
    if files:
        out["undo_note"] = ("the library file(s) %s are changed on disk and the editor's undo "
                            "takes back the schematics only: parts.edit-part {lib_id, restore: "
                            "true} takes the whole change back" % ", ".join(files))
    if removed and not footprint:
        out["note"] = ("the footprint still has pad(s) %s: pass footprint to remove them too, "
                       "then design.update-pcb with replace" % ", ".join(sorted(set(removed))))
    elif pads:
        out["note"] = "run design.update-pcb with replace: the board still holds the old footprint"
    return out

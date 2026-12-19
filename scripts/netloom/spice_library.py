#!/usr/bin/env python3
"""Which built-in SPICE model belongs to a part?

The answer comes from spice_models/models.json, a plain list of entries
{"values": [...], "lib_ids": [...], "file": "x.lib", "name": "<.model/.subckt name>"}.
A new part is mapped by adding an entry there; no code changes."""
import json
import os

MODEL_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spice_models")
MAPPING_FILE = os.path.join(MODEL_DIR, "models.json")


def _key(text):
    return text.strip().lower() if isinstance(text, str) else ""


def find_model(value=None, lib_id=None, mapping=MAPPING_FILE):
    """(model file path, model/subcircuit name) for a part, or None.

    Matches value or lib_id exactly, ignoring case and surrounding whitespace.
    Model files are looked up next to the mapping file."""
    value, lib_id = _key(value), _key(lib_id)
    if not (value or lib_id):
        return None
    with open(mapping, encoding="utf-8") as fh:
        entries = json.load(fh)["models"]
    for entry in entries:
        values = {_key(v) for v in entry.get("values", [])}
        lib_ids = {_key(l) for l in entry.get("lib_ids", [])}
        if (value and value in values) or (lib_id and lib_id in lib_ids):
            return os.path.join(os.path.dirname(mapping), entry["file"]), entry["name"]
    return None


def find_entry(value=None, lib_id=None, mapping=MAPPING_FILE):
    """The mapping entry of a part ({values, lib_ids, file, name, kind}), or None."""
    value, lib_id = _key(value), _key(lib_id)
    if not (value or lib_id):
        return None
    with open(mapping, encoding="utf-8") as fh:
        entries = json.load(fh)["models"]
    for entry in entries:
        if (value and value in {_key(v) for v in entry.get("values", [])}) or \
                (lib_id and lib_id in {_key(l) for l in entry.get("lib_ids", [])}):
            return entry
    return None

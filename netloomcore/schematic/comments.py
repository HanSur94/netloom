"""Comment carriers: the one place that defines how a schematic comment is stored.

A comment lives in the .kicad_sch file as a text drawing, placed off the page and
marked hidden, whose text is `PREFIX` followed by a JSON payload. Detection depends
only on the prefix, never on the hidden flag (KiCad drops it when it rewrites a
schematic text) or on the JSON being valid, so a damaged carrier is still
recognised as one and kept out of the normal texts.
"""

from __future__ import annotations

import json

PREFIX = "netloom-comment/1 "
REQUIRED = ("id", "anchors", "bbox", "thread", "resolved")


def is_carrier(text):
    return text.startswith(PREFIX)


def encode(payload):
    """Payload dict -> carrier text (the unescaped text of the drawing)."""
    return PREFIX + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def sexpr_quote(text):
    """Carrier text -> the content of a quoted s-expression atom."""
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def decode(text):
    """Carrier text -> validated payload dict, or None when it is damaged."""
    if not text.startswith(PREFIX):
        return None
    try:
        data = json.loads(text[len(PREFIX):])
    except ValueError:
        return None
    if not isinstance(data, dict) or any(k not in data for k in REQUIRED):
        return None
    bbox = data["bbox"]
    if (not isinstance(data["id"], str) or not isinstance(data["resolved"], bool)
            or not isinstance(data["anchors"], list)
            or not isinstance(data["thread"], list)
            or not all(isinstance(m, dict) for m in data["thread"])
            or not isinstance(bbox, list) or len(bbox) != 4
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                       for v in bbox)):
        return None
    return {k: data[k] for k in REQUIRED}

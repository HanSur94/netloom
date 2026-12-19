"""Schematic cleanup with a review list (server side).

`find` lists what could go: the junk the shared finder reports
(netloomcore.schematic.sch_cleanup.find_junk, four categories) and the
collinear wire pieces that can be joined. It reads only. `ops` turns the
user's ticks into one op list for the schematic model, so Remove is one undo
step. The list is recomputed on apply: an id that is no longer junk is
refused instead of deleted.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from netloomcore.schematic import document as sch_document  # noqa: E402
from netloomcore.schematic import sch_cleanup  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
import sch_model  # noqa: E402

CATEGORIES = (
    (sch_cleanup.DANGLING_WIRES, "Dangling wires"),
    (sch_cleanup.SINGLE_USE_LABELS, "Labels used once"),
    (sch_cleanup.STRAY_NO_CONNECTS, "Stray no-connects"),
    (sch_cleanup.UNCONNECTED_POWER, "Unconnected power symbols"),
)


class CleanupError(ValueError):
    pass


def _sheet(m):
    return sch_document.loader.load_text(m.dumps(), m.path)


def _external_names(m):
    """Net names the project's other sheets use: a global label with such a
    name connects across sheets and is not junk."""
    names = set()
    folder = os.path.dirname(os.path.abspath(m.path))
    try:
        files = sorted(f for f in os.listdir(folder) if f.endswith(".kicad_sch"))
    except OSError:
        return names
    for name in files[:64]:
        path = os.path.join(folder, name)
        if os.path.realpath(path) == os.path.realpath(m.path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                other = sch_document.loader.load_text(fh.read(), path)
        except (OSError, ValueError):
            continue
        names.update(lb.text for lb in other.labels if lb.kind == "global")
        for sym in other.symbols:
            if getattr(sym, "lib_id", "").startswith("power:"):
                names.add(getattr(sym, "value", "") or "")
    names.discard("")
    return names


def _describe(item):
    if item.get("text"):
        return item["text"]
    if item.get("name"):
        return item["name"]
    return ""


def junk(m):
    """The finder's items for this model's sheet (uuid, category, position ...)."""
    return sch_cleanup.find_junk(_sheet(m), _external_names(m))


def find(m):
    """{"groups": [{category, label, items}], "merges": [...], "count": n}."""
    found = junk(m)
    groups = []
    for cat, label in CATEGORIES:
        items = []
        for it in found:
            if it["category"] != cat:
                continue
            at = it.get("position") or it.get("at")
            items.append({"uuid": it["uuid"], "at": list(at) if at else None,
                          "text": _describe(it)})
        groups.append({"category": cat, "label": label, "items": items})
    merges = sch_cleanup.plan_wire_merges(_sheet(m))
    return {"groups": groups, "merges": merges, "count": len(found)}


def ops(m, uuids, merge):
    """Model ops for the ticked items (and the wire merges when `merge`)."""
    if not isinstance(uuids, list) or len(uuids) > 5000 or not all(isinstance(u, str) for u in uuids):
        raise CleanupError("uuids must be a list of item ids")
    current = {it["uuid"] for it in junk(m)}
    stale = [u for u in uuids if u not in current]
    if stale:
        raise CleanupError("no longer removable (the sheet changed): %s" % ", ".join(stale[:3]))
    gone = list(dict.fromkeys(uuids))
    out = []
    if merge:
        # removals first in the plan, so a wire that goes is never a merge end
        for run in sch_cleanup.plan_wire_merges(_sheet(m)):
            if run["uuid"] in gone or any(u in gone for u in run["removed"]):
                continue
            node = ks.parse(ks.dumps(m.find(run["uuid"])))
            pts = ks.child(node, "pts")
            fresh = sch_model.wire_node({"start": run["start"], "end": run["end"]})
            node[node.index(pts)] = ks.child(fresh, "pts")
            out.append({"kind": "replace", "uuid": run["uuid"], "sexpr": ks.dumps(node)})
            gone += run["removed"]
    if gone:
        out.insert(0, {"kind": "delete", "uuids": gone})
    if not out:
        raise CleanupError("nothing chosen to clean up")
    return out, len(uuids), sum(1 for o in out if o["kind"] == "replace")

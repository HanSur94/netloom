"""Project-wide search for the v6 find box (GET /api/v1/search?q=).

Searches every schematic and board of the project (the cached v1
documents): symbol references, values, library ids, footprints and every
other field (MPN, LCSC, …), net names, labels, sheet names and text notes;
footprint references / values / libraries / properties and nets on boards.
Each hit names its file and what to reveal there (uuid, net, point).

Ranking: exact match > prefix > word prefix > substring, references before
values before other fields; ties: the open file first, then parts before
footprints, nets, labels; then file and label. Case-insensitive; all
query words must match the same item.
"""

import re

MAX_RESULTS = 60
KIND_ORDER = {"symbol": 0, "footprint": 1, "net": 2, "label": 3, "sheet": 4, "text": 5}


def _score(q_words, text):
    """0 (best) .. 3, or None when a query word does not match."""
    t = text.lower()
    worst = 0
    for w in q_words:
        if t == w:
            s = 0
        elif t.startswith(w):
            s = 1
        elif re.search(r"(^|[\s_/:.(\-])" + re.escape(w), t):
            s = 2
        elif w in t:
            s = 3
        else:
            return None
        worst = max(worst, s)
    return worst


def _best(q_words, candidates):
    """[(text, weight)] -> (score, matched text) of the best candidate."""
    best = None
    for text, weight in candidates:
        if not text:
            continue
        s = _score(q_words, str(text))
        if s is not None and (best is None or s + weight < best[0]):
            best = (s + weight, str(text))
    return best


def search(root, query, api, current=""):
    """`api` is view_api_v1 (documents, design_files) - injected, no cycle.
    Hits in `current` (the open file) come first among equal scores."""
    q_words = [w for w in query.lower().split() if w][:6]
    if not q_words:
        return {"ok": True, "query": query, "results": []}
    hits = []
    for rel in api.design_files(root):
        kind = "sch" if rel.endswith(".kicad_sch") else "pcb"
        try:
            doc = api.document(root, kind, rel)
        except api.ApiError:
            continue
        if kind == "sch":
            _search_sch(doc, rel, q_words, hits)
        else:
            _search_pcb(doc, rel, q_words, hits)
    hits.sort(key=lambda h: (h["score"], h["file"] != current, KIND_ORDER.get(h["kind"], 9), h["file"], h["label"]))
    return {"ok": True, "query": query, "total": len(hits), "results": hits[:MAX_RESULTS]}


def _search_sch(doc, rel, q, hits):
    for s in doc["symbols"]:
        fields = {f["name"]: f["text"] for f in s["fields"]}
        if s.get("power"):
            continue                          # power symbols are found as nets
        cand = [(s["ref"], 0), (s["value"], 0.5), (s["lib_id"], 1), (fields.get("Footprint"), 1.5)]
        cand += [(v, 1.5) for k, v in fields.items() if k not in ("Reference", "Value", "Footprint", "Datasheet")]
        best = _best(q, cand)
        if best:
            detail = ", ".join(x for x in (s["value"], s["lib_id"]) if x)
            if best[1] not in (s["ref"], s["value"], s["lib_id"]):
                detail = "%s, %s" % (best[1], detail)
            hits.append({"kind": "symbol", "file": rel, "label": s["ref"], "detail": detail,
                         "uuid": s["uuid"], "at": s["at"], "score": best[0]})
    for n in doc["nets"]:
        best = _best(q, [(n["name"], 0), (n["name"].lstrip("/"), 0)])
        if best:
            pins = [p for p in n["pins"] if not p[0].startswith("#")]
            hits.append({"kind": "net", "file": rel, "label": n["name"].lstrip("/") or n["name"],
                         "detail": "%d pins" % len(pins), "net": n["id"], "net_name": n["name"],
                         "score": best[0]})
    for l in doc["labels"]:
        best = _best(q, [(l["text"], 0.5)])
        if best:
            hits.append({"kind": "label", "file": rel, "label": l["text"], "detail": "%s label" % l["kind"],
                         "uuid": l["uuid"], "at": l["at"], "score": best[0]})
    for sh in doc["sheets"]:
        best = _best(q, [(sh.get("name"), 0.5), (sh.get("file"), 1)])
        if best:
            hits.append({"kind": "sheet", "file": rel, "label": sh.get("name") or sh.get("file"),
                         "detail": "sheet: %s" % sh.get("file"), "uuid": sh["uuid"], "at": sh["at"],
                         "score": best[0]})
    for t in doc["texts"]:
        best = _best(q, [(t.get("text"), 2)])
        if best:
            hits.append({"kind": "text", "file": rel, "label": t["text"][:60], "detail": "text",
                         "uuid": t.get("uuid"), "at": t["at"], "score": best[0]})


def _search_pcb(doc, rel, q, hits):
    for f in doc["footprints"]:
        cand = [(f["ref"], 0), (f["value"], 0.5), (f["lib"], 1)]
        cand += [(v, 1.5) for v in (f.get("props") or {}).values()]
        best = _best(q, cand)
        if best:
            hits.append({"kind": "footprint", "file": rel, "label": f["ref"],
                         "detail": "%s, %s, %s" % (f["value"], f["lib"], "top" if f["side"] == "F" else "bottom"),
                         "uuid": f["uuid"], "at": f["at"], "score": best[0]})
    for n in doc["nets"]:
        best = _best(q, [(n, 0), (n.lstrip("/"), 0)])
        if best:
            hits.append({"kind": "net", "file": rel, "label": n.lstrip("/") or n, "detail": "board net",
                         "net_name": n, "score": best[0]})

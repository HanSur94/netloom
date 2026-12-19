"""Scoring for the PDF spike: when does a found symbol or reference text count as labelled.

Pure Python, standard library only (no pdfplumber, no KiCad, no netloomcore).
The rule is stated in README.md ("Matching rule"); tests/test_pdf_spike.py pins it.

Input shapes (plain dicts, JSON friendly):
  label  - an entry of `<pdf>.labels.json` "symbols" (id, reference, printed_references,
           library_part, value, units_drawn).
  found  - {"id": str, "texts": [reference texts attached to the cluster],
            "library_part": "Lib:Name" or None, "net": net-name text (power symbols),
            "body": optional printed reference of the labelled symbol whose body the
            cluster really covers, when the caller knows it}.
"""

MISSED = "missed"
EXTRA = "extra"
SPLIT = "split"
MERGED = "merged"
WRONG_REFERENCE = "wrong_reference"
WRONG_LIBRARY = "wrong_library"
KINDS = (MISSED, EXTRA, SPLIT, MERGED, WRONG_REFERENCE, WRONG_LIBRARY)


def ratio(numerator, denominator, empty):
    """numerator/denominator, or `empty` when the denominator is 0 (never divides by zero)."""
    return numerator / denominator if denominator else empty


def _metrics(tp, found, labelled):
    return {"found": found, "labelled": labelled, "tp": tp,
            "precision": ratio(tp, found, 1.0), "recall": ratio(tp, labelled, 1.0)}


def _mismatch(kind, reference, scope="symbol", detail=""):
    return {"kind": kind, "scope": scope, "reference": reference, "detail": detail}


def _label_key(label):
    """What a label is called in a mismatch: its reference, or its id for power symbols."""
    return label["reference"] or label["id"]


def score_symbols(found, labels):
    """Score found symbols against labelled ones.

    Returns (metrics, mismatches). Metrics: found, labelled, tp, precision, recall,
    library_matches. `found` counts entities: clusters holding units of one label count once.
    """
    by_text = {t: lab for lab in labels for t in lab["printed_references"]}
    mismatches = []
    claims = {}       # label id -> clusters whose texts map only to that label
    unmatched = []    # clusters without a labelled text: extra, or power symbols
    settled = set()   # label ids already reported as merged / split / wrong reference
    for sym in found:
        hit = []
        for t in sym.get("texts", []):
            lab = by_text.get(t)
            if lab is not None and lab not in hit:
                hit.append(lab)
        if len(hit) > 1:
            for lab in hit:
                settled.add(lab["id"])
                mismatches.append(_mismatch(MERGED, _label_key(lab), detail=sym["id"]))
        elif hit:
            body = sym.get("body")
            if body is not None and by_text.get(body) is not hit[0]:
                settled.add(hit[0]["id"])
                text = next(t for t in sym["texts"] if by_text.get(t) is hit[0])
                mismatches.append(_mismatch(WRONG_REFERENCE, text, detail=sym["id"]))
            else:
                claims.setdefault(hit[0]["id"], []).append(sym)
        else:
            unmatched.append(sym)

    matched = {}  # label id -> clusters that count as correct
    for lab in labels:
        syms = claims.get(lab["id"], [])
        if len(syms) > lab["units_drawn"]:
            settled.add(lab["id"])
            mismatches.append(_mismatch(SPLIT, _label_key(lab), detail=", ".join(s["id"] for s in syms)))
        elif syms:
            matched[lab["id"]] = syms

    # power symbols (no reference): the net name stands in for the reference text
    power_free = [lab for lab in labels if lab["reference"] is None and lab["id"] not in matched]
    for sym in unmatched:
        lab = next((p for p in power_free if sym.get("net") is not None and sym["net"] == p["value"]), None)
        if lab is None:
            name = (sym.get("texts") or [sym.get("net") or sym["id"]])[0]
            mismatches.append(_mismatch(EXTRA, name, detail=sym["id"]))
        else:
            power_free.remove(lab)
            matched[lab["id"]] = [sym]
    for lab in labels:
        if lab["id"] not in matched and lab["id"] not in settled:
            mismatches.append(_mismatch(MISSED, _label_key(lab)))

    by_id = {lab["id"]: lab for lab in labels}
    library_ok = 0
    for lid, syms in matched.items():
        label = by_id[lid]
        wrong = [s for s in syms if s.get("library_part") != label["library_part"]]
        for s in wrong:
            if s.get("library_part") is not None:
                mismatches.append(_mismatch(WRONG_LIBRARY, _label_key(label),
                                            detail="%s != %s" % (s["library_part"], label["library_part"])))
        library_ok += not wrong

    counted = sum(len(v) for v in matched.values())
    entities = len(matched) + len(found) - counted
    metrics = _metrics(len(matched), entities, len(labels))
    metrics["library_matches"] = library_ok
    return metrics, mismatches


def score_references(found_texts, labels):
    """Score found reference texts: a text counts when it equals a labelled printed reference.

    A text found twice counts once as TP; the repeat is extra. Returns (metrics, mismatches).
    """
    wanted = {t for lab in labels for t in lab["printed_references"]}
    seen = set()
    mismatches = []
    for t in found_texts:
        if t in wanted and t not in seen:
            seen.add(t)
        else:
            mismatches.append(_mismatch(EXTRA, t, scope="text"))
    for t in sorted(wanted - seen):
        mismatches.append(_mismatch(MISSED, t, scope="text"))
    return _metrics(len(seen), len(found_texts), len(wanted)), mismatches

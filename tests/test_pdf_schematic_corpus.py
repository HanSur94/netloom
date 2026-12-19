"""pdf_schematic measured on PDFs exported by real EDA tools (tests/fixtures/pdf_schematic/).

Every PDF has a `<stem>.labels.json` (format: see the README in that directory). A PDF with a
`<stem>.kicad_sch` next to it is a KiCad export: everything labelled must be found. Any other
PDF (Altium/EAGLE) is held to recall floors, and the failure message lists what was missed.
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(ROOT, "tests", "fixtures", "pdf_schematic")
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import pdf_schematic as ps  # noqa: E402

PDFS = sorted(n for n in os.listdir(CORPUS) if n.endswith(".pdf")) if os.path.isdir(CORPUS) else []
KICAD = [n for n in PDFS if os.path.exists(os.path.join(CORPUS, n[:-4] + ".kicad_sch"))]
OTHER = [n for n in PDFS if n not in KICAD]

# Recall (0..1) measured on the unchanged reader when this test was written; a lower value fails.
RECALL_FLOOR = {}  # stem -> {"parts": float, "nets": float}
# KiCad PDFs the reader does not yet read completely: stem -> reason listing the misses.
KNOWN_MISSES = {}


def _labels(name):
    path = os.path.join(CORPUS, name[:-4] + ".labels.json")
    assert os.path.isfile(path), "%s has no labels file %s" % (name, os.path.basename(path))
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _read(name):
    pytest.importorskip("pdfplumber", reason="pdfplumber is not installed (requirements-pdf.txt)")
    result = ps.read_pdf(os.path.join(CORPUS, name))
    assert "error" not in result, "%s: %s" % (name, result)
    return result


def _pin_set(connections):
    out = set()
    for c in connections:
        if isinstance(c, str):  # "R1.1" or "R1:1"
            ref, _, pin = c.replace(":", ".").partition(".")
        else:
            ref, pin = c["reference"], c["pin"]
        out.add((str(ref), str(pin)))
    return out


def _missed(labels, result):
    """(missed parts, missed nets) as readable strings."""
    found = {(p["reference"], p["value"]) for p in result["parts"]}
    read_nets = [_pin_set(n["connections"]) for n in result["nets"]]
    parts = ["%s (%s)" % (p["reference"], p.get("value")) for p in labels["parts"]
             if (p["reference"], p.get("value")) not in found]
    nets = []
    for n in labels["nets"]:
        want = _pin_set(n.get("connections", n.get("pins", [])))
        if not any(want <= got for got in read_nets):
            nets.append("%s: %s" % (n.get("name"), ", ".join(sorted("%s.%s" % p for p in want))))
    return parts, nets


def test_corpus_has_pdfs():
    if not PDFS:  # nothing committed yet (T1 of the plan): skip visibly, never pass silently
        pytest.skip("tests/fixtures/pdf_schematic/ holds no PDFs yet: the real-tool corpus is missing")
    assert KICAD, "no KiCad PDF (with a .kicad_sch next to it) in %s" % CORPUS
    assert OTHER, "no non-KiCad (Altium/EAGLE) PDF in %s" % CORPUS


@pytest.mark.parametrize("name", PDFS)
def test_every_pdf_has_labels(name):
    labels = _labels(name)
    assert labels["parts"] and labels["nets"]


@pytest.mark.parametrize("name", KICAD)
def test_kicad_pdf_everything_labelled_is_found(request, name):
    labels = _labels(name)
    result = _read(name)
    if name[:-4] in KNOWN_MISSES:
        request.applymarker(pytest.mark.xfail(strict=True, reason=KNOWN_MISSES[name[:-4]]))
    parts, nets = _missed(labels, result)
    assert not parts and not nets, "missed parts %s, missed nets %s" % (parts, nets)


@pytest.mark.parametrize("name", OTHER)
def test_other_pdf_recall_floor(name):
    labels = _labels(name)
    floor = RECALL_FLOOR.get(name[:-4])
    assert floor, "no recall floor measured for %s: add it to RECALL_FLOOR" % name
    parts, nets = _missed(labels, _read(name))
    got = {"parts": 1 - len(parts) / len(labels["parts"]),
           "nets": 1 - len(nets) / len(labels["nets"])}
    low = [k for k in got if got[k] < floor[k]]
    assert not low, "recall below floor %s (got %s); missed parts %s; missed nets %s" % (
        floor, got, parts, nets)

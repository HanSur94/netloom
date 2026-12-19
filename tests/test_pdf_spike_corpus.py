"""The PDF spike corpus (tools/pdf-spike/): PDFs and ground-truth labels agree in shape."""

import json
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(ROOT, "tools", "pdf-spike")
LIB_PART = re.compile(r"^[^:\s][^:]*:[^:\s][^:]*$")


def _files(suffix):
    return sorted(n for n in os.listdir(CORPUS) if n.endswith(suffix))


def _stems(suffix):
    return {n[: -len(suffix)] for n in _files(suffix)}


def _label(stem):
    with open(os.path.join(CORPUS, stem + ".labels.json"), encoding="utf-8") as f:
        return json.load(f)


def _stream(stem):
    """The page content stream; the generator writes it uncompressed."""
    with open(os.path.join(CORPUS, stem + ".pdf"), "rb") as f:
        data = f.read()
    return data.split(b"stream\n", 1)[1].split(b"\nendstream", 1)[0].decode("latin-1")


PDF_STEMS = sorted(_stems(".pdf")) if os.path.isdir(CORPUS) else []


def test_exactly_three_pdfs():
    assert len(_files(".pdf")) == 3


def test_pdfs_are_valid_pdf_files():
    for name in _files(".pdf"):
        with open(os.path.join(CORPUS, name), "rb") as f:
            data = f.read()
        assert data.startswith(b"%PDF-"), name
        assert data.rstrip().endswith(b"%%EOF"), name


def test_one_label_file_per_pdf():
    assert _stems(".pdf") == _stems(".labels.json")


@pytest.mark.parametrize("stem", PDF_STEMS)
def test_label_file_content(stem):
    label = _label(stem)
    assert isinstance(label["wire_count"], int)
    assert not isinstance(label["wire_count"], bool)
    assert label["wire_count"] >= 0
    symbols = label["symbols"]
    assert symbols
    refs = []
    for sym in symbols:
        ref = sym["reference"]
        if ref is not None:  # null = explicit no-reference marker (power symbols)
            assert isinstance(ref, str) and ref.strip()
            refs.append(ref)
        assert LIB_PART.match(sym["library_part"]), sym
        assert isinstance(sym["value"], str) and sym["value"].strip(), sym
        assert isinstance(sym["units_drawn"], int) and sym["units_drawn"] >= 1
        printed = sym["printed_references"]
        assert isinstance(printed, list) and all(isinstance(t, str) and t.strip() for t in printed)
        if ref is None:
            assert printed == []
        else:
            assert len(printed) == sym["units_drawn"]
            assert all(t.startswith(ref) for t in printed), sym
    assert len(refs) == len(set(refs)), "duplicate printed reference"
    ids = [sym["id"] for sym in symbols]
    assert all(isinstance(i, str) and i.strip() for i in ids)
    assert len(ids) == len(set(ids)), "symbol entries not distinguishable"


def test_readme_and_requirements():
    with open(os.path.join(CORPUS, "README.md"), encoding="utf-8") as f:
        readme = f.read()
    for stem in PDF_STEMS:
        assert stem + ".pdf" in readme
    with open(os.path.join(CORPUS, "requirements.txt"), encoding="utf-8") as f:
        assert "pdfplumber" in f.read()


def test_pdfplumber_only_declared_in_spike():
    for rel in ("requirements-deepagents.txt", "requirements-dxf.txt",
                "requirements-mcp.txt", os.path.join("web", "package.json")):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            assert "pdfplumber" not in f.read(), rel
    for top in ("scripts/netloom", "netloomcore"):
        for dirpath, _dirs, names in os.walk(os.path.join(ROOT, top)):
            for n in names:
                if n.endswith(".py"):
                    with open(os.path.join(dirpath, n), encoding="utf-8") as f:
                        assert "pdfplumber" not in f.read(), n


@pytest.mark.parametrize("stem", PDF_STEMS)
def test_pdf_is_vector_drawing(stem):
    pdfplumber = pytest.importorskip(
        "pdfplumber", reason="pdfplumber not installed (tools/pdf-spike/requirements.txt)")
    with pdfplumber.open(os.path.join(CORPUS, stem + ".pdf")) as pdf:
        for page in pdf.pages:
            vectors = len(page.lines) + len(page.rects) + len(page.curves)
            assert vectors > 0
            area = page.width * page.height
            assert not any(i["width"] * i["height"] > 0.9 * area for i in page.images)


@pytest.mark.parametrize("stem", PDF_STEMS)
def test_pdf_records_producer_version(stem):
    with open(os.path.join(CORPUS, stem + ".pdf"), "rb") as f:
        assert re.search(rb"/Producer \(gen_corpus\.py \d+\.\d+\)", f.read())
    with open(os.path.join(CORPUS, "README.md"), encoding="utf-8") as f:
        assert re.search(r"gen_corpus\.py` \d+\.\d+", f.read())


@pytest.mark.parametrize("stem", PDF_STEMS)
def test_printed_references_are_unique_in_the_pdf(stem):
    """Checked against the texts the PDF really prints, not only against the label file."""
    texts = re.findall(r"\(([^)]*)\) Tj", _stream(stem))
    printed = [t for sym in _label(stem)["symbols"] for t in sym["printed_references"]]
    assert printed
    assert len(printed) == len(set(printed)), "label lists a printed reference twice"
    for ref in printed:
        assert texts.count(ref) == 1, "%s is printed %d times" % (ref, texts.count(ref))
    # every other printed text is a labelled value, so no unlabelled reference is on the page
    values = {sym["value"] for sym in _label(stem)["symbols"]}
    assert set(texts) - set(printed) <= values


@pytest.mark.parametrize("stem", PDF_STEMS)
def test_wire_count_matches_drawn_segments(stem):
    """No zero-length segment is drawn, so a wire count never includes an invisible wire."""
    segments = re.findall(r"^(\S+) (\S+) m (\S+) (\S+) l S$", _stream(stem), re.M)
    assert segments
    assert all((x1, y1) != (x2, y2) for x1, y1, x2, y2 in segments)
    assert 0 < _label(stem)["wire_count"] <= len(segments)

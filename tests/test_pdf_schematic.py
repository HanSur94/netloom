"""pdf_schematic: vector PDF schematic page -> plain data (parts, nets, confidence, errors)."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import pdf_schematic as ps  # noqa: E402

try:
    import pdfplumber  # noqa: F401
except ImportError:
    pdfplumber = None

def _too_old():
    """requirements-pdf.txt asks for 0.11 or newer: older ones find fewer lines in a PDF."""
    try:
        return tuple(int(n) for n in pdfplumber.__version__.split(".")[:2]) < (0, 11)
    except (AttributeError, ValueError):
        return False


needs_pdfplumber = pytest.mark.skipif(
    pdfplumber is None or _too_old(),
    reason="pdfplumber not installed" if pdfplumber is None
    else "pdfplumber older than 0.11 (see requirements-pdf.txt)")
CORPUS = os.path.join(ROOT, "tools", "pdf-spike")
STEMS = ("divider-power", "dual-opamp-multiunit", "dense-grid")
CONFIDENCE = ("high", "medium", "low")


# ---- hand-built input (page coordinates, y downwards) ---------------------- #

def word(text, x, top, w=14, h=8):
    return {"text": text, "x0": x, "x1": x + w, "top": top, "bottom": top + h}


def rect(x, top, w=40, h=16):
    return {"x0": x, "x1": x + w, "top": top, "bottom": top + h}


def line(x1, y1, x2, y2):
    return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}


def two_pin(ref, value, x=100, top=100, with_value=True):
    """A box with reference above and (optionally) value below; returns words, rect."""
    words = [word(ref, x, top - 11)]
    if with_value:
        words.append(word(value, x, top + 17))
    return words, rect(x, top)


def part(result, ref):
    return next(p for p in result["parts"] if p["reference"] == ref)


def net(result, name):
    return next(n for n in result["nets"] if n["name"] == name)


def all_items(result):
    return result["parts"] + result["nets"] + result["notes"] + result["power_symbols"]


# ---- part choice: prefix and value, not box shape -------------------------- #

@pytest.mark.parametrize("ref,value,lib", [
    ("R1", "10k", "Device:R"), ("C1", "100nF", "Device:C"), ("L1", "10uH", "Device:L"),
    ("D1", "1N4148", "Device:D"), ("LED1", "red", "Device:LED"),
    ("U1", "LM358", "Amplifier_Operational:LM358"),
])
def test_part_choice_follows_prefix_and_value_not_shape(ref, value, lib):
    words, body = two_pin(ref, value)
    res = ps.read_primitives(words, [body], [line(60, 108, 100, 108)])
    assert part(res, ref)["library_part"] == lib


def test_same_box_is_resistor_or_capacitor_by_prefix():
    w1, b1 = two_pin("R1", "1k", 100, 100)
    w2, b2 = two_pin("C1", "1k", 200, 100)
    res = ps.read_primitives(w1 + w2, [b1, b2], [line(60, 108, 100, 108)])
    assert part(res, "R1")["library_part"] == "Device:R"
    assert part(res, "C1")["library_part"] == "Device:C"


def test_unit_letters_make_one_part_with_two_units():
    words = [word("U1A", 150, 60), word("LM358", 150, 120), word("U1B", 150, 150), word("LM358", 150, 210)]
    res = ps.read_primitives(words, [rect(150, 70, 60, 50), rect(150, 160, 60, 50)],
                             [line(100, 95, 150, 95)])
    assert [p["reference"] for p in res["parts"]] == ["U1"]
    u1 = part(res, "U1")
    assert u1["library_part"] == "Amplifier_Operational:LM358"
    assert u1["units"] == ["A", "B"]
    assert u1["printed_references"] == ["U1A", "U1B"]
    assert u1["pin_count"] == 8


def test_distinct_parts_sharing_a_prefix_are_not_merged():
    w1, b1 = two_pin("U1", "LM358", 100, 100)
    w2, b2 = two_pin("U2", "LM358", 250, 100)
    res = ps.read_primitives(w1 + w2, [b1, b2], [line(60, 108, 100, 108)])
    assert sorted(p["reference"] for p in res["parts"]) == ["U1", "U2"]


# ---- confidence ------------------------------------------------------------- #

def test_part_without_value_is_kept_low_with_prefix_only_choice():
    words, body = two_pin("R7", None, with_value=False)
    res = ps.read_primitives(words, [body], [line(60, 108, 100, 108)])
    p = part(res, "R7")
    assert p["value"] is None
    assert p["library_part"] == "Device:R"
    assert p["confidence"] == "low" and p["reason"]


def test_unknown_ic_value_gets_no_invented_library_part():
    words, body = two_pin("U3", "XYZ9000")
    p = part(ps.read_primitives(words, [body], [line(60, 108, 100, 108)]), "U3")
    assert p["library_part"] is None and p["value"] == "XYZ9000"
    assert p["confidence"] == "low" and p["reason"]


def test_reference_without_body_is_kept_low():
    res = ps.read_primitives([word("R1", 10, 10)], [], [line(0, 0, 5, 5)])
    p = part(res, "R1")
    assert p["confidence"] == "low" and p["bbox"] is None


def test_dangling_wire_end_is_unread_and_invents_no_connection():
    words, body = two_pin("R1", "10k")
    res = ps.read_primitives(words, [body], [line(60, 108, 100, 108), line(140, 108, 170, 108)])
    ends = [u for u in res["unread"] if u["kind"] == "wire_end"]
    assert [(u["x"], u["y"]) for u in ends] == [(60, 108), (170, 108)] or {
        (u["x"], u["y"]) for u in ends} == {(60, 108), (170, 108)}
    assert all(u["confidence"] == "low" and u["reason"] for u in ends)
    assert all(len(n["connections"]) <= 1 for n in res["nets"])


def test_every_item_has_confidence_and_reason_below_high():
    words, body = two_pin("R1", "10k")
    w2, b2 = two_pin("C1", None, 250, 100, with_value=False)
    res = ps.read_primitives(words + w2 + [word("hello", 10, 250)], [body, b2],
                             [line(140, 108, 250, 108), line(10, 10, 20, 10)])
    items = all_items(res) + res["unread"]
    assert items
    for it in items:
        assert it["confidence"] in CONFIDENCE
        if it["confidence"] != "high":
            assert isinstance(it["reason"], str) and it["reason"]
    assert res["notes"][0]["text"] == "hello"


def test_two_pin_connections_and_net_names():
    words, body = two_pin("R1", "10k")
    pw = [word("+3V3", 40, 70)]
    lines = [line(60, 80, 60, 70), line(54, 70, 66, 70), line(60, 80, 60, 108),
             line(60, 108, 100, 108)]
    res = ps.read_primitives(words + pw, [body], lines)
    assert res["power_symbols"][0]["net"] == "+3V3"
    assert res["power_symbols"][0]["library_part"] == "power:+3V3"
    assert {"reference": "R1", "pin": "1"}.items() <= net(res, "+3V3")["connections"][0].items()


def test_result_is_plain_json():
    words, body = two_pin("R1", "10k")
    res = ps.read_primitives(words, [body], [line(60, 108, 100, 108)])
    assert json.loads(json.dumps(res)) == res


# ---- errors ------------------------------------------------------------------ #

def test_no_vector_graphics_needs_raster():
    res = ps.read_primitives([word("R1", 1, 1)], [], [])
    assert res["error"] == "raster_needed" and "raster" in res["message"]


def test_text_file_with_pdf_extension_needs_raster(tmp_path):
    f = tmp_path / "x.pdf"
    f.write_text("not a pdf at all")
    res = ps.read_pdf(str(f))
    assert res["error"] == "raster_needed" and "raster" in res["message"]


def test_missing_file_needs_raster(tmp_path):
    res = ps.read_pdf(str(tmp_path / "nope.pdf"))
    assert res["error"] == "raster_needed" and "raster" in res["message"]


def test_missing_pdfplumber_is_named(tmp_path, monkeypatch):
    f = tmp_path / "x.pdf"
    f.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setitem(sys.modules, "pdfplumber", None)
    res = ps.read_pdf(str(f))
    assert res["error"] == "missing_dependency"
    assert "pdfplumber" in res["message"] and "requirements-pdf.txt" in res["message"]


def test_requirements_file_declares_pdfplumber():
    with open(os.path.join(ROOT, "requirements-pdf.txt"), encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip() and not ln.startswith("#")]
    assert any(ln.startswith("pdfplumber") for ln in lines)


@needs_pdfplumber
def test_page_without_graphics_needs_raster(tmp_path):
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Contents 4 0 R >>",
            "<< /Length 0 >>\nstream\n\nendstream"]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += ("%d 0 obj\n%s\nendobj\n" % (i, body)).encode()
    xref = len(out)
    out += ("xref\n0 5\n0000000000 65535 f \n" + "".join("%010d 00000 n \n" % o for o in offsets)
            + "trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref).encode()
    f = tmp_path / "empty.pdf"
    f.write_bytes(out)
    res = ps.read_pdf(str(f))
    assert res["error"] == "raster_needed" and "raster" in res["message"]


# ---- corpus ------------------------------------------------------------------ #

def _labels(stem):
    with open(os.path.join(CORPUS, stem + ".labels.json"), encoding="utf-8") as f:
        return json.load(f)


def _read(stem):
    return ps.read_pdf(os.path.join(CORPUS, stem + ".pdf"))


@needs_pdfplumber
@pytest.mark.parametrize("stem", STEMS)
def test_corpus_parts_and_power_symbols_match_labels(stem):
    res = _read(stem)
    assert "error" not in res
    labels = _labels(stem)["symbols"]
    for lab in labels:
        if lab["reference"]:
            p = part(res, lab["reference"])
            assert p["value"] == lab["value"]
            assert p["library_part"] == lab["library_part"]
            assert p["printed_references"] == lab["printed_references"]
            assert p["pin_count"] and p["pin_count"] >= 2
        else:
            assert any(s["net"] == lab["value"] and s["library_part"] == lab["library_part"]
                       for s in res["power_symbols"])
    assert len(res["parts"]) == sum(1 for lab in labels if lab["reference"])
    assert len(res["power_symbols"]) == sum(1 for lab in labels if not lab["reference"])


@needs_pdfplumber
@pytest.mark.parametrize("stem", STEMS)
def test_corpus_capacitors_are_never_resistors(stem):
    for p in _read(stem)["parts"]:
        if p["reference"].startswith("C"):
            assert p["library_part"].startswith("Device:C")
            assert p["library_part"] != "Device:R"


@needs_pdfplumber
def test_corpus_opamp_is_one_part_with_two_units():
    res = _read("dual-opamp-multiunit")
    u = [p for p in res["parts"] if p["reference"].startswith("U")]
    assert len(u) == 1 and u[0]["reference"] == "U1"
    assert u[0]["library_part"] == "Amplifier_Operational:LM358"
    assert u[0]["units"] == ["A", "B"]
    assert u[0]["printed_references"] == ["U1A", "U1B"]


@needs_pdfplumber
def test_corpus_divider_nets():
    res = _read("divider-power")
    assert [c["reference"] for c in net(res, "+3V3")["connections"]] == ["R1"]
    assert net(res, "+3V3")["connections"][0]["pin"] == "1"
    assert [(c["reference"], c["pin"]) for c in net(res, "GND")["connections"]] == [("C1", "2")]
    mid = [n for n in res["nets"] if {c["reference"] for c in n["connections"]} == {"R1", "R2"}]
    assert len(mid) == 1 and mid[0]["name"].startswith("Net-")
    assert mid[0]["confidence"] == "medium" and mid[0]["reason"]


@needs_pdfplumber
def test_corpus_opamp_nets_connect_to_unit_pins():
    res = _read("dual-opamp-multiunit")
    pairs = {(c["reference"], c.get("unit")) for n in res["nets"] for c in n["connections"]}
    assert ("U1", "A") in pairs and ("U1", "B") in pairs
    assert any({c["reference"] for c in n["connections"]} == {"R1", "U1"} for n in res["nets"])


@needs_pdfplumber
@pytest.mark.parametrize("stem", STEMS)
def test_corpus_result_is_plain_json_with_confidence(stem):
    res = _read(stem)
    assert json.loads(json.dumps(res)) == res
    for it in all_items(res) + res["unread"]:
        assert it["confidence"] in CONFIDENCE
        if it["confidence"] != "high":
            assert it["reason"]

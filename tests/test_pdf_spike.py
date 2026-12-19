"""Scoring core of the PDF spike (tools/pdf-spike/scoring.py): hand-built input only."""

import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPIKE = os.path.join(ROOT, "tools", "pdf-spike")
sys.path.insert(0, SPIKE)

import scoring  # noqa: E402


def lab(ref, part="Device:R", units=1, printed=None, value="10k"):
    return {"id": ref, "reference": ref, "printed_references": printed or [ref],
            "library_part": part, "value": value, "units_drawn": units}


def power(n, net="GND"):
    return {"id": "%s#%d" % (net, n), "reference": None, "printed_references": [],
            "library_part": "power:" + net, "value": net, "units_drawn": 1}


def sym(sid, texts, part="Device:R", **kw):
    return dict({"id": sid, "texts": texts, "library_part": part}, **kw)


LABELS = [lab("R1"), lab("R2"), lab("C1", "Device:C")]


def kinds(mismatches):
    return sorted((m["kind"], m["reference"]) for m in mismatches)


def test_perfect_symbols():
    found = [sym("a", ["R1"]), sym("b", ["R2"]), sym("c", ["C1"], "Device:C")]
    m, mm = scoring.score_symbols(found, LABELS)
    assert (m["tp"], m["precision"], m["recall"], m["library_matches"]) == (3, 1.0, 1.0, 3)
    assert mm == []


def test_partial_symbols_precision_recall():
    found = [sym("a", ["R1"]), sym("x", ["Q9"])]
    m, mm = scoring.score_symbols(found, LABELS)
    assert (m["tp"], m["found"], m["labelled"]) == (1, 2, 3)
    assert m["precision"] == 0.5 and m["recall"] == pytest.approx(1 / 3)
    assert kinds(mm) == [("extra", "Q9"), ("missed", "C1"), ("missed", "R2")]


def test_nothing_found():
    m, mm = scoring.score_symbols([], LABELS)
    assert (m["tp"], m["precision"], m["recall"]) == (0, 1.0, 0.0)
    assert kinds(mm) == [("missed", "C1"), ("missed", "R1"), ("missed", "R2")]
    t, _ = scoring.score_references([], LABELS)
    assert (t["precision"], t["recall"]) == (1.0, 0.0)


def test_nothing_labelled():
    m, mm = scoring.score_symbols([sym("a", ["R1"])], [])
    assert (m["tp"], m["precision"], m["recall"]) == (0, 0.0, 1.0)
    assert kinds(mm) == [("extra", "R1")]
    t, _ = scoring.score_references(["R1"], [])
    assert (t["precision"], t["recall"]) == (0.0, 1.0)


def test_nothing_found_nothing_labelled():
    for fn in (scoring.score_symbols, scoring.score_references):
        m, mm = fn([], [])
        assert (m["precision"], m["recall"], mm) == (1.0, 1.0, [])


def test_multi_unit_two_clusters_are_correct():
    u1 = lab("U1", "Amplifier_Operational:LM358", units=2, printed=["U1A", "U1B"])
    found = [sym("a", ["U1A"], u1["library_part"]), sym("b", ["U1B"], u1["library_part"])]
    m, mm = scoring.score_symbols(found, [u1])
    assert (m["tp"], m["found"], m["precision"], m["recall"], m["library_matches"]) == (1, 1, 1.0, 1.0, 1)
    assert mm == []
    t, tm = scoring.score_references(["U1A", "U1B"], [u1])
    assert (t["tp"], t["precision"], t["recall"]) == (2, 1.0, 1.0) and tm == []
    t, tm = scoring.score_references(["U1"], [u1])
    assert t["tp"] == 0 and kinds(tm) == [("extra", "U1"), ("missed", "U1A"), ("missed", "U1B")]


def test_power_symbols_matched_by_net_name():
    labels = [power(1, "+3V3"), power(1), power(2)]
    found = [sym("p", [], "power:GND", net="GND"), sym("q", [], "power:GND", net="GND"),
             sym("r", [], "power:GND", net="GND"), sym("s", [], "power:+3V3", net="+3V3")]
    m, mm = scoring.score_symbols(found, labels)
    assert (m["tp"], m["found"], m["labelled"]) == (3, 4, 3)
    assert kinds(mm) == [("extra", "GND")]


def test_text_metrics():
    t, mm = scoring.score_references(["R1", "R1", "R2", "10k"], LABELS)
    assert (t["tp"], t["found"], t["labelled"]) == (2, 4, 3)
    assert t["precision"] == 0.5 and t["recall"] == pytest.approx(2 / 3)
    assert kinds(mm) == [("extra", "10k"), ("extra", "R1"), ("missed", "C1")]
    assert all(m["scope"] == "text" for m in mm)


def test_split_cluster():
    m, mm = scoring.score_symbols([sym("a", ["R1"]), sym("b", ["R1"])], [lab("R1")])
    assert m["tp"] == 0 and kinds(mm) == [("split", "R1")]


def test_merged_cluster():
    m, mm = scoring.score_symbols([sym("a", ["R1", "R2"])], [lab("R1"), lab("R2")])
    assert (m["tp"], m["found"], m["precision"], m["recall"]) == (0, 1, 0.0, 0.0)
    assert kinds(mm) == [("merged", "R1"), ("merged", "R2")]


def test_wrong_reference_attachment():
    found = [sym("a", ["R1"], body="R2"), sym("b", ["R2"], body="R1")]
    m, mm = scoring.score_symbols(found, [lab("R1"), lab("R2")])
    assert m["tp"] == 0 and kinds(mm) == [("wrong_reference", "R1"), ("wrong_reference", "R2")]


def test_wrong_library_match():
    m, mm = scoring.score_symbols([sym("a", ["R1"], "Device:C")], [lab("R1")])
    assert (m["tp"], m["library_matches"]) == (1, 0)
    assert kinds(mm) == [("wrong_library", "R1")]


def test_every_kind_names_its_reference():
    found = [sym("a", ["R1"], "Device:C"), sym("b", ["R2", "R3"]), sym("c", ["R4"]),
             sym("d", ["R4"]), sym("e", ["R5"], body="R6"), sym("f", ["Z9"])]
    labels = [lab(r) for r in ("R1", "R2", "R3", "R4", "R5", "R6", "R7")]
    _, mm = scoring.score_symbols(found, labels)
    assert {m["kind"] for m in mm} == set(scoring.KINDS)
    assert all(m["reference"] for m in mm)
    assert ("missed", "R7") in kinds(mm) and ("extra", "Z9") in kinds(mm)


def test_module_is_pure():
    code = ("import sys; sys.path.insert(0, %r); import scoring; "
            "bad = [m for m in sys.modules if m.split('.')[0] in ('pdfplumber', 'netloomcore')]; "
            "sys.exit(1 if bad else 0)") % SPIKE
    assert subprocess.run([sys.executable, "-I", "-c", code]).returncode == 0


# ---- extractor pieces, library matching and the command ----------------------

import json  # noqa: E402

import cluster  # noqa: E402
import spike  # noqa: E402


@pytest.mark.parametrize("text", ["R1", "C3", "U2", "U1A", "J1", "SW12"])
def test_designator_accepted(text):
    assert cluster.is_designator(text)


@pytest.mark.parametrize("text", ["10k", "100nF", "GND", "+3V3", "4.7k", "LM358", "R", ""])
def test_designator_rejected(text):
    assert not cluster.is_designator(text)


def word(text, x0, top):
    return {"text": text, "x0": x0, "x1": x0 + 10, "top": top, "bottom": top + 8}


def box(x0, top, w=40, h=16):
    return {"x0": x0, "x1": x0 + w, "top": top, "bottom": top + h}


def seg(x1, y1, x2, y2):
    return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}


def test_cluster_attaches_texts_counts_wires_and_power():
    words = [word("R1", 100, 124), word("R2", 200, 124), word("10k", 100, 152),
             word("GND", 52, 223)]
    rects = [box(100, 134), box(200, 134)]
    lines = [seg(140, 142, 200, 142), seg(60, 210, 60, 220), seg(54, 220, 66, 220)]
    out = cluster.cluster(words, rects, lines)
    assert out["texts"] == ["R1", "R2"]
    assert out["wires"] == 1
    assert [s["texts"] for s in out["symbols"]] == [["R1"], ["R2"], []]
    assert out["symbols"][2]["net"] == "GND"
    assert out["symbols"][0]["pins"] == 1 and out["symbols"][0]["aspect"] == pytest.approx(0.4)


def test_cluster_merged_loose_and_bare_body():
    two = cluster.cluster([word("R1", 100, 124), word("R2", 110, 124)], [box(100, 134)], [])
    assert [s["texts"] for s in two["symbols"]] == [["R1", "R2"]]
    far = cluster.cluster([word("R9", 300, 20)], [box(100, 134)], [])
    assert sorted(s["texts"] for s in far["symbols"]) == [[], ["R9"]]


def test_match_library_by_shape_and_net():
    cands = {"Device:R": {"aspect": 0.4, "pins": 2}, "Device:C": {"aspect": 0.9, "pins": 2},
             "power:GND": {"aspect": None, "pins": 1}}
    body = {"net": None, "aspect": 0.4, "pins": 2}
    assert spike.match_library(body, cands) == "Device:R"
    assert spike.match_library(dict(body, aspect=0.9), cands) == "Device:C"
    assert spike.match_library(dict(body, aspect=0.1), cands) is None
    assert spike.match_library(dict(body, pins=5), cands) is None
    assert spike.match_library({"net": "GND", "aspect": None, "pins": None}, cands) == "power:GND"
    assert spike.match_library({"net": "VX", "aspect": None, "pins": None}, cands) is None


def run_main(capsys, *args):
    rc = spike.main(list(args))
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_refuses_without_pdfplumber(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "pdfplumber", None)  # import raises ImportError
    rc, out, err = run_main(capsys)
    assert rc != 0 and out == ""
    assert "pdfplumber" in err


def test_refuses_without_kicad_libraries(monkeypatch, capsys):
    sys.path.insert(0, ROOT)
    from netloomcore import library
    monkeypatch.setitem(sys.modules, "pdfplumber", type(sys)("pdfplumber"))
    monkeypatch.setattr(library, "system_dir", lambda: None)
    rc, out, err = run_main(capsys, "--json")
    assert rc != 0 and out == ""
    assert "KiCad" in err


def test_command_end_to_end_when_dependencies_exist(capsys):
    pytest.importorskip("pdfplumber")
    if spike.missing_dependencies():
        pytest.skip("KiCad symbol libraries not found")
    rc, out, _ = run_main(capsys, "--json")
    report = json.loads(out)
    assert rc == 0 and [r["pdf"] for r in report["results"]] == [s + ".pdf" for s in spike.CORPUS]
    for r in report["results"]:
        assert {"symbols_found", "texts_found", "wires_found", "wire_count", "symbols",
                "texts", "library_matches", "mismatches"} <= set(r)
    rc, out, _ = run_main(capsys, "--mismatches")
    assert rc == 0 and "divider-power.pdf" in out and "mismatches (" in out


def _pinned_pdfplumber():
    """the pdfplumber version tools/pdf-spike/requirements.txt pins"""
    with open(os.path.join(SPIKE, "requirements.txt"), encoding="utf-8") as fh:
        pins = [ln.split("==", 1)[1].strip() for ln in fh if ln.startswith("pdfplumber==")]
    assert len(pins) == 1, "requirements.txt must pin pdfplumber to one exact version"
    return pins[0]


def test_json_matches_committed_snapshot(capsys):
    pdfplumber = pytest.importorskip("pdfplumber")
    pinned = _pinned_pdfplumber()
    if pdfplumber.__version__ != pinned:
        # the extracted line count depends on the pdfplumber version
        pytest.skip("snapshot.json needs pdfplumber %s, installed is %s"
                    % (pinned, pdfplumber.__version__))
    if spike.missing_dependencies():
        pytest.skip("KiCad symbol libraries not found")
    rc, out, _ = run_main(capsys, "--json")
    assert rc == 0
    snapshot = os.path.join(ROOT, "tools", "pdf-spike", "snapshot.json")
    with open(snapshot, encoding="utf-8") as f:
        assert json.loads(out) == json.load(f), "extractor numbers changed; see README to regenerate"

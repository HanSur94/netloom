"""Sections: a named box (KiCad rectangle + marked title text) around parts.

Pinned against SchModel.add_section / SchModel.sections on a copy of
samples/rc_led. The marker is an href in the title's effects (kicad-cli
refuses a property on a text item).
"""
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import kicad_sexpr as ks  # noqa: E402
import sch_model  # noqa: E402
from netloomcore.schematic import load as sch_load  # noqa: E402
from netloomcore.schematic.resolve import resolve_symbol  # noqa: E402
from netloomcore import library  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "samples", "rc_led")
FIXTURES = ("rc_led.kicad_sch", "rc_led.kicad_pro", "fp-lib-table", "sym-lib-table")
HAVE_CLI = bool(shutil.which("kicad-cli") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli not installed")


@pytest.fixture
def proj():
    root = tempfile.mkdtemp(prefix="sch-sections-")
    for name in FIXTURES:
        shutil.copyfile(os.path.join(SAMPLE, name), os.path.join(root, name))
    yield root
    shutil.rmtree(root, ignore_errors=True)


def load(root):
    return sch_model.SchModel.load(os.path.join(root, "rc_led.kicad_sch"), session="s-sec")


def boxes(model):
    """ref -> bbox as the schematic reader computes it."""
    sch = sch_load.load_tree(model.tree)
    return {s.reference: resolve_symbol(s, sch.lib_symbols.get(s.cache_key))["bbox"]
            for s in sch.symbols}


def refs(model):
    return sorted(r for r in boxes(model) if not r.startswith("#"))


def raw(root):
    return open(os.path.join(root, "rc_led.kicad_sch"), encoding="utf-8").read()


def test_no_sections_in_a_plain_schematic_and_save_is_byte_identical(proj):
    before = raw(proj)
    m = load(proj)
    assert m.sections() == []
    assert m.save() is None
    assert raw(proj) == before


def test_create_writes_one_rectangle_and_one_marked_title(proj):
    m = load(proj)
    n_rect, n_text = len(ks.children(m.tree, "rectangle")), len(ks.children(m.tree, "text"))
    m.add_section("Power", refs(m)[:2])
    rects, texts = ks.children(m.tree, "rectangle"), ks.children(m.tree, "text")
    assert (len(rects) - n_rect, len(texts) - n_text) == (1, 1)
    title = texts[-1]
    assert title[1].text == "Power"
    assert ks.value(ks.child(title, "effects"), "href") == \
        sch_model.SECTION_MARKER + ks.value(rects[-1], "uuid")


def test_box_encloses_members_with_padding_and_title_is_above_them(proj):
    m = load(proj)
    chosen = refs(m)[:3]
    m.add_section("Power", chosen)
    sec, = m.sections()
    x0, y0, x1, y1 = sec["rect"]
    pad = sch_model.SECTION_PADDING
    for ref in chosen:
        bx0, by0, bx1, by1 = boxes(m)[ref]
        eps = 1e-6
        assert (x0 <= bx0 - pad + eps and y0 <= by0 - pad + eps
                and x1 >= bx1 + pad - eps and y1 >= by1 + pad - eps)
    title = ks.children(m.tree, "text")[-1]
    tx, ty = (float(v) for v in ks.values(title, "at")[:2])
    assert x0 < tx < x1 and y0 < ty < y1                 # top-left, inside the box
    assert tx - x0 < (x1 - x0) / 2 and ty - y0 < (y1 - y0) / 2
    assert ty + 1.27 * 1.5 <= min(boxes(m)[r][1] for r in chosen)   # clear of every member


def test_sections_read_back_with_name_rect_and_members_from_the_file(proj):
    m = load(proj)
    chosen = refs(m)[:2]
    m.add_section("Timer", chosen)
    sec, = load(proj).sections()
    assert sec["name"] == "Timer" and sorted(sec["members"]) == sorted(chosen)
    assert sec["id"] == ks.value(ks.children(m.tree, "rectangle")[-1], "uuid")


def test_membership_is_by_bbox_centre_and_not_stored(proj):
    m = load(proj)
    for ref in refs(m):                     # a part whose box holds no other centre
        m.add_section("One", [ref])
        sec, = m.sections()
        if sec["members"] == [ref]:
            break
        m.undo()
    chosen = [ref]
    other = next(r for r in refs(m) if r not in sec["members"])
    # move the other part into the box: it is a member now, nothing was stored
    x0, y0, x1, y1 = sec["rect"]
    ox0, oy0, ox1, oy1 = boxes(m)[other]
    node = next(n for n in ks.children(m.tree, "symbol")
                if m._prop(n, "Reference") == other)
    ax, ay = (float(v) for v in ks.values(node, "at")[:2])
    cx, cy = (ox0 + ox1) / 2, (oy0 + oy1) / 2
    m.move_symbol(ks.value(node, "uuid"), to=[ax + (x0 + x1) / 2 - cx, ay + (y0 + y1) / 2 - cy])
    assert other in m.sections()[0]["members"]


def test_unknown_refs_are_named_and_nothing_changes(proj):
    m = load(proj)
    before = raw(proj)
    ledger = os.path.join(proj, ".netloom", "workflow")
    snap = sorted(os.listdir(ledger)) if os.path.isdir(ledger) else None
    with pytest.raises(ValueError) as err:
        m.add_section("X", [refs(m)[0], "R99", "C77"])
    assert "R99" in str(err.value) and "C77" in str(err.value)
    assert raw(proj) == before and ks.dumps(m.tree) == ks.dumps(load(proj).tree)
    assert (sorted(os.listdir(ledger)) if os.path.isdir(ledger) else None) == snap
    assert not os.path.exists(os.path.join(ledger, "edit-undo.jsonl")) or \
        open(os.path.join(ledger, "edit-undo.jsonl")).read() == ""


def test_creation_is_one_undo_step_and_restores_the_file(proj):
    m = load(proj)
    before = raw(proj)
    m.add_section("Power", refs(m)[:2])
    assert raw(proj) != before
    assert m.undo() is not None
    assert raw(proj) == before
    assert load(proj).sections() == []


def test_a_plain_rectangle_with_a_plain_text_is_not_a_section(proj):
    m = load(proj)
    m.add_drawing("rectangle", {"start": [10, 10], "end": [50, 50]})
    m.add_drawing("text", {"text": "Notes", "at": [11, 12]})
    assert m.sections() == []


@needs_cli
def test_kicad_cli_loads_a_schematic_with_a_section(proj):
    m = load(proj)
    m.add_section("Power", refs(m)[:2])
    path = os.path.join(proj, "rc_led.kicad_sch")
    report = sch_model.validate_file(path)
    assert not (report["kicad_cli"] or "").startswith("rejected"), report
    assert not (report["summary"] or "").startswith("error"), report
    from netloomcore.schematic import document
    doc, _ = document.load_document(path)
    assert any(t["text"] == "Power" for t in doc["texts"])
    assert any(g["t"] == "rect" and g["uuid"] == m.sections()[0]["id"] for g in doc["graphics"])

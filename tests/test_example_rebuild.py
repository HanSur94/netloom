"""Staging a title block comment as a ghost (the example rebuild puts its source link there)."""
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402

SCH = "rc_led.kicad_sch"
TITLE = ('  (title_block (title "Demo") (date "2024-01-01") (rev "B")\n'
         '    (comment 1 "first") (comment 3 "third"))\n')


@pytest.fixture
def proj():
    folder = os.path.join(tempfile.mkdtemp(), "proj")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    path = os.path.join(folder, SCH)
    with open(path, encoding="utf-8") as fh:
        src = fh.read()
    at = src.index("(lib_symbols")
    at = src.rindex("\n", 0, at) + 1
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src[:at] + TITLE + src[at:])
    yield folder
    shutil.rmtree(os.path.dirname(folder))


def raw(proj):
    with open(os.path.join(proj, SCH), "rb") as fh:
        return fh.read()


def test_staging_creates_one_ghost_and_leaves_the_file_alone(proj):
    before = raw(proj)
    out = ac.stage_title_comment(proj, "https://example.com/lm317")
    assert out["applied"] is False and raw(proj) == before
    ghosts = ev.read_ghosts(proj)
    assert [g["id"] for g in ghosts] == [out["pending"]] and ghosts[0]["op"] == "set-page"


def test_apply_writes_first_free_comment_and_keeps_other_fields(proj):
    out = ac.stage_title_comment(proj, "https://example.com/lm317")
    rep, err = ev.ghost_resolve(proj, out["pending"], "apply")
    assert err is None and rep["status"] == "applied"
    text = raw(proj).decode()
    assert '(comment "2" "https://example.com/lm317")' in text or \
        '(comment 2 "https://example.com/lm317")' in text
    for kept in ('(title "Demo")', '(date "2024-01-01")', '(rev "B")', '"first"', '"third"'):
        assert kept in text
    assert ev.read_ghosts(proj) == []


def test_explicit_number_and_bad_input(proj):
    out = ac.stage_title_comment(proj, "x", number=3)
    assert out["ghost"]["changed"][0]["field"] == "comment3"
    for text, number in (("  ", None), ("x", 0), ("x", 10)):
        with pytest.raises(ValueError):
            ac.stage_title_comment(proj, text, number=number)
    assert len(ev.read_ghosts(proj)) == 1


def test_dismiss_leaves_the_file_byte_identical(proj):
    before = raw(proj)
    out = ac.stage_title_comment(proj, "link")
    rep, err = ev.ghost_resolve(proj, out["pending"], "dismiss")
    assert err is None and rep["status"] == "dismissed"
    assert raw(proj) == before and ev.read_ghosts(proj) == []


def test_apply_after_the_schematic_changed_is_refused(proj):
    out = ac.stage_title_comment(proj, "link")
    with open(os.path.join(proj, SCH), "ab") as fh:
        fh.write(b"\n")
    changed = raw(proj)
    rep, err = ev.ghost_resolve(proj, out["pending"], "apply")
    assert rep["status"] == "stale" and raw(proj) == changed
    assert b"link" not in changed


def test_comment_is_written_when_there_is_no_title_block(tmp_path):
    folder = str(tmp_path / "p")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    out = ac.stage_title_comment(folder, "src")
    rep, _ = ev.ghost_resolve(folder, out["pending"], "apply")
    assert rep["status"] == "applied"
    with open(os.path.join(folder, SCH), encoding="utf-8") as fh:
        assert "title_block" in fh.read()


# ---- plan card + staged rebuild of an example design (#313) ---------------------------- #

import hashlib  # noqa: E402
import json  # noqa: E402

from netloomcore import library  # noqa: E402

HAVE_LIBS = bool(library.find_symbol("power:PWR_FLAG"))
HAVE_CLI = bool(shutil.which("kicad-cli") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_libs = pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
needs_cli = pytest.mark.skipif(not (HAVE_LIBS and HAVE_CLI), reason="kicad-cli not installed")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "example_rebuild", "lm317.json")
LINK = "https://example.com/lm317-adjustable-regulator.pdf"


def example():
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


@pytest.fixture
def empty(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = tmp_path / "work" / "blink"
    path.mkdir(parents=True)
    assert ac.execute_tool(str(path), "design.new-files", {}, apply_mode="all")["ok"]
    return str(path)


def call(proj, tool, **args):
    return ac.execute_tool(proj, tool, args)


def sch_bytes(proj):
    with open(os.path.join(proj, "blink.kicad_sch"), "rb") as fh:
        return fh.read()


def tree(root):
    out = {}
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            with open(full, "rb") as fh:
                out[full] = hashlib.sha256(fh.read()).hexdigest()
    return out


def plan_it(proj, description=None):
    out = call(proj, "design.rebuild-plan", description=description or example())
    assert out["ok"], out
    return out


def ghost_list(proj):
    listed = call(proj, "agent.ghosts", action="list")["pending"]
    full = ev.read_ghosts(proj)
    assert [g["id"] for g in listed] == [g["id"] for g in full]    # the tool shows all of them
    return full


def apply_all(proj):
    out = call(proj, "agent.ghosts", action="apply", id="*")
    assert out["ok"] and not out.get("stale"), out
    assert all(r["result"]["status"] == "applied" for r in out["results"] if len(out["results"]) < 10)
    return out


@needs_libs
def test_plan_card_lists_blocks_parts_sources_nets_and_link(empty):
    before = sch_bytes(empty)
    plan_it(empty, example())
    stored = call(empty, "plan.read")["plan"]
    refs = {p["reference"]: p for p in stored["parts"]}
    assert set(refs) == {"U1", "R1", "R2", "C1", "C2"}
    assert all(p["source"] in ("library", "LCSC", "to be generated", "unknown")
               for p in refs.values())
    assert refs["U1"]["source"] == "library" and refs["U1"]["nets"] == ["+12V", "VOUT", "ADJ"]
    assert stored["blocks"] and stored["blocks"][0]["references"] == list(refs)
    assert stored["example"]["source"] == LINK and all(p["example"] == LINK for p in refs.values())
    assert ghost_list(empty) == [] and sch_bytes(empty) == before


@needs_libs
def test_unmatched_parts_are_marked_for_generation_or_unknown(empty):
    ex = example()
    ex["data"]["parts"] += [
        {"reference": "U2", "value": "XYZ9000", "library_part": "Nope:XYZ", "pin_count": 5},
        {"reference": "U3", "value": "mystery", "library_part": "", "pin_count": None},
        {"reference": "U4", "value": "TL431", "library_part": "Nope:TL", "pin_count": 3,
         "lcsc": "c2040"}]
    plan_it(empty, ex)
    refs = {p["reference"]: p for p in call(empty, "plan.read")["plan"]["parts"]}
    assert (refs["U2"]["source"], refs["U3"]["source"], refs["U4"]["source"]) == (
        "to be generated", "unknown", "LCSC") and refs["U4"]["lcsc"] == "C2040"


@needs_libs
def test_plan_keeps_other_plan_entries_and_replans_without_duplicates(empty):
    call(empty, "plan.update", patch={"parts": [{"role": "mcu"}], "decisions": ["a"]})
    plan_it(empty)
    plan_it(empty)
    stored = call(empty, "plan.read")["plan"]
    assert [p["role"] for p in stored["parts"]].count("mcu") == 1 and len(stored["parts"]) == 6
    assert stored["decisions"] == ["a"]


def test_rebuild_refuses_without_a_plan_card(empty):
    before = sch_bytes(empty)
    out = call(empty, "design.rebuild-example")
    assert not out["ok"] and "plan card" in out["error"]
    call(empty, "plan.update", patch={"parts": [{"role": "other"}]})   # a plan without an example
    out = call(empty, "design.rebuild-example")
    assert not out["ok"] and "plan card" in out["error"]
    assert ghost_list(empty) == [] and sch_bytes(empty) == before


@needs_libs
def test_rebuild_stages_every_item_and_leaves_the_file_alone(empty):
    plan_it(empty)
    before = sch_bytes(empty)
    out = call(empty, "design.rebuild-example")
    assert out["ok"] and out["applied"] is False and sch_bytes(empty) == before
    ghosts = ghost_list(empty)
    assert [g["id"] for g in ghosts] == out["ghosts"]
    assert all(g["status"] == "pending" for g in ghosts)
    ops = [g["op"] for g in ghosts]
    assert ops.count("place-symbol") == 5
    assert ops.count("add-wire") == 11            # one stub per connected pin
    assert ops.count("add-label") == 6            # VOUT and ADJ pins
    assert ops.count("add-power") == 7            # GND x3, +12V x2, a PWR_FLAG on each of the two rails
    assert ops[-1] == "set-page"


@needs_libs
def test_dismissing_every_rebuild_ghost_leaves_the_file_byte_identical(empty):
    before = sch_bytes(empty)
    plan_it(empty)
    call(empty, "design.rebuild-example")
    out = call(empty, "agent.ghosts", action="dismiss", id="*")
    assert out["ok"] and ghost_list(empty) == []
    assert sch_bytes(empty) == before


@needs_libs
def test_an_edited_value_is_staged_and_a_removed_part_is_not(empty):
    plan_it(empty)
    stored = call(empty, "plan.read")["plan"]
    parts = [dict(p, value="270") if p["reference"] == "R1" else p
             for p in stored["parts"] if p["reference"] != "C2"]
    call(empty, "plan.update", patch={"parts": parts})
    call(empty, "design.rebuild-example")
    ghosts = ghost_list(empty)
    placed = {g["args"]["reference"]: g["args"] for g in ghosts if g["op"] == "place-symbol"}
    assert set(placed) == {"U1", "R1", "R2", "C1"} and placed["R1"]["value"] == "270"
    assert sum(g["op"] == "add-wire" for g in ghosts) == 9     # C2's two pins are not wired
    apply_all(empty)
    refs = {s["reference"] for s in ac._sch_symbols(os.path.join(empty, "blink.kicad_sch"))[0]}
    assert "C2" not in refs and {"U1", "R1", "R2", "C1"} <= refs


@needs_libs
def test_title_block_comment_carries_the_source_link(empty):
    plan_it(empty)
    out = call(empty, "design.rebuild-example")
    assert any(g["op"] == "set-page" and LINK in g["args"]["title"]["comment1"]
               for g in ghost_list(empty)) and out["ok"]
    apply_all(empty)
    assert LINK in sch_bytes(empty).decode()


def placeholder_example(pins=5):
    ex = example()
    ex["data"]["parts"].append({"reference": "U2", "value": "XYZ9000", "library_part": "Nope:XYZ",
                                "pin_count": pins})
    ex["data"]["nets"].append({"name": "SIG", "connections": [
        {"reference": "U2", "pin": "1"}, {"reference": "R2", "pin": "2"}]})
    return ex


@needs_libs
def test_unmatched_part_becomes_a_placeholder_with_the_pin_count(empty):
    plan_it(empty, placeholder_example(5))
    before = sch_bytes(empty)
    out = call(empty, "design.rebuild-example")
    assert out["ok"] and out["placeholders"] == ["U2"]
    assert sch_bytes(empty) == before
    assert not os.path.exists(os.path.join(empty, "local-parts", "placeholders.kicad_sym"))
    apply_all(empty)
    with open(os.path.join(empty, "local-parts", "placeholders.kicad_sym"), encoding="utf-8") as fh:
        lib = fh.read()
    assert lib.count("(pin passive") == 5 and '(text "placeholder"' in lib
    sym = [s for s in ac._sch_symbols(os.path.join(empty, "blink.kicad_sch"))[0]
           if s["reference"] == "U2"][0]
    assert sorted(p["number"] for p in sym["pins"]) == ["1", "2", "3", "4", "5"]
    assert "placeholders:PLACEHOLDER_5P" in sch_bytes(empty).decode()


@needs_libs
def test_parts_generate_is_called_only_when_the_tool_exists(empty, monkeypatch):
    seen = []
    real = ac._dispatch

    def fake(project_dir, name, arguments, *rest, **kw):
        if name == "parts.generate":
            seen.append(arguments)
            return {"ok": True, "lib_id": "Device:R", "footprint": ""}
        return real(project_dir, name, arguments, *rest, **kw)

    monkeypatch.setattr(ac, "_dispatch", fake)
    with_tool = ac.EXTRA_TOOLS
    monkeypatch.setattr(ac, "EXTRA_TOOLS", tuple(t for t in with_tool if t != "parts.generate"))
    real_schemas = ac.tool_schemas
    monkeypatch.setattr(ac, "tool_schemas", lambda *a, **k: [
        t for t in real_schemas(*a, **k) if t.get("function", {}).get("name") != "parts.generate"])
    plan_it(empty, placeholder_example(2))
    out = call(empty, "design.rebuild-example")
    assert out["ok"] and seen == [] and out["placeholders"] == ["U2"]   # no such tool: not called
    call(empty, "agent.ghosts", action="dismiss", id="*")
    monkeypatch.setattr(ac, "EXTRA_TOOLS", with_tool)
    monkeypatch.setattr(ac, "tool_schemas", real_schemas)
    out = call(empty, "design.rebuild-example")
    assert out["ok"] and len(seen) == 1 and seen[0]["reference"] == "U2"
    assert out["placeholders"] == []
    placed = {g["args"]["reference"]: g["args"] for g in ghost_list(empty)
              if g["op"] in ("place-symbol", "place-placeholder")}
    assert placed["U2"]["lib_id"] == "Device:R"


@needs_libs
def test_part_without_pin_count_or_match_refuses_the_whole_rebuild(empty):
    ex = example()
    ex["data"]["parts"].append({"reference": "U2", "value": "?", "library_part": ""})
    plan_it(empty, ex)
    out = call(empty, "design.rebuild-example")
    assert not out["ok"] and "U2" in out["error"] and ghost_list(empty) == []


@needs_libs
def test_plan_rebuild_and_apply_only_touch_the_project(empty, tmp_path_factory, monkeypatch):
    root = os.path.dirname(os.path.dirname(empty))      # holds nothing but the project
    outside_probe = os.path.join(root, "neighbour.txt")
    with open(outside_probe, "w", encoding="utf-8") as fh:
        fh.write("untouched")
    # a temp folder of this test's own: the shared one changes under parallel test runs
    temp = str(tmp_path_factory.mktemp("own-temp"))
    monkeypatch.setenv("TMPDIR", temp)
    monkeypatch.setattr(tempfile, "tempdir", temp)
    assert tempfile.gettempdir() == temp
    before_all = tree(root)
    temp_before = set(os.listdir(temp))
    plan_it(empty, placeholder_example(4))
    call(empty, "design.rebuild-example")
    apply_all(empty)
    after_all = tree(root)
    changed = {k for k in set(before_all) | set(after_all) if before_all.get(k) != after_all.get(k)}
    assert changed and all(k.startswith(empty + os.sep) for k in changed)
    assert after_all[outside_probe] == before_all[outside_probe]
    assert set(os.listdir(temp)) == temp_before         # the rebuild cleaned up after itself


@needs_cli
def test_applying_the_lm317_rebuild_passes_erc(empty):
    plan_it(empty)
    call(empty, "design.rebuild-example")
    apply_all(empty)
    assert ghost_list(empty) == []
    report = call(empty, "run.kicad_erc")["report"]
    assert report["counts"]["error"] == 0, report["violations"]

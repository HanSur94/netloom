"""model.sch.add-section through the agent tools: schema, ghost policy, errors,
list-items, moving a section by its id, the prompt rule and a blinker555 build."""
import os
import shutil
import sys

import pytest

sys.path.insert(0, os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom")))
import agent_core as ac  # noqa: E402
import netloom as ev  # noqa: E402
import sch_model  # noqa: E402
from netloomcore import library  # noqa: E402

HAVE_LIBS = bool(library.find_symbol("power:PWR_FLAG"))
HAVE_CLI = bool(shutil.which("kicad-cli") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_libs = pytest.mark.skipif(not HAVE_LIBS, reason="KiCad symbol libraries not installed")
needs_cli = pytest.mark.skipif(not (HAVE_LIBS and HAVE_CLI), reason="kicad-cli not installed")


@pytest.fixture
def proj(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_NO_DISPATCH", "1")
    path = tmp_path / "blink"
    path.mkdir()
    return str(path)


def call(path, tool, auto=True, **args):
    return ac.execute_tool(path, tool, args, auto_apply_small=auto)


def sch_file(path):
    return os.path.join(path, "blink.kicad_sch")


def raw(path):
    with open(sch_file(path), encoding="utf-8") as fh:
        return fh.read()


def two_parts(path):
    assert call(path, "design.new-files")["ok"]
    call(path, "design.place-symbol", lib_id="Device:R", at=[100, 50], reference="R1")
    call(path, "design.place-symbol", lib_id="Device:C", at=[200, 50], reference="C1")


def sections(path):
    return call(path, "model.list-items", kind="sch")["sections"]


def test_tool_schema_requires_name_and_refs():
    tool = next(t["function"] for t in ac.tool_schemas()
                if t.get("function", {}).get("name") == "model.sch.add-section")
    schema = tool["parameters"]
    assert {"name", "refs"} <= set(schema["required"])
    assert schema["properties"]["name"]["type"] == "string"
    assert schema["properties"]["refs"]["type"] == "array"
    assert schema["properties"]["refs"]["items"] == {"type": "string"}
    assert tool["description"]


def test_system_prompt_asks_for_sections(proj):
    os.makedirs(proj, exist_ok=True)
    text = ac.system_prompt(proj)
    assert "model.sch.add-section" in text and "function" in text


@needs_libs
def test_auto_apply_writes_the_section(proj):
    two_parts(proj)
    out = call(proj, "model.sch.add-section", name="Timer", refs=["R1"])
    assert out["ok"] and out["applied"] and out["class"] == "small"
    (sec,) = sections(proj)
    assert sec["name"] == "Timer" and sec["members"] == ["R1"] and sec["id"]
    assert len(sec["rect"]) == 4


@needs_libs
def test_without_auto_apply_it_is_a_ghost_until_applied(proj):
    two_parts(proj)
    before = raw(proj)
    out = call(proj, "model.sch.add-section", auto=False, name="Timer", refs=["R1"])
    assert out["ok"] and not out["applied"] and out["pending"]
    assert raw(proj) == before
    rep, err = ev.ghost_resolve(proj, out["pending"], "apply")
    assert not err
    assert [s["name"] for s in sections(proj)] == ["Timer"]


@needs_libs
@pytest.mark.parametrize("auto", [True, False])
def test_an_unknown_ref_is_named_and_nothing_changes(proj, auto):
    two_parts(proj)
    before = raw(proj)
    out = call(proj, "model.sch.add-section", auto=auto, name="X", refs=["R1", "Q9"])
    assert out["ok"] is False and "Q9" in out["error"]
    assert raw(proj) == before
    assert ev.read_ghosts(proj) == []


@needs_libs
def test_a_power_ref_with_hash_reaches_the_model(proj):
    two_parts(proj)
    call(proj, "model.sch.add-power", name="GND", at=[100, 70])
    ref = next(s["reference"] for s in call(proj, "model.list-items", kind="sch")["items"]["symbols"]
               if s["reference"].startswith("#"))
    assert call(proj, "model.sch.add-section", name="Power", refs=[ref])["ok"]
    assert sections(proj)[0]["members"] == [ref]


@needs_libs
def test_list_items_without_sections_has_an_empty_list(proj):
    two_parts(proj)
    assert sections(proj) == []


@needs_libs
def test_moving_a_section_id_moves_box_title_and_members_in_one_undo(proj):
    two_parts(proj)
    call(proj, "model.sch.add-section", name="Timer", refs=["R1"])
    (sec,) = sections(proj)
    symbols = {s["reference"]: s for s in
               call(proj, "model.list-items", kind="sch")["items"]["symbols"]}
    before = raw(proj)
    out = call(proj, "model.sch.move-items", ids=[sec["id"]], dx=10.16, dy=5.08)
    assert out["ok"], out
    (moved,) = sections(proj)
    assert moved["rect"] == pytest.approx([sec["rect"][0] + 10.16, sec["rect"][1] + 5.08,
                                           sec["rect"][2] + 10.16, sec["rect"][3] + 5.08])
    assert moved["members"] == ["R1"] and moved["id"] == sec["id"]
    now = {s["reference"]: s for s in
           call(proj, "model.list-items", kind="sch")["items"]["symbols"]}
    assert now["R1"]["at"] == pytest.approx([symbols["R1"]["at"][0] + 10.16,
                                             symbols["R1"]["at"][1] + 5.08])
    assert now["C1"]["at"] == symbols["C1"]["at"]          # outside the box stays
    ev.model_edit_apply(proj, {"kind": "sch", "file": "blink.kicad_sch", "op": "undo", "args": {}})
    assert raw(proj) == before                             # one step back


@needs_libs
def test_moving_a_plain_symbol_id_behaves_as_before(proj):
    two_parts(proj)
    uid = next(s["uuid"] for s in call(proj, "model.list-items", kind="sch")["items"]["symbols"]
               if s["reference"] == "C1")
    assert call(proj, "model.sch.move-items", ids=[uid], dx=2.54, dy=0)["ok"]


# ---- blinker555 --------------------------------------------------------------- #

def ne555_id():
    for name in ("Timer:NE555P", "Timer:NE555D", "Timer:NE555"):
        if library.find_symbol(name):
            return name
    return None


@needs_cli
def test_blinker555_gets_power_timer_and_output_sections(proj):
    lib = ne555_id()
    if lib is None:
        pytest.skip("no NE555 symbol in the installed library")
    assert call(proj, "design.new-files")["ok"]
    parts = [(lib, [150, 80], "U1"), ("Device:R", [100, 60], "R1"),
             ("Device:R", [100, 100], "R2"), ("Device:C", [120, 100], "C1"),
             ("Device:R", [220, 80], "R3"), ("Device:LED", [240, 80], "D1")]
    for lib_id, at, ref in parts:
        assert call(proj, "design.place-symbol", lib_id=lib_id, at=at, reference=ref)["ok"]
    for name, at in (("+5V", [100, 40]), ("GND", [100, 120])):
        assert call(proj, "model.sch.add-power", name=name, at=at)["ok"]
    power = sorted(s["reference"] for s in
                   call(proj, "model.list-items", kind="sch")["items"]["symbols"]
                   if s["reference"].startswith("#"))
    for name, refs in (("Power", power), ("Timer", ["U1", "R1", "R2", "C1"]),
                       ("Output", ["R3", "D1"])):
        out = call(proj, "model.sch.add-section", name=name, refs=refs)
        assert out["ok"], out
    got = {s["name"]: s["members"] for s in sections(proj)}
    assert set(got) == {"Power", "Timer", "Output"}
    assert {"R3", "D1"} <= set(got["Output"])
    assert {"U1", "R1", "R2", "C1"} <= set(got["Timer"])
    assert set(power) <= set(got["Power"])
    assert call(proj, "run.netlist", format="kicadsexpr")["ok"]     # kicad-cli loads it

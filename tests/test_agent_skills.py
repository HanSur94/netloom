"""Agent skills (skills.py): parsing, layouts, sources, availability per mode
and harness, malformed files, the extra_skill_folders setting and
GET /api/v1/chat/skills."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import settings_store  # noqa: E402
import skills  # noqa: E402
import view_chat  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(tmp_path / "settings" / "settings.json"))
    settings_store.write({"web": {"enabled": True, "search_provider": "brave",
                                  "search_key": "k"}})
    builtin = tmp_path / "builtin"
    builtin.mkdir()
    monkeypatch.setattr(skills, "BUILTIN_DIR", str(builtin))
    return builtin


def put(folder, name, description="does a thing", tools="", layout="flat", extra=""):
    text = "---\nname: %s\ndescription: %s\n" % (name, description)
    if tools:
        text += "tools: %s\n" % tools
    text += extra + "---\nBody of %s\n" % name
    folder.mkdir(parents=True, exist_ok=True)
    if layout == "flat":
        (folder / (name + ".md")).write_text(text)
    else:
        (folder / name).mkdir()
        (folder / name / "SKILL.md").write_text(text)


def by_name(rows):
    return {r["name"]: r for r in rows}


def test_frontmatter_is_parsed_without_yaml():
    meta, body = skills.parse("---\nname: erc\ndescription: Run: the ERC\n"
                              "arguments: sheet, strict\ntools: run.kicad_erc, design.comments\n"
                              "---\n# Steps\n1. go\n")
    assert meta["name"] == "erc"
    assert meta["description"] == "Run: the ERC"
    assert meta["arguments"] == ["sheet", "strict"]
    assert meta["tools"] == ["run.kicad_erc", "design.comments"]
    assert body.startswith("# Steps")


def test_both_layouts_are_found(isolated):
    put(isolated, "alpha")
    put(isolated, "beta", layout="folder")
    rows = by_name(skills.list_skills(None))
    assert set(rows) == {"alpha", "beta"}
    assert rows["beta"]["source"] == "builtin" and rows["beta"]["available"] is True


def test_missing_folders_are_ignored(tmp_path):
    settings_store.write({"extra_skill_folders": [str(tmp_path / "nope")]})
    assert skills.list_skills(str(tmp_path / "also-nope")) == []


def test_sources_and_override_order(tmp_path, isolated):
    proj = tmp_path / "proj"
    extra = tmp_path / "extra"
    put(isolated, "review", "builtin one")
    put(isolated, "solo-builtin")
    put(extra, "review", "extra one")
    put(extra, "from-extra")
    put(proj / ".netloom" / "skills", "review", "project one")
    settings_store.write({"extra_skill_folders": [str(extra)]})
    rows = skills.list_skills(str(proj))
    assert [r["name"] for r in rows].count("review") == 1
    got = by_name(rows)
    assert got["review"]["source"] == "project" and got["review"]["description"] == "project one"
    assert got["solo-builtin"]["source"] == "builtin"
    assert got["from-extra"]["source"] == "extra"


def test_no_project_lists_builtin_and_extra_only(tmp_path, isolated):
    put(isolated, "b1")
    put(tmp_path / "extra", "e1")
    settings_store.write({"extra_skill_folders": [str(tmp_path / "extra")]})
    assert {r["source"] for r in skills.list_skills(None)} == {"builtin", "extra"}


def test_extra_skill_folders_setting():
    assert settings_store.public()["extra_skill_folders"] == []
    out = settings_store.write({"extra_skill_folders": ["/a", "/b"]})
    assert out["extra_skill_folders"] == ["/a", "/b"]
    assert settings_store.public()["extra_skill_folders"] == ["/a", "/b"]
    settings_store.write({"model": "x"})                     # other writes keep it
    assert settings_store.public()["extra_skill_folders"] == ["/a", "/b"]


@pytest.mark.parametrize("bad", ["/a", None, [1], [["x"]], {"a": 1}])
def test_extra_skill_folders_rejects_bad_values(bad):
    with pytest.raises(ValueError):
        settings_store.write({"extra_skill_folders": bad})


def test_availability_per_mode(isolated):
    put(isolated, "reader", tools="run.kicad_drc")
    put(isolated, "router", tools="design.autoroute")
    put(isolated, "plain")
    put(isolated, "ghost", tools="no.such-tool")
    ask = by_name(skills.list_skills(None, mode="ask"))
    assert ask["reader"]["available"] is True
    assert ask["plain"]["available"] is True
    assert ask["router"]["available"] is False and "design.autoroute" in ask["router"]["reason"]
    assert "no.such-tool" in ask["ghost"]["reason"]
    agent = by_name(skills.list_skills(None, mode="agent"))
    assert agent["router"]["available"] is True and agent["ghost"]["available"] is False
    hermes = by_name(skills.list_skills(None, mode="hermes"))
    assert hermes["plain"]["available"] is True
    assert hermes["reader"]["available"] is False and hermes["reader"]["reason"]


def test_availability_per_harness_and_default(isolated):
    put(isolated, "router", tools="design.autoroute")
    put(isolated, "ghost", tools="no.such-tool")
    for harness in ("claude", "codex"):
        rows = by_name(skills.list_skills(None, harness=harness))
        assert rows["router"]["available"] is True
        assert rows["ghost"]["available"] is False
    rows = by_name(skills.list_skills(None, harness="bogus"))
    assert rows["router"]["available"] is False and rows["router"]["reason"]
    rows = by_name(skills.list_skills(None, mode="ask", harness="claude"))
    assert rows["router"]["available"] is False
    rows = by_name(skills.list_skills(None))
    assert rows["router"]["available"] is True and rows["ghost"]["available"] is False


def test_offered_tools_derive_from_agent_core():
    import agent_core
    assert skills.offered_tools("ask") == set(agent_core.ASK_TOOLS)
    assert skills.offered_tools("agent") == {
        t["function"]["name"] for t in agent_core.tool_schemas()}


def test_malformed_files_do_not_break_the_list(isolated):
    put(isolated, "good")
    (isolated / "nofront.md").write_text("just text, no frontmatter\n")
    (isolated / "noname.md").write_text("---\ndescription: x\n---\nbody\n")
    (isolated / "nodesc.md").write_text("---\nname: nodesc\n---\nbody\n")
    (isolated / "binary.md").write_bytes(b"\xff\xfe\x00bad")
    (isolated / "emptydir").mkdir()
    (isolated / "Bad Name!.md").write_text("garbage")
    rows = by_name(skills.list_skills(None))
    assert rows["good"]["available"] is True
    for name in ("nofront", "noname", "nodesc", "binary"):
        assert rows[name]["available"] is False and rows[name]["reason"]
        assert rows[name]["source"] == "builtin"
    assert "emptydir" not in rows and "Bad Name!" not in rows


def test_every_entry_has_the_documented_shape(isolated):
    put(isolated, "a", tools="design.autoroute", extra="arguments: x\n")
    row = skills.list_skills(None, mode="ask")[0]
    assert set(row) >= {"name", "description", "source", "available", "reason",
                        "arguments", "tools"}


def test_endpoint(tmp_path, isolated):
    put(isolated, "router", tools="design.autoroute")
    rows = view_chat.get("/api/v1/chat/skills", {"mode": ["ask"]}, str(tmp_path))
    assert rows[0]["name"] == "router" and rows[0]["available"] is False
    rows = view_chat.get("/api/v1/chat/skills", {"mode": ["agent"], "harness": ["codex"]}, None)
    assert rows[0]["available"] is True
    with pytest.raises(view_chat.ChatError) as err:
        view_chat.get("/api/v1/chat/skills", {"mode": ["bogus"]}, str(tmp_path))
    assert err.value.code == 400


# ---- the built-in skills (the real folder, not the isolated one) ------- #

BUILTIN_NAMES = {"review", "erc", "drc", "route", "simulate", "bom", "fab",
                 "find-part", "pcb-design-workflow", "pcb-routing", "rebuild-pdf"}
READ_ONLY = ("review", "erc", "drc", "bom", "find-part")
REAL_DIR = os.path.join(ROOT, "scripts", "netloom", "skills")
SAMPLE = os.path.join(ROOT, "samples", "rc_led_zone")


@pytest.fixture
def real_builtin(monkeypatch):
    monkeypatch.setattr(skills, "BUILTIN_DIR", REAL_DIR)


def test_builtin_folder_holds_exactly_the_builtin_skills():
    found = {name for name, _path in skills._candidates(REAL_DIR)}
    assert found == BUILTIN_NAMES


def test_builtin_skills_list_for_the_sample_project(real_builtin):
    rows = skills.list_skills(SAMPLE)
    assert {r["name"] for r in rows} == BUILTIN_NAMES
    for r in rows:
        assert r["source"] == "builtin"
        assert r["description"].strip()
        assert r["available"] is True, r


def test_builtin_tools_are_offered_by_agent_core():
    import agent_core
    known = {t["function"]["name"] for t in agent_core.tool_schemas()}
    for name, path in skills._candidates(REAL_DIR):
        row = skills._load(name, path, "builtin")
        assert not row["problem"], (name, row["problem"])
        assert set(row["tools"]) <= known, (name, set(row["tools"]) - known)


def test_read_only_builtin_skills_are_available_in_ask_mode(real_builtin):
    import agent_core
    rows = by_name(skills.list_skills(None, mode="ask"))
    for name in READ_ONLY:
        assert rows[name]["available"] is True, rows[name]
        assert set(rows[name]["tools"]) <= set(agent_core.ASK_TOOLS), name


def _body(name):
    with open(os.path.join(REAL_DIR, name + ".md"), encoding="utf-8") as fh:
        return skills.parse(fh.read())[1]


def test_pcb_routing_ends_with_drc_then_a_report():
    body = _body("pcb-routing")
    steps = [ln for ln in body.splitlines() if ln[:2].rstrip(". ").isdigit()]
    assert "run.kicad_drc" in steps[-2]
    assert "report" in steps[-1].lower()


REBUILD_TOOLS = ["design.read-example", "design.rebuild-plan", "plan.read",
                 "plan.update", "design.rebuild-example", "run.kicad_erc"]


def test_rebuild_pdf_skill_lists_its_six_tools(real_builtin):
    row = by_name(skills.list_skills(SAMPLE))["rebuild-pdf"]
    assert row["tools"] == REBUILD_TOOLS
    assert row["arguments"] == []
    assert row["available"] is True, row


def test_rebuild_pdf_body_follows_the_rebuild_order():
    body = _body("rebuild-pdf")
    order = ["design.read-example", "design.rebuild-plan", "design.rebuild-example",
             "run.kicad_erc"]
    pos = [body.index(t) for t in order]
    assert pos == sorted(pos)
    assert "page" in body and "guess" in body.lower()
    assert "word for word" in body and "missing_dependency" in body
    assert "requirements-pdf.txt" in body
    assert "low confidence" in body and "text layer" in body


def test_rebuild_pdf_body_ends_with_the_report_headings():
    lines = [ln for ln in _body("rebuild-pdf").splitlines() if ln.startswith("#")]
    assert [ln.lstrip("# ") for ln in lines[-4:]] == [
        "Placeholders", "Guessed values", "Unread nets", "ERC result"]

"""MCP server: every agent tool on a standard tools/list + tools/call surface."""

import asyncio
import json
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

pytest.importorskip("fastmcp")

import agent_core  # noqa: E402
import mcp_server  # noqa: E402
from fastmcp import Client  # noqa: E402

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")

HAVE_CLI = bool(shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI") or os.path.isfile(
    "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
needs_cli = pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli missing")


def call(srv, name, args):
    async def run():
        async with Client(srv) as client:
            out = await client.call_tool(name, args)
            return json.loads(out.content[0].text)
    return asyncio.run(run())


def test_every_agent_tool_is_exposed_with_a_schema():
    async def run():
        async with Client(mcp_server.build(os.path.join(ROOT, "samples", "rc_led"))) as client:
            return await client.list_tools()
    tools = asyncio.run(run())
    names = {t.name for t in tools}
    assert names == {t["function"]["name"] for t in agent_core.tool_schemas()} | {
        agent_core.FINAL_TOOL}
    assert len(names) == len(agent_core.tool_schemas()) + 1
    final = next(t for t in tools if t.name == agent_core.FINAL_TOOL)
    assert "last step" in final.description and "board edit" in final.description
    track = next(t for t in tools if t.name == "model.pcb.add-track")
    assert "points" in (track.inputSchema or {}).get("properties", {})


def test_a_real_read_returns_the_board_counts():
    out = call(mcp_server.build(os.path.join(ROOT, "samples", "rc_led")),
               "model.list-items", {"kind": "pcb"})
    assert out["ok"] is True and out["counts"]["nets"] == 4
    assert out["counts"]["segments"] == 8


def test_bad_arguments_become_json_errors_not_crashes():
    srv = mcp_server.build(os.path.join(ROOT, "samples", "rc_led"))
    assert call(srv, "model.pcb.add-track", {"points": [[0, 0]]})["ok"] is False
    assert call(srv, "model.pcb.add-via", {})["ok"] is False
    assert call(srv, "design.search-parts", {"query": "", })["ok"] is False


def test_oversized_results_are_refused_with_instructions_not_truncated():
    srv = mcp_server.build(os.path.join(ROOT, "samples", "rc_led"))
    original = mcp_server.RESULT_CAP
    mcp_server.RESULT_CAP = 100                       # force the branch
    try:
        out = call(srv, "model.list-items", {"kind": "pcb"})
    finally:
        mcp_server.RESULT_CAP = original
    assert out["ok"] is False and "narrow the request" in out["error"]
    assert out["bytes"] > 100


def test_headless_ghost_cycle_stages_then_applies(tmp_path):
    """The blocker: a headless client stages an edit nobody can apply."""
    import shutil
    sample = os.path.join(ROOT, "samples", "rc_led")
    for name in os.listdir(sample):
        src = os.path.join(sample, name)
        if os.path.isfile(src):
            shutil.copy(src, tmp_path)
    board = tmp_path / "rc_led.kicad_pcb"
    before = board.read_text()

    staged = agent_core.execute_tool(str(tmp_path), "model.pcb.add-track",
                                    {"points": [[10.0, 10.0], [20.0, 10.0]]})
    assert staged["ok"] is True
    assert board.read_text() == before          # nothing written yet

    listed = agent_core.execute_tool(str(tmp_path), "agent.ghosts", {"action": "list"})
    assert listed["count"] == 1 and listed["pending"][0]["op"] == "add-track"

    applied = agent_core.execute_tool(str(tmp_path), "agent.ghosts",
                                     {"action": "apply", "id": "*"})
    assert applied["ok"] is True and applied["applied"]
    assert board.read_text() != before          # the write-back landed
    assert agent_core.execute_tool(str(tmp_path), "agent.ghosts",
                                   {"action": "list"})["count"] == 0


def test_ghost_tool_refuses_bad_actions(tmp_path):
    assert agent_core.execute_tool(str(tmp_path), "agent.ghosts",
                                   {"action": "rm -rf"})["ok"] is False
    assert agent_core.execute_tool(str(tmp_path), "agent.ghosts",
                                   {"action": "apply"})["ok"] is False


def _sample_project(tmp_path):
    import shutil
    sample = os.path.join(ROOT, "samples", "rc_led")
    for name in os.listdir(sample):
        src = os.path.join(sample, name)
        if os.path.isfile(src):
            shutil.copy(src, tmp_path)
    return tmp_path


@needs_cli
def test_render_writes_viewable_svgs(tmp_path):
    proj = _sample_project(tmp_path)
    out = agent_core.execute_tool(str(proj), "run.render",
                                  {"target": "pcb", "format": "svg"})
    assert out["ok"] is True and out["files"]
    for f in out["files"]:
        assert (proj / f["path"]).is_file() and f["bytes"] > 1000


@needs_cli
def test_spice_netlist_is_exported_and_says_what_is_missing(tmp_path):
    proj = _sample_project(tmp_path)
    net = agent_core.execute_tool(str(proj), "run.netlist", {"format": "spice"})
    assert net["ok"] and net["path"].endswith(".cir")
    assert ".title" in net["head"].lower()
    assert "R1" in net["head"]                      # real devices, real nets
    assert "model" in net["note"] and "tran" in net["note"]


@needs_cli
def test_fab_package_has_copper_drill_and_a_zip(tmp_path):
    proj = _sample_project(tmp_path)
    out = agent_core.execute_tool(str(proj), "run.export-fab", {})
    assert out["ok"] is True
    names = out["files"]
    assert any(n.endswith(".gtl") for n in names)     # top copper
    assert any(n.endswith(".gbl") for n in names)     # bottom copper
    assert any(n.endswith(".drl") for n in names)     # drill
    assert any("pos.csv" in n for n in names)         # pick and place
    assert (proj / out["zip"]).is_file()              # one upload file
    assert out["count"] <= 20                         # no adhesive/courtyard junk


def test_export_tools_refuse_bad_arguments(tmp_path):
    proj = _sample_project(tmp_path)
    assert agent_core.execute_tool(str(proj), "run.render", {"target": "gerber"})["ok"] is False
    assert agent_core.execute_tool(str(proj), "run.netlist", {"format": "pdf"})["ok"] is False
    assert agent_core.execute_tool(str(proj), "run.export-fab", {"steps": ["zip"]})["ok"] is False


def test_plan_tools_round_trip_over_mcp(tmp_path):
    srv = mcp_server.build(str(tmp_path))
    plan = {"parts": [{"role": "ldo"}], "next": ["a"]}
    assert call(srv, "plan.update", {"patch": plan})["ok"] is True
    assert call(srv, "plan.read", {})["plan"]["parts"] == plan["parts"]


def test_plan_update_still_writes_with_no_apply(tmp_path):
    srv = mcp_server.build(str(tmp_path), no_apply=True)
    assert call(srv, "plan.update", {"patch": {"next": ["a"]}})["ok"] is True
    plan = json.loads((tmp_path / ".netloom" / "plan.json").read_text())
    assert plan["next"] == ["a"]
    assert call(srv, "agent.ghosts", {"action": "list"})["count"] == 0


def _copy_project(d):
    import shutil
    d.mkdir()
    shutil.copy(os.path.join(ROOT, "samples", "rc_led", "rc_led.kicad_pcb"), d)
    return str(d)


def test_all_mode_server_applies_and_review_mode_server_stages(tmp_path):
    for mode, applied in (("all", True), ("review", False)):
        proj = _copy_project(tmp_path / mode)
        path = os.path.join(proj, "rc_led.kicad_pcb")
        before = open(path).read()
        srv = mcp_server.build(proj, apply_mode=mode)
        out = call(srv, "model.pcb.add-via", {"at": [30, 30]})
        assert out["ok"] and out["applied"] is applied, out
        assert (open(path).read() != before) is applied


def test_cli_apply_mode_selection():
    assert mcp_server.mode_from_args(["--apply-mode", "all"]) == "all"
    assert mcp_server.mode_from_args(["--auto-apply-small"]) == "small"
    assert mcp_server.mode_from_args([]) == "review"
    assert mcp_server.mode_from_args(["--apply-mode", "review", "--auto-apply-small"]) == "review"
    with pytest.raises(SystemExit):
        mcp_server.mode_from_args(["--apply-mode", "most"])


def test_help_documents_both_flags(capsys):
    with pytest.raises(SystemExit):
        mcp_server.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--apply-mode" in text and "--auto-apply-small" in text
    assert "both" in text and "wins" in text


def _read_only_server(project):
    return mcp_server.build(str(project), read_only=True)


def test_a_read_only_server_lists_exactly_the_ask_tools():
    async def run():
        async with Client(_read_only_server(os.path.join(ROOT, "samples", "rc_led"))) as client:
            return await client.list_tools()
    names = {t.name for t in asyncio.run(run())}
    assert names == set(agent_core.ASK_TOOLS)
    assert {"calc.trace-width", "calc.impedance", "calc.via-current"} <= names


def test_a_read_only_server_still_reads():
    out = call(_read_only_server(os.path.join(ROOT, "samples", "rc_led")),
               "model.list-items", {"kind": "pcb"})
    assert out["ok"] is True and out["counts"]["nets"] == 4


def test_a_read_only_server_refuses_writes_and_stages_nothing(tmp_path):
    proj = _sample_project(tmp_path)
    pcb = os.path.join(proj, "rc_led.kicad_pcb")
    before = open(pcb, "rb").read()
    args = {"points": [[120, 140], [124, 140]]}
    with pytest.raises(Exception):
        call(_read_only_server(proj), "model.pcb.add-track", args)
    for auto in (False, True):                       # the server's own call path
        out = json.loads(mcp_server._call(str(proj), "model.pcb.add-track", args,
                                          auto_apply_small=auto, read_only=True))
        assert out["ok"] is False and "read-only" in out["error"]
    assert agent_core.execute_tool(str(proj), "agent.ghosts", {})["count"] == 0
    assert open(pcb, "rb").read() == before


def test_the_argument_parser_takes_read_only_with_the_other_flags(monkeypatch, tmp_path, capsys):
    seen = {}

    class Server:
        def run(self, **kw):
            pass

    monkeypatch.setattr(mcp_server, "build", lambda project, **kw: seen.update(kw) or Server())
    assert mcp_server.main(["--project", str(tmp_path), "--no-apply",
                            "--auto-apply-small", "--read-only"]) == 0
    assert seen["read_only"] is True
    with pytest.raises(SystemExit):
        mcp_server.main(["--help"])
    assert "--read-only" in capsys.readouterr().out


CLEAN = {"ok": True, "exit": 0, "base": "staged", "report": {"violations": []}}
TRACK = {"points": [[10.0, 10.0], [20.0, 10.0]]}


def _stub_drc(monkeypatch, result):
    runs = []

    def run_check(project_dir, name, arguments):
        runs.append((name, dict(arguments)))
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(agent_core, "_run_check", run_check)
    return runs


def test_final_tool_reports_the_board_after_a_staged_edit(tmp_path, monkeypatch):
    proj = _sample_project(tmp_path)
    _stub_drc(monkeypatch, CLEAN)
    srv = mcp_server.build(str(proj))
    assert call(srv, "model.pcb.add-track", TRACK)["ok"] is True
    out = call(srv, agent_core.FINAL_TOOL, {})
    assert out["ok"] is True
    assert out["text"] == agent_core.board_status(str(proj))["text"]


def test_final_tool_says_when_the_check_did_not_run(tmp_path, monkeypatch):
    proj = _sample_project(tmp_path)
    _stub_drc(monkeypatch, RuntimeError("kicad-cli missing"))
    srv = mcp_server.build(str(proj))
    call(srv, "model.pcb.add-track", TRACK)
    out = call(srv, agent_core.FINAL_TOOL, {})
    assert out["ok"] is True and "did not run" in out["text"]
    assert out["text"] == agent_core.board_status(str(proj))["text"]


def test_final_tool_on_an_untouched_board_runs_no_check(tmp_path, monkeypatch):
    proj = _sample_project(tmp_path)
    runs = _stub_drc(monkeypatch, CLEAN)
    srv = mcp_server.build(str(proj))
    call(srv, "model.list-items", {"kind": "pcb"})
    out = call(srv, agent_core.FINAL_TOOL, {})
    assert out["ok"] is True and "text" not in out and "not touched" in out["note"]
    assert runs == []


def test_final_tool_never_raises(tmp_path, monkeypatch):
    proj = _sample_project(tmp_path)
    srv = mcp_server.build(str(proj))
    call(srv, "model.pcb.add-track", TRACK)

    def boom(*args, **kwargs):
        raise ValueError("boom")
    monkeypatch.setattr(agent_core, "board_status", boom)
    out = call(srv, agent_core.FINAL_TOOL, {})
    assert out["ok"] is False and "boom" in out["error"]


def _call_content(srv, name, args):
    async def run():
        async with Client(srv) as client:
            return (await client.call_tool(name, args)).content
    return asyncio.run(run())


def _current_server(tmp_path, monkeypatch, view):
    import netloom
    import view_pcb
    proj = _sample_project(tmp_path)
    netloom.chat_append(str(proj), "what is this?", "m1", channel="main", role="user",
                        extra={"view": view} if view else None)
    monkeypatch.setenv("NETLOOM_TURN", "main:m1")
    monkeypatch.setattr(view_pcb, "render", lambda doc, doc_plan: b"\x89PNG fake")
    return mcp_server.build(str(proj), read_only=True, thread="main")


def test_view_current_over_a_read_only_server_returns_image_and_caption(tmp_path, monkeypatch):
    view = {"file": "rc_led.kicad_pcb", "kind": "pcb", "area": [90, 90, 130, 120],
            "zoom": 2, "selection": ["R1"]}
    content = _call_content(_current_server(tmp_path, monkeypatch, view), "view.current", {})
    assert [c.type for c in content] == ["image", "text"]
    assert "rc_led.kicad_pcb" in content[1].text and "R1" in content[1].text


def test_view_current_over_mcp_without_view_state_is_the_text_error(tmp_path, monkeypatch):
    out = call(_current_server(tmp_path, monkeypatch, None), "view.current", {})
    assert out["ok"] is False and "view.pcb" in out["error"]

"""The agent's tools get the open project as an extra NETLOOM_ROOTS entry."""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_claude  # noqa: E402
import agent_codex  # noqa: E402
import agent_core  # noqa: E402
import common  # noqa: E402


def _dir(tmp_path, name):
    path = tmp_path / name
    path.mkdir()
    return os.path.realpath(path)


def test_claude_mcp_env_has_the_open_project_as_a_root(tmp_path, monkeypatch):
    cfg, proj = _dir(tmp_path, "cfg"), _dir(tmp_path, "proj")
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    cfg_json = json.loads(agent_claude.mcp_config(proj))
    env = next(iter(cfg_json["mcpServers"].values()))["env"]
    assert env["NETLOOM_ROOTS"].split(":") == [cfg, proj]


def test_codex_mcp_env_has_the_open_project_as_a_root(tmp_path, monkeypatch):
    cfg, proj = _dir(tmp_path, "cfg"), _dir(tmp_path, "proj")
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    monkeypatch.setattr(agent_codex, "cli", lambda: "/bin/codex")
    out = agent_codex.command(proj)
    argv = out[0] if isinstance(out, tuple) else out
    assert any(cfg + ":" + proj in part for part in argv)


def test_run_check_subprocess_env_has_the_project_root(tmp_path, monkeypatch):
    cfg, proj = _dir(tmp_path, "cfg"), _dir(tmp_path, "proj")
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    seen = {}

    def fake_run(argv, **kw):
        seen["env"] = kw.get("env")
        return subprocess.CompletedProcess(argv, 0, "{}", "")

    monkeypatch.setattr(agent_core.ev, "build_run_argv",
                        lambda tool, d, board=None: [sys.executable, os.path.join(d, "x.kicad_sch")])
    monkeypatch.setattr(agent_core.subprocess, "run", fake_run)
    agent_core._run_check(proj, "run.kicad_erc", {})
    assert seen["env"]["NETLOOM_ROOTS"].split(":") == [cfg, proj]
    assert os.environ["NETLOOM_ROOTS"] == cfg


def test_a_path_outside_roots_and_project_is_still_refused(tmp_path, monkeypatch):
    cfg, proj = _dir(tmp_path, "cfg"), _dir(tmp_path, "proj")
    other = _dir(tmp_path, "other")
    open(os.path.join(other, "a.kicad_sch"), "w").close()
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    monkeypatch.setattr(os, "environ", common.helper_env(proj))
    with pytest.raises(SystemExit):
        common.resolve_input(os.path.join(other, "a.kicad_sch"))


def test_run_cmd_tools_get_the_open_project_as_a_root(tmp_path, monkeypatch):
    cfg, proj = _dir(tmp_path, "cfg"), _dir(tmp_path, "proj")
    monkeypatch.setenv("NETLOOM_ROOTS", cfg)
    seen = []

    def fake_run(cmd, **kw):
        seen.append(kw.get("env"))
        return subprocess.CompletedProcess(cmd, 0, "{}", "")

    monkeypatch.setattr(agent_core.subprocess, "run", fake_run)
    agent_core._run_cmd(["x"], 5, "t", proj)
    assert seen[0]["NETLOOM_ROOTS"].split(":") == [cfg, proj]


def test_every_run_cmd_call_site_passes_the_project():
    import inspect
    import re
    src = inspect.getsource(agent_core)
    calls = re.findall(r"\b_run_cmd\((.*?)\)\n", src, re.S)
    calls = [c for c in calls if not c.startswith("cmd, timeout")]
    assert len(calls) >= 5
    for c in calls:
        assert "project_dir" in c, c

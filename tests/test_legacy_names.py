"""The rename from eda-view: old environment names, the old settings folder
and a project's old dot-files are taken over, never copied or overwritten."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from netloomcore import legacy  # noqa: E402


def test_old_environment_names_are_read_unless_the_new_one_is_set():
    env = {"EDA_ROOTS": "/a", "EDA_KEEP": "1", "NETLOOM_KEEP": "0", "PATH": "/bin"}
    assert legacy.adopt_env(env) == ["NETLOOM_ROOTS"]
    assert env["NETLOOM_ROOTS"] == "/a" and env["NETLOOM_KEEP"] == "0"
    assert legacy.adopt_env(env) == []


def test_the_settings_folder_moves_once(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    old = tmp_path / ".eda-view"
    old.mkdir()
    (old / "settings.json").write_text("{}")
    assert legacy.home() == str(tmp_path / ".netloom")
    assert (tmp_path / ".netloom" / "settings.json").read_text() == "{}"
    assert not old.exists()
    old.mkdir()                                  # an old viewer wrote again
    (old / "last-port").write_text("1")
    assert legacy.home() == str(tmp_path / ".netloom")
    assert (old / "last-port").exists()          # left alone: the new folder wins


def test_project_files_are_renamed_and_never_overwritten(tmp_path):
    (tmp_path / ".eda-chat.jsonl").write_text("old chat")
    (tmp_path / ".eda-ghosts.json").write_text("old ghosts")
    (tmp_path / ".netloom-ghosts.json").write_text("new ghosts")
    (tmp_path / ".eda-inbox").mkdir()
    (tmp_path / ".eda").mkdir()
    (tmp_path / ".eda-view.lock").write_text("")
    (tmp_path / ".edarc").write_text("not ours")
    assert sorted(legacy.adopt_project(str(tmp_path))) == [
        ".netloom", ".netloom-chat.jsonl", ".netloom-inbox"]
    # the renamed entries are then moved below .netloom/ (see test_netloom_state_migration)
    assert (tmp_path / ".netloom" / "chat.jsonl").read_text() == "old chat"
    assert (tmp_path / ".netloom" / "ghosts.json").read_text() == "new ghosts"
    assert (tmp_path / ".edarc").exists() and (tmp_path / ".eda-view.lock").exists()
    # the new name was only taken because its file moved below .netloom/; the
    # old ghosts follow it there under another name, nothing is lost
    assert (tmp_path / ".eda-ghosts.json").read_text() == "old ghosts"
    assert legacy.adopt_project(str(tmp_path)) == [".netloom-ghosts.json"]
    assert (tmp_path / ".netloom" / "ghosts.json.migrated-1").read_text() == "old ghosts"
    assert legacy.adopt_project(str(tmp_path)) == []
    assert legacy.adopt_project(str(tmp_path / "missing")) == []

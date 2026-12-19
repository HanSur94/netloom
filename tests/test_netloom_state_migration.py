"""Netloom's per-project state lives below <project>/.netloom/; opening an old
project moves the top-level entries there, never deleting or overwriting."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
from netloomcore import legacy  # noqa: E402

FILES = [".netloom-chat.jsonl", ".netloom-chat-thread.json", ".netloom-ghosts.json",
         ".netloom.lock", ".netloom-activity.jsonl", "demo.kicad_pcb.bak",
         "demo.kicad_sch.bak", "demo.kicad_pro.bak"]
DIRS = ["chats", ".netloom-workflow", ".netloom-inbox", ".netloom-attachments",
        ".netloom-diagrams"]


def _old_project(tmp_path):
    for n in ("demo.kicad_pcb", "demo.kicad_sch", "demo.kicad_pro"):
        (tmp_path / n).write_text("kicad " + n)
    for n in FILES:
        (tmp_path / n).write_text("old " + n)
    for d in DIRS:
        (tmp_path / d).mkdir()
        (tmp_path / d / "x.json").write_text("old " + d)
    (tmp_path / ".netloom-workflow" / "edit-undo").mkdir()
    (tmp_path / ".netloom-workflow" / "edit-undo" / "u.json").write_text("undo")
    return tmp_path


def _tree(root):
    out = {}
    for base, dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(base, f)
            out[os.path.relpath(p, root)] = open(p).read()
        for d in dirs:
            out[os.path.relpath(os.path.join(base, d), root)] = None
    return out


def test_helper_returns_only_paths_below_dot_netloom(tmp_path):
    p = common.netloom_paths(str(tmp_path))
    assert set(p) >= {"chat", "chat_thread", "chats", "ghosts", "workflow", "lock",
                      "inbox", "attachments", "diagrams", "activity",
                      "pcb_bak", "sch_bak", "pro_bak"}
    base = os.path.join(str(tmp_path), ".netloom") + os.sep
    assert all(v.startswith(base) for v in p.values())
    assert len(set(p.values())) == len(p)


def test_migration_moves_everything_into_the_helper_locations(tmp_path):
    _old_project(tmp_path)
    paths = common.netloom_paths(str(tmp_path))
    legacy.adopt_project(str(tmp_path))
    for n in FILES + DIRS:
        assert not (tmp_path / n).exists(), n
    assert open(paths["chat"]).read() == "old .netloom-chat.jsonl"
    assert open(paths["pcb_bak"]).read() == "old demo.kicad_pcb.bak"
    assert open(paths["sch_bak"]).read() == "old demo.kicad_sch.bak"
    assert open(paths["pro_bak"]).read() == "old demo.kicad_pro.bak"
    assert open(os.path.join(paths["workflow"], "edit-undo", "u.json")).read() == "undo"
    assert open(os.path.join(paths["inbox"], "x.json")).read() == "old .netloom-inbox"
    assert open(os.path.join(paths["chats"], "x.json")).read() == "old chats"
    assert open(paths["lock"]).read() == "old .netloom.lock"
    assert (tmp_path / "demo.kicad_pcb").read_text() == "kicad demo.kicad_pcb"


def test_second_run_changes_nothing(tmp_path):
    _old_project(tmp_path)
    legacy.adopt_project(str(tmp_path))
    before = _tree(tmp_path)
    legacy.adopt_project(str(tmp_path))
    assert _tree(tmp_path) == before


def test_existing_target_is_kept_and_old_entry_gets_a_distinct_name(tmp_path):
    (tmp_path / "demo.kicad_pro").write_text("{}")
    paths = common.netloom_paths(str(tmp_path))
    os.makedirs(paths["inbox"])
    with open(os.path.join(paths["inbox"], "new.json"), "w") as fh:
        fh.write("new")
    with open(paths["chat"], "w") as fh:
        fh.write("new chat")
    (tmp_path / ".netloom-chat.jsonl").write_text("old chat")
    (tmp_path / ".netloom-inbox").mkdir()
    (tmp_path / ".netloom-inbox" / "old.json").write_text("old")
    legacy.adopt_project(str(tmp_path))
    assert open(paths["chat"]).read() == "new chat"
    assert os.listdir(paths["inbox"]) == ["new.json"]
    assert not (tmp_path / ".netloom-chat.jsonl").exists()
    assert not (tmp_path / ".netloom-inbox").exists()
    moved = [n for n in os.listdir(tmp_path / ".netloom") if ".migrated-" in n]
    assert len(moved) == 2
    # a second old entry of the same name must not clash with the first
    (tmp_path / ".netloom-chat.jsonl").write_text("older chat")
    legacy.adopt_project(str(tmp_path))
    contents = sorted(open(tmp_path / ".netloom" / n).read()
                      for n in os.listdir(tmp_path / ".netloom")
                      if n.startswith("chat.jsonl.migrated-"))
    assert contents == ["old chat", "older chat"]


def test_unrelated_files_are_left_alone(tmp_path):
    for n in ("demo.kicad_pro", "demo.kicad_pcb", "other.kicad_pcb.bak", "notes.bak",
              "demo.kicad_pcb.bak-fix", "demo.kicad_sch"):
        (tmp_path / n).write_text(n)
    before = _tree(tmp_path)
    legacy.adopt_project(str(tmp_path))
    assert _tree(tmp_path) == before


def test_a_held_lock_is_not_moved(tmp_path):
    import fcntl
    (tmp_path / ".netloom.lock").write_text("")
    with open(tmp_path / ".netloom.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        legacy.adopt_project(str(tmp_path))
    assert (tmp_path / ".netloom.lock").exists()


def test_viewer_main_migrates(tmp_path, monkeypatch):
    import netloom
    _old_project(tmp_path)
    monkeypatch.setattr(netloom, "RENDER_SCRIPT", str(tmp_path / "missing.py"))
    assert netloom.main([str(tmp_path)]) == 4
    assert not (tmp_path / ".netloom-chat.jsonl").exists()
    assert os.path.isfile(common.netloom_paths(str(tmp_path))["chat"])


def test_project_open_and_switch_migrate(tmp_path):
    import view_projects

    class V:
        project_dir = None

        class _done:
            clear = staticmethod(lambda: None)
    _old_project(tmp_path)
    view_projects._switch(V, str(tmp_path))
    assert not (tmp_path / ".netloom-ghosts.json").exists()
    assert os.path.isfile(common.netloom_paths(str(tmp_path))["ghosts"])


def test_mcp_main_migrates(tmp_path, monkeypatch):
    import mcp_server
    _old_project(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("stop")
    monkeypatch.setattr(mcp_server, "build", boom)
    try:
        mcp_server.main(["--project", str(tmp_path)])
    except RuntimeError:
        pass
    assert not (tmp_path / ".netloom-chat.jsonl").exists()
    assert os.path.isfile(common.netloom_paths(str(tmp_path))["chat"])

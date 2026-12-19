"""All Netloom per-project state is read and written below <project>/.netloom/:
a project in use gains nothing else at the top level, and data migrated from the
old top-level names is found again."""

import json
import os
import shutil
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import common  # noqa: E402
import edit_session  # noqa: E402
import netloom as ev  # noqa: E402
import view_chat  # noqa: E402
import view_commands  # noqa: E402
from netloomcore import legacy  # noqa: E402

SCH = "rc_led.kicad_sch"


@pytest.fixture
def proj(monkeypatch):
    monkeypatch.setattr(ev, "dispatch_now", lambda *a, **k: None)
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", os.path.join(
        tempfile.mkdtemp(prefix="layout-settings-"), "settings.json"))
    folder = os.path.join(tempfile.mkdtemp(prefix="layout-"), "rc_led")
    shutil.copytree(os.path.join(ROOT, "samples", "rc_led"), folder)
    yield folder
    shutil.rmtree(os.path.dirname(folder))


def _label(proj, text="L1"):
    view_commands.apply("sch", os.path.join(proj, SCH), proj,
                        [{"op": "add-label", "text": text, "at": [30, 180]}])


def _ghost(proj):
    req = ev.model_edit_request({"kind": "sch", "file": SCH, "op": "move-items",
                                  "args": {"ids": ["x"], "dx": 1, "dy": 0}})
    return ev.ghost_add(proj, req, {}, destructive=False, reason="x")


def test_edit_chat_ghost_and_undo_only_add_dot_netloom(proj):
    before = set(os.listdir(proj))
    _label(proj)
    view_chat.send(proj, {"text": "hello", "mode": "hermes"})
    _ghost(proj)
    ev.model_edit_apply(proj, {"kind": "sch", "file": SCH, "op": "undo", "args": {}})
    ev.append_activity(proj, {"ts": "t", "tool": "x", "detail": "d"})
    # the sample may already ship a .netloom/; nothing else may appear
    assert set(os.listdir(proj)) - before <= {".netloom"}
    assert ".netloom" in os.listdir(proj)
    sp = common.netloom_paths(proj)
    for key in ("chat", "ghosts", "inbox", "activity", "workflow", "sch_bak", "lock"):
        assert os.path.exists(sp[key]), key


def test_old_top_level_data_is_found_after_migration(proj):
    wf = os.path.join(proj, ".netloom-workflow")
    os.makedirs(wf)
    with open(os.path.join(proj, ".netloom-chat.jsonl"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": "2026-01-01 00:00:00", "role": "user", "id": "aaaa0001",
                             "text": "earlier message"}) + "\n")
    with open(os.path.join(proj, ".netloom-ghosts.json"), "w", encoding="utf-8") as fh:
        json.dump([{"id": "bbbb0002", "file": SCH, "status": "pending"}], fh)
    with open(os.path.join(wf, edit_session.UNDO_FILE), "w", encoding="utf-8") as fh:
        fh.write("")
    legacy.adopt_project(proj)
    assert not [n for n in os.listdir(proj) if n.startswith(".netloom-")]
    rows, _ = ev.read_chat_tail(proj)
    assert [r["text"] for r in rows] == ["earlier message"]
    assert [g["id"] for g in ev.read_ghosts(proj)] == ["bbbb0002"]
    assert os.path.isfile(os.path.join(edit_session.workflow_dir(proj), edit_session.UNDO_FILE))


def test_backups_and_restore_hint_live_below_dot_netloom(proj):
    _label(proj)
    bak = common.backup_path(proj, os.path.join(proj, SCH))
    assert bak == common.netloom_paths(proj)["sch_bak"] and os.path.isfile(bak)
    assert not os.path.exists(os.path.join(proj, SCH + ".bak"))
    assert common.backup_hint(proj, os.path.join(proj, "rc_led.kicad_pcb")) == \
        ".netloom/rc_led.kicad_pcb.bak"

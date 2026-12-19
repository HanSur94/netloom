"""The agent proposes a new project (agent.propose-project): the proposal is only
recorded for the chat card, nothing is created; decline tells the agent."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402
import netloom  # noqa: E402
import project_new  # noqa: E402
import view_chat  # noqa: E402
import view_projects  # noqa: E402

TOOL = "agent.propose-project"
ARGS = {"name": "buck-5v", "folder": "buck-5v", "description": "5 V buck converter",
        "prompt": "Build a 5 V buck converter with an LED indicator"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    base = os.path.realpath(str(tmp_path / "prop"))
    proj = os.path.join(base, "open")
    os.makedirs(proj)
    project_new.create(proj, name="open")
    monkeypatch.setenv("NETLOOM_ROOTS", base)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", os.path.join(str(tmp_path), "settings.json"))
    started = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a, **k: started.append(a))
    monkeypatch.setattr(view_chat, "agent_available", lambda: (True, "stub"))
    view_projects.invalidate()
    return type("E", (), {"base": base, "proj": proj, "started": started})


def snapshot(root, skip=".netloom"):
    out = {}
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not (dirpath == root and d == skip)]
        for f in files:
            if f.startswith(".netloom-chat"):      # the app's own chat bookkeeping
                continue
            p = os.path.join(dirpath, f)
            with open(p, "rb") as fh:
                out[p] = (fh.read(), os.stat(p).st_mtime_ns)
    return out


def propose(env, args=ARGS, thread="main"):
    with edit_session.turn_context(thread, "t1"):
        return ac.execute_tool(env.proj, TOOL, dict(args))


def test_tool_is_offered_next_to_new_files_but_not_in_ask():
    names = {t["function"]["name"] for t in ac.tool_schemas()}
    assert TOOL in names and "design.new-files" in names
    assert TOOL not in {t["function"]["name"] for t in ac.tool_schemas(ask=True)}


def test_proposing_creates_nothing(env):
    before_files, before_dirs = snapshot(env.proj), sorted(os.listdir(env.base))
    res = propose(env)
    assert res["ok"] is True and "nothing was created" in res["note"]
    assert snapshot(env.proj) == before_files
    assert sorted(os.listdir(env.base)) == before_dirs


def test_open_proposal_is_in_the_chat_state(env):
    res = propose(env)
    prop = view_chat.state(env.proj)["proposal"]
    assert prop["id"] == res["id"]
    assert {k: prop[k] for k in ("name", "folder", "description", "prompt")} == ARGS
    assert prop["base"] == env.base and prop["problem"] == ""


def test_proposal_belongs_to_its_thread(env):
    propose(env, thread="0a1b2c3d")
    assert view_chat.state(env.proj)["proposal"] is None
    assert view_chat.state(env.proj, "0a1b2c3d")["proposal"]["name"] == "buck-5v"


@pytest.mark.parametrize("field,value", [
    ("name", "a/b"), ("name", ".."), ("name", ""), ("folder", "a/b"), ("folder", ".."),
    ("folder", "/abs"), ("folder", ".hidden"), ("folder", "")])
def test_bad_name_or_folder_is_recorded_with_the_message(env, field, value):
    before = sorted(os.listdir(env.base))
    res = propose(env, dict(ARGS, **{field: value}))
    assert res["ok"] is True
    prop = view_chat.state(env.proj)["proposal"]
    assert prop["problem"] and prop["problem"] in res["note"]
    assert sorted(os.listdir(env.base)) == before


def test_newer_proposal_replaces_older(env):
    propose(env)
    second = propose(env, dict(ARGS, name="other", folder="other"))
    assert view_chat.state(env.proj)["proposal"]["id"] == second["id"]


def test_decline_closes_and_tells_the_agent(env):
    pid = propose(env)["id"]
    before_files, before_dirs = snapshot(env.proj), sorted(os.listdir(env.base))
    out = view_chat.post("/api/v1/chat/decline-project", {"id": pid}, env.proj)
    assert out["ok"] is True
    assert snapshot(env.proj) == before_files and sorted(os.listdir(env.base)) == before_dirs
    state = view_chat.state(env.proj)
    assert state["proposal"] is None
    last = state["rows"][-1]
    assert last["role"] == "user" and "not created" in last["text"] and "buck-5v" in last["text"]
    assert len(env.started) == 1             # a turn so the agent answers


def test_decline_while_a_turn_runs_is_queued(env, monkeypatch):
    pid = propose(env)["id"]
    monkeypatch.setattr(netloom, "agent_turn_busy", lambda *a: True)
    view_chat.post("/api/v1/chat/decline-project", {"id": pid}, env.proj)
    assert env.started == []
    assert len(view_chat.state(env.proj)["queue"]) == 1


def test_unknown_or_closed_id_is_an_error_and_changes_nothing(env):
    pid = propose(env)["id"]
    with pytest.raises(view_chat.ChatError) as exc:
        view_chat.post("/api/v1/chat/decline-project", {"id": "nope"}, env.proj)
    assert exc.value.code == 409
    assert view_chat.state(env.proj)["proposal"]["id"] == pid
    view_chat.post("/api/v1/chat/decline-project", {"id": pid}, env.proj)
    rows = len(view_chat.state(env.proj)["rows"])
    with pytest.raises(view_chat.ChatError):
        view_chat.post("/api/v1/chat/decline-project", {"id": pid}, env.proj)
    assert len(view_chat.state(env.proj)["rows"]) == rows


def test_accept_with_a_closed_id_is_refused(env):
    viewer = type("V", (), {"project_dir": env.proj, "_done": {}})()
    body = {"name": "x", "folder": "x", "prompt": "hi", "proposal": "nope"}
    with pytest.raises(view_projects.ProjectError) as exc:
        view_projects.create_project(viewer, body)
    assert exc.value.code == 409
    assert not os.path.exists(os.path.join(env.base, "x"))


def test_accept_closes_the_proposal(env):
    pid = propose(env)["id"]
    viewer = type("V", (), {"project_dir": env.proj, "_done": {}})()
    view_projects.create_project(viewer, dict(ARGS, proposal=pid))
    assert os.path.isdir(os.path.join(env.base, "buck-5v"))
    assert view_chat.state(env.proj)["proposal"] is None


def test_system_prompt_offers_the_tool():
    import tempfile as tf
    with tf.TemporaryDirectory() as d:
        project_new.create(d, name="p")
        text = ac.system_prompt(d)
    assert TOOL in text and "File -> New Project" not in text

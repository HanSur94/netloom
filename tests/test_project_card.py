"""New-project card, server side: draft a proposal from a prompt, create the
project, open it and send the prompt as the first chat message. The LLM call
is stubbed (view_projects._complete); nothing here reaches a model."""

import json
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom  # noqa: E402
import project_new  # noqa: E402
import view_chat  # noqa: E402
import view_projects  # noqa: E402

PROMPT = "Build a 5 V buck converter with an LED indicator"


@pytest.fixture
def env(monkeypatch, tmp_path):
    base = os.path.realpath(tempfile.mkdtemp(prefix="card-", dir=str(tmp_path)))
    start = os.path.join(base, "empty")
    os.makedirs(start)
    monkeypatch.setenv("NETLOOM_ROOTS", base)
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       os.path.join(tempfile.mkdtemp(prefix="card-settings-", dir=str(tmp_path)), "settings.json"))
    dispatched, workers = [], []
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: dispatched.append(a))
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a, **k: workers.append(a))
    monkeypatch.setattr(view_chat, "agent_available", lambda: (True, "stub"))
    view_projects.invalidate()
    viewer = type("V", (), {"project_dir": start, "_done": {"x": 1}})()
    return type("E", (), {"base": base, "viewer": viewer, "start": start,
                          "dispatched": dispatched, "workers": workers})


def stub(monkeypatch, answer):
    seen = []

    def fake(prompt):
        seen.append(prompt)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(view_projects, "_complete", fake)
    return seen


def listing(base):
    return sorted(os.listdir(base))


# ---- draft ---------------------------------------------------------------- #

def test_draft_returns_proposal_and_base(env, monkeypatch):
    seen = stub(monkeypatch, 'Sure!\n```json\n{"name": "buck-5v", "folder": "buck_5v", '
                             '"description": "A 5 V buck."}\n```')
    out = view_projects.draft({"prompt": PROMPT})
    assert out["ok"] and out["name"] == "buck-5v" and out["folder"] == "buck_5v"
    assert out["description"] == "A 5 V buck." and out["base"] == env.base
    assert PROMPT in seen[0]
    assert listing(env.base) == ["empty"]


def test_draft_name_always_valid(env, monkeypatch):
    stub(monkeypatch, json.dumps({"name": "Müller Netzteil für Käfer " + "x" * 200,
                                  "folder": "../../etc", "description": "d"}))
    out = view_projects.draft({"prompt": PROMPT})
    assert project_new.NAME_RE.fullmatch(out["name"]) and ".." not in out["name"]
    assert out["folder"] and "/" not in out["folder"] and ".." not in out["folder"]
    assert not out["folder"].startswith(".")


@pytest.mark.parametrize("answer", [RuntimeError("boom"), "no json here", "[1, 2]",
                                    '{"folder": "x"}', '{"name": 5}'])
def test_draft_failures_are_readable_and_write_nothing(env, monkeypatch, answer):
    stub(monkeypatch, answer)
    with pytest.raises(view_projects.ProjectError) as e:
        view_projects.draft({"prompt": PROMPT})
    assert e.value.code >= 400 and str(e.value)
    assert listing(env.base) == ["empty"]


def test_draft_without_backend_is_refused(env, monkeypatch, tmp_path):
    monkeypatch.undo()
    monkeypatch.setenv("NETLOOM_ROOTS", env.base)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       os.path.join(tempfile.mkdtemp(prefix="card-settings-", dir=str(tmp_path)), "settings.json"))
    for key in ("OPENROUTER_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(view_projects.ProjectError) as e:
        view_projects.draft({"prompt": PROMPT})
    assert e.value.code >= 400 and str(e.value)


@pytest.mark.parametrize("prompt", ["", "   ", None, 5, "x" * (8 * 1024 + 1)])
def test_prompt_limits_for_draft_and_create(env, monkeypatch, prompt):
    seen = stub(monkeypatch, '{"name": "a"}')
    with pytest.raises(view_projects.ProjectError):
        view_projects.draft({"prompt": prompt})
    with pytest.raises(view_projects.ProjectError):
        view_projects.create_project(env.viewer, {"name": "a", "folder": "a", "prompt": prompt})
    assert not seen and listing(env.base) == ["empty"]


# ---- create --------------------------------------------------------------- #

def test_create_makes_opens_and_sends_prompt(env):
    out = view_projects.create_project(env.viewer, {"name": "buck", "folder": "buck_dir",
                                                    "prompt": PROMPT, "mode": "agent",
                                                    "description": "secret description"})
    target = os.path.join(env.base, "buck_dir")
    assert out["ok"] and out["path"] == target and out["name"] == "buck"
    assert out["description"] == "secret description"
    names = {os.path.basename(p["path"]): p["name"] for p in view_projects.listing(target)["projects"]}
    assert names["buck_dir"] == "buck"            # labelled by the chosen name, not the folder
    import common
    assert common.project_label(target) == "buck"
    assert sorted(os.listdir(target)) == sorted(
        ["buck.kicad_pro", "buck.kicad_sch", "buck.kicad_pcb", ".netloom", "DESIGN-STATE.md"])
    import agent_core
    ctx = agent_core.project_context(target)
    assert ctx["description"] == "secret description" and ctx["stage"] == "STAGE: 0 Setup"
    assert "Project description: secret description" in agent_core.system_prompt(target)
    assert env.viewer.project_dir == target and env.viewer._done == {}
    rows = [json.loads(l) for l in open(common.netloom_paths(target)["chat"])]
    assert rows[0]["role"] == "user" and rows[0]["text"] == PROMPT and len(rows) == 1
    assert len(env.workers) == 1 and env.workers[0][1] == PROMPT
    assert "secret description" not in open(common.netloom_paths(target)["chat"]).read()


def test_create_opens_the_project_even_when_the_scan_does_not_list_it(env, monkeypatch):
    monkeypatch.setattr(view_projects, "MAX_PROJECTS", 0)     # a base with more projects than a scan lists
    view_projects.invalidate()
    out = view_projects.create_project(env.viewer, {"name": "far", "folder": "far", "prompt": PROMPT})
    target = os.path.realpath(os.path.join(env.base, "far"))
    assert out["ok"] is True and out["path"] == target
    assert env.viewer.project_dir == target and env.viewer._done == {}
    assert os.path.isfile(os.path.join(target, "far.kicad_pro"))


def test_create_hermes_mode_writes_inbox(env):
    view_projects.create_project(env.viewer, {"name": "h", "folder": "h", "prompt": PROMPT,
                                              "mode": "hermes"})
    target = os.path.join(env.base, "h")
    inbox = os.listdir(__import__("common").netloom_paths(target)["inbox"])
    assert len(inbox) == 1 and not env.workers and len(env.dispatched) == 1


def test_created_project_is_listed_immediately(env):
    view_projects.listing(env.start)          # warm the scan cache
    view_projects.create_project(env.viewer, {"name": "n", "folder": "n", "prompt": PROMPT})
    assert any(p["name"] == "n" for p in view_projects.listing(env.viewer.project_dir)["projects"])


def test_existing_empty_folder_is_used(env):
    os.makedirs(os.path.join(env.base, "e"))
    view_projects.create_project(env.viewer, {"name": "e", "folder": "e", "prompt": PROMPT})
    assert os.path.isfile(os.path.join(env.base, "e", "e.kicad_pro"))


@pytest.mark.parametrize("name,folder", [
    ("bad name", "f"), ("a..b", "f"), ("", "f"), ("x" * 65, "f"), (None, "f"),
    ("n", ""), ("n", "/abs"), ("n", "a/b"), ("n", "a\\b"), ("n", ".."), ("n", "a..b"),
    ("n", "../out"), ("n", None), ("n", "taken"), ("n", ".hidden"),
])
def test_create_refusals_change_nothing(env, name, folder):
    os.makedirs(os.path.join(env.base, "taken"))
    open(os.path.join(env.base, "taken", "x.txt"), "w").close()
    before = listing(env.base)
    with pytest.raises(view_projects.ProjectError) as e:
        view_projects.create_project(env.viewer, {"name": name, "folder": folder, "prompt": PROMPT})
    assert e.value.code >= 400 and str(e.value)
    assert listing(env.base) == before and env.viewer.project_dir == env.start
    assert not env.workers and not env.dispatched
    assert listing(os.path.dirname(env.base)).count("out") == 0


def test_symlink_folder_outside_base_is_refused(env, tmp_path_factory):
    outside = os.path.realpath(str(tmp_path_factory.mktemp("outside-")))
    os.symlink(outside, os.path.join(env.base, "link"))
    with pytest.raises(view_projects.ProjectError):
        view_projects.create_project(env.viewer, {"name": "n", "folder": "link", "prompt": PROMPT})
    assert os.listdir(outside) == [] and env.viewer.project_dir == env.start


def test_failed_send_removes_new_folder(env, monkeypatch):
    def boom(root, body):
        raise view_chat.ChatError(503, "no agent")
    monkeypatch.setattr(view_chat, "send", boom)
    with pytest.raises(view_projects.ProjectError):
        view_projects.create_project(env.viewer, {"name": "n", "folder": "n", "prompt": PROMPT})
    assert listing(env.base) == ["empty"] and env.viewer.project_dir == env.start


def test_failed_send_keeps_preexisting_empty_folder(env, monkeypatch):
    os.makedirs(os.path.join(env.base, "n"))
    monkeypatch.setattr(view_chat, "send", lambda r, b: (_ for _ in ()).throw(view_chat.ChatError(503, "x")))
    with pytest.raises(view_projects.ProjectError):
        view_projects.create_project(env.viewer, {"name": "n", "folder": "n", "prompt": PROMPT})
    assert os.listdir(os.path.join(env.base, "n")) == []


# ---- the open project is busy --------------------------------------------- #

def _busy_turn(monkeypatch, project, channel="main"):
    monkeypatch.setitem(netloom._AGENT_TURNS, (os.path.realpath(project), channel), [object()])


def _new(env):
    return view_projects.create_project(env.viewer, {"name": "n", "folder": "n", "prompt": PROMPT})


def test_create_refused_while_agent_turn_runs_in_open_project(env, monkeypatch):
    _busy_turn(monkeypatch, env.start, channel="other")
    with pytest.raises(view_projects.ProjectError) as e:
        _new(env)
    assert e.value.code == 409 and "agent turn" in str(e.value) and "empty" in str(e.value)
    assert listing(env.base) == ["empty"] and env.viewer.project_dir == env.start
    assert not env.workers and not env.dispatched


@pytest.mark.parametrize("status", ["running", "waiting"])
def test_create_refused_while_board_run_is_active(env, status):
    wf = netloom.state_path(env.start, "workflow")
    os.makedirs(wf)
    with open(os.path.join(wf, "run.json"), "w") as fh:
        json.dump({"status": status}, fh)
    with pytest.raises(view_projects.ProjectError) as e:
        _new(env)
    assert e.value.code == 409 and "board run" in str(e.value)
    assert listing(env.base) == ["empty"] and env.viewer.project_dir == env.start


def test_create_not_blocked_by_busy_turn_in_other_project(env, monkeypatch):
    other = os.path.join(env.base, "elsewhere")
    os.makedirs(other)
    _busy_turn(monkeypatch, other)
    assert _new(env)["name"] == "n"


def _busy_of(env):
    return view_projects.listing(env.start)["busy"]


def test_listing_busy_is_none_for_a_free_project(env):
    assert _busy_of(env) is None


def test_listing_busy_reports_agent_turn_and_follows_it_at_once(env, monkeypatch):
    view_projects.listing(env.start)          # warm the scan cache
    _busy_turn(monkeypatch, env.start)
    msg = _busy_of(env)
    assert msg == "an agent turn is running in empty; wait for it to finish or stop it"
    with pytest.raises(view_projects.ProjectError) as e:
        _new(env)
    assert str(e.value) == msg
    monkeypatch.delitem(netloom._AGENT_TURNS, (os.path.realpath(env.start), "main"))
    assert _busy_of(env) is None


@pytest.mark.parametrize("status", ["running", "waiting"])
def test_listing_busy_reports_board_run(env, status):
    wf = netloom.state_path(env.start, "workflow")
    os.makedirs(wf)
    with open(os.path.join(wf, "run.json"), "w") as fh:
        json.dump({"status": status}, fh)
    msg = _busy_of(env)
    assert msg == "a board run is %s in empty; wait for it to finish or stop it" % status
    with pytest.raises(view_projects.ProjectError) as e:
        _new(env)
    assert e.value.code == 409 and str(e.value) == msg


def test_listing_busy_ignores_turn_in_other_project(env, monkeypatch):
    other = os.path.join(env.base, "elsewhere")
    os.makedirs(other)
    _busy_turn(monkeypatch, other)
    assert _busy_of(env) is None


def test_create_leaves_previous_project_untouched(env):
    for rel, data in ((".netloom-chat.jsonl", b"a\n"), (".netloom-ghosts.json", b"[]"),
                      ("chats/x.jsonl", b"b\n"), ("a.kicad_sch", b"s")):
        path = os.path.join(env.start, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)

    def snap():
        return {os.path.relpath(os.path.join(d, f), env.start): open(os.path.join(d, f), "rb").read()
                for d, _, fs in os.walk(env.start) for f in fs}
    before = snap()
    _new(env)
    assert snap() == before

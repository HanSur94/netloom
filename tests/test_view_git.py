"""The git panel's HTTP API (view_git.py) through the real routes, against real
temporary repositories."""

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import view_git  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

ALLOWED = {"status", "add", "restore", "reset", "commit", "log", "branch", "checkout",
           "switch", "merge", "init", "rev-parse", "show"}
IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
         "GIT_COMMITTER_EMAIL": "t@t"}


@pytest.fixture(autouse=True)
def identity(monkeypatch):
    for k, v in IDENT.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)


def sh(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def serve(proj):
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Client:
    def __init__(self, proj):
        self.proj = proj
        self.srv = serve(proj)

    def call(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=30)
        data = json.dumps(body if body is not None else {}) if method == "POST" else None
        conn.request(method, path, data, {"Content-Type": "application/json"} if data else {})
        res = conn.getresponse()
        out = json.loads(res.read() or b"{}")
        conn.close()
        return res.status, out

    def get(self, path):
        return self.call("GET", "/api/v1/git/" + path)

    def post(self, path, body=None):
        return self.call("POST", "/api/v1/git/" + path, body)

    def files(self):
        return {f["path"]: f for f in self.get("status")[1]["files"]}


def write(proj, name, text="x\n"):
    path = os.path.join(proj, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


@pytest.fixture()
def made(tmp_path_factory):
    dirs, clients = [], []

    def make(init=True):
        d = os.path.realpath(str(tmp_path_factory.mktemp("gitapi-")))
        dirs.append(d)
        if init:
            sh(d, "init", "-q", "-b", "main")
        c = Client(d)
        clients.append(c)
        return c
    yield make
    for c in clients:
        c.srv.shutdown()
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)


@pytest.fixture()
def api(made):
    c = made()
    write(c.proj, "a.txt", "one\n")
    sh(c.proj, "add", "a.txt")
    sh(c.proj, "commit", "-q", "-m", "base")
    return c


def count(proj):
    return int(sh(proj, "rev-list", "--count", "HEAD"))


def test_status_reports_branch_branches_and_files(api):
    sh(api.proj, "branch", "other")
    write(api.proj, "a.txt", "two\n")
    write(api.proj, "new.txt")
    st = api.get("status")[1]
    assert st["branch"] == "main" and sorted(st["branches"]) == ["main", "other"]
    assert api.files()["a.txt"]["state"] == "modified" and api.files()["a.txt"]["staged"] is False
    assert api.files()["new.txt"]["state"] == "untracked"
    assert api.files()["a.txt"]["conflict"] is False
    os.remove(os.path.join(api.proj, "a.txt"))
    assert api.files()["a.txt"]["state"] == "deleted"


@pytest.mark.parametrize("first_commit", [False, True])
def test_stage_then_unstage_moves_the_file(made, first_commit):
    c = made()
    if first_commit:
        write(c.proj, "base.txt")
        sh(c.proj, "add", "base.txt")
        sh(c.proj, "commit", "-q", "-m", "base")
    write(c.proj, "f.txt")
    assert c.post("stage", {"paths": ["f.txt"]})[1]["files"][0]["staged"] is True
    assert c.files()["f.txt"]["staged"] is True
    code, out = c.post("unstage", {"paths": ["f.txt"]})
    assert code == 200 and c.files()["f.txt"]["staged"] is False


def test_commit_is_first_log_entry(api):
    write(api.proj, "b.txt")
    api.post("stage", {"paths": ["b.txt"]})
    code, out = api.post("commit", {"message": "add b"})
    assert code == 200 and out["ok"]
    first = api.get("log")[1]["commits"][0]
    assert first["subject"] == "add b" and first["date"] and len(first["parents"]) == 1
    assert first["hash"] == sh(api.proj, "rev-parse", "HEAD")


def test_log_covers_every_branch_with_refs_head_and_who(api):
    base = sh(api.proj, "rev-parse", "HEAD")
    api.post("branch", {"name": "decoupling"})
    write(api.proj, "c.txt")
    sh(api.proj, "add", "-A")
    sh(api.proj, "commit", "-q", "-m", "add C2",
       "--author=%s <%s>" % (view_git.AGENT_NAME, view_git.AGENT_EMAIL))
    sh(api.proj, "tag", "v0.1")
    main = [b for b in api.get("branches")[1]["branches"] if b != "decoupling"][0]
    api.post("checkout", {"name": main})
    commits = api.get("log")[1]["commits"]
    top = commits[0]
    assert top["subject"] == "add C2" and top["who"] == "ai" and top["head"] is False
    assert {"name": "decoupling", "kind": "branch"} in top["refs"]
    assert {"name": "v0.1", "kind": "tag"} in top["refs"]
    at = [c for c in commits if c["hash"] == base][0]
    assert at["head"] is True and at["who"] == "you"
    assert {"name": main, "kind": "branch"} in at["refs"]


def _at(h, m, s):
    from datetime import datetime, timezone
    return lambda: datetime(2026, 12, 1, h, m, s, tzinfo=timezone.utc)


def test_an_older_snapshot_of_the_agents_work_is_told_from_the_version_list(api):
    import file_history
    write(api.proj, "a.kicad_sch", "(kicad_sch)\n")
    write(api.proj, "b.kicad_sch", "(kicad_sch)\n")
    file_history.record_version(api.proj, "b.kicad_sch", "agent", now=_at(9, 59, 50))
    file_history.record_version(api.proj, "a.kicad_sch", "user", now=_at(9, 59, 55))
    sh(api.proj, "add", "-A")
    sh(api.proj, "commit", "-q", "-m", "auto: snapshot 2026-12-01T10:00:00", "--date=2026-12-01T10:00:00+00:00")
    write(api.proj, "a.kicad_sch", "(kicad_sch 2)\n")
    file_history.record_version(api.proj, "a.kicad_sch", "agent", now=_at(10, 59, 58))
    sh(api.proj, "add", "-A")
    sh(api.proj, "commit", "-q", "-m", "auto: snapshot 2026-12-01T11:00:00", "--date=2026-12-01T11:00:00+00:00")
    newer, older = api.get("log")[1]["commits"][:2]
    assert newer["who"] == "ai"          # a.kicad_sch: the agent wrote it last before 11:00
    assert older["who"] == "you"         # a.kicad_sch was the user's at 10:00, whatever b was


def test_a_snapshot_of_a_kicad_save_after_the_agents_version_is_not_the_agents(api):
    import file_history
    write(api.proj, "a.kicad_sch", "(kicad_sch)\n")
    file_history.record_version(api.proj, "a.kicad_sch", "agent", now=_at(9, 59, 50))
    write(api.proj, "a.kicad_sch", "(kicad_sch saved in kicad)\n")      # no version recorded
    sh(api.proj, "add", "-A")
    sh(api.proj, "commit", "-q", "-m", "auto: snapshot 2026-12-01T10:00:00", "--date=2026-12-01T10:00:00+00:00")
    assert api.get("log")[1]["commits"][0]["who"] == "you"


def test_agent_made_needs_the_file_to_still_be_the_agents_version(api):
    import file_history
    write(api.proj, "a.kicad_sch", "(kicad_sch)\n")
    file_history.record_version(api.proj, "a.kicad_sch", "agent")
    assert ev._agent_made(api.proj, "?? a.kicad_sch\n") is True
    write(api.proj, "a.kicad_sch", "(kicad_sch kicad)\n")
    assert ev._agent_made(api.proj, " M a.kicad_sch\n") is False


def test_restore_of_a_commit_keeps_the_current_file_and_fences_undo(api):
    import edit_session
    import file_history
    write(api.proj, "a.kicad_sch", "(kicad_sch one)\n")
    api.post("stage", {"paths": ["a.kicad_sch"]})
    first = api.post("commit", {"message": "one"})[1]["committed"]
    write(api.proj, "a.kicad_sch", "(kicad_sch saved in kicad)\n")      # uncommitted, in no version
    code, out = api.post("restore", {"rev": first})
    assert code == 200
    assert open(os.path.join(api.proj, "a.kicad_sch")).read() == "(kicad_sch one)\n"
    (kept,) = file_history.list_versions(api.proj, "a.kicad_sch")
    with open(file_history.version_path(api.proj, "a.kicad_sch", kept["timestamp"])) as fh:
        assert fh.read() == "(kicad_sch saved in kicad)\n"
    entries = edit_session.read_ledger(edit_session.ledger_path(api.proj))
    assert entries[-1]["barrier"] and entries[-1]["target"] == "a.kicad_sch"
    assert entries[edit_session.undo_target(entries)]["barrier"]     # Undo meets the barrier, not an older edit


def test_branch_from_a_commit_starts_there(api):
    base = sh(api.proj, "rev-parse", "HEAD")
    write(api.proj, "d.txt")
    api.post("stage", {"paths": ["d.txt"]})
    api.post("commit", {"message": "add d"})
    code, out = api.post("branch", {"name": "from-base", "from": base})
    assert code == 200 and out["branch"] == "from-base"
    assert sh(api.proj, "rev-parse", "HEAD") == base
    assert api.post("branch", {"name": "from-base", "from": base})[0] == 409
    assert api.post("branch", {"name": "x", "from": "nope; rm"})[0] == 400


def test_restore_brings_a_commits_files_back_without_committing(api):
    write(api.proj, "e.txt", "one")
    api.post("stage", {"paths": ["e.txt"]})
    first = api.post("commit", {"message": "e one"})[1]["committed"]
    write(api.proj, "e.txt", "two")
    api.post("stage", {"paths": ["e.txt"]})
    head = api.post("commit", {"message": "e two"})[1]["committed"]
    code, out = api.post("restore", {"rev": first})
    assert code == 200 and out["restored"] == ["e.txt"]
    assert open(os.path.join(api.proj, "e.txt")).read() == "one"
    assert sh(api.proj, "rev-parse", "HEAD") == head
    assert [f["path"] for f in out["files"]] == ["e.txt"]


@pytest.mark.parametrize("message", ["msg", "", "   "])
def test_commit_refused_without_staged_file_or_message(api, message):
    before = count(api.proj)
    write(api.proj, "b.txt")
    if message == "msg":
        pass                                         # nothing staged
    else:
        api.post("stage", {"paths": ["b.txt"]})
    code, out = api.post("commit", {"message": message})
    assert 400 <= code < 500 and out["ok"] is False and out["reason"]
    assert count(api.proj) == before


def test_branch_and_checkout_change_the_reported_branch(api):
    assert api.post("branch", {"name": "feature/x"})[0] == 200
    assert api.get("status")[1]["branch"] == "feature/x"
    assert api.post("checkout", {"name": "main"})[0] == 200
    assert api.get("status")[1]["branch"] == "main"


@pytest.mark.parametrize("name", ["-x", "--detach", "a b", "a..b", "x~1", "", None, "a:b"])
@pytest.mark.parametrize("route", ["branch", "checkout", "merge"])
def test_bad_branch_names_are_400_and_start_no_git(api, monkeypatch, name, route):
    calls = []
    monkeypatch.setattr(view_git.subprocess, "run", lambda *a, **k: calls.append(a))
    code, out = api.post(route, {"name": name})
    assert code == 400 and out["ok"] is False
    assert calls == []


def test_merge_without_conflict_brings_changes(api):
    sh(api.proj, "checkout", "-q", "-b", "side")
    write(api.proj, "side.txt", "s\n")
    sh(api.proj, "add", "side.txt")
    sh(api.proj, "commit", "-q", "-m", "side")
    sh(api.proj, "checkout", "-q", "main")
    code, out = api.post("merge", {"name": "side"})
    assert code == 200 and out["ok"] and out["conflicts"] == []
    assert os.path.isfile(os.path.join(api.proj, "side.txt"))


def test_merge_conflict_lists_files_and_leaves_markers(api):
    sh(api.proj, "checkout", "-q", "-b", "side")
    write(api.proj, "a.txt", "side\n")
    write(api.proj, "ok.txt", "ok\n")
    sh(api.proj, "add", ".")
    sh(api.proj, "commit", "-q", "-m", "side")
    sh(api.proj, "checkout", "-q", "main")
    write(api.proj, "a.txt", "main\n")
    sh(api.proj, "commit", "-q", "-am", "main")
    head = sh(api.proj, "rev-parse", "HEAD")
    code, out = api.post("merge", {"name": "side"})
    assert out["conflicts"] == ["a.txt"]
    conflicted = [p for p, f in api.files().items() if f["state"] == "conflict"]
    assert conflicted == ["a.txt"] and api.files()["a.txt"]["conflict"] is True
    assert "<<<<<<<" in open(os.path.join(api.proj, "a.txt")).read()
    assert sh(api.proj, "rev-parse", "HEAD") == head
    assert len(sh(api.proj, "rev-list", "--parents", "-n1", "HEAD").split()) == 2   # one parent


def test_autocommit_leaves_a_conflicted_merge_alone(api):
    sh(api.proj, "checkout", "-q", "-b", "side")
    write(api.proj, "a.txt", "side\n")
    sh(api.proj, "commit", "-q", "-am", "side")
    sh(api.proj, "checkout", "-q", "main")
    write(api.proj, "a.txt", "main\n")
    sh(api.proj, "commit", "-q", "-am", "main")
    assert api.post("merge", {"name": "side"})[1]["conflicts"] == ["a.txt"]
    count = sh(api.proj, "rev-list", "--count", "--all")
    ev.git_autocommit(api.proj)
    assert sh(api.proj, "rev-list", "--count", "--all") == count
    assert os.path.exists(os.path.join(api.proj, ".git", "MERGE_HEAD"))
    assert api.files()["a.txt"]["state"] == "conflict"
    assert "<<<<<<<" in open(os.path.join(api.proj, "a.txt")).read()
    sh(api.proj, "merge", "--abort")
    write(api.proj, "a.txt", "changed\n")
    ev.git_autocommit(api.proj)
    assert sh(api.proj, "status", "--porcelain") == ""
    assert sh(api.proj, "log", "-1", "--format=%s").startswith("auto: snapshot")


def test_not_a_repository_then_init(made):
    c = made(init=False)
    code, st = c.get("status")
    assert code == 200 and st["repo"] is False and not st.get("nested")
    assert c.post("init")[0] == 200
    assert c.get("status")[1]["repo"] is True
    assert os.path.isdir(os.path.join(c.proj, ".git"))


def test_init_does_not_snapshot_the_project(made):
    c = made(init=False)
    write(c.proj, "a.txt", "x\n")
    assert c.post("init")[0] == 200
    ev.git_autocommit(c.proj)
    assert c.get("status")[1]["auto"] is False
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=c.proj,
                          capture_output=True).returncode != 0


def test_init_after_answer_no_does_not_snapshot(made):
    c = made(init=False)
    write(c.proj, "a.txt", "x\n")
    assert c.post("answer", {"answer": "no"})[0] == 200
    assert c.post("init")[0] == 200
    ev.git_autocommit(c.proj)
    assert c.get("status")[1]["auto"] is False
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=c.proj,
                          capture_output=True).returncode != 0


def test_inside_an_outer_work_tree_status_reports_it_and_writes_are_refused(made, monkeypatch):
    outer = made()
    write(outer.proj, "o.txt")
    sh(outer.proj, "add", "o.txt")
    sh(outer.proj, "commit", "-q", "-m", "o")
    inner = os.path.join(outer.proj, "proj")
    write(inner, "f.txt")
    c = Client(inner)
    snap = lambda: (sh(outer.proj, "rev-parse", "HEAD"), sh(outer.proj, "branch"),
                    sh(outer.proj, "status", "--porcelain=v1", "-uall"),
                    sh(outer.proj, "ls-files", "--stage"))
    before = snap()
    real, calls = view_git.subprocess.run, []

    def record(cmd, **kw):
        if kw.get("cwd") == inner:               # the test's own helper calls are not the wrapper's
            calls.append(cmd)
        return real(cmd, **kw)
    monkeypatch.setattr(view_git.subprocess, "run", record)
    code, st = c.get("status")
    assert code == 200 and st["nested"] is True and st["repo"] is False
    for route, body in (("stage", {"paths": ["f.txt"]}), ("unstage", {"paths": ["f.txt"]}),
                        ("commit", {"message": "m"}), ("branch", {"name": "nb"}),
                        ("checkout", {"name": "main"}), ("merge", {"name": "main"})):
        code, out = c.post(route, body)
        assert 400 <= code < 500 and out["ok"] is False, route
    code, out = c.post("init")
    assert code == 409 and "larger repository" in out["reason"], (code, out)
    for route in ("log", "branches", "diff?rev=HEAD&file=x.kicad_sch"):
        code, out = c.get(route)
        assert (code == 409 and out["ok"] is False) if route.startswith("diff") else code == 200, route
    assert not os.path.exists(os.path.join(inner, ".git"))
    assert snap() == before
    assert calls and all("rev-parse" in cmd and "--show-toplevel" in cmd for cmd in calls), calls
    c.srv.shutdown()


def test_failing_git_command_is_409_and_status_still_served(api):
    sh(api.proj, "checkout", "-q", "-b", "side")
    write(api.proj, "a.txt", "side\n")
    sh(api.proj, "commit", "-q", "-am", "side")
    sh(api.proj, "checkout", "-q", "main")
    write(api.proj, "a.txt", "dirty\n")
    code, out = api.post("checkout", {"name": "side"})
    assert code in (409, 422) and out["ok"] is False and "overwritten" in out["reason"]
    assert api.get("status")[0] == 200


@pytest.mark.parametrize("route", ["stage", "unstage"])
@pytest.mark.parametrize("bad", ["/etc/passwd", "../x", "a/../../x", "-f", "link/f.txt", "linkfile"])
def test_unsafe_file_arguments_are_400_and_start_no_git(api, tmp_path, monkeypatch, route, bad):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f.txt").write_text("x")
    os.symlink(outside, os.path.join(api.proj, "link"))
    os.symlink(outside / "f.txt", os.path.join(api.proj, "linkfile"))
    calls = []
    monkeypatch.setattr(view_git.subprocess, "run", lambda *a, **k: calls.append(a))
    code, out = api.post(route, {"paths": [bad]})
    assert code == 400 and out["ok"] is False
    assert calls == []


def test_every_subprocess_call_uses_project_cwd_and_an_allowed_subcommand(made, monkeypatch):
    calls = []
    real = view_git.subprocess.run

    def record(cmd, **kw):
        calls.append((cmd, kw.get("cwd")))
        return real(cmd, **kw)
    c = made(init=False)
    monkeypatch.setattr(view_git.subprocess, "run", record)
    write(c.proj, "a.txt")
    ok = lambda r: (r[0] == 200 and r[1]["ok"]) or pytest.fail(repr(r))
    ok(c.post("init"))
    main = c.get("status")[1]["branch"]
    ok(c.post("stage", {"paths": ["a.txt"]}))
    ok(c.post("unstage", {"paths": ["a.txt"]}))
    ok(c.post("stage", {"paths": ["a.txt"]}))
    ok(c.post("commit", {"message": "m"}))
    ok(c.get("log"))
    ok(c.post("branch", {"name": "b"}))
    write(c.proj, "b.txt")
    ok(c.post("stage", {"paths": ["b.txt"]}))
    ok(c.post("commit", {"message": "m2"}))
    ok(c.post("checkout", {"name": main}))
    ok(c.post("merge", {"name": "b"}))
    ok(c.get("status"))
    subs = set()
    for cmd, _ in calls:
        rest = cmd[1:]
        while rest[0] == "-c":
            rest = rest[2:]
        subs.add(rest[0])
    assert {"checkout", "merge"} <= subs
    assert calls
    for cmd, cwd in calls:
        assert cwd == c.proj, cmd
        rest = cmd[1:]
        while rest[0] == "-c":
            rest = rest[2:]
        assert rest[0] in ALLOWED, cmd
    with pytest.raises(view_git.GitError):
        view_git._git(c.proj, ["clone", "x", "y"])
    with pytest.raises(view_git.GitError):
        view_git._git(c.proj, ["rm", "a.txt"])


def test_auto_switch_persists_and_stays_out_of_status(made):
    c = made()                                       # a repository Netloom did not create
    write(c.proj, "a.txt")
    assert c.get("status")[1]["auto"] is True
    assert c.post("auto", {"on": False})[1]["auto"] is False
    assert json.load(open(os.path.join(c.proj, ".netloom", "git.json")))["auto"] is False
    assert c.get("status")[1]["auto"] is False
    assert list(c.files()) == ["a.txt"]
    assert c.post("auto", {"on": True})[1]["auto"] is True
    assert c.post("auto", {"on": "no"})[0] == 400


def test_autocommit_respects_the_switch(made):
    c = made()
    write(c.proj, "a.txt")
    view_git.set_auto(c.proj, False)
    ev.git_autocommit(c.proj)
    assert sh(c.proj, "status", "--porcelain", "--", "a.txt").startswith("??")
    view_git.set_auto(c.proj, True)
    ev.git_autocommit(c.proj)
    assert sh(c.proj, "status", "--porcelain", "--", "a.txt") == ""
    write(c.proj, "b.txt")
    os.remove(os.path.join(c.proj, ".netloom", "git.json"))     # never set
    ev.git_autocommit(c.proj)
    assert sh(c.proj, "status", "--porcelain", "--", "b.txt") == ""


# ---- the version-history question (no .git without a stored "yes") ---------- #

def _no_git(c):
    return not os.path.exists(os.path.join(c.proj, ".git"))


def test_status_asks_only_when_nothing_is_decided(made):
    c = made(init=False)
    assert c.get("status")[1]["ask"] is True
    assert c.post("answer", {"answer": "no"})[0] == 200
    st = c.get("status")[1]
    assert st["ask"] is False and st["versions"] == "no"
    r = made()                                   # its own repository, no answer key
    assert r.get("status")[1]["ask"] is False
    assert not os.path.exists(os.path.join(r.proj, ".netloom", "git.json"))


def test_answer_no_creates_nothing_and_keeps_auto(made):
    c = made(init=False)
    write(c.proj, "a.txt")
    assert c.post("answer", {"answer": "no"})[0] == 200
    ev.git_autocommit(c.proj)
    ev.git_autocommit(c.proj)
    assert _no_git(c)
    st = c.get("status")[1]
    assert st["repo"] is False and st["auto"] is True and st["ask"] is False


def test_answer_yes_creates_repo_excluded_and_snapshots(made):
    c = made(init=False)
    write(c.proj, "a.txt")
    write(c.proj, ".netloom/x.json", "{}")
    code, st = c.post("answer", {"answer": "yes"})
    assert code == 200 and st["repo"] is True and st["ask"] is False
    assert ".netloom/" in open(os.path.join(c.proj, ".git", "info", "exclude")).read()
    ev.git_autocommit(c.proj)
    assert sh(c.proj, "log", "-1", "--format=%s").startswith("auto: snapshot")
    assert "a.txt" in sh(c.proj, "ls-files")
    assert ".netloom" not in sh(c.proj, "ls-files")
    assert ".netloom" not in sh(c.proj, "status", "--porcelain")


def test_kicad_lock_files_never_make_a_snapshot(made):
    """kicad-cli writes ~<name>.lck during a render and removes it again."""
    c = made(init=False)
    write(c.proj, "a.txt")
    c.post("answer", {"answer": "yes"})
    ev.git_autocommit(c.proj)
    head = sh(c.proj, "rev-parse", "HEAD")
    write(c.proj, "~a.kicad_pro.lck", "{}")
    ev.git_autocommit(c.proj)
    assert sh(c.proj, "rev-parse", "HEAD") == head
    assert ".lck" not in sh(c.proj, "ls-files")


def test_bad_answer_is_rejected(made):
    c = made(init=False)
    code, _ = c.post("answer", {"answer": "maybe"})
    assert 400 <= code < 500 and _no_git(c)


def test_switch_on_creates_repo_and_records_yes(made):
    c = made(init=False)
    write(c.proj, "a.txt")
    code, st = c.post("auto", {"on": True})
    assert code == 200 and st["repo"] is True and st["ask"] is False
    assert view_git.versions_answer(c.proj) == "yes"
    ev.git_autocommit(c.proj)
    assert sh(c.proj, "log", "-1", "--format=%s").startswith("auto: snapshot")
    c.post("auto", {"on": False})
    write(c.proj, "b.txt")
    n = sh(c.proj, "rev-list", "--count", "HEAD")
    ev.git_autocommit(c.proj)
    assert sh(c.proj, "rev-list", "--count", "HEAD") == n
    assert view_git.versions_answer(c.proj) == "yes"       # the merge kept the answer


def test_switch_off_without_repo_is_a_no(made):
    c = made(init=False)
    c.post("auto", {"on": False})
    assert _no_git(c) and view_git.versions_answer(c.proj) == "no"
    assert c.get("status")[1]["ask"] is False


def test_existing_repo_without_answer_keeps_snapshotting(api):
    write(api.proj, "n.txt")
    ev.git_autocommit(api.proj)
    assert sh(api.proj, "log", "-1", "--format=%s").startswith("auto: snapshot")


def test_nested_project_never_gets_a_git_or_a_question(made):
    outer = made()
    inner = os.path.join(outer.proj, "sub")
    os.makedirs(inner)
    c = Client(inner)
    st = c.get("status")[1]
    assert st["nested"] is True and st["ask"] is False
    assert c.post("answer", {"answer": "yes"})[0] == 409
    c.post("auto", {"on": True})
    ev.git_autocommit(inner)
    assert not os.path.exists(os.path.join(inner, ".git"))
    assert c.get("status")[1]["ask"] is False
    c.srv.shutdown()


def test_legacy_project_new_creates_no_git(made, monkeypatch):
    c = made(init=False)
    monkeypatch.setattr(ev, "chat_send", lambda *a, **k: None)
    c.srv.RequestHandlerClass.keywords["viewer"]._done = threading.Event()
    code, out = c.call("POST", "/project/new", {"name": "fresh-proj"})
    assert code == 200, out
    target = os.path.join(os.path.dirname(c.proj), "fresh-proj")
    try:
        assert os.path.isdir(target)
        assert not os.path.exists(os.path.join(target, ".git"))
    finally:
        shutil.rmtree(target, ignore_errors=True)

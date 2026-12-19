"""Remotes, fetch, incoming and push of the git panel (view_git.py) against a
temporary local bare repository: no network."""

import os
import shutil
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import view_git  # noqa: E402
from test_view_git import Client, identity, sh  # noqa: E402,F401

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def commit_file(cwd, name, text, msg="c"):
    path = os.path.join(cwd, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    sh(cwd, "add", "--", name)
    sh(cwd, "commit", "-q", "-m", msg)


@pytest.fixture
def repo(tmp_path):
    """(client, project folder, bare repository, second clone); main is pushed with its upstream."""
    bare = str(tmp_path / "remote.git")
    sh(str(tmp_path), "init", "-q", "--bare", "-b", "main", bare)
    proj = str(tmp_path / "proj")
    sh(str(tmp_path), "init", "-q", "-b", "main", proj)
    commit_file(proj, "a.txt", "one\n")
    sh(proj, "remote", "add", "origin", bare)
    sh(proj, "push", "-q", "-u", "origin", "main")
    other = str(tmp_path / "other")
    sh(str(tmp_path), "clone", "-q", bare, other)
    return Client(proj), proj, bare, other


def bare_ref(bare, ref):
    return subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=bare,
                          capture_output=True, text=True).stdout.strip()


def test_remotes_lists_names_and_the_one_in_use(repo):
    c, proj, bare, _ = repo
    sh(proj, "remote", "add", "second", bare)
    code, out = c.get("remotes")
    assert code == 200 and out["remotes"] == ["origin", "second"] and out["current"] == "origin"
    sh(proj, "fetch", "-q", "second")
    sh(proj, "branch", "--set-upstream-to=second/main")
    assert c.get("remotes")[1]["current"] == "second"


def test_remotes_falls_back_to_origin_then_none(repo):
    c, proj, bare, _ = repo
    sh(proj, "branch", "--unset-upstream")
    assert c.get("remotes")[1]["current"] == "origin"
    sh(proj, "remote", "rename", "origin", "elsewhere")
    assert c.get("remotes")[1] == {"ok": True, "remotes": ["elsewhere"], "current": ""}
    sh(proj, "remote", "remove", "elsewhere")
    assert c.get("remotes")[1]["remotes"] == []


def test_fetch_updates_tracking_refs_only(repo):
    c, proj, bare, other = repo
    commit_file(other, "a.txt", "two\n")
    sh(other, "push", "-q")
    before = open(os.path.join(proj, "a.txt"), "rb").read()
    head = sh(proj, "rev-parse", "HEAD")
    assert c.post("fetch")[0] == 200
    assert open(os.path.join(proj, "a.txt"), "rb").read() == before
    assert sh(proj, "rev-parse", "HEAD") == head
    st = c.get("status")[1]
    assert st["behind"] == 1 and st["ahead"] == 0
    assert c.post("fetch", {"remote": "origin"})[0] == 200


@pytest.mark.parametrize("bad", ["nope", "--upload-pack=x", "-v", 3])
def test_fetch_and_push_refuse_a_remote_that_is_not_configured(repo, bad):
    c, *_ = repo
    for route in ("fetch", "push"):
        code, out = c.post(route, {"remote": bad})
        assert code >= 400 and not out["ok"]


def test_incoming_lists_changed_files(repo):
    c, proj, bare, other = repo
    commit_file(other, "a.txt", "two\n")
    commit_file(other, "sub/b.kicad_sch", "x\n")
    commit_file(other, ".netloom/state.json", "{}\n")
    sh(other, "push", "-q")
    c.post("fetch")
    code, out = c.get("incoming")
    assert code == 200
    assert out["upstream"] == "origin/main" and out["sha"] == sh(other, "rev-parse", "HEAD")
    assert (out["ahead"], out["behind"]) == (0, 3)
    assert {(f["path"], f["state"]) for f in out["files"]} == {
        ("a.txt", "modified"), ("sub/b.kicad_sch", "added")}


def test_incoming_without_upstream_is_empty(repo):
    c, proj, *_ = repo
    sh(proj, "branch", "--unset-upstream")
    code, out = c.get("incoming")
    assert code == 200 and out["files"] == [] and out["sha"] == ""


def test_push_updates_the_bare_branch(repo):
    c, proj, bare, _ = repo
    commit_file(proj, "a.txt", "local\n")
    assert c.get("status")[1]["ahead"] == 1
    code, out = c.post("push")
    assert code == 200 and out["ahead"] == 0
    assert bare_ref(bare, "refs/heads/main") == sh(proj, "rev-parse", "HEAD")


def test_push_sets_the_upstream_of_a_new_branch(repo):
    c, proj, bare, _ = repo
    sh(proj, "checkout", "-q", "-b", "feature/x")
    commit_file(proj, "f.txt", "f\n")
    assert c.get("status")[1]["upstream"] == ""
    code, out = c.post("push")
    assert code == 200
    assert (out["upstream"], out["ahead"], out["behind"]) == ("origin/feature/x", 0, 0)
    assert bare_ref(bare, "refs/heads/feature/x") == sh(proj, "rev-parse", "HEAD")


def test_push_to_an_explicit_remote(repo):
    c, proj, bare, _ = repo
    second = bare + "2"
    sh(os.path.dirname(bare), "init", "-q", "--bare", "-b", "main", second)
    sh(proj, "remote", "add", "second", second)
    assert c.post("push", {"remote": "second"})[0] == 200
    assert bare_ref(second, "refs/heads/main") == sh(proj, "rev-parse", "HEAD")


def test_rejected_push_has_gits_message_and_a_fetch_hint(repo):
    c, proj, bare, other = repo
    commit_file(other, "o.txt", "o\n")
    sh(other, "push", "-q")
    theirs = bare_ref(bare, "refs/heads/main")
    commit_file(proj, "p.txt", "p\n")
    code, out = c.post("push")
    assert code >= 400 and not out["ok"]
    assert "rejected" in out["reason"] and "Fetch" in out["reason"]
    assert bare_ref(bare, "refs/heads/main") == theirs


class Recorder:
    """Wraps subprocess.run as view_git sees it: records command, environment, timeout."""

    def __init__(self, monkeypatch):
        self.calls = []
        real = subprocess.run

        def run(cmd, *a, **kw):
            self.calls.append((list(cmd), kw))
            return real(cmd, *a, **kw)
        monkeypatch.setattr(view_git.subprocess, "run", run)

    def sub(self, name):
        out = []
        for cmd, kw in self.calls:
            if "protocol.ext.allow=never" not in cmd:      # the test's own git calls
                continue
            rest = cmd[1:]
            while rest[0] == "-c":
                rest = rest[2:]
            if rest[0] == name:
                out.append((cmd, kw))
        return out


def test_push_never_forces_even_for_a_plus_branch(repo, monkeypatch):
    c, proj, bare, other = repo
    rec = Recorder(monkeypatch)
    sh(proj, "checkout", "-q", "-b", "+main")
    commit_file(proj, "m.txt", "m\n")
    assert c.post("push")[0] == 200
    assert bare_ref(bare, "refs/heads/+main") == sh(proj, "rev-parse", "HEAD")
    # the remote's +main moves on; a later push of +main is rejected and changes nothing
    sh(other, "fetch", "-q", "origin", "refs/heads/+main:refs/heads/plusmain")
    sh(other, "checkout", "-q", "plusmain")
    commit_file(other, "theirs.txt", "t\n")
    sh(other, "push", "-q", "origin", "refs/heads/plusmain:refs/heads/+main")
    theirs = bare_ref(bare, "refs/heads/+main")
    commit_file(proj, "mine.txt", "m\n")
    code, out = c.post("push")
    assert code >= 400 and "Fetch" in out["reason"]
    assert bare_ref(bare, "refs/heads/+main") == theirs
    pushes = rec.sub("push")
    assert len(pushes) == 2
    for cmd, _ in pushes:
        assert "refs/heads/+main:refs/heads/+main" in cmd
        for arg in cmd:
            assert not arg.startswith("+")
            assert arg not in ("-f", "--force", "--force-with-lease") and "--force" not in arg


def test_network_commands_run_without_prompts_and_with_a_timeout(repo, monkeypatch):
    c, proj, *_ = repo
    rec = Recorder(monkeypatch)
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -i mykey")
    commit_file(proj, "z.txt", "z\n")
    assert c.post("fetch")[0] == 200 and c.post("push")[0] == 200
    for name in ("fetch", "push"):
        (cmd, kw), = rec.sub(name)
        env = kw["env"]
        assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GCM_INTERACTIVE"] == "never"
        assert "BatchMode=yes" in env["GIT_SSH_COMMAND"] and "-i mykey" in env["GIT_SSH_COMMAND"]
        assert kw["stdin"] == subprocess.DEVNULL
        assert kw["timeout"] == view_git.CLONE_TIMEOUT
        assert cmd[0] == "git" and not kw.get("shell")


def test_ssh_command_defaults_to_batch_mode(repo, monkeypatch):
    c, *_ = repo
    rec = Recorder(monkeypatch)
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    c.post("fetch")
    (cmd, kw), = rec.sub("fetch")
    assert "BatchMode=yes" in kw["env"]["GIT_SSH_COMMAND"]


def test_unreachable_remote_fails_fast_with_gits_message(repo):
    c, proj, *_ = repo
    sh(proj, "remote", "add", "dead", "https://127.0.0.1:9/x.git")
    start = time.time()
    code, out = c.post("fetch", {"remote": "dead"})
    assert code >= 400 and not out["ok"] and out["reason"]
    assert time.time() - start < view_git.CLONE_TIMEOUT / 4


def test_no_remote_configured(repo):
    c, proj, *_ = repo
    sh(proj, "remote", "remove", "origin")
    for route in ("fetch", "push"):
        code, out = c.post(route)
        assert code >= 400 and out["reason"] == "No remote configured"
    assert c.get("incoming")[1]["files"] == []


def test_only_the_needed_subcommands_are_added():
    for sub in ("fetch", "push", "remote", "diff", "for-each-ref"):
        assert sub in view_git.ALLOWED
    for sub in ("pull", "clone", "rm", "config", "gc"):
        assert sub not in view_git.ALLOWED


def test_pull_merges_the_upstream_head(repo):
    c, proj, bare, other = repo
    commit_file(other, "a.txt", "two\n")
    sh(other, "push", "-q")
    c.post("fetch")
    sha = c.get("incoming")[1]["sha"]
    code, out = c.post("pull", {"sha": sha})
    assert code == 200 and out["merged"] is True and out["conflicts"] == []
    assert open(os.path.join(proj, "a.txt")).read() == "two\n"
    assert sh(proj, "rev-parse", "HEAD") == sha and out["behind"] == 0
    assert c.get("status")[1]["behind"] == 0


def test_pull_of_an_older_reviewed_sha_leaves_the_newer_commit_out(repo):
    c, proj, bare, other = repo
    commit_file(other, "a.txt", "two\n")
    reviewed = sh(other, "rev-parse", "HEAD")
    sh(other, "push", "-q")
    c.post("fetch")
    commit_file(other, "b.txt", "newer\n")
    sh(other, "push", "-q")
    c.post("fetch")
    code, out = c.post("pull", {"sha": reviewed})
    assert code == 200 and out["merged"] is True
    assert sh(proj, "rev-parse", "HEAD") == reviewed
    assert not os.path.exists(os.path.join(proj, "b.txt"))
    assert c.get("status")[1]["behind"] == 1


@pytest.mark.parametrize("kind", ["local", "unknown", "malformed", "missing", "option"])
def test_pull_refuses_a_sha_that_is_not_the_upstream_or_its_ancestor(repo, kind):
    c, proj, bare, other = repo
    commit_file(other, "a.txt", "two\n")
    sh(other, "push", "-q")
    c.post("fetch")
    commit_file(proj, "local.txt", "l\n")
    head = sh(proj, "rev-parse", "HEAD")
    sha = {"local": head, "unknown": "1234567890abcdef1234567890abcdef12345678",
           "malformed": "not a sha; rm -rf", "missing": None, "option": "--abort"}[kind]
    body = {} if sha is None else {"sha": sha}
    code, out = c.post("pull", body)
    assert 400 <= code < 500 and not out["ok"]
    assert sh(proj, "rev-parse", "HEAD") == head
    assert not os.path.exists(os.path.join(proj, "a.txt")) or open(os.path.join(proj, "a.txt")).read() == "one\n"


def test_pull_does_not_run_git_merge_for_a_malformed_sha(repo, monkeypatch):
    c, *_ = repo
    rec = Recorder(monkeypatch)
    assert c.post("pull", {"sha": "zz"})[0] >= 400
    assert rec.sub("merge") == []


@pytest.mark.parametrize("ext", ["kicad_sch", "kicad_pcb"])
def test_pull_kicad_conflict_keeps_both_sides_and_can_abort(repo, ext):
    c, proj, bare, other = repo
    name = "d." + ext
    commit_file(proj, name, "base\n")
    sh(proj, "push", "-q")
    sh(other, "pull", "-q")
    commit_file(other, name, "remote\n")
    sh(other, "push", "-q")
    commit_file(proj, name, "local\n")
    local = sh(proj, "rev-parse", "HEAD")
    c.post("fetch")
    sha = c.get("incoming")[1]["sha"]
    code, out = c.post("pull", {"sha": sha})
    assert code == 200 and out["merged"] is False and out["conflicts"] == [name]
    assert "KiCad files are not merged automatically" in out["note"]
    assert sh(proj, "show", ":2:" + name) == "local" and sh(proj, "show", ":3:" + name) == "remote"
    assert sh(proj, "rev-parse", "MERGE_HEAD") == sha and sh(proj, "rev-parse", "HEAD") == local
    assert c.post("merge", {"abort": True})[0] == 200
    assert open(os.path.join(proj, name)).read() == "local\n"


def test_pull_needs_a_remote_and_an_upstream(repo):
    c, proj, *_ = repo
    sha = sh(proj, "rev-parse", "HEAD")
    sh(proj, "branch", "--unset-upstream")
    code, out = c.post("pull", {"sha": sha})
    assert code >= 400 and not out["ok"]
    sh(proj, "remote", "remove", "origin")
    code, out = c.post("pull", {"sha": sha})
    assert code >= 400 and out["reason"] == "No remote configured"

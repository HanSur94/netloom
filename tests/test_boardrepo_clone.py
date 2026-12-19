"""boardrepo.clone: a BoardRepo board becomes a new git-backed folder (fake BoardRepo MCP
server behind the opener, no network)."""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import boardrepo  # noqa: E402
import boardrepo_mcp  # noqa: E402
import netloom  # noqa: E402
import settings_store  # noqa: E402
from test_boardrepo_preview import GOOD_FILES, URL, FakeOpener, public  # noqa: E402


@pytest.fixture
def parent(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": True})
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))       # the default cache root
    monkeypatch.delenv(boardrepo.TOKEN_ENV, raising=False)
    p = tmp_path / "roots"
    p.mkdir()
    return str(p)


def clone(parent, opener=None, url=URL):
    opener = opener or FakeOpener()
    return boardrepo.clone(url, parent, opener=opener, resolver=public), opener


def git(folder, *args):
    return subprocess.run(["git"] + list(args), cwd=folder, capture_output=True, text=True,
                          check=True).stdout


def log(folder):
    return git(folder, "log", "--reverse", "--format=%H").split()


def files_of(folder, rev):
    return git(folder, "ls-tree", "-r", "--name-only", rev).split("\n")[:-1]


def blob(folder, rev, path):
    return subprocess.run(["git", "show", "%s:%s" % (rev, path)], cwd=folder,
                          capture_output=True, check=True).stdout


def test_clone_creates_named_folder_with_three_commits(parent):
    out, _ = clone(parent)
    assert out["ok"], out
    folder = out["data"]["path"]
    assert os.path.dirname(folder) == parent and os.path.basename(folder) == "blinker"
    assert len(log(folder)) == 3
    assert out["data"]["title_block"] == "added"


def test_name_is_sanitised():
    name = boardrepo._folder_name({"name": "../Evil: name?*"}, "slug")
    assert name and not set(name) & set('/\\:*?"<>|') and not name.startswith(".")
    assert boardrepo._folder_name({"name": "..."}, "slug") == "slug"


def test_first_commit_has_exactly_the_downloaded_bytes(parent):
    files = dict(GOOD_FILES)
    files["crlf.kicad_sym"] = b"a\r\nb\r\n"
    files["sub/deep.kicad_mod"] = b"deep"
    out, _ = clone(parent, FakeOpener(files=files))
    assert out["ok"], out
    folder = out["data"]["path"]
    first = log(folder)[0]
    kicad = {k: v for k, v in files.items() if k != "notes.txt"}       # KiCad files only
    assert sorted(files_of(folder, first)) == sorted(kicad)
    for name, data in kicad.items():
        assert blob(folder, first, name) == data
    msg = git(folder, "log", "-1", "--format=%B", first)
    assert URL in msg and "1.2" in msg


def test_second_commit_is_metadata_only(parent):
    out, _ = clone(parent)
    folder = out["data"]["path"]
    second = log(folder)[1]
    assert git(folder, "diff-tree", "--no-commit-id", "--name-status", "-r", second).split() == \
        ["A", "boardrepo.json"]
    meta = json.loads(blob(folder, second, "boardrepo.json"))
    assert meta["source_url"] == URL and meta["version"] == "1.2"
    assert meta["author"] == "ann" and meta["license"] == "MIT"


SCH_TB = ('(kicad_sch (version 20231120) (generator "x")\n'
          '\t(paper "A4")\n'
          '\t(title_block\n\t\t(title "T (comment 1 fake)")\n'
          '\t\t(comment 1 "one")\n\t\t(comment 3 "three")\n\t)\n\t(lib_symbols)\n)\n')


def tb_files(sch):
    files = dict(GOOD_FILES)
    files["blinker.kicad_sch"] = sch.encode()
    return files


def test_third_commit_changes_only_root_schematic(parent):
    out, _ = clone(parent)          # the fixture schematic has no title block yet
    folder = out["data"]["path"]
    first, _, third = log(folder)
    assert git(folder, "diff-tree", "--no-commit-id", "--name-only", "-r", third).split() == \
        ["blinker.kicad_sch"]
    old = blob(folder, first, "blinker.kicad_sch").decode()
    new = blob(folder, third, "blinker.kicad_sch").decode()
    assert "(title_block" in new and "License: MIT" in new and "Author: ann" in new
    assert "(comment 1 " in new
    import re
    assert re.sub(r"\s*\(title_block.*?\n\t\)", "", new, count=1, flags=re.S).split() == old.split()


def test_comment_goes_into_first_unused_slot(parent):
    out, _ = clone(parent, FakeOpener(files=tb_files(SCH_TB)))
    folder = out["data"]["path"]
    new = blob(folder, log(folder)[2], "blinker.kicad_sch").decode()
    assert '(comment 1 "one")' in new and '(comment 3 "three")' in new
    assert '(title "T (comment 1 fake)")' in new
    assert '(comment 2 "License: MIT, Author: ann' in new
    start = new.index("\n\t\t(comment 2")
    end = new.index("\n", start + 1)
    assert new[:start] + new[end:] == SCH_TB


def test_all_slots_used_skips_third_commit(parent):
    sch = SCH_TB.replace('(comment 3 "three")',
                         '(comment 2 "t")\n\t\t(comment 3 "three")\n\t\t(comment 4 "f")')
    out, _ = clone(parent, FakeOpener(files=tb_files(sch)))
    assert out["ok"] and len(log(out["data"]["path"])) == 2
    assert out["data"]["title_block"] == "skipped"


def test_no_schematic_skips_third_commit(parent):
    files = {"a.kicad_pcb": GOOD_FILES["blinker.kicad_pcb"]}
    out, _ = clone(parent, FakeOpener(files=files))
    assert out["ok"] and len(log(out["data"]["path"])) == 2


def test_no_identity_needed_and_fallback_identity(parent):
    out, _ = clone(parent)
    folder = out["data"]["path"]
    for rev in log(folder):
        assert git(folder, "log", "-1", "--format=%an <%ae>|%cn <%ce>", rev).strip() == \
            "netloom <netloom@local>|netloom <netloom@local>"


def test_no_local_state_and_autocommit_continues_history(parent):
    out, _ = clone(parent)
    folder = out["data"]["path"]
    assert not any(f.startswith(".netloom") for f in files_of(folder, "HEAD"))
    third = log(folder)[2]
    with open(os.path.join(folder, "notes.txt"), "w") as f:
        f.write("edited")
    netloom.git_autocommit(folder)
    commits = log(folder)
    assert len(commits) == 4
    assert git(folder, "rev-parse", commits[3] + "^").strip() == third


def test_existing_name_is_never_touched(parent):
    taken = os.path.join(parent, "blinker")
    os.makedirs(taken)
    with open(os.path.join(taken, "mine.txt"), "wb") as f:
        f.write(b"keep")
    out, _ = clone(parent)
    assert os.path.basename(out["data"]["path"]) == "blinker-2"
    out, _ = clone(parent)
    assert os.path.basename(out["data"]["path"]) == "blinker-3"
    assert os.listdir(taken) == ["mine.txt"]
    assert open(os.path.join(taken, "mine.txt"), "rb").read() == b"keep"


def after_failure(parent, out):
    assert out["ok"] is False and out["error"]["code"]
    assert os.listdir(parent) == []


def test_fetch_and_board_failures_leave_nothing(parent, tmp_path, monkeypatch):
    cases = [FakeOpener(status=500),
             FakeOpener(status=401),
             FakeOpener(files={"readme.txt": b"x"}),                      # nothing KiCad
             FakeOpener(files={"../x.kicad_sch": b"x"}),
             FakeOpener(files=dict(GOOD_FILES, **{".git/x.kicad_sch": b"x"})),
             FakeOpener(files=dict(GOOD_FILES, **{".netloom/x.kicad_sym": b"x"}))]
    for i, opener in enumerate(cases):
        monkeypatch.setenv("HOME", str(tmp_path / ("home-%d" % i)))   # nothing cached yet
        out, _ = clone(parent, opener)
        after_failure(parent, out)


def test_git_failures_leave_nothing(parent, monkeypatch):
    real = subprocess.run
    for word, nth in (("init", 1), ("commit", 1), ("commit", 2), ("commit", 3)):
        count = []

        def run(cmd, *a, **k):
            if word in cmd:
                count.append(1)
                if len(count) == nth:
                    raise subprocess.CalledProcessError(1, cmd, b"", b"boom")
            return real(cmd, *a, **k)
        monkeypatch.setattr(subprocess, "run", run)
        out, _ = clone(parent)
        monkeypatch.setattr(subprocess, "run", real)
        after_failure(parent, out)


def test_web_off_makes_no_request(parent, monkeypatch):
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": False})
    out, opener = clone(parent)
    assert out["error"]["code"] == "web_off" and opener.calls == []
    assert os.listdir(parent) == []


# ---- POST /api/v1/boardrepo/clone ------------------------------------------- #

from types import SimpleNamespace  # noqa: E402

import view_api_v1  # noqa: E402
import view_projects  # noqa: E402
import web_tools  # noqa: E402
from test_boardrepo_preview import Req  # noqa: E402


@pytest.fixture
def route(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": True})
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    base = tmp_path / "roots"
    base.mkdir()
    old = base / "old"
    old.mkdir()
    (old / "old.kicad_sch").write_text("")
    monkeypatch.setenv("NETLOOM_ROOTS", "%s:%s" % (tmp_path / "missing", base))
    view_projects.invalidate()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))       # the default cache root
    monkeypatch.delenv(boardrepo.TOKEN_ENV, raising=False)
    op = FakeOpener()
    monkeypatch.setattr(boardrepo_mcp, "urllib_opener", op)
    monkeypatch.setattr(web_tools, "_system_resolver", public)
    viewer = SimpleNamespace(project_dir=str(old.resolve()), _done=set())
    return SimpleNamespace(base=str(base.resolve()), old=str(old.resolve()), viewer=viewer, op=op)


def post_clone(route, body):
    r = Req("/api/v1/boardrepo/clone", body)
    r.viewer = route.viewer
    view_api_v1.handle_post(r, route.old)
    return r.sent


def names(base):
    return sorted(os.listdir(base))


def test_route_clone_opens_new_project_under_first_existing_root(route):
    code, res = post_clone(route, {"url": URL})
    assert code == 200, res
    folder = os.path.join(route.base, "blinker")
    assert res["path"] == folder and os.path.isdir(os.path.join(folder, ".git"))
    assert route.viewer.project_dir == folder
    assert any(p["path"] == folder for p in view_projects.listing(folder)["projects"])
    assert names(route.base) == ["blinker", "old"]


def test_route_clone_discards_the_given_preview_of_the_previous_project(route):
    pid = boardrepo.create_preview(URL, route.old, opener=route.op, resolver=public)["data"]["preview_id"]
    store = os.path.join(route.old, ".netloom", "boardrepo")
    assert os.listdir(store) == [pid]
    code, _ = post_clone(route, {"url": URL, "preview_id": pid})
    assert code == 200 and os.listdir(store) == []


@pytest.mark.parametrize("pid", [None, "0" * 32, "../x", 5])
def test_route_clone_ignores_missing_or_unknown_preview_id(route, pid):
    body = {"url": URL} if pid is None else {"url": URL, "preview_id": pid}
    code, res = post_clone(route, body)
    assert code == 200 and route.viewer.project_dir == res["path"]


def test_route_clone_web_off_is_403_without_request(route, monkeypatch):
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": False})
    code, res = post_clone(route, {"url": URL})
    assert code == 403 and "web access is off" in json.dumps(res)
    assert route.op.calls == [] and names(route.base) == ["old"]
    assert route.viewer.project_dir == route.old


@pytest.mark.parametrize("url", ["https://boardrepo.example/boards/blinker", "https://boardrepo.com/", None])
def test_route_clone_bad_url_leaves_everything_unchanged(route, url):
    code, res = post_clone(route, {"url": url})
    assert code == 400 and res
    assert names(route.base) == ["old"] and route.viewer.project_dir == route.old


def test_route_clone_fetch_failure_leaves_no_folder_and_keeps_project(route, monkeypatch):
    def boom(*a, **k):
        raise OSError("network down")
    monkeypatch.setattr(boardrepo_mcp, "urllib_opener", boom)
    code, res = post_clone(route, {"url": URL})
    assert code >= 400 and json.dumps(res)
    assert names(route.base) == ["old"] and route.viewer.project_dir == route.old


def test_route_clone_refuses_while_project_is_busy(route, monkeypatch):
    monkeypatch.setattr(view_projects, "busy_reason", lambda p: "an agent turn is running")
    code, res = post_clone(route, {"url": URL})
    assert code == 409 and route.op.calls == [] and names(route.base) == ["old"]


def test_route_clone_without_viewer_is_503(route):
    route.viewer = None
    code, _ = post_clone(route, {"url": URL})
    assert code == 503 and route.op.calls == []

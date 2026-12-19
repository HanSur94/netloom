"""boardrepo: POST /api/v1/boardrepo/clone-cached copies a cached board into a NETLOOM_ROOTS
folder (optionally one git commit) and opens it as the editable project. Real git, no network."""

import datetime
import json
import os
import shutil
import subprocess
import sys
import urllib.parse
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import boardrepo  # noqa: E402
import settings_store  # noqa: E402
import view_api_v1  # noqa: E402
import view_projects  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

FIX = os.path.join(ROOT, "tests", "fixtures", "view")


def _read(path):
    with open(path, "rb") as f:
        return f.read()


FILES = {"b.kicad_sch": _read(os.path.join(FIX, "blinker555_gaps.kicad_sch")),
         "b.kicad_pcb": _read(os.path.join(FIX, "two_resistors.kicad_pcb")),
         "b.kicad_pro": b"{}", "sub/notes.txt": b"crlf\r\nline\r\n"}


class Req:
    def __init__(self, path, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.path = path
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = SimpleNamespace(read=lambda n: raw[:n])
        self.sent = None

    def _json(self, code, obj):
        self.sent = (code, obj)


def sh(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def c(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    roots = tmp_path / "roots"
    mine = roots / "mine"
    mine.mkdir(parents=True)
    (mine / "mine.kicad_pro").write_text("{}")
    other = tmp_path / "elsewhere"
    other.mkdir()
    monkeypatch.setenv("NETLOOM_ROOTS", str(roots))
    for k, v in {"GIT_AUTHOR_NAME": "Ada", "GIT_AUTHOR_EMAIL": "ada@example.org",
                 "GIT_COMMITTER_NAME": "Ada", "GIT_COMMITTER_EMAIL": "ada@example.org",
                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(view_projects, "CACHE_ROOT", str(cache))
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": False})   # web off: cache only

    def no_network(*a, **k):
        raise AssertionError("the network was used")

    monkeypatch.setattr(boardrepo, "open_link", no_network)
    view_projects.invalidate()
    boardrepo.write_board("ann", "blinker", "1", FILES, {"license": "MIT", "author": "Ann"}, str(cache))
    viewer = SimpleNamespace(project_dir=os.path.realpath(str(mine)), _done={}, preview=None)
    return SimpleNamespace(viewer=viewer, roots=os.path.realpath(str(roots)), other=str(other),
                           cache=str(cache), tmp=tmp_path)


def post(c, route, body=None):
    r = Req("/api/v1/" + route, body)
    r.viewer = c.viewer
    view_api_v1.handle_post(r, c.viewer.project_dir)
    return r.sent


def get(c, path):
    r = Req(path)
    r.viewer = c.viewer
    view_api_v1.handle(r, c.viewer.project_dir)
    return r.sent


def clone(c, **body):
    body.setdefault("link", "boardrepo.com/ann/blinker@1")
    return post(c, "boardrepo/clone-cached", body)


def tree(folder, skip=(".git", ".netloom")):
    out = {}
    for base, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in skip]
        for n in names:
            p = os.path.join(base, n)
            out[os.path.relpath(p, folder).replace(os.sep, "/")] = _read(p)
    return out


def everything(root):
    return sorted(os.path.join(b, n) for b, ds, fs in os.walk(root) for n in ds + fs)


def test_clone_copies_files_and_writes_boardrepo_json(c):
    code, out = clone(c, git=False)
    assert code == 200 and out["ok"], out
    path = os.path.join(c.roots, "blinker")
    assert out["path"] == os.path.realpath(path)
    files = tree(path)
    meta = json.loads(files.pop("boardrepo.json"))
    assert files == FILES                       # byte-identical, no netloom-boardrepo.json
    assert (meta["owner"], meta["board"], meta["version"]) == ("ann", "blinker", "1")
    assert (meta["license"], meta["author"]) == ("MIT", "Ann")
    assert meta["upstream"] == "https://boardrepo.com/ann/blinker"
    when = datetime.datetime.strptime(meta["cloned_at"], "%Y-%m-%dT%H:%M:%SZ")
    assert abs((datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) - when).total_seconds()) < 120
    assert not os.path.exists(os.path.join(path, ".git"))


def test_default_body_uses_the_open_preview_board(c):
    c.viewer.preview = {"boardrepo": {"owner": "ann", "board": "blinker", "version": "1"},
                        "return_to": c.viewer.project_dir}
    code, out = post(c, "boardrepo/clone-cached", {"git": False})
    assert code == 200 and out["ok"] and os.path.basename(out["path"]) == "blinker"


def test_link_without_version_uses_the_remembered_latest(c):
    boardrepo._remember_latest("ann", "blinker", "1", c.cache)
    assert clone(c, link="boardrepo.com/ann/blinker", git=False)[1]["ok"]


def test_no_link_and_no_preview_is_an_error(c):
    code, out = post(c, "boardrepo/clone-cached", {})
    assert code == 400 and not out["ok"] and out["code"] == "invalid_link"


def test_git_clone_has_one_commit_with_the_users_identity(c):
    code, out = clone(c)
    assert code == 200, out
    path = out["path"]
    assert sh(path, "rev-list", "--count", "HEAD").strip() == "1"
    assert sh(path, "log", "-1", "--format=%s").strip() == "Cloned from ann/blinker v1 (MIT)"
    assert sh(path, "log", "-1", "--format=%an <%ae>").strip() == "Ada <ada@example.org>"
    committed = sh(path, "ls-tree", "-r", "--name-only", "HEAD").split()
    assert sorted(committed) == sorted(list(FILES) + ["boardrepo.json"])
    assert ".netloom/" in _read(os.path.join(path, ".git", "info", "exclude")).decode()
    assert not os.path.exists(os.path.join(path, ".gitignore"))
    blob = subprocess.run(["git", "show", "HEAD:sub/notes.txt"], cwd=path, capture_output=True).stdout
    assert blob == b"crlf\r\nline\r\n"


def test_empty_license_reads_unknown(c):
    boardrepo.write_board("ann", "plain", "v2", FILES, {}, c.cache)
    out = clone(c, link="boardrepo.com/ann/plain@v2")[1]
    assert sh(out["path"], "log", "-1", "--format=%s").strip() == "Cloned from ann/plain v2 (unknown)"


def test_root_outside_netloom_roots_is_refused_and_writes_nothing(c):
    for root in (c.other, os.path.join(c.roots, "mine"), "/", "relative", 5):
        before = everything(c.tmp)
        code, out = clone(c, root=root)
        assert code == 403 and out["code"] == "root_refused" and not out["ok"], root
        assert everything(c.tmp) == before


def test_explicit_root_and_name(c):
    code, out = clone(c, root=c.roots, name="my-copy", git=False)
    assert code == 200 and out["path"] == os.path.join(c.roots, "my-copy")


def test_not_cached_never_touches_the_network(c):
    before = everything(c.tmp)
    for link in ("boardrepo.com/ann/blinker@9", "boardrepo.com/ann/nothing", "boardrepo.com/ann/blinker"):
        code, out = clone(c, link=link)
        assert code == 404 and out["code"] == "not_cached" and not out["ok"], link
    assert everything(c.tmp) == before
    assert c.viewer.project_dir.endswith("mine")


def test_existing_folder_is_never_written_into(c):
    taken = os.path.join(c.roots, "blinker")
    os.mkdir(taken)
    open(os.path.join(taken, "mine.txt"), "w").close()
    first = clone(c, git=False)[1]
    second = clone(c, git=False)[1]
    assert os.path.basename(first["path"]) == "blinker-2"
    assert os.path.basename(second["path"]) == "blinker-3"
    assert os.listdir(taken) == ["mine.txt"]


@pytest.mark.parametrize("name", ["a/b", "..", "a..b", "", "   ", ".hidden", "a\\b", 5, "x" * 200])
def test_invalid_names_are_name_taken(c, name):
    before = everything(c.tmp)
    code, out = clone(c, name=name)
    assert code == 409 and out["code"] == "name_taken" and not out["ok"]
    assert everything(c.tmp) == before


def test_missing_git_identity_cleans_up(c, monkeypatch):
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(k)
    before = everything(c.tmp)
    code, out = clone(c)
    assert code == 500 and out["code"] == "git_identity_missing" and not out["ok"]
    assert everything(c.tmp) == before
    assert clone(c, git=False)[1]["ok"]            # without git no identity is needed


def test_git_failure_cleans_up(c, monkeypatch):
    def broken(folder, *args, **kw):
        if args[0] == "commit":
            raise boardrepo._Fail("git_failed", "git failed: boom")
        return b""

    monkeypatch.setattr(boardrepo, "_git", broken)
    before = everything(c.tmp)
    code, out = clone(c)
    assert code == 500 and out["code"] == "git_failed" and not out["ok"]
    assert everything(c.tmp) == before


def test_copy_error_cleans_up(c, monkeypatch):
    def broken(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(shutil, "copyfile", broken)
    before = everything(c.tmp)
    code, out = clone(c)
    assert code == 500 and out["code"] == "write_failed" and not out["ok"]
    assert everything(c.tmp) == before


def test_success_makes_it_the_editable_project_and_ends_the_preview(c):
    c.viewer.preview = {"boardrepo": {"owner": "ann", "board": "blinker", "version": "1"},
                        "return_to": c.viewer.project_dir}
    c.viewer.project_dir = os.path.join(c.cache, "ann", "blinker", "1")
    edit = {"file": "b.kicad_sch", "commands": [{"op": "add-label", "text": "X", "at": [50, 50]}]}
    assert post(c, "sch/commands", edit)[1]["code"] == "preview_readonly"
    code, out = post(c, "boardrepo/clone-cached", {})
    assert code == 200 and out["ok"], out
    assert c.viewer.project_dir == out["path"] and c.viewer.preview is None
    assert get(c, "/api/v1/project")[1]["preview"] is False
    code, res = post(c, "sch/commands", edit)
    assert code == 200 and res["ok"], res


def test_route_is_allowed_in_a_preview_and_listed_in_the_docstring():
    assert "/api/v1/boardrepo/clone-cached" in view_projects.PREVIEW_POST_OK
    assert "/api/v1/boardrepo/clone-cached" in view_api_v1.__doc__


# ---- the first commit is the untouched download ------------------------------ #

def _doc(c, kind, rel):
    return get(c, "/api/v1/%s?file=%s" % (kind, urllib.parse.quote(rel)))[1]["document"]


def _head_doc(c, rel):
    code, out = get(c, "/api/v1/git/document?rev=HEAD&file=" + urllib.parse.quote(rel))
    assert code == 200, out
    return out.get("document", out)


def test_clone_is_clean_and_an_edit_changes_only_that_file(c):
    out = clone(c)[1]
    path = out["path"]
    first = sh(path, "rev-parse", "HEAD").strip()
    assert sh(path, "status", "--porcelain") == ""
    assert get(c, "/api/v1/project")[0] == 200       # opening the project writes nothing tracked
    assert sh(path, "status", "--porcelain") == ""

    sch_before = _doc(c, "sch", "b.kicad_sch")
    code, res = post(c, "sch/commands", {"file": "b.kicad_sch",
                                         "commands": [{"op": "add-label", "text": "ONE", "at": [50, 50]}]})
    assert code == 200 and res["ok"], res
    assert sh(path, "status", "--porcelain").split() == ["M", "b.kicad_sch"]
    assert sh(path, "diff", "--name-only", first).split() == ["b.kicad_sch"]

    assert _doc(c, "pcb", "b.kicad_pcb") == _head_doc(c, "b.kicad_pcb")
    assert _head_doc(c, "b.kicad_sch") == sch_before
    now = _doc(c, "sch", "b.kicad_sch")
    assert now != sch_before
    assert json.dumps(now).count("ONE") > json.dumps(sch_before).count("ONE")


# ---- project info: where the clone came from ------------------------------------------------ #

def _info(folder):
    return view_api_v1.project_info(str(folder))


def test_project_info_says_cloned_from_and_survives_a_fresh_read(c):
    code, body = clone(c)
    assert code == 200
    code, info = get(c, "/api/v1/project")
    assert code == 200
    assert info["cloned_from"] == {"text": "Cloned from ann/blinker v1",
                                   "url": "https://boardrepo.com/ann/blinker"}
    view_api_v1._CACHE.clear()                       # nothing kept in memory
    assert _info(body["path"])["cloned_from"]["text"] == "Cloned from ann/blinker v1"


def test_project_info_does_not_double_the_v_of_a_v_version(c):
    boardrepo.write_board("ann", "plain", "v2", FILES, {}, c.cache)
    out = clone(c, link="boardrepo.com/ann/plain@v2")[1]
    assert _info(out["path"])["cloned_from"]["text"] == "Cloned from ann/plain v2"


@pytest.mark.parametrize("content", [
    None, "not json", "[1]", "{}",
    json.dumps({"owner": "a", "board": "b", "version": "1"}),
    json.dumps({"upstream": "https://x/y", "owner": "a", "board": "b"}),
    json.dumps({"upstream": 5, "owner": "a", "board": "b", "version": "1"}),
    json.dumps({"upstream": "javascript:alert(1)", "owner": "a", "board": "b", "version": "1"})])
def test_project_info_without_a_valid_boardrepo_json_has_no_cloned_from(tmp_path, content):
    (tmp_path / "p.kicad_pro").write_text("{}")
    if content is not None:
        (tmp_path / "boardrepo.json").write_text(content)
    info = _info(tmp_path)
    assert info["ok"] and "cloned_from" not in info

"""web_build: the web client's source-state record and the stale check."""

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import web_build as wb  # noqa: E402


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "web" / "src" / "app").mkdir(parents=True)
    (repo / "web" / "src" / "app" / "main.ts").write_text("a")
    (repo / "web" / "index.html").write_text("<html>")
    (repo / "web" / "package-lock.json").write_text("{}")
    dist = repo / "web" / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("x")
    return str(repo), str(dist)


def test_record_for_current_sources_is_not_stale(tmp_path):
    repo, dist = make_repo(tmp_path)
    wb.write_record(dist, repo)
    res = wb.check(dist, repo)
    assert res["stale"] is False and res["missing"] is False
    assert res["recorded_hash"] == res["current_hash"]
    assert res["message"] == ""


def test_changed_sources_make_it_stale_and_rewriting_clears_it(tmp_path):
    repo, dist = make_repo(tmp_path)
    wb.write_record(dist, repo)
    for rel in ("web/src/app/main.ts", "web/index.html", "web/package-lock.json"):
        path = os.path.join(repo, rel)
        old = open(path).read()
        with open(path, "w") as fh:
            fh.write(old + "changed")
        res = wb.check(dist, repo)
        assert res["stale"] is True, rel
        assert "npm --prefix web run build" in res["message"]
        wb.write_record(dist, repo)
        assert wb.check(dist, repo)["stale"] is False, rel


def test_new_source_file_counts(tmp_path):
    repo, dist = make_repo(tmp_path)
    wb.write_record(dist, repo)
    (tmp_path / "repo" / "web" / "src" / "new.ts").write_text("b")
    assert wb.check(dist, repo)["stale"] is True


def test_dist_without_a_record_is_stale(tmp_path):
    repo, dist = make_repo(tmp_path)
    res = wb.check(dist, repo)
    assert res["stale"] is True and res["missing"] is False
    assert res["recorded_hash"] is None


def test_missing_dist_is_missing(tmp_path):
    repo, dist = make_repo(tmp_path)
    os.remove(os.path.join(dist, "index.html"))
    res = wb.check(dist, repo)
    assert res["missing"] is True
    assert wb.BUILD_COMMAND in res["message"]


def test_commit_is_null_without_git(tmp_path):
    repo, dist = make_repo(tmp_path)           # not a git repo
    rec = wb.write_record(dist, repo)
    assert rec["commit"] is None
    on_disk = json.load(open(os.path.join(dist, wb.RECORD_NAME)))
    assert on_disk["commit"] is None and len(on_disk["source_hash"]) == 64


def test_command_line_writes_the_record(tmp_path):
    repo, dist = make_repo(tmp_path)
    out = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "netloom", "web_build.py"),
                          dist, "--repo", repo], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert wb.check(dist, repo)["stale"] is False
    rec = json.load(open(os.path.join(dist, wb.RECORD_NAME)))
    assert rec["source_hash"] and "commit" in rec


def test_the_real_checkout_hash_is_stable():
    assert wb.source_hash(ROOT) == wb.source_hash(ROOT)

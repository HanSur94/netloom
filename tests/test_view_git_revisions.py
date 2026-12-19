"""GET /api/v1/git/commit and /api/v1/git/document: what a commit changed and what
a design file looked like at a revision, through the real routes."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_view_git import api, identity, made, sh, write  # noqa: E402,F401
import view_git  # noqa: E402

SCH = ('(kicad_sch (version 20231120) (generator "t") (uuid "00000000-0000-0000-0000-000000000001") '
       '(paper "A4")\n'
       '  (wire (pts (xy 10 10) (xy 20 10)) (stroke (width 0) (type default)) (uuid "00000000-0000-0000-0000-0000000000a1"))\n'
       '  (wire (pts (xy 10 20) (xy 20 20)) (stroke (width 0) (type default)) (uuid "00000000-0000-0000-0000-0000000000a2"))\n'
       ')\n')
SCH2 = SCH.replace("(xy 20 20)", "(xy 30 20)")
PCB = '(kicad_pcb (version 20240108) (generator "t"))\n'


def commit(c, msg, *names):
    sh(c.proj, "add", "--", *names)
    sh(c.proj, "commit", "-q", "-m", msg)
    return sh(c.proj, "rev-parse", "HEAD")


def doc(c, rev, file):
    return c.get("document?rev=%s&file=%s" % (rev, file))


def test_commit_lists_added_modified_deleted_and_root_parent_null(made):
    c = made()
    write(c.proj, "a.kicad_sch", SCH)
    write(c.proj, "sub/b.txt", "b\n")
    write(c.proj, "gone.txt", "g\n")
    root = commit(c, "root", "a.kicad_sch", "sub/b.txt", "gone.txt")
    code, out = c.get("commit?rev=" + root)
    assert code == 200 and out["ok"] and out["sha"] == root and out["parent"] is None
    assert {f["path"]: f["state"] for f in out["files"]} == {
        "a.kicad_sch": "added", "sub/b.txt": "added", "gone.txt": "added"}
    write(c.proj, "a.kicad_sch", SCH2)
    write(c.proj, "new.txt", "n\n")
    os.remove(os.path.join(c.proj, "gone.txt"))
    sh(c.proj, "add", "-A")
    second = commit(c, "second", "a.kicad_sch")
    code, out = c.get("commit?rev=" + second[:10])
    assert code == 200 and out["sha"] == second and out["parent"] == root
    assert {f["path"]: f["state"] for f in out["files"]} == {
        "a.kicad_sch": "modified", "new.txt": "added", "gone.txt": "deleted"}


def test_document_at_old_revision_versus_working_copy(made):
    c = made()
    write(c.proj, "a.kicad_sch", SCH)
    sha = commit(c, "one", "a.kicad_sch")
    write(c.proj, "a.kicad_sch", SCH2)
    code, out = doc(c, sha, "a.kicad_sch")
    live = c.call("GET", "/api/v1/sch?file=a.kicad_sch")[1]["document"]
    assert code == 200 and out["ok"] and out["kind"] == "sch" and out["file"] == "a.kicad_sch"
    assert out["rev"] == sha
    assert set(out["document"]) == set(live)
    assert len(out["document"]["wires"]) == len(live["wires"]) == 2
    assert out["document"]["wires"] != live["wires"]


def test_missing_file_gives_empty_document(made):
    c = made()
    write(c.proj, "x.txt", "x\n")
    first = commit(c, "root", "x.txt")
    write(c.proj, "a.kicad_sch", SCH)
    write(c.proj, "b.kicad_pcb", PCB)
    second = commit(c, "designs", "a.kicad_sch", "b.kicad_pcb")
    live_sch = c.call("GET", "/api/v1/sch?file=a.kicad_sch")[1]["document"]
    live_pcb = c.call("GET", "/api/v1/pcb?file=b.kicad_pcb")[1]["document"]
    for rev in (first, second + "^", first + "^"):
        code, out = doc(c, rev, "a.kicad_sch")
        assert code == 200 and out["kind"] == "sch"
        assert set(out["document"]) == set(live_sch)
        assert out["document"]["wires"] == [] and out["document"]["symbols"] == []
        code, out = doc(c, rev, "b.kicad_pcb")
        assert code == 200 and out["kind"] == "pcb"
        assert set(out["document"]) == set(live_pcb)
        assert out["document"]["footprints"] == [] and out["document"]["tracks"] == []


def test_edit_commit_over_http_differs_in_exactly_the_edited_item(made):
    c = made()
    write(c.proj, "a.kicad_sch", SCH)
    c.post("stage", {"paths": ["a.kicad_sch"]})
    c.post("commit", {"message": "one"})
    write(c.proj, "a.kicad_sch", SCH2)
    c.post("stage", {"paths": ["a.kicad_sch"]})
    code, out = c.post("commit", {"message": "two"})
    sha = out["committed"]
    new = doc(c, sha, "a.kicad_sch")[1]["document"]["wires"]
    old = doc(c, sha + "^", "a.kicad_sch")[1]["document"]["wires"]
    assert len(new) == len(old) == 2
    assert [a != b for a, b in zip(new, old)].count(True) == 1


BAD_REVS = ["HEAD~1", "master", "-x", "abc", "", "HEAD^^", "abcd~1", "abcd^2", "g" * 8, "a" * 65]


@pytest.fixture()
def no_git(monkeypatch):
    calls = []
    monkeypatch.setattr(view_git, "_run", lambda *a, **k: calls.append(a) or (0, "", ""))
    return calls


@pytest.mark.parametrize("rev", BAD_REVS)
def test_bad_revision_is_refused_without_git(api, no_git, rev):
    assert api.get("commit?rev=" + rev)[0] == 400
    assert doc(api, rev, "a.kicad_sch")[0] == 400
    assert no_git == []


@pytest.mark.parametrize("file", ["a.txt", "a.kicad_sch.txt", "", "a.KICAD_SCH"])
def test_other_extension_is_refused_without_git(api, no_git, file):
    assert doc(api, "HEAD", file)[0] == 400
    assert no_git == []


@pytest.mark.parametrize("file", ["/etc/x.kicad_sch", "../x.kicad_sch", "a/../../x.kicad_sch",
                                  "a/./x.kicad_sch", "~/x.kicad_sch", "-x.kicad_sch",
                                  "a%5Cx.kicad_sch", "a//x.kicad_sch"])
def test_path_leaving_project_is_refused_without_git(api, no_git, file):
    assert doc(api, "HEAD", file)[0] == 400
    assert no_git == []


def test_unknown_commit_is_404(api):
    assert api.get("commit?rev=" + "0" * 40)[0] == 404
    assert doc(api, "0" * 40, "a.kicad_sch")[0] == 404

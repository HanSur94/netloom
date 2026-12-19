"""Files block of phase 6: part archive import, version history, autosave
drafts, the git wrapper and the foreign-design import endpoint."""

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import edit_session  # noqa: E402
import file_history  # noqa: E402
import kicad_sexpr as ks  # noqa: E402
import part_archive  # noqa: E402
import view_api_v1 as api  # noqa: E402
import view_autosave  # noqa: E402
import view_commands as vc  # noqa: E402
import view_git  # noqa: E402
import view_history  # noqa: E402
import view_import  # noqa: E402
from netloomcore import library  # noqa: E402

SCH = "rc_led.kicad_sch"
HAVE_CLI = part_archive._kicad_cli() is not None
HAVE_GIT = shutil.which("git") is not None
STOCK = library.system_dir()
needs_stock = pytest.mark.skipif(not STOCK or not library.model_dir(), reason="KiCad libraries not installed")


@pytest.fixture()
def proj():
    # own parent dir: import folders land next to the project, so a shared $TMPDIR would collide
    parent = tempfile.mkdtemp(prefix="p6-files-")
    path = os.path.join(parent, "proj")
    os.mkdir(path)
    for name in ("rc_led.kicad_sch", "rc_led.kicad_pcb", "rc_led.kicad_pro"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", name), path)
    yield path
    shutil.rmtree(parent, ignore_errors=True)


def wire(proj, n=0, actor=None):
    return vc.apply("sch", os.path.join(proj, SCH), proj,
                    [{"op": "add-wire", "points": [[10 + 5 * n, 200], [12 + 5 * n, 200]]}], actor=actor)


# ---- part archives ---------------------------------------------------------- #

SYMBOL = """(kicad_symbol_lib (version 20231120) (generator "t")
  (symbol "MYPART" (in_bom yes) (on_board yes)
    (property "Reference" "U" (at 0 5 0) (effects (font (size 1.27 1.27))))
    (property "Value" "MYPART" (at 0 -5 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "MYFP" (at 0 0 0) (effects (font (size 1.27 1.27)) hide))
    (symbol "MYPART_0_1" (rectangle (start -5 2.54) (end 5 -2.54) (stroke (width 0.25) (type default)) (fill (type background))))
    (symbol "MYPART_1_1"
      (pin input line (at -7.62 0 0) (length 2.54) (name "IN" (effects (font (size 1.27 1.27)))) (number "1" (effects (font (size 1.27 1.27)))))
      (pin output line (at 7.62 0 180) (length 2.54) (name "OUT" (effects (font (size 1.27 1.27)))) (number "2" (effects (font (size 1.27 1.27))))))))
"""
FOOTPRINT = """(footprint "MYFP" (version 20240108) (generator "t") (layer "F.Cu")
  (attr smd)
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Paste" "F.Mask"))
  (model "C:/Users/someone/Downloads/MYFP.step" (offset (xyz 0 0 0)) (scale (xyz 1 1 1)) (rotate (xyz 0 0 0))))
"""


def package(extra=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("MYPART/KiCad/MYPART.kicad_sym", SYMBOL)
        z.writestr("MYPART/KiCad/MYFP.kicad_mod", FOOTPRINT)
        z.writestr("MYPART/3D/MYFP.step", "ISO-10303-21;\nEND-ISO-10303-21;\n")
        z.writestr("MYPART/how-to-import.htm", "<html></html>")
        z.writestr("__MACOSX/._MYPART", "x")
        for name, data in extra:
            z.writestr(name, data)
    return buf.getvalue()


def test_a_part_package_is_listed_for_review_and_adds_nothing_yet(proj):
    out = part_archive.stage(proj, "MYPART.zip", package())
    assert [(s["name"], s["pins"], s["footprint"], s["exists"]) for s in out["symbols"]] == [("MYPART", 2, "MYFP", False)]
    assert [(f["name"], f["pads"], f["exists"]) for f in out["footprints"]] == [("MYFP", 2, False)]
    assert [m["name"] for m in out["models"]] == ["MYFP.step"]
    assert out["symbols"][0]["preview"]["pins"] and out["footprints"][0]["preview"]["pads"]
    assert out["warnings"] == []
    assert not os.path.exists(os.path.join(proj, "local-parts"))
    assert not os.path.exists(os.path.join(proj, "sym-lib-table"))


def test_the_chosen_items_land_in_the_project_library_linked_to_each_other(proj):
    staged = part_archive.stage(proj, "MYPART.zip", package())
    out = part_archive.commit(proj, staged["id"], {"symbols": ["MYPART"], "footprints": ["MYFP"],
                                                   "models": ["MYFP.step"]})
    assert out["lib_ids"] == ["parts:MYPART"] and out["footprints"] == ["MYFP"]
    local = os.path.join(proj, "local-parts")
    sym = open(os.path.join(local, "parts.kicad_sym"), encoding="utf-8").read()
    assert '"Footprint" "parts:MYFP"' in sym
    fp = open(os.path.join(local, "parts.pretty", "MYFP.kicad_mod"), encoding="utf-8").read()
    assert '(model "${KIPRJMOD}/local-parts/parts.3dshapes/MYFP.step"' in fp and "Downloads" not in fp
    assert os.path.isfile(os.path.join(local, "parts.3dshapes", "MYFP.step"))
    for table in ("sym-lib-table", "fp-lib-table"):
        assert '(name "parts")' in open(os.path.join(proj, table)).read()
    assert library.find_symbol("parts:MYPART", proj) is not None
    assert not os.listdir(part_archive._stage_root(proj))       # the scratch copy is gone
    with pytest.raises(part_archive.ArchiveError, match="no longer staged"):
        part_archive.commit(proj, staged["id"], {"symbols": ["MYPART"]})


def test_an_existing_item_needs_the_replace_tick(proj):
    first = part_archive.stage(proj, "MYPART.zip", package())
    part_archive.commit(proj, first["id"], {"symbols": ["MYPART"], "footprints": ["MYFP"]})
    again = part_archive.stage(proj, "MYPART.zip", package())
    assert again["symbols"][0]["exists"] and again["footprints"][0]["exists"]
    with pytest.raises(part_archive.ArchiveError, match="already in the project library") as err:
        part_archive.commit(proj, again["id"], {"symbols": ["MYPART"]})
    assert err.value.status == 409
    part_archive.commit(proj, again["id"], {"symbols": ["MYPART"], "overwrite": True})
    text = open(os.path.join(proj, "local-parts", "parts.kicad_sym"), encoding="utf-8").read()
    assert text.count('(symbol "MYPART"') == 1


def test_unsafe_entries_never_leave_the_scratch_folder(proj):
    evil = [("../../escape.kicad_mod", FOOTPRINT), ("/abs/escape.kicad_sym", SYMBOL),
            ("C:\\win\\escape.kicad_mod", FOOTPRINT), ("ok/../../escape2.kicad_mod", FOOTPRINT)]
    out = part_archive.stage(proj, "evil.zip", package(evil))
    assert len([w for w in out["warnings"] if "unsafe" in w]) == len(evil)
    assert [f["name"] for f in out["footprints"]] == ["MYFP"]
    for folder in (proj, os.path.dirname(proj), os.path.join(proj, ".netloom", "workflow")):
        assert not [n for n in os.listdir(folder) if n.startswith("escape")]
    assert part_archive.safe_member("a/b.kicad_mod") == ["a", "b.kicad_mod"]
    for bad in ("../x", "/x", "a/../../x", "C:/x", "", "__MACOSX/x", "a/._x"):
        assert part_archive.safe_member(bad) is None, bad


def test_a_symlink_entry_is_skipped(proj):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("MYFP.kicad_mod", FOOTPRINT)
        link = zipfile.ZipInfo("link.kicad_sym")
        link.external_attr = 0o120777 << 16          # a symbolic link
        z.writestr(link, "/etc/hosts")
    out = part_archive.stage(proj, "x.zip", buf.getvalue())
    assert out["symbols"] == [] and any("unsafe" in w for w in out["warnings"])


def test_sizes_counts_and_types_are_capped(proj, monkeypatch):
    with pytest.raises(part_archive.ArchiveError, match="not a part file"):
        part_archive.stage(proj, "readme.txt", b"hello")
    with pytest.raises(part_archive.ArchiveError, match="not a readable zip"):
        part_archive.stage(proj, "x.zip", b"not a zip")
    with pytest.raises(part_archive.ArchiveError, match="no KiCad symbol"):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("readme.txt", "x")
        part_archive.stage(proj, "empty.zip", buf.getvalue())
    monkeypatch.setattr(part_archive, "UPLOAD_MAX", 10)
    with pytest.raises(part_archive.ArchiveError, match="larger than") as err:
        part_archive.stage(proj, "x.zip", package())
    assert err.value.status == 413
    monkeypatch.setattr(part_archive, "UPLOAD_MAX", 10 ** 8)
    monkeypatch.setattr(part_archive, "ENTRIES_MAX", 2)
    with pytest.raises(part_archive.ArchiveError, match="more than 2 entries"):
        part_archive.stage(proj, "x.zip", package())
    monkeypatch.setattr(part_archive, "ENTRIES_MAX", 400)
    monkeypatch.setattr(part_archive, "TOTAL_MAX", 50)
    with pytest.raises(part_archive.ArchiveError, match="unpacks to more"):
        part_archive.stage(proj, "x.zip", package())
    assert not os.listdir(part_archive._stage_root(proj))       # failed stages leave nothing


def test_single_files_and_choices_are_validated(proj):
    out = part_archive.stage(proj, "MYFP.kicad_mod", FOOTPRINT.encode())
    assert [f["name"] for f in out["footprints"]] == ["MYFP"]
    for choice, word in (({}, "nothing chosen"), ({"footprints": ["OTHER"]}, "not in this import"),
                         ({"footprints": "MYFP"}, "list"), (None, "choose")):
        with pytest.raises(part_archive.ArchiveError, match=word):
            part_archive.commit(proj, out["id"], choice)
    with pytest.raises(part_archive.ArchiveError):
        part_archive.commit(proj, "../../etc", {"footprints": ["MYFP"]})
    assert part_archive.discard(proj, out["id"]) == {"ok": True}
    out = part_archive.post("/api/v1/parts/archive/stage",
                            {"name": "MYPART.kicad_sym", "data": base64.b64encode(SYMBOL.encode()).decode()}, proj)
    assert out["symbols"][0]["name"] == "MYPART"
    with pytest.raises(part_archive.ArchiveError, match="base64"):
        part_archive.post("/api/v1/parts/archive/stage", {"name": "x.zip", "data": "***"}, proj)


LEGACY_LIB = """EESchema-LIBRARY Version 2.4
#encoding utf-8
DEF OLDPART U 0 40 Y Y 1 F N
F0 "U" 0 200 50 H V C CNN
F1 "OLDPART" 0 -200 50 H V C CNN
F2 "" 0 0 50 H I C CNN
F3 "" 0 0 50 H I C CNN
DRAW
S -200 100 200 -100 0 1 10 f
X IN 1 -300 0 100 R 50 50 1 1 I
X OUT 2 300 0 100 L 50 50 1 1 O
ENDDRAW
ENDDEF
#End Library
"""


@pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli not installed")
def test_a_legacy_library_is_converted_before_the_review(proj):
    out = part_archive.stage(proj, "old.lib", LEGACY_LIB.encode())
    assert [(s["name"], s["pins"]) for s in out["symbols"]] == [("OLDPART", 2)], out["warnings"]
    done = part_archive.commit(proj, out["id"], {"symbols": ["OLDPART"]})
    assert done["lib_ids"] == ["parts:OLDPART"]
    assert library.find_symbol("parts:OLDPART", proj) is not None


@needs_stock
def test_a_stock_part_package_round_trips_through_kicad(proj):
    lib = ks.parse(open(os.path.join(STOCK, "Timer.kicad_sym"), encoding="utf-8").read())
    node = next(n for n in ks.children(lib, "symbol") if n[1].text == "NE555D")
    fp_dir = os.path.join(os.path.dirname(STOCK), "footprints", "Package_SO.pretty")
    name = "SOIC-8_3.9x4.9mm_P1.27mm"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("NE555D.kicad_sym", '(kicad_symbol_lib (version 20231120) (generator "t")\n%s\n)\n' % ks.dumps(node))
        z.writestr(name + ".kicad_mod", open(os.path.join(fp_dir, name + ".kicad_mod"), encoding="utf-8").read())
        z.write(os.path.join(library.model_dir(), "Package_SO.3dshapes", name + ".step"), name + ".step")
    staged = part_archive.stage(proj, "ne555.zip", buf.getvalue())
    assert staged["symbols"][0]["pins"] == 8 and staged["footprints"][0]["pads"] == 8
    out = part_archive.commit(proj, staged["id"], {"symbols": ["NE555D"], "footprints": [name],
                                                   "models": [name + ".step"]})
    assert out["symbols"] == ["NE555D"]
    placed = vc.apply("sch", os.path.join(proj, SCH), proj,
                      [{"op": "place-symbol", "lib_id": "parts:NE555D", "at": [200, 100]}])
    assert placed[0]["reference"].startswith("U")


# ---- version history --------------------------------------------------------- #

def test_three_saves_show_who_made_them_and_the_state_before_the_first(proj):
    wire(proj, 0)
    wire(proj, 1, actor="agent")
    wire(proj, 2)
    rows = view_history.listing(proj, SCH)["versions"]
    assert [(r["author"], r["summary"]) for r in rows] == [
        ("user", "draw-wire"), ("agent", "draw-wire"), ("user", "draw-wire"),
        ("user", "before the first recorded edit")]
    assert [r["current"] for r in rows] == [True, False, False, False]
    assert rows[1]["thread"] and rows[0]["thread"] is None
    base = len(api.document(proj, "sch", SCH)["wires"]) - 3
    counts = [len(view_history.version_document(proj, SCH, r["timestamp"], api)["document"]["wires"]) for r in rows]
    assert counts == [base + 3, base + 2, base + 1, base]


def test_the_web_clients_own_edits_are_the_users_and_a_named_agent_is_an_agent(proj):
    wire(proj, 0, actor="you")                 # what the browser sends with its edits
    wire(proj, 1, actor="hermes")
    wire(proj, 2)
    assert [r["author"] for r in file_history.list_versions(proj, SCH)][:3] == ["user", "agent", "user"]


def test_an_agent_turn_marks_its_saves_and_undo_is_a_version_too(proj):
    with edit_session.turn_context("main", "t1"):
        wire(proj, 0)
    vc.apply("sch", os.path.join(proj, SCH), proj, [{"op": "undo"}])
    rows = file_history.list_versions(proj, SCH)
    assert rows[1]["author"] == "agent" and rows[1]["thread"] == "main"
    assert rows[0]["author"] == "user" and rows[0]["summary"].startswith("undo")


def test_edit_and_undo_work_when_the_version_question_was_answered_no(proj):
    import view_git
    view_git.answer(proj, "no")
    path = os.path.join(proj, SCH)
    before = open(path, encoding="utf-8").read()
    wire(proj, 0)
    vc.apply("sch", path, proj, [{"op": "undo"}])
    assert open(path, encoding="utf-8").read() == before
    assert not os.path.exists(os.path.join(proj, ".git"))


def test_restore_brings_the_old_content_back_as_a_new_version(proj):
    path = os.path.join(proj, SCH)
    original = open(path, encoding="utf-8").read()
    wire(proj, 0)
    wire(proj, 1)
    oldest = view_history.listing(proj, SCH)["versions"][-1]["timestamp"]
    out = view_history.restore(proj, SCH, oldest, api, {})
    assert open(path, encoding="utf-8").read() == original
    assert out["restored"] == oldest and out["version"]["summary"] == "restored version %s" % oldest
    rows = view_history.listing(proj, SCH)["versions"]
    assert len(rows) == 4 and rows[0]["summary"].startswith("restored") and rows[0]["author"] == "user"
    with pytest.raises(vc.CommandError, match="restored version"):
        vc.apply("sch", path, proj, [{"op": "undo"}])
    wire(proj, 2)                                # editing goes on after a restore
    assert len(api.document(proj, "sch", SCH)["wires"]) == len(out["document"]["wires"]) + 1


def test_history_requests_are_validated(proj):
    wire(proj, 0)
    for rel, stamp, word in ((SCH, "../../x", "bad version"), (SCH, "20200101T000000_000Z", "no such version"),
                             ("notes.txt", "x", "kept for"), ("../x.kicad_sch", "20200101T000000_000Z", "invalid")):
        with pytest.raises(view_history.HistoryError, match=word):
            view_history.version_document(proj, rel, stamp, api)
    with pytest.raises(view_history.HistoryError):
        view_history.restore(proj, SCH, "nope", api, {})
    assert view_history.listing(proj, "rc_led.kicad_pcb")["versions"] == []


def test_only_the_newest_versions_are_kept(proj, monkeypatch):
    monkeypatch.setattr(file_history, "MAX_VERSIONS", 5)
    for n in range(8):
        wire(proj, n)
    rows = file_history.list_versions(proj, SCH)
    assert len(rows) == 5 and all(r["summary"] == "draw-wire" for r in rows)
    folder = os.path.join(proj, ".netloom", "history", SCH)
    assert len([f for f in os.listdir(folder) if f.endswith(".kicad_sch")]) == 5


# ---- autosave ---------------------------------------------------------------- #

def test_a_draft_is_offered_until_its_file_is_saved_after_it(proj):
    assert view_autosave.listing(proj)["drafts"] == []
    deck = os.path.join(proj, "sim", "rc.cir")
    os.makedirs(os.path.dirname(deck))
    open(deck, "w").write("* saved\n")
    os.utime(deck, (time.time() - 60, time.time() - 60))
    view_autosave.put(proj, {"kind": "sim", "name": "sim/rc.cir", "data": {"text": "* draft\nR1 a b 1k\n"},
                             "file": "sim/rc.cir", "summary": "2 lines, 2 differ from the saved file"})
    (row,) = view_autosave.listing(proj)["drafts"]
    assert (row["kind"], row["name"], row["summary"][:7]) == ("sim", "sim/rc.cir", "2 lines") and row["saved"]
    assert "data" not in row
    assert view_autosave.get(proj, "sim", "sim/rc.cir")["data"] == {"text": "* draft\nR1 a b 1k\n"}
    assert open(deck).read() == "* saved\n"                      # the real file is never written
    os.utime(deck, (time.time() + 60, time.time() + 60))         # a normal save after the draft
    assert view_autosave.listing(proj)["drafts"] == []
    with pytest.raises(view_autosave.AutosaveError):
        view_autosave.get(proj, "sim", "sim/rc.cir")


def test_drafts_survive_a_restart_and_are_cleared_by_save_or_discard(proj):
    view_autosave.put(proj, {"kind": "symbol", "name": "MYPART", "data": {"symbol": {"name": "MYPART"}}})
    view_autosave.put(proj, {"kind": "footprint", "name": "MYFP", "data": {"footprint": {"name": "MYFP"}}})
    # a new process sees only what is on disk
    code = ("import sys, json; sys.path.insert(0, %r); import view_autosave; "
            "print(json.dumps(sorted(d['name'] for d in view_autosave.listing(%r)['drafts'])))"
            % (os.path.join(ROOT, "scripts", "netloom"), proj))
    assert json.loads(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout) == ["MYFP", "MYPART"]
    assert view_autosave.clear(proj, {"kind": "symbol", "name": "MYPART"})["cleared"] is True
    assert view_autosave.clear(proj, {"kind": "symbol", "name": "MYPART"})["cleared"] is False
    assert [d["name"] for d in view_autosave.listing(proj)["drafts"]] == ["MYFP"]
    assert view_autosave.listing(proj)["drafts"][0]["saved"] is None


def test_draft_requests_are_validated_and_stay_in_their_folder(proj, monkeypatch):
    for body, word in (({"kind": "shell", "name": "x", "data": 1}, "kind"),
                       ({"kind": "sim", "name": "", "data": 1}, "name"),
                       ({"kind": "sim", "name": "a\nb", "data": 1}, "name")):
        with pytest.raises(view_autosave.AutosaveError, match=word):
            view_autosave.put(proj, body)
    view_autosave.put(proj, {"kind": "sim", "name": "../../../etc/passwd", "data": {"text": "x"}, "file": "../../x"})
    folder = os.path.join(proj, ".netloom", "autosave")
    (only,) = os.listdir(folder)
    assert only.startswith("sim-") and only.endswith(".json") and "passwd" not in only
    assert view_autosave.listing(proj)["drafts"][0]["saved"] is None       # a path outside the project is no file
    monkeypatch.setattr(view_autosave, "DATA_MAX", 20)
    with pytest.raises(view_autosave.AutosaveError) as err:
        view_autosave.put(proj, {"kind": "sim", "name": "big", "data": {"text": "x" * 100}})
    assert err.value.status == 413
    monkeypatch.setattr(view_autosave, "DATA_MAX", 10 ** 6)
    monkeypatch.setattr(view_autosave, "DRAFTS_MAX", 3)
    for n in range(5):
        view_autosave.put(proj, {"kind": "sim", "name": "d%d" % n, "data": n})
    assert len(os.listdir(folder)) == 3


# ---- git ---------------------------------------------------------------------- #

needs_git = pytest.mark.skipif(not HAVE_GIT, reason="git not installed")


@pytest.fixture()
def repo(proj, monkeypatch):
    for key, value in (("GIT_AUTHOR_NAME", "Test"), ("GIT_AUTHOR_EMAIL", "test@example.com"),
                       ("GIT_COMMITTER_NAME", "Test"), ("GIT_COMMITTER_EMAIL", "test@example.com"),
                       ("GIT_CONFIG_GLOBAL", os.devnull), ("GIT_CONFIG_NOSYSTEM", "1")):
        monkeypatch.setenv(key, value)
    view_git.init(proj)
    return proj


@needs_git
def test_a_fresh_project_becomes_a_repository_with_local_state_ignored(proj):
    assert view_git.status(proj) == {"ok": True, "git": True, "repo": False, "auto": True,
                                      "versions": "", "ask": True}
    wire(proj, 0)                                  # leaves .netloom/history behind
    st = view_git.init(proj)
    assert st["repo"] and st["head"] == "" and not st["merging"]
    paths = {f["path"] for f in st["files"]}
    assert {SCH, "rc_led.kicad_pcb", ".gitignore"} <= paths
    assert not [p for p in paths if p.startswith(".netloom")]
    assert all(f["state"] == "untracked" and not f["staged"] for f in st["files"])
    with pytest.raises(view_git.GitError, match="already"):
        view_git.init(proj)


@needs_git
def test_commit_from_the_panel_and_the_visual_diff_of_that_commit(repo):
    with pytest.raises(view_git.GitError, match="stage at least one file"):
        view_git.commit(repo, "nothing staged")
    st = view_git.stage(repo, [SCH, "rc_led.kicad_pcb"])
    assert {f["path"] for f in st["files"] if f["staged"]} == {SCH, "rc_led.kicad_pcb"}
    with pytest.raises(view_git.GitError, match="message"):
        view_git.commit(repo, "   ")
    first = view_git.commit(repo, "first version")
    assert len(first["committed"]) == 40
    wire(repo, 0)
    st = view_git.status(repo)
    assert [(f["path"], f["state"], f["staged"]) for f in st["files"] if f["design"]] == [(SCH, "modified", False)]
    view_git.stage(repo, [SCH])
    assert view_git.unstage(repo, [SCH])["files"][0]["staged"] is False
    view_git.stage(repo, [SCH])
    second = view_git.commit(repo, "add a wire")
    log = view_git.log(repo)["commits"]
    assert [(c["subject"], c["design"]) for c in log] == [("add a wire", [SCH]), ("first version", ["rc_led.kicad_pcb", SCH])]
    diff = view_git.commit_documents(repo, second["committed"], SCH, api)
    assert len(diff["after"]["wires"]) == len(diff["before"]["wires"]) + 1 and diff["kind"] == "sch"
    added = view_git.commit_documents(repo, first["committed"], SCH, api)
    assert added["before"] is None and added["after"]["symbols"]
    with pytest.raises(view_git.GitError):
        view_git.commit_documents(repo, second["committed"], "missing.kicad_sch", api)


@needs_git
def test_branches_merge_and_a_conflict_is_left_to_the_user(repo):
    view_git.stage(repo, [SCH, "rc_led.kicad_pcb", "rc_led.kicad_pro", ".gitignore"])
    view_git.commit(repo, "base")
    main = view_git.branches(repo)["current"]
    assert view_git.create_branch(repo, "feature")["branch"] == "feature"
    wire(repo, 0)
    view_git.stage(repo, [SCH])
    view_git.commit(repo, "feature wire")
    assert view_git.checkout(repo, main)["branch"] == main
    clean = view_git.merge(repo, "feature")
    assert clean["merged"] and clean["conflicts"] == []
    # now a real conflict: both branches change the same line
    path = os.path.join(repo, "rc_led.kicad_pro")
    view_git.checkout(repo, "feature")
    open(path, "w").write('{"meta": {"filename": "feature"}}\n')
    view_git.stage(repo, ["rc_led.kicad_pro"])
    view_git.commit(repo, "feature pro")
    view_git.checkout(repo, main)
    open(path, "w").write('{"meta": {"filename": "main"}}\n')
    view_git.stage(repo, ["rc_led.kicad_pro"])
    view_git.commit(repo, "main pro")
    out = view_git.merge(repo, "feature")
    assert out["merged"] is False and out["conflicts"] == ["rc_led.kicad_pro"] and out["merging"]
    assert "not merged automatically" in out["note"]
    with pytest.raises(view_git.GitError, match="resolve the merge conflicts"):
        view_git.commit(repo, "too early")
    st = view_git.merge_abort(repo)
    assert not st["merging"] and not st["files"]
    assert open(path).read() == '{"meta": {"filename": "main"}}\n'
    with pytest.raises(view_git.GitError, match="branch you are on"):
        view_git.merge(repo, main)


@needs_git
def test_user_text_never_becomes_a_git_option(repo):
    view_git.stage(repo, [SCH])
    view_git.commit(repo, "base")
    for bad in ("--upload-pack=touch x", "-x", "a..b", "a b", "x~1", "x:y", "", "a/.lock", None, 5):
        for fn in (view_git.checkout, view_git.merge, view_git.create_branch):
            with pytest.raises(view_git.GitError):
                fn(repo, bad)
    for bad in (["--all"], ["/etc/passwd"], ["../x"], ["a/../../x"], [":(top)x"], "x", [], [5]):
        with pytest.raises(view_git.GitError):
            view_git.stage(repo, bad)
        with pytest.raises(view_git.GitError):
            view_git.unstage(repo, bad)
    for bad in ("--output=x", "HEAD; rm -rf x", "$(x)", "master", ""):
        with pytest.raises(view_git.GitError):
            view_git.commit_documents(repo, bad, SCH, api)
    for url in ("file:///etc", "ext::sh -c x", "--upload-pack=x", "http://plain.example/x.git", "/local/path", ""):
        with pytest.raises(view_git.GitError, match="address must start"):
            view_git.clone(url, repo, "x")
    for name in ("../x", "a/b", ".hidden", "x" * 200, 5):     # refused before git runs: no network in tests
        with pytest.raises(view_git.GitError, match="name"):
            view_git.clone("https://example.invalid/repo.git", repo, name)
    with pytest.raises(view_git.GitError, match="already exists"):
        os.makedirs(os.path.join(repo, "taken"))
        view_git.clone("https://example.invalid/repo.git", repo, "taken")
    assert sorted(os.listdir(repo)) == sorted(set(os.listdir(repo)))            # nothing odd appeared
    assert not os.path.exists(os.path.join(repo, "x"))


@needs_git
def test_a_project_inside_a_larger_repository_is_left_alone(repo):
    inner = os.path.join(repo, "sub")
    os.makedirs(inner)
    shutil.copy(os.path.join(repo, SCH), inner)
    st = view_git.status(inner)
    assert st["nested"] and st["repo"] is False and st["auto"] is False
    assert not st.get("files")
    for write in (lambda: view_git.stage(inner, [SCH]), lambda: view_git.commit(inner, "inner")):
        with pytest.raises(view_git.GitError) as exc:
            write()
        assert 400 <= exc.value.status < 500
    assert not [f for f in view_git.status(repo)["files"] if f["staged"]]


@needs_git
def test_automatic_snapshots_can_be_switched_off(repo, monkeypatch):
    import netloom as ev
    for key in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM"):
        monkeypatch.delenv(key, raising=False)
    assert not view_git.auto_enabled(repo) and view_git.status(repo)["auto"] is False   # init leaves snapshots off
    assert view_git.set_auto(repo, True)["auto"] is True
    assert view_git.auto_enabled(repo)
    assert view_git.set_auto(repo, False)["auto"] is False
    ev.git_autocommit(repo)
    assert view_git.log(repo)["commits"] == []                   # nothing was committed behind the user's back
    with pytest.raises(view_git.GitError):
        view_git.set_auto(repo, "no")
    wire(repo, 0)                              # leaves version copies under .netloom/
    view_git.set_auto(repo, True)
    ev.git_autocommit(repo)
    (snap,) = view_git.log(repo)["commits"]
    assert snap["subject"].startswith("auto: snapshot") and SCH in snap["files"]
    tracked = subprocess.run(["git", "ls-files"], cwd=repo, capture_output=True, text=True).stdout.split()
    assert SCH in tracked and not [f for f in tracked if f.startswith(".netloom")]


# ---- import from other EDA tools ---------------------------------------------- #

EAGLE = os.path.join(ROOT, "samples", "eagle")


def test_import_requests_are_validated(proj, monkeypatch):
    monkeypatch.setenv("NETLOOM_ROOTS", os.path.dirname(proj))
    for body, word, status in (({}, "path", 400), ({"path": "/etc/hosts"}, "outside", 403),
                               ({"files": []}, "upload", 400),
                               ({"files": [{"name": "x.exe", "data": ""}]}, "not a design file", 400),
                               ({"files": [{"name": "../a.brd", "data": "***"}]}, "base64", 400),
                               ({"files": [{"name": "a.brd", "data": "QQ=="}, {"name": "A.BRD", "data": "QQ=="}]}, "same name", 400)):
        with pytest.raises(view_import.ImportError_, match=word) as err:
            view_import.run(proj, body)
        assert err.value.status == status
    assert sorted(os.listdir(os.path.dirname(proj))).count(os.path.basename(proj)) == 1
    assert not [n for n in os.listdir(os.path.dirname(proj)) if n.endswith(("-source", "-kicad"))]


@pytest.mark.skipif(not HAVE_CLI, reason="kicad-cli not installed")
def test_an_uploaded_eagle_pair_becomes_a_kicad_project_next_to_its_source(proj, monkeypatch, tmp_path):
    parent = str(tmp_path)                       # an empty parent: no leftover rc_divider-import* from other runs
    shutil.move(proj, os.path.join(parent, os.path.basename(proj)))
    proj = os.path.join(parent, os.path.basename(proj))
    monkeypatch.setenv("NETLOOM_ROOTS", parent)
    files = [{"name": name, "data": base64.b64encode(open(os.path.join(EAGLE, name), "rb").read()).decode()}
             for name in ("rc_divider.brd", "rc_divider.sch")]
    try:
        out = view_import.run(proj, {"files": files})
    except view_import.ImportError_ as exc:
        if exc.status == 501:
            pytest.skip(str(exc))
        raise
    target = out["project_dir"]
    folder = os.path.dirname(target)
    try:
        assert os.path.dirname(folder) == os.path.realpath(parent) and os.path.basename(folder) == "rc_divider-import"
        assert os.path.basename(target) == "rc_divider-kicad" and out["format"] == "EAGLE"
        assert sorted(n for n in os.listdir(folder) if not n.endswith("-kicad")) == ["rc_divider.brd", "rc_divider.sch"]
        made = sorted(os.listdir(target))
        assert "import-report.json" in made and any(n.endswith(".kicad_pro") for n in made)
        board = next(n for n in made if n.endswith(".kicad_pcb"))
        assert api.document(target, "pcb", board)["footprints"]
        again = view_import.run(proj, {"files": files})                               # a second import is numbered
        assert os.path.dirname(again["project_dir"]).endswith("rc_divider-import-2")
        shutil.rmtree(os.path.dirname(again["project_dir"]), ignore_errors=True)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


KICAD5 = os.path.join(ROOT, "tests", "fixtures", "kicad5")


def _k5_files(names):
    return [{"name": n, "data": base64.b64encode(open(os.path.join(KICAD5, n), "rb").read()).decode()}
            for n in names]


def _k5_parent(proj, monkeypatch, tmp_path):
    parent = str(tmp_path)
    shutil.move(proj, os.path.join(parent, os.path.basename(proj)))
    monkeypatch.setenv("NETLOOM_ROOTS", parent)
    return os.path.join(parent, os.path.basename(proj)), os.path.realpath(parent)


def _stub_import(monkeypatch, seen):
    def fake(source, *a, **k):
        seen.append(source)
        return {"project_dir": os.path.join(os.path.dirname(source), "demo-kicad"), "name": "demo",
                "format": "kicad5"}
    monkeypatch.setattr(view_import.foreign_import, "import_design", fake)


def test_a_kicad5_pro_path_is_imported_and_labelled(proj, monkeypatch, tmp_path):
    proj, parent = _k5_parent(proj, monkeypatch, tmp_path)
    for n in os.listdir(KICAD5):
        shutil.copy(os.path.join(KICAD5, n), parent)
    seen = []
    _stub_import(monkeypatch, seen)
    out = view_import.run(proj, {"path": os.path.join(parent, "demo.pro")})
    assert seen == [os.path.join(parent, "demo.pro")]
    assert out["ok"] and out["format"] == "KiCad 5" and out["name"] == "demo"
    assert out["project_dir"] == os.path.join(parent, "demo-kicad") and out["report"]["format"] == "kicad5"


def test_a_kicad5_upload_stores_all_companions_and_picks_the_pro(proj, monkeypatch, tmp_path):
    proj, parent = _k5_parent(proj, monkeypatch, tmp_path)
    names = ["demo.sch", "demo.kicad_pcb", "demo-cache.lib", "demo-rescue.lib", "demo.mod", "demo.pro"]
    assert len(names) <= view_import.FILES_MAX
    seen = []
    _stub_import(monkeypatch, seen)
    out = view_import.run(proj, {"files": _k5_files(names)})
    folder = os.path.join(parent, "demo-import")
    assert seen == [os.path.join(folder, "demo.pro")]
    assert sorted(os.listdir(folder)) == sorted(names)
    assert out["format"] == "KiCad 5" and set(out) == {"ok", "project_dir", "name", "format", "report"}


def test_a_kicad5_upload_without_pro_takes_the_legacy_sch_as_main_file(proj, monkeypatch, tmp_path):
    proj, parent = _k5_parent(proj, monkeypatch, tmp_path)
    seen = []
    _stub_import(monkeypatch, seen)
    # "demo-cache.lib" sorts before "demo.sch"; a library must never become the main file
    view_import.run(proj, {"files": _k5_files(["demo-cache.lib", "demo.mod", "demo.kicad_pcb", "demo.sch"])})
    assert seen == [os.path.join(parent, "demo-import", "demo.sch")]


def test_a_failed_kicad5_upload_import_removes_its_folder(proj, monkeypatch, tmp_path):
    proj, parent = _k5_parent(proj, monkeypatch, tmp_path)

    def boom(source, *a, **k):
        raise view_import.foreign_import.ForeignImportError("converter_failed", "no")
    monkeypatch.setattr(view_import.foreign_import, "import_design", boom)
    with pytest.raises(view_import.ImportError_) as err:
        view_import.run(proj, {"files": _k5_files(["demo.pro", "demo.sch"])})
    assert err.value.status == 422
    assert not [n for n in os.listdir(parent) if n.endswith("-import")]

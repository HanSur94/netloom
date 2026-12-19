"""Foreign-design import (EAGLE / Altium / EasyEDA -> KiCad project directory).

Tests that need KiCad are skipped when it is not installed; the others drive
the importer with a stub kicad-cli (NETLOOM_KICAD_CLI) / stub KiCad python.
"""

import json
import os
import shutil
import stat
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import foreign_import as fi  # noqa: E402
import view_projects  # noqa: E402

EAGLE = os.path.join(ROOT, "samples", "eagle")
KICAD5 = os.path.join(ROOT, "tests", "fixtures", "kicad5")
NAME = "rc_divider"


def _real_cli():
    try:
        return fi.find_kicad_cli()
    except fi.ForeignImportError:
        return None


needs_kicad = pytest.mark.skipif(_real_cli() is None, reason="KiCad (kicad-cli) not installed")

# A stub kicad-cli: `pcb import [--format F] -o OUT [--report-format json --report-file R] INPUT`.
STUB_OK = '''#!/usr/bin/env python3
import json, sys
a = sys.argv[1:]
if "--help" in a:
    print("Usage: kicad-cli %s [--help]\\n\\nSubcommands:\\n  %s" % (a[0], "import  x" if a[0] == "pcb" else "erc  y"))
    sys.exit(0)
out = a[a.index("-o") + 1]
open(out, "w").write("(kicad_pcb (version 20240108))\\n")
if "--report-file" in a:
    json.dump({"warnings": @WARNINGS@}, open(a[a.index("--report-file") + 1], "w"))
'''
STUB_PARTIAL_FAIL = '''#!/usr/bin/env python3
import sys
a = sys.argv[1:]
if "--help" in a:
    sys.exit(0)
open(a[a.index("-o") + 1], "w").write("partial")
open(a[a.index("-o") + 1] + ".tmp", "w").write("junk")
print("boom", file=sys.stderr)
sys.exit(2)
'''
STUB_NO_OUTPUT = '''#!/usr/bin/env python3
import sys
sys.exit(0)
'''
# a kicad-cli without `pcb import` (KiCad < 10): the pcbnew fallback is needed
STUB_OLD_CLI = '''#!/usr/bin/env python3
import sys
if "--help" in sys.argv:
    print("Usage: kicad-cli pcb [--help]\\n\\nSubcommands:\\n  drc  y\\n  export z")
sys.exit(0)
'''
# stand-in for KiCad's python: argv = script, format, source, output
STUB_PYTHON = '''#!/usr/bin/env python3
import sys
open(sys.argv[-1], "w").write("(kicad_pcb)")
'''


def stub(directory, name, body):
    path = os.path.join(directory, name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def work(monkeypatch):
    """(source dir with a copy of the sample pair, stub dir)."""
    base = os.path.realpath(tempfile.mkdtemp(prefix="foreign-"))
    src = os.path.join(base, "src")
    os.makedirs(src)
    for ext in (".brd", ".sch"):
        shutil.copy(os.path.join(EAGLE, NAME + ext), src)
    stubs = os.path.join(base, "stubs")
    os.makedirs(stubs)
    monkeypatch.delenv("NETLOOM_KICAD_CLI", raising=False)
    monkeypatch.delenv("NETLOOM_KICAD_PYTHON", raising=False)
    yield src, stubs
    shutil.rmtree(base, ignore_errors=True)


def snapshot(directory):
    out = {}
    for n in sorted(os.listdir(directory)):
        p = os.path.join(directory, n)
        out[n] = open(p, "rb").read() if os.path.isfile(p) else "<dir>"
    return out


def use_cli(monkeypatch, stubs, body, warnings="[]"):
    monkeypatch.setenv("NETLOOM_KICAD_CLI", stub(stubs, "kicad-cli", body.replace("@WARNINGS@", warnings)))


def write(directory, name, text, mode="w"):
    path = os.path.join(directory, name)
    with open(path, mode) as fh:
        fh.write(text)
    return path


# ---------------------------------------------------------------- detection

def test_sample_pair_is_eagle_board_and_schematic():
    assert fi.detect(os.path.join(EAGLE, NAME + ".brd")) == ("eagle", "board")
    assert fi.detect(os.path.join(EAGLE, NAME + ".sch")) == ("eagle", "schematic")


def test_non_eagle_non_kicad5_sch_is_unsupported(work):
    src, _ = work
    other = write(src, "other.sch", "just some text\n")
    with pytest.raises(fi.ForeignImportError) as e:
        fi.detect(other)
    assert e.value.code == "unsupported_type" and "unsupported" in str(e.value)


def test_kicad5_project_and_legacy_sch_are_detected(work):
    src, _ = work
    assert fi.FORMAT_LABEL["kicad5"] == "KiCad 5"
    assert fi.detect(os.path.join(KICAD5, "demo.pro"))[0] == "kicad5"
    assert fi.detect(os.path.join(KICAD5, "demo.sch"))[0] == "kicad5"
    legacy = write(src, "legacy.sch", "EESchema Schematic File Version 4\nEELAYER 30 0\nEELAYER END\n")
    assert fi.detect(legacy)[0] == "kicad5"


# ------------------------------------------------------------ KiCad 5 upgrade

# stub kicad-cli: `pcb|sch upgrade FILE`, `sym upgrade --force -o OUT SRC`, `fp upgrade --force -o DIR SRC`
STUB_K5 = '''#!/usr/bin/env python3
import os, sys
a = sys.argv[1:]
sub = a[0] + " " + a[1]
if sub == "pcb upgrade":
    if "@PCB@" == "fail":
        print("cannot upgrade", file=sys.stderr)
        sys.exit(1)
    open(a[-1], "w").write("(kicad_pcb (version 20240108))\\n")
elif sub == "sch upgrade":
    if "@SCH@" == "fail":
        print("cannot load legacy schematic", file=sys.stderr)
        sys.exit(1)
    open(os.path.splitext(a[-1])[0] + ".kicad_sch", "w").write("(kicad_sch (version 20240108))\\n")
elif sub == "sym upgrade":
    open(a[a.index("-o") + 1], "w").write("(kicad_symbol_lib (version 20240108))\\n")
elif sub == "fp upgrade":
    out = a[a.index("-o") + 1]
    os.makedirs(out)
    open(os.path.join(out, "R_0805.kicad_mod"), "w").write("(footprint \\"R_0805\\")\\n")
'''


def k5_cli(monkeypatch, stubs, sch="ok", pcb="ok"):
    use_cli(monkeypatch, stubs, STUB_K5.replace("@SCH@", sch).replace("@PCB@", pcb))


def tree_hashes(directory):
    import hashlib
    out = {}
    for base, _, names in os.walk(directory):
        for n in names:
            p = os.path.join(base, n)
            out[os.path.relpath(p, directory)] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    return out


@pytest.fixture
def k5(work):
    """(copy of the KiCad 5 fixture in a temp dir, stub dir)."""
    src, stubs = work
    for n in os.listdir(KICAD5):
        shutil.copy(os.path.join(KICAD5, n), src)
    return src, stubs


@pytest.mark.parametrize("given", ["demo.pro", "demo.sch"])
def test_kicad5_import_creates_the_copy_and_leaves_the_source_alone(k5, monkeypatch, given):
    src, stubs = k5
    k5_cli(monkeypatch, stubs)
    before, original = tree_hashes(src), tree_hashes(KICAD5)
    rep = fi.import_design(os.path.join(src, given))
    target = os.path.join(src, "demo-kicad")
    assert rep["project_dir"] == target and rep["format"] == "kicad5" and rep["name"] == "demo"
    assert os.path.isfile(os.path.join(target, "demo.kicad_pro"))
    assert json.load(open(os.path.join(target, fi.REPORT_NAME))) == rep
    after = tree_hashes(src)
    assert {k: v for k, v in after.items() if not k.startswith("demo-kicad")} == before
    assert tree_hashes(KICAD5) == original
    for key in ("name", "format", "project_dir", "sources", "documents", "missing", "warnings"):
        assert key in rep
    assert rep["missing"] == []


def test_kicad5_board_and_libraries_are_upgraded_and_wired_into_the_tables(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs)
    rep = fi.import_design(os.path.join(src, "demo.pro"))
    target = rep["project_dir"]
    assert open(os.path.join(target, "demo.kicad_pcb")).read().startswith("(kicad_pcb (version 20240108")
    assert rep["documents"]["board"]["converter"] == "kicad-cli"
    assert os.path.isfile(os.path.join(target, "libs", "demo-cache.converted.kicad_sym"))
    assert os.path.isfile(os.path.join(target, "libs", "demo-rescue.converted.kicad_sym"))
    assert os.path.isfile(os.path.join(target, "libs", "demo.pretty", "R_0805.kicad_mod"))
    sym = open(os.path.join(target, "sym-lib-table")).read()
    assert '(name "demo-cache")' in sym and "${KIPRJMOD}/libs/demo-cache.converted.kicad_sym" in sym
    fp = open(os.path.join(target, "fp-lib-table")).read()
    assert '(name "demo")' in fp and "${KIPRJMOD}/libs/demo.pretty" in fp
    assert not [n for n in os.listdir(os.path.join(target, "libs")) if n.endswith((".lib", ".mod"))]
    assert not os.path.exists(os.path.join(src, "libs"))


def test_kicad5_sch_upgrade_failure_keeps_the_legacy_schematic(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs, sch="fail")
    rep = fi.import_design(os.path.join(src, "demo.pro"))
    target = rep["project_dir"]
    assert os.path.isfile(os.path.join(target, "demo.sch"))
    assert open(os.path.join(target, "demo.sch")).read() == open(os.path.join(KICAD5, "demo.sch")).read()
    assert not [n for n in os.listdir(target) if n.endswith(".kicad_sch")]
    assert [(s["output"], s["outcome"]) for s in rep["schematics"]] == [("demo.sch", "legacy")]
    assert rep["schematics"][0]["reason"] and rep["warnings"]


def test_kicad5_sch_upgrade_success_replaces_the_legacy_schematic(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs)
    rep = fi.import_design(os.path.join(src, "demo.sch"))
    target = rep["project_dir"]
    assert os.path.isfile(os.path.join(target, "demo.kicad_sch"))
    assert not os.path.exists(os.path.join(target, "demo.sch"))
    assert [(s["output"], s["outcome"]) for s in rep["schematics"]] == [("demo.kicad_sch", "upgraded")]


def test_kicad5_hierarchical_sub_sheets_are_reported_individually(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs)
    with open(os.path.join(src, "demo.sch"), "a") as fh:
        fh.write('$Sheet\nS 1000 1000 500 500\nF0 "Sub" 50\nF1 "sub.sch" 50\n$EndSheet\n')
    shutil.copy(os.path.join(src, "demo.sch"), os.path.join(src, "sub.sch"))
    rep = fi.import_design(os.path.join(src, "demo.pro"))
    assert sorted(s["output"] for s in rep["schematics"]) == ["demo.kicad_sch", "sub.kicad_sch"]


def test_kicad5_without_board_or_libraries_lists_them_as_missing(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs)
    for n in ("demo.kicad_pcb", "demo.sch"):
        os.remove(os.path.join(src, n))
    rep = fi.import_design(os.path.join(src, "demo.pro"))
    assert rep["missing"] == ["board", "schematic"]


def test_kicad5_existing_target_is_untouched(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs)
    os.mkdir(os.path.join(src, "demo-kicad"))
    write(os.path.join(src, "demo-kicad"), "keep.txt", "x")
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, "demo.pro"))
    assert e.value.code == "target_exists"
    assert os.listdir(os.path.join(src, "demo-kicad")) == ["keep.txt"]


def test_kicad5_missing_kicad_cli(k5, monkeypatch):
    src, _ = k5
    monkeypatch.setenv("NETLOOM_KICAD_CLI", os.path.join(src, "no-such-cli"))
    before = snapshot(src)
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, "demo.pro"))
    assert e.value.code == "kicad_cli_not_found"
    assert snapshot(src) == before


def test_kicad5_board_upgrade_failure_leaves_nothing(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs, pcb="fail")
    before = snapshot(src)
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, "demo.sch"))
    assert e.value.code == "converter_failed" and "cannot upgrade" in e.value.message
    assert snapshot(src) == before


def test_kicad5_import_restores_the_cli_environment(k5, monkeypatch):
    src, stubs = k5
    k5_cli(monkeypatch, stubs)
    cli = os.environ["NETLOOM_KICAD_CLI"]
    fi.import_design(os.path.join(src, "demo.pro"), kicad_cli=cli)
    assert os.environ["NETLOOM_KICAD_CLI"] == cli
    shutil.rmtree(os.path.join(src, "demo-kicad"))
    monkeypatch.delenv("NETLOOM_KICAD_CLI")
    fi.import_design(os.path.join(src, "demo.sch"), kicad_cli=cli)
    assert "NETLOOM_KICAD_CLI" not in os.environ


def test_kicad5_cli_prints_one_json_object(k5):
    src, stubs = k5
    proc = run_cli(os.path.join(src, "demo.pro"), cli_stub(stubs, STUB_K5.replace("@SCH@", "ok").replace("@PCB@", "ok")))
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["project_dir"] == os.path.join(src, "demo-kicad")
    assert out["report"]["format"] == "kicad5" and out["report"]["schematics"]


@needs_kicad
def test_real_kicad_upgrades_the_kicad5_fixture(k5):
    from netloomcore.board import load as board_load
    src, _ = k5
    rep = fi.import_design(os.path.join(src, "demo.pro"))
    target = rep["project_dir"]
    pcb = os.path.join(target, "demo.kicad_pcb")
    text = open(pcb).read()
    assert "(module" not in text and "(version 2017" not in text[:300]
    assert len(board_load.load(pcb).footprints) == 2
    syms = open(os.path.join(target, "libs", "demo-cache.converted.kicad_sym")).read()
    assert '"R"' in syms
    assert "demo-cache" in open(os.path.join(target, "sym-lib-table")).read()
    assert rep["libraries"]["symbols"] == ["demo-cache", "demo-rescue"], rep["warnings"]
    assert rep["libraries"]["footprints"] == ["demo"], rep["warnings"]
    for s in rep["schematics"]:
        assert s["outcome"] in ("upgraded", "legacy")
        assert os.path.isfile(os.path.join(target, s["output"]))
    _assert_references_resolve(target, rep)


def _lib_table(path):
    import re
    return dict(re.findall(r'\(name "([^"]+)"\)\(type "[^"]*"\)\(uri "([^"]+)"\)', open(path).read()))


def _assert_references_resolve(target, rep):
    """Every symbol/footprint the design references exists in a registered library."""
    import re
    syms = _lib_table(os.path.join(target, "sym-lib-table"))
    fps = _lib_table(os.path.join(target, "fp-lib-table"))
    resolve = lambda uri: uri.replace("${KIPRJMOD}", target)

    sym_refs = set()
    for s in rep["schematics"]:
        text = open(os.path.join(target, s["output"])).read()
        if s["outcome"] == "legacy":
            sym_refs |= set(re.findall(r"^L (\S+) ", text, re.M))
        else:
            sym_refs |= set(re.findall(r'\(lib_id "([^"]+)"\)', text))
            embedded = set(re.findall(r'\(symbol "([^"]+:[^"]+)"', text.split("(lib_symbols", 1)[-1]))
            assert sym_refs <= embedded, "upgraded schematic lost symbols: %s" % (sym_refs - embedded)
    assert {"demo-cache:R", "demo-rescue:C-RESCUE-demo"} <= sym_refs, sym_refs
    for ref in sym_refs:
        nick, name = ref.split(":", 1)
        assert nick in syms, "%s not in sym-lib-table" % nick
        assert re.search(r'\(symbol "%s"' % re.escape(name), open(resolve(syms[nick])).read()), ref

    board = open(os.path.join(target, "demo.kicad_pcb")).read()
    fp_refs = set(re.findall(r'\(footprint "([^"]+:[^"]+)"', board))
    assert fp_refs == {"demo:R_0805", "demo:C_0805"}, fp_refs
    for ref in fp_refs:
        nick, name = ref.split(":", 1)
        assert nick in fps, "%s not in fp-lib-table" % nick
        assert os.path.isfile(os.path.join(resolve(fps[nick]), name + ".kicad_mod")), ref


def test_eagle_content_is_not_misdetected_by_a_kicad_looking_name(work):
    src, _ = work
    p = os.path.join(src, "eeschema-kicad_legacy.sch")
    shutil.copy(os.path.join(EAGLE, NAME + ".sch"), p)
    assert fi.detect(p) == ("eagle", "schematic")


def test_altium_and_easyeda_files_are_recognised(work):
    src, _ = work
    assert fi.detect(write(src, "a.PcbDoc", "x")) == ("altium", "board")
    assert fi.detect(write(src, "a.SchDoc", "x")) == ("altium", "schematic")
    assert fi.detect(write(src, "std.json", json.dumps({"docType": "3", "editorVersion": "6.5", "shape": []}))) \
        == ("easyeda", "board")
    assert fi.detect(write(src, "stdsch.json", json.dumps({"docType": "1", "editorVersion": "6.5", "shape": []}))) \
        == ("easyeda", "schematic")
    assert fi.detect(write(src, "pro.epro", "PK")) == ("easyeda_pro", "board")
    assert fi.detect(write(src, "prodoc.json", '["DOCTYPE","PCB","1.8"]\n["HEAD",{}]\n')) == ("easyeda_pro", "board")
    assert fi.detect(write(src, "prosch.json", '["DOCTYPE","SCH","1.1"]\n')) == ("easyeda_pro", "schematic")


def test_json_that_is_not_an_easyeda_export_is_unsupported(work):
    src, _ = work
    for name, text in (("a.json", '{"hello": 1}'), ("b.json", "not json"), ("c.json", "[1, 2]")):
        with pytest.raises(fi.ForeignImportError) as e:
            fi.detect(write(src, name, text))
        assert e.value.code == "unsupported_type"


def test_missing_and_unknown_files(work):
    src, _ = work
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, "nope.brd"))
    assert e.value.code == "source_missing"
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(write(src, "notes.txt", "hi"))
    assert e.value.code == "unsupported_type"
    assert snapshot(src).keys() == {NAME + ".brd", NAME + ".sch", "notes.txt"}


# ------------------------------------------------------------ stubbed import

def test_import_writes_project_dir_and_report_and_leaves_source_alone(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OK, warnings=json.dumps(["w one", "w two"]))
    before = snapshot(src)
    rep = fi.import_design(os.path.join(src, NAME + ".brd"))
    target = os.path.join(src, NAME + "-kicad")
    assert set(os.listdir(src)) == set(before) | {NAME + "-kicad"}
    assert all(open(os.path.join(src, n), "rb").read() == b for n, b in before.items())
    assert os.path.isfile(os.path.join(target, NAME + ".kicad_pro"))
    assert os.path.isfile(os.path.join(target, NAME + ".kicad_pcb"))
    assert rep["format"] == "eagle" and rep["project_dir"] == target
    assert rep["documents"]["board"]["converter"] == "kicad-cli"
    assert rep["documents"]["board"]["warnings"] == ["w one", "w two"]
    assert rep["warnings"] == ["w one", "w two"]
    assert os.path.join(src, NAME + ".brd") in rep["sources"]
    assert os.path.join(src, NAME + ".sch") in rep["sources"]
    stored = json.load(open(os.path.join(target, fi.REPORT_NAME)))
    assert stored == rep


def test_same_result_when_given_the_schematic(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OK, warnings="[]")
    rep = fi.import_design(os.path.join(src, NAME + ".sch"))
    assert os.path.isfile(os.path.join(src, NAME + "-kicad", NAME + ".kicad_pcb"))
    assert rep["documents"]["board"]["source"].endswith(NAME + ".brd")


def test_only_the_board_present_reports_the_missing_schematic(work, monkeypatch):
    src, stubs = work
    os.unlink(os.path.join(src, NAME + ".sch"))
    use_cli(monkeypatch, stubs, STUB_OK, warnings="[]")
    rep = fi.import_design(os.path.join(src, NAME + ".brd"))
    target = os.path.join(src, NAME + "-kicad")
    assert os.path.isfile(os.path.join(target, NAME + ".kicad_pro"))
    assert os.path.isfile(os.path.join(target, NAME + ".kicad_pcb"))
    assert rep["missing"] == ["schematic"]


def test_existing_target_dir_is_an_error_and_untouched(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OK, warnings="[]")
    target = os.path.join(src, NAME + "-kicad")
    os.makedirs(target)
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, NAME + ".brd"))
    assert e.value.code == "target_exists" and NAME + "-kicad" in str(e.value)
    write(target, "mine.txt", "keep")
    before = snapshot(src)
    with pytest.raises(fi.ForeignImportError):
        fi.import_design(os.path.join(src, NAME + ".brd"))
    assert snapshot(src) == before and snapshot(target) == {"mine.txt": b"keep"}


def test_converter_failure_with_partial_output_leaves_nothing(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_PARTIAL_FAIL)
    before = os.listdir(src)
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, NAME + ".brd"))
    assert e.value.code == "converter_failed" and "boom" in str(e.value)
    assert sorted(os.listdir(src)) == sorted(before)


def test_converter_success_without_output_is_its_own_error(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_NO_OUTPUT)
    before = os.listdir(src)
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, NAME + ".brd"))
    assert e.value.code == "no_output"
    assert sorted(os.listdir(src)) == sorted(before)


def test_kicad_cli_not_found(work, monkeypatch):
    src, _ = work
    monkeypatch.setenv("NETLOOM_KICAD_CLI", os.path.join(src, "no-such-cli"))
    monkeypatch.setattr(fi, "DEFAULT_KICAD_CLI", os.path.join(src, "no-such-cli"))
    monkeypatch.setenv("PATH", "")
    before = os.listdir(src)
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, NAME + ".brd"))
    assert e.value.code == "kicad_cli_not_found"
    assert sorted(os.listdir(src)) == sorted(before)


def test_old_cli_falls_back_to_pcbnew(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OLD_CLI)
    monkeypatch.setenv("NETLOOM_KICAD_PYTHON", stub(stubs, "kicad-python", STUB_PYTHON))
    rep = fi.import_design(os.path.join(src, NAME + ".brd"))
    assert rep["documents"]["board"]["converter"] == "pcbnew"
    assert os.path.isfile(os.path.join(src, NAME + "-kicad", NAME + ".kicad_pcb"))


def test_pcbnew_unavailable_when_the_fallback_is_needed(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OLD_CLI)
    monkeypatch.setenv("NETLOOM_KICAD_PYTHON", os.path.join(stubs, "no-python"))
    monkeypatch.setattr(fi, "DEFAULT_KICAD_PYTHON", os.path.join(stubs, "no-python"))
    before = os.listdir(src)
    with pytest.raises(fi.ForeignImportError) as e:
        fi.import_design(os.path.join(src, NAME + ".brd"))
    assert e.value.code == "pcbnew_unavailable"
    assert sorted(os.listdir(src)) == sorted(before)


def test_unsupported_kinds_fail_naming_the_format_and_create_nothing(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OK, warnings="[]")
    for name, text, fmt in (("a.SchDoc", "x", "Altium"),
                            ("p.json", '["DOCTYPE","SCH","1.1"]\n', "EasyEDA Pro"),
                            ("s.json", json.dumps({"docType": "1", "editorVersion": "6"}), "EasyEDA")):
        path = write(src, name, text)
        before = sorted(os.listdir(src))
        with pytest.raises(fi.ForeignImportError) as e:
            fi.import_design(path)
        assert e.value.code == "unsupported_type"
        assert "not supported for import" in str(e.value) and fmt in str(e.value)
        assert sorted(os.listdir(src)) == before


@pytest.mark.parametrize("name,text,fmt", [
    ("a.PcbDoc", "x", "altium"),
    ("std.json", json.dumps({"docType": "3", "editorVersion": "6"}), "easyeda"),
    ("pro.epro", "PK", "easyeda_pro"),
])
def test_other_working_formats_return_the_same_report_shape(work, monkeypatch, name, text, fmt):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OK, warnings=json.dumps(["careful"]))
    stem = name.rsplit(".", 1)[0]
    rep = fi.import_design(write(src, name, text))
    target = os.path.join(src, stem + "-kicad")
    assert rep["format"] == fmt
    assert rep["documents"]["board"]["converter"] == "kicad-cli"
    assert rep["warnings"] == ["careful"]
    assert os.path.isfile(os.path.join(target, stem + ".kicad_pcb"))
    assert json.load(open(os.path.join(target, fi.REPORT_NAME))) == rep


# ------------------------------------------------------------- real KiCad

def _sch_import_available():
    return fi.cli_has_import(_real_cli(), "sch")


@needs_kicad
@pytest.mark.parametrize("given", [".brd", ".sch"])
def test_real_kicad_imports_the_sample_pair(work, monkeypatch, given):
    src, _ = work
    before = snapshot(src)
    rep = fi.import_design(os.path.join(src, NAME + given))
    target = os.path.join(src, NAME + "-kicad")
    assert set(os.listdir(src)) == set(before) | {NAME + "-kicad"}
    assert all(open(os.path.join(src, n), "rb").read() == b for n, b in before.items())
    assert os.path.isfile(os.path.join(target, NAME + ".kicad_pro"))
    assert os.path.isfile(os.path.join(target, NAME + ".kicad_pcb"))
    assert rep["documents"]["board"]["converter"] == "kicad-cli"
    assert json.load(open(os.path.join(target, fi.REPORT_NAME))) == rep
    monkeypatch.setenv("NETLOOM_ROOTS", src)
    view_projects.invalidate()
    proj = {p["path"]: p for p in view_projects.scan([src])}[os.path.realpath(target)]
    assert proj["pcb"] == 1
    # KiCad 10.0.7 has no headless schematic importer (docs/foreign-import.md)
    if _sch_import_available():
        assert os.path.isfile(os.path.join(target, NAME + ".kicad_sch")) and proj["sch"] == 1
    else:
        assert proj["sch"] == 0
        assert rep["documents"]["schematic"]["converter"] is None


@needs_kicad
def test_real_kicad_output_loads_in_netloomcore(work):
    from netloomcore.board import load as board_load
    src, _ = work
    fi.import_design(os.path.join(src, NAME + ".brd"))
    board = board_load.load(os.path.join(src, NAME + "-kicad", NAME + ".kicad_pcb"))
    assert len(board.footprints) == 2
    if _sch_import_available():
        from netloomcore.schematic import load as sch_load
        sch_load.load(os.path.join(src, NAME + "-kicad", NAME + ".kicad_sch"))


@needs_kicad
def test_real_kicad_pcbnew_fallback_converts_the_board(work, monkeypatch):
    src, stubs = work
    use_cli(monkeypatch, stubs, STUB_OLD_CLI)
    try:
        fi.find_kicad_python()
    except fi.ForeignImportError:
        pytest.skip("KiCad python not available")
    rep = fi.import_design(os.path.join(src, NAME + ".brd"))
    assert rep["documents"]["board"]["converter"] == "pcbnew"
    assert os.path.getsize(os.path.join(src, NAME + "-kicad", NAME + ".kicad_pcb")) > 100


# --------------------------------------------------------------------- CLI

def run_cli(src_file, env_cli=None, extra_env=None):
    import subprocess
    env = dict(os.environ)
    env.pop("NETLOOM_KICAD_CLI", None)
    env.pop("NETLOOM_KICAD_PYTHON", None)
    if env_cli:
        env["NETLOOM_KICAD_CLI"] = env_cli
    env.update(extra_env or {})
    cmd = [sys.executable, os.path.join(ROOT, "scripts", "netloom", "foreign_import.py")]
    if src_file is not None:
        cmd.append(src_file)
    return subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


def cli_stub(stubs, body, warnings="[]"):
    return stub(stubs, "kicad-cli", body.replace("@WARNINGS@", warnings))


def test_cli_success_prints_one_json_object_with_dir_and_report(work):
    src, stubs = work
    proc = run_cli(os.path.join(src, NAME + ".brd"), cli_stub(stubs, STUB_OK, '["w1"]'))
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    target = os.path.join(src, NAME + "-kicad")
    assert out["project_dir"] == target
    report = out["report"]
    assert report["warnings"] == ["w1"]
    assert report["documents"]["board"]["converter"] == "kicad-cli"
    assert report["sources"]
    assert os.path.isfile(os.path.join(target, NAME + ".kicad_pro"))


@pytest.mark.parametrize("body", [STUB_PARTIAL_FAIL, STUB_NO_OUTPUT])
def test_cli_converter_failures_exit_1_and_leave_nothing(work, body):
    src, stubs = work
    before = sorted(os.listdir(src))
    proc = run_cli(os.path.join(src, NAME + ".brd"), cli_stub(stubs, body))
    assert proc.returncode == 1
    assert proc.stdout == ""
    err = json.loads(proc.stderr)["error"]
    assert err["code"] == "tool_error"
    assert err["message"]
    assert sorted(os.listdir(src)) == before


def test_cli_error_message_is_the_library_message(work):
    src, stubs = work
    os.mkdir(os.path.join(src, NAME + "-kicad"))
    proc = run_cli(os.path.join(src, NAME + ".brd"), cli_stub(stubs, STUB_OK))
    assert proc.returncode == 2
    assert proc.stdout == ""
    msg = json.loads(proc.stderr)["error"]["message"]
    assert "already exists" in msg and NAME + "-kicad" in msg


def test_cli_usage_errors_exit_2(work):
    src, stubs = work
    assert run_cli(None).returncode == 2
    missing = run_cli(os.path.join(src, "nope.brd"))
    assert missing.returncode == 2 and missing.stdout == ""
    assert json.loads(missing.stderr)["error"]["code"] == "file_not_found"
    legacy = write(src, "legacy.sch", "just some text\n")
    proc = run_cli(legacy, cli_stub(stubs, STUB_OK))
    assert proc.returncode == 2
    assert "not supported for import" in json.loads(proc.stderr)["error"]["message"]
    assert not os.path.exists(os.path.join(src, "legacy-kicad"))


def test_cli_missing_kicad_cli_exits_4(work):
    src, _ = work
    proc = run_cli(os.path.join(src, NAME + ".brd"), os.path.join(src, "no-such-cli"))
    assert proc.returncode == 4
    assert json.loads(proc.stderr)["error"]["code"] == "tool_missing"
    assert not os.path.exists(os.path.join(src, NAME + "-kicad"))


def test_cli_pcbnew_unavailable_exits_4(work):
    src, stubs = work
    proc = run_cli(os.path.join(src, NAME + ".brd"), cli_stub(stubs, STUB_OLD_CLI),
                   {"NETLOOM_KICAD_PYTHON": os.path.join(src, "no-such-python")})
    assert proc.returncode == 4
    assert json.loads(proc.stderr)["error"]["code"] == "tool_missing"


@needs_kicad
def test_cli_real_kicad_on_the_sample_pair(work):
    src, _ = work
    proc = run_cli(os.path.join(src, NAME + ".sch"))
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert os.path.isfile(os.path.join(out["project_dir"], NAME + ".kicad_pcb"))
    assert len(out["report"]["sources"]) == 2

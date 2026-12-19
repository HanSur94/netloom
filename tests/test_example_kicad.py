"""example_kicad: KiCad / foreign-format example -> plain design description."""

import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)

import example_kicad as ek  # noqa: E402
import foreign_import  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "example_kicad")
CONFIDENCE = ("high", "medium", "low")


def snapshot(directory):
    out = {}
    for base, _dirs, files in os.walk(directory):
        for n in files:
            p = os.path.join(base, n)
            out[os.path.relpath(p, directory)] = os.stat(p).st_mtime_ns
    return out


@pytest.fixture
def flat(tmp_path):
    dst = tmp_path / "flat"
    shutil.copytree(os.path.join(FIX, "flat"), dst)
    return str(dst)


def test_reads_schematic_parts_and_nets(flat):
    res = ek.read_kicad(os.path.join(flat, "rc_led.kicad_sch"))
    assert res["ok"] is True
    r = next(p for p in res["parts"] if p["lib_id"] == "Device:R")
    assert r["value"] and r["footprint"] == "Resistor_SMD:R_0805_2012Metric"
    assert all(p["confidence"] in CONFIDENCE for p in res["parts"])
    assert not any(p["reference"].startswith("#") for p in res["parts"])
    assert res["nets"]
    for net in res["nets"]:
        assert net["name"] and net["confidence"] in CONFIDENCE
        for c in net["connections"]:
            assert set(c) == {"reference", "pin"}
    refs = {c["reference"] for n in res["nets"] for c in n["connections"]}
    assert r["reference"] in refs


def test_reads_project_folder_and_pro(flat):
    a = ek.read_kicad(flat)
    b = ek.read_kicad(os.path.join(flat, "rc_led.kicad_pro"))
    assert a["ok"] and b["ok"]
    assert a["parts"] == b["parts"] and a["nets"] == b["nets"]
    assert a["parts"] == ek.read_kicad(os.path.join(flat, "rc_led.kicad_sch"))["parts"]


def test_project_finds_root_and_subsheet(tmp_path):
    dst = tmp_path / "hier"
    shutil.copytree(os.path.join(FIX, "hier"), dst)
    res = ek.read_kicad(str(dst))
    assert res["ok"]
    assert [s["file"] for s in res["sheets"]] == ["top.kicad_sch", "sub.kicad_sch"]
    assert res["parts"] and all(p["sheet"] == "/Power/" for p in res["parts"])
    assert all(n["name"] for n in res["nets"])


def test_missing_input_returns_error(tmp_path):
    res = ek.read_kicad(str(tmp_path / "nope.kicad_sch"))
    assert res["ok"] is False and res["error"]["code"] == "source_missing"


def test_reading_writes_nothing(flat):
    before = snapshot(flat)
    ek.read_kicad(flat)
    assert snapshot(flat) == before


def test_no_kicad_cli_needed(flat, monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(foreign_import, "find_kicad_cli",
                        lambda *a, **k: pytest.fail("kicad-cli used"))
    assert ek.read_kicad(flat)["ok"]


# ---- foreign sources ------------------------------------------------------- #

def _fake_import(seen):
    def fake(source, **kw):
        seen["dir"] = os.path.dirname(source)
        name = os.path.splitext(os.path.basename(source))[0]
        target = os.path.join(seen["dir"], name + "-kicad")
        os.makedirs(target)
        shutil.copy(os.path.join(FIX, "flat", "rc_led.kicad_sch"),
                    os.path.join(target, name + ".kicad_sch"))
        with open(os.path.join(target, name + ".kicad_pro"), "w") as fh:
            fh.write("{}")
        return {"project_dir": target, "format": "eagle", "warnings": ["w1"]}
    return fake


def test_foreign_converted_in_scratch_and_removed(tmp_path, monkeypatch):
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    src = src_dir / "board.sch"
    src.write_text("<eagle/>")
    proj = tmp_path / "project"
    proj.mkdir()
    (proj / "keep.kicad_sch").write_text("x")
    before = (snapshot(str(src_dir)), snapshot(str(proj)))
    seen = {}
    monkeypatch.setattr(foreign_import, "import_design", _fake_import(seen))
    res = ek.read_foreign(str(src))
    assert res["ok"] and res["parts"] and res["warnings"] == ["w1"]
    assert (snapshot(str(src_dir)), snapshot(str(proj))) == before
    assert not os.path.exists(seen["dir"])
    assert seen["dir"] != str(src_dir)


def test_foreign_copies_same_stem_companion(tmp_path, monkeypatch):
    (tmp_path / "b.sch").write_text("s")
    (tmp_path / "b.brd").write_text("b")
    (tmp_path / "other.brd").write_text("o")
    seen = {}

    def fake(source, **kw):
        seen["files"] = sorted(os.listdir(os.path.dirname(source)))
        return _fake_import({})(source)
    monkeypatch.setattr(foreign_import, "import_design", fake)
    assert ek.read_foreign(str(tmp_path / "b.sch"))["ok"]
    assert seen["files"] == ["b.brd", "b.sch"]


@pytest.mark.parametrize("code", ["converter_failed", "kicad_cli_not_found"])
def test_foreign_error_is_returned(tmp_path, monkeypatch, code):
    src = tmp_path / "b.sch"
    src.write_text("s")

    def boom(source, **kw):
        raise foreign_import.ForeignImportError(code, "it broke")
    monkeypatch.setattr(foreign_import, "import_design", boom)
    res = ek.read_foreign(str(src))
    assert res["ok"] is False
    assert res["error"] == {"code": code, "message": "it broke"}
    assert os.listdir(tmp_path) == ["b.sch"]


def test_foreign_missing_source(tmp_path):
    res = ek.read_foreign(str(tmp_path / "nope.sch"))
    assert res["ok"] is False and res["error"]["code"] == "source_missing"

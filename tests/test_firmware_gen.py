"""firmware_gen: pin map from the netlist, pins.h / platformio.ini, and
common.platformio() (all without kicad-cli or PlatformIO)."""

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import board_sync  # noqa: E402
import common  # noqa: E402
import firmware_gen as fg  # noqa: E402
import firmware_run as fr  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "firmware_blinky")


def _netlist(*nets):
    """nets: (name, [(ref, pin, function, pintype), ...])"""
    return {"components": [], "pins": {},
            "nets": [{"name": n, "nodes": list(nodes)} for n, nodes in nets]}


def _gpio(ref, function, pin="1"):
    return (ref, pin, function, "bidirectional")


# ---- common.platformio ------------------------------------------------------ #

def test_platformio_explicit_wins(monkeypatch):
    monkeypatch.setenv("NETLOOM_PIO", "/env/pio")
    assert common.platformio("/x/pio") == {"available": True, "path": "/x/pio"}


def test_platformio_env_before_path(monkeypatch):
    monkeypatch.setenv("NETLOOM_PIO", "/env/pio")
    monkeypatch.setattr(common.shutil, "which", lambda name: "/bin/pio")
    assert common.platformio() == {"available": True, "path": "/env/pio"}


def test_platformio_from_path(monkeypatch):
    monkeypatch.delenv("NETLOOM_PIO", raising=False)
    monkeypatch.setattr(common.shutil, "which", lambda name: "/bin/" + name)
    assert common.platformio() == {"available": True, "path": "/bin/pio"}


def test_platformio_missing_returns_hint_without_exit(monkeypatch):
    monkeypatch.delenv("NETLOOM_PIO", raising=False)
    monkeypatch.setattr(common.shutil, "which", lambda name: None)
    res = common.platformio()
    assert res["available"] is False
    assert "PlatformIO" in res["hint"] and "pip install platformio" in res["hint"]


# ---- fixture ---------------------------------------------------------------- #

def _fixture_netlist():
    with open(os.path.join(FIXTURE, "blinky.net"), encoding="utf-8") as fh:
        return board_sync.parse_netlist(fh.read())


def test_fixture_netlist_has_power_and_unconnected_pins():
    nl = _fixture_netlist()
    types = {n[3] for net in nl["nets"] for n in net["nodes"]}
    assert "power_in" in types
    assert any(net["name"].startswith("unconnected-") for net in nl["nets"])
    assert os.path.isfile(os.path.join(FIXTURE, "blinky.kicad_sch"))


def test_pin_map_fixture_lists_only_pc13():
    res = fg.pin_map(_fixture_netlist(), "U1", "stm32f103")
    assert res["ok"], res
    assert [(p["port"], p["net"], p["define"]) for p in res["pins"]] == [("PC13", "LED", "LED_PIN")]
    assert res["board"] == "bluepill_f103c8"


# ---- naming rules (synthetic netlists) -------------------------------------- #

def test_define_name_sanitised_and_upper():
    nl = _netlist(("btn-1/a b", [_gpio("U1", "PA0")]))
    res = fg.pin_map(nl, "U1", "stm32f103")
    assert res["pins"][0]["define"] == "BTN_1_A_B_PIN"


def test_port_from_function_with_alternates():
    nl = _netlist(("ADC", [_gpio("U1", "PA5/ADC5")]))
    assert fg.pin_map(nl, "U1", "stm32f103")["pins"][0]["port"] == "PA5"


def test_second_pin_on_same_net_gets_suffix_and_order_is_netlist_order():
    nl = _netlist(("BUS", [_gpio("U1", "PB1", "5"), _gpio("U1", "PA2", "6")]),
                  ("AAA", [_gpio("U1", "PC0", "7")]))
    res = fg.pin_map(nl, "U1", "stm32f103")
    assert [(p["port"], p["define"]) for p in res["pins"]] == [
        ("PB1", "BUS_PIN"), ("PA2", "BUS_PIN_2"), ("PC0", "AAA_PIN")]


def test_defines_stay_unique_when_names_collide():
    nl = _netlist(("A", [_gpio("U1", "PA0", "1"), _gpio("U1", "PA1", "2")]),
                  ("A_PIN", [_gpio("U1", "PA2", "3")]),
                  ("a-pin", [_gpio("U1", "PA3", "4")]))
    names = [p["define"] for p in fg.pin_map(nl, "U1", "stm32f103")["pins"]]
    assert len(names) == len(set(names)) == 4


def test_other_refs_and_power_and_nc_pins_are_left_out():
    nl = _netlist(("X", [_gpio("U2", "PA0"), _gpio("U1", "PA1")]),
                  ("+3V3", [("U1", "9", "VDD", "power_in")]),
                  ("unconnected-(U1-PA4)", [("U1", "4", "PA4", "bidirectional+no_connect")]),
                  ("", [_gpio("U1", "PA6")]),
                  ("RST", [("U1", "7", "NRST", "input")]))
    res = fg.pin_map(nl, "U1", "stm32f103")
    assert [p["port"] for p in res["pins"]] == ["PA1"]


# ---- refusals --------------------------------------------------------------- #

def test_chip_table():
    assert fg.CHIP_BOARDS == {"stm32f103": "bluepill_f103c8", "atmega328p": "uno",
                              "atmega2560": "megaatmega2560"}


def test_unknown_chip_refused_listing_all():
    res = fg.pin_map(_fixture_netlist(), "U1", "esp32")
    assert res["ok"] is False
    for chip in ("stm32f103", "atmega328p", "atmega2560"):
        assert chip in res["message"]


def test_unknown_ref_refused_listing_refs():
    res = fg.pin_map(_fixture_netlist(), "U9", "stm32f103")
    assert res["ok"] is False
    for ref in ("D1", "R1", "U1"):
        assert ref in res["message"]


# ---- files ------------------------------------------------------------------ #

def _project(tmp_path):
    proj = tmp_path / "blinky"
    shutil.copytree(FIXTURE, proj)
    return proj


def test_generate_writes_files_and_overwrites(tmp_path, monkeypatch):
    monkeypatch.setattr(fg.board_sync, "read_netlist",
                        lambda *a, **k: (_ for _ in ()).throw(board_sync.SyncError("no kicad-cli")))
    proj = _project(tmp_path)
    sch = str(proj / "blinky.kicad_sch")
    res = fg.generate(sch, "U1", "stm32f103")
    assert res["ok"], res
    pins_h = proj / "firmware" / "pins.h"
    ini = proj / "firmware" / "platformio.ini"
    assert "#define LED_PIN PC13" in pins_h.read_text()
    text = ini.read_text()
    assert "framework = arduino" in text and "board = bluepill_f103c8" in text

    pins_h.write_text("stale")
    ini.write_text("stale")
    assert fg.generate(sch, "U1", "stm32f103")["ok"]
    assert "#define LED_PIN PC13" in pins_h.read_text()
    assert "board = bluepill_f103c8" in ini.read_text()


def test_generate_refusal_writes_nothing(tmp_path):
    proj = _project(tmp_path)
    res = fg.generate(str(proj / "blinky.kicad_sch"), "U1", "esp32")
    assert res["ok"] is False
    assert not (proj / "firmware").exists()


def test_netlist_source_prefers_kicad_cli(tmp_path, monkeypatch):
    seen = []
    nl = _netlist(("CLI", [_gpio("U1", "PA0")]))
    monkeypatch.setattr(fg.common, "kicad_cli", lambda explicit=None: "/bin/kicad-cli")
    monkeypatch.setattr(fg.board_sync, "read_netlist",
                        lambda sch, cli=None: seen.append(sch) or nl)
    proj = _project(tmp_path)
    res = fg.generate(str(proj / "blinky.kicad_sch"), "U1", "stm32f103")
    assert res["ok"] and seen
    assert "#define CLI_PIN PA0" in (proj / "firmware" / "pins.h").read_text()


def test_netlist_falls_back_to_net_file(tmp_path, monkeypatch):
    monkeypatch.setattr(fg.common, "kicad_cli", lambda explicit=None: (_ for _ in ()).throw(SystemExit(1)))
    proj = _project(tmp_path)
    res = fg.generate(str(proj / "blinky.kicad_sch"), "U1", "stm32f103")
    assert res["ok"], res
    assert "LED_PIN PC13" in (proj / "firmware" / "pins.h").read_text()


def test_no_netlist_at_all_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(fg.common, "kicad_cli", lambda explicit=None: (_ for _ in ()).throw(SystemExit(1)))
    proj = _project(tmp_path)
    (proj / "blinky.net").unlink()
    res = fg.generate(str(proj / "blinky.kicad_sch"), "U1", "stm32f103")
    assert res["ok"] is False and "blinky.net" in res["message"]


@pytest.mark.skipif(not shutil.which("kicad-cli") and not os.path.isfile(common.DEFAULT_KICAD_CLI),
                    reason="kicad-cli not found")
def test_exported_netlist_matches_fixture_net():
    exported = board_sync.read_netlist(os.path.join(FIXTURE, "blinky.kicad_sch"))
    res = fg.pin_map(exported, "U1", "stm32f103")
    assert [p["port"] for p in res["pins"]] == ["PC13"]


# ---- write_source ------------------------------------------------------------ #

STANDIN_PIO = os.path.join(HERE, "standin_pio.py")
STANDIN_LW = os.path.join(HERE, "standin_labwired.py")
OUTSIDE = "outside"


def _snapshot(root):
    snap = {}
    for dirpath, _, names in os.walk(root):
        for n in names:
            p = os.path.join(dirpath, n)
            with open(p, "rb") as fh:
                snap[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return snap


def test_write_source_writes_main_cpp(tmp_path):
    res = fg.write_source(str(tmp_path), "firmware/src/main.cpp", "void setup(){}\n")
    assert res["ok"], res
    assert (tmp_path / "firmware" / "src" / "main.cpp").read_text() == "void setup(){}\n"


@pytest.mark.parametrize("rel", ["../x.cpp", "blinky.kicad_sch", "firmware/run.sh",
                                 "/etc/x.cpp", "firmware/../x.cpp", "firmware/a/../../x.cpp",
                                 "firmware", "firmware/", "src/main.cpp", "firmware/x.py",
                                 "firmware/noext", ""])
def test_write_source_refuses_path(tmp_path, rel):
    proj = tmp_path / "p"
    proj.mkdir()
    before = _snapshot(tmp_path)
    res = fg.write_source(str(proj), rel, "x")
    assert res["ok"] is False and res["message"]
    assert _snapshot(tmp_path) == before and not (proj / "firmware").exists()


def test_write_source_allows_each_extension(tmp_path):
    for ext in (".c", ".cpp", ".h", ".ini"):
        assert fg.write_source(str(tmp_path), "firmware/a" + ext, "x")["ok"]


def test_write_source_refuses_absolute_path_inside_project(tmp_path):
    target = tmp_path / "firmware" / "main.cpp"
    assert fg.write_source(str(tmp_path), str(target), "x")["ok"] is False
    assert not target.exists()


def test_write_source_size_limit(tmp_path):
    assert fg.write_source(str(tmp_path), "firmware/a.c", "x" * (256 * 1024))["ok"]
    res = fg.write_source(str(tmp_path), "firmware/b.c", "x" * (256 * 1024 + 1))
    assert res["ok"] is False and not (tmp_path / "firmware" / "b.c").exists()
    # the limit counts bytes, not characters
    assert fg.write_source(str(tmp_path), "firmware/c.c", "é" * (128 * 1024 + 1))["ok"] is False


def test_write_source_refuses_symlinked_directory(tmp_path):
    outside = tmp_path / OUTSIDE
    outside.mkdir()
    proj = tmp_path / "p"
    (proj / "firmware").mkdir(parents=True)
    os.symlink(outside, proj / "firmware" / "src")
    for rel in ("firmware/src/main.cpp", "firmware/src/new/main.cpp"):
        assert fg.write_source(str(proj), rel, "x")["ok"] is False
    assert os.listdir(outside) == []


def test_write_source_refuses_symlinked_target_and_firmware_dir(tmp_path):
    outside = tmp_path / OUTSIDE
    outside.mkdir()
    (outside / "victim.cpp").write_text("keep")
    proj = tmp_path / "p"
    (proj / "firmware").mkdir(parents=True)
    os.symlink(outside / "victim.cpp", proj / "firmware" / "main.cpp")
    assert fg.write_source(str(proj), "firmware/main.cpp", "x")["ok"] is False
    assert (outside / "victim.cpp").read_text() == "keep"
    proj2 = tmp_path / "q"
    proj2.mkdir()
    os.symlink(outside, proj2 / "firmware")
    assert fg.write_source(str(proj2), "firmware/a.c", "x")["ok"] is False
    assert not (outside / "a.c").exists()


def test_write_source_keeps_symlink_inside_firmware(tmp_path):
    (tmp_path / "firmware" / "real").mkdir(parents=True)
    os.symlink(tmp_path / "firmware" / "real", tmp_path / "firmware" / "link")
    assert fg.write_source(str(tmp_path), "firmware/link/a.c", "x")["ok"]


# ---- build with the pio stand-in --------------------------------------------- #

def _exe(path, standin):
    path.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, standin))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def pio(tmp_path, monkeypatch):
    monkeypatch.setenv("NETLOOM_PIO", _exe(tmp_path / "bin_pio", STANDIN_PIO))
    monkeypatch.setenv("STANDIN_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.delenv("STANDIN_MODE", raising=False)
    return tmp_path / "calls.jsonl"


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.setattr(fg.board_sync, "read_netlist",
                        lambda *a, **k: (_ for _ in ()).throw(board_sync.SyncError("no kicad-cli")))
    d = tmp_path / "work" / "blinky"
    shutil.copytree(FIXTURE, d)
    (d / "blinky.kicad_pcb").write_text("(kicad_pcb)\n")
    (d / "blinky.kicad_pro").write_text("[]\n")
    assert fg.generate(str(d / "blinky.kicad_sch"), "U1", "stm32f103")["ok"]
    assert fg.write_source(str(d), "firmware/src/main.cpp", "void setup(){}\n")["ok"]
    return d


def test_build_success_returns_elf_and_calls_pio_run(proj, pio):
    res = fg.build(str(proj))
    assert res["ok"], res
    assert res["elf"] == os.path.join(os.path.realpath(proj), "firmware", ".pio", "build",
                                      "stm32f103", "firmware.elf")
    assert os.path.isfile(res["elf"])
    call = json.loads(pio.read_text().splitlines()[0])
    assert call["argv"] == ["run", "-d", "firmware"]
    assert os.path.realpath(call["cwd"]) == os.path.realpath(proj)


def test_build_touches_only_firmware(proj, pio):
    prefix = "firmware" + os.sep
    before = _snapshot(proj)
    assert fg.build(str(proj))["ok"]
    after = _snapshot(proj)
    assert {k: v for k, v in after.items() if not k.startswith(prefix)} == before_outside(before, prefix)
    assert set(after) - set(before) == {os.path.join("firmware", ".pio", "build", "stm32f103",
                                                      "firmware.elf")}
    for ext in (".kicad_sch", ".kicad_pcb", ".kicad_pro"):
        assert before["blinky" + ext] == after["blinky" + ext]


def before_outside(snap, prefix):
    return {k: v for k, v in snap.items() if not k.startswith(prefix)}


def test_build_compiler_errors_are_file_line_message(proj, pio, monkeypatch):
    monkeypatch.setenv("STANDIN_MODE", "errors")
    res = fg.build(str(proj))
    assert res["ok"] is False and res["error"] == "build_failed"
    assert res["errors"] == ["src/main.cpp:10: 'foo0' was not declared in this scope",
                             "src/main.cpp:11: 'foo1' was not declared in this scope"]


def test_build_errors_capped_at_20(proj, pio, monkeypatch):
    monkeypatch.setenv("STANDIN_MODE", "errors")
    monkeypatch.setenv("STANDIN_ERRORS", "35")
    res = fg.build(str(proj))
    assert len(res["errors"]) == 20 and res["errors"][0].startswith("src/main.cpp:10:")


def test_build_failure_without_compiler_errors(proj, pio, monkeypatch):
    monkeypatch.setenv("STANDIN_MODE", "fail")
    res = fg.build(str(proj))
    assert res["ok"] is False and res["errors"] == [] and "Could not find" in res["message"]


def test_build_without_elf_fails(proj, pio, monkeypatch):
    monkeypatch.setenv("STANDIN_MODE", "no-elf")
    res = fg.build(str(proj))
    assert res["ok"] is False and res["error"] == "no_elf"


def test_build_timeout_is_900_seconds(proj, pio, monkeypatch):
    assert fg.BUILD_TIMEOUT == 900
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(fg.subprocess, "run", fake_run)
    res = fg.build(str(proj))
    assert seen["timeout"] == 900
    assert res["ok"] is False and res["error"] == "timeout" and "900" in res["message"]


def test_build_timeout_really_returns(proj, pio, monkeypatch):
    monkeypatch.setenv("STANDIN_MODE", "hang")
    res = fg.build(str(proj), timeout=1)
    assert res["ok"] is False and res["error"] == "timeout"


def test_build_without_pio_is_tool_missing(proj, monkeypatch):
    monkeypatch.delenv("NETLOOM_PIO", raising=False)
    monkeypatch.setattr(common.shutil, "which", lambda name: None)
    res = fg.build(str(proj))
    assert res["ok"] is False and res["error"] == "tool_missing"
    assert "PlatformIO" in res["message"] and "pip install platformio" in res["message"]


def test_build_unrunnable_pio_is_tool_missing(proj, monkeypatch):
    monkeypatch.setenv("NETLOOM_PIO", str(proj / "does-not-exist"))
    res = fg.build(str(proj))
    assert res["ok"] is False and res["error"] == "tool_missing"
    assert "pip install platformio" in res["message"]


def test_build_without_generated_firmware_is_refused(tmp_path, pio):
    res = fg.build(str(tmp_path))
    assert res["ok"] is False and res["error"] == "no_firmware"


def test_build_elf_is_accepted_by_validate_setup(proj, pio, tmp_path, monkeypatch):
    monkeypatch.setenv("NETLOOM_LABWIRED", _exe(tmp_path / "labwired", STANDIN_LW))
    chips = fr.list_chips()
    assert chips["ok"], chips
    built = fg.build(str(proj))
    setup = fr.validate_setup({"elf": built["elf"], "chip": "stm32f103", "reference": "U1",
                               "run_length": 0.1}, str(proj), chips["chips"])
    assert setup["elf"] == built["elf"] and setup["reference"] == "U1"

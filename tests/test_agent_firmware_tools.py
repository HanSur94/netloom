"""firmware.pin-map, firmware.write-file and firmware.build: the agent's firmware
authoring tools, compact and never raising (PlatformIO and LabWired are stand-ins)."""
import hashlib
import os
import shutil
import stat
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "netloom"))
import agent_core  # noqa: E402
import board_sync  # noqa: E402
import edit_session  # noqa: E402
import firmware_gen  # noqa: E402
import firmware_run  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "firmware_blinky")
STANDIN_PIO = os.path.join(HERE, "standin_pio.py")
STANDIN_LW = os.path.join(HERE, "standin_labwired.py")
PIN_MAP, WRITE, BUILD = "firmware.pin-map", "firmware.write-file", "firmware.build"
TOOLS = (PIN_MAP, WRITE, BUILD)


def _exe(path, standin):
    path.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, standin))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.setattr(firmware_gen.board_sync, "read_netlist",
                        lambda *a, **k: (_ for _ in ()).throw(board_sync.SyncError("no kicad-cli")))
    d = tmp_path / "work" / "blinky"
    shutil.copytree(FIXTURE, d)
    return str(d)


@pytest.fixture
def pio(tmp_path, monkeypatch):
    monkeypatch.setenv("NETLOOM_PIO", _exe(tmp_path / "bin_pio", STANDIN_PIO))
    monkeypatch.delenv("STANDIN_MODE", raising=False)


def _snapshot(root):
    snap = {}
    for dirpath, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d != ".netloom"]       # the project lock file
        for n in names:
            p = os.path.join(dirpath, n)
            with open(p, "rb") as fh:
                snap[os.path.relpath(p, root)] = hashlib.sha256(fh.read()).hexdigest()
    return snap


def _ready(proj):
    """pins.h / platformio.ini / main.cpp in place, so a build can run."""
    assert agent_core.execute_tool(proj, PIN_MAP, {"ref": "U1", "chip": "stm32f103"})["ok"]
    assert agent_core.execute_tool(proj, WRITE, {"path": "firmware/src/main.cpp",
                                                 "text": "void setup(){}\n"})["ok"]


def _schema(name, **kw):
    return next((t["function"] for t in agent_core.tool_schemas(**kw)
                 if t["function"]["name"] == name), None)


# ---- schemas and lists -------------------------------------------------------

def test_schemas():
    for name, props in ((PIN_MAP, {"ref", "chip"}), (WRITE, {"path", "text"}), (BUILD, set())):
        schema = _schema(name)
        assert schema["description"]
        assert set(schema["parameters"]["properties"]) == props


def test_ask_turns_do_not_offer_them():
    for name in TOOLS:
        assert name in agent_core.EXTRA_TOOLS
        assert name not in agent_core.ASK_TOOLS
        assert _schema(name, ask=True) is None


def test_only_build_runs_unlocked():
    assert BUILD in agent_core.UNLOCKED_TOOLS
    assert WRITE not in agent_core.UNLOCKED_TOOLS


def test_activity_labels():
    for name in TOOLS:
        assert agent_core.activity_of(name, {})["label"] not in ("", "working")


# ---- firmware.pin-map --------------------------------------------------------

def test_pin_map_maps_pc13_and_writes_files(proj):
    out = agent_core.execute_tool(proj, PIN_MAP, {"ref": "U1", "chip": "stm32f103"})
    assert out["ok"] is True
    assert [(p["port"], p["net"]) for p in out["pins"]] == [("PC13", "LED")]
    assert "VCC" not in str(out) and "GND" not in str(out)
    with open(os.path.join(proj, "firmware", "pins.h")) as fh:
        assert "#define LED_PIN PC13  // net LED" in fh.read().splitlines()
    with open(os.path.join(proj, "firmware", "platformio.ini")) as fh:
        text = fh.read()
    assert "[env:stm32f103]" in text and "board = bluepill_f103c8" in text


def test_pin_map_unknown_chip_lists_chips(proj):
    out = agent_core.execute_tool(proj, PIN_MAP, {"ref": "U1", "chip": "esp32"})
    assert out["ok"] is False
    assert "stm32f103" in out["error"]["message"] and "atmega328p" in out["error"]["message"]
    assert not os.path.exists(os.path.join(proj, "firmware"))


def test_pin_map_unknown_ref_lists_refs(proj):
    out = agent_core.execute_tool(proj, PIN_MAP, {"ref": "U9", "chip": "stm32f103"})
    assert out["ok"] is False
    assert out["error"]["code"] == "unknown_ref"
    for ref in ("D1", "R1", "U1"):
        assert ref in out["error"]["message"]


def test_pin_map_with_several_schematics_uses_the_one_with_the_ref(proj):
    with open(os.path.join(proj, "other.kicad_sch"), "w") as fh:
        fh.write("(kicad_sch)\n")
    out = agent_core.execute_tool(proj, PIN_MAP, {"ref": "U1", "chip": "stm32f103"})
    assert out["ok"] is True and out["pins"][0]["port"] == "PC13"


@pytest.mark.parametrize("args", [{}, {"ref": "U1"}, {"ref": 3, "chip": None},
                                  {"ref": ["U1"], "chip": {}}])
def test_pin_map_bad_arguments_do_not_raise(proj, args):
    out = agent_core.execute_tool(proj, PIN_MAP, args)
    assert out["ok"] is False and out["error"]


def test_pin_map_without_schematic(tmp_path):
    out = agent_core.execute_tool(str(tmp_path), PIN_MAP, {"ref": "U1", "chip": "stm32f103"})
    assert out["ok"] is False and out["error"]


# ---- firmware.write-file -----------------------------------------------------

def test_write_file_writes_without_staging(proj):
    out = agent_core.execute_tool(proj, WRITE, {"path": "firmware/src/main.cpp",
                                                "text": "void setup(){}\n"})
    assert out["ok"] is True
    with open(os.path.join(proj, "firmware", "src", "main.cpp")) as fh:
        assert fh.read() == "void setup(){}\n"
    assert sorted(set(os.listdir(proj)) - {".netloom"}) == [
        "blinky.kicad_sch", "blinky.net", "firmware"]
    ghosts = agent_core.execute_tool(proj, "agent.ghosts", {"action": "list"})
    assert not ghosts.get("ghosts")


@pytest.mark.parametrize("path", ["../x.cpp", "blinky.kicad_sch", "firmware/run.sh"])
def test_write_file_refuses_bad_paths(proj, path):
    before = _snapshot(os.path.dirname(proj))
    out = agent_core.execute_tool(proj, WRITE, {"path": path, "text": "x"})
    assert out["ok"] is False and out["error"]
    assert _snapshot(os.path.dirname(proj)) == before


def test_write_file_refused_in_ask_turn(proj):
    before = _snapshot(proj)
    out = agent_core.execute_tool(proj, WRITE, {"path": "firmware/src/main.cpp", "text": "x"},
                                  read_only=True)
    assert out["ok"] is False and "read-only" in out["error"]
    assert _snapshot(proj) == before


@pytest.mark.parametrize("args", [{}, {"path": "firmware/a.c"}, {"path": 3, "text": "x"},
                                  {"path": "firmware/a.c", "text": 5}])
def test_write_file_bad_arguments_do_not_raise(proj, args):
    out = agent_core.execute_tool(proj, WRITE, args)
    assert out["ok"] is False and out["error"]


# ---- firmware.build ----------------------------------------------------------

def test_build_returns_elf_without_the_project_lock(proj, pio, monkeypatch):
    _ready(proj)

    def boom(*a, **k):
        raise AssertionError("project lock taken")
    monkeypatch.setattr(edit_session, "project_lock", boom)
    out = agent_core.execute_tool(proj, BUILD, {})
    assert out["ok"] is True
    assert out["elf"].endswith("firmware.elf") and os.path.isfile(out["elf"])


def test_build_elf_passes_run_firmware_validation(proj, pio, tmp_path, monkeypatch):
    _ready(proj)
    monkeypatch.setenv("NETLOOM_LABWIRED", _exe(tmp_path / "labwired", STANDIN_LW))
    reached = {}

    def fake_run(project_dir, rel, setup, choices=None, limit=None, **kw):
        reached["setup"] = setup
        return {"ok": True, "serial_text": "", "net_series": {}}
    monkeypatch.setattr(firmware_run, "run", fake_run)
    built = agent_core.execute_tool(proj, BUILD, {})
    out = agent_core.execute_tool(proj, "design.run-firmware", {
        "file": "blinky.kicad_sch", "elf": built["elf"], "chip": "stm32f103",
        "reference": "U1", "run_length": 0.1})
    assert out["ok"] is True, out
    assert reached["setup"]["elf"] == built["elf"] and reached["setup"]["reference"] == "U1"


def test_build_errors_are_file_line_message_capped(proj, pio, monkeypatch):
    _ready(proj)
    monkeypatch.setenv("STANDIN_MODE", "errors")
    monkeypatch.setenv("STANDIN_ERRORS", "35")
    out = agent_core.execute_tool(proj, BUILD, {})
    assert out["ok"] is False and out["error"]["code"] == "build_failed"
    assert len(out["errors"]) == 20
    assert out["errors"][0] == "src/main.cpp:10: 'foo0' was not declared in this scope"


def test_build_without_pio(proj, monkeypatch):
    _ready(proj)
    monkeypatch.delenv("NETLOOM_PIO", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")
    out = agent_core.execute_tool(proj, BUILD, {})
    assert out["ok"] is False and out["error"]["code"] == "tool_missing"
    assert "PlatformIO" in out["error"]["message"]
    assert "pip install platformio" in out["error"]["message"]


def test_build_without_firmware_does_not_raise(tmp_path, pio):
    out = agent_core.execute_tool(str(tmp_path), BUILD, {"junk": 1})
    assert out["ok"] is False and out["error"]["code"] == "no_firmware"

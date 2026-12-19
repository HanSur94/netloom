"""design.run-firmware: a firmware co-simulation run for the agent, compact and never raising."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "scripts", "netloom"))
import agent_core  # noqa: E402
import firmware_run  # noqa: E402
import view_sim  # noqa: E402

TOOL = "design.run-firmware"
SETUP = {"elf": "fw.elf", "chip": "stm32f103", "reference": "U1",
         "coupling_step": 1e-5, "run_length": 0.01, "pins": []}
NO_LABWIRED = "labwired not found"


def _project(tmp_path, saved=False):
    (tmp_path / "fw.elf").write_bytes(b"\x7fELF")
    (tmp_path / "a.kicad_sch").write_text("(kicad_sch)")
    if saved:
        firmware_run.save_setup(str(tmp_path), SETUP, {"U2": "x"})
    return str(tmp_path)


def _result():
    return {"ok": True, "serial_text": "\n".join("line %d" % i for i in range(50)),
            "net_series": {"OUT": {"t": [0, 1, 2], "v": [1.0, 3.0, 2.0]},
                           "EMPTY": {"t": [], "v": []}},
            "fidelity_notes": ["n"], "sim_time_reached": 0.01}


def _chips(monkeypatch, chips=("stm32f103",)):
    monkeypatch.setattr(firmware_run, "list_chips",
                        lambda *a, **k: {"ok": True, "chips": list(chips)})


def _no_labwired(monkeypatch):
    monkeypatch.setattr(firmware_run.common, "labwired", lambda explicit=None: {
        "available": False, "hint": NO_LABWIRED})
    monkeypatch.setattr(firmware_run, "list_chips", lambda *a, **k: {
        "ok": False, "error": {"code": "tool_missing", "message": NO_LABWIRED}})


def test_schema_and_lists():
    schema = next(t["function"] for t in agent_core.tool_schemas()
                  if t["function"]["name"] == TOOL)
    assert schema["description"]
    props = schema["parameters"]["properties"]
    for key in ("elf", "chip", "reference", "coupling_step", "cpu_hz", "run_length",
                "pins", "file", "choices", "time_limit"):
        assert key in props
    assert not schema["parameters"].get("required")
    assert TOOL in agent_core.READONLY_TOOLS and TOOL in agent_core.ASK_TOOLS
    assert TOOL in agent_core.UNLOCKED_TOOLS
    assert TOOL in [t["function"]["name"] for t in agent_core.tool_schemas(ask=True)]


def test_activity_and_pane():
    act = agent_core.activity_of(TOOL, {})
    assert act["label"] == "running the firmware"
    assert act["place"]["pane"] == "sim"


def test_saved_setup_runs_run_saved(monkeypatch, tmp_path):
    root = _project(tmp_path, saved=True)
    seen = {}

    def run_saved(r, rel, time_limit=None, explicit=None):
        seen.update(root=r, rel=rel, limit=time_limit)
        return _result()
    monkeypatch.setattr(firmware_run, "run_saved", run_saved)
    out = agent_core.execute_tool(root, TOOL, {"file": "a.kicad_sch", "time_limit": 5})
    assert out["ok"] is True
    assert seen == {"root": root, "rel": "a.kicad_sch", "limit": 5}
    assert out["serial"] == ["line %d" % i for i in range(30, 50)]
    assert out["nets"]["OUT"] == {"min": 1.0, "max": 3.0, "final": 2.0}
    assert out["nets"]["EMPTY"] == {"min": None, "max": None, "final": None}
    assert "net_series" not in out and "serial_text" not in out


def test_default_file_is_the_main_schematic(monkeypatch, tmp_path):
    root = _project(tmp_path, saved=True)
    seen = []
    monkeypatch.setattr(firmware_run, "run_saved",
                        lambda r, rel, *a, **k: seen.append(rel) or _result())
    assert agent_core.execute_tool(root, TOOL, {})["ok"] is True
    assert seen == ["a.kicad_sch"]


def test_explicit_setup_is_validated_and_run(monkeypatch, tmp_path):
    root = _project(tmp_path)
    _chips(monkeypatch)
    seen = {}

    def run(r, rel, setup, choices=None, time_limit=None, explicit=None):
        seen.update(rel=rel, setup=setup, choices=choices)
        return _result()

    def run_saved(*a, **k):
        raise AssertionError("the saved setup must not be used")
    monkeypatch.setattr(firmware_run, "run", run)
    monkeypatch.setattr(firmware_run, "run_saved", run_saved)
    out = agent_core.execute_tool(root, TOOL, dict(SETUP, choices={"U2": "m"}))
    assert out["ok"] is True
    assert seen["setup"]["chip"] == "stm32f103" and seen["setup"]["reference"] == "U1"
    assert seen["setup"]["elf"] == os.path.realpath(os.path.join(root, "fw.elf"))
    assert seen["choices"] == {"U2": "m"}
    assert not os.path.exists(os.path.join(root, firmware_run.SETUP_FILE))   # not saved


def test_invalid_setup_is_an_error_result(monkeypatch, tmp_path):
    root = _project(tmp_path)
    _chips(monkeypatch)
    out = agent_core.execute_tool(root, TOOL, dict(SETUP, chip="nope"))
    assert out["ok"] is False and "nope" in out["error"]
    out = agent_core.execute_tool(root, TOOL, {"chip": "stm32f103"})   # partial setup
    assert out["ok"] is False and "elf" in out["error"]


def test_missing_labwired_with_arguments(monkeypatch, tmp_path):
    root = _project(tmp_path)
    _no_labwired(monkeypatch)
    out = agent_core.execute_tool(root, TOOL, dict(SETUP))
    assert out == {"ok": False, "error": NO_LABWIRED}


def test_missing_labwired_with_saved_setup(monkeypatch, tmp_path):
    root = _project(tmp_path, saved=True)
    _no_labwired(monkeypatch)
    out = agent_core.execute_tool(root, TOOL, {})
    assert out == {"ok": False, "error": NO_LABWIRED}


def test_unsupported_part_is_an_error_result(monkeypatch, tmp_path):
    root = _project(tmp_path)
    _chips(monkeypatch)

    def run(*a, **k):
        raise view_sim.SimError(400, "U3 is an opamp subcircuit and cannot be co-simulated")
    monkeypatch.setattr(firmware_run, "run", run)
    out = agent_core.execute_tool(root, TOOL, dict(SETUP))
    assert out["ok"] is False and "opamp" in out["error"]


def test_setup_error_from_build_is_an_error_result(monkeypatch, tmp_path):
    root = _project(tmp_path)
    _chips(monkeypatch)

    def run(*a, **k):
        raise firmware_run.SetupError("a pad drives more than one net")
    monkeypatch.setattr(firmware_run, "run", run)
    out = agent_core.execute_tool(root, TOOL, dict(SETUP))
    assert out == {"ok": False, "error": "a pad drives more than one net"}


def test_failed_run_message_becomes_error(monkeypatch, tmp_path):
    root = _project(tmp_path, saved=True)
    monkeypatch.setattr(firmware_run, "run_saved", lambda *a, **k: {
        "ok": False, "message": "labwired timed out after 30 s"})
    out = agent_core.execute_tool(root, TOOL, {})
    assert out == {"ok": False, "error": "labwired timed out after 30 s"}


def test_no_saved_setup_and_no_arguments(tmp_path):
    root = _project(tmp_path)
    out = agent_core.execute_tool(root, TOOL, {})
    assert out["ok"] is False
    assert "setup" in out["error"] and "elf" in out["error"]

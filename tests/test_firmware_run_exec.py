"""Firmware run, execution side: saved setup, `labwired test` run, result reading.
The executable is tests/standin_labwired.py behind a small shell wrapper."""

import json
import os
import stat
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import firmware_run as fr  # noqa: E402
import test_firmware_run_build as tb  # noqa: E402
from test_firmware_run_build import needs_tools, project, circuit, net_of, setup_for  # noqa: E402,F401

STANDIN = os.path.join(HERE, "standin_labwired.py")


@pytest.fixture
def lw(tmp_path, monkeypatch):
    """Path of an executable that runs the stand-in; env steers it."""
    path = tmp_path / "labwired"
    path.write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, STANDIN))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("STANDIN_LOG", str(tmp_path / "calls.jsonl"))
    return str(path)


def calls(tmp_path):
    p = tmp_path / "calls.jsonl"
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def built_dir(tmp_path, outputs=None, name="run"):
    d = tmp_path / name
    d.mkdir()
    (d / "test.yaml").write_text("x: 1\n")
    ids = outputs or {"v_out": "OUT"}
    (d / "system.yaml").write_text("".join('      "%s": "adc.adc.0_volts"\n' % i for i in ids))
    return {"ok": True, "dir": str(d), "test": str(d / "test.yaml"), "outputs": ids}


SETUP = {"coupling_step": 20e-6}


def test_run_succeeds_with_all_keys_and_argv(tmp_path, lw):
    b = built_dir(tmp_path)
    res = fr.execute(b, SETUP, lw)
    assert res["ok"] is True
    assert res["serial_text"] == "hello from firmware\n"
    assert res["net_series"] == {"OUT": {"t": [0.0, 0.001], "v": [0.0, 1.5]}}
    assert res["fidelity_notes"] == ["ADC sampled at the coupling step"]
    assert res["sim_time_reached"] == 0.5
    assert res["coupling_step"] == 20e-6
    assert res["labwired_version"] == "labwired 9.9.9"
    test_call = [c for c in calls(tmp_path) if c["argv"][:1] == ["test"]]
    assert len(test_call) == 1
    assert test_call[0]["argv"] == ["test", "--script", b["test"]]
    assert os.path.realpath(test_call[0]["cwd"]) == os.path.realpath(b["dir"])
    assert all(c["argv"][0] in ("test", "--version") for c in calls(tmp_path))


def test_net_series_has_entry_per_net_even_without_samples(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("STANDIN_OUTPUT", "v_a")
    res = fr.execute(built_dir(tmp_path, {"v_a": "A", "v_b": "B"}), SETUP, lw)
    assert res["net_series"]["A"]["v"] == [0.0, 1.5]
    assert res["net_series"]["B"] == {"t": [], "v": []}


def test_nonzero_exit_reports_stderr_without_traceback(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("STANDIN_MODE", "fail")
    res = fr.execute(built_dir(tmp_path), SETUP, lw)
    assert res["ok"] is False
    assert "unknown peripheral at 0x4001" in res["message"]
    assert "Traceback" not in res["message"]


@pytest.mark.parametrize("mode, text", [("no-result", "no result.json"),
                                        ("bad-json", "not valid JSON"),
                                        ("bad-shape", "must hold an object")])
def test_missing_or_bad_result_is_readable_failure(tmp_path, lw, monkeypatch, mode, text):
    monkeypatch.setenv("STANDIN_MODE", mode)
    res = fr.execute(built_dir(tmp_path), SETUP, lw)
    assert res["ok"] is False and text in res["message"]
    assert "Traceback" not in res["message"]


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def test_timeout_kills_child_process(tmp_path, lw, monkeypatch):
    pidfile = tmp_path / "pids.json"
    monkeypatch.setenv("STANDIN_MODE", "hang")
    monkeypatch.setenv("STANDIN_PIDFILE", str(pidfile))
    res = fr.execute(built_dir(tmp_path), SETUP, lw, time_limit=1)
    assert res["ok"] is False and "timed out" in res["message"]
    pids = json.loads(pidfile.read_text())
    import time
    deadline = time.time() + 5
    while time.time() < deadline and (alive(pids["parent"]) or alive(pids["child"])):
        time.sleep(0.05)
    assert not alive(pids["parent"]) and not alive(pids["child"])


def test_time_limit_default_override_and_cap(tmp_path, lw, monkeypatch):
    seen = []
    real = fr.subprocess.Popen

    class Spy(real):
        def communicate(self, *a, **k):
            if "test" in self.args:
                seen.append(k["timeout"])
            return super().communicate(*a, **k)
    monkeypatch.setattr(fr.subprocess, "Popen", Spy)
    fr.execute(built_dir(tmp_path), SETUP, lw)
    assert fr.TIME_LIMIT_DEFAULT == 30 and seen[-1] == 30
    fr.execute(built_dir(tmp_path, name="r2"), SETUP, lw, time_limit=7)
    assert seen[-1] == 7
    fr.execute(built_dir(tmp_path, name="r3"), SETUP, lw, time_limit=10 ** 6)
    assert seen[-1] == fr.TIME_LIMIT_MAX


def test_version_failure_is_unknown_and_run_succeeds(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("STANDIN_VERSION", "fail")
    res = fr.execute(built_dir(tmp_path), SETUP, lw)
    assert res["ok"] is True and res["labwired_version"] == "unknown"


def test_missing_labwired_returns_hint_and_starts_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("NETLOOM_LABWIRED", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")

    def boom(*a, **k):
        raise AssertionError("no process may start")
    monkeypatch.setattr(fr.subprocess, "Popen", boom)
    monkeypatch.setattr(fr.subprocess, "run", boom)
    res = fr.run(str(tmp_path), "x.kicad_sch", {"coupling_step": 1e-5, "pins": []})
    assert res["ok"] is False and "labwired not found" in res["message"]
    assert fr.execute(built_dir(tmp_path), SETUP)["ok"] is False


def test_save_load_roundtrip_and_absent(tmp_path):
    assert fr.load_setup(str(tmp_path)) == {}
    raw = {"elf": "fw.elf", "chip": "stm32f103", "pins": [{"reads": "N", "adc": 1}]}
    path = fr.save_setup(str(tmp_path), raw, {"R1": "x"})
    assert os.path.realpath(path).startswith(os.path.realpath(str(tmp_path)) + os.sep)
    assert json.load(open(path))["setup"] == raw
    assert fr.load_setup(str(tmp_path)) == {"setup": raw, "choices": {"R1": "x"}}


def test_corrupt_saved_setup_loads_as_absent(tmp_path):
    fr.save_setup(str(tmp_path), {})
    open(os.path.join(str(tmp_path), fr.SETUP_FILE), "w").write("{oops")
    assert fr.load_setup(str(tmp_path)) == {}


@needs_tools
def test_run_rebuilds_from_current_schematic(project, lw, tmp_path):
    d, rel, path, elf = project
    other = net_of(path, "R1", "1")
    setup = setup_for(d, elf, [{"reads": other, "adc": 2}])
    first = fr.run(d, rel, setup, explicit=lw)
    assert first["ok"] is True and list(first["net_series"]) == [other]
    runs = os.path.join(d, "sim", "firmware-runs")
    before = {n: open(os.path.join(runs, n, "circuit.cir")).read() for n in os.listdir(runs)}
    import view_commands
    view_commands.apply("sch", path, d, [{"op": "place-symbol", "lib_id": "Device:R",
                                          "value": "4k7", "at": [200.0, 200.0]}])
    second = fr.run(d, rel, setup, explicit=lw)
    assert second["ok"] is True
    new = [n for n in os.listdir(runs) if n not in before]
    assert len(new) == 1
    assert open(os.path.join(runs, new[0], "circuit.cir")).read() != list(before.values())[0]
    starts = [c for c in calls(tmp_path) if c["argv"][:1] == ["test"]]
    assert len(starts) == 2


# ---- HTTP routes under /api/v1/sim/firmware/ ---------------------------------

import view_sim  # noqa: E402

RAW = {"elf": "fw.elf", "chip": "stm32f103", "reference": "U1",
       "coupling_step": 20e-6, "run_length": 0.5, "pins": []}


def test_route_availability_available_and_missing(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    res = view_sim.get("/api/v1/sim/firmware/availability", {}, str(tmp_path))
    assert res["ok"] is True and res["available"] is True
    assert res["version"] == "labwired 9.9.9" and res["chips"] == ["stm32f103"]
    monkeypatch.delenv("NETLOOM_LABWIRED")
    monkeypatch.setenv("PATH", "/nonexistent")
    res = view_sim.get("/api/v1/sim/firmware/availability", {}, str(tmp_path))
    assert res["available"] is False and "labwired not found" in res["hint"]


def test_route_setup_roundtrip_and_empty(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    d = str(tmp_path)
    empty = view_sim.get("/api/v1/sim/firmware/setup", {}, d)
    assert empty["ok"] is True and empty["setup"] is None
    (tmp_path / "fw.elf").write_bytes(b"\x7fELF")
    saved = view_sim.post("/api/v1/sim/firmware/setup",
                          {"setup": RAW, "choices": {"R1": "x"}}, d)
    assert saved["ok"] is True
    got = view_sim.get("/api/v1/sim/firmware/setup", {}, d)
    assert got["setup"] == RAW and got["choices"] == {"R1": "x"}


@pytest.mark.parametrize("bad, text", [({"chip": "nope"}, "not supported"),
                                       ({"elf": "missing.elf"}, "not found"),
                                       ({"coupling_step": 5}, "coupling step")])
def test_route_invalid_setup_is_400_and_not_saved(tmp_path, lw, monkeypatch, bad, text):
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    (tmp_path / "fw.elf").write_bytes(b"\x7fELF")
    with pytest.raises(view_sim.SimError) as ei:
        view_sim.post("/api/v1/sim/firmware/setup", {"setup": dict(RAW, **bad)}, str(tmp_path))
    assert ei.value.code == 400 and text in str(ei.value)
    assert "Traceback" not in str(ei.value)
    assert fr.load_setup(str(tmp_path)) == {}


def test_route_setup_without_object_is_400(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    with pytest.raises(view_sim.SimError) as ei:
        view_sim.post("/api/v1/sim/firmware/setup", {}, str(tmp_path))
    assert ei.value.code == 400


def test_route_run_without_saved_setup_is_failure(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    res = view_sim.post("/api/v1/sim/firmware/run", {"file": "x.kicad_sch"}, str(tmp_path))
    assert res["ok"] is False and "no firmware-run setup" in res["message"]


def test_route_run_missing_labwired_is_failure_with_hint(tmp_path, monkeypatch):
    monkeypatch.delenv("NETLOOM_LABWIRED", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")
    fr.save_setup(str(tmp_path), RAW)
    res = view_sim.post("/api/v1/sim/firmware/run", {"file": "x.kicad_sch"}, str(tmp_path))
    assert res["ok"] is False and "labwired not found" in res["message"]


@needs_tools
def test_route_run_saved_setup_returns_result_and_time_limit(project, lw, monkeypatch):
    d, rel, path, elf = project
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    other = net_of(path, "R1", "1")
    raw = dict(RAW, elf=elf, pins=[{"reads": other, "adc": 2}])
    assert view_sim.post("/api/v1/sim/firmware/setup", {"setup": raw}, d)["ok"] is True
    res = view_sim.post("/api/v1/sim/firmware/run", {"file": rel}, d)
    assert res["ok"] is True and list(res["net_series"]) == [other]
    assert res["labwired_version"] == "labwired 9.9.9"
    monkeypatch.setenv("STANDIN_MODE", "hang")
    monkeypatch.setenv("STANDIN_PIDFILE", os.path.join(d, "pids.json"))
    res = view_sim.post("/api/v1/sim/firmware/run", {"file": rel, "time_limit": 1}, d)
    assert res["ok"] is False and "timed out" in res["message"]


@needs_tools
def test_route_run_bad_time_limit_is_failure(project, lw, monkeypatch):
    d, rel, path, elf = project
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    fr.save_setup(d, dict(RAW, elf=elf))
    res = view_sim.post("/api/v1/sim/firmware/run", {"file": rel, "time_limit": "abc"}, d)
    assert res["ok"] is False and "time limit" in res["message"]


def test_route_run_needs_a_schematic_file(tmp_path, lw, monkeypatch):
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    with pytest.raises(view_sim.SimError) as ei:
        view_sim.post("/api/v1/sim/firmware/run", {}, str(tmp_path))
    assert ei.value.code == 400


def test_existing_routes_unchanged_without_labwired(tmp_path, monkeypatch):
    monkeypatch.delenv("NETLOOM_LABWIRED", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")
    d = str(tmp_path)
    assert view_sim.get("/api/v1/sim/decks", {}, d) == {"ok": True, "decks": [], "ngspice": False}
    r = view_sim.post("/api/v1/sim/save", {"file": "sim/a.cir", "text": "* t\nR1 a 0 1k\n.end\n"}, d)
    assert r["ok"] is True and r["file"] == "sim/a.cir"
    deck = view_sim.get("/api/v1/sim/deck", {"file": ["sim/a.cir"]}, d)
    assert deck["ok"] is True and deck["file"] == "sim/a.cir"
    with pytest.raises(view_sim.SimError) as ei:
        view_sim.post("/api/v1/sim/run", {}, d)
    assert ei.value.code == 400
    assert view_sim.post("/api/v1/sim/new", {"name": "demo"}, d)["ok"] is True
    with pytest.raises(view_sim.SimError) as ei:
        view_sim.get("/api/v1/sim/firmware/nope", {}, d)
    assert ei.value.code == 404


def _route_run(project, lw, monkeypatch, pins):
    d, rel, path, elf = project
    monkeypatch.setenv("NETLOOM_LABWIRED", lw)
    fr.save_setup(d, dict(RAW, elf=elf, pins=pins))
    res = view_sim.post("/api/v1/sim/firmware/run", {"file": rel}, d)
    runs = os.path.join(d, "sim", "firmware-runs")
    assert not os.path.exists(runs) or os.listdir(runs) == []
    return res


@needs_tools
@pytest.mark.parametrize("pin_of,text", [
    (lambda n: {"reads": "NoSuchNet", "adc": 0}, "is not in the schematic"),
    (lambda n: {"pad": "PA0", "drives": "NoSuchNet", "high": 3.3}, "is not in the schematic"),
    (lambda n: {"reads": "GND", "adc": 0}, "is ground"),
    (lambda n: {"pad": "PA 0", "drives": n, "high": 3.3}, "may only hold letters"),
])
def test_route_run_build_setup_errors_are_failures(project, lw, monkeypatch, pin_of, text):
    d, rel, path, elf = project
    res = _route_run(project, lw, monkeypatch, [pin_of(net_of(path, "R1", "2"))])
    assert res["ok"] is False and text in res["message"]


@needs_tools
def test_route_run_pad_on_two_nets_and_mixed_highs_are_failures(project, lw, monkeypatch):
    d, rel, path, elf = project
    a, b = net_of(path, "R1", "1"), net_of(path, "R1", "2")
    res = _route_run(project, lw, monkeypatch, [
        {"pad": "PA0", "drives": a, "high": 3.3}, {"pad": "PA0", "drives": b, "high": 3.3}])
    assert res["ok"] is False and "more than one net" in res["message"]
    res = _route_run(project, lw, monkeypatch, [
        {"pad": "PA0", "drives": a, "high": 3.3}, {"pad": "PA1", "drives": b, "high": 5.0}])
    assert res["ok"] is False and res["message"]


@needs_tools
def test_run_saved_turns_build_sim_error_into_failure(project, lw, monkeypatch):
    d, rel, path, elf = project
    fr.save_setup(d, dict(RAW, elf=elf))

    def boom(*a, **k):
        raise view_sim.SimError(400, "parts need a model choice: U9")
    monkeypatch.setattr(fr, "build", boom)
    res = fr.run_saved(d, rel, explicit=lw)
    assert res == {"ok": False, "message": "parts need a model choice: U9"}


def test_docstring_lists_firmware_routes():
    for r in ("firmware/availability", "firmware/setup", "firmware/run"):
        assert "/api/v1/sim/" + r in view_sim.__doc__

"""Firmware run, input side: labwired lookup, chip list, setup validation."""

import os
import shutil
import stat
import sys
import tempfile

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import common  # noqa: E402
import firmware_run as fr  # noqa: E402
import view_commands  # noqa: E402
import view_sim  # noqa: E402
from netloomcore.schematic import document  # noqa: E402


def stand_in(path, body):
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return str(path)


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.delenv("NETLOOM_LABWIRED", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")


# ---- lookup ----------------------------------------------------------------

def test_lookup_explicit_beats_env_beats_path(tmp_path, monkeypatch):
    pdir = tmp_path / "bin"
    pdir.mkdir()
    on_path = stand_in(pdir / "labwired", "exit 0")
    env_bin = stand_in(tmp_path / "env-lw", "exit 0")
    explicit = stand_in(tmp_path / "explicit-lw", "exit 0")
    monkeypatch.setenv("PATH", str(pdir))
    monkeypatch.setenv("NETLOOM_LABWIRED", env_bin)
    assert common.labwired(explicit) == {"available": True, "path": explicit}
    assert common.labwired()["path"] == env_bin
    monkeypatch.delenv("NETLOOM_LABWIRED")
    assert common.labwired()["path"] == on_path


def test_lookup_missing_is_unavailable_with_one_line_hint(clean_env):
    res = common.labwired()
    assert res["available"] is False
    assert res["hint"] and "\n" not in res["hint"]


def test_existing_lookups_still_exit(clean_env, monkeypatch):
    monkeypatch.delenv("NETLOOM_NGSPICE", raising=False)
    with pytest.raises(SystemExit):
        common.ngspice()


# ---- chip list -------------------------------------------------------------

def test_chips_read_from_labwired_chips(tmp_path, clean_env, monkeypatch):
    exe = stand_in(tmp_path / "lw", 'test "$1" = chips || exit 3\n'
                   'printf "stm32f103 Blue pill\\n\\nrp2040\\n"')
    monkeypatch.setenv("NETLOOM_LABWIRED", exe)
    assert fr.list_chips() == {"ok": True, "chips": ["stm32f103", "rp2040"]}
    assert fr.list_chips(explicit=exe)["chips"] == ["stm32f103", "rp2040"]


def test_chips_missing_labwired_is_report(clean_env):
    res = fr.list_chips()
    assert res["ok"] is False and res["error"]["code"] == "tool_missing"


def test_chips_nonzero_exit_is_report(tmp_path):
    exe = stand_in(tmp_path / "lw", "echo boom >&2; exit 2")
    res = fr.list_chips(explicit=exe)
    assert res["ok"] is False and res["error"]["code"] == "tool_error"


def test_chips_timeout_is_report(tmp_path):
    exe = stand_in(tmp_path / "lw", "exec sleep 5")
    res = fr.list_chips(explicit=exe, timeout=0.3)
    assert res["ok"] is False and res["error"]["code"] == "timeout"


# ---- setup validation ------------------------------------------------------

CHIPS = ["stm32f103", "rp2040"]


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    (p / "fw").mkdir(parents=True)
    (p / "fw" / "app.elf").write_bytes(b"\x7fELF")
    return p


def setup(**kw):
    s = {"elf": "fw/app.elf", "chip": "stm32f103", "reference": "U1",
         "run_length": 0.01}
    s.update(kw)
    return s


def check(proj, **kw):
    return fr.validate_setup(setup(**kw), str(proj), CHIPS)


def rejects(proj, match=None, **kw):
    with pytest.raises(fr.SetupError, match=match):
        check(proj, **kw)


def test_valid_setup_is_normalised(proj):
    s = check(proj)
    assert s == {"elf": os.path.realpath(proj / "fw" / "app.elf"),
                 "chip": "stm32f103", "reference": "U1",
                 "coupling_step": 10e-6, "cpu_hz": 16e6, "run_length": 0.01, "pins": []}


def test_elf_outside_project_rejected_naming_path(proj, tmp_path):
    outside = tmp_path / "other.elf"
    outside.write_bytes(b"x")
    for given in ("../other.elf", str(outside)):
        rejects(proj, match=given.replace(".", r"\."), elf=given)


def test_elf_symlink_escape_rejected(proj, tmp_path):
    outside = tmp_path / "other.elf"
    outside.write_bytes(b"x")
    os.symlink(outside, proj / "fw" / "link.elf")
    rejects(proj, match="fw/link.elf", elf="fw/link.elf")


def test_elf_absolute_inside_accepted_and_missing_rejected(proj):
    assert check(proj, elf=str(proj / "fw" / "app.elf"))["elf"]
    rejects(proj, match="nope.elf", elf="fw/nope.elf")


def test_chip_must_be_listed(proj):
    assert check(proj, chip="rp2040")["chip"] == "rp2040"
    rejects(proj, match="esp32", chip="esp32")


@pytest.mark.parametrize("val", [1e-6, 1e-3, 5e-5])
def test_coupling_step_accepted(proj, val):
    assert check(proj, coupling_step=val)["coupling_step"] == val


@pytest.mark.parametrize("val", [0.5e-6, 2e-3, 0, -1e-5, "fast", None, True,
                                 float("nan")])
def test_coupling_step_rejected(proj, val):
    rejects(proj, match="coupling", coupling_step=val)


@pytest.mark.parametrize("val", [0, -1, "long", None, True, float("inf")])
def test_run_length_rejected(proj, val):
    rejects(proj, match="run_length", run_length=val)


def test_run_length_required(proj):
    s = setup()
    del s["run_length"]
    with pytest.raises(fr.SetupError, match="run_length"):
        fr.validate_setup(s, str(proj), CHIPS)


@pytest.mark.parametrize("ref", [None, "", "  "])
def test_reference_required(proj, ref):
    rejects(proj, match="reference", reference=ref)


def test_pins_any_number(proj):
    d1 = {"pad": "PA0", "drives": "LED", "high": 3.3}
    d2 = {"pad": "PA1", "drives": "EN", "high": 5}
    r1 = {"reads": "SENSE", "adc": 0}
    assert check(proj, pins=[])["pins"] == []
    assert check(proj, pins=[d1])["pins"] == [
        {"pad": "PA0", "drives": "LED", "high": 3.3}]
    got = check(proj, pins=[d1, r1, d2])["pins"]
    assert got[1] == {"reads": "SENSE", "adc": 0}
    assert len(got) == 3


@pytest.mark.parametrize("entry", [
    {"pad": "PA0", "drives": "LED"},
    {"pad": "PA0", "drives": "LED", "high": 3.3, "extra": 1},
    {"pad": "PA0", "drives": "LED", "high": "3.3"},
    {"pad": "", "drives": "LED", "high": 3.3},
    {"pad": "PA0", "drives": " ", "high": 3.3},
    {"pad": "PA0", "drives": "LED", "high": 0},
    {"pad": "PA0", "drives": "LED", "high": -3},
    {"reads": "S"},
    {"reads": "S", "adc": -1},
    {"reads": "S", "adc": 1.5},
    {"reads": "S", "adc": "0"},
    {"reads": "", "adc": 0},
    {"reads": "S", "adc": 0, "pad": "PA0"},
    {"pad": "PA0", "drives": "LED", "reads": "S", "high": 3, "adc": 0},
    {},
    "PA0 drives LED",
])
def test_bad_pin_entry_names_entry(proj, entry):
    rejects(proj, match=r"pins\[1\]", pins=[
        {"pad": "PA9", "drives": "OK", "high": 3.3}, entry])


# ---- build -------------------------------------------------------------------

HAVE_TOOLS = bool(shutil.which("ngspice") or os.environ.get("NETLOOM_NGSPICE")) and bool(
    shutil.which("kicad-cli") or os.environ.get("NETLOOM_KICAD_CLI"))
needs_tools = pytest.mark.skipif(not HAVE_TOOLS, reason="ngspice / kicad-cli missing")


def circuit(parts, wires):
    """parts: [(lib_id, value)] placed on a grid; wires: [("R1.2", "D1.2")]."""
    d = tempfile.mkdtemp(prefix="fw-build-")
    rel = view_sim.new_schematic(d, {"name": "c", "template": "empty"})["file"]
    path = os.path.join(d, rel)
    cmds = []
    for i, (lib_id, value) in enumerate(parts):
        cmd = {"op": "place-symbol", "lib_id": lib_id,
               "at": [50.8 + 38.1 * (i % 4), 50.8 + 50.8 * (i // 4)]}
        if value is not None:
            cmd["value"] = value
        cmds.append(cmd)
    view_commands.apply("sch", path, d, cmds)
    for a, b in wires:
        out = ac.execute_tool(d, "model.sch.connect-pins", {"file": rel, "a": a, "b": b},
                              auto_apply_small=True)
        assert out.get("applied"), (a, b, out)
    return d, rel, path


def net_of(path, ref, number):
    doc, _ = document.load_document(path)
    return next(n["name"] for n in doc["nets"] if [ref, number] in n["pins"])


# V1 5 V -> R1 -> R2 -> ground; U1 is the microcontroller, its pin 1 on the R1/R2 node
BASE = [("Simulation_SPICE:VDC", "5"), ("power:GND", None), ("Device:R", "1k"),
        ("Device:R", "2k"), ("Timer:NE555P", "MCU")]
BASE_WIRES = [("V1.1", "R1.1"), ("R1.2", "R2.1"), ("R2.2", "V1.2"), ("V1.2", "#PWR01.1"),
              ("U1.1", "R1.2")]


@pytest.fixture
def project():
    d, rel, path = circuit(BASE, BASE_WIRES)
    elf = os.path.join(d, "fw.elf")
    open(elf, "wb").write(b"\x7fELF")
    yield d, rel, path, elf
    shutil.rmtree(d, ignore_errors=True)


def setup_for(d, elf, pins, **extra):
    raw = dict({"elf": elf, "chip": "stm32f103", "reference": "U1",
                "coupling_step": 20e-6, "run_length": 0.5, "pins": pins}, **extra)
    return fr.validate_setup(raw, d, ["stm32f103"])


def no_labwired(monkeypatch):
    real = fr.subprocess.run

    def guard(cmd, *a, **k):
        assert "labwired" not in str(cmd), "labwired must not run"
        return real(cmd, *a, **k)
    monkeypatch.setattr(fr.subprocess, "run", guard)


def read(res):
    return (open(res["netlist"]).read(), yaml.safe_load(open(res["manifest"])),
            yaml.safe_load(open(res["test"])))


@needs_tools
def test_build_writes_netlist_manifest_and_test_script(project, monkeypatch):
    d, rel, path, elf = project
    no_labwired(monkeypatch)
    net = net_of(path, "R1", "2")
    other = net_of(path, "R1", "1")
    setup = setup_for(d, elf, [{"pad": "PA5", "drives": net, "high": 3.3},
                               {"reads": other, "adc": 2}])
    res = fr.build(d, rel, setup)
    netlist, manifest, test = read(res)
    lines = netlist.splitlines()
    assert "Vpin_PA5 pin_PA5 0 dc 0" in lines
    assert "SPA5 pin_PA5 %s ctl_PA5 ron=25 roff=1e12" % net in lines
    assert not any(l.lower().startswith(("u1 ", "xu1 ")) for l in lines)
    assert manifest["chip"] == "stm32f103"
    assert manifest["cpu_hz"] == 16000000
    assert "analog_adapter" not in manifest and "firmware" not in manifest
    model = manifest["cosim_models"][0]
    assert model["id"] == "circuit" and model["adapter"] == "analog"
    assert model["step_ns"] == 20000
    assert model["inputs"] == {"drv_PA5": "board.gpio.PA5", "ctl_PA5": "board.gpio_output.PA5"}
    assert model["outputs"] == {"v_" + other.strip("/").lower(): "adc.adc.2_volts"}
    cfg = model["config"]
    assert cfg["netlist"] == "./circuit.cir" and cfg["vdd"] == 3.3
    assert cfg["sources"] == {"drv_PA5": "Vpin_PA5"}
    assert cfg["probes"] == {"v_" + other.strip("/").lower(): "v(%s)" % other.lower()}
    assert test == {"schema_version": "1.0",
                    "inputs": {"firmware": os.path.realpath(elf), "system": res["manifest"]},
                    "limits": {"max_steps": 8000000, "max_cycles": 8000000},
                    "assertions": []}
    assert os.path.realpath(res["dir"]).startswith(os.path.realpath(d) + os.sep)


@needs_tools
def test_no_pins_gives_empty_bindings(project):
    d, rel, path, elf = project
    _, manifest, _ = read(fr.build(d, rel, setup_for(d, elf, [])))
    model = manifest["cosim_models"][0]
    assert model["inputs"] == {} and model["outputs"] == {}
    assert model["config"]["sources"] == {} and model["config"]["probes"] == {}
    assert "vdd" not in model["config"]


@needs_tools
def test_different_high_levels_are_refused_without_files(project):
    d, rel, path, elf = project
    net = net_of(path, "R1", "2")
    other = net_of(path, "R1", "1")
    setup = setup_for(d, elf, [{"pad": "PA5", "drives": net, "high": 3.3},
                               {"pad": "PA6", "drives": other, "high": 5}])
    with pytest.raises(fr.SetupError) as exc:
        fr.build(d, rel, setup)
    assert "PA5" in str(exc.value) and "PA6" in str(exc.value)
    assert runs(d) == []


@needs_tools
def test_run_length_and_cpu_clock_bound_the_test_script(project):
    d, rel, path, elf = project
    setup = setup_for(d, elf, [], cpu_hz=1e6, run_length=2)
    _, _, test = read(fr.build(d, rel, setup))
    assert test["limits"] == {"max_steps": 2000000, "max_cycles": 2000000}
    with pytest.raises(fr.SetupError):
        setup_for(d, elf, [], cpu_hz=0)


def test_install_hint_names_release_archives(clean_env):
    hint = common.labwired()["hint"]
    assert "cargo install" not in hint
    assert "github.com/w1ne/labwired-core/releases" in hint and "NETLOOM_LABWIRED" in hint


@needs_tools
def test_two_builds_make_two_directories(project):
    d, rel, path, elf = project
    a = fr.build(d, rel, setup_for(d, elf, []))
    b = fr.build(d, rel, setup_for(d, elf, []))
    assert a["dir"] != b["dir"]
    assert os.path.isfile(a["netlist"]) and os.path.isfile(b["netlist"])


@needs_tools
def test_driven_power_net_gets_no_automatic_supply():
    parts = [("power:GND", None), ("power:+5V", None), ("Device:R", "1k")]
    d, rel, path = circuit(parts, [("R1.2", "#PWR01.1"), ("R1.1", "#PWR02.1")])
    try:
        elf = os.path.join(d, "fw.elf")
        open(elf, "wb").write(b"x")
        plain = fr.build(d, rel, setup_for(d, elf, [], reference="U9"))
        assert "vsupply_1 +5V 0 DC 5" in open(plain["netlist"]).read()
        driven = fr.build(d, rel, setup_for(d, elf, [{"pad": "PB0", "drives": "+5V", "high": 5}],
                                            reference="U9"))
        text = open(driven["netlist"]).read()
        assert "vsupply" not in text
        assert "SPB0 pin_PB0 +5V ctl_PB0 ron=25 roff=1e12" in text.splitlines()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def runs(d):
    base = os.path.join(d, "sim", "firmware-runs")
    return os.listdir(base) if os.path.isdir(base) else []


@needs_tools
def test_unmodelled_part_is_rejected_listing_it_and_writes_nothing():
    d, rel, path = circuit(BASE + [("Timer:NE555P", "NE555P")],
                           BASE_WIRES + [("U2.1", "R2.1")])
    try:
        elf = os.path.join(d, "fw.elf")
        open(elf, "wb").write(b"x")
        with pytest.raises(view_sim.SimError) as exc:
            fr.build(d, rel, setup_for(d, elf, []))
        assert "U2" in str(exc.value) and "U1" not in str(exc.value)
        assert runs(d) == []
        ok = fr.build(d, rel, setup_for(d, elf, []), {"U2": "exclude"})
        assert not any(l.lower().startswith(("u2 ", "xu2 ")) for l in open(ok["netlist"]).read().splitlines())
    finally:
        shutil.rmtree(d, ignore_errors=True)


@needs_tools
@pytest.mark.parametrize("part,value,pins,named", [
    ("Regulator_Linear:LM7805_TO220", "LM7805", ["VI.1", "VO.2", "GND.3"], "NL_REG_U2"),
])
def test_subcircuit_circuits_are_rejected_before_any_file(part, value, pins, named):
    d, rel, path = circuit(BASE + [(part, value)], BASE_WIRES)
    try:
        elf = os.path.join(d, "fw.elf")
        open(elf, "wb").write(b"x")
        with pytest.raises(view_sim.SimError) as exc:
            fr.build(d, rel, setup_for(d, elf, []), {"U2": "standin"})
        assert named in str(exc.value) or "U2" in str(exc.value)
        assert runs(d) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_check_names_instance_include_lib_and_opamp():
    check = fr._check_cosimulatable
    for text, word in [("R1 a b 1k\nXU2 a b c amp\n.end\n", "XU2"),
                       (".subckt amp a b\n.ends\n", ".subckt amp"),
                       (".include foo.lib\n", ".include foo.lib"),
                       (".lib foo.lib x\n", ".lib foo.lib")]:
        with pytest.raises(view_sim.SimError) as exc:
            check(text, {})
        assert word in str(exc.value)
    with pytest.raises(view_sim.SimError) as exc:
        check("R1 a b 1k\n", {"U3": {"how": "builtin", "kind": "opamp"}})
    assert "U3" in str(exc.value)
    check("R1 a b 1k\n.model D1 D\n.end\n", {})


def test_check_names_the_part_using_an_included_model():
    models = {"U1": {"how": "builtin", "model": "NE555", "kind": "timer"},
              "R1": {"how": "excluded"}}
    text = 'R1 a b 1k\nU1 a b c NE555\n.include "models.lib"\n.end\n'
    with pytest.raises(view_sim.SimError) as exc:
        fr._check_cosimulatable(text, models)
    assert 'models.lib' in str(exc.value) and "U1" in str(exc.value)


def test_unknown_or_ground_net_is_rejected(project):
    d, rel, path, elf = project
    with pytest.raises(fr.SetupError):
        fr.build(d, rel, setup_for(d, elf, [{"pad": "PA0", "drives": "nope", "high": 3}]))
    assert runs(d) == []


def test_check_names_part_whose_model_comes_from_include():
    text = 'R1 a b 1k\nD1 0 /LED_A LED\n.include leds.lib\n.end\n'
    with pytest.raises(view_sim.SimError) as exc:
        fr._check_cosimulatable(text, {})
    assert "D1" in str(exc.value) and "leds.lib" in str(exc.value)


def test_run_length_is_written_to_the_test_script(project):
    d, rel, path, elf = project
    setup = setup_for(d, elf, [], run_length=0.01)
    try:
        out = fr.build(d, rel, setup)
        assert "# run_length_s: 0.01" in open(out["test"]).read()
    finally:
        shutil.rmtree(d, ignore_errors=True)

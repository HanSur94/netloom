"""Hand-off export (whole design as one ZIP for another EDA tool) over a live server."""
import io
import json
import os
import shutil
import stat
import sys
import time
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import view_api_v1 as api  # noqa: E402
import view_export  # noqa: E402
from test_view_api_v1 import get, post, server  # noqa: E402,F401

# stands in for kicad-cli: writes a dummy file at the -o / --output path; exits 3 when the
# command line contains FAIL_ON
FAKE_CLI = """#!%(py)s
import sys, os
args = sys.argv[1:]
flag = "-o" if "-o" in args else "--output"
out = args[args.index(flag) + 1]
if %(fail)r and %(fail)r in args:
    sys.stderr.write("boom: cannot export")
    sys.exit(3)
open(out, "wb").write(b"DUMMY " + " ".join(args[:3]).encode())
"""


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(view_export, "EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setattr(view_export, "JOBS", {})

    def make(fail=""):
        path = tmp_path / "kicad-cli"
        path.write_text(FAKE_CLI % {"py": sys.executable, "fail": fail})
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setattr(api, "find_tool", lambda name: str(path))
    return make


@pytest.fixture()
def stock_models(tmp_path, monkeypatch):
    """A stand-in for KiCad's stock 3D library, so the result does not depend on KiCad."""
    root = tmp_path / "3dmodels"
    for sub, name in (("Capacitor_SMD.3dshapes", "C_0805_2012Metric.step"),
                      ("LED_SMD.3dshapes", "LED_0805_2012Metric.step"),
                      ("Connector_PinHeader_2.54mm.3dshapes", "PinHeader_1x02_P2.54mm_Vertical.step"),
                      ("Resistor_SMD.3dshapes", "R_0805_2012Metric.step")):
        (root / sub).mkdir(parents=True)
        (root / sub / name).write_bytes(b"ISO-10303-21;")
    monkeypatch.setenv("NETLOOM_KICAD_3DMODEL_DIR", str(root))


def start(srv, file="rc_led.kicad_pro"):
    return post(srv, "/api/v1/pcb/export-handoff", {"file": file})


def wait(srv, jid, kind="export-handoff", timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        status, _, body = get(srv, "/api/v1/pcb/%s/%s" % (kind, jid))
        job = json.loads(body)["job"]
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job still running")


def names_of(srv, job):
    status, headers, body = get(srv, job["download"])
    assert status == 200
    return zipfile.ZipFile(io.BytesIO(body)), headers


def run(srv, file="rc_led.kicad_pro"):
    status, out = start(srv, file)
    assert status == 200, out
    return wait(srv, out["job"]["id"])


def test_full_project_zip_layout(server, fake_cli, stock_models):
    fake_cli()
    status, out = start(server)
    assert out["job"]["format"] == "zip" and out["job"]["state"] == "running"
    job = wait(server, out["job"]["id"])
    assert job["state"] == "done" and job["warnings"] == []
    assert job["filename"] == "rc_led-handoff.zip"
    status, headers, body = get(server, job["download"])
    assert headers == "application/zip"
    names = set(zipfile.ZipFile(io.BytesIO(body)).namelist())
    for n in ("kicad/rc_led.kicad_pro", "kicad/rc_led.kicad_sch", "kicad/rc_led.kicad_pcb",
              "README.txt"):
        assert n in names
    fab = [n for n in names if n.startswith("fab/")]
    for kind in ("ipc2581", "odb", "gencad", "step"):
        assert any(kind in n.lower() for n in fab), (kind, fab)
    assert any("ipc2581" in n.lower() and n.endswith(".zip") for n in fab)
    nets = [n for n in names if n.startswith("netlists/")]
    for kind in ("cadstar", "orcadpcb2", "pads", "allegro"):
        assert any(kind in n for n in nets), (kind, nets)


@pytest.mark.parametrize("file", ["rc_led.kicad_sch", "rc_led.kicad_pcb"])
def test_any_project_file_is_accepted(server, fake_cli, file):
    fake_cli()
    assert run(server, file)["state"] == "done"


def test_readme_content(server, fake_cli):
    fake_cli()
    job = run(server)
    z, _ = names_of(server, job)
    text = z.read("README.txt").decode()
    for needle in ("kicad/rc_led.kicad_pro", "KiCad Import Wizard", "Fusion Electronics",
                   "IPC-2581", "ODB++", "GenCAD", "KiCad 10", "not an editable schematic",
                   "EDIF", "netlist"):
        assert needle in text, needle


def test_kicad_files_not_modified_and_models_relative(server, fake_cli, tmp_path):
    fake_cli()
    models = tmp_path / "m"
    models.mkdir()
    (models / "part.step").write_text("STEP")
    pcb = os.path.join(server.proj, "rc_led.kicad_pcb")
    text = open(pcb, encoding="utf-8").read()
    text = text.replace("${KICAD10_3DMODEL_DIR}/Resistor_SMD.3dshapes/R_0805_2012Metric.step",
                        str(models / "part.step"))
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(text)
    for lib in ("fp-lib-table", "sym-lib-table"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", lib), server.proj)
    before = open(pcb, encoding="utf-8").read()
    job = run(server)
    assert open(pcb, encoding="utf-8").read() == before
    z, _ = names_of(server, job)
    assert "kicad/fp-lib-table" in z.namelist() and "kicad/sym-lib-table" in z.namelist()
    board = z.read("kicad/rc_led.kicad_pcb").decode()
    assert str(models) not in board
    assert "${KIPRJMOD}/3dmodels/" in board
    copied = [n for n in z.namelist() if n.startswith("kicad/3dmodels/")]
    assert any(n.endswith("part.step") for n in copied)


def test_project_local_libraries_in_subfolder_are_bundled(server, fake_cli, tmp_path):
    fake_cli()
    libs = os.path.join(server.proj, "libs")
    os.makedirs(os.path.join(libs, "Custom.pretty"))
    with open(os.path.join(libs, "Custom.pretty", "R.kicad_mod"), "w") as fh:
        fh.write("(footprint R)")
    with open(os.path.join(libs, "Custom.kicad_sym"), "w") as fh:
        fh.write("(kicad_symbol_lib)")
    outside = tmp_path / "elsewhere" / "Far.pretty"
    outside.mkdir(parents=True)
    with open(os.path.join(server.proj, "fp-lib-table"), "w") as fh:
        fh.write('(fp_lib_table\n (lib (name "Custom")(type "KiCad")'
                 '(uri "${KIPRJMOD}/libs/Custom.pretty")(options "")(descr ""))\n'
                 ' (lib (name "Far")(type "KiCad")(uri "%s")(options "")(descr ""))\n'
                 ' (lib (name "Std")(type "KiCad")(uri "${KICAD10_FOOTPRINT_DIR}/X.pretty")'
                 '(options "")(descr "")))\n' % outside)
    with open(os.path.join(server.proj, "sym-lib-table"), "w") as fh:
        fh.write('(sym_lib_table\n (lib (name "Custom")(type "KiCad")'
                 '(uri "${KIPRJMOD}/libs/Custom.kicad_sym")(options "")(descr "")))\n')
    job = run(server)
    assert job["state"] == "done"
    z, _ = names_of(server, job)
    names = z.namelist()
    assert "kicad/libs/Custom.pretty/R.kicad_mod" in names
    assert "kicad/libs/Custom.kicad_sym" in names
    assert any("Far.pretty" in w and "outside" in w for w in job["warnings"])
    assert not any("KICAD10_FOOTPRINT_DIR" in w for w in job["warnings"])


def test_unresolved_model_is_a_warning(server, fake_cli):
    fake_cli()
    pcb = os.path.join(server.proj, "rc_led.kicad_pcb")
    text = open(pcb, encoding="utf-8").read().replace("${KICAD10_3DMODEL_DIR}/Resistor_SMD",
                                                      "/nonexistent/Resistor_SMD")
    with open(pcb, "w", encoding="utf-8") as fh:
        fh.write(text)
    job = run(server)
    assert job["state"] == "done"
    assert any("R_0805_2012Metric" in w for w in job["warnings"])


def test_sub_sheets_are_included(server, fake_cli):
    fake_cli()
    sch = os.path.join(server.proj, "rc_led.kicad_sch")
    with open(sch, "a", encoding="utf-8") as fh:
        fh.write('\n(sheet (property "Sheetfile" "child.kicad_sch"))\n')
    with open(os.path.join(server.proj, "child.kicad_sch"), "w") as fh:
        fh.write("(kicad_sch)")
    z, _ = names_of(server, run(server))
    assert "kicad/child.kicad_sch" in z.namelist()


def test_schematic_only_skips_board_and_fab(server, fake_cli):
    fake_cli()
    os.remove(os.path.join(server.proj, "rc_led.kicad_pcb"))
    job = run(server)
    assert job["state"] == "done"
    z, _ = names_of(server, job)
    names = z.namelist()
    assert not any(n.startswith("fab/") or n.endswith(".kicad_pcb") for n in names)
    assert any(n.startswith("netlists/") for n in names)
    assert "kicad/rc_led.kicad_pro" in names and "kicad/rc_led.kicad_sch" in names
    text = z.read("README.txt").decode()
    assert "board files (and fab data) were skipped" in text


def test_board_only_skips_netlists(server, fake_cli):
    fake_cli()
    os.remove(os.path.join(server.proj, "rc_led.kicad_sch"))
    job = run(server)
    assert job["state"] == "done"
    z, _ = names_of(server, job)
    names = z.namelist()
    assert not any(n.startswith("netlists/") or n.endswith(".kicad_sch") for n in names)
    assert any(n.startswith("fab/") for n in names) and "kicad/rc_led.kicad_pcb" in names
    assert "netlists were skipped" in z.read("README.txt").decode()


def test_failing_export_is_a_warning_not_a_failure(server, fake_cli):
    fake_cli(fail="odb")
    job = run(server)
    assert job["state"] == "done" and job["warnings"]
    z, _ = names_of(server, job)
    assert not any("odb" in n.lower() for n in z.namelist() if n.startswith("fab/"))
    text = z.read("README.txt").decode()
    assert "ODB++" in text and "boom: cannot export" in text


def test_missing_kicad_cli_is_an_error_without_a_job(server, monkeypatch):
    monkeypatch.setattr(view_export, "JOBS", {})
    monkeypatch.setattr(api, "find_tool", lambda name: None)
    status, out = start(server)
    assert status >= 400 and "kicad-cli (KiCad 10)" in json.dumps(out)
    assert view_export.JOBS == {}


def test_kicad_cli_path_that_does_not_exist_is_a_503_without_a_job(server, monkeypatch):
    monkeypatch.setattr(view_export, "JOBS", {})
    monkeypatch.setenv("NETLOOM_KICAD_CLI", "/nonexistent/kicad-cli")
    status, out = start(server)
    assert status == 503 and "install" in json.dumps(out)
    assert view_export.JOBS == {}


@pytest.mark.parametrize("file,code", [("nope.kicad_pro", 404), ("../x.kicad_pro", 400),
                                       ("/etc/passwd", 400), ("rc_led.txt", 400)])
def test_bad_files_are_api_errors(server, fake_cli, file, code):
    fake_cli()
    status, _ = start(server, file)
    assert status == code


def test_design_without_board_and_schematic_is_rejected(server, fake_cli):
    fake_cli()
    for n in ("rc_led.kicad_pcb", "rc_led.kicad_sch"):
        os.remove(os.path.join(server.proj, n))
    status, _ = start(server)
    assert status == 404


def test_job_kinds_do_not_mix(server, fake_cli):
    fake_cli()
    jid = start(server)[1]["job"]["id"]
    wait(server, jid)
    for kind in ("export3d", "export-render"):
        assert get(server, "/api/v1/pcb/%s/%s" % (kind, jid))[0] == 404
    status, out = post(server, "/api/v1/pcb/export3d", {"file": "rc_led.kicad_pcb", "format": "step"})
    other = out["job"]["id"]
    assert get(server, "/api/v1/pcb/export-handoff/" + other)[0] == 404
    assert get(server, "/api/v1/pcb/export-handoff/%s/download" % other)[0] == 404


@pytest.mark.skipif(not api.find_tool("kicad_cli"), reason="kicad-cli not installed")
def test_real_kicad_cli_handoff_of_rc_led(server, monkeypatch, tmp_path):
    monkeypatch.setattr(view_export, "EXPORT_DIR", str(tmp_path / "exports"))
    for lib in ("fp-lib-table", "sym-lib-table"):
        shutil.copy(os.path.join(ROOT, "samples", "rc_led", lib), server.proj)
    status, out = start(server)
    job = wait(server, out["job"]["id"], timeout=300)
    assert job["state"] == "done", job
    z, _ = names_of(server, job)
    names = z.namelist()
    for n in ("kicad/rc_led.kicad_pro", "kicad/rc_led.kicad_sch", "kicad/rc_led.kicad_pcb",
              "README.txt", "kicad/fp-lib-table", "kicad/sym-lib-table"):
        assert n in names
    assert [n for n in names if n.startswith("fab/") and n.endswith(".step")]
    assert len([n for n in names if n.startswith("netlists/")]) == 4
    assert job["warnings"] == []

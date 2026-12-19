"""Render export jobs (schematic / board as PDF or SVG through kicad-cli), stubbed CLI."""
import http.client
import io
import json
import os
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

URL = "/api/v1/pcb/export-render"

# stands in for kicad-cli: logs its arguments as JSON, then runs the test's body
FAKE_CLI = """#!%(py)s
import json, os, sys, time
args = sys.argv[1:]
out = args[args.index("-o") + 1] if "-o" in args else None
open(%(log)r, "w").write(json.dumps(args))
time.sleep(%(delay)s)
%(body)s
"""
WRITE_FILE = 'open(out, "wb").write(b"%PDF-stub")'
WRITE_SVGS = ('os.makedirs(out, exist_ok=True)\n'
              'for n in %r:\n    open(os.path.join(out, n), "w").write("<svg>" + n)')


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(view_export, "EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setattr(view_export, "JOBS", {})
    log = str(tmp_path / "args.log")

    def make(body=WRITE_FILE, delay=0):
        path = tmp_path / "kicad-cli"
        path.write_text(FAKE_CLI % {"py": sys.executable, "log": log, "delay": delay, "body": body})
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setattr(api, "find_tool", lambda name: str(path))
        return lambda: json.loads(open(log).read())
    return make


def start(srv, fmt="pdf", file="rc_led.kicad_pcb", **extra):
    return post(srv, URL, dict({"file": file, "format": fmt}, **extra))


def job(srv, jid):
    status, _, body = get(srv, URL + "/" + jid)
    return status, json.loads(body)


def wait(srv, jid, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        out = job(srv, jid)[1]["job"]
        if out["state"] != "running":
            return out
        time.sleep(0.05)
    raise AssertionError("job still running")


def download(srv, done):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port)
    conn.request("GET", done["download"])
    res = conn.getresponse()
    return res.status, res.getheader("Content-Type"), res.getheader("Content-Disposition"), res.read()


def run(srv, fmt, file):
    done = wait(srv, start(srv, fmt, file)[1]["job"]["id"])
    assert done["state"] == "done", done
    return done, download(srv, done)


def layers_of(args):
    return args[args.index("--layers") + 1].split(",")


def test_start_answers_running_and_state_is_pollable(server, fake_cli):
    fake_cli(delay=1.0)
    t0 = time.time()
    status, out = start(server)
    assert status == 200 and time.time() - t0 < 0.9
    j = out["job"]
    assert j["state"] == "running" and j["id"] and j["format"] == "pdf"
    assert j["file"] == "rc_led.kicad_pcb" and "phase" in j
    assert job(server, j["id"])[0] == 200
    assert wait(server, j["id"])["state"] == "done"


def test_schematic_pdf_is_one_file_for_all_sheets(server, fake_cli):
    args = fake_cli()
    done, (status, ctype, disp, body) = run(server, "pdf", "rc_led.kicad_sch")
    a = args()
    assert a[:3] == ["sch", "export", "pdf"] and a[-1].endswith("rc_led.kicad_sch")
    assert "--no-background-color" not in a
    assert (status, ctype, body) == (200, "application/pdf", b"%PDF-stub")
    assert disp == 'attachment; filename="rc_led.pdf"'
    assert done["download"].startswith(URL + "/")


def test_schematic_svg_single_sheet_is_a_plain_svg(server, fake_cli):
    args = fake_cli(WRITE_SVGS % (["rc_led.svg"],))
    _, (status, ctype, disp, body) = run(server, "svg", "rc_led.kicad_sch")
    assert args()[:3] == ["sch", "export", "svg"]
    assert (status, ctype, body) == (200, "image/svg+xml", b"<svg>rc_led.svg")
    assert disp == 'attachment; filename="rc_led.svg"'


def test_schematic_svg_multi_sheet_is_a_zip_of_all_sheets(server, fake_cli):
    fake_cli(WRITE_SVGS % (["rc_led.svg", "rc_led-power.svg", "rc_led-mcu.svg"],))
    _, (status, ctype, disp, body) = run(server, "svg", "rc_led.kicad_sch")
    assert (status, ctype) == (200, "application/zip")
    assert disp == 'attachment; filename="rc_led-svg.zip"'
    assert sorted(zipfile.ZipFile(io.BytesIO(body)).namelist()) == [
        "rc_led-mcu.svg", "rc_led-power.svg", "rc_led.svg"]


def test_board_pdf_is_multipage_single_file(server, fake_cli):
    args = fake_cli()
    _, (status, ctype, disp, body) = run(server, "pdf", "rc_led.kicad_pcb")
    a = args()
    assert a[:3] == ["pcb", "export", "pdf"] and "--mode-multipage" in a
    assert (status, ctype, body) == (200, "application/pdf", b"%PDF-stub")
    assert disp == 'attachment; filename="rc_led.pdf"'


def test_board_svg_is_a_zip_with_one_svg_per_layer(server, fake_cli):
    args = fake_cli(WRITE_SVGS % (["rc_led-F_Cu.svg", "rc_led-Edge_Cuts.svg"],))
    _, (status, ctype, disp, body) = run(server, "svg", "rc_led.kicad_pcb")
    a = args()
    assert a[:3] == ["pcb", "export", "svg"] and "--mode-multi" in a
    assert (status, ctype) == (200, "application/zip")
    assert disp == 'attachment; filename="rc_led-svg.zip"'
    assert sorted(zipfile.ZipFile(io.BytesIO(body)).namelist()) == [
        "rc_led-Edge_Cuts.svg", "rc_led-F_Cu.svg"]


def test_default_layers_for_two_layer_board_have_no_paste(server, fake_cli):
    args = fake_cli()
    run(server, "pdf", "rc_led.kicad_pcb")
    assert layers_of(args()) == ["F.Cu", "B.Cu", "F.SilkS", "B.SilkS",
                                 "F.Mask", "B.Mask", "Edge.Cuts"]


def test_default_layers_include_inner_copper_of_a_four_layer_board(server, fake_cli):
    pcb = os.path.join(server.proj, "rc_led.kicad_pcb")
    text = open(pcb).read().replace("(layers\n", '(layers\n(6 "In2.Cu" signal)(4 "In1.Cu" signal)\n', 1)
    open(pcb, "w").write(text)
    args = fake_cli()
    run(server, "pdf", "rc_led.kicad_pcb")
    assert layers_of(args()) == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "F.SilkS",
                                 "B.SilkS", "F.Mask", "B.Mask", "Edge.Cuts"]


def test_explicit_layers_are_exported_exactly(server, fake_cli):
    args = fake_cli()
    run_args = ["F.Paste", "Edge.Cuts"]
    done = wait(server, start(server, layers=run_args)[1]["job"]["id"])
    assert done["state"] == "done" and layers_of(args()) == run_args
    done = wait(server, start(server, layers="B.Cu,F.Fab")[1]["job"]["id"])
    assert layers_of(args()) == ["B.Cu", "F.Fab"]


def test_unknown_layer_is_400_and_named(server, fake_cli):
    fake_cli()
    status, out = start(server, layers=["F.Cu", "Bogus.Layer"])
    assert status == 400 and not out["ok"] and "Bogus.Layer" in out["reason"]
    status, out = start(server, layers=["In1.Cu"])      # not defined by this 2-layer board
    assert status == 400 and "In1.Cu" in out["reason"]
    assert not view_export.JOBS


def test_schematic_ignores_layers(server, fake_cli):
    args = fake_cli()
    done = wait(server, start(server, "pdf", "rc_led.kicad_sch", layers=["Nope"])[1]["job"]["id"])
    assert done["state"] == "done" and "--layers" not in args()


@pytest.mark.parametrize("body", [
    {"file": "rc_led.kicad_pcb", "format": "png"},
    {"file": "rc_led.kicad_pcb"},
    {"file": "rc_led.kicad_pro", "format": "pdf"},
    {"file": "../rc_led.kicad_pcb", "format": "pdf"},
    {"file": "/etc/passwd.kicad_sch", "format": "pdf"},
    {"file": "nope.kicad_sch", "format": "svg"},
])
def test_bad_requests_create_no_job(server, fake_cli, body):
    fake_cli()
    status, out = post(server, URL, body)
    assert 400 <= status < 500 and not out["ok"]
    assert not view_export.JOBS


def test_missing_cli_fails_the_job(server, monkeypatch):
    monkeypatch.setattr(view_export, "JOBS", {})
    monkeypatch.setattr(api, "find_tool", lambda name: None)
    done = wait(server, start(server)[1]["job"]["id"])
    assert done["state"] == "failed" and done["message"] == "kicad-cli not installed"


def test_nonzero_exit_no_file_and_timeout_are_told_apart(server, fake_cli, monkeypatch):
    fake_cli(body='print("boom detail"); sys.exit(3)')
    done = wait(server, start(server)[1]["job"]["id"])
    assert done["state"] == "failed" and "exit 3" in done["message"] and "boom detail" in done["message"]
    fake_cli(body='print("wrote nothing")')
    done = wait(server, start(server)[1]["job"]["id"])
    assert done["state"] == "failed" and "no file produced" in done["message"]
    fake_cli(body='os.makedirs(out, exist_ok=True)')
    done = wait(server, start(server, "svg")[1]["job"]["id"])
    assert done["state"] == "failed" and "no file produced" in done["message"]
    fake_cli(body='print("slow tool")', delay=3)
    monkeypatch.setattr(view_export, "EXPORT_TIMEOUT", 0.5)
    done = wait(server, start(server)[1]["job"]["id"])
    assert done["state"] == "failed" and "time limit" in done["message"]


def test_unknown_job_404_running_job_409_and_kinds_do_not_mix(server, fake_cli):
    assert get(server, URL + "/nope")[0] == 404
    assert get(server, URL + "/nope/download")[0] == 404
    fake_cli(delay=1.0)
    jid = start(server)[1]["job"]["id"]
    assert get(server, URL + "/%s/download" % jid)[0] == 409
    assert get(server, "/api/v1/pcb/export3d/" + jid)[0] == 404
    wait(server, jid)
    three = post(server, "/api/v1/pcb/export3d", {"file": "rc_led.kicad_pcb", "format": "step"})[1]
    assert get(server, URL + "/" + three["job"]["id"])[0] == 404
    assert get(server, "/api/v1/pcb/export3d/" + three["job"]["id"])[0] == 200


def test_outputs_go_to_the_export_dir_and_project_is_unchanged(server, fake_cli, tmp_path):
    fake_cli(WRITE_SVGS % (["a.svg", "b.svg"],))
    before = sorted(os.listdir(server.proj))
    stats = {f: os.stat(os.path.join(server.proj, f)).st_mtime_ns for f in before}
    run(server, "svg", "rc_led.kicad_sch")
    run(server, "svg", "rc_led.kicad_pcb")
    assert sorted(os.listdir(server.proj)) == before
    assert {f: os.stat(os.path.join(server.proj, f)).st_mtime_ns for f in before} == stats
    assert len(os.listdir(tmp_path / "exports")) == 2


def test_routes_are_listed_in_the_api_header():
    assert "/api/v1/pcb/export-render" in api.__doc__


# ---- DXF (boards only) ---------------------------------------------------- #
WRITE_DXF = 'open(out, "w").write("0\\nSECTION")'
WRITE_DXFS = ('os.makedirs(out, exist_ok=True)\n'
              'for n in %r:\n    open(os.path.join(out, n), "w").write("dxf " + n)')
WRONG_FORMAT = "format must be pdf, svg or dxf (dxf for boards only)"


def opt(args, name):
    return args[args.index(name) + 1]


def test_dxf_defaults_to_edge_cuts_in_mm_without_contours_or_drills(server, fake_cli):
    args = fake_cli(WRITE_DXF)
    _, (status, ctype, disp, body) = run(server, "dxf", "rc_led.kicad_pcb")
    a = args()
    assert a[:3] == ["pcb", "export", "dxf"] and opt(a, "--ou") == "mm"
    assert layers_of(a) == ["Edge.Cuts"] and "--use-contours" not in a
    assert opt(a, "--drill-shape-opt") == "0" and "--mode-single" in a
    assert (status, ctype, body) == (200, "image/vnd.dxf", b"0\nSECTION")
    assert disp == 'attachment; filename="rc_led.dxf"'


def test_dxf_drill_holes_flag(server, fake_cli):
    args = fake_cli(WRITE_DXF)
    wait(server, start(server, "dxf", drill_holes=True)[1]["job"]["id"])
    assert opt(args(), "--drill-shape-opt") == "2"
    wait(server, start(server, "dxf", drill_holes=False)[1]["job"]["id"])
    assert opt(args(), "--drill-shape-opt") == "0"


@pytest.mark.parametrize("layers,contours", [
    (["Edge.Cuts"], False), (["F.Cu"], True), (["B.Cu", "Edge.Cuts"], True),
    (["F.SilkS", "Edge.Cuts"], False)])
def test_dxf_contours_only_with_copper(server, fake_cli, layers, contours):
    args = fake_cli(WRITE_DXF)
    wait(server, start(server, "dxf", layers=layers)[1]["job"]["id"])
    assert ("--use-contours" in args()) is contours


def test_dxf_several_layers_one_file_by_default(server, fake_cli):
    args = fake_cli(WRITE_DXF)
    done = wait(server, start(server, "dxf", layers=["F.Cu", "Edge.Cuts"])[1]["job"]["id"])
    assert layers_of(args()) == ["F.Cu", "Edge.Cuts"] and "--mode-multi" not in args()
    assert download(server, done)[2] == 'attachment; filename="rc_led.dxf"'


def test_dxf_per_layer_is_a_zip_with_one_file_per_layer(server, fake_cli):
    names = ["rc_led-F_Cu.dxf", "rc_led-Edge_Cuts.dxf"]
    args = fake_cli(WRITE_DXFS % (names,))
    done = wait(server, start(server, "dxf", layers=["F.Cu", "Edge.Cuts"],
                              per_layer=True)[1]["job"]["id"])
    assert done["state"] == "done" and "--mode-multi" in args()
    status, ctype, disp, body = download(server, done)
    assert (status, ctype) == (200, "application/zip")
    assert disp == 'attachment; filename="rc_led-dxf.zip"'
    assert sorted(zipfile.ZipFile(io.BytesIO(body)).namelist()) == sorted(names)


def test_dxf_per_layer_with_one_layer_is_a_plain_dxf(server, fake_cli):
    fake_cli(WRITE_DXF)
    done = wait(server, start(server, "dxf", per_layer=True)[1]["job"]["id"])
    assert download(server, done)[2] == 'attachment; filename="rc_led.dxf"'


def test_dxf_unknown_layer_is_400(server, fake_cli):
    fake_cli(WRITE_DXF)
    status, out = start(server, "dxf", layers=["Edge.Cuts", "Bogus.Layer"])
    assert status == 400 and "Bogus.Layer" in out["reason"] and not view_export.JOBS


@pytest.mark.parametrize("fmt,file", [("dxf", "rc_led.kicad_sch"), ("png", "rc_led.kicad_pcb")])
def test_wrong_format_message(server, fake_cli, fmt, file):
    fake_cli(WRITE_DXF)
    status, out = start(server, fmt, file)
    assert status == 400 and out["reason"] == WRONG_FORMAT and not view_export.JOBS


def test_dxf_failure_reports_cli_output_and_offers_no_file(server, fake_cli):
    fake_cli(body='print("bad layer detail"); sys.exit(2)')
    done = wait(server, start(server, "dxf")[1]["job"]["id"])
    assert done["state"] == "failed" and "bad layer detail" in done["message"]
    assert "download" not in done
    fake_cli(body='print("nothing")')
    done = wait(server, start(server, "dxf")[1]["job"]["id"])
    assert done["state"] == "failed" and "no file produced" in done["message"]
    fake_cli(body='os.makedirs(out, exist_ok=True)')
    done = wait(server, start(server, "dxf", layers=["F.Cu", "B.Cu"], per_layer=True)[1]["job"]["id"])
    assert done["state"] == "failed" and "download" not in done

"""3D export jobs (STEP / VRML through kicad-cli) over a live server."""
import http.client
import json
import os
import stat
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import view_api_v1 as api  # noqa: E402
import view_export  # noqa: E402
from test_view_api_v1 import get, post, server  # noqa: E402,F401
from netloomcore import library  # noqa: E402

needs_models = pytest.mark.skipif(not library.model_dir(),
                                 reason="KiCad 3D model library missing")

# stands in for kicad-cli: logs its arguments and the board it was given
FAKE_CLI = """#!%(py)s
import sys, time
args = sys.argv[1:]
out = args[args.index("-o") + 1]
open(%(log)r, "w").write(" ".join(args[:3]) + "\\n" + open(args[-1]).read())
time.sleep(%(delay)s)
%(body)s
"""


@pytest.fixture()
def fake_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(view_export, "EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setattr(view_export, "JOBS", {})

    def make(body='open(out, "wb").write(b"ISO-10303-21;DATA")', delay=0):
        log = str(tmp_path / "args.log")
        path = tmp_path / "kicad-cli"
        path.write_text(FAKE_CLI % {"py": sys.executable, "log": log, "delay": delay, "body": body})
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setattr(api, "find_tool", lambda name: str(path))
        return log
    return make


def start(srv, fmt="step", file="rc_led.kicad_pcb"):
    return post(srv, "/api/v1/pcb/export3d", {"file": file, "format": fmt})


def job(srv, jid):
    status, _, body = get(srv, "/api/v1/pcb/export3d/" + jid)
    return status, json.loads(body)


def wait(srv, jid, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        status, out = job(srv, jid)
        if out["job"]["state"] != "running":
            return out["job"]
        time.sleep(0.05)
    raise AssertionError("job still running")


def test_start_answers_running_before_the_tool_finishes(server, fake_cli):
    fake_cli(delay=1.0)
    t0 = time.time()
    status, out = start(server)
    assert status == 200 and time.time() - t0 < 0.9
    j = out["job"]
    assert j["state"] == "running" and j["id"]
    assert j["format"] == "step" and j["file"] == "rc_led.kicad_pcb"
    assert "phase" in j and j["elapsed_s"] >= 0
    assert wait(server, j["id"])["state"] == "done"


@pytest.mark.parametrize("fmt,ext", [("step", ".step"), ("vrml", ".wrl")])
def test_done_job_serves_the_file_as_attachment(server, fake_cli, fmt, ext):
    log = fake_cli()
    jid = start(server, fmt)[1]["job"]["id"]
    done = wait(server, jid)
    assert done["state"] == "done" and done["download"].endswith("/download")
    assert open(log).readline().split() == ["pcb", "export", fmt]
    conn = http.client.HTTPConnection("127.0.0.1", server.port)
    conn.request("GET", done["download"])
    res = conn.getresponse()
    assert res.status == 200 and res.read() == b"ISO-10303-21;DATA"
    assert res.getheader("Content-Disposition") == 'attachment; filename="rc_led%s"' % ext


@needs_models
def test_export_uses_resolved_model_paths(server, fake_cli):
    log = fake_cli()
    pcb = os.path.join(server.proj, "rc_led.kicad_pcb")
    with open(pcb) as fh:
        text = fh.read().replace("${KICAD10_3DMODEL_DIR}", "${KICAD6_3DMODEL_DIR}")
    assert "KICAD6_3DMODEL_DIR" in text
    with open(pcb, "w") as fh:
        fh.write(text)
    wait(server, start(server)[1]["job"]["id"])
    assert "KICAD6_3DMODEL_DIR" not in open(log).read()


def test_progress_changes_while_running(server, fake_cli):
    fake_cli(delay=1.5)
    jid = start(server)[1]["job"]["id"]
    first = job(server, jid)[1]["job"]
    time.sleep(1.1)
    second = job(server, jid)[1]["job"]
    assert second["state"] == "running" and second["elapsed_s"] > first["elapsed_s"]
    wait(server, jid)


def test_missing_cli_fails_the_job(server, monkeypatch):
    monkeypatch.setattr(view_export, "JOBS", {})
    monkeypatch.setattr(api, "find_tool", lambda name: None)
    status, out = start(server)
    assert status == 200
    done = wait(server, out["job"]["id"])
    assert done["state"] == "failed" and "kicad-cli not installed" in done["message"]


def test_tool_error_and_missing_output_fail_with_output_tail(server, fake_cli):
    fake_cli(body='print("boom detail"); sys.exit(3)')
    done = wait(server, start(server)[1]["job"]["id"])
    assert done["state"] == "failed" and "boom detail" in done["message"]
    fake_cli(body='print("wrote nothing")')
    done = wait(server, start(server)[1]["job"]["id"])
    assert done["state"] == "failed" and "wrote nothing" in done["message"]


def test_timeout_fails_the_job(server, fake_cli, monkeypatch):
    fake_cli(body='print("slow tool")', delay=3)
    monkeypatch.setattr(view_export, "EXPORT_TIMEOUT", 0.5)
    done = wait(server, start(server)[1]["job"]["id"])
    assert done["state"] == "failed" and "time limit" in done["message"]


@pytest.mark.parametrize("body", [
    {"file": "rc_led.kicad_pcb", "format": "iges"},
    {"file": "rc_led.kicad_pcb"},
    {"file": "rc_led.kicad_sch", "format": "step"},
    {"file": "../rc_led.kicad_pcb", "format": "step"},
    {"file": "/etc/passwd.kicad_pcb", "format": "step"},
    {"file": "nope.kicad_pcb", "format": "step"},
])
def test_bad_requests_create_no_job(server, fake_cli, body):
    fake_cli()
    status, out = post(server, "/api/v1/pcb/export3d", body)
    assert 400 <= status < 500 and not out["ok"]
    assert not view_export.JOBS


def test_unknown_job_is_404_and_running_job_has_no_download(server, fake_cli):
    assert get(server, "/api/v1/pcb/export3d/nope")[0] == 404
    assert get(server, "/api/v1/pcb/export3d/nope/download")[0] == 404
    fake_cli(delay=1.0)
    jid = start(server)[1]["job"]["id"]
    status, _, body = get(server, "/api/v1/pcb/export3d/%s/download" % jid)
    assert status == 409 and b"ISO-10303" not in body
    wait(server, jid)


def test_export_is_invisible_to_the_project(server, fake_cli):
    fake_cli()
    before = api.design_files(server.proj)
    wait(server, start(server)[1]["job"]["id"])
    assert api.design_files(server.proj) == before
    assert not [f for f in os.listdir(server.proj) if f.endswith((".step", ".wrl"))]

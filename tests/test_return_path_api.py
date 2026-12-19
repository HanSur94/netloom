"""POST /api/v1/pcb/return-path: the return_path.py findings over the viewer API."""
import contextlib
import http.client
import io
import json
import os
import shutil
import sys
import threading
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import return_path  # noqa: E402
import share  # noqa: E402
import view_projects  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "return_path")
URL = "/api/v1/pcb/return-path"


@pytest.fixture()
def srv(tmp_path):
    proj = str(tmp_path / "p")
    os.makedirs(proj)
    for ext in (".kicad_pcb", ".kicad_pro"):
        shutil.copy(os.path.join(FIX, "clock_slot" + ext), proj)
    server = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=SimpleNamespace(project_dir=proj)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=server.server_address[1], proj=proj)
    server.shutdown()


def _post(srv, body):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=20)
    conn.request("POST", URL, body=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def _cli(srv):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        return_path.main([os.path.join(srv.proj, "clock_slot.kicad_pcb"), "--json"])
    return json.loads(buf.getvalue())


def test_matches_cli_json(srv):
    status, out = _post(srv, {"file": "clock_slot.kicad_pcb"})
    expected = _cli(srv)
    assert expected["violations"]            # not vacuous: the .kicad_pro marks a fast class
    assert status == 200
    assert out == expected


def test_empty_body_checks_default_board(srv):
    status, out = _post(srv, {})
    assert status == 200 and out == _cli(srv)


def test_file_outside_project(srv):
    status, out = _post(srv, {"file": "../x.kicad_pcb"})
    assert status == 400 and out == {"ok": False, "reason": "file must be project-relative"}


def test_wrong_extension(srv):
    status, out = _post(srv, {"file": "x.kicad_sch"})
    assert status == 400 and out == {"ok": False, "reason": "bad file"}


def test_check_error_is_api_error(srv):
    with open(os.path.join(srv.proj, "clock_slot.kicad_pcb"), "w") as f:
        f.write("(kicad_pcb (unbalanced")
    status, out = _post(srv, {"file": "clock_slot.kicad_pcb"})
    assert status == 400 and out["ok"] is False and out["reason"]


def test_unfilled_zones_is_a_message_not_an_error(srv):
    pcb = os.path.join(srv.proj, "clock_slot.kicad_pcb")
    text = open(pcb).read()
    start = text.index("(filled_polygon")
    depth, i = 0, start
    while True:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            break
    open(pcb, "w").write(text[:start] + text[i:])
    status, out = _post(srv, {"file": "clock_slot.kicad_pcb"})
    assert status == 200 and out["violations"] == []
    assert "refill zones" in out["message"] and "error" not in out


def test_same_access_as_drc():
    assert "/api/v1/pcb/return-path" in view_projects.PREVIEW_POST_OK
    assert "/api/v1/pcb/return-path" not in share.GUEST_POST
    assert "/api/v1/pcb/drc" not in share.GUEST_POST

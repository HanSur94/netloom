"""POST /api/v1/pcb/stitch-vias: the stitch action of design.stitch-vias from the view API."""
import http.client
import json
import os
import shutil
import sys
import threading
from functools import partial
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_board  # noqa: E402
import common  # noqa: E402
import netloom as ev  # noqa: E402
import pcb_model as pm  # noqa: E402
import view_api_v1 as api  # noqa: E402


def _tool(fn):
    try:
        return fn()
    except SystemExit:
        return None


KCLI = _tool(common.kicad_cli)
KPY = _tool(common.kicad_python)
needs_kicad = pytest.mark.skipif(not (KCLI and KPY and os.path.exists(KCLI)
                                      and os.path.exists(KPY)),
                                 reason="KiCad Python or kicad-cli not available")

FIX = os.path.join(ROOT, "tests", "fixtures", "stitch")
BOARD = "rc_led_zone.kicad_pcb"


@pytest.fixture()
def server(tmp_path):
    proj = str(tmp_path / "proj")
    shutil.copytree(FIX, proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj,
                                  viewer=SimpleNamespace(project_dir=proj)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=srv.server_address[1], proj=proj)
    srv.shutdown()


def _post(srv, body):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=300)
    conn.request("POST", "/api/v1/pcb/stitch-vias", json.dumps(body),
                 {"Content-Type": "application/json"})
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def _bytes(srv):
    with open(os.path.join(srv.proj, BOARD), "rb") as fh:
        return fh.read()


def _vias(srv):
    return pm.PcbModel.load(os.path.join(srv.proj, BOARD)).items()["vias"]


@needs_kicad
def test_stitch_adds_vias_and_returns_the_result(server):
    before = len(_vias(server))
    status, out = _post(server, {"net": "GND", "mode": "grid", "actor": "me", "client": "tab1"})
    assert status == 200 and out["ok"], out
    assert out["vias_added"] > 0 and out["note"]
    assert "dropped" in out and "violations" in out
    assert len(_vias(server)) == before + out["vias_added"]
    assert out["document"]
    assert api._WRITERS[BOARD]["actor"] == "me"


@needs_kicad
def test_refusal_is_409_and_writes_nothing(server, monkeypatch):
    cands = agent_board.via_stitch.stitch(os.path.join(server.proj, BOARD), net="GND")["candidates"]
    rep = {"violations": [{"type": "clearance", "items": [{"pos": {"x": c["x"], "y": c["y"]}}]}
                          for c in cands],
           "unconnected_items": []}
    monkeypatch.setattr(agent_board, "_stitch_drc", lambda *a, **k: rep)
    before = _bytes(server)
    status, out = _post(server, {})
    assert status == 409 and out["ok"] is False and out["reason"]
    assert _bytes(server) == before


def test_missing_kicad_is_a_409_refusal(server, monkeypatch):
    monkeypatch.setattr(agent_board, "_stitch_tools", lambda: "\0")
    before = _bytes(server)
    status, out = _post(server, {})
    assert status == 409 and out["ok"] is False and "KiCad" in out["reason"]
    assert _bytes(server) == before


@pytest.mark.parametrize("body", [{"mode": "fence"}, {"pitch": 0}])
def test_bad_input_is_400(server, body):
    before = _bytes(server)
    status, out = _post(server, body)
    assert status == 400 and out["ok"] is False and out["reason"]
    assert _bytes(server) == before

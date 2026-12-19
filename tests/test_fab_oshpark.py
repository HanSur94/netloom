"""OSH Park estimate (GET /api/v1/fab/package) and upload (POST /api/v1/fab/send-to-oshpark).

The upload goes to a fake HTTP server; nothing here contacts oshpark.com.
"""

import http.client
import http.server
import json
import os
import shutil
import sys
import threading
import time
from functools import partial
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import netloom as ev  # noqa: E402
import settings_store  # noqa: E402
import view_fab_quote  # noqa: E402

DEMO = os.path.join(ROOT, "demos", "rc_led-loop", "rc_led.kicad_pcb")
RESPONSE = os.path.join(ROOT, "tests", "fixtures", "oshpark", "import_response.json")


class Fake:
    """An OSH Park stand-in: records every request, answers `status`/`body`."""

    def __init__(self):
        self.requests = []
        self.status = 200
        with open(RESPONSE, "rb") as fh:
            self.body = fh.read()
        self.delay = 0
        fake = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.requests.append({"path": self.path, "ctype": self.headers.get("Content-Type"),
                                      "body": data})
                time.sleep(fake.delay)
                try:
                    self.send_response(fake.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(fake.body)))
                    self.end_headers()
                    self.wfile.write(fake.body)
                except OSError:
                    pass

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]


@pytest.fixture()
def fake():
    f = Fake()
    yield f
    f.srv.shutdown()


@pytest.fixture()
def server(monkeypatch, tmp_path_factory, fake):
    proj = str(tmp_path_factory.mktemp("osh-"))
    shutil.copy(DEMO, proj)
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH",
                       str(tmp_path_factory.mktemp("osh-settings-") / "settings.json"))
    monkeypatch.setattr(view_fab_quote, "OSHPARK_BASE", fake.base)
    monkeypatch.setattr(view_fab_quote, "OSHPARK_TIMEOUT", 1.5)
    viewer = SimpleNamespace(project_dir=proj)
    srv = ev.http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(ev.Handler, directory=proj, viewer=viewer))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(port=srv.server_address[1], proj=proj)
    srv.shutdown()


def _req(srv, method, path, payload=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=10)
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    conn.request(method, path, body=body, headers={"Content-Type": "application/json"})
    res = conn.getresponse()
    return res.status, json.loads(res.read())


def _zip(srv, name="rc_led-fab.zip"):
    os.makedirs(os.path.join(srv.proj, "fab"), exist_ok=True)
    with open(os.path.join(srv.proj, "fab", name), "wb") as fh:
        fh.write(b"PK\x03\x04zipbytes")


TWO = ('(0 "F.Cu" signal)', '(2 "B.Cu" signal)')


def _board(tmp_path, outline, layers=TWO):
    path = tmp_path / "b.kicad_pcb"
    path.write_text('(kicad_pcb (version 20240108) (layers %s (25 "Edge.Cuts" user))\n%s)'
                    % (" ".join(layers), outline))
    return str(path)


# ---- the estimate ----------------------------------------------------------- #

@pytest.mark.parametrize("data", [b"(kicad_pcb (layers \xff\xfe", b"(kicad_pcb (gr_line (start 1", b""])
@pytest.mark.parametrize("choice", ["other", "oshpark"])
def test_unreadable_board_still_gets_a_package(server, choice, data):
    settings_store.write({"fab_choice": choice})
    with open(os.path.join(server.proj, "rc_led.kicad_pcb"), "wb") as fh:
        fh.write(data)
    code, out = _req(server, "GET", "/api/v1/fab/package")
    assert code == 200 and out["fab_choice"] == choice
    if choice == "other":
        assert out["oshpark"] is None
    else:
        assert out["oshpark"]["price"] is None and out["oshpark"]["reason"]


def test_package_estimates_the_demo_board(server):
    settings_store.write({"fab_choice": "oshpark"})
    code, out = _req(server, "GET", "/api/v1/fab/package")
    assert code == 200
    assert out["fab_choice"] == "oshpark"
    est = out["oshpark"]
    assert (est["width_mm"], est["height_mm"]) == (30, 18)
    assert est["area_in2"] == 0.84 and abs(est["area_exact_in2"] - 0.8370) < 0.001
    assert est["layers"] == 2
    assert est["price"] == 4.19 and est["per"] == 3 and est["reason"] is None


def test_package_reports_the_saved_fab_choice(server):
    settings_store.write({"fab_choice": "oshpark"})
    assert _req(server, "GET", "/api/v1/fab/package")[1]["fab_choice"] == "oshpark"


RECT = '(gr_rect (start 100 100) (end 125.4 125.4) (layer "Edge.Cuts"))'   # 1 in square


def test_two_layers_cost_five_dollars_a_square_inch(tmp_path):
    est = view_fab_quote.oshpark_estimate(_board(tmp_path, RECT))
    assert est["price"] == 5.0 and est["area_exact_in2"] == pytest.approx(1.0)


def test_four_layers_cost_ten_dollars_a_square_inch(tmp_path):
    layers = ('(0 "F.Cu" signal)', '(4 "In1.Cu" signal)', '(6 "In2.Cu" signal)', '(2 "B.Cu" signal)')
    est = view_fab_quote.oshpark_estimate(_board(tmp_path, RECT, layers))
    assert est["layers"] == 4 and est["price"] == 10.0


def test_price_rounds_to_cents_from_the_exact_area(tmp_path):
    # 10 x 10 mm = 0.155 in2 -> $0.775 -> 0.78 (not from the shown 0.16 in2, which would give 0.80)
    rect = '(gr_rect (start 0 0) (end 10 10) (layer "Edge.Cuts"))'
    est = view_fab_quote.oshpark_estimate(_board(tmp_path, rect))
    assert est["area_in2"] == 0.16 and est["price"] == 0.78


def test_six_layers_have_no_price(tmp_path):
    layers = (('(0 "F.Cu" signal)',) + tuple('(%d "In%d.Cu" signal)' % (2 * i + 2, i) for i in range(1, 5))
              + ('(2 "B.Cu" signal)',))
    est = view_fab_quote.oshpark_estimate(_board(tmp_path, RECT, layers))
    assert est["layers"] == 6 and est["price"] is None
    assert "no price for 6 copper layers" in est["reason"] and "OSH Park" in est["reason"]


def test_odd_outline_is_priced_as_its_bounding_box(tmp_path):
    l_shape = "".join('(gr_line (start %s %s) (end %s %s) (layer "Edge.Cuts"))' % seg for seg in (
        (0, 0, 20, 0), (20, 0, 20, 10), (20, 10, 10, 10), (10, 10, 10, 20), (10, 20, 0, 20), (0, 20, 0, 0)))
    box = '(gr_rect (start 0 0) (end 20 20) (layer "Edge.Cuts"))'
    a = view_fab_quote.oshpark_estimate(_board(tmp_path, l_shape))
    b = view_fab_quote.oshpark_estimate(_board(tmp_path, box))
    assert (a["width_mm"], a["height_mm"]) == (20, 20)
    assert a["price"] == b["price"] and a["area_exact_in2"] == b["area_exact_in2"]


def test_polygon_and_circle_outlines(tmp_path):
    poly = '(gr_poly (pts (xy 0 0) (xy 30 0) (xy 30 5) (xy 0 5)) (layer "Edge.Cuts"))'
    assert view_fab_quote.oshpark_estimate(_board(tmp_path, poly))["width_mm"] == 30
    circle = '(gr_circle (center 10 10) (end 15 10) (layer "Edge.Cuts"))'
    est = view_fab_quote.oshpark_estimate(_board(tmp_path, circle))
    assert (est["width_mm"], est["height_mm"]) == (10, 10)


def test_arc_bulging_past_its_end_points_is_covered(tmp_path):
    # half circle of radius 10 around (0, 0): end points at (-10, 0) and (10, 0), apex at (0, -10)
    arc = '(gr_arc (start -10 0) (mid 0 -10) (end 10 0) (layer "Edge.Cuts"))'
    est = view_fab_quote.oshpark_estimate(_board(tmp_path, arc))
    assert (est["width_mm"], est["height_mm"]) == (20, 10)


def test_no_outline_means_no_price(tmp_path):
    est = view_fab_quote.oshpark_estimate(_board(tmp_path, ""))
    assert est["price"] is None and "outline" in est["reason"]


# ---- the upload ------------------------------------------------------------- #

def test_upload_posts_the_zip_once_and_returns_the_url(server, fake):
    settings_store.write({"fab_choice": "oshpark"})
    _zip(server)
    code, out = _req(server, "POST", "/api/v1/fab/send-to-oshpark", {})
    assert code == 200 and out["url"] == "https://oshpark.com/import/9b1c4d5e"
    assert len(fake.requests) == 1
    req = fake.requests[0]
    assert req["path"] == "/import.json"
    assert req["ctype"].startswith("multipart/form-data; boundary=")
    assert b'name="file"; filename="rc_led-fab.zip"' in req["body"]
    assert b"PK\x03\x04zipbytes" in req["body"]


def test_body_url_is_ignored(server, fake):
    settings_store.write({"fab_choice": "oshpark"})
    _zip(server)
    code, out = _req(server, "POST", "/api/v1/fab/send-to-oshpark",
                     {"url": "http://127.0.0.1:1/evil", "base": "http://evil.example"})
    assert code == 200 and len(fake.requests) == 1


def test_upload_needs_the_oshpark_choice(server, fake):
    _zip(server)
    code, out = _req(server, "POST", "/api/v1/fab/send-to-oshpark", {})
    assert code == 409 and "url" not in out and fake.requests == []


def test_upload_without_a_zip_asks_for_the_package(server, fake):
    settings_store.write({"fab_choice": "oshpark"})
    code, out = _req(server, "POST", "/api/v1/fab/send-to-oshpark", {})
    assert code == 409 and "generate the fab package first" in out["reason"]
    assert fake.requests == []


@pytest.mark.parametrize("status,body,expect", [
    (500, b'{"error": "OSH Park is down"}', "OSH Park is down"),
    (422, b'{"message": "bad zip"}', "bad zip"),
    (200, b"<html>not json", "unreadable"),
    (200, b'{"id": "x"}', "no project link"),
    (200, b'{"url": "javascript:alert(1)"}', "no project link"),
    (200, b'{"url": "ftp://oshpark.com/x"}', "no project link"),
])
def test_upload_failures_carry_a_message_and_no_url(server, fake, status, body, expect):
    settings_store.write({"fab_choice": "oshpark"})
    _zip(server)
    fake.status, fake.body = status, body
    code, out = _req(server, "POST", "/api/v1/fab/send-to-oshpark", {})
    assert code >= 400 and "url" not in out
    assert expect in out["reason"]


def test_upload_timeout_is_reported(server, fake):
    settings_store.write({"fab_choice": "oshpark"})
    _zip(server)
    fake.delay = 4
    code, out = _req(server, "POST", "/api/v1/fab/send-to-oshpark", {})
    assert code == 504 and "url" not in out and "did not answer" in out["reason"]


def test_unreachable_server_is_reported(server, monkeypatch):
    settings_store.write({"fab_choice": "oshpark"})
    _zip(server)
    monkeypatch.setattr(view_fab_quote, "OSHPARK_BASE", "http://127.0.0.1:1")
    code, out = _req(server, "POST", "/api/v1/fab/send-to-oshpark", {})
    assert code == 502 and "url" not in out


def test_default_base_is_oshpark_com():
    assert view_fab_quote.DEFAULT_OSHPARK_BASE == "https://oshpark.com"


def test_readme_documents_the_oshpark_upload():
    with open(os.path.join(ROOT, "docs", "reference", "manual.md"), encoding="utf-8") as fh:
        text = fh.read()
    for word in ("/api/v1/fab/send-to-oshpark", "NETLOOM_OSHPARK_BASE", "import.json"):
        assert word in text

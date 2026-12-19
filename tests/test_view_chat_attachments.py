"""Per-thread chat attachments: POST /api/v1/chat/attach, GET /api/v1/chat/attachment."""

import base64
import http.client
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_view_api_v1 import server  # noqa: E402,F401  (fixture)
import view_chat  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0" + b"\x01" * 32
PDF = b"%PDF-1.4\n" + b"x" * 32
MIB = 1024 * 1024


def call(srv, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs["Content-Type"] = "application/json"
    conn.request(method, path, data, hdrs)
    res = conn.getresponse()
    return res.status, res.getheader("Content-Type"), res.read()


def upload(srv, name, content, channel=None, headers=None):
    body = {"name": name, "data": base64.b64encode(content).decode()}
    if channel is not None:
        body["channel"] = channel
    status, _, raw = call(srv, "POST", "/api/v1/chat/attach", body, headers)
    return status, json.loads(raw)


def files_under(srv):
    base = os.path.join(srv.proj, ".netloom", "attachments")
    return [os.path.join(d, f) for d, _, fs in os.walk(base) for f in fs]


@pytest.mark.parametrize("name,content,mime", [
    ("a.png", PNG, "image/png"), ("a.JPG", JPG, "image/jpeg"),
    ("a.jpeg", JPG, "image/jpeg"), ("a.pdf", PDF, "application/pdf")])
def test_upload_stores_and_serves(server, name, content, mime):
    status, out = upload(server, name, content, "0a1b2c3d")
    assert status == 200 and out["ok"]
    att = out["attachment"]
    assert att["type"] == mime and att["size"] == len(content)
    assert att["name"].lower().endswith(os.path.splitext(name)[1].lower())
    path = os.path.join(server.proj, ".netloom", "attachments", "0a1b2c3d", att["name"])
    assert open(path, "rb").read() == content
    status, ctype, body = call(server, "GET", "/api/v1/chat/attachment?channel=0a1b2c3d&name=" + att["name"])
    assert status == 200 and ctype == mime and body == content


def test_default_channel_main_and_other_thread_404(server):
    _, out = upload(server, "a.png", PNG)
    name = out["attachment"]["name"]
    assert os.path.isfile(os.path.join(server.proj, ".netloom", "attachments", "main", name))
    assert call(server, "GET", "/api/v1/chat/attachment?channel=0a1b2c3d&name=" + name)[0] == 404
    assert call(server, "GET", "/api/v1/chat/attachment?channel=main&name=nope.png")[0] == 404
    assert call(server, "GET", "/api/v1/chat/attachment?channel=main&name=..%2F..%2Fx.png")[0] == 400
    assert call(server, "GET", "/api/v1/chat/attachment?channel=..&name=" + name)[0] == 400


def test_same_name_twice_is_unique(server):
    a = upload(server, "s.png", PNG)[1]["attachment"]["name"]
    b = upload(server, "s.png", PNG + b"2")[1]["attachment"]["name"]
    assert a != b
    assert len(files_under(server)) == 2


def test_big_upload_ok_but_other_routes_keep_cap(server):
    status, out = upload(server, "big.png", PNG + b"\0" * (3 * MIB))
    assert status == 200 and out["ok"]
    status, _, raw = call(server, "POST", "/api/v1/presence", {"note": "x" * (300 * 1024)})
    assert status == 413 and "KiB" in json.loads(raw)["reason"]


def test_exact_limit_accepted_and_over_rejected(server):
    assert upload(server, "ok.png", PNG + b"\0" * (10 * MIB - len(PNG)))[0] == 200
    for f in files_under(server):
        os.remove(f)
    status, out = upload(server, "big.png", PNG + b"\0" * (10 * MIB - len(PNG) + 1))
    assert 400 <= status < 500 and "10 MB" in out["reason"]
    assert files_under(server) == []


def test_body_over_route_cap_names_limit(server):
    status, out = upload(server, "huge.png", PNG + b"\0" * (15 * MIB))
    assert 400 <= status < 500 and "10 MB" in out["reason"]
    assert files_under(server) == []


@pytest.mark.parametrize("name,content", [
    ("a.gif", PNG), ("a.png.exe", PNG), ("a", PNG),
    ("sketch.png", b"hello text"), ("x.png", PDF), ("x.pdf", PNG), ("x.jpg", PNG)])
def test_bad_type_rejected(server, name, content):
    status, out = upload(server, name, content)
    assert 400 <= status < 500 and "png, jpg, pdf" in out["reason"]
    assert files_under(server) == []


@pytest.mark.parametrize("data", ["", "@@@not base64@@@", "abc"])
def test_bad_base64_rejected(server, data):
    status, _, raw = call(server, "POST", "/api/v1/chat/attach", {"name": "a.png", "data": data})
    assert 400 <= status < 500 and not json.loads(raw)["ok"]
    assert files_under(server) == []


@pytest.mark.parametrize("channel", ["../../x", "abc", "0a1b2c3d4", "0A1B2C3D"])
def test_bad_channel_400(server, channel):
    assert upload(server, "a.png", PNG, channel)[0] == 400
    assert files_under(server) == []


@pytest.mark.parametrize("name", ["", "../a.png", "a/b.png", "a\\b.png", "a..b.png"])
def test_bad_filename_400(server, name):
    assert upload(server, name, PNG)[0] == 400
    assert files_under(server) == []


def test_foreign_origin_and_host_refused(server):
    body = {"name": "a.png", "data": base64.b64encode(PNG).decode()}
    assert call(server, "POST", "/api/v1/chat/attach", body, {"Origin": "http://evil.example"})[0] == 403
    assert call(server, "POST", "/api/v1/chat/attach", body, {"Host": "evil.example"})[0] == 403
    assert files_under(server) == []
    _, out = upload(server, "a.png", PNG)
    url = "/api/v1/chat/attachment?channel=main&name=" + out["attachment"]["name"]
    assert call(server, "GET", url, None, {"Host": "evil.example"})[0] == 403


def test_doc_route_does_not_serve_attachments(server):
    _, out = upload(server, "a.png", PNG, "0a1b2c3d")
    name = out["attachment"]["name"]
    for p in ("/doc/" + name, "/doc/.netloom/attachments/0a1b2c3d/" + name):
        try:
            status, _, body = call(server, "GET", p)
        except http.client.RemoteDisconnected:   # the fixture viewer has no find_export
            continue
        assert status != 200 and body != PNG


def test_listing_helpers(server):
    _, out = upload(server, "a.pdf", PDF, "0a1b2c3d")
    att = out["attachment"]
    assert view_chat.list_attachments(server.proj, "0a1b2c3d") == [att]
    assert view_chat.attachment_info(server.proj, "0a1b2c3d", att["name"]) == att
    assert view_chat.attachment_info(server.proj, "main", att["name"]) is None
    assert view_chat.attachment_info(server.proj, "0a1b2c3d", "../x") is None
    assert view_chat.list_attachments(server.proj, "main") == []


# --- chat/send references stored attachments -------------------------------

import netloom  # noqa: E402


@pytest.fixture
def dispatched(monkeypatch):
    calls = []
    monkeypatch.setattr(netloom, "dispatch_now", lambda *a, **k: calls.append(a))
    return calls


def _lines(proj, channel):
    path = netloom.chat_path(proj, channel)
    return open(path, encoding="utf-8").read().splitlines() if os.path.exists(path) else []


def _inbox(proj):
    d = os.path.join(proj, ".netloom", "inbox")
    return os.listdir(d) if os.path.isdir(d) else []


@pytest.fixture
def agent_mode(monkeypatch):
    import agent_core
    monkeypatch.setattr(agent_core, "llm_config", lambda: ("http://x", "k", "m"))
    calls = []
    monkeypatch.setattr(netloom, "_agent_worker", lambda *a: calls.append(a))
    return calls


@pytest.mark.parametrize("channel", ["main", "0a1b2c3d"])
@pytest.mark.parametrize("mode", ["hermes", "agent"])
def test_send_with_attachments_lands_in_transcript(server, dispatched, agent_mode, channel, mode):
    _, up = upload(server, "a.png", PNG, channel)
    att = up["attachment"]
    status, _, raw = call(server, "POST", "/api/v1/chat/send",
                          {"text": "look", "channel": channel, "mode": mode,
                           "attachments": [att["name"]]})
    assert status == 200 and json.loads(raw)["ok"]
    row = json.loads(_lines(server.proj, channel)[-1])
    assert row["role"] == "user" and row["attachments"] == [att]
    status, _, raw = call(server, "GET", "/api/v1/chat?channel=" + channel)
    assert json.loads(raw)["rows"][-1]["attachments"] == [att]
    if mode == "hermes":
        assert len(_inbox(server.proj)) == 1 and len(dispatched) == 1


def test_send_without_attachments_keeps_row_format(server, dispatched):
    for extra in ({}, {"attachments": None}, {"attachments": []}):
        call(server, "POST", "/api/v1/chat/send", dict({"text": "x"}, **extra))
        row = json.loads(_lines(server.proj, "main")[-1])
        assert list(row) == ["ts", "role", "text", "id", "channel", "scope"]


def test_unknown_attachment_rejected_without_side_effects(server, dispatched, agent_mode):
    _, up = upload(server, "a.png", PNG, "0a1b2c3d")
    good = up["attachment"]["name"]
    for bad in ("nope-12345678.png", "../x.png", "0a1b2c3d/" + good, good):  # good: other thread
        for mode in ("hermes", "agent"):
            for names in ([bad], [good, bad]):
                if bad == good and names == [good, bad]:
                    continue
                status, _, raw = call(server, "POST", "/api/v1/chat/send",
                                      {"text": "x", "channel": "main", "mode": mode,
                                       "attachments": names})
                out = json.loads(raw)
                assert 400 <= status < 500 and out["ok"] is False and out["reason"]
    assert _lines(server.proj, "main") == [] and _inbox(server.proj) == []
    assert dispatched == [] and agent_mode == []


@pytest.mark.parametrize("bad", ["a.png", {"a": 1}, [1], [["x"]], [None], 5])
def test_attachments_not_list_of_strings_is_400(server, dispatched, bad):
    status, _, _ = call(server, "POST", "/api/v1/chat/send", {"text": "x", "attachments": bad})
    assert status == 400
    assert _lines(server.proj, "main") == [] and _inbox(server.proj) == [] and dispatched == []


def test_send_refuses_unknown_skill(server, dispatched):
    status, _, raw = call(server, "POST", "/api/v1/chat/send",
                          {"text": "go", "skill": "review-net"})
    assert status == 400 and "review-net" in raw.decode()
    assert _lines(server.proj, "main") == []


def test_send_accepts_existing_skill_and_refuses_it_once_removed(server, dispatched):
    from pathlib import Path
    d = Path(server.proj) / ".netloom" / "skills"
    d.mkdir(parents=True)
    f = d / "review-net.md"
    f.write_text("---\nname: review-net\ndescription: d\n---\nbody\n")
    status, _, _ = call(server, "POST", "/api/v1/chat/send",
                        {"text": "go", "skill": "review-net"})
    assert status == 200
    f.unlink()
    status, _, _ = call(server, "POST", "/api/v1/chat/send",
                        {"text": "go", "skill": "review-net"})
    assert status == 400

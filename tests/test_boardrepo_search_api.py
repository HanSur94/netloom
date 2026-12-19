"""boardrepo: POST /api/v1/boardrepo/search returns the boardrepo.search envelope; no project needed."""

import json
import os
import sys
from types import SimpleNamespace

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import boardrepo  # noqa: E402
import boardrepo_mcp  # noqa: E402
import settings_store  # noqa: E402
import view_api_v1  # noqa: E402
import web_tools  # noqa: E402
from test_boardrepo_search import Server  # noqa: E402


class Req:
    def __init__(self, path, body):
        raw = json.dumps(body).encode()
        self.path = path
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = SimpleNamespace(read=lambda n: raw[:n])
        self.sent = None

    def _json(self, code, obj):
        self.sent = (code, obj)


@pytest.fixture
def server(monkeypatch):
    s = Server()
    monkeypatch.setattr(boardrepo_mcp, "urllib_opener", s)
    monkeypatch.setattr(web_tools, "_system_resolver", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": True})
    monkeypatch.delenv(boardrepo.TOKEN_ENV, raising=False)
    return s


def post(body):
    req = Req("/api/v1/boardrepo/search", body)
    view_api_v1.handle_post(req, None)      # no project open
    return req.sent


def test_search_returns_hits(server):
    code, body = post({"query": "smartknob"})
    assert code == 200 and body["ok"] is True and body["code"] == ""
    hit = next(h for h in body["hits"] if "scottbez1/smartknob" in h["link"])
    assert hit["link"].startswith("boardrepo.com/scottbez1/smartknob")
    assert "scottbez1" in json.dumps(hit) and "smartknob" in json.dumps(hit)
    assert set(body) == {"ok", "code", "message", "hits"}
    assert server.calls()[0][1]["arguments"] == {"query": "smartknob"}


@pytest.mark.parametrize("body", [{}, {"query": 5}, {"query": None}, {"query": ["a"]}])
def test_bad_query_makes_no_request(server, body):
    code, res = post(body)
    assert res["ok"] is False and res["code"] == "bad_query" and res["hits"] == []
    assert server.requests == []


def test_web_off_is_an_envelope(server, monkeypatch):
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": False})
    _, res = post({"query": "smartknob"})
    assert res["ok"] is False and res["code"] == "web_disabled"
    assert server.requests == []


def test_documented_in_the_module_docstring():
    assert "/api/v1/boardrepo/search" in view_api_v1.__doc__

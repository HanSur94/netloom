"""web.search: Brave, Tavily and SearXNG through a fake opener (no network)."""
import io
import json
import os
import socket
import sys
import urllib.error
import urllib.parse

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import web_tools  # noqa: E402

KEY = "sk-secret-key-1234"


class Resp:
    def __init__(self, body, status=200):
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = {"Content-Type": "application/json"}
        self.pos = 0

    def read(self, n=-1):
        end = len(self.body) if n < 0 else self.pos + n
        out, self.pos = self.body[self.pos:end], end
        return out


class Opener:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def body_of(req):
    return json.loads(req.data.decode())


def query_of(req):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)


BRAVE = {"web": {"results": [
    {"title": "LM317 <b>app</b> note", "url": "https://ti.com/lm317", "description": "Adjustable\nregulator",
     "page_age": "2024-05-01T00:00:00"},
    {"title": "Other", "url": "https://example.com/x", "description": "no date"}]}}
TAVILY = {"results": [
    {"title": "LM317 app note", "url": "https://ti.com/lm317", "content": "Adjustable regulator",
     "published_date": "2024-05-01"},
    {"title": "Other", "url": "https://example.com/x", "content": "no date"}]}
SEARX = {"results": [
    {"title": "LM317 app note", "url": "https://ti.com/lm317", "content": "Adjustable regulator",
     "publishedDate": "2024-05-01T00:00:00"},
    {"title": "Other", "url": "https://example.com/x", "content": "no date"}]}


def cfg(provider, url="", key=KEY):
    return (provider, url, key)


def run(provider, answer, key=KEY, url="https://searx.example", **kw):
    op = Opener(Resp(answer))
    return web_tools.search("lm317 app note", config=cfg(provider, url, key), opener=op, **kw), op


@pytest.mark.parametrize("provider,data", [("brave", BRAVE), ("tavily", TAVILY), ("searxng", SEARX)])
def test_results_have_title_url_snippet_and_date_only_when_given(provider, data):
    res, _ = run(provider, data)
    assert "error" not in res
    first, second = res["results"]
    assert first["url"] == "https://ti.com/lm317"
    assert first["snippet"].startswith("Adjustable")
    assert first["date"].startswith("2024-05-01")
    assert "date" not in second
    assert "<b>" not in first["title"] and "\n" not in first["snippet"]
    assert "https://ti.com/lm317" in res["text"]
    assert res["text"].startswith("[BEGIN UNTRUSTED WEB CONTENT")
    assert res["text"].endswith("]") and "[END UNTRUSTED WEB CONTENT" in res["text"]


def test_brave_request():
    _, op = run("brave", BRAVE, max_results=3, site="ti.com", recency="year")
    req = op.requests[0]
    q = query_of(req)
    assert req.full_url.startswith("https://api.search.brave.com/res/v1/web/search?")
    assert q["q"] == ["lm317 app note site:ti.com"]
    assert q["count"] == ["3"] and q["freshness"] == ["py"]
    assert req.get_header("X-subscription-token") == KEY
    assert KEY not in req.full_url


def test_brave_month_and_no_recency():
    _, op = run("brave", BRAVE, recency="month")
    assert query_of(op.requests[0])["freshness"] == ["pm"]
    _, op = run("brave", BRAVE, recency="any")
    assert "freshness" not in query_of(op.requests[0])
    assert query_of(op.requests[0])["count"] == ["5"]


def test_tavily_request():
    _, op = run("tavily", TAVILY, max_results=4, site="ti.com", recency="month")
    req = op.requests[0]
    assert req.full_url == "https://api.tavily.com/search" and req.get_method() == "POST"
    body = body_of(req)
    assert body["query"] == "lm317 app note" and body["max_results"] == 4
    assert body["include_domains"] == ["ti.com"] and body["time_range"] == "month"
    assert req.get_header("Authorization") == "Bearer " + KEY


def test_tavily_without_filters():
    _, op = run("tavily", TAVILY)
    body = body_of(op.requests[0])
    assert "include_domains" not in body and "time_range" not in body
    assert body["max_results"] == 5


def test_searxng_request_and_result_count():
    many = {"results": [{"title": "t%d" % i, "url": "https://e.com/%d" % i} for i in range(8)]}
    res, op = run("searxng", many, max_results=2, site="ti.com", recency="year")
    req = op.requests[0]
    q = query_of(req)
    assert req.full_url.startswith("https://searx.example/search?")
    assert q["q"] == ["lm317 app note site:ti.com"] and q["format"] == ["json"]
    assert q["time_range"] == ["year"]
    assert len(res["results"]) == 2


def test_searxng_key_is_optional_and_sent_when_present():
    _, op = run("searxng", SEARX, key="")
    assert op.requests[0].get_header("Authorization") is None
    _, op = run("searxng", SEARX)
    assert op.requests[0].get_header("Authorization") == "Bearer " + KEY


def test_max_results_default_and_cap():
    many = {"web": {"results": [{"title": "t", "url": "https://e.com/%d" % i} for i in range(30)]}}
    res, op = run("brave", many)
    assert query_of(op.requests[0])["count"] == ["5"] and len(res["results"]) == 5
    res, op = run("brave", many, max_results=50)
    assert query_of(op.requests[0])["count"] == ["10"] and len(res["results"]) == 10


@pytest.mark.parametrize("kw", [
    {"query": ""}, {"query": "   "}, {"query": None}, {"query": 5},
    {"query": "x" * 1000},
    {"query": "x", "max_results": 0}, {"query": "x", "max_results": "3"},
    {"query": "x", "max_results": True}, {"query": "x", "max_results": 2.5},
    {"query": "x", "recency": "week"}, {"query": "x", "recency": 3},
    {"query": "x", "site": 3}, {"query": "x", "site": "bad domain/../x"},
])
def test_invalid_arguments_are_error_results(kw):
    op = Opener(Resp(BRAVE))
    res = web_tools.search(config=cfg("brave"), opener=op, **kw)
    assert res["error"] and res["text"].startswith("[BEGIN UNTRUSTED")
    assert not op.requests


def test_site_may_be_given_as_url():
    _, op = run("brave", BRAVE, site="https://www.TI.com/")
    assert query_of(op.requests[0])["q"] == ["lm317 app note site:www.ti.com"]


@pytest.mark.parametrize("provider", ["brave", "tavily", "searxng"])
def test_http_error_is_an_error_result(provider):
    op = Opener(Resp(b"denied", status=401))
    res = web_tools.search("x", config=cfg(provider, "https://s.example"), opener=op)
    assert "401" in res["error"] and res["results"] == []
    assert "Error:" in res["text"]


@pytest.mark.parametrize("err", [
    socket.timeout("timed out"), TimeoutError(),
    urllib.error.URLError(socket.timeout("timed out"))])
def test_timeout_is_an_error_result(err):
    res = web_tools.search("x", config=cfg("brave"), opener=Opener(err))
    assert "did not answer" in res["error"]


def test_network_error_is_an_error_result():
    res = web_tools.search("x", config=cfg("brave"),
                           opener=Opener(urllib.error.URLError("connection refused")))
    assert "connection refused" in res["error"]


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"web": 3}', b'{"other": 1}', b"null"])
@pytest.mark.parametrize("provider", ["brave", "tavily", "searxng"])
def test_malformed_body_is_an_error_result(provider, body):
    op = Opener(Resp(body))
    res = web_tools.search("x", config=cfg(provider, "https://s.example"), opener=op)
    assert res["error"]


def test_unexpected_exception_is_an_error_result():
    res = web_tools.search("x", config=cfg("brave"), opener=Opener(RuntimeError("boom")))
    assert res["error"]


def test_empty_result_list_is_not_an_error():
    res, _ = run("brave", {"web": {"results": []}})
    assert "error" not in res and res["results"] == []


# ---- configuration ----------------------------------------------------------- #

@pytest.mark.parametrize("config,expected", [
    (("brave", "", KEY), True), (("tavily", "", KEY), True),
    (("brave", "", ""), False), (("tavily", "", ""), False),
    (("searxng", "https://s.example", ""), True), (("searxng", "", KEY), False),
    (("none", "https://s.example", KEY), False)])
def test_search_configured(config, expected):
    assert web_tools.search_configured(config) is expected


@pytest.fixture
def settings(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    monkeypatch.setenv("NETLOOM_SETTINGS_PATH", str(path))
    monkeypatch.delenv("NETLOOM_SEARCH_API_KEY", raising=False)

    def write(web):
        path.write_text(json.dumps({"agent": {"web": web}}))
    return write


def test_configuration_comes_from_settings_and_environment(settings, monkeypatch):
    settings({"search_provider": "brave"})
    assert not web_tools.search_configured()
    monkeypatch.setenv("NETLOOM_SEARCH_API_KEY", KEY)
    assert web_tools.search_configured()
    settings({"search_provider": "tavily", "search_key": KEY})
    monkeypatch.delenv("NETLOOM_SEARCH_API_KEY")
    assert web_tools.search_configured()
    settings({"search_provider": "searxng", "searxng_url": "https://s.example"})
    assert web_tools.search_configured()
    settings({"search_provider": "none", "search_key": KEY})
    assert not web_tools.search_configured()


def test_settings_drive_the_request(settings):
    settings({"search_provider": "brave", "search_key": KEY})
    op = Opener(Resp(BRAVE))
    res = web_tools.search("x", opener=op)
    assert "error" not in res
    assert op.requests[0].get_header("X-subscription-token") == KEY


def test_provider_none_returns_an_error_result(settings):
    settings({"search_provider": "none", "search_key": KEY})
    op = Opener(Resp(BRAVE))
    res = web_tools.search("x", opener=op)
    assert "not configured" in res["error"] and not op.requests


def test_missing_key_returns_an_error_result():
    op = Opener(Resp(BRAVE))
    res = web_tools.search("x", config=cfg("brave", "", ""), opener=op)
    assert "not configured" in res["error"] and not op.requests


# ---- the key stays secret ---------------------------------------------------- #

def test_key_never_appears_when_the_provider_fails():
    errors = [
        urllib.error.URLError("failed for Bearer %s" % KEY),
        OSError("token %s rejected" % KEY),
        RuntimeError("boom %s" % KEY),
        ValueError("bad %s" % KEY)]
    for err in errors:
        for provider in ("brave", "tavily", "searxng"):
            res = web_tools.search("x", config=cfg(provider, "https://s.example"),
                                   opener=Opener(err))
            assert res["error"]
            assert KEY not in json.dumps(res)


def test_key_is_removed_from_an_echoing_answer():
    echo = {"web": {"results": [{"title": "key " + KEY, "url": "https://e.com/?k=" + KEY,
                                 "description": "x"}]}}
    res, _ = run("brave", echo)
    assert KEY not in json.dumps(res)


def test_key_is_removed_from_an_http_error_text():
    op = Opener(Resp(b"", status=500))
    res = web_tools.search(KEY, config=cfg("brave"), opener=op)   # key typed as the query
    assert KEY not in json.dumps(res)

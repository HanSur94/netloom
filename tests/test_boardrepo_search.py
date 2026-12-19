import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))
import boardrepo  # noqa: E402
import boardrepo_mcp  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "boardrepo", "search_boards.json")
ALL_TOOLS = ("get_board", "list_board_files", "read_file", "search_boards")


class Resp:
    def __init__(self, body, status=200, headers=None):
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.status = status
        self.headers = headers or {"Content-Type": "application/json"}
        self.pos = 0

    def read(self, n=-1):
        end = len(self.body) if n < 0 else self.pos + n
        out, self.pos = self.body[self.pos:end], end
        return out

    def close(self):
        pass


def PUBLIC(host):
    return ["93.184.216.34"]


class Server:
    def __init__(self, hits=None, tools=ALL_TOOLS, status=None, wrap=True):
        if hits is None:
            with open(FIXTURE) as f:
                hits = json.load(f)["hits"]
        self.hits, self.tools, self.status, self.wrap = hits, tools, status, wrap
        self.requests = []          # (method, params, headers)

    def __call__(self, url, body=None, headers=None, timeout=None):
        msg = json.loads(body)
        method, params = msg.get("method"), msg.get("params")
        self.requests.append((method, params, dict(headers or {})))
        if self.status:
            return Resp(b"", status=self.status)
        if method == "initialize":
            return Resp({"jsonrpc": "2.0", "id": msg["id"], "result": {}},
                        headers={"Content-Type": "application/json", "Mcp-Session-Id": "s"})
        if method == "notifications/initialized":
            return Resp(b"", status=202)
        if method == "tools/list":
            return Resp({"jsonrpc": "2.0", "id": msg["id"],
                         "result": {"tools": [{"name": t} for t in self.tools]}})
        name = params["name"]
        if name == "search_boards":
            obj = {"hits": self.hits} if self.wrap else self.hits
        elif name == "get_board":
            obj = {"version": "3", "license": "MIT", "author": "a", "upstream": ""}
        elif name == "list_board_files":
            obj = {"files": ["b.kicad_pro"]}
        else:
            obj = {"content": "{}"}
        return Resp({"jsonrpc": "2.0", "id": msg["id"],
                     "result": {"content": [{"type": "text", "text": json.dumps(obj)}]}})

    def calls(self):
        return [r for r in self.requests if r[0] == "tools/call"]


def search(q, server=None, **kw):
    server = server or Server()
    kw.setdefault("web_enabled", True)
    return boardrepo.search(q, opener=server, resolver=PUBLIC, **kw), server


def test_client_search_sends_tool_call_and_returns_hits():
    s = Server()
    hits = boardrepo_mcp.Client(opener=s, resolver=PUBLIC).search("knob")
    assert [h["board"] for h in hits] == ["smartknob", "blinky"]
    assert s.calls()[0][1] == {"name": "search_boards", "arguments": {"query": "knob"}}


def test_client_search_accepts_bare_list():
    hits = boardrepo_mcp.Client(opener=Server(wrap=False), resolver=PUBLIC).search("knob")
    assert len(hits) == 2


def test_fixture_contains_smartknob():
    r, _ = search("knob")
    assert "boardrepo.com/scottbez1/smartknob@3" in [h["link"] for h in r["hits"]]


def test_server_without_search_still_initialises_and_opens_links(tmp_path):
    s = Server(tools=ALL_TOOLS[:3])
    c = boardrepo_mcp.Client(opener=s, resolver=PUBLIC)
    with pytest.raises(boardrepo_mcp.McpError) as e:
        c.search("knob")
    assert e.value.code == "unsupported" and e.value.message
    res = boardrepo.open_link("boardrepo.com/a/b", cache_root=str(tmp_path), opener=s,
                              resolver=PUBLIC, web_enabled=True)
    assert res["ok"], res
    r, _ = search("knob", s)
    assert r["code"] == "unsupported" and not r["ok"] and r["hits"] == []


def test_result_shape_marking_and_link():
    r, _ = search("  knob  ")
    assert set(r) == {"ok", "code", "message", "hits"} and r["ok"]
    h = r["hits"][0]
    assert h["owner"] == "[UNTRUSTED BOARDREPO DATA: scottbez1]"
    assert h["title"].startswith("[UNTRUSTED BOARDREPO DATA: ")
    assert h["link"] == "boardrepo.com/scottbez1/smartknob@3"
    p = boardrepo.parse_link(h["link"])
    assert (p["ok"], p["owner"], p["board"], p["version"]) == (True, "scottbez1", "smartknob", "3")


def test_query_is_trimmed_before_sending():
    _, s = search("  knob \n")
    assert s.calls()[0][1]["arguments"] == {"query": "knob"}


@pytest.mark.parametrize("q", ["", "a", "  a  ", " " * 10, "x" * 101, None, 5, ["knob"]])
def test_bad_query_never_calls_opener(q):
    r, s = search(q)
    assert r["code"] == "bad_query" and not r["ok"] and r["hits"] == []
    assert s.requests == []


def test_query_length_bounds_are_ok():
    assert search("ab")[0]["ok"] and search(" " + "x" * 100 + " ")[0]["ok"]


def test_web_disabled_never_calls_opener():
    r, s = search("knob", web_enabled=False)
    assert r["code"] == "web_disabled" and s.requests == []


def test_web_setting_is_used_by_default(monkeypatch):
    import settings_store
    monkeypatch.setattr(settings_store, "web", lambda: {"enabled": False})
    s = Server()
    r = boardrepo.search("knob", opener=s, resolver=PUBLIC)
    assert r["code"] == "web_disabled" and s.requests == []


@pytest.mark.parametrize("status", [401, 403])
def test_unauthorized(status):
    r, _ = search("knob", Server(status=status))
    assert r["code"] == "unauthorized" and not r["ok"]


def test_token_header_from_env_and_without(monkeypatch):
    monkeypatch.setenv("NETLOOM_BOARDREPO_TOKEN", "tok")
    _, s = search("knob")
    assert all(r[2].get("Authorization") == "Bearer tok" for r in s.requests)
    monkeypatch.delenv("NETLOOM_BOARDREPO_TOKEN")
    r, s = search("knob")
    assert r["ok"] and s.calls() and all("Authorization" not in x[2] for x in s.requests)


def test_hits_capped_at_25_in_server_order():
    hits = [{"owner": "o", "board": "b%d" % i, "version": "1"} for i in range(40)]
    r, _ = search("knob", Server(hits=hits))
    assert [h["link"] for h in r["hits"]] == ["boardrepo.com/o/b%d@1" % i for i in range(25)]


def test_missing_optional_fields_kept_and_fields_capped():
    hits = [{"owner": "o", "board": "b"},
            {"owner": "o", "board": "c", "title": "t" * 500, "description": "d" * 500, "version": "2"}]
    r, _ = search("knob", Server(hits=hits))
    assert len(r["hits"]) == 2
    assert r["hits"][0]["link"] == "boardrepo.com/o/b"
    assert len(r["hits"][1]["title"]) < 300 and len(r["hits"][1]["description"]) < 300


@pytest.mark.parametrize("bad", [
    {"board": "b"}, {"owner": "o"}, {"owner": "a/b", "board": "b"}, {"owner": "o", "board": "a/b"},
    {"owner": "o", "board": "b", "version": "1 2"}, {"owner": "o", "board": "b", "version": "../x"},
    {"owner": 5, "board": "b"}, "junk",
])
def test_bad_hits_dropped(bad):
    good = {"owner": "o", "board": "ok", "version": "1"}
    r, _ = search("knob", Server(hits=[bad, good]))
    assert [h["link"] for h in r["hits"]] == ["boardrepo.com/o/ok@1"]

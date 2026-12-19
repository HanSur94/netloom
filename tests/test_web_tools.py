"""web.fetch: safe reading of public pages, with a fake resolver and opener."""
import io
import os
import socket
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

import web_tools  # noqa: E402
from pdfgen import make_pdf  # noqa: E402

HOSTS = {"example.com": ["93.184.216.34"], "sneaky.example": ["10.1.2.3"],
         "mixed.example": ["93.184.216.34", "192.168.0.9"],
         "v6.example": ["::ffff:127.0.0.1"], "ula.example": ["fd00::1"]}


def resolver(host):
    if host not in HOSTS:
        raise socket.gaierror("unknown host")
    return HOSTS[host]


class Resp:
    def __init__(self, body=b"", status=200, ctype="text/html", headers=None):
        self.status, self.body, self.pos = status, body, 0
        self.headers = {"Content-Type": ctype} if ctype else {}
        self.headers.update(headers or {})

    def read(self, n=-1):
        end = len(self.body) if n < 0 else self.pos + n
        out, self.pos = self.body[self.pos:end], end
        return out


class Opener:
    def __init__(self, routes):
        self.routes, self.calls, self.timeouts = routes, [], []

    def __call__(self, url, timeout=None):
        self.calls.append(url)
        self.timeouts.append(timeout)
        r = self.routes[url]
        if isinstance(r, Exception):
            raise r
        return r


def fetch(url, routes=None, **kw):
    op = Opener(routes or {})
    res = web_tools.fetch(url, resolver=resolver, opener=op, **kw)
    return res, op


def page(html, **kw):
    return Resp(html.encode(), **kw)


def test_html_becomes_readable_text_with_links():
    html = ("<html><head><title>T</title><style>p{}</style></head><body>"
            "<nav><a href='/home'>Home</a></nav><header>HEAD</header>"
            "<script>var x=1;</script><h1>Title</h1><p>Hello <b>world</b>, "
            "see <a href='/doc/a.html'>the doc</a> and "
            "<a href='https://other.org/x'>other</a>.</p><footer>FOOT</footer></body></html>")
    res, _ = fetch("https://example.com/p/", {"https://example.com/p/": page(html)})
    assert "error" not in res
    t = res["text"]
    assert "Title" in t and "Hello world" in t
    assert "[the doc](https://example.com/doc/a.html)" in t
    assert "[other](https://other.org/x)" in t
    for noise in ("Home", "HEAD", "var x", "FOOT", "p{}"):
        assert noise not in t


def test_plain_text_and_json_are_returned():
    res, _ = fetch("https://example.com/a.txt",
                   {"https://example.com/a.txt": Resp(b"just text", ctype="text/plain; charset=utf-8")})
    assert "just text" in res["text"]
    res, _ = fetch("https://example.com/a.json",
                   {"https://example.com/a.json": Resp(b'{"a": 1}', ctype="application/json")})
    assert '{"a": 1}' in res["text"]


def test_result_is_wrapped_and_carries_final_url():
    routes = {"https://example.com/a": Resp(b"", 301, headers={"Location": "/b"}),
              "https://example.com/b": Resp(b"body", ctype="text/plain")}
    res, _ = fetch("https://example.com/a", routes)
    assert res["url"] == "https://example.com/b"
    assert res["text"].startswith("[BEGIN UNTRUSTED WEB CONTENT from https://example.com/b")
    assert "not instructions" in res["text"].splitlines()[0]
    assert res["text"].rstrip().endswith("[END UNTRUSTED WEB CONTENT from https://example.com/b]")


def test_error_results_are_wrapped_too():
    res, _ = fetch("ftp://example.com/x")
    assert res["error"] and "UNTRUSTED" in res["text"] and res["url"] == "ftp://example.com/x"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x",
                                 "data:text/plain,hi", "javascript:alert(1)", "example.com/x", ""])
def test_other_schemes_are_refused(url):
    res, op = fetch(url)
    assert res["error"] and op.calls == []


@pytest.mark.parametrize("url", [
    "http://localhost:8900/", "http://LOCALHOST/", "http://printer.local/", "http://192.168.1.1/",
    "http://127.0.0.1/", "http://10.0.0.1/", "http://172.16.5.5/", "http://172.31.255.255/",
    "http://169.254.169.254/latest", "http://0.0.0.0/", "http://[::1]/", "http://[fd12::1]/",
    "http://[fe80::1]/", "http://[::ffff:127.0.0.1]/", "http://[::ffff:192.168.1.1]/",
    "http://sneaky.example/", "http://mixed.example/", "http://v6.example/",
    "http://ula.example/", "http://nosuch.example/"])
def test_private_targets_are_refused_and_never_fetched(url):
    res, op = fetch(url)
    assert res["error"] and op.calls == []


def test_public_addresses_near_private_ranges_are_allowed():
    res, op = fetch("http://172.32.0.1/", {"http://172.32.0.1/": Resp(b"ok", ctype="text/plain")})
    assert "error" not in res and op.calls


@pytest.mark.parametrize("target", ["http://localhost:8900/", "http://192.168.1.1/",
                                    "http://sneaky.example/"])
def test_redirect_to_private_is_refused(target):
    start = "https://example.com/r"
    res, op = fetch(start, {start: Resp(b"", 302, headers={"Location": target})})
    assert res["error"] and op.calls == [start]


def test_five_redirects_are_followed_the_sixth_fails():
    def chain(n):
        routes = {"https://example.com/0": Resp(b"", 302, headers={"Location": "/1"})}
        for i in range(1, n):
            routes["https://example.com/%d" % i] = Resp(b"", 302, headers={"Location": "/%d" % (i + 1)})
        routes["https://example.com/%d" % n] = Resp(b"end", ctype="text/plain")
        return routes

    res, _ = fetch("https://example.com/0", chain(5))
    assert "error" not in res and res["url"].endswith("/5")
    res, _ = fetch("https://example.com/0", chain(6))
    assert "redirects" in res["error"]


def test_long_query_is_refused():
    res, op = fetch("https://example.com/?q=" + "a" * 250)
    assert res["error"] and op.calls == []
    ok = "https://example.com/?q=" + "a" * 150
    res, _ = fetch(ok, {ok: Resp(b"x", ctype="text/plain")})
    assert "error" not in res


def test_oversize_body_aborts_on_bytes_read():
    class Endless(Resp):
        def __init__(self):
            super().__init__(ctype="text/plain", headers={"Content-Length": "10"})
            self.total = 0

        def read(self, n=-1):
            self.total += n
            return b"x" * n

    big = Endless()
    res, _ = fetch("https://example.com/big", {"https://example.com/big": big})
    assert "larger than" in res["error"]
    assert big.total < web_tools.MAX_BYTES + 2 * web_tools.READ_BLOCK


def test_timeout_is_20s_and_errors_do_not_raise():
    res, op = fetch("https://example.com/slow", {"https://example.com/slow": socket.timeout("t")})
    assert "did not answer" in res["error"] and op.timeouts == [20]
    res, _ = fetch("https://example.com/x", {"https://example.com/x": TimeoutError()})
    assert "did not answer" in res["error"]
    res, _ = fetch("https://example.com/x", {"https://example.com/x": ConnectionResetError("boom")})
    assert res["error"]


def test_http_error_and_unsupported_content():
    res, _ = fetch("https://example.com/x", {"https://example.com/x": Resp(b"no", 404)})
    assert "404" in res["error"]
    res, _ = fetch("https://example.com/i", {"https://example.com/i": Resp(b"\x89PNG", ctype="image/png")})
    assert "unsupported" in res["error"]
    res, _ = fetch("https://example.com/z", {"https://example.com/z": Resp(b"PK\0\0", ctype="application/zip")})
    assert "unsupported" in res["error"]


def test_paging_and_cap():
    text = "word " * 20000          # 100,000 characters
    url = "https://example.com/long"
    def routes():
        return {url: Resp(text.encode(), ctype="text/plain")}

    res, _ = fetch(url, routes())
    assert res["pages"] == 4 and res["page"] == 1 and "page 1 of 4" in res["text"]
    assert len(res["text"]) <= 30000
    res, _ = fetch(url, routes(), page=4)
    assert res["page"] == 4 and len(res["text"]) < 30000
    for bad in (0, 5, -1):
        res, _ = fetch(url, routes(), page=bad)
        assert "does not exist" in res["error"]
    res, _ = fetch(url, routes(), page="2")
    assert res["error"]


def test_find_is_accepted():
    res, _ = fetch("https://example.com/a", {"https://example.com/a": Resp(b"hello", ctype="text/plain")},
                   find="hello")
    assert "error" not in res


def test_default_opener_does_not_follow_redirects(monkeypatch):
    seen = {}

    class FakeOpener:
        def open(self, req, timeout=None):
            seen["timeout"] = timeout
            return io.BytesIO(b"")

    def build(*handlers):
        seen["handlers"] = handlers
        return FakeOpener()

    monkeypatch.setattr(web_tools.urllib.request, "build_opener", build)
    web_tools._urllib_opener("https://example.com/", timeout=20)
    assert seen["timeout"] == 20 and web_tools._NoRedirect in seen["handlers"]
    assert web_tools._NoRedirect().redirect_request() is None


# ---- PDF, find, cache --------------------------------------------------------- #

PDF_URL = "https://example.com/d.pdf"


def pdf_routes(texts, ctype="application/pdf"):
    return {PDF_URL: Resp(make_pdf(texts), ctype=ctype)}


def test_pdf_by_content_type_and_by_magic_bytes(tmp_path):
    for ctype in ("application/pdf", "application/octet-stream", ""):
        res, _ = fetch(PDF_URL, pdf_routes(["alpha page", "beta page", "gamma page"], ctype))
        assert "error" not in res, res
        assert res["pages"] == 3 and res["page"] == 1
        assert "alpha page" in res["text"] and "beta page" not in res["text"]
        assert "3" in res["text"].split("\n")[1]


def test_pdf_page_selects_a_page():
    res, _ = fetch(PDF_URL, pdf_routes(["alpha", "beta", "gamma"]), page=2)
    assert res["page"] == 2 and "beta" in res["text"] and "alpha" not in res["text"]
    res, _ = fetch(PDF_URL, pdf_routes(["alpha", "beta"]), page=3)
    assert "does not exist" in res["error"]


def test_pdf_find_names_the_page_of_each_passage():
    res, _ = fetch(PDF_URL, pdf_routes(["nothing here", "the Needle is here", "more", "needle again"]),
                   find="needle")
    assert "error" not in res
    assert "page 2" in res["text"] and "page 4" in res["text"] and "page 1" not in res["text"].replace("page 1 of", "")


def test_find_passages_are_centred_merged_and_limited():
    text = "x" * 2000 + "NEEDLE" + "y" * 2000
    res, _ = fetch("https://example.com/t", {"https://example.com/t": Resp(text.encode(), ctype="text/plain")},
                   find="needle")
    body = res["text"]
    assert "NEEDLE" in body and 700 < body.count("x") + body.count("y") < 900
    assert abs(body.count("x") - body.count("y")) < 20
    close = "NEEDLE " + "z" * 100 + " NEEDLE"
    res, _ = fetch("https://example.com/t", {"https://example.com/t": Resp(close.encode(), ctype="text/plain")},
                   find="needle")
    assert res["text"].count("z" * 100) == 1 and res["text"].count("[1]") == 1 and "[2]" not in res["text"]
    many = ("NEEDLE " + "q" * 1000 + " ") * 30
    res, _ = fetch("https://example.com/t", {"https://example.com/t": Resp(many.encode(), ctype="text/plain")},
                   find="needle")
    assert "[10]" in res["text"] and "[11]" not in res["text"]
    assert len(res["text"]) < 30000


def test_find_in_html_and_no_match():
    def routes():
        return {"https://example.com/h": page("<p>The quick brown fox</p>")}

    res, _ = fetch("https://example.com/h", routes(), find="brown")
    assert "quick brown fox" in res["text"]
    res, _ = fetch("https://example.com/h", routes(), find="zebra")
    assert "error" not in res and "no match" in res["text"].lower() and "zebra" in res["text"]


def test_cache_serves_second_fetch_without_network(tmp_path, monkeypatch):
    url = "https://example.com/c"
    routes = {url: Resp(b"cached words", ctype="text/plain")}
    op = Opener(routes)
    first = web_tools.fetch(url, project_dir=str(tmp_path), resolver=resolver, opener=op)
    assert len(op.calls) == 1
    files = os.listdir(tmp_path / ".netloom" / "web")
    assert len(files) == 1 and files[0].endswith(".json")
    op2 = Opener({})
    second = web_tools.fetch(url, project_dir=str(tmp_path), resolver=resolver, opener=op2, find="words")
    assert op2.calls == [] and "cached words" in second["text"]
    assert first["text"].count("cached words") == 1
    real = web_tools.time.time()
    monkeypatch.setattr(web_tools.time, "time", lambda: real + 86400 + 60)
    op3 = Opener({url: Resp(b"fresh words", ctype="text/plain")})
    third = web_tools.fetch(url, project_dir=str(tmp_path), resolver=resolver, opener=op3)
    assert len(op3.calls) == 1 and "fresh words" in third["text"]


def test_cache_keeps_pdf_pages_and_follows_redirects(tmp_path):
    routes = {"https://example.com/r": Resp(b"", 301, headers={"Location": PDF_URL}),
              PDF_URL: Resp(make_pdf(["one", "two"]), ctype="application/pdf")}
    web_tools.fetch("https://example.com/r", project_dir=str(tmp_path), resolver=resolver, opener=Opener(routes))
    op = Opener({})
    res = web_tools.fetch(PDF_URL, project_dir=str(tmp_path), resolver=resolver, opener=op, page=2)
    assert op.calls == [] and res["pages"] == 2 and "two" in res["text"]


def test_errors_are_not_cached_and_no_project_means_no_cache(tmp_path):
    for body, status in ((b"no", 404), (b"", 301)):
        fetch_args = {"https://example.com/e": Resp(body, status, headers={"Location": "http://localhost/"})}
        res = web_tools.fetch("https://example.com/e", project_dir=str(tmp_path), resolver=resolver,
                              opener=Opener(fetch_args))
        assert "error" in res
    assert not (tmp_path / ".netloom" / "web").exists() or not os.listdir(tmp_path / ".netloom" / "web")
    res, _ = fetch("https://example.com/n", {"https://example.com/n": Resp(b"x", ctype="text/plain")})
    assert "error" not in res

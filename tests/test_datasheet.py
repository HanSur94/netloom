"""Datasheet cache: safe download once, page text once, agent tools and routes."""
import http.client
import io
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_core  # noqa: E402
import datasheet  # noqa: E402
import doc_tools  # noqa: E402
from pdfgen import make_pdf  # noqa: E402
from test_view_api_v1 import server  # noqa: E402,F401  (fixture)

PDF = make_pdf(["NE555 timer", "pin functions"] + ["page %d" % n for n in range(3, 7)]
               + ["Table 3 timing resistor 1 k minimum"])
DETAIL = {"ok": True, "lcsc": "C7593", "mpn": "NE555DR", "manufacturer": "TI",
          "package": "SOIC-8", "desc": "timer", "attributes": [{"name": "Vcc", "value": "16V"}],
          "datasheet": "https://example.com/ne555.pdf"}


class Resp(io.BytesIO):
    headers = {}


@pytest.fixture
def net(monkeypatch):
    """mocked part lookup and network; counts every call."""
    calls = {"detail": 0, "find": 0, "open": [], "extract": 0}
    state = {"detail": dict(DETAIL), "body": PDF, "headers": {}}

    def detail(code):
        calls["detail"] += 1
        if code != "C7593":
            raise type("E", (ValueError,), {"status": 404})("LCSC has no part %s" % code)
        return dict(state["detail"])

    def find(mpn, project_dir):
        calls["find"] += 1
        return "C7593" if mpn.lower() == "ne555dr" else None

    def open_url(url):
        calls["open"].append(url)
        if isinstance(state["body"], Exception):
            raise state["body"]
        resp = Resp(state["body"])
        resp.headers = state["headers"]
        return resp
    real = doc_tools.extract

    def extract(path):
        calls["extract"] += 1
        return real(path)
    monkeypatch.setattr(datasheet, "part_detail", detail)
    monkeypatch.setattr(datasheet, "find_part", find)
    monkeypatch.setattr(datasheet, "open_url", open_url)
    monkeypatch.setattr(doc_tools, "extract", extract)
    return type("Net", (), {"calls": calls, "state": state})


def sheets(proj):
    folder = os.path.join(proj, ".netloom", "datasheets")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def test_fetch_by_lcsc_and_mpn_downloads_and_extracts_once(tmp_path, net):
    proj = str(tmp_path)
    got = datasheet.fetch(proj, lcsc="C7593")
    assert got["file"] == ".netloom/datasheets/NE555DR.pdf" and got["pages"] == 7
    assert got["outline"] == [] and got["facts"]["manufacturer"] == "TI"
    again = datasheet.fetch(proj, mpn="ne555dr")
    assert (again["file"], again["pages"]) == (got["file"], 7)
    datasheet.fetch(proj, lcsc="C7593")
    assert len(net.calls["open"]) == 1 and net.calls["extract"] == 1
    with open(os.path.join(proj, got["file"]), "rb") as fh:
        assert fh.read() == PDF


def test_fetch_by_mpn_first_gives_the_same_file(tmp_path, net):
    got = datasheet.fetch(str(tmp_path), mpn="NE555DR")
    assert got["file"] == ".netloom/datasheets/NE555DR.pdf" and net.calls["find"] == 1


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/a.pdf",
                                 "data:application/pdf;base64,AAAA", "http:///a.pdf",
                                 "http://127.0.0.1/a.pdf", "http://localhost/a.pdf"])
def test_only_public_http_links_are_fetched(tmp_path, net, url):
    net.state["detail"]["datasheet"] = url
    with pytest.raises(datasheet.DatasheetError, match="refused"):
        datasheet.fetch(str(tmp_path), lcsc="C7593")
    assert net.calls["open"] == [] and sheets(str(tmp_path)) == []


def test_a_redirect_to_another_scheme_is_refused():
    handler = datasheet._Redirects()
    with pytest.raises(datasheet.DatasheetError, match="refused"):
        handler.redirect_request(None, None, 302, "Found", {}, "file:///etc/passwd")


def test_too_large_not_a_pdf_and_network_failures_leave_nothing(tmp_path, net, monkeypatch):
    proj = str(tmp_path)
    monkeypatch.setattr(datasheet, "MAX_BYTES", 100)
    with pytest.raises(datasheet.DatasheetError, match="larger than"):
        datasheet.fetch(proj, lcsc="C7593")                 # no Content-Length sent
    net.state["headers"] = {"Content-Length": "999999"}
    with pytest.raises(datasheet.DatasheetError, match="larger than"):
        datasheet.fetch(proj, lcsc="C7593")
    monkeypatch.setattr(datasheet, "MAX_BYTES", 50 << 20)
    net.state.update(headers={}, body=b"<html>viewer</html>")
    with pytest.raises(datasheet.DatasheetError, match="not return a PDF"):
        datasheet.fetch(proj, lcsc="C7593")
    net.state["body"] = TimeoutError("timed out")
    with pytest.raises(datasheet.DatasheetError, match="download failed"):
        datasheet.fetch(proj, lcsc="C7593")
    assert sheets(proj) == [] and datasheet.TIMEOUT == 30


def test_distinct_errors_for_no_link_unknown_part_and_failed_lookup(tmp_path, net, monkeypatch):
    proj = str(tmp_path)
    net.state["detail"]["datasheet"] = ""
    with pytest.raises(datasheet.DatasheetError, match="no datasheet link"):
        datasheet.fetch(proj, lcsc="C7593")
    with pytest.raises(datasheet.DatasheetError, match="unknown part"):
        datasheet.fetch(proj, lcsc="C1")
    with pytest.raises(datasheet.DatasheetError, match="no catalogue part"):
        datasheet.fetch(proj, mpn="NOPE")

    def down(code):
        raise OSError("lcsc unreachable")
    monkeypatch.setattr(datasheet, "part_detail", down)
    with pytest.raises(datasheet.DatasheetError, match="lookup failed"):
        datasheet.fetch(proj, lcsc="C7593")


def test_an_unsafe_mpn_cannot_leave_the_folder(tmp_path, net):
    proj = str(tmp_path)
    net.state["detail"]["mpn"] = "../../evil/NE555"
    got = datasheet.fetch(proj, lcsc="C7593")
    assert os.path.dirname(got["file"]) == ".netloom/datasheets"
    assert sheets(proj) == sorted(["index.json", os.path.basename(got["file"]),
                                   os.path.basename(got["file"]) + ".pages.json"])
    assert not os.path.exists(os.path.join(os.path.dirname(proj), "evil"))
    for bad in ("../x", "/etc/passwd", "a/b"):
        with pytest.raises(datasheet.DatasheetError):
            datasheet.pdf_path(proj, bad)


def test_search_and_read_use_the_stored_text(tmp_path, net):
    proj = str(tmp_path)
    datasheet.fetch(proj, lcsc="C7593")
    hits = datasheet.search(proj, "NE555DR", "timing RESISTOR")
    assert [h["page"] for h in hits["hits"]] == [7] and hits["pages"] == 7
    assert datasheet.search(proj, "C7593", "nothing here")["hits"] == []
    out = datasheet.read(proj, "NE555DR", "2-3")
    assert [t["page"] for t in out["text"]] == [2, 3] and "pin functions" in out["text"][0]["text"]
    with pytest.raises(ValueError, match="7 pages"):
        datasheet.read(proj, "NE555DR", [9])
    assert net.calls["extract"] == 1


def test_image_only_pdf_still_caches(tmp_path, net, monkeypatch):
    monkeypatch.setattr(doc_tools, "extract", lambda path: (["", ""], []))
    proj = str(tmp_path)
    assert datasheet.fetch(proj, lcsc="C7593")["pages"] == 2
    assert datasheet.search(proj, "NE555DR", "x")["hits"] == []
    assert datasheet.read(proj, "NE555DR", [1])["text"][0]["text"] == ""


# ---- agent tools ----------------------------------------------------------- #

def test_agent_fetches_searches_and_reads_a_datasheet(tmp_path, net):
    proj = str(tmp_path)
    got = agent_core.execute_tool(proj, "parts.datasheet", {"lcsc": "C7593"})
    assert got["ok"] and got["pages"] == 7 and got["cite"] == "datasheet:NE555DR#page=N"
    assert agent_core.execute_tool(proj, "parts.datasheet", {"mpn": "NE555DR"})["ok"]
    assert len(net.calls["open"]) == 1
    for ref in ("NE555DR", got["file"]):
        hits = agent_core.execute_tool(proj, "doc.search", {"file": ref, "query": "table 3"})
        assert hits["ok"] and [h["page"] for h in hits["hits"]] == [7]
    page = agent_core.execute_tool(proj, "doc.read", {"file": "NE555DR", "pages": [7]})
    assert page["returned"] == [7] and "1 k minimum" in page["text"][0]["text"]


def test_agent_tool_errors_say_what_happened(tmp_path, net):
    proj = str(tmp_path)
    for args, word in (({}, "mpn or an lcsc"), ({"lcsc": "7593"}, "look like"),
                       ({"lcsc": "C1"}, "unknown part"), ({"mpn": 5}, "strings")):
        out = agent_core.execute_tool(proj, "parts.datasheet", args)
        assert not out["ok"] and word in out["error"], out
    out = agent_core.execute_tool(proj, "doc.read", {"file": "NE555DR", "pages": [1]})
    assert not out["ok"] and "parts.datasheet first" in out["error"]
    out = agent_core.execute_tool(proj, "doc.search", {"file": ".netloom/datasheets/../../x.pdf",
                                                       "query": "a"})
    assert not out["ok"]


def test_tools_are_listed_unlocked_labelled_and_in_the_prompt(tmp_path, net):
    names = {t["function"]["name"] for t in agent_core.tool_schemas()}
    for tool in ("parts.datasheet", "parts.show-datasheet", "doc.search", "doc.read"):
        assert tool in names and tool in agent_core.UNLOCKED_TOOLS
        assert agent_core.activity_of(tool, {})["label"] != "working"
    prompt = agent_core.system_prompt(str(tmp_path))
    for text in ("parts.datasheet", "doc.search", "doc.read", "datasheet:NE555DR#page=7",
                 "parts.show-datasheet"):
        assert text in prompt


def test_show_datasheet_tells_the_browser_and_reading_does_not(tmp_path, net):
    row = agent_core.activity_of("parts.show-datasheet", {"mpn": "NE555DR", "page": 7})
    assert row["datasheet"] == {"part": "NE555DR", "page": 7}
    for tool in ("parts.datasheet", "doc.search", "doc.read"):
        assert "datasheet" not in agent_core.activity_of(tool, {"mpn": "NE555DR", "file": "x"})
    out = agent_core.execute_tool(str(tmp_path), "parts.show-datasheet",
                                  {"lcsc": "C7593", "page": 99})
    assert out["ok"] and out["shown"] and out["page"] == 7


# ---- routes ---------------------------------------------------------------- #

def call(srv, path):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    conn.request("GET", path)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp, data


def test_routes_give_metadata_facts_file_and_search(server, net):  # noqa: F811
    resp, data = call(server, "/api/v1/parts/datasheet?lcsc=C7593")
    out = json.loads(data)
    assert resp.status == 200 and out["pages"] == 7 and out["mpn"] == "NE555DR"
    assert out["facts"] == {"mpn": "NE555DR", "manufacturer": "TI", "lcsc": "C7593",
                            "package": "SOIC-8", "description": "timer",
                            "attributes": [{"name": "Vcc", "value": "16V"}],
                            "source": "https://example.com/ne555.pdf"}
    call(server, "/api/v1/parts/datasheet?mpn=NE555DR")
    assert len(net.calls["open"]) == 1
    resp, data = call(server, "/api/v1/parts/datasheet/file?part=NE555DR")
    assert resp.status == 200 and data == PDF
    assert resp.getheader("Content-Type") == "application/pdf"
    assert resp.getheader("X-Content-Type-Options") == "nosniff"
    resp, data = call(server, "/api/v1/parts/datasheet/search?part=NE555DR&q=resistor")
    assert [h["page"] for h in json.loads(data)["hits"]] == [7]


def test_route_errors_carry_the_reason(server, net):  # noqa: F811
    for path, status in (("/api/v1/parts/datasheet/file?part=LM317", 404),
                         ("/api/v1/parts/datasheet/file?part=..%2F..%2Fnetloom.py", 400),
                         ("/api/v1/parts/datasheet/file?part=%2Fetc%2Fpasswd", 400),
                         ("/api/v1/parts/datasheet?lcsc=C1", 404),
                         ("/api/v1/parts/datasheet", 400)):
        resp, data = call(server, path)
        assert resp.status == status, (path, resp.status, data)
        assert json.loads(data).get("reason") or json.loads(data).get("error"), data
    net.state["detail"]["datasheet"] = "ftp://example.com/x.pdf"
    resp, data = call(server, "/api/v1/parts/datasheet?lcsc=C7593")
    assert resp.status == 400 and "refused" in data.decode()


def test_store_copies_a_local_pdf_into_the_cache_and_indexes_it(tmp_path):
    src = tmp_path / "in.pdf"
    src.write_bytes(PDF)
    proj = tmp_path / "proj"
    proj.mkdir()
    entry = datasheet.store(str(proj), "MyPart 1", str(src))
    assert entry["name"] == doc_tools.safe_name("MyPart 1") + ".pdf"
    found = datasheet.cached(str(proj), mpn="MyPart 1")
    assert found and found["name"] == entry["name"]
    assert (proj / ".netloom" / "datasheets" / entry["name"]).read_bytes() == PDF
    assert datasheet.pdf_path(str(proj), "MyPart 1").endswith(entry["name"])


def test_store_refuses_a_non_pdf_and_leaves_nothing(tmp_path):
    src = tmp_path / "in.pdf"
    src.write_bytes(b"<html>nope</html>")
    proj = tmp_path / "proj"
    proj.mkdir()
    with pytest.raises(datasheet.DatasheetError):
        datasheet.store(str(proj), "P", str(src))
    assert sheets(str(proj)) == [] and datasheet.cached(str(proj), mpn="P") is None

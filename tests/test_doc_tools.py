"""doc.* tools: attachments of one thread and cached datasheets, page by page."""
import asyncio
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_core  # noqa: E402
import doc_tools  # noqa: E402
import edit_session  # noqa: E402
from pdfgen import make_pdf  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
TEXTS = ["page %d intro" % n + (" Table 3 quiescent current 2 mA" if n == 12 else "")
         for n in range(1, 61)]


@pytest.fixture
def proj(tmp_path):
    for thread, files in (("main", {"sheet.pdf": make_pdf(TEXTS), "sketch.png": PNG}),
                          ("0a1b2c3d", {"other.pdf": make_pdf(["secret"])})):
        folder = tmp_path / ".netloom" / "attachments" / thread
        folder.mkdir(parents=True)
        for name, data in files.items():
            (folder / name).write_bytes(data)
    return str(tmp_path)


def run(proj, name, args, thread="main"):
    with edit_session.turn_context(thread, None):
        return agent_core.execute_tool(proj, name, args)


def test_search_finds_exactly_the_page(proj):
    out = run(proj, "doc.search", {"file": "sheet.pdf", "query": "QUIESCENT current"})
    assert out["ok"] and out["pages"] == 60
    assert [h["page"] for h in out["hits"]] == [12] and "Table 3" in out["hits"][0]["snippet"]
    assert run(proj, "doc.search", {"file": "sheet.pdf", "query": "nowhere"})["hits"] == []


def test_read_returns_only_the_asked_pages(proj):
    out = run(proj, "doc.read", {"file": "sheet.pdf", "pages": [12]})
    assert out["ok"] and out["pages"] == 60 and out["returned"] == [12]
    assert [(t["page"], "Table 3" in t["text"]) for t in out["text"]] == [(12, True)]
    out = run(proj, "doc.read", {"file": "sheet.pdf", "pages": [3, 12]})
    assert [t["page"] for t in out["text"]] == [3, 12]
    bad = run(proj, "doc.read", {"file": "sheet.pdf", "pages": [61]})
    assert not bad["ok"] and "60 pages" in bad["error"]


def test_read_bounds_itself_and_survives_result_text(proj, monkeypatch):
    long = ["x" * 9000, "y" * 9000, "z" * 10]
    monkeypatch.setattr(doc_tools, "document", lambda path: {"pages": long, "outline": []})
    out = run(proj, "doc.read", {"file": "sheet.pdf", "pages": "1-3"})
    assert out["returned"] == [1] and out["remaining"] == [2, 3]
    back = json.loads(agent_core.result_text(out))
    assert back["text"][0]["text"] == "x" * 9000 and "truncated" not in back


def test_text_is_extracted_once_and_cache_follows_the_file(proj, monkeypatch):
    calls = []
    real = doc_tools.extract
    monkeypatch.setattr(doc_tools, "extract", lambda p: calls.append(p) or real(p))
    for _ in range(3):
        run(proj, "doc.search", {"file": "sheet.pdf", "query": "intro"})
    run(proj, "doc.read", {"file": "sheet.pdf", "pages": 2})
    assert len(calls) == 1
    path = os.path.join(proj, ".netloom", "attachments", "main", "sheet.pdf")
    assert os.path.isfile(path + doc_tools.CACHE_SUFFIX)
    with open(path, "wb") as fh:
        fh.write(make_pdf(["new content"]))
    out = run(proj, "doc.search", {"file": "sheet.pdf", "query": "new"})
    assert len(calls) == 2 and out["pages"] == 1 and out["hits"][0]["page"] == 1


def test_pdf_without_text_and_missing_extractor(proj, monkeypatch):
    monkeypatch.setattr(doc_tools, "extract", lambda p: (["", " "], []))
    out = run(proj, "doc.search", {"file": "sheet.pdf", "query": "a"})
    assert out["ok"] and out["hits"] == [] and "no extractable text" in out["note"]
    os.remove(os.path.join(proj, ".netloom", "attachments", "main", "sheet.pdf.pages.json"))

    def missing(path):
        raise doc_tools.DocError("reading PDF text needs pypdf (pip install pypdf) or pdftotext")
    monkeypatch.setattr(doc_tools, "extract", missing)
    out = run(proj, "doc.read", {"file": "sheet.pdf", "pages": [1]})
    assert not out["ok"] and "pypdf" in out["error"]


@pytest.mark.parametrize("tool,args", [
    ("doc.search", {"file": "other.pdf", "query": "secret"}),          # another thread
    ("doc.read", {"file": "../0a1b2c3d/other.pdf", "pages": [1]}),
    ("doc.read", {"file": "/etc/passwd", "pages": [1]}),
    ("doc.view-image", {"file": "sheet.pdf"}),
    ("doc.search", {"file": "sketch.png", "query": "x"}),
])
def test_only_this_threads_files_of_the_right_kind(proj, tool, args):
    out = run(proj, tool, args)
    assert not out["ok"] and out["error"]


def test_without_a_thread_there_are_no_attachments(proj):
    out = agent_core.execute_tool(proj, "doc.search", {"file": "sheet.pdf", "query": "x"})
    assert not out["ok"] and "no attachments" in out["error"]


def test_view_image_is_text_natively_and_tools_are_read_only(proj):
    out = run(proj, "doc.view-image", {"file": "sketch.png"})
    assert out["ok"] and out["type"] == "image/png" and out["size"] == len(PNG)
    assert "_path" not in json.loads(agent_core.result_text(out))
    names = {t["function"]["name"] for t in agent_core.tool_schemas(ask=True)}
    assert set(doc_tools.TOOLS) <= names
    for tool in doc_tools.TOOLS:
        assert tool in agent_core.UNLOCKED_TOOLS
    assert not os.path.exists(os.path.join(proj, ".netloom", "ghosts.json"))


def test_mcp_server_serves_images_and_binds_the_thread(proj, monkeypatch):
    pytest.importorskip("fastmcp")
    import mcp_server
    from fastmcp import Client

    async def call(srv, name, args):
        async with Client(srv) as client:
            names = [t.name for t in await client.list_tools()]
            return names, await client.call_tool(name, args)

    monkeypatch.delenv("NETLOOM_TURN", raising=False)
    names, out = asyncio.run(call(mcp_server.build(proj, no_apply=True, thread="main"),
                                  "doc.view-image", {"file": "sketch.png"}))
    assert set(doc_tools.TOOLS) <= set(names)
    assert out.content[0].type == "image" and out.content[0].mimeType == "image/png"
    _n, out = asyncio.run(call(mcp_server.build(proj, thread="main"),
                               "doc.read", {"file": "other.pdf", "pages": [1]}))
    assert json.loads(out.content[0].text)["ok"] is False
    _n, out = asyncio.run(call(mcp_server.build(proj), "doc.search",
                               {"file": "sheet.pdf", "query": "x"}))
    assert "no attachments" in json.loads(out.content[0].text)["error"]
    monkeypatch.setenv("NETLOOM_TURN", "0a1b2c3d:deadbeef")
    assert mcp_server.turn_of() == ("0a1b2c3d", "deadbeef")
    assert mcp_server.turn_of("main") == ("main", None)

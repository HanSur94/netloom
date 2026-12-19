"""Tool results that carry an image: native loop, history and MCP server."""
import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))

import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402
import netloom as ev  # noqa: E402
import view_common as vc  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\nfake-image-bytes"


def view_call(call_id):
    return {"id": call_id, "type": "function",
            "function": {"name": "view_stub", "arguments": "{}"}}


def stub_tool(monkeypatch, selections=None):
    calls = []

    def execute(project, name, arguments, **kw):
        calls.append(name)
        if selections is not None:
            selections.append(edit_session.current_selection())
        return vc.image_result(PNG + bytes([len(calls)]), "stub view %d" % len(calls),
                               markers=[1, 2])
    monkeypatch.setattr(ac, "execute_tool", execute)


def scripted(monkeypatch, replies):
    seen = []

    def complete(messages, tools):
        seen.append(json.loads(json.dumps(messages)))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(ac, "chat_complete", complete)
    return seen


def images_in(message):
    content = message.get("content")
    if not isinstance(content, list):
        return []
    return [p for p in content if p.get("type") == "image_url"]


def two_views():
    return [{"content": "", "tool_calls": [view_call("c1")]},
            {"content": "", "tool_calls": [view_call("c2")]},
            {"content": "looks fine"}]


def test_the_tool_message_is_text_and_the_image_follows_in_a_user_message(
        tmp_path, monkeypatch):
    stub_tool(monkeypatch)
    seen = scripted(monkeypatch, two_views()[:1] + [{"content": "done"}])
    out = ac.run_agent(str(tmp_path), "look", emit=lambda line: None)
    assert out["ok"]
    tool_msg, image_msg = seen[1][-2], seen[1][-1]
    assert tool_msg["role"] == "tool" and "stub view 1" in tool_msg["content"]
    assert "base64" not in tool_msg["content"] and "_image" not in tool_msg["content"]
    assert image_msg["role"] == "user"
    assert [p["type"] for p in image_msg["content"]] == ["text", "image_url"]
    assert image_msg["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "stub view 1" in image_msg["content"][0]["text"]


def test_only_the_newest_view_image_is_sent(tmp_path, monkeypatch):
    stub_tool(monkeypatch)
    seen = scripted(monkeypatch, two_views())
    ac.run_agent(str(tmp_path), "look", emit=lambda line: None)
    last = seen[2]
    assert sum(len(images_in(m)) for m in last) == 1
    assert len(images_in(last[-1])) == 1
    older = [m for m in last if m["role"] == "user" and "earlier step" in str(m["content"])]
    assert len(older) == 1 and isinstance(older[0]["content"], str)


def test_transcript_and_history_keep_no_image_data(tmp_path, monkeypatch):
    stub_tool(monkeypatch)
    scripted(monkeypatch, two_views()[:1] + [{"content": "done"}])
    lines = []
    ac.run_agent(str(tmp_path), "look", emit=lines.append)
    assert not any("base64" in line or "_image" in line or "PNG" in line for line in lines)
    assert any("looked at a view" in line and "stub view 1" in line for line in lines)
    ev.chat_append(str(tmp_path), "look", "aaaa1111", role="user")
    for line in lines:
        ev.chat_append(str(tmp_path), line, "aaaa1111", role="agent")
    history = json.dumps(ac.chat_history(str(tmp_path), ev.CHAT_MAIN, "next"))
    assert "base64" not in history and "PNG" not in history


def test_a_4xx_with_view_images_continues_text_only(tmp_path, monkeypatch):
    stub_tool(monkeypatch)
    refused = ac.AgentError("LLM call failed: HTTP Error 400")
    refused.status = 400
    seen = scripted(monkeypatch, [{"content": "", "tool_calls": [view_call("c1")]},
                                  refused, {"content": "text only"}])
    lines = []
    out = ac.run_agent(str(tmp_path), "look", emit=lines.append)
    assert out["ok"] and out["text"] == "text only"
    assert not any(images_in(m) for m in seen[2])
    assert "stub view 1" in json.dumps(seen[2])
    assert any("images were not sent" in line for line in lines)


def test_a_non_4xx_error_still_raises(tmp_path, monkeypatch):
    stub_tool(monkeypatch)
    boom = ac.AgentError("LLM call failed: HTTP Error 500")
    boom.status = 500
    scripted(monkeypatch, [{"content": "", "tool_calls": [view_call("c1")]}, boom])
    with pytest.raises(ac.AgentError):
        ac.run_agent(str(tmp_path), "look", emit=lambda line: None)


def test_tools_read_the_selection_of_the_turn(tmp_path, monkeypatch):
    chosen = []
    stub_tool(monkeypatch, chosen)
    scripted(monkeypatch, two_views()[:1] + [{"content": "done"}])
    ac.run_agent(str(tmp_path), "look", items=["U1", "R2"], emit=lambda line: None)
    assert chosen == [["U1", "R2"]]
    assert edit_session.current_selection() is None


def test_mcp_returns_image_content_plus_the_caption(tmp_path, monkeypatch):
    pytest.importorskip("fastmcp")
    import mcp_server
    from fastmcp import Client
    stub_tool(monkeypatch)
    server = mcp_server.build(str(tmp_path))

    async def run():
        async with Client(server) as client:
            return await client.call_tool("model.list-items", {})
    out = asyncio.run(run())
    kinds = [c.type for c in out.content]
    assert kinds == ["image", "text"]
    assert out.content[0].mimeType == "image/png"
    assert out.content[1].text == "stub view 1" or "stub view 1" in out.content[1].text

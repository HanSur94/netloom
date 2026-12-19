"""An agent turn sees the attachments of its thread (and only of its thread)."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent_claude  # noqa: E402
import agent_core as ac  # noqa: E402
import edit_session  # noqa: E402
import netloom as ev  # noqa: E402
from pdfgen import make_pdf  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


@pytest.fixture
def proj(tmp_path):
    folder = tmp_path / ".netloom" / "attachments" / "main"
    folder.mkdir(parents=True)
    (folder / "sheet.pdf").write_bytes(make_pdf(["p%d" % n for n in range(1, 61)]))
    (folder / "sketch.png").write_bytes(PNG)
    return str(tmp_path)


def test_the_prompt_lists_the_threads_files_and_says_how_to_read_them(proj):
    note = ac.attachment_note(proj, "main")
    assert "sheet.pdf (pdf, 60 pages)" in note and "sketch.png (image)" in note
    for tool in ("doc.search", "doc.read", "doc.view-image"):
        assert tool in note
    assert note in agent_claude.prompt_text(proj, "what is on page 12?", "main", None)
    assert ac.attachment_note(proj, "0a1b2c3d") == ""
    assert agent_claude.prompt_text(proj, "hi", "0a1b2c3d", None) == "hi"


def test_the_claude_server_is_bound_to_the_turns_thread(proj, monkeypatch):
    monkeypatch.delenv("NETLOOM_TURN", raising=False)
    plain = json.loads(agent_claude.mcp_config(proj))["mcpServers"][agent_claude.SERVER]
    assert "--thread" not in plain["args"] and "NETLOOM_TURN" not in plain["env"]
    with edit_session.turn_context("0a1b2c3d", "deadbeef"):
        bound = json.loads(agent_claude.mcp_config(proj))["mcpServers"][agent_claude.SERVER]
    assert bound["args"][-2:] == ["--thread", "0a1b2c3d"]
    assert bound["env"]["NETLOOM_TURN"] == "0a1b2c3d:deadbeef"
    assert bound["args"][:-2] == plain["args"]


def _turn(proj, monkeypatch, replies):
    seen = []

    def complete(messages, tools):
        seen.append(json.loads(json.dumps(messages)))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    monkeypatch.setattr(ac, "chat_complete", complete)
    lines = []
    ev.chat_append(proj, "draw this", "aaaa1111", role="user",
                   attachments=[{"name": "sketch.png", "type": "image/png", "size": 40},
                                {"name": "sheet.pdf", "type": "application/pdf", "size": 9}])
    out = ac.run_agent(proj, "draw this", msg_id="aaaa1111", emit=lines.append)
    return out, seen, lines


def test_native_loop_sends_images_as_parts_and_never_pdfs(proj, monkeypatch):
    out, seen, _lines = _turn(proj, monkeypatch, [{"content": "done"}])
    content = seen[0][-1]["content"]
    assert out["ok"] and [p["type"] for p in content] == ["text", "image_url"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert "sheet.pdf (pdf" in content[0]["text"]


def test_a_model_without_vision_gets_the_turn_again_as_text(proj, monkeypatch):
    refused = ac.AgentError("LLM call failed: HTTP Error 400")
    refused.status = 400
    out, seen, lines = _turn(proj, monkeypatch, [refused, {"content": "text only"}])
    assert out["ok"] and out["text"] == "text only"
    assert isinstance(seen[1][-1]["content"], str)
    assert any("images were not sent" in line for line in lines)


def test_a_thread_without_attachments_sends_plain_text(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(ac, "chat_complete",
                        lambda messages, tools: seen.append(messages[-1]) or {"content": "ok"})
    ac.run_agent(str(tmp_path), "hello", msg_id="aaaa1111", emit=lambda line: None)
    assert seen[0] == {"role": "user", "content": "hello"}


def test_doc_tools_of_a_native_turn_read_the_turns_thread(proj, monkeypatch):
    replies = [{"content": "", "tool_calls": [{"id": "1", "function": {
        "name": "doc_read", "arguments": json.dumps({"file": "sheet.pdf", "pages": [12]})}}]},
        {"content": "page 12 says p12"}]
    fed = []

    def complete(messages, tools):
        fed.append(messages[-1])
        return replies.pop(0)
    monkeypatch.setattr(ac, "chat_complete", complete)
    out = ac.run_agent(proj, "page 12?", msg_id="bbbb2222", emit=lambda line: None)
    result = json.loads(fed[1]["content"])
    assert out["ok"] and result["returned"] == [12] and result["text"][0]["text"] == "p12"

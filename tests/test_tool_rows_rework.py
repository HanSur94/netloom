"""Rework 1: whole tool results in the tool object, indented rows out of history."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts", "netloom"))

import agent_claude  # noqa: E402
import agent_codex  # noqa: E402
import agent_core as ac  # noqa: E402
import agent_deep  # noqa: E402
import netloom as ev  # noqa: E402


def test_claude_result_line_unlimited_keeps_text_and_lines():
    big = json.dumps({"ok": True, "items": ["x" * 20] * 600})
    block = {"content": big}
    assert len(agent_claude._result_line(block, None)) == len(big)
    assert len(agent_claude._result_line(block)) == 160
    assert agent_claude._result_line({"content": "a\nb"}, None) == "a\nb"
    tool = ac.ToolLog().result("i", "n", agent_claude._result_line(block, None))
    assert tool["result"]["ok"] is True and len(tool["result"]["items"]) == 600


def test_codex_result_line_unlimited_keeps_text_and_lines():
    big = {"ok": True, "items": ["x" * 20] * 600}
    item = {"result": {"content": [{"text": json.dumps(big)}]}}
    tool = ac.ToolLog().result("i", "n", agent_codex._result_line(item, None))
    assert tool["result"] == big
    assert len(agent_codex._result_line(item)) == 160
    assert agent_codex._result_line({"result": "a\nb"}, None) == "a\nb"


def test_deep_call_tool_survives_a_plain_string_result(tmp_path):
    rows = []
    orig = ac.execute_tool
    ac.execute_tool = lambda *a, **k: "plain\ntext"
    try:
        agent_deep.call_tool(str(tmp_path), "run.bom", {},
                             lambda line, tool=None: rows.append((line, tool)),
                             None, False, "main", {"calls": 0})
    finally:
        ac.execute_tool = orig
    assert rows[1][1]["result"] == "plain\ntext" and rows[1][1]["status"] == "ok"


def test_chat_history_skips_indented_result_rows_without_a_tool_field(tmp_path):
    proj = str(tmp_path)
    ev.chat_append(proj, "hello", "u1", role="user")
    before = ac.chat_history(proj, "main")
    ev.chat_append(proj, "  Error: boom", "a1", role="agent")
    ev.chat_append(proj, "  plain words", "a2", role="agent")
    assert ac.chat_history(proj, "main") == before

"""DeepAgents turn: pause at the token or cost budget (agent_deep.run).

deepagents and langchain_core are faked through sys.modules, so none of it
needs the real packages; chat_complete is faked, no network."""

import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts", "netloom"))

import agent_core  # noqa: E402
import agent_deep  # noqa: E402
import agent_plan  # noqa: E402

HEADING = "## Handoff (paused at the usage limit)"
HANDOFF = "done: A; next: B"


def _result(meta):
    """An LLMResult-like object with one generation."""
    gen = types.SimpleNamespace()
    if meta != "absent":
        gen.message = types.SimpleNamespace(response_metadata=meta)
    return types.SimpleNamespace(generations=[[gen]])


def _env(monkeypatch, tokens=0, costs=(), more_call=True):
    """Fake stack. The fake graph fills the usage callback with `tokens` and
    reports one response per entry of `costs` through on_llm_end."""
    seen = {"handoff": [], "config": None}
    usage_cb = types.SimpleNamespace(usage_metadata={})

    class CM:
        def __enter__(self):
            return usage_cb

        def __exit__(self, *exc):
            return False

    class Graph:
        def invoke(self, payload, config=None):
            seen["config"] = config
            if tokens:
                usage_cb.usage_metadata["m"] = {"input_tokens": tokens // 2,
                                                "output_tokens": tokens - tokens // 2,
                                                "total_tokens": tokens}
            for meta in costs:
                for handler in config["callbacks"]:
                    if hasattr(handler, "on_llm_end"):
                        handler.on_llm_end(_result(meta))
            if more_call:                # the graph wants a further model call
                for handler in config["callbacks"]:
                    if hasattr(handler, "on_chat_model_start"):
                        handler.on_chat_model_start({}, [])
            return {"messages": [type("AIMessage", (), {"content": "all done"})()]}

    deep = types.ModuleType("deepagents")
    deep.create_deep_agent = lambda **kw: Graph()
    msgs = types.ModuleType("langchain_core.messages")
    msgs.AIMessage = msgs.HumanMessage = lambda content: content
    cbs = types.ModuleType("langchain_core.callbacks")
    cbs.get_usage_metadata_callback = lambda: CM()
    for name, mod in (("deepagents", deep),
                      ("langchain_core", types.ModuleType("langchain_core")),
                      ("langchain_core.messages", msgs),
                      ("langchain_core.callbacks", cbs)):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.setattr(agent_deep, "available", lambda: True)
    monkeypatch.setattr(agent_deep, "_model", lambda: object())
    monkeypatch.setattr(agent_deep, "_tools", lambda *a, **k: [])

    def chat_complete(messages, tools, turn=None):
        seen["handoff"].append(tools)
        return {"role": "assistant", "content": HANDOFF}
    monkeypatch.setattr(agent_core, "chat_complete", chat_complete)
    return seen


def _run(tmp_path, **kw):
    return agent_deep.run(str(tmp_path), "route it", "main", lambda *a, **k: None, **kw)


def _notes(tmp_path):
    return agent_plan.load_notes(str(tmp_path))


def test_token_budget_passed_pauses_with_handoff(monkeypatch, tmp_path):
    seen = _env(monkeypatch, tokens=1200)
    out = _run(tmp_path, token_budget=1000)
    assert out["status"] == "paused_limit" and out["harness"] == "deepagents"
    assert _notes(tmp_path).rstrip().endswith(HANDOFF)
    assert HEADING in _notes(tmp_path)
    assert seen["handoff"] == [None]                 # one call, no tools


def test_final_answer_over_the_budget_is_returned_not_paused(monkeypatch, tmp_path):
    seen = _env(monkeypatch, tokens=1200, more_call=False)
    out = _run(tmp_path, token_budget=1000)
    assert out == {"ok": True, "text": "all done", "harness": "deepagents"}
    assert not seen["handoff"]


def test_cost_budget_passed_pauses_with_handoff(monkeypatch, tmp_path):
    seen = _env(monkeypatch, costs=[{"token_usage": {"cost": 0.03}},
                                    {"token_usage": {"cost": 0.04}}])
    out = _run(tmp_path, cost_budget=0.05)
    assert out["status"] == "paused_limit" and out["harness"] == "deepagents"
    assert HEADING in _notes(tmp_path)
    assert seen["handoff"] == [None]


@pytest.mark.parametrize("meta", [None, {}, {"token_usage": None}, {"token_usage": {}},
                                  {"token_usage": {"cost": "9"}},
                                  {"token_usage": {"cost": True}}, "absent"])
def test_a_response_without_a_numeric_cost_never_pauses(monkeypatch, tmp_path, meta):
    seen = _env(monkeypatch, costs=[meta])
    out = _run(tmp_path, cost_budget=0.01)
    assert out["text"] == "all done" and not seen["handoff"]


def test_no_budget_never_pauses_however_much_is_reported(monkeypatch, tmp_path):
    seen = _env(monkeypatch, tokens=10 ** 9, costs=[{"token_usage": {"cost": 1000}}])
    out = _run(tmp_path)
    assert out == {"ok": True, "text": "all done", "harness": "deepagents"}
    assert not seen["handoff"]
    assert seen["config"]["recursion_limit"] == agent_deep.MAX_STEPS


def test_a_turn_under_both_budgets_is_unchanged(monkeypatch, tmp_path):
    seen = _env(monkeypatch, tokens=100, costs=[{"token_usage": {"cost": 0.001}}])
    out = _run(tmp_path, token_budget=1000, cost_budget=1)
    assert out == {"ok": True, "text": "all done", "harness": "deepagents"}
    assert not seen["handoff"] and _notes(tmp_path) == ""


def test_the_handler_stops_the_next_model_call_once_over_budget():
    usage_cb = types.SimpleNamespace(usage_metadata={"m": {"total_tokens": 50}})
    handler, passed = agent_deep._budget_handler(object, usage_cb, 100, 0)
    handler.on_chat_model_start({}, [])              # under budget: goes on
    usage_cb.usage_metadata["m"]["total_tokens"] = 100
    with pytest.raises(agent_deep._LimitReached):
        handler.on_chat_model_start({}, [])
    assert handler.raise_error is True and passed()

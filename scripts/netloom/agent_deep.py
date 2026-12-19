"""DeepAgents harness for the in-app agent (optional, isolated venv).

The native loop in `agent_core` stays the default. This module runs the SAME
tool whitelist through LangChain's deepagents (planning via write_todos,
LangGraph execution). It needs `langchain-core>=1.7` + `deepagents`, which the
shared Anaconda env does not have — hence `.venv-deepagents/`:

    .venv-deepagents/bin/python scripts/netloom/netloom.py <project> [port]

`available()` is the single switch: False in the system interpreter, True in
the venv. The viewer falls back to the native loop when it is False.
"""

import importlib.util
import json


RESULT_CAP = 4000          # chars per tool result fed back to the model
MAX_STEPS = 30             # graph recursion limit: ~15 tool calls


class DeepAgentsError(RuntimeError):
    """Missing harness or missing model credentials (the worker narrates it)."""


class _LimitReached(Exception):
    """Raised by the budget callback before a model call once a budget is passed."""


class DeepAgentsPartialError(DeepAgentsError):
    """The harness failed AFTER it executed tools.

    Re-running the turn natively would duplicate ghosts or auto-applied edits
    and spend twice, so the worker must stop instead of falling back.
    """


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _turn_tokens(usage_cb):
    """Input + output tokens over all models of get_usage_metadata_callback."""
    total = 0
    for row in (getattr(usage_cb, "usage_metadata", None) or {}).values():
        if not isinstance(row, dict):
            continue
        both = _num(row.get("input_tokens")) + _num(row.get("output_tokens"))
        total += _num(row.get("total_tokens")) or both
    return total


def _budget_handler(base, usage_cb, token_budget, cost_budget):
    """(handler, passed): the handler sums the provider's own 'cost' of each
    response (as agent_core._add_usage does) and stops the turn before the next
    model call once a budget is passed, so the open tool calls finish first."""
    import agent_handoff
    state = {"cost": 0}

    def passed():
        return agent_handoff.budget_passed(_turn_tokens(usage_cb), state["cost"],
                                           token_budget, cost_budget)

    class Handler(base):
        raise_error = True                 # the stop must not be swallowed

        def on_llm_end(self, response, **kwargs):
            for generations in getattr(response, "generations", None) or []:
                for gen in generations or []:
                    meta = getattr(getattr(gen, "message", None), "response_metadata", None)
                    usage = meta.get("token_usage") if isinstance(meta, dict) else None
                    if isinstance(usage, dict):
                        state["cost"] += _num(usage.get("cost"))

        def on_chat_model_start(self, *args, **kwargs):
            if passed():
                raise _LimitReached()

        def on_llm_start(self, *args, **kwargs):
            if passed():
                raise _LimitReached()

    return Handler(), passed


def available():
    """True when the deepagents + langchain stack is importable."""
    return (importlib.util.find_spec("deepagents") is not None
            and importlib.util.find_spec("langchain_openai") is not None)


def call_tool(project_dir, real_name, kwargs, emit, on_activity, auto_apply_small,
              channel, state, ask=False, apply_mode=None, scope=None):
    """One tool call of the graph; after a waiting agent.ask nothing else runs.

    In ask mode the call goes through the dispatcher with read_only on.
    """
    import agent_core
    if state.get("waiting"):
        return json.dumps({"ok": False, "error": "a question to the user is open; "
                           "stop and wait for the answer"})
    state["calls"] += 1
    if on_activity is not None:
        try:
            on_activity(agent_core.activity_of(real_name, kwargs))
        except Exception:
            pass                               # activity never breaks a turn
    turn = state.get("turn") or {}
    if "tool_log" not in state:                 # one id counter for the whole turn
        state["tool_log"] = agent_core.ToolLog(turn.get("turn_id"))
    record = state["tool_log"].call(real_name, kwargs)
    agent_core.emit_row(
        emit, "→ %s %s" % (real_name, json.dumps(kwargs, ensure_ascii=False)[:120]),
        record)
    failed = None
    try:
        import edit_session
        with edit_session.turn_context(turn.get("thread") or channel, turn.get("turn_id")):
            result = agent_core.execute_tool(
                project_dir, real_name, kwargs,
                auto_apply_small=auto_apply_small,
                **({"apply_mode": apply_mode} if apply_mode is not None else {}),
                **({"read_only": True} if ask else {}),
                **({"scope": scope} if scope else {}))
    except Exception as exc:                    # a tool must never kill the graph
        result = {"ok": False, "error": str(exc)[:200]}
        failed = str(exc)
    if isinstance(result, dict):
        result.pop("_path", None)
    agent_core.emit_row(
        emit, "  %s" % json.dumps(result, ensure_ascii=False)[:160],
        state["tool_log"].result(record["id"], real_name,
                                 result if failed is None else failed,
                                 None if failed is None else True))
    if real_name == "agent.ask" and isinstance(result, dict) \
            and result.get("status") == "waiting":
        state["waiting"] = result["gate_id"]
        agent_core.announce_question(project_dir, result["gate_id"], channel,
                                     auto_apply_small if apply_mode is None
                                     else apply_mode, emit)
    # shortened, never sliced: the model always gets valid JSON
    return agent_core.result_text(result, RESULT_CAP)


def _caller(project_dir, emit, on_activity, auto_apply_small, counters, ask=False,
            apply_mode=None, channel="main", scope=None):
    """The harness's tool-execution path: call(real_name, **kwargs) -> text."""
    def call(real_name, **kwargs):
        return call_tool(project_dir, real_name, kwargs, emit, on_activity,
                         auto_apply_small, channel, counters, ask=ask,
                         apply_mode=apply_mode, scope=scope)
    return call


def _tool_entries(project_dir, emit, on_activity, auto_apply_small, counters,
                  ask=False, apply_mode=None, channel="main", scope=None):
    """One entry per schema entry (ask: only the ask set); no langchain needed."""
    import agent_core

    call = _caller(project_dir, emit, on_activity, auto_apply_small, counters,
                   ask=ask, apply_mode=apply_mode, channel=channel, scope=scope)
    out = []
    for spec in agent_core.tool_schemas(ask=ask):
        fn = spec["function"]
        real = fn["name"]
        out.append({"real": real, "name": real.replace(".", "_"),
                    "description": fn.get("description") or real,
                    "params": fn.get("parameters") or {},
                    "call": (lambda real_name=real, **kw: call(real_name, **kw))})
    return out


def _tools(project_dir, emit, on_activity, auto_apply_small, counters, ask=False,
           apply_mode=None, channel="main", scope=None):
    """One LangChain tool per entry; names stay provider-safe."""
    from langchain_core.tools import StructuredTool

    out = []
    for entry in _tool_entries(project_dir, emit, on_activity, auto_apply_small,
                               counters, ask=ask, apply_mode=apply_mode,
                               channel=channel, scope=scope):
        kwargs = {"func": entry["call"], "name": entry["name"],
                  "description": entry["description"]}
        if entry["params"].get("properties"):
            kwargs["args_schema"] = entry["params"]  # JSON schema dict is accepted
        out.append(StructuredTool.from_function(**kwargs))
    return out


def _model():
    """ChatOpenAI pointed at the configured OpenAI-compatible endpoint."""
    import settings_store
    cfg = settings_store.resolved()
    if not cfg or not cfg[0]:
        raise DeepAgentsError("no agent key/base_url — set it in ⚙ Settings")
    base, key, model, _source = cfg
    from langchain_openai import ChatOpenAI
    # DeepSeek has no Responses API; chat completions is the portable path
    return ChatOpenAI(model=model, base_url=base, api_key=key,
                      temperature=0, timeout=180, use_responses_api=False)


def run(project_dir, text, channel, emit, on_activity=None, items=None,
        auto_apply_small=False, recursion_limit=MAX_STEPS, ask=False, mentions=None,
        apply_mode=None, skill=None, token_budget=0, cost_budget=0):
    """One agent turn through deepagents; returns {"ok", "text", "harness"}.

    A non-zero `token_budget` (tokens) or `cost_budget` (USD, the provider's own
    figure) ends the turn once passed: the tool calls of the last response
    finish, one tool-less call writes handoff notes into the plan and
    {"status": "paused_limit"} is returned. 0 = no limit."""
    if not available():
        raise DeepAgentsError("deepagents is not installed in this interpreter "
                              "(start the viewer with .venv-deepagents/bin/python)")
    trail, send = [], emit              # what the turn said, for the handoff call

    def emit(line, *args, **kwargs):
        trail.append(line)
        send(line, *args, **kwargs)
    import agent_core
    import deepagents
    import agent_scope
    from langchain_core.messages import AIMessage, HumanMessage

    import edit_session
    counters = {"calls": 0, "waiting": None,  # tool calls taken; gate id of an open question
                "turn": edit_session.current_turn()}   # tools may run on other threads
    graph = deepagents.create_deep_agent(
        model=_model(),
        tools=_tools(project_dir, emit, on_activity, auto_apply_small, counters,
                     ask=ask, apply_mode=apply_mode, channel=channel,
                     scope=None if ask else agent_scope.build_scope(
                         project_dir, text, items, mentions)),
        system_prompt=agent_core.system_prompt(
            project_dir, agent_core.normalize_apply_mode(
                auto_apply_small if apply_mode is None else apply_mode), ask=ask)
        + ("\n\n" + skill if skill else ""))

    emit("agent (deepagents), planning")     # the harness names itself
    messages = []
    for row in agent_core.chat_history(project_dir, channel, text):
        cls_ = HumanMessage if row["role"] == "user" else AIMessage
        messages.append(cls_(content=row["content"]))
    messages.append(HumanMessage(content=agent_core.user_message(text, items, mentions)
                                 + agent_core.attachment_note(project_dir, channel)))

    out, paused = {}, False
    try:
        from langchain_core import callbacks
        with callbacks.get_usage_metadata_callback() as usage_cb:
            handler, passed = _budget_handler(
                getattr(callbacks, "BaseCallbackHandler", object), usage_cb,
                token_budget, cost_budget)
            try:
                out = graph.invoke({"messages": messages},
                                   config={"recursion_limit": recursion_limit,
                                           "callbacks": [usage_cb, handler]})
            except _LimitReached:
                paused = True          # stopped before a further model call
    except Exception as exc:
        if counters["calls"]:
            raise DeepAgentsPartialError(
                "deepagents failed after %d tool call(s): %s"
                % (counters["calls"], str(exc)[:160])) from exc
        raise
    if counters["waiting"]:
        return {"ok": True, "status": "waiting", "gate_id": counters["waiting"],
                "harness": "deepagents"}
    if paused:
        import agent_handoff

        def handoff_turn(prompt):
            msgs = [{"role": "user", "content": prompt}]
            try:
                turn = agent_core.native_turn(project_dir, channel, thread=False)
                reply = agent_core.chat_complete(msgs, None, turn=turn) if turn \
                    else agent_core.chat_complete(msgs, None)
            except agent_core.AgentError:
                return ""
            return str(reply.get("content") or "").strip()
        return agent_handoff.pause(project_dir, text, trail, counters["calls"], emit,
                                   "deepagents", MAX_STEPS, handoff_turn,
                                   product="in-app agent")
    final = ""
    for message in reversed(out.get("messages") or []):
        type_name = type(message).__name__
        if type_name == "AIMessage":
            content = message.content
            final = content if isinstance(content, str) else json.dumps(content)
            break
    final = (final or "").strip() or "(no reply)"
    emit(final)
    return {"ok": True, "text": final, "harness": "deepagents"}

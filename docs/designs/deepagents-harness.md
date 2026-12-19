# DeepAgents harness for the in-app agent (design)

Status: review-resolved (goldfish-deepagents/readiness.md).

## 1. The Problem

The in-app agent is our own 200-line loop (`agent_core.run_agent`): one chat
completion per step, tool calls executed against `execute_tool`, transcript
memory we wired by hand. It works, but it has no planning step, no
task decomposition and no subagents. The request is to run the same agent on
LangChain's **deepagents** harness, keeping every safety property we already
have (tool whitelist, ghost/Apply policy, activity feed, transcript memory).

## 2. Constraints (measured, not assumed)

- `deepagents==0.7.32` needs `langchain-core>=1.7` + `langgraph`; the Mac's
  **shared Anaconda env** has `langchain-core 0.3.60` and `langchain-openai
  0.3.17` in use by other projects. A global install would upgrade both.
  → the harness lives in a dedicated venv: `.venv-deepagents/`
  (python 3.11, `deepagents`, `langchain-openai`). The global env stays at
  0.3.60 (verified after install).
- **Measured tool surface** (0.7.32, spy on `bind_tools`): with our tools
  added the model also gets `ls, read_file, write_file, edit_file, glob,
  grep, delete, task`. There is **no `write_todos`** — the "planning step"
  premise was wrong — and `task` stays even with `subagents=[]` (it is
  auto-added with a general-purpose subagent).
- A `HarnessProfile(excluded_tools=…)` could remove them, but registering one
  **changes the model path**: our model instance's `bind_tools` was bypassed
  and the real request went out unmodified. Beta + global registry state →
  not used. The built-ins stay, documented as a ceiling: they are not on the
  activity feed (they touch only the virtual fs), and the EDA tools a
  subagent would inherit are the same wrapped ones (ghosted + on activity).
- The model must be a `BaseChatModel` (or `provider:model` string): we build
  `ChatOpenAI(base_url=<settings>, api_key=<settings>, model=<settings>,
  use_responses_api=False)` so DeepSeek keeps working.
- Tool names still must match `^[a-zA-Z0-9_-]+$` (DeepSeek): the adapter
  exposes flattened names and maps back before `execute_tool`.

## 3. Design

### Selection

`settings.agent.harness`: `"native"` (default) | `"deepagents"`.
`GET /api/v1/settings` reports `harness`, `harness_available` (is the module
importable, i.e. are we running in the venv). The settings dialog gets a
harness select next to the backend radios.

`netloom._agent_worker` dispatches:
`agent_deep.run(...)` when harness is deepagents **and** available,
otherwise `agent_core.run_agent(...)` with one transcript line saying why.

### Adapter `scripts/netloom/agent_deep.py`

- `available()` → bool (`importlib.util.find_spec("deepagents")`).
- `run(project_dir, text, channel, emit, on_activity, auto_apply_small)`:
  1. resolves model config from `settings_store` (same precedence as native),
  2. builds one `StructuredTool` per `agent_core.tool_schemas()` entry:
     flattened name, the schema's description/args, and a `func` that
     publishes `activity_of(real_name, args)` then calls
     `agent_core.execute_tool(project_dir, real_name, args)` and returns the
     JSON result (so the ghost/Apply policy is unchanged),
  3. messages = `agent_core.chat_history(...)` + the user turn (same memory),
  4. `agent.invoke({"messages": ...}, config={"recursion_limit": 60})`,
  5. emits the final `AIMessage` text; tool narration comes from the wrappers
     (`→ name args` / result), so the transcript looks like the native loop.
- Errors become `AgentError`-style messages; the worker already appends them.

### Not changed

Ghost policy, tool whitelist, activity feed, transcript format, undo.

## 4. Non-goals

- Subagents/skills (`subagents=`, `skills=`) — the EDA tool set is one agent's
  job; add when a task actually decomposes.
- A LangGraph checkpointer: our transcript is the memory; two stores would
  drift.
- Excluding deepagents' built-in tools (beta HarnessProfile) — revisit when
  the profile API is stable or the extra tools measurably confuse the model.
- Installing the harness into the global interpreter.

## 4a. Measured costs and limits

- ~4,500 fixed tokens per model call (built-in schemas ~2,500, EDA schemas
  ~1,900, system ~120) — one reason native stays the default.
- `recursion_limit` 30 (`MAX_STEPS`), i.e. ~15 tool calls per turn.
- Tool results are capped at `RESULT_CAP = 4000` chars (a `list-items` reply
  for rc_led is already ~3.9 KB); the native loop's 4,000-char cap is matched.
- Tool errors are contained: a raising tool becomes `{"ok": false, "error"}`.
- Failure **after** a tool ran raises `DeepAgentsPartialError`; the worker
  then stops instead of re-running the turn natively (that would duplicate
  ghosts/edits and spend twice).

## 5. Risks

- **Version drift**: deepagents is 0.x; the adapter is 100 lines around
  `create_deep_agent` + `invoke`, so an API change is contained. A test
  asserts the import/signature exists and fails loudly otherwise.
- **Two interpreters**: the viewer must run under `.venv-deepagents/bin/python`
  to offer the harness. `run-viewer.sh` prefers that venv when present;
  otherwise the harness reports unavailable and the native loop runs.
- **Token cost**: deepagents adds a planning step and its built-ins; one turn
  costs more than the native loop. Documented; the select keeps native as the
  default.
- **DeepSeek + langchain**: `use_responses_api=False` (DeepSeek has no
  Responses API); tool-name flattening as above.

## 6. Acceptance

- Settings show the harness select; choosing deepagents persists and the chat
  uses it (transcript line `agent (deepagents)`).
- A read-only turn ("how many tracks?") answers correctly through
  deepagents on DeepSeek.
- Every tool call still lands in activity (`#agent-strip`) and edits still
  come back as Apply cards.
- With the venv absent (plain `python3`), the harness reports unavailable and
  the native loop answers — no 500s.
- `tests/test_agent_deep.py`: adapter builds flattened tools from the schema,
  maps names back, and reports unavailable without deepagents installed.

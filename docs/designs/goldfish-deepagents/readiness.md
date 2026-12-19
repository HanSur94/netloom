# Implementation readiness — docs/designs/deepagents-harness.md

Mode: REVIEW. Target: `docs/designs/deepagents-harness.md` (all 101 lines).
Persona: egm-implementation-readiness. Read-only apart from this file.

Code state at review: the tree is dirty. `scripts/netloom/agent_deep.py` is untracked
(new, 108 lines), and `netloom.py`, `settings_store.py`, `view_api_v1.py`,
`run-viewer.sh`, `tests/test_view_chat.py`, `web/src/app/settings.ts` and
`web/src/api/client.ts` are modified but uncommitted. `.venv-deepagents/` exists
with deepagents 0.7.32, langchain 1.4.7, langchain-core 1.7.1, langgraph 1.2.18,
langchain-openai 1.7.3, langsmith 0.14.14. Every package fact below was read or
executed from that venv; no API claim is inferred from the spec.

Verdict: **not implementable as written.** The harness does not provide the
capability §1 is asking for (there is no planning tool in 0.7.32), the built-in
inventory in §2 is wrong, and the documented fallback silently re-runs a turn
that already executed tools. The remaining gaps are cost, the tool contract,
activity/Apply acceptance, and an unreproducible venv.

---

## Verified, so not repeated below

- `create_deep_agent(model, tools, system_prompt=...)` returns a
  `CompiledStateGraph`. Input is `{"messages": [BaseMessage...]}` (plus optional
  `"files"`), output is a dict with `"messages"` (the full list) and `"files"`.
  The final answer is the last `AIMessage.content`; for DeepSeek it is a string.
- `config={"recursion_limit": N}` at `invoke` **is** honoured even though
  `create_deep_agent` bakes `recursion_limit: 9_999` into the graph
  (`deepagents/graph.py:1019-1025`). Verified with a looping graph: call-time
  config wins ("Recursion limit of 5 reached"). No finding.
- `HarnessProfile` / `register_harness_profile` exist and are beta
  (`profiles/harness/harness_profiles.py:1-20, 483-660`). `excluded_tools` is
  model-facing + rejected at the tool-call boundary, not removed from the tool
  node (`middleware/_tool_exclusion.py`). Verified end-to-end: registering
  `"openai:deepseek-chat"` with all eight built-ins removed the model-facing
  list to `[]`. Note the key: `ChatOpenAI` reports provider `openai` and
  identifier `deepseek-chat` (`deepagents/_models.get_model_provider/get_model_identifier`),
  not a "deepseek" provider.
- `ChatOpenAI(model=..., base_url=..., api_key=..., use_responses_api=False)`
  is accepted by langchain-openai 1.7.3. `_get_request_payload` sends tools in
  chat-completions shape `{"type":"function","function":{...}}` with `stream:
  false`; names are sent verbatim, so the flattening step is mandatory for
  DeepSeek's `^[a-zA-Z0-9_-]+$`.
- `StructuredTool.from_function(func=..., args_schema=<JSON-schema dict>)` is
  accepted. Args arrive as keyword arguments; the dict schema is **not**
  validated (see M2).
- The venv can run the viewer: `netloom`, `agent_core`, `agent_deep` and every
  child script module import under `.venv-deepagents/bin/python`; `pcbnew` is
  reached only through `common.kicad_python()` (KiCad.app python, verified with
  `pcb_info.py` under the venv) and `kiutils` through `common.eda_python()`
  (`~/.venvs/eda`, verified). `certifi` is installed; `kicad-cli` is an external
  binary. See M5 for the reproducibility problem, not a runtime one.

---

## Blocker

### B1 — The harness has no planning tool, and the built-in tool list is wrong

**Severity:** Blocker
**Evidence:**
- Spec `:7-9` justifies the move with "it has no planning step, no task
  decomposition and no subagents"; `:22-26` says `create_deep_agent` "always
  merges its own built-ins (`write_todos`, `ls/read_file/write_file/edit_file/glob/grep`,
  `execute`, `task`)".
- A real `create_deep_agent` built with our model exposes exactly:
  `ls, read_file, write_file, edit_file, delete, glob, grep, task` (captured at
  `bind_tools`). No `write_todos`; no `execute`.
- No `write_todos` tool is registered in the default stack. The only place
  deepagents wires one is its own Codex harness profile, which adds
  `TodoListMiddleware()` itself because "the SDK no longer provides it by
  default" (`profiles/harness/_openai_codex.py:68-78`).
  `langchain.agents.middleware.TodoListMiddleware` exists in 1.4.7 but is not in
  the default stack.
- `FilesystemMiddleware` computes backend capabilities at
  `middleware/filesystem.py:3057-3080` and filters unsupported tools from the
  model request in `_filter_unsupported_tools_and_apply_prompt` (`:3362`);
  `execute` is dropped when the backend is not a `SandboxBackendProtocol`;
  `create_deep_agent` defaults to `StateBackend()` (`graph.py:671`). The spec's
  "`execute` errors politely" describes a tool the model never sees.
- `task` **is** present with no user subagents because `create_deep_agent`
  auto-adds a `general-purpose` subagent unless the profile disables it
  (`graph.py:835-904`). Its prompt is the generic `GENERAL_PURPOSE_SUBAGENT`
  text ("you have access to a number of standard tools"), not
  `agent_core.system_prompt`, and it inherits all 15 EDA tools
  (`graph.py:883`).
- The draft repeats the false claim: `agent_deep.py:4` ("planning via
  write_todos").

**Why it blocks:** the stated benefit of the change does not exist in the
pinned version. An implementer following §1/§2 will build a "planning" harness
that never plans, and will document a tool set (`write_todos`, `execute`) that
is not there. Simultaneously the non-goal in §4 ("Subagents ... the EDA tool set
is one agent's job") is contradicted: every turn ships a second, generic agent
with the edit tools and a separate context. DeepSeek can and will call `task`
when it sees it, and the subagent does not get the EDA system prompt or the
ghost/Apply instructions.

**What must be pinned:** choose one and write it down.
1. Planning is wanted: pass `middleware=[TodoListMiddleware()]` to
   `create_deep_agent` (verified: adds `write_todos` to the model-facing list),
   or use `HarnessProfile(extra_middleware=[TodoListMiddleware()])` as the
   package's own Codex profile does. Correct §2 to the real list
   `ls/read_file/write_file/edit_file/delete/glob/grep/task`.
2. Planning is not wanted: delete it from §1 and from `agent_deep.py:4`; say the
   only gain is LangGraph execution.
Then decide the subagent explicitly: disable it with
`HarnessProfile(general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False))`
(`task` then disappears) or accept it and state in §4 that a generic subagent
with the EDA tools exists. This is a design decision, not an implementation
detail.

### B2 — The fallback re-runs a turn that already executed tools

**Severity:** Blocker
**Evidence:**
- Spec `:42-44`: "`agent_deep.run(...)` when harness is deepagents and available,
  otherwise `agent_core.run_agent(...)` with one transcript line saying why."
- Working tree `netloom.py:1491-1518`: `agent_deep.run(...)` is wrapped in
  `try/except Exception`; on any exception it appends "deepagents failed ... —
  falling back to the native loop", sets `result = None`, and line 1516 calls
  `agent_core.run_agent` with the **same** `text`.
- `agent_deep.run` can fail after tool calls: `graph.invoke` (`agent_deep.py:97`)
  runs our tools through `execute_tool`, which stages ghosts
  (`agent_core.py:366-385`) and can auto-apply small edits (`:377-380`). A later
  model error, `GraphRecursionError`, or API timeout leaves those effects in
  place.

**Why it blocks:** the retry re-issues the same user turn. The user can get
duplicate ghosts, a small edit applied twice, two DRC/ERC runs, twice the token
spend, and a transcript narrating both attempts. It directly violates the
"Ghost policy ... Not changed" claim in §3.

**What must be pinned:** the fallback boundary. Fall back only when the harness
cannot start: import failure, `available() == False`, or model construction
failure, before `invoke`. Once the first tool wrapper has run, surface the
failure as a terminal `agent error:` line and do not call `run_agent`. Name the
mechanism (a `started` flag in `_agent_worker`, or a `DeepAgentsError` with a
`stage` attribute) and add a test for "harness fails after one ghost" asserting
exactly one ghost and one attempt.

---

## Major

### M1 — No cost model: 4,501 fixed tokens per call, 60 supersteps, no result cap

**Severity:** Major
**Evidence:**
- Measured with `tiktoken` cl100k as a proxy (DeepSeek's tokenizer differs, the
  order of magnitude does not): built-in schemas **2,491 tokens** (`ls` 111,
  `read_file` 413, `write_file` 177, `edit_file` 259, `delete` 146, `glob` 413,
  `grep` 557, `task` 415); the 15 EDA schemas **1,889 tokens**; `system_prompt`
  121. That is **4,501 fixed input tokens per model call** before transcript and
  tool results.
- `recursion_limit=60` counts supersteps; a tool round trip is model node + tools
  node, so it is roughly 30 tool calls. Native `AGENT_MAX_STEPS` is 8
  (`agent_core.py:47`). 30 calls × 4.5k ≈ 135k input tokens before any result.
- No result cap: native truncates every tool result to
  `TOOL_RESULT_CAP = 4000` chars (`agent_core.py:50,586`); the adapter returns
  the whole `json.dumps(result)` (`agent_deep.py:51`). The smallest sample board
  already returns **3,907 chars** from one `model.list-items` call; a real board
  is larger with no ceiling.
- `SummarizationMiddleware` is in the default stack (`graph.py:928-933`) and can
  spend an extra model call when the context grows.

**Why it blocks:** §5 says "Token cost ... documented" but gives no number, no
budget and no ceiling; the implementer cannot tell whether 60 is a tool-call
budget, a safety valve, or a target. The uncapped result path can exceed
DeepSeek's context on a normal board, not an adversarial one.

**What must be pinned:** a per-turn budget in tool calls (e.g. 8 to match native,
or an explicit larger number with justification), the measured overhead above,
and an explicit result cap (reuse `TOOL_RESULT_CAP`, ideally with a "truncated"
marker). State whether `task` calls and their subagent loops count against the
budget.

### M2 — The tool wrapper contract is unsafe: dict schema does not validate, and exceptions kill the graph

**Severity:** Major
**Evidence:**
- `StructuredTool.from_function(args_schema=<dict>)` accepts the schema
  (`langchain_core/tools/structured.py:188-307`), but `BaseTool._parse_input`
  returns the dict unchanged for JSON-schema schemas
  (`langchain_core/tools/base.py:778-818`): no required-field check, no type
  coercion, no `additionalProperties` enforcement. Verified: a call with
  `{"kind":"pcb","file":"rc_led.kicad_pcb","bogus":123}` reached `execute_tool`.
- ToolNode's default error handler re-raises everything except
  `ToolInvocationError` (`langgraph/prebuilt/tool_node.py:391-397`). Verified: a
  `KeyError` thrown by a tool propagated out of `create_agent.invoke`.
- `execute_tool` catches only `(ValueError, OSError)` (`agent_core.py:296-299`).
  `subprocess.TimeoutExpired` from `_run_check` (`:356-357`), `KeyError`,
  `TypeError` or a `view_commands` bug are not caught. The wrapper has no
  `try/except` (`agent_deep.py:40-51`), while spec `:60` says "Errors become
  AgentError-style messages".
- A tool call whose `args` arrives as a JSON string raises `ValueError` when a
  dict schema is used (`base.py:806-814`) — the native loop tolerates a string
  via `json.loads` (`agent_core.py:572-574`).

**Why it blocks:** the declared schema is advisory only; the real validation is
`execute_tool` (correct), but the exception boundary is missing. One
`TimeoutExpired` ends the whole graph, which then triggers B2's re-run.

**What must be pinned:** the wrapper contract in the spec: every `execute_tool`
call is wrapped, and any exception becomes the same JSON error shape as
`_tool_error` (`{"ok": false, "error": ...}`), never an exception into the
graph; state that `required`/`additionalProperties` are model hints, not
runtime enforcement; decide whether to accept string-encoded arguments
(`json.loads` fallback) or fail with a tool error. If pydantic models are
preferred over the dict, say so and note that `StructuredTool` will then
validate before `execute_tool`.

### M3 — Built-in tool calls never reach the activity feed, so acceptance #3 cannot pass

**Severity:** Major
**Evidence:**
- Spec `:96-97`: "Every tool call still lands in activity (`#agent-strip`)".
- Activity is published only by our wrapper (`agent_deep.py:41-45`), which
  `_agent_worker` passes as `on_activity=activity.publish` (`netloom.py:1500`).
  The model-facing set includes eight built-ins (B1); none of them calls the
  wrapper, so `ls`, `read_file`, `write_file`, `edit_file`, `delete`, `glob`,
  `grep` and `task` publish nothing.
- The strip consumes `activity.latest()` over SSE (`activity.py:1-8`); the page
  element is `#agent-strip` (`web/src/app/shell.ts:144`).

**Why it blocks:** on a turn that starts with `ls` or delegates to `task`, the
strip stays blank while the model works, then shows one row when an EDA tool
happens to run. The acceptance is false for the exact default configuration the
spec chooses.

**What must be pinned:** either exclude the built-ins (B1 option 2) so "every
tool call" means the 15 whitelisted tools, or add a `wrap_tool_call` middleware
that publishes for all tools (`activity_of` needs a fallback label for unknown
names) and dedupe it against the wrapper. Say whether built-in calls also get a
`→ ls {...}` transcript line; right now they get nothing.

### M4 — The acceptance tests do not exist as specified and do not cover the two claims that matter

**Severity:** Major
**Evidence:**
- Spec `:100-101` names `tests/test_agent_deep.py`. The repo has
  `tests/check_agent_deep.py`: a bare script run manually under the venv, no
  `test_` prefix, no pytest functions, so the suite does not collect it.
- It monkeypatches `agent_core.execute_tool` (`check_agent_deep.py:24-26`), so
  it never exercises the real ghost/Apply path; it asserts `available()` is true,
  so it cannot test "reports unavailable without deepagents installed".
- The read-only acceptance (`:94-95`) has no assertion: no check that
  `model.list-items` was called or that the answer matches the board.
- There is no ghost/Apply assertion anywhere, and no test for the fallback
  re-run boundary (B2).

**Why it blocks:** the two acceptance claims that protect the user (edits become
Apply cards; read-only answers are grounded) are untestable as written, and the
one adapter test will not run in CI.

**What must be pinned:** a collected pytest file (or an explicit `check_*`
runner named in README/CI) covering:
1. **Adapter**: tools built from `agent_core.tool_schemas()`, flattened names,
   name mapping back, activity row for a mapped edit.
2. **Ghost**: temp project, `auto_apply_small=False`, invoke
   `model_pcb_add-track` with a valid track → result has `applied:false` and a
   `pending` id; `.netloom-ghosts.json` (GHOST_FILE, `netloom.py:2029`) has one
   entry; the board bytes/mtime are unchanged; `read_ghosts` /
   `GET /agent-ghosts` returns it.
3. **Auto-apply**: `auto_apply_small=True` with a small edit → `applied:true`,
   board changed, ledger entry exists. Without this, "ghost policy unchanged" is
   untested in both directions.
4. **Read-only turn**: on `samples/rc_led`, assert `model.list-items` (or a
   stubbed equivalent) was called and the answer's track count equals 8, not
   just that some text came back.
5. **Unavailable**: `available()` false in the system interpreter (or
   `find_spec` monkeypatched to None) → native loop and the narration line.
6. **No re-run**: harness failure after one ghost leaves exactly one ghost.

### M5 — The venv works, but it is unreproducible and the deepagents path is outside the test suite

**Severity:** Major
**Evidence:**
- `.gitignore:17` ignores `.venv-deepagents/`; there is no `requirements*.txt`,
  no setup script, and the spec gives no creation command or exact versions
  beyond `deepagents==0.7.32` and "python 3.11".
- The working tree `run-viewer.sh:24-30` prefers the venv, but that edit is
  uncommitted and §5 `:81-83` presents the behaviour as existing rather than as a
  change the implementer must make.
- `agent_deep.available()` uses `importlib.util.find_spec` only
  (`agent_deep.py:22-25`): a venv with `deepagents` installed but a broken
  `langgraph` or `langchain` reports available and fails at `run` (then B2).
- The system `python3` is anaconda 3.11.5 and has pytest 9.0.2; the venv has no
  pytest. So `pytest` never imports the deepagents stack, and
  `check_agent_deep.py` has to be run by hand with the venv interpreter.
- Runtime check found no breakage: all viewer and child modules import under the
  venv; `pcbnew` is only used via `common.kicad_python()` (KiCad.app python;
  `pcb_info.py` under the venv returned JSON for `samples/rc_led`); `kiutils` is
  only used via `common.eda_python()` (`~/.venvs/eda`, has kiutils); `certifi`
  2026.10.23 is present; `kicad-cli` is external. The "two interpreters" risk in
  §5 is smaller than claimed, but the venv itself is a hand-built artifact.

**Why it blocks:** a fresh checkout cannot rebuild the environment, CI cannot run
the positive path, and a half-broken venv is indistinguishable from a working one
until a turn fails (and re-runs, B2). Acceptance #4 only tests the absent case.

**What must be pinned:** exact package versions and a reproducible install
(`scripts/netloom/setup-deepagents.sh` or `requirements-deepagents.txt`: deepagents
0.7.32, langchain 1.4.7, langchain-core 1.7.1, langgraph 1.2.18,
langchain-openai 1.7.3, plus the transitive `langchain-anthropic`, `langsmith`,
`wcmatch`); commit the `run-viewer.sh` change; make `available()` perform the
import (and catch `Exception`), not just `find_spec`; state how
`check_agent_deep.py` is run (and that it is not pytest).

### M6 — Missing model config can silently switch to Claude

**Severity:** Major
**Evidence:**
- Spec `:27-29` only says "The model must be a `BaseChatModel`"; it never says
  what happens when the settings have no key or no base URL.
- `create_deep_agent(model=None)` warns and calls `_build_default_model()` →
  `ChatAnthropic(model_name="claude-sonnet-4-6")` (`deepagents/graph.py:147-154`).
  The venv has `langchain-anthropic 1.7.7` and `anthropic 2.3.0`, so with an
  `ANTHROPIC_API_KEY` in the environment this would run (and bill) a different
  provider while the transcript says deepagents/DeepSeek.
- `settings_store.resolved()` can return `base_url == ""` when a key is set
  without a URL (`settings_store.py:62-64`); the draft `_model()` checks
  `not cfg[0]` and raises, but the spec does not require that.

**Why it blocks:** fail-open here means wrong provider, wrong cost, wrong
transcript. The "same precedence as native" sentence is not a failure contract.

**What must be pinned:** fail closed before `create_deep_agent`: if
`resolved()` is `None` or `base_url`/`key` are empty, raise `DeepAgentsError`
with the existing message and let the worker narrate it. Never pass `model=None`.
Validate `base_url` (http/https, non-empty) in the same place the native path
does.

### M7 — LangSmith tracing is an unmentioned data-egress path

**Severity:** Major
**Evidence:**
- `run-viewer.sh:12-16` sources `~/.netloom-agent.env` into the process, and the
  launcher exports the key and base URL from it.
- `langsmith/utils.py:119-140` enables tracing when `LANGSMITH_TRACING`,
  `LANGSMITH_TRACING_V2`, `LANGCHAIN_TRACING` or `LANGCHAIN_TRACING_V2` is
  `"true"`. `langsmith 0.14.14` is a deepagents dependency, and the graph stamps
  `ls_integration` metadata (`graph.py:1019-1025`).
- On a traced run, the system prompt, the transcript history, every tool
  argument and every tool result (`model.list-items` returns board geometry,
  `design.place-symbol` returns lib ids/references, `run.kicad_drc` returns
  reports) are posted to LangSmith. Nothing in §5 mentions it.

**Why it blocks:** design data leaves the machine with one env var sourced from
the launcher's env file. This is a security/privacy decision the spec does not
make.

**What must be pinned:** explicitly disable tracing in the adapter before
importing langchain (`LANGSMITH_TRACING`, `LANGSMITH_TRACING_V2`,
`LANGCHAIN_TRACING`, `LANGCHAIN_TRACING_V2` set to false / popped), or document
an opt-in and exactly what is sent where. Add it to §5 as a risk with a
mitigation, not an omission.

### M8 — The adapter signature drops `items`, so selected-item edits lose their ids

**Severity:** Major
**Evidence:**
- Spec `:49` defines `run(project_dir, text, channel, emit, on_activity,
  auto_apply_small)`; `:56` says "messages = chat_history + the user turn".
- The worker passes `items` (`netloom.py:1497-1503`) and the native path calls
  `agent_core.user_message(text, items)`, which appends "Selected item ids:
  ..." (`agent_core.py:426-430`).
- The draft already added `items=None` to `agent_deep.run` (`agent_deep.py:75`),
  which the spec does not mention.

**Why it blocks:** an implementer following the spec's signature either gets a
`TypeError` from the worker's call or silently drops the selection, and
"move these two tracks" degrades to the model guessing ids.

**What must be pinned:** add `items` to the signature and to step 3, and name
`agent_core.user_message(text, items)` explicitly (same as `run_agent`).

### M9 — The feature-spec standard's alternatives requirement is not met

**Severity:** Major
**Evidence:** the feature-spec standard requires "a mandatory evaluation of
alternatives" and fails a spec that proposes a single path without proving other
designs were considered. This spec has §4 "Non-goals" (`:66-74`) but no
alternatives section: the viable option "keep the native loop and add an
explicit planning prompt / `TodoListMiddleware`-style todo tool" is never
evaluated, and neither is "use deepagents' filesystem/subagent features" vs
"only use its graph".

**Why it blocks:** with B1 removing the stated planning benefit, the remaining
justification is LangGraph execution and middleware. The spec does not show why
that is worth 4,501 fixed tokens per request, a second interpreter, a second
dependency tree and a beta profile API. An implementer cannot defend the choice
in review.

**What must be pinned:** a short alternatives table: (a) native loop + explicit
plan step; (b) native loop + deepagents tools only; (c) full deepagents (chosen).
For each: cost, risk, and why rejected/accepted. Add the migration/rollback line
(the setting keeps native as default, so rollback is a settings flip — say it).

---

## Nit

### N1 — "200-line loop" is wrong

**Severity:** Nit
**Evidence:** spec `:7` calls it a "200-line loop"; `scripts/netloom/agent_core.py`
is 590 lines, and `run_agent` alone is 531-590 (~60 lines). Either number is
fine; 200 is neither.
**Why it matters:** it understates the surface the adapter must match (tool
schema, ghost policy, history, activity), which is the part that actually costs
work.
**What must be pinned:** correct the number or say "the loop in `run_agent`".

### N2 — The acceptance transcript string does not match the draft

**Severity:** Nit
**Evidence:** spec `:93` expects "transcript line `agent (deepagents)`";
`agent_deep.py:90` emits `"agent (deepagents) · planning"` — and there is no
planning (B1).
**Why it matters:** a UI/e2e test keyed on the literal string will fail on the
draft, and the suffix advertises a capability that does not exist.
**What must be pinned:** one literal string, and only after B1 decides whether
planning exists.

### N3 — "A test asserts the import/signature exists" does not exist

**Severity:** Nit
**Evidence:** spec `:80`; `tests/check_agent_deep.py` asserts `available()` and
tool flattening/mapping only. It never calls `create_deep_agent`, never checks a
signature, and is not collected by pytest (M4).
**Why it matters:** the version-drift mitigation in §5 is a claim about a test
that would not catch a `create_deep_agent` signature change.
**What must be pinned:** either add a test that builds the graph with a throwaway
model and asserts the callable signature, or remove the sentence.

### N4 — The dependency list in §2 is incomplete

**Severity:** Nit
**Evidence:** spec `:16-19` says "needs `langchain-core>=1.7` + `langgraph`".
`deepagents 0.7.32` also requires `langchain>=1.4.7`, `langchain-anthropic>=1.7.6`,
`langchain-google-genai>=4.4.2`, `langsmith>=0.14.12` and `wcmatch>=11.0`
(`importlib.metadata.requires("deepagents")`). All are present in the venv, so
nothing is broken today.
**Why it matters:** the venv pin in M5 must list them or a rebuild will silently
resolve different versions (and `available()` will still say true).
**What must be pinned:** put the full resolved set in the setup script/requirements
file, not just the two packages in the prose.

### N5 — Per-turn graph construction is not stated (and `register_harness_profile` is global)

**Severity:** Nit
**Evidence:** `handle_send` starts a daemon thread per POST
(`netloom.py:3624-3627`), so two turns can run concurrently. The draft builds a
new graph per call (`agent_deep.py:85`), and the tool closures capture
`project_dir`, `emit`, `on_activity`, `auto_apply_small`
(`agent_deep.py:40-51`). A cached graph would therefore narrate into the wrong
transcript and could edit the wrong project. If B1's exclusion path is used,
`register_harness_profile` mutates a process-global registry, also once per
process.
**Why it matters:** it is the obvious later "optimisation" (cache the compiled
graph) and the spec does not forbid it.
**What must be pinned:** one sentence: "build the graph per turn; never cache it
across turns or channels" (or move per-run state into `config`/`context` if
caching is wanted). State that a profile registration is process-global and
idempotent.

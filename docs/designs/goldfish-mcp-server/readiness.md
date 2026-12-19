> Status: APPLIED — resolutions recorded in docs/designs/mcp-server.md §4b/§5b.
> B1/B2/M1 verified as already fixed in the shipped server; B3 dropped the
> serve_via_mcp switch; B4/M3/M4/M6/M8 documented or fixed; M2/M7 refuted.

# Implementation readiness — `docs/designs/mcp-server.md`

Persona: egm-implementation-readiness, Mode REVIEW.
Target: `docs/designs/mcp-server.md` (84 lines, all 17 agent tools as a stdio MCP server).
Verdict: **not implementable as written.** The doc is a direction, not a plan: it names one new
file and one flag, and leaves the two decisions that actually break the build (how a tool object
is constructed, and which interpreter/SDK runs it) to the implementer. Four blockers, eleven
majors.

Method: read `scripts/netloom/agent_core.py`, `netloom.py` (MODEL_EDIT_OPS / ghost policy /
`build_run_argv` / `project_board`), `view_commands.py`, `view_api_v1.py`, `activity.py`,
`settings_store.py`, `agent_deep.py`; inspected the installed `fastmcp` in **both**
interpreters; built a throwaway 17-tool server from `tool_schemas()` and drove it over a real
stdio pipe (`initialize` → `tools/list` → `tools/call`) on fastmcp 3.2.0 and 4.1.4; called
`execute_tool` against copies of `samples/*`.

Environment facts the spec does not know (all verified):
- `python3` = Anaconda 3.11, **fastmcp 3.2.0**, mcp 1.26.0, pydantic 2.13.4, no
  `langchain-mcp-adapters`.
- `.venv-deepagents` = **fastmcp 4.1.4**, **mcp 2.3.0**, `langchain-mcp-adapters` 0.3.2,
  langchain-core 1.7.1. Two different `fastmcp` **majors** for the same new file.

---

## Blockers

### B1. `Tool(name=…, parameters=…)` registers fine and cannot be called
**Affected scope** §3 bullet 1 ("`FastMCP("netloom")`, one tool per `agent_core.tool_schemas()` entry").
**Evidence** base `Tool.run()` is `raise NotImplementedError("Subclasses must implement run()")`
(`fastmcp/tools/base.py`); verified: building `Tool(name="model.pcb.add-track", parameters=<our
schema>)` and `add_tool(...)` succeeds, `tools/list` returns it, and the call raises
`NotImplementedError`. This is the construction the doc's wording most directly suggests
("one tool per schema entry"), and it passes acceptance criterion 1 (`tools/list` shows 17) while
failing criterion 1's other half (a client can call one).
**Why it blocks** the acceptance test can go green with a server where all 17 tools are dead.
**What must be pinned** use `Tool.from_function(fn, name=…, description=…)`; do not hand
`parameters=` to `Tool`.

### B2. A schema-driven wrapper cannot take `**kwargs`, and one pydantic model param changes the wire shape
**Affected scope** §3 bullet 3 ("Args: pydantic models generated from our JSON schema … so
`tools/list` carries real schemas").
**Evidence**
- `def fn(**kwargs)` → `ValueError: Functions with **kwargs are not supported as tools`
  (`fastmcp/tools/function_parsing.py:140`, 3.2.0). So the 17-tool loop cannot forward the
  schema's arg dict; the only alternatives are 17 hand-written functions (drift from
  `MODEL_EDIT_OPS`) or a synthesized signature.
- One model param (`def fn(args: Args)`) yields **nested** schema on the wire:
  `{"properties": {"args": {"properties": {"kind": …}}}, "required": ["args"]}` — verified. A
  client calling `{"kind": "pcb"}` gets
  `1 validation error … args Missing required argument / kind Unexpected keyword argument`.
  The doc promises the flat arg list and never says which shape it means.
- `__signature__` alone is not enough: pydantic raises `KeyError: 'points'` in
  `_arguments_schema` unless `fn.__annotations__` is set too.
**Why it blocks** three plausible readings, two of them dead on the first `tools/call`.
**What must be pinned** the exact wrapper (this one is verified working on 3.2.0 *and* 4.1.4):

```python
sp = [inspect.Parameter(n, inspect.Parameter.KEYWORD_ONLY,
                        default=... if n in required else None,
                        annotation=pytype(spec)) for n, spec in props.items()]
def fn(**kw):
    return json.dumps(execute_tool(PROJ, name, kw), ensure_ascii=False)[:CAP]
fn.__signature__ = inspect.Signature(sp)
fn.__annotations__ = {p.name: p.annotation for p in sp}
fn.__annotations__["return"] = str
Tool.from_function(fn, name=name, description=desc)
```
`-> str` matters: a `dict` return makes fastmcp emit `structured_content` *and* text (verified),
and structured content cannot be length-capped.

### B3. `serve_via_mcp` cannot be enabled in the venv it has to run in
**Affected scope** §3 "DeepAgent using MCP" and acceptance criterion 4.
**Evidence** in `.venv-deepagents` (the only interpreter with `deepagents`/`langgraph`):
`import langchain_mcp_adapters.tools` →
`ModuleNotFoundError: No module named 'mcp.server.fastmcp'` (mcp 2.3.0 renamed `FastMCP` →
`MCPServer`). The repo already knows this: `requirements-deepagents.txt` says
`langchain-mcp-adapters==0.3.2  # … currently incompatible with the mcp 2.x that fastmcp 4.x
pulls in (ImportError: RequestContext)` — and that same file also says "The MCP server …
needs fastmcp; the venv has it too" while **pinning no fastmcp at all**.
**Why it blocks** criterion 4 is unachievable today; the doc presents it as a flag flip.
**What must be pinned** either (a) a separate, pinned env for the parity switch
(`mcp<2` + `fastmcp==3.2.0` + a `langchain-mcp-adapters` that imports under it), added to
`requirements-deepagents.txt` with versions, or (b) delete `serve_via_mcp` from this spec and
make it its own design once the adapter supports mcp 2.x. Do not ship a flag that raises on
import.

### B4. `design.place-symbol` writes the design file immediately, so "MCP edits keep the Apply policy" is false
**Affected scope** §4 last bullet, §5 last bullet, §3 bullet 4 ("the same ghost policy").
**Evidence** `agent_core._place_symbol` → `view_commands.apply(...)` (`agent_core.py:401-426`);
its own docstring: "applies immediately and is undoable". Verified on a copy of
`samples/rc_led` with `auto_apply_small=False`: `rc_led.kicad_sch` mtime changed, `.bak`
written, `R2` added, result `{"ok": true, "applied" implied by note}`.
**Why it blocks** the trust story in §4/§5 is what a reviewer signs off on. One of 17 tools
writes through, and it is the tool an external harness reaches for first (placing parts). An
MCP client therefore has a write path with no human in the loop, exactly what §4 claims does not
exist.
**What must be pinned** one of: exclude `place-symbol` from the MCP surface (16 tools, and say
why), route it through the ghost queue like the `model.*` ops, or state in §4 and §5 that this
single tool writes through, that undo covers it, and that MCP clients are trusted with it.

---

## Majors

### M1. The 4 000-char cap produces invalid JSON, and `isError` stays false
**Affected scope** §3 "Results are capped like the agent path (4 000 chars)", §5 bullet 2.
**Evidence** measured `model.list-items` on the samples: `rc_led` 3 907 chars (93 chars of
headroom), `rc_led_zone` **15 467 chars** → sliced to 4 000 mid-object. Verified over stdio:
`{"ok": false, "error": "bad points"}` comes back with `"isError": false`, so only the payload
tells a client that anything failed.
**Why it matters** any harness that parses the text (all of them) gets a JSON error instead of a
result for the most common read tool on a real board, and the "same ceiling the agent has" is a
known-bad behaviour being promoted to a protocol contract.
**What must be pinned** cap by *shape*, not bytes: drop `items` bodies past N rows, keep
`counts`, add `{"truncated": true, "shown": N, "total": M}`; keep the result valid JSON. Say
whether failure is signalled by `ok:false` or `isError` (currently: `ok:false` inside text,
`isError:false`).

### M2. The generated schemas are weaker than the agent schemas (bounds, descriptions, `additionalProperties`, `required`)
**Affected scope** §3 bullet 3, acceptance criterion 1 ("tools/list returns all 17 tools with schemas").
**Evidence** diff of `tool_schemas()` vs the fastmcp `inputSchema` for all 17 (built as in B2):
`points` loses `minItems: 2` / `maxItems: 64` (add-track, add-wire), `at` loses
`minItems/maxItems: 2` (add-via, add-label, add-power, place-symbol, move-track-endpoint `to`),
`ids` loses `minItems: 1` / `maxItems: 64` (4 tools), `text`/`segment` lose `maxLength: 128`,
`name` loses `maxLength: 64`, `file`/`board` lose their descriptions, and `run.kicad_*`'s
`required: []` becomes absent. Bare `list[float]` cannot carry `min_length`; `str` cannot carry
`maxLength`; `Literal` covers `enum` correctly.
With `create_model` the defaults are worse: pydantic's default is `extra='ignore'`, so unknown
args are **silently dropped** (verified) instead of rejected via `model_edit_request`, its schema
has no `additionalProperties: false` (verified), and an optional field becomes
`anyOf: [{"type":"string"},{"type":"null"}]` rather than `type: string`.
**Why it matters** the model is the caller. A one-vertex `points` list is advertised as legal,
then bounced by `_model_points` after a round trip; the ids cap and text caps are invisible.
**What must be pinned** `Annotated[list[float], Field(min_length=2, max_length=2)]`,
`Annotated[list[str], Field(min_length=1, max_length=64)]`,
`Annotated[str, Field(max_length=128)]` per rule, `Field(description=...)` for `file`/`board`,
`required: []` normalised, and `ConfigDict(extra="forbid")` if `create_model` is used at all.

### M3. `auto_apply_small` has no source in a bare process — the implementer must invent the ghost policy
**Affected scope** §3 bullet 4 ("the same ghost policy").
**Evidence** the flag is a **chat-request field**, not a setting: `netloom.py:3654`
`auto_apply = bool(row.get("auto_apply"))` → `_agent_worker(...)` → `run_agent(auto_apply_small=…)`.
`settings_store.py` has no such key (`agent()`/`public()` expose backend, harness, model,
base_url, key only). `agent_core.execute_tool` defaults it to `False`.
**Why it matters** "the same ghost policy" is two different behaviours depending on a value the
MCP server has no way to learn; the two outcomes (everything ghosted vs some edits applied
silently) are exactly what the user cares about.
**What must be pinned** `--auto-apply-small` (default **false**) documented in §3 and §5, and fix
`agent_core`'s docstring that calls it "the 'auto-apply small edits' setting".

### M4. "The same activity feed" is impossible across a process boundary
**Affected scope** §3 bullet 4, §5 bullet 4.
**Evidence** `activity.py` is a module-global (`_ROW`, `_VER`) published in-process by
`netloom._agent_worker` via `run_agent(on_activity=activity.publish)`; the SSE loop reads
`activity.signature()/latest()` in the viewer process (`view_api_v1.py:299-331`). A separate
stdio process publishing there writes into its own memory; the viewer never sees it.
`.netloom-activity.jsonl` is not a substitute and the repo has already ruled it out: `read_runs`
consumes it (`netloom.py:693-724`) and a prior accepted review says writing tool calls into it
"corrupts two views" (`docs/designs/goldfish-agent-activity/readiness.md:126`,
`docs/designs/agent-activity.md:65`).
**Why it matters** the sentence claims parity that does not exist, and the obvious workaround
corrupts the RUNS tab and file attribution.
**What must be pinned** remove the claim, or define the cross-process channel (a per-project
file the viewer tails, its shape, its rotation) and state that `.netloom-activity.jsonl` is off
limits.

### M5. Attribution ends at `actor: "external"` and the ledger loses the writer
**Affected scope** §3 bullet 4 ("the same activity feed"), §5 bullet 4 (MCP clients trusted like the launcher).
**Evidence** `view_commands.apply(kind, path, project, commands, actor=None)` exists and uses
`actor` as the ledger session (`view_commands.py:174-197`), but `agent_core._place_symbol` calls
it without one (`agent_core.py:421-422`). MCP writes get no `_WRITERS` entry, so
`change_actor` falls through to `_activity_actor(root) or {"actor": "external"}`
(`view_api_v1.py:260-273`); `ghost_add` stores no actor at all (`netloom.py:2145-2158`), so two
agents' pending ghosts are indistinguishable on the Apply card.
**What must be pinned** `--actor` (default `mcp:<client-name>`), a new `actor=` kwarg on
`execute_tool` threaded to `_place_symbol`/`view_commands.apply`, and an `actor` field on ghost
entries.

### M6. No lock anywhere: two servers lose each other's ghosts and each other's edits
**Affected scope** §3 bullet 5 ("One server instance = one project (a harness that switches board spawns again)") — the design *creates* multi-process access.
**Evidence** `ghost_add` = `read_ghosts()` → append → `_write_ghosts()` with no lock
(`netloom.py:2131-2158`); `_write_ghosts` is atomic-replace but read-modify-write still loses
concurrent entries. `model_edit_apply` loads the whole board, mutates, rewrites the file
(`netloom.py:2010-2028`) with no lock; two agents on one board = silent lost update, no error
either side.
**Why it matters** this is the failure mode that looks like a bug in the agent, half an hour
later, on a board that passed DRC.
**What must be pinned** one advisory lock per project (`fcntl.flock` on
`PROJECT/.netloom-workflow/lock` or similar) held for ghost add/resolve and for apply, plus a
documented "busy" error string. If a simpler rule is chosen ("one writer at a time, server takes
the lock at startup, refuses a second"), say so explicitly.

### M7. Two error channels; only `ValueError`/`OSError` become `{"ok": false}`
**Affected scope** §3 "Errors: a tool that raises returns `{"ok": false, …}`, never kills the server", acceptance criterion 2.
**Evidence** `execute_tool` catches `(ValueError, OSError)` only (`agent_core.py:329`).
`_run_check` uses `subprocess.run(..., timeout=AGENT_RUN_TIMEOUT)` (300 s) whose `TimeoutExpired`
is **not** an `OSError` (verified) → it escapes and fastmcp turns it into a JSON-RPC error
(client sees `ToolError: Error calling tool 'boom': Command 'kicad-cli' timed out after 300
seconds`), while a validation error returns text with `isError: false`. The server survives in
both cases (verified), but the doc's contract ("a tool that raises returns ok:false") describes
neither.
**What must be pinned** catch `Exception` inside the tool wrapper (not in `execute_tool`), map it
to `{"ok": false, "error": …}`; state that `ok:false` is the error signal; note that a 300 s
DRC/ERC/SPICE call can exceed a client's default timeout (M9/nit).

### M8. Every destructive MCP edit parks in a queue nobody can apply (headless limbo)
**Affected scope** §3 bullet 4, §4 "MCP edits keep the Apply policy", §5 bullet 4.
**Evidence** apply is only `POST /agent-ghost` on a *running viewer*
(`netloom.py:3604`, `3677`; cards from `GET /agent-ghosts`, `3670`), and the port comes from
`~/.netloom/last-port` (`netloom_presence.py:44-48`) — one machine-wide file, not necessarily the
viewer showing this project. A harness that spawns the server headless gets
`{"ok": true, "applied": false, "pending": "<id>"}` for every `delete-items` /
`move-track-endpoint` / multi-item move, and nothing ever happens.
**Why it matters** an external agent would report "deleted the track" to its user when the board
is unchanged. That is the worst possible outcome for a tool contract.
**What must be pinned** either refuse destructive ops when no viewer is reachable for that
project (probe `~/.netloom/last-port`, `GET /api/v1/status`, fail with a clear error), or return
`{"ok": true, "applied": false, "requires": "viewer Apply", "pending": id}` **and** say in §3
that the harness must surface that to its user. Pick one; do not leave it to the implementer.

### M9. No file-change list, no test plan, no dependency pins
**Affected scope** whole document (§3 names exactly one new file).
**Evidence** `serve_via_mcp` appears nowhere in the code (`grep` finds only this doc): enabling
it needs `settings_store` (`write()` validation + `public()` + a settings-page control),
`agent_deep._tools`, `requirements-deepagents.txt`, and the viewer's settings UI. The doc names
none of them, and its only verification is four acceptance bullets with no unit-test surface
(the schema mapping, `activity_of`, the name map are all pure and testable).
**Why it matters** the standard requires a proposed architecture; an implementer cannot tell
whether they are done or whether they just broke the settings page.
**What must be pinned** a "changes" table (file → change), plus tests: 17 tools listed with
`additionalProperties:false`; one flat call per arg type against `samples/rc_led`; a raising tool
returns `ok:false` and the server still answers the next request; `tools/list` on both
interpreters (fastmcp 3.2.0 and 4.1.4).

### M10. Dotted tool names are legal MCP but poisoned for the DeepAgent path the doc itself proposes
**Affected scope** §3 bullet 2 ("The flattening to `model_pcb_add-track` stays a *provider* concern (DeepSeek), not an MCP one").
**Evidence** dots are allowed by SEP-986 (`mcp/shared/tool_name_validation.py`: warning only, not
an error) and Hermes rewrites to `mcp_netloom_model_pcb_add_track`, so MCP clients are fine.
But `serve_via_mcp` feeds the *same* names to `ChatOpenAI` → DeepSeek in-process, and the repo
already documents that constraint and the flattening workaround
(`agent_core.py:639-641`, mirrored in `agent_deep._tools`). The MCP server becomes the source of
tool names for that path, so "provider concern" is no longer separable.
**What must be pinned** either the server exposes dotted names and `serve_via_mcp` must apply the
flat↔real map on load (`agent_deep` already has the code), or the server exposes flat names with
dotted aliases. State which, and add the flat-name assertion to the parity acceptance test.

### M11. The spec pins neither interpreter nor `fastmcp` version, and there are two majors in play
**Affected scope** §3 header ("system python — `mcp` + `fastmcp` are there"), §5 bullet 3, all CLI examples.
**Evidence** `python3` → fastmcp **3.2.0** / mcp 1.26.0; `.venv-deepagents` → fastmcp **4.1.4** /
mcp 2.3.0. The doc's own `claude mcp add … python3` and `command: python3` lines select 3.2.0,
while `serve_via_mcp` (B3) can only run from the venv. I verified one recipe works on both, but
that is a fact to pin, not a fact to assume — `mcp` 2.x already renamed `inputSchema` →
`input_schema` (deprecation warning observed).
**What must be pinned** an explicit interpreter per use (server: system `python3`, pinned
`fastmcp==3.2.0` + `mcp==1.26.0` in a requirements file; parity switch: the venv per B3) and a
smoke test that runs the handshake under both.

---

## Nits

### N1. `--project` defaulting to cwd with no validation aims the server at the wrong board
`_resolve_file` falls back to `ev.model_edit_default`, which `os.walk`s the whole project root for
the newest `*.kicad_pcb` (`netloom.py:1936-1960`). Started from `$HOME`, the server edits the
newest board anywhere under the home directory. Pin: require `--project` or `NETLOOM_MCP_PROJECT`,
`os.path.realpath` it, fail at startup (not per call) if it is not a directory containing a
design file. Evidence that failure is currently per call: `execute_tool` on 4 of 8 samples
returns `{"ok": false, "error": "no pcb design file in project"}`.

### N2. Banner + PyPI update check triple startup and add a network dependency
Measured handshake latency over stdio: **1.37 s** default vs **0.46 s** with
`FASTMCP_CHECK_FOR_UPDATES=false FASTMCP_SHOW_SERVER_BANNER=false`. The banner goes to stderr
(stdout stays clean JSON-RPC — verified), but the update check reaches out on every spawn.
Pin `mcp.run(show_banner=False)` plus `FASTMCP_CHECK_FOR_UPDATES=false`, and correct §5's "~0.5 s"
(§5 bullet 1 says 0.5 s per spawn; that is the no-check number).

### N3. The documented client wiring omits the two settings that make it work in practice
- Hermes' native client filters the subprocess environment to `PATH/HOME/USER/LANG/LC_ALL/TERM/SHELL/TMPDIR/XDG_*`, so `NETLOOM_MCP_PROJECT` never arrives unless declared under `env:` — the `args`-only snippet is right, the env fallback in §3 is dead for that client.
- Hermes' default per-tool-call timeout is **120 s**, below `AGENT_RUN_TIMEOUT = 300`
  (`agent_core.py:48`). Add `timeout: 300` to the snippet or DRC/ERC/SPICE die client-side.
Source: `native-mcp` skill (this profile), Configuration Reference + Environment Variable Filtering.

### N4. `design.run-spice` is the only tool with no `required` key
`agent_core.py:158-169` omits `required` entirely while every other tool has it; generated
schemas inherit the inconsistency (`required` absent vs `[]`). Normalise to `[]` when mapping.
(Folded here rather than into M2 because it changes nothing functionally.)

---

## What the doc must add before an implementer can start

1. The tool-construction recipe (B1/B2) — the exact wrapper, verbatim.
2. The interpreter/SDK matrix (B3/M11) and a requirements line with pins.
3. The `place-symbol` decision (B4).
4. The ghost policy value and the headless/no-viewer behaviour (M3/M8).
5. The result-shaping rule (`ok`/`isError`/truncation, M1).
6. The ownership rules: actor, lock, ghost ownership (M5/M6).
7. A file-change list and the four tests (M9).

Verified-good, so it needs no change: 17 tools exist and match the doc's count; `model.list-items`
over stdio returns real counts (3 907 chars on `samples/rc_led`); a rejected arg comes back as
`ok:false` without killing the server; `netloom` imports clean in a bare process (0.09 s, no
threads, no ports, no KiCad libs) so stdio startup needs no viewer; `_model_file`/`project_board`
reject traversal, so `--project` is the only path-trust gap.

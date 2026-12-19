# Every agent tool as an MCP server (design)

Status: review-resolved + shipped (server); the DeepAgent-over-MCP switch is dropped — see 4b.

## 1. The Problem

The 17 tools live inside the viewer (`agent_core.tool_schemas()` +
`execute_tool`). Only the in-app agent can use them. An external harness —
Hermes, Claude Code, anything MCP-aware — cannot see the board at all; it
falls back to writing Python scripts (exactly the mess `add_led4_*.py` shows).

## 2. Options

- **A. HTTP passthrough**: document `/api/v1/pcb` + `/commands` and let the
  harness curl it. No discovery, no schemas, each harness re-invents the
  mapping. Rejected.
- **B. MCP server over stdio** (chosen): one process per harness session,
  the standard `tools/list` + `tools/call` surface, no network port, no
  auth model beyond "you spawned it".
- **C. Also serve SSE/HTTP**: a port for remote harnesses. Not now — the
  viewer already binds 127.0.0.1 and a stdio server is strictly safer; add
  HTTP when a harness cannot spawn processes.

## 3. Design

### `scripts/netloom/mcp_server.py` (system python — `mcp` + `fastmcp` are there)

- `FastMCP("netloom")`, one tool per `agent_core.tool_schemas()` entry.
- Names: the real dotted names (`model.pcb.add-track`). The flattening to
  `model_pcb_add-track` stays a *provider* concern (DeepSeek), not an MCP one.
- Args: pydantic models generated from our JSON schema (number → float,
  enum → Literal, point → list[float], points → list[list[float]], ids →
  list[str]), so `tools/list` carries real schemas.
- Every call: `agent_core.execute_tool(project, name, args)` — the same
  validation and the same ghost policy. NOT the same activity feed: activity
  is a module global in the viewer process (review M4), so an MCP call is
  invisible to the activity strip. The harness sees the tool result instead.
- `agent.ghosts {action: list|apply|dismiss, id|'*'}` — a headless client has
  no Apply card (review M8). Apply replays through `ghost_resolve` →
  `model_edit_apply`, i.e. the UI's Apply button, undo ledger included.
- Writes take a cross-process `flock` on `.netloom.lock` in `execute_tool`
  (review M6): the viewer and every MCP server are separate PIDs and can
  interleave board write-backs. Since the 2026-11 audit the lock lives in
  `edit_session.project_lock` (re-entrant per thread) and browser edits take
  it too (`/api/v1/{sch,pcb}/commands`, refill, `model_edit_apply`, the ghost
  queue); read-only tools and the kicad-cli checks run outside it, so a 300 s
  check no longer blocks an edit.
- Project: `--project` arg or `NETLOOM_MCP_PROJECT` env, default cwd. One server
  instance = one project (a harness that switches board spawns again).
- Errors: a tool that raises returns `{"ok": false, "error": …}`, never kills
  the server. Results are capped like the agent path (4 000 chars).

### External wiring (documented, not automated)

```sh
# Claude Code
claude mcp add netloom -- python3 /path/scripts/netloom/mcp_server.py --project /path/to/project
# Hermes (config.yaml)
mcp_servers:
  netloom:
    command: python3
    args: ["/path/scripts/netloom/mcp_server.py", "--project", "/path/to/project"]
```

### DeepAgent using MCP — NOT shipped (measured reason)

`langchain-mcp-adapters 0.3.2` cannot run against the `mcp 2.3.0` that
`fastmcp 4.1.4` installs in the venv (`ImportError: RequestContext` from
`mcp.shared.context`). Beyond that: the DeepAgent already calls the identical
functions in-process through the same `execute_tool`, so an MCP hop would add
an async subprocess, an event-loop bridge and a second failure surface for
zero capability gain. The MCP server is the *external* face; internal agents
stay in-process. Revisit only if a harness genuinely needs the round trip.

## 4. Non-goals

- HTTP/SSE transport, auth, multi-project servers.
- Exposing the viewer's UI endpoints (files, renders, chat) over MCP.
- Write-through without ghosts: MCP edits keep the Apply policy.

### 4b. Two honest exceptions (review B4, M3)

- The server's apply mode is chosen on the command line: `--apply-mode
  review|small|all`. `review` (the default) stages every edit tool call as a
  ghost; `small` (also `--auto-apply-small` alone) applies small edits and
  stages the rest; `all` applies every validated edit directly, attributed to
  the agent with one undo entry each, except edits to locked PCB footprints,
  which are staged. If both flags are given, `--apply-mode` wins. Without a
  flag, headless sessions never auto-apply. The viewer's Claude Code harness
  passes the chat's mode and always adds `--no-apply`, so ghosts left in `all`
  mode are resolved by the user in the viewer.
- Two tools write immediately regardless: `design.place-symbol` (it needs
  library resolution + reference allocation before it can stage) and
  `design.import-part` (library files, not the board: `local-parts/`,
  `sym-lib-table`, `fp-lib-table`). Everything that touches the board still
  stages a ghost, and `agent.ghosts` is how a headless client applies it.

## 5. Risks

- A harness spawning many short-lived servers pays ~0.46 s startup each
  (measured; the FastMCP banner and update check are off).
- Tool results are capped (4 000 chars); a huge `list-items` is truncated —
  the same ceiling the agent has.
- `fastmcp` 3.x is young; the server is 120 lines around `add_tool`/`run`, so
  a version break is contained.
- An external harness can place parts and stage edits; that is the point, but
  it means MCP clients are trusted like the local launcher.

## 5b. Review outcome (goldfish-mcp-server/readiness.md)

4 blockers / 11 majors raised. Where each landed:

- B1 `Tool(parameters=…)` registers but calls fail — hit during implementation,
  the server uses `FunctionTool`; the in-memory client test would have caught it.
- B2 `**kwargs` rejected by fastmcp — that is exactly why `FunctionTool(parameters=…)`
  (explicit schema, handler with `**kwargs`) is the shape here.
- B3 `serve_via_mcp` cannot import in the deepagents venv — dropped, see 4b/§3.
- B4 place-symbol writes immediately — documented above, not "fixed": the tool
  cannot stage what it has to resolve first.
- M1 mid-JSON truncation — shipped as a structural refusal, with a test.
- M2 schema loss — does not apply: `parameters` is passed through verbatim from
  `tool_schemas()`, so min/max/descriptions/additionalProperties survive.
  (The spec's pydantic-generation sketch was dropped for this reason.)
- M7 timeout → JSON-RPC error — does not apply: `_call` catches `Exception`,
  `subprocess.TimeoutExpired` included.
- M3/M5/M6/M8 — fixed above (`auto_apply_small` off, `agent.ghosts`, flock).
- M10 dotted names — kept; the DeepSeek flattening is a provider concern and the
  MCP surface is not on that path any more.
- M11 interpreter pin — the Hermes entry now names anaconda's python3 (fastmcp
  3.2.0); `requirements-mcp.txt` pins the SDK.

## 6. Acceptance

- `tools/list` returns all 17 tools with schemas; a raw `mcp` client can call
  `model.list-items` and get the real counts.
- A raising tool returns `isError`/`ok:false`, the server keeps serving.
- `python3 scripts/netloom/mcp_server.py --project samples/rc_led` starts and
  answers a stdio handshake.
- With `serve_via_mcp=true` the DeepAgent answers a read-only question from
  MCP-loaded tools; with false it is unchanged.

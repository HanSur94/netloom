# Live agent activity in the editor (design)

Status: review-resolved (goldfish-agent-activity/readiness.md).

## 1. The Problem

The in-app agent edits through tools (`agent_core.run_agent` ->
`execute_tool`), but a tool call is invisible until the file changes: the
canvas just re-renders a new revision. The user sees a diff toast after the
fact (`ctx.agentChange`) and nothing during the turn — no idea what is being
read, where the agent is working, or which items it is about to touch.

Pen.dev shows the agent's cursor and highlights what it manipulates. This is
the same idea, sized to what the data actually supports: every tool call has
a name, arguments with coordinates/uuids, and a result.

## 2. What the data supports

> Corrected by the readiness review: tools are `model.<kind>.<op>` and args
> are `ids`/`points`/`at`/`to`/`segment` (not `uuids`/`points` as first drafted),
> and most edits land in `.netloom-ghosts.json` (Apply cards) rather than writing
> the file. So the strip is the primary signal; the ring marks the point a
> call names; the glow marks the ids it names — it is NOT "before the file
> changes", because the file often does not change until the user applies.

| Tool | Coordinates | Items |
|---|---|---|
| `model_items` / read tools | none | none (whole board) |
| `model_edit` with `add-track`/`add-via` | first point | new items (uids unknown yet) |
| `model_edit` with `move-items`/`delete-items` | none | uuids in the args |
| `model_edit` with `move-track-endpoint` | the `to` point | the segment uuid |
| run tools (DRC/fab) | none | none |

So: a point marker where the call has a point, an item glow where it names
uuids, and a status strip always.

## 3. Options

- **A. Replay the agent's edits as animation after the turn**: the ghost diff
  already exists. Cheap, but it is not "live" and does not answer "what is it
  doing now".
- **B. Stream raw tool JSON into the chat**: exists today (`→ tool args` lines
  in the transcript). Text only, no canvas.
- **C. Live activity event per tool call → strip + marker + glow** (chosen):
  one SSE event, three renderings, all reusing existing pieces (`flash()`
  for the glow, `#st-*` styling for the strip, canvas drawing for the ring).

## 4. Design

### Server (`netloom.py`, `agent_core.py`)

1. `agent_core.activity_of(name, arguments)` derives `{tool, label, at?, ids?}`
   from the REAL contract, and `run_agent(..., on_activity=callable)` calls it
   once per tool call before `execute_tool`:
   - `label`: `"reading the board"`, `"moving 2 items"`, `"adding a track"`,
     `"running DRC"` — derived from the tool name and op.
   - `at`: first point of `add-track`/`add-via`/`move-track-endpoint` args.
   - `uuids`: as listed by `move-items`/`delete-items`, or the segment uuid.
   Pure derivation lives in `agent_core.activity_of(name, arguments)` so it
   is unit-testable without a server.
2. The feed lives in its own module `scripts/netloom/activity.py` (deque of one
   row + a version counter) because `view_api_v1` cannot import `netloom`.
   `netloom._agent_worker` passes `activity.publish` and calls
   `activity.clear_row()` in a `finally`, which flags the row `idle`.
   `.netloom-activity.jsonl` is NOT touched: `read_runs` and `_activity_actor`
   already consume it with a different shape (review finding).
3. The SSE loop (`/api/v1/events`) compares `activity.signature()` and emits
   `event: activity` with the newest row on change (idle row included).
4. Nothing new is exposed to unauthenticated callers: the endpoint is the
   same localhost SSE stream as presence.

### Client

- `client.ts`: `subscribe({onActivity})` registers
  `es.addEventListener("activity", …)` with `{tool, label, at, ids, idle}`.
- `shell.ts`: routes the event to the active workspace and to a small
  `#agent-strip` (pulsing dot + label, `pointer-events: none`, hidden 2 s
  after an idle event).
- Both editors gain `markActivity({at, ids, idle})` -> `flash(ids)` (the
  existing pulse) and the pcb editor parks `state.agent = {at, ts}`.
- Renderer: a static ring (6 px + halo) at `at`, drawn while the row is live;
  cleared by the idle row or the 12 s strip timeout. No animation loop: the
  renderer only repaints when a flash or a doc change asks it to (the
  readiness review showed a ts-based fade would freeze).

## 5. Non-goals

- A moving mouse path between points (no per-pixel data exists; the agent's
  tools are instantaneous).
- Streaming the LLM's tokens into the canvas.
- Activity for *external* edits (another tab, the CLI): those stay the
  existing `agentChange` toast.
- Persisting a replayable activity timeline in the UI (the JSONL keeps it for
  the runs view).

## 6. Risks

- Event storms: one event per tool call, capped deque, and the SSE loop
  coalesces to the newest — worst case one redraw per call.
- Stale marker: cleared by the idle event and by any local interaction
  (`select`, key press) so it never looks like a collaborator cursor.
- WebSocket/SSE drops: EventSource reconnects; the next event repaints.
- The strip must not steal focus: `pointer-events: none`, no tab stop.

## 7. Acceptance

- Send "move R1 by 2 mm" in agent mode: the strip shows `moving …`, R1
  pulses, a ring appears at the target before the file changes, and both
  clear after the turn.
- A read-only turn (`model_items`) shows only the strip, no ring, no glow.
- `activity_of()` is unit-tested for the real names (`model.pcb.add-track`,
  `add-via`, `move-track-endpoint`, `move-items`, `delete-items`,
  `model.list-items`, `run.drc`, unknown) and the SSE stream is tested to
  carry the row (7 + 1 tests).
- After the turn: no glow and no ring remain; the editor accepts input.
- Existing suites stay green.

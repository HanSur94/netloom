# Implementation readiness — docs/designs/agent-activity.md

Persona: egm-implementation-readiness, Mode REVIEW. Read-only apart from this file.
Target: docs/designs/agent-activity.md (105 lines).
Code state at review: HEAD bf34669 (not 7589b92 as briefed; one commit ahead) and the
working tree is NOT clean — `scripts/netloom/netloom.py`, `view_api_v1.py`,
`agent_core.py`, `tests/test_view_api_v1.py` were all being written while I read
(mtimes 20:30–20:32). `_agent_worker` moved 1475 → 1485 mid-review. Line numbers
below are as read; every finding is anchored to a symbol so drift does not
invalidate it. Nothing from this spec is implemented yet (no `on_activity`,
`activity_of`, `markActivity` or `#agent-strip` anywhere).

Verdict: the idea fits the codebase, but the spec is not executable as written.
Its central data table names tools and argument keys that do not exist, and its
acceptance test is unreachable under the default edit policy.

---

## Blocker

### B1. The "what the data supports" table and the unit test use tool names and arg keys that don't exist

**Evidence**
- `agent_core.py:62-85` — agent tool names are `model.<kind>.<op>` (`tool_name`,
  `edit_tool_map`, `parse_tool_name`). There is no tool called `model_edit`; the
  op is part of the *name*, not an `arguments.op` key.
- `agent_core.py:241-249` — `execute_tool` dispatches on `name` ("model.list-items",
  `RUN_TOOL_MAP`, then `edit_tool_map()[name]`).
- `netloom.py:1703-1732` — `MODEL_EDIT_OPS` arg names: `move-items`/`delete-items`
  take **`ids`** (1705, 1711, 1719, 1723), never `uuids`; `add-track` takes
  **`points`** (array, 1712-1713), no `at`; only `add-via`/`add-label`/`add-power`
  take `at` (1714, 1727, 1728); `move-track-endpoint` takes `segment`, `end`, `to`
  (1707-1710).

**Why it blocks**
`activity_of(name, arguments)` as specified (`activity_of("model_edit", {...})`,
spec §4.1 and acceptance §7) receives a shape that never reaches the agent loop.
An implementer following the spec literally produces a function that returns
"unknown tool" for 100% of live calls, and a unit test that passes against a
fiction. Same for `uuids`: the label/glow wiring would read `args["uuids"]`,
which is always absent, so nothing ever glows.

**What must be pinned**
Exact signature and per-op arg map, spelled out in the spec:
`activity_of(name, arguments) -> {tool, label, at?, ids?}` where
`name` is `model.<kind>.<op>` parsed with `parse_tool_name` (agent_core.py:67-74),
plus the key table: `add-track`→`at = points[0]`; `add-via`/`add-label`/`add-power`
→`at = at`; `move-track-endpoint`→`at = to`, `ids = [segment]`;
`move-items`/`rotate-items`/`delete-items`→`ids = ids`; `model.list-items`,
`run.*`→label only. Also state that the payload field is `ids` (uuids as values),
not `uuids`, or map it explicitly.

### B2. No file change exists for most of the ops the spec wants to visualise; acceptance #1 cannot be verified

**Evidence**
- `netloom.py:2014-2043` `classify_request`: `delete-items` → gates (2026);
  `move-track-endpoint` → gates (2028); bulk/unknown `move-items` → gates (2039-2041).
- `agent_core.py:301-309` `_edit`: only when `not destructive and auto_apply_small`
  does it call `model_edit_apply` / write the file; otherwise `ghost_add` — nothing
  is persisted, the edit waits for the Apply card (`.netloom-ghosts.json`).

**Why it blocks**
The spec's whole framing is "before the file changes" (§4.1, §7) and "the canvas
just re-renders a new revision". For delete, endpoint rewire, and bulk move there
is never a file change in that turn; for a single move there is one only when
"auto-apply small edits" is on. Acceptance §7 ("Send 'move R1 by 2 mm' … a ring
appears at the target before the file changes") therefore fails in the default
configuration, and no acceptance step says which configuration it assumes. The
ghost path — the default outcome of the agent's edit tools — is absent from the
entire design, so the implementer must invent whether the ring marks the proposed
target or the applied edit, and what clears it if the user Dismisses.

**What must be pinned**
State which path the ring describes (proposed target, drawn even for a gated ghost),
and rewrite acceptance #1 to name the settings (`auto_apply` on for the file-change
variant; a second case: auto-apply off → ghost card appears, ring at the proposed
target, no `doc-changed`). Add a non-goal or a rule for "ring while the ghost is
still pending".

---

## Major

### M1. The SSE loop cannot deliver "ring before the file changes" in the order the spec implies

**Evidence** `view_api_v1.py:294-337`: `stream_events` sleeps `EVENT_POLL_S = 0.5`
(66) and each tick first diffs the snapshot and emits `doc-changed` (309-317),
then chat (322-325), then presence (326-331). Activity would be appended into that
same ordered body.

**Why it blocks (Major)**
A small auto-applied edit writes the file microseconds after the pre-call
callback, so activity and the mtime change are visible in the *same* tick. Where
the new `_sse(..., "activity", ...)` is placed decides whether the client sees the
ring before or after the reload; placing it after the doc-changed scan (the
natural spot, next to presence) guarantees "after". The spec says "before the file
changes" as if the transport were ordered, which it is not.

**What must be pinned**
Emit `activity` before the doc-changed scan in the loop body, and send a monotonic
`seq` so the client can drop out-of-order frames. Restate the acceptance criterion
as "ring appears with or before the reload, and survives the reload" (the ring's
`at` is a world point, so a reload does not invalidate it; the glow needs the
reload).

### M2. No module owns the deque, and there is no change-detection seam for activity

**Evidence** `netloom.py:69` and `3208-3209` — `netloom` imports `view_api_v1`
and calls `view_api_v1.handle(...)`. So `view_api_v1` must not import `netloom`
at module scope. `view_api_v1.py:83,203,328` — the only "something changed"
mechanism today is `_STATE_VERSION` + `_bump()`, used for presence.

**Why it blocks (Major)**
Spec §4.2 says "a module deque (`_AGENT_ACTIVITY`)" without naming the module, and
§4.3 says "emits … whenever it changes" without saying how the loop learns that it
changed. Both are decisions the implementer would have to make, and the wrong one
(putting the deque in `netloom`, importing it from `view_api_v1`) is a circular
import at module load.

**What must be pinned**
Own the state in `view_api_v1` (module-level `_ACTIVITY` deque + `_activity_seq`),
expose `note_activity(entry)` that appends and bumps the seq; `netloom._agent_worker`
calls `view_api_v1.note_activity(...)` (that import already exists). Loop reads
`seq != seen_seq` and emits the newest entry only.

### M3. `.netloom-activity.jsonl` is an existing, consumed file — writing tool calls into it corrupts two views

**Evidence**
- `netloom.py:692-724` `read_runs`: every line becomes a Runs row; anything not in
  `known = {ts, tool, detail, exit, duration_s, label}` (700) is stuffed into
  `metrics` (720). New rows carry `tool`, no `exit`, no `duration_s` → a Runs table
  full of `model.pcb.move-items` entries with `exit: null` and
  `metrics: {actor, at, ids}`.
- `netloom.py:318-342` `read_activity` and `view_api_v1.py:245-258` `_activity_actor`
  parse the same file. `_activity_actor` reads `row.get("agent") or row.get("tool")`
  and `row.get("detail")` — the spec writes `actor`, not `agent`, so file-change
  attribution would start naming the tool (`model.pcb.add-track`) as the actor.
- Growth: `read_runs` does `fh.read()` on the whole file (696); nothing rotates it;
  today it holds one line per CLI run, the change makes it one line per tool call.

**Why it blocks (Major)**
Spec §4.2 explicitly says the file "already exists for run events; the same shape
plus the new fields". That is incorrect: it is already read by two views with a
different schema contract, and the new fields both pollute the Runs table and
change attribution strings in `doc-changed` toasts.

**What must be pinned**
Easiest correct option: a separate `.netloom-agent-activity.jsonl` (one file, zero
consumers to fix). If the shared file is kept despite that: extend `known`, add a
`kind` discriminator, filter `read_runs`/`read_activity` on it, rename the field to
`agent` for `_activity_actor` compatibility, and state a rotation cap (e.g. keep
last 500 lines, rewrite on append when over) — plus a line in Risks.

### M4. The event has no `file`, so multi-board routing is undefined

**Evidence** `pcbWorkspace.ts:431-432` — `onChanged` returns early unless
`ev.file === this.file`; the same filter exists in `schWorkspace`. `render.ts:538-549`
`flashBox` returns `null` for an unknown uuid and the flash loop silently `continue`s
(515-519). `agent_core.py:254-258` `_resolve_file` already computes the effective
file (defaults to the newest of the kind) — the data exists server-side.

**Why it blocks (Major)**
Spec §4.2's entry has `{ts, actor, tool, label, at?, uuids?}` and no file. In a
multi-board project the agent may edit `led2.kicad_pcb` while `rc_led.kicad_pcb` is
open: the strip would announce "moving 2 items", the glow would silently do nothing,
and the ring would point at coordinates on the wrong board. This is risk #6 in the
brief and it is not in the spec's Risks section.

**What must be pinned**
`file` in the payload, populated from `_resolve_file`/`arguments.file`; client rule
"ignore unless `file` equals the workspace's open file" (mirroring `onChanged`), and
the strip staying visible (it is board-agnostic).

### M5. The client seam does not exist and the file-change list is incomplete

**Evidence**
- `web/src/app/context.ts:39-63` `Workspace` has no `markActivity`; four
  implementations exist (`shell.ts:43`, keys `sch|pcb|3d|sim`).
- `web/src/api/client.ts:211-232` `subscribe` accepts onState/onChange/onPresence/
  onChat/onProject only — adding `onActivity` means a new `es.addEventListener` and
  a widened option type.
- `web/index.html:195-202` — the footer holds only `#st-cursor|zoom|info|hint|rev`;
  `#agent-strip` does **not** exist. CSS lives in `web/src/styles.css` (not mentioned
  anywhere in the spec).
- `#activity` already exists as the presence/change feed (`index.html:185`,
  `shell.ts:50` `PresenceLayer(..., $("#activity"), ...)`).

**Why it blocks (Major)**
Spec §4 names `client.ts`, `shell.ts`, `pcbWorkspace`/`schWorkspace`, "Renderer" —
but not `context.ts`, not `index.html`, not `styles.css`. Adding a *required*
`markActivity` to `Workspace` breaks `tsc` in `3d`/`sim`; leaving it off the
interface means shell's `this.ws[ev.kind]` call site is untyped and won't compile
under the project's settings. And "`#st-*` styling for the strip" (spec §3.C) is
the footer status bar, not an overlay — a different DOM location from the strip
described in §4.

**What must be pinned**
Exact edits: `context.ts` optional member
`markActivity?(a: { at?: Pt; ids: string[]; file: string }): void`; `client.ts`
`onActivity?: (a: AgentActivity) => void` plus the `AgentActivity` type; one new
element in `index.html` inside `<main class="stage-wrap">`; its rules in
`web/src/styles.css`; `shell.ts` broadcast to all workspaces (do **not** route to
"the active workspace" — the codebase's own pattern is broadcast-and-filter,
`shell.ts:346-348`), and `3d`/`sim` simply don't implement the optional method.

### M6. The ts-based fade contradicts the renderers' animation predicate

**Evidence** `pcb/render.ts:174` `return this.flashing()` (and 531-535: true only
while a `state.flash` entry is unexpired); `sch/render.ts:180,193-199` identical.
`canvasView.ts:2-3` documents the loop as "continuous while something animates,
e.g. agent change flashes".

**Why it blocks (Major)**
Spec §4 says "a fade based on `ts` (no animation loop; the next event redraws)".
With no loop, the ring is drawn once at whatever alpha the frame computes and then
stays frozen until an unrelated redraw (mouse move, selection) — it will neither
fade nor reliably disappear. The one thing that keeps frames coming is the
`flashing()` return, which the ring is not part of.

**What must be pinned**
Either (a) the ring joins the predicate — `flashing()` (and the sch equivalent)
also returns true while `state.agent` is unexpired, giving a free loop and a real
fade; or (b) drop the fade, draw the ring solid while `now - ts < N`, and clear
`state.agent` on the idle/TTL. Say which, in both `pcb/render.ts` and
`sch/render.ts` (the spec's singular "Renderer" hides that there are two view-state
types and two draw paths, `PcbViewState` render.ts:38 and `ViewState` sch/render.ts:26).

### M7. Turn-end and concurrency: the idle event has no reliable producer and no owner

**Evidence** `netloom.py:1485-1499` `_agent_worker` wraps `run_agent` in
`try/except`; `agent_core.py:377-390` returns normally only at the end of the loop,
and `chat_complete` raises `AgentError` (193, 214, 218) before any tool call.
`view_chat.py:91-93` starts one daemon thread per chat message — two sends = two
concurrent turns, both appending to the same deque.

**Why it blocks (Major)**
Spec §4.3 puts the idle event "when the turn ends" but names no owner and no failure
path. On an LLM error there is no tool call and no idle, so the strip stays up
forever (the client only hides "2 s after an idle event", §4 client). With two
turns, the newest-entry-wins deque interleaves labels and turn A's idle clears turn
B's strip. Neither case is in Risks.

**What must be pinned**
`try/finally` around `run_agent` in `_agent_worker` emitting the idle entry (with
`msg_id`), client ignores an idle whose `msg_id` ≠ the one it is showing, and the
strip's real dismiss rule is a client TTL from `ts` (the timestamp is already in the
payload — the server idle event is then an optimisation, not the contract). Also
state whether two concurrent agent turns are allowed at all; if not, reject the
second in `view_chat.send`.

### M8. `move-items` has no destination point, so "a ring appears at the target" for a move has no data

**Evidence** `netloom.py:1705-1706` — `move-items` args are `ids`, `dx`, `dy`
(relative). `add-track` is a polyline (`points`, 1712) whose first point is the
route's start, not where the work happens.

**Why it blocks (Major)**
Acceptance #1 asks for a ring "at the target" of a 2 mm move. Computing it needs the
item's current position — a read the spec never plans (`model_item_info` is only used
internally by `_edit`, agent_core.py:298). As written, the implementer either drops
the ring for moves (contradicting the table's "first point" row) or invents a
position lookup.

**What must be pinned**
Either "move/rotate → glow only, no ring" (cheapest, and honest), or specify the
pre-call read: `pattern from agent_core._edit` — `ev.model_item_info(kind, path, ids)`
is `{kind, layer}` only and has no coordinates, so a new reader (or `items()` filter
by uuid) is required. Name the function and the coordinate space (mm world).

---

## Nit

### N1. `model.list-items` does return coordinates
`pcb_model.py:699-723` `items()` emits segments (with endpoints), vias (`at`), pads,
zones, graphics, texts. The table's "read tools | none | none (whole board)" is a
wrong premise. Suppressing the ring on reads is fine as a *choice*, but say so.

### N2. `ts` format is unpinned and the readers assume a clock string
`netloom.py:291-315` `parse_ts` runs `strptime` over `TS_FORMATS`; an epoch float
becomes `"1730…"`, matches nothing, and yields sort key `0.0` (and prints raw in the
Runs table). Existing rows are written with `fmt_clock_ts()` (`run_tool_background`,
`append_activity` at 2430). Pin `ts` to that format if the shared file is kept.

### N3. The pre-call glow is redundant for add-* ops and cannot work
`pcbWorkspace.ts:434-438` already flashes `[...d.added, ...d.changed]` after the
reload, so new items flash via the existing diff path. Pre-call, a new item's uuid is
not in the scene: `flashBox` returns `null` (render.ts:538-549) while the entry sits
in `state.flash` for 3.5 s (`editor.flash`, pcb/editor.ts:220-224), keeping
`flashing()` true and the loop spinning with nothing drawn. Scope the glow to
existing ids; let the diff path own additions.

### N4. Naming collides with the existing activity feed
`#activity` is the presence/change list (`index.html:185`, `shell.ts:50`), the JSONL
is called activity, and `read_activity`/`read_runs` already own the word. The event
name `activity` + `onActivity` + `markActivity` will be read as that feed. Prefer
`agent-activity`/`#agent-strip` throughout (the DOM id is already the good one).

### N5. `run_agent`'s new kwarg must default to `None`
Existing callers: `netloom.py:1489` (kwargs), `tests/test_agent_core.py:208,253`
(positional project/text + kwargs). `tests/test_view_chat.py:80` monkeypatches
`_agent_worker` with `lambda *a`, so it tolerates the callback being built inside the
worker. Spec §4.1 shows `on_activity=callable` with no default — pin
`on_activity=None` and "no behaviour change when None", otherwise the two tests are
the only thing standing between the change and a `TypeError`.

### N6. `hello` is asserted as the first frame
`tests/test_view_api_v1.py:100,203` read the stream and assert the first event is
`hello`, then the next one is `doc-changed`/`presence`. If the activity frame is
emitted at connect time (replaying the newest entry, or a None→idle transition), both
tests fail. Pin: no activity frame until a call is recorded; or carry the latest
entry in the `hello` payload and keep the frame stream change-only.

### N7. Repo state and Risks section
The brief said "clean at 7589b92"; the tree is at bf34669 with four source files
dirty and unrelated work in flight (settings page). Fix the brief, not the spec, but
it means line references in this report will drift. Separately, §6 Risks omits three
things this review found: JSONL growth (M3), the `.netloom-ghosts.json` interaction (B2),
and concurrent turns (M7).

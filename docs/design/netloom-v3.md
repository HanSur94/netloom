# netloom v3 — UI spec

Companion to `netloom-v3.html` (standalone mock, fake data inlined, 6 state
variants via the MOCK switcher top-bar or `?state=idle|noproject|unknown|chat|zoomed`).
Builds on v2 (`netloom-v2.md`): all v2 elements, tokens and refresh behavior
carry over unchanged. This spec only defines what is new or different.
Lift markup + CSS + `render()` from the mock; delete the mock-only parts (§11).

## 1. Layout (fixed viewport, no page scroll at 1280×800+)

    ┌────────────────────────────────────────────────────────────────────────┐
    │ topbar: Netloom  [rc_led]   MOCK…  [EXPORT ▾]  ● live  :8766          │ 46 px
    ├──────────────┬──────────────────────────────────────┬──────────────────┤
    │ NOW card     │ PCB·3D pane     │ Schematic pane     │ CHAT (full       │
    │ + convergence│─────────────────┼────────────────────│  height, 300 px) │
    │ strip        │ Copper pane     │ SIM pane           │ transcript       │
    │  (sparklines)│ (layer tabs)    │ (analysis tabs)    │ + input          │
    │ stage ladder │─────────────────┴────────────────────┴──────────────────┤
    │ + timeline   │ ACTIVITY | RUNS | BOM  (tabbed panel, 218 px)           │
    └──────────────┴─────────────────────────────────────────────────────────┘
      left col 340 px          middle col 1fr                  right col 300 px

- **Chat gets its own column** (right, 300 px, full height) — it is the
  centerpiece; 300 px is iMessage-like and leaves the views readable.
- Views are a **2×2 grid**: PCB·3D and Schematic stay the top hero row;
  Copper and SIM fill the second row. Every pane is small → that is exactly
  what pan/zoom (§4) is for.
- ACTIVITY | RUNS | BOM share one tabbed panel in the middle column bottom
  (v2 activity panel, now tabbed).
- NOW card stays the most prominent element (30 px stage name, green pill).
  The convergence strip lives inside the NOW card under the pill.

## 2. Element → data source (extends the v2 table)

| Element | status.json | Notes |
|---|---|---|
| everything in the v2 table | unchanged | see `netloom-v2.md` §2 |
| NOW pill meta (freerouting) | `running[0].fr` = `{pass, score, unconn, viol}` | when present, meta shows `freerouting · pass 7 · score 94.2 · 2m 14s` instead of the pid |
| convergence strip | `conv` = `{score[], unconn[], drc[]}` (per route iteration) | 3 sparklines + latest value each; hidden when null |
| ladder per-stage duration | `stage_history[]` = `{n, name, dur}` | duration right-aligned per row |
| stage timeline bar | same | segments ∝ `dur`; current stage pulses accent; `null` dur = running slice (grows) |
| copper layer tabs | `layers[]` (discovered, from `pcb_info.py`) + badge `N Cu layers` | one tab per copper layer **in board order** (F.Cu, In1.Cu, …, B.Cu) + `Edge.Cuts` tab when available |
| copper pane image | `copper-<layer>.svg` served per layer | refresh + mtime like pcb/sch; header shows `rendered HH:MM:SS` |
| sim tabs | `sim.analyses[].kind` → `TRAN / AC / OP` tabs | one active analysis at a time |
| sim legend | `sim.analyses[i].series[]` (`name`, `unit`, `color` from a fixed trace palette) | click chip = toggle trace |
| sim measures | `sim.analyses[i].measures` (label/value pairs) | mono row under the plot |
| sim empty | `sim.analyses` empty → "No sim outputs — run spice_run.py --want-raw" | `sim.running` → `tran running …` in the header |
| BOM tab | `bom` = `{updated, lines, groups:[{refs, value, footprint, qty}]}` | header: `12 lines · 8 groups · updated 16:55` |
| RUNS tab | `runs[]` = `{ts, tool, label, exit, duration_s, detail, metrics}` | from `.netloom-activity.jsonl` |
| report peek | `events[i].report` (whitelisted `reports/*.json` summaries) | chevron on "Report written" rows |
| chat transcript | `chat.tail[]` = `{ts, role, text, id?}` (last 200 lines) | agent = left bubble, user = right bubble |
| message state dots | `chat.dispatch[id]` = `new\|dispatched\|answered` (mirrors `.netloom-inbox/*.json`) | dot on user messages only |
| agent working indicator | `running[]` non-empty | pulsing "agent working…" in the chat header |
| export menu | `export.groups[]` = `{label, items:[{file, size}]}` | topbar EXPORT ▾ |

## 3. status.json v3 shape (additions over v2)

```json
{
  "project": "rc_led", "port": 8766,
  "stage":   { "n": 3, "name": "Routing", "file_mtime": "16:56:40", "notes": "…" },
  "running": [ { "label": "Autorouting", "tool": "freerouting", "pid": 48211, "elapsed": 134,
                 "fr": { "pass": 7, "score": "94.2", "unconn": 0, "viol": 0 } } ],
  "events":  [ { "ts": "16:41:22", "kind": "Report written", "file": "rc_led-drc.json",
                 "report": { "violations": "0", "nets_checked": "42" } } ],
  "images":  { "pcb_mtime": "16:58:13", "sch_mtime": "16:55:04", "cu_mtime": "16:58:14" },

  "layers":  ["F.Cu", "B.Cu"],
  "bom":     { "updated": "16:55:10", "lines": 12,
               "groups": [ { "refs": "R1, R2", "value": "10k", "footprint": "R_0603", "qty": 2 } ] },
  "runs":    [ { "ts": "16:58:12", "tool": "freerouting", "label": "Autorouting",
                 "exit": null, "duration_s": 134, "detail": "…", "metrics": { } } ],
  "stage_history": [ { "n": 0, "name": "Setup", "ts": "16:02:11", "dur": 62 } ],
  "conv":    { "score": [55, 63, 71, 80, 86, 90, 94], "unconn": [7, 5, 4, 2, 1, 0, 0],
               "drc": [3, 2, 2, 1, 0, 0, 0] },
  "chat":    { "tail": [ { "ts": "16:57:30", "role": "user", "text": "…", "id": "9f2a1c" } ],
               "dispatch": { "9f2a1c": "answered" } },
  "export":  { "groups": [ { "label": "KiCad",
               "items": [ { "file": "rc_led.kicad_sch", "size": 12700 } ] } ] },
  "sim":     { "running": false,
               "analyses": [ { "kind": "tran", "points": 2000,
                               "x": { "name": "time", "unit": "s", "v": [ ] },
                               "series": [ { "name": "V(out)", "unit": "V", "y": [ ] } ],
                               "measures": { "V(out) p-p": "2.04 V" } } ] }
}
```

All new keys are optional/nullable — the page must render with v2-only data
(hidden panels, empty states). `null`/missing rules:

- `layers` missing → copper pane shows "no layers discovered", no tabs.
- `bom` null → BOM tab shows "no schematic — no BOM".
- `sim.analyses` empty → SIM pane empty state; `sim.running` → header indicator.
- `conv` null → strip hidden (no freerouting data yet).
- `chat.tail` missing → empty transcript, input still usable.

## 4. Pan & zoom — full interaction spec (all image panes + SIM plot)

State is **per pane**: `{z, tx, ty}`; `z ∈ [1, 8]`, `1 = fit`. The pane body
(`.zp`) is `overflow:hidden`; the content is moved with one transform
`translate(tx,ty) scale(z)`, `transform-origin: 0 0` (smooth on multi-MP
images — no re-layout, GPU-composited).

| Input | Behavior |
|---|---|
| wheel | zoom by `z *= exp(−Δy·k)` (k≈0.0016), clamped 1…8, **anchored at the cursor**: `tx' = px − (px − tx)·z2/z1` (same for ty), where `px/py` = cursor pos in pane coords |
| drag (pointer) | pan; `cursor: grab` → `grabbing` while dragging; pointer capture so drags survive leaving the pane |
| double-click | reset to fit (`z=1, tx=ty=0`) |
| `+` button | zoom ×1.4 anchored at pane center |
| `−` button | zoom ÷1.4 anchored at pane center |
| `fit` button | reset to fit |
| zoom badge | bottom-left, mono pill `180%`; visible only when `z > 1.005` |
| buttons | bottom-right: three 24×22 glass buttons `+ / − / fit` |
| clamping | pan is clamped so the content cannot leave the pane: `tx ∈ [W·(1−z), 0]`, `ty ∈ [H·(1−z), 0]` |
| new image arrives | if `z == 1` the pane re-fits (no jump); if the user had zoomed/panned, the transform is kept (compare before/after) |
| touch | `touch-action: none` on `.zp` so pointer events work on trackpads/tablets |
| keyboard | none (not needed) |

Implementation notes: one shared helper `pzInit(port)` attaches
wheel/pointer/dblclick/button handlers per port and owns that port's state;
the SIM pane's mover is an SVG `<g>` (`transform` attribute instead of
`style.transform`), everything else is identical.

## 5. Copper pane

- Header: `COPPER` + count badge (`2 Cu layers`), right: `rendered HH:MM:SS`.
- Sub-tab strip: one tab per **discovered** copper layer, in board order
  (`F.Cu`, `In1.Cu`, …, `B.Cu`), plus `Edge.Cuts` when served. Active tab =
  accent highlight. 2-layer board → 2 tabs; 4-layer → 4; nothing hardcoded.
- Data source: `pcb_info.py` already reports the layer list → `status.json.layers`.
- One SVG per layer (`copper-<layer>.svg`), refreshed on board save exactly
  like pcb.png/sch.svg. Per-layer SVGs are cheap; render them in one pass.
- The badge is a count, not decoration: implementers must not assume F/B.

## 6. Chat pane (centerpiece)

- Structure: header (`CHAT` + working indicator) · transcript (scrolls) ·
  input row (text + Send). Column is 300 px wide, full height.
- Bubbles: agent = left, glass surface, top-left corner 4 px; user = right,
  accent-tinted surface, top-right corner 4 px. Timestamps mono 10 px under
  each bubble; state dot left of the timestamp on user messages.
- State dots (driven by `chat.dispatch[id]`): `new` = hollow gray ring →
  `dispatched` = filled accent → `answered` = filled green.
- Auto-scroll: stick to bottom on new messages **only if** the user is at the
  bottom (≤40 px); if they scrolled up, show a `↓ new messages` pill (click =
  jump + clear). Scroll listener sets/clears the pill.
- Input: Enter or Send submits → `POST /send {text}` (8 KB cap server-side).
  Optimistic append with `new` dot; the next poll promotes the dot from
  `dispatch[]`. Disable input when no project.
- Working indicator: `running[]` non-empty → pulsing green dot + "agent
  working…" in the header.

## 7. RUNS tab · report peek · convergence · stage timeline

- **RUNS**: rows `HH:MM:SS · Label (tool) · exit badge · duration · ▸`.
  Badge: `pass` green (exit 0), `fail` red (exit ≠ 0), `run` pulsing green
  (no exit yet). Click row → detail row expands: `detail` string + metric
  chips from `metrics{}`. Newest first.
- **Report peek**: events whose `kind` is "Report written" (whitelist:
  `drc-*.json`, `erc.json`, `route.json`, `fab.json`) get a `▸/▾` chevron;
  clicking expands one inline row of key-number chips (e.g. `violations 0`,
  `nets 42`, `score 94.2`). Data comes pre-summarized in
  `events[i].report` — the page must not fetch report files.
- **Convergence strip**: three inline sparklines `score / unconn / drc`,
  one point per route iteration, latest value bold at the right. Flat gray
  strokes (no per-series colors). Placed inside the NOW card — visible
  exactly when routing matters. Hidden when `conv` is null.
- **Stage timeline**: horizontal bar under the ladder rows; segment width ∝
  per-stage `dur`; done segments muted green, current accent + slow pulse;
  label line `Setup 1m · Spec 1m · Place 3m · Routing …` (mono, ellipsis).
  A current stage with no `dur` yet renders as a small growing slice.

## 8. Export panel (topbar EXPORT ▾)

- Glass dropdown panel under the button; click-outside closes. Disabled
  (dimmed) when no project.
- Three groups, one row per artifact: mono filename · size · ↓ glyph.
  Row click → `GET /export?file=<name>` (server whitelists extensions inside
  the project dir; traversal → 400).
  - **KiCad**: `.kicad_sch`, `.kicad_pcb`, `.kicad_pro`, **Project ZIP**
    (all three; opens by double-click in KiCad).
  - **EasyEDA**: **EasyEDA ZIP** = KiCad files + `fab/` gerbers + drill + BOM CSV.
  - **LTspice**: all `*.cir` + newest `*.raw`.
- Footer hint line (from `export.note`): "EasyEDA Pro: File → Import → KiCad
  (project or gerbers). LTspice: open .cir / .raw directly."

## 9. SIM pane (LTspice-style)

- Look: dark plot area (`#0d1015`), thin 1.4 px colored traces, white-ish
  axes + ticks (mono 9 px), 10×6 grid at 7 % white, legend chips top-left of
  the measures row, crosshair (dashed) with mono readout top-right.
- Analysis tabs (`TRAN / AC / OP`) in a sub-tab strip under the pane header.
- Legend: chip per series with a color square; click toggles the trace
  (chip dims). Single-trace analyses render one chip.
- Crosshair: mousemove over the plot → dashed v/h hairlines + value readout
  `t 4.32 ms · V(out) 2.14 V` (AC: frequency in Hz/kHz on the x). Hidden on
  leave and outside the plot rect.
- Measures row (below the plot): `V(out) p-p 2.04 V · V(out) avg 1.61 V ·
  t rise 1.8 ms` — label muted, value bold, mono, single scroll-free line.
- Zoom/pan: same interaction language as the image panes (§4) — wheel zooms
  both axes anchored at the cursor, drag pans, double-click/fit resets. The
  zoomable element is the trace `<g>`; grid/axes stay static (real
  implementation recomputes tick labels from the visible window).
- Axis modes: `tran` linear-x linear-y; `ac` **log-x** (decade ticks
  10/100/1k/10k/100k), y in dB; `op` no sweep — no plot, measures row only
  (node voltages/currents as label/value pairs).
- States: no `sim` data → "No sim outputs — run spice_run.py --want-raw";
  `sim.running` → `tran running …` in the pane header; data present → plot.
- Trace colors come from the server (`series[].color`) so page and data agree;
  suggested stable palette (v2-compatible): `#7ab0f5, #57b87f, #d07b7b,
  #c9a86d, #9a8cf5`.

## 10. States

| State | Trigger | Page shows |
|---|---|---|
| running (default) | ≥1 tool running | green NOW pill (+ freerouting pass/score when `fr` present), working indicator in chat, chips, sparklines |
| idle | no tool running | gray NOW pill "Idle", no working indicator, runs/history still filled |
| no project | dir missing / no `*.kicad_*` | panels dimmed, "No project" everywhere, export disabled, chat input disabled, all new panels show their empty state |
| stage unknown | no DESIGN-STATE.md / no STAGE line | h1 "Stage unknown", ladder all todo, timeline empty, everything else live |
| chat (with messages) | `chat.tail` non-empty | populated transcript, dots in all three states, working indicator |
| zoomed | any pane zoomed | zoom badge + grab cursor visible; mock pre-zooms schematic to 220 % |
| sim empty / running | `sim.analyses` empty / `sim.running` | SIM empty state / header indicator |
| bom empty | `bom` null | "no schematic — no BOM" |
| runs empty | `runs` empty | "no completed runs yet" |

## 11. Refresh behavior (additions over v2 §5)

- New panels render inside the same 2 s poll; **do not** rebuild the SIM
  plot, transcript or zoom transforms on the 1 s elapsed-tick — a light tick
  updates only NOW meta + chips so scroll position, crosshair and pan/zoom
  state survive every poll.
- Image refresh (cache-buster + decode-before-swap) applies to
  `copper-<layer>.svg` for the **active layer only**; switching tabs swaps
  immediately.
- Chat: optimistic user bubble, then reconcile dots from `dispatch[]` on the
  next poll; never duplicate ids.
- Export menu content is rebuilt per poll but only re-rendered when open.

## 12. Mock-only code to delete when lifting

- `DATA` + `setVariant()` + `.mockbar` (HTML + CSS).
- `ph()`, `phCu()`, `genSim()`, `SIMDATA` and the fake-send timeout chain
  (real page: `POST /send`, server-rendered svg/raw data).
- the `zoomed` variant pre-zoom hack in `setVariant()`.
Keep: `pzInit/pzZoomAt/pzClamp/pzReset`, `spark()`, `refreshImage()`,
`fmt/fmtDur`, `render()` structure, all CSS tokens.

## 13. Design tokens (additions, non-negotiables unchanged from v2 §7)

- Trace colors (data, not chrome): accent blue `#7ab0f5`, muted green
  `#57b87f`, muted red `#d07b7b` for fails/bad traces only.
- Copper placeholder tones follow KiCad convention at low saturation:
  F.Cu `#c26d68`, B.Cu `#67a67c`, Edge.Cuts gray `#8b93a0`; pads lighter.
- Fail badge `#d07b7b` on `rgba(208,123,123,.14)` — the only new semantic.
- Chat bubbles: agent = standard glass surface; user = accent tint
  `rgba(122,176,245,.20 → .12)` with `rgba(122,176,245,.30)` border.
- Still true: flat `#0b0d11` background, no colorful orbs, no gradients
  beyond the v2 panel gradient, motion = opacity pulses only.

## 14. G1: ProtoFlow chrome bundle

- **Quick view switcher** (top action bar): `Schematic | Layout | BOM | 3D`
  -> `sch | pcb | bom | p3d`. Buttons route through the existing `setMode()`
  (no second activator); keys `1..4` switch when not typing, Left/Right rove
  focus inside the switcher. The switcher follows whatever `setMode`
  activates (mid tabs, activity rail, `#tab=` deep link).
- **Tab groups** (chrome-style): `VIEWS` (PCB/3D/SCHEMATIC), `ANALYSIS`
  (DRC/TOPOLOGY/SIM), `DATA` (BOM/RUNS/ACTIVITY/VERSIONS) — colored group
  chips (blue/amber/green), click the chip to collapse its tabs. Collapse
  state persists in `netloom.ui.grp.<group>`; `setMode` re-expands the group
  of the active tab. Deep link `#groups=data,analysis` collapses for a boot
  (session only).
- **Splitter widths**: `#rsbL`/`#rsbR` drag between 60px and 620px live; the
  resting width is `max(240, min(620, raw))` (min 240px) and releases below
  150px snap-collapse the column. Sizes persist in `netloom.ui.lw` / `rw`
  and drive the `--lw`/`--rw` grid vars.
- **Board side** (`Top | Bottom` in the PCB pane toolbar, persisted in
  `netloom.ui.boardside`, deep link `#side=bottom`): `bottom` renders the
  board artwork horizontally mirrored, as if looking from underneath —
  the board render (`#img-pcb`), the copper SVGs (`#img-cu`), and the
  KiCanvas board canvases (inline style; page CSS cannot reach the embed's
  shadow DOM). Mirrored pan/zoom ports negate the drag/zoom mapping so
  gestures stay natural. The copper pane of §5 now lives as the `copper
  layers` sub-view of the PCB pane (same `#cu-*` contract), next to `board
  (interactive)`; `#sub=cu|render` deep-links a pane sub-view.
- The tab strip grid changed -> `netloom.v` bumped to `4` (stale view state
  resets once on load).

## 15. G2: multi-board projects + parallel chats

- **Boards**: `status.json` gains `boards: [{file, label, mtime, layer_count}]`
  (all `*.kicad_pcb` in the project tree; hidden dirs like `.netloom-*`/`.git` and
  `fab/` output dirs are skipped) and `active_board: "<file>"`. Selection
  resolves from `GET /status.json?board=<file>` or the `board` field of
  `POST /run` — validated against the discovered board list (trust boundary:
  exact name, no traversal, never leaves the project dir). Everything
  board-scoped follows: render targets (pcb.png + copper SVGs), pcb_info
  layers/edge, KiCanvas `#kc-pcb` src, and DRC/autoroute/fab argv. A project
  with one board behaves exactly as before (the header selector stays hidden).
  The selector lives in the PCB pane toolbar; `#board=<file>` deep-links it.
- **Chat channels**: N parallel channels per project — `main` keeps
  `.netloom-chat.jsonl` (legacy contract), others use `chats/<8hex>.jsonl`.
  `POST /send` takes `{text, id, channel, scope}`; every message records the
  channel's `scope` (project-relative files it concerns) and the dispatched
  `.netloom-inbox/<8hex>.json` carries `channel` + `scope` next to the cron
  contract fields `{id, ts, project, message, status}`. `status.json.chat`
  adds `channel` + `channels[{id,label,count,updated,scope,last}]`; the
  channel switcher + unread dots + scope row live in the CHAT header,
  `#chat=<id>` deep-links a channel. Unknown channel/board names fall back
  (auto/newest or `main`), never to arbitrary paths.

## 12. Editing scope (decided 2026-10-18)

The viewer is an inspection surface plus targeted edit tools — NOT a general
schematic editor:

- **Schematic: view-only.** KiCanvas is a read-only viewer (no selection API,
  no draw tools). Schematic changes happen via the chat agent (EXECUTE mode,
  dispatch to electronics-engineer) or in KiCad. A schematic edit overlay
  (`sch_edit.py` + place/move/wire/label tools, mirroring pcb_edit.py) is the
  planned upgrade if in-app schematic editing is wanted.
- **PCB: track/via editing only** (edit overlay + scripts/netloom/pcb_edit.py:
  endpoint/segment moves, delete, route drawing, undo/redo, loop cleanup).
  Footprint moves, zones, and stackup changes stay with the agent/KiCad.
- **Auto-place** (scripts/netloom/pcb_autoplace.py) may place footprints but never
  touches Edge.Cuts without an explicit gate answer ('enlarge board').

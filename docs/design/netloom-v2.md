# netloom v2 — UI spec

Companion to `netloom-v2.html` (standalone mock, fake data inlined, 4 state
variants via the MOCK switcher bottom-right or `?state=idle|noproject|unknown`).
Lift markup + CSS + render() from the mock; delete the mock-only parts listed
in §6. No build step, no external assets, system fonts only, single file.

## 1. Layout (fixed viewport, no page scroll at 1280×800+)

    ┌──────────────────────────────────────────────────────────────┐
    │ topbar: Netloom  [rc_led]        ● live · poll 2s  :8766    │  46 px
    ├──────────────┬───────────────────────────────────────────────┤
    │ NOW card     │  PCB · 3D pane     │  Schematic pane          │
    │ (stage name  │  ← side by side, object-fit: contain          │
    │  + running   ├───────────────────────────────────────────────┤
    │  tool)       │  ACTIVITY: tool chips + file-event list       │
    │ stage ladder │  (events list scrolls internally, newest top) │
    │ decisions    │                                               │
    └──────────────┴───────────────────────────────────────────────┘
      left col 340 px                    right col: views 1fr / activity 296 px

Most prominent element = NOW card (top-left): current stage name in 30 px
bold + a green pill with the tool running right now. Visible without
scrolling, always.

## 2. Element → data source (status.json, polled every 2 s)

| Element            | status.json                              | Notes |
|--------------------|------------------------------------------|-------|
| topbar project     | derived from project dir basename        | `—` when no project |
| topbar live dot    | poll success/failure                     | gray/red on 2 consecutive failures |
| topbar URL         | chosen port                              | `localhost:<port>` |
| `#eyebrow`         | `stage.n` → `Stage <n> / 6`              | `No state file` when `stage: null` |
| `#stname` (h1)     | `stage.name`                             | 30 px — the stage IS the headline |
| `#stsub`           | constant `DESIGN-STATE.md`               | |
| NOW pill           | `running[0]` → `label`, `tool`, `elapsed` | green pulse + `NOW` tag; idle variant when `running` empty (pid shown only in the chips) |
| stage ladder       | `stage.n` → rows `0..n-1` done, `n` current, `>n` todo | all todo when null |
| decisions text     | `stage.notes` (tail of DESIGN-STATE.md free text) | `white-space: pre-line`, scrolls |
| `#dupdated`        | `stage.file_mtime` (HH:MM:SS) + age      | |
| pane header `rendered …` | mtime of served pcb.png / sch.png  | "waiting" until first render |
| tool chips         | `running[]` (all of them)                | label + tool + elapsed; dashed "no tool running" chip when empty |
| event list         | `events[]` newest first                  | time / kind / filename / `AGENT` tag when `agent-reported` |

## 3. status.json shape the mock expects

```json
{
  "project": "rc_led",
  "port": 8766,
  "stage": {"n": 3, "name": "Routing",
            "file_mtime": "14:32:07",
            "notes": "Placed U1 ...\nOpen: verify RC time constant"},
  "running": [{"label": "Autorouting", "tool": "freerouting", "pid": 48211, "elapsed": 134}],
  "events":  [{"ts": "16:58:12", "kind": "DSN export - autoroute started",
               "file": "rc_led.dsn", "agent": false}],
  "images":  {"pcb_mtime": "16:58:13", "sch_mtime": "16:55:04"}
}
```
`stage: null` when DESIGN-STATE.md missing or no `STAGE:` line.

## 4. States

| State | Trigger | Page shows |
|---|---|---|
| running (default) | ≥1 tool running | green NOW pill + chips + live dot pulse |
| idle | project known, no tool running | NOW pill gray "Idle — waiting for the agent"; ladder unchanged; dashed chip |
| no project | dir missing / no *.kicad_* files | all panels dimmed (`.empty` class), h1 "No project", panes show "No project" placeholder |
| stage unknown | no DESIGN-STATE.md / no STAGE line | h1 "Stage unknown", sub "DESIGN-STATE.md not found", ladder all todo, events + chips still live |

## 5. Refresh behavior

- `status.json`: `fetch()` every 2 s; full `render(data)` on change. Elapsed
  seconds tick up client-side between polls (1 s interval), re-synced from
  the next poll.
- Images (pcb.png / sch.png): reload every ≤5 s with cache-buster
  `pcb.png?t=<ms>`; **keep the old image until the new one is decoded** —
  load into a detached `Image()`, swap `img.src` in `onload`
  (mock's `refreshImage()`). No white flash, no layout jump
  (`object-fit: contain` on fixed pane).
- Event list: re-rendered from `events[]` each poll; keep scrollTop if user
  scrolled up (only auto-stick to top when at top).
- Failure: on fetch error keep last data on screen, mark live dot red after
  2 consecutive failures. Never blank the page.

## 6. Mock-only code to delete when lifting

- `DATA` object + `setVariant()` + `.mockbar` (HTML + CSS block at the end).
- `ph()` placeholder-SVG generator (real page: `img.src = "pcb.png?t=…"`).
- 1 s mock heartbeat.
Keep: `refreshImage()`, `fmt()`, `render()` structure, all CSS tokens.

## 7. Design tokens (non-negotiables)

- Background: flat `#0b0d11` — **no gradients, no blur orbs, no glow**.
- Panels: frosted glass — `rgba(255,255,255,.048)` + `backdrop-filter:
  blur(24px) saturate(140%)`, 1 px `rgba(255,255,255,.085)` border,
  radius 14 px, inset top highlight.
- Text: `#e9ebee` / `#9aa0a8` / `#5f646c` (primary/secondary/tertiary).
- Semantics: green `#4cc36a` = running/live, blue `#7ab0f5` = current stage,
  muted green `#57b87f` = done stages. Nothing else colored.
- Fonts: `-apple-system` stack for headings/labels; `ui-monospace, "SF Mono",
  Menlo` for stage codes, times, tool chips, event list.
- Motion: only 1.6–2.4 s opacity pulses (live dot, current stage marker,
  running chips). No slide-ins, no confetti.

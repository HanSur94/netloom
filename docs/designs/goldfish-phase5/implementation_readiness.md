# Implementation Readiness Goldfish — phase 5 (board shapes), Mode BRAINSTORM

Read cold: `docs/designs/phase5-board-shapes-brief.md`, the parity rows
(`docs/design/netloom-v6-parity.md:65-69`), and the live tree at HEAD `8d34aba`.
Baseline confirmed: 227 pytest collected, 37 vitest, 50 e2e.

Everything below is verified against the running code and against the
installed oracle (`kicad-cli` 10.0.7, `/opt/homebrew/bin/kicad-cli`). Scratch
experiments ran in `/tmp` only; no repo file was touched.

## Verdict

The phase is shippable, but not as the brief is written. Three of its six
goals rest on assumptions the tree contradicts: there is no zoned fixture
anywhere in the repo, keep-outs carry no fill (so a fill-based clearance
stack cannot see the feature the brief promises), and refill cannot live in
the command layer without breaking the batch/undo contract that merge 2 just
established. Separately, `add-dimension` is scoped as a command but nothing
in the codebase parses or renders a dimension, and a "minimal" dimension node
is silently deleted by KiCad on the next load.

The good news is real and worth acting on: `add-zone`, `edit-zone` and
`delete-zone` need **no new write path** — `add-items`/`replace`/`delete`
already take exact node text and undo byte-exactly (proved, findings 13/14). The
work is template, validation, UI, clearance and refill semantics.

---

## Blockers

### [Blocker] 1. No zoned fixture exists — goal 5 cannot run as written
- **Evidence:** `samples/rc_led/rc_led.kicad_pcb` contains 0 `zone` nodes
  (`grep -c zone` → 0; only `Edge.Cuts` at line 812). The repo's only boards
  with `filled_polygon` are `.scratch-autoroute/macropad*.kicad_pcb`, and
  `.scratch-autoroute/` is gitignored (`.gitignore:11`), so they are not
  fixtures. Tracked boards: `samples/rc_led`, `samples/broken/drc_fail`,
  `demos/*/rc_led.kicad_pcb` — none has a zone.
- **Rationale:** "refill DRC-clean on a zoned fixture" (goal 5) and the
  zone-clearance oracle have no input. The brief says "a zoned fixture" as if
  one existed; the implementer will discover this after writing the command
  and stall. Fix is cheap and proven: copy `samples/rc_led/`, add a GND pour
  connected to the GND pads, run `kicad-cli pcb drc --refill-zones
  --save-board` once, commit `samples/rc_led_zone/`. Measured on this machine:
  1.4 s, file 17,302 → 30,442 bytes, **0 DRC violations**. Also add one
  keep-out zone so the keep-out oracle has an input.

### [Blocker] 2. Keep-outs have no fill, so a fill-based clearance stack cannot see them
- **Evidence:** `netloomcore/board/load.py:301-313` reads fills from
  `(filled_polygon ...)` only; a keep-out zone has none. Proven: a keep-out
  placed over an existing `+3V3` track on rc_led produced five
  `[items_not_allowed]` DRC errors while the zone had zero `filled_polygon`
  children.
- **Rationale:** Goal 2 says "treats filled-zone polygons as obstacles".
  Implemented literally, every keep-out is invisible to both clearance stacks:
  the router routes through it, the server accepts, kicad-cli flags it — the
  exact failure the goal exists to prevent. The clearance model must be two
  shapes, not one: copper pours → `fills` per layer, ignoring same-net;
  keep-outs → `outline`, blocking **all** nets including the empty net
  (a naive `obs.net == net` skip makes a net-less track ignore keep-outs).

### [Blocker] 3. Refill as a command rewrites the board during the dry run
- **Evidence:** `scripts/netloom/view_commands.py:207-222` — for any batch with
  `len(commands) > 1`, `apply()` builds a second model and calls
  `run(dry, cmd, project)` for each command. `dry()` only disables the
  *model's* `record()`/`save()` (`scripts/netloom/edit_session.py:291-303`); a
  refill handler inside `_apply_pcb` would shell `kicad-cli ...
  --refill-zones --save-board` against the **real path** and rewrite the file
  during the "dry" pass, then again in the live pass. If a later command in
  the batch refuses, the caller gets a 400 for a file that was already
  refilled.
- **Rationale:** The brief's "refill action (toolbar + command)" puts a
  whole-file external rewrite inside a per-command, all-or-nothing contract
  that merge 2 was built to guarantee. Refill must be its own endpoint
  (`POST /api/v1/pcb/refill`) under `_LOCK`, or, if it stays a command, be
  excluded from the dry run the way `undo`/`redo` are at `:212-213` — with a
  comment saying why.

### [Blocker] 4. `add-dimension` is scoped as a command but nothing can display it, and a minimal node is silently dropped
- **Evidence:** no parser for `(dimension ...)` exists: `grep -rn dimension
  netloomcore scripts web/src` hits only `ITEM_HEADS`
  (`pcb_model.py:44-45`), `board_sync.py:46` (preserved-as-unknown) and
  `view_bulk.py:647` (rotation). `netloomcore/board/load.py:362-369` routes
  `gr_text`/`gr_text_box` and `gr_*` graphics; `dimension` falls through and
  is not in `document.py`'s graphics/texts. Proven: a
  `(dimension (type aligned) (layer ...) (pts ...) (gr_text ...))` node was
  accepted by kicad-cli **and silently dropped** — after
  `--refill-zones --save-board` the uuid was gone (count 0). Adding the
  mandatory `(format ...)` and `(style ...)` blocks made it survive (count 1).
- **Rationale:** A user (or agent) adds a dimension, sees nothing (no
  renderer), and the object disappears at the next refill. Either ship the
  full template + loader + renderer + hit test in this phase (M, see work
  item 12), or cut dimensions from goal 3 and say so in the parity row. The
  current text is unexecutable either way.

### [Blocker] 5. Refill is not an edit: it rewrites the file and invalidates the ledger
- **Evidence:** On a board written by something other than KiCad 10
  (`.scratch-autoroute/macropad.kicad_pcb`, 540 KB), one
  `--refill-zones --save-board` run produced **2421 removed / 2473 added
  lines** with identical item counts (segments 131→131, vias 41→41, zones
  2→2) — i.e. KiCad's writer reorders the file. Ledger entries store a
  per-item `index` (`pcb_model.py:757`) and re-insert at that index on undo
  (`_apply_add_items`), plus per-item `sexpr`. After a refill those indices
  and fill bytes describe a file that no longer exists.
- **Rationale:** Without a stated contract, undo after refill silently
  inserts items at stale positions and restores stale fills; a "byte-exact
  undo" test that spans a refill will fail and look like a zone bug. Contract
  to pin in the brief: refill takes the session `.bak`, **closes the ledger
  for that file** (undo stops at the barrier — `edit_session.accept_entry`
  has no barrier concept today, it filters by filename only,
  `edit_session.py:273-276`), and returns the freshly parsed document. A
  second refill on the result is byte-identical (proved: 0 diff), which is
  the assertion the oracle test should make.

---

## Majors

### [Major] 6. `pcb_model` reports zone net as code 0 for every KiCad-written zone
- **Evidence:** KiCad 10 writes a zone's net as `(net "GND")` (proved: my
  `(net 1) (net_name "GND")` input was rewritten to `(net "GND")` by the
  refill). `pcb_model._geom` (`:983-996`) returns `{"net": 0, "netname":
  "GND"}` for the quoted form. On the refilled rc_led:
  `m.zones()` → `{'net': 0, 'netname': 'GND', ...}` while
  `netloomcore`'s document correctly reports `net: "GND"`.
- **Rationale:** Any zone obstacle built from `pcb_model` is "net 0 / no net":
  a GND route across the GND pour is refused as a foreign-net collision, and
  a signal route treats GND exactly like any other pour (accidentally right).
  Both stacks key on netcodes/names inconsistently today, so the clearance
  work must resolve `netname → code` once (there is `_net_of` at
  `pcb_model.py:684`, built for segments/vias — reuse it, don't add a fourth
  resolver). Note also `zones()` exposes **only** net/uuid/layer/layers: no
  `outline`, no `keepout`, no `fills`, so "pcb_model already reads zones" is
  true for one atom only.

### [Major] 7. Zone fills in either clearance stack are O(edges) and will not hold a route
- **Evidence:** Client `_clearanceScan` (`web/src/pcb/scene.ts:224-258`) loops
  footprints/pads, tracks, vias with no spatial index; the walkaround calls it
  per neighbour per expansion (`walk.ts` `maxExpand = 40000` × 8 directions),
  and the route tool calls it per `pointermove`. A pour is
  **474 points** in the small rc_led fixture I built and **3,943 points** in
  macropad — 3.9k edges × 320k taps is ~1.3 G edge tests per mouse-move
  worst case. Server side, `obstacles_from`
  (`scripts/netloom/pcb_model.py:1244-1258`) has no zone kind and
  `obstacle_gap` (`:269-277`) knows only segment/via/pad.
- **Rationale:** Goal 2 is not a plumbing change, it is an indexing change.
  Both stacks need: bbox prefilter per fill, an edge grid (the idea already
  exists as `_EdgeGrid` in `netloomcore/board/connectivity.py:122-160`; it is
  private and connectivity-specific — lift it to a shared helper instead of
  copying it), and a point-in-polygon test for a segment lying *inside* a
  pour (edge distance alone says "far from copper" inside a fill). Without
  this, zone-aware walkaround either never runs or takes seconds per move.

### [Major] 8. "Create and edit graphics" has no client edit surface at all
- **Evidence:** `web/src/pcb/scene.ts` never references `doc.graphics` or
  `doc.texts` (grep: 0 hits); `hit()` covers pads, tracks, vias, footprints,
  zones. `allItems()` and `itemsInBox()` (`scene.ts:142-170`) list only
  footprints/tracks/vias. `document._graphic` (`netloomcore/board/document.py:35-42`)
  emits no bbox.
- **Rationale:** Rendering and `add-graphic` are the cheap half; selection,
  delete, drag and inspector are the other half and are missing. As scoped, a
  user draws an Edge.Cuts line and cannot select or remove it from the UI —
  only an agent command can. That is not "create and edit". Either add
  graphics to the hit test (needs a bbox in the document; `_bbox_of_graphic`
  already exists server-side at `document.py:52`) or narrow goal 3's wording
  to "create, delete via inspector".

### [Major] 9. Edge.Cuts drawing has no closed-loop UX; a missed endpoint is a DRC error
- **Evidence:** goal 3 offers `gr_line` among the graphics. Four separate
  line commands with one endpoint off by 0.01 mm produce KiCad's "board has
  malformed outline" violation, which then fails the phase's own DRC-clean
  oracle. Nothing in the plan requires closing, snapping or a rect tool.
- **Rationale:** Pin the interaction: a rect tool that emits a single
  `gr_rect` (one command, always closed) and a polyline tool that closes on
  Enter/double-click with endpoint snapping. The e2e must assert DRC after
  drawing, not just that the node exists.

### [Major] 10. Board setup read-only has no data source, and its parity row cannot be ticked
- **Evidence:** `grep -rn stackup` over `netloomcore`, `scripts`, `web/src` → 0
  hits. `document.py` emits `layers` (name/type/user/color) but the
  `(setup (stackup ...))` block is never parsed. Parity row 69 is one line:
  "board setup: stackup, layers, net classes editor" — its three parts are now
  in three different states: layers displayed (done), net classes cut (brief
  says so), stackup nothing.
- **Rationale:** Goal 4 ("read-only stackup/layers display") is half
  unimplemented and the parity row can't be honestly marked. Split the row
  into three, tick only "layers", and either parse the stackup (S: read
  `(setup (stackup ...))` into `document.setup`, render a read-only table) or
  cut it with a reason. Do not let one row imply a feature that does not
  exist.

### [Major] 11. E2E has one shared board; a zone/keep-out leaks into every later test
- **Evidence:** `web/e2e/serve.py:16-31` copies `samples/rc_led` (no zones)
  into one temp dir; `playwright.config.ts` sets `workers: 1`,
  `fullyParallel: false`, one server. `pcb.e2e.ts` already asserts DRC state
  on that board.
- **Rationale:** A keep-out drawn in a shape test stays on disk for the rest
  of the suite and turns the existing DRC assertion into `items_not_allowed`
  errors; a refill test rewrites the shared file mid-run. Either every zone
  e2e ends with undo/delete, or `serve.py` exposes a second project copy
  (`NETLOOM_ROOTS` already supports several roots) that destructive shape tests
  open by name.

### [Major] 12. A drawn zone is invisible until refilled (and a keep-out forever)
- **Evidence:** `web/src/pcb/render.ts:92-101` draws only `z.fills`; there is
  no zone-outline path anywhere in the renderer (grep `zone` in `render.ts`
  → 1 hit, the fills loop). Keep-outs have no fills (see Blocker 2).
- **Rationale:** The zone tool would produce no visible feedback, so the
  "draw zone" e2e has nothing to assert and users will draw the same polygon
  twice. Draw the outline (dashed when unfilled, hatched for keep-outs) —
  small change, and it makes refill a quality step instead of a requirement
  for seeing your own edit.

---

## Nits

### [Nit] 13. `delete-zone` already ships — drop it from the work list
- **Evidence:** `delete` is generic (`view_commands.py:533-534` →
  `m.delete_items`), `find()` covers `zone` via `ITEM_HEADS`, and
  `item_spec()` stores `sexpr` + `index` for any head
  (`pcb_model.py:741-759`). Proved through the command layer on rc_led:
  `vc.apply("pcb", pcb, d, [{"op":"delete","uuids":[zoneUuid]}])` → `[{'seq': 2}]`,
  zone gone, and after `undo` the file is byte-identical to before.
- **Rationale:** The brief budgets effort for a command that exists. Keep the
  test, delete the task.

### [Nit] 14. No new model ops are needed for add/edit either
- **Evidence:** `add_items()` / `replace_items()` (`pcb_model.py:885-890`) take
  exact s-expression text through the existing `add-items`/`replace` ops,
  already used by paste and `rotate-items`. Proved end to end on rc_led: add a
  zone, edit its polygon via `replace_items`, undo -> file byte-identical to
  before the edit; delete -> undo -> byte-identical too.
- **Rationale:** Say this in the brief ("template + validation, no new write
  path") so the implementer does not invent `add-zone`/`edit-zone` ops and a
  second undo vocabulary. One caveat that belongs with it: byte-exactness
  holds only for nodes whose text `netloomcore.sexpr.dumps` reproduces
  (`sexpr.py:152-205` re-serializes in pcbnew's prettify style) — a
  hand-written compact zone is reformatted on the first save.

### [Nit] 15. Dry-run cost on big boards is not the problem the brief thinks it is
- **Evidence:** measured here: `PcbModel.load` 3 ms for rc_led (17 KB), **52 ms
  for macropad (540 KB)**; `dumps` 16 ms; one `kicad-cli` refill run 1.35 s.
- **Rationale:** The extra parse for a multi-command batch
  (`view_commands.py:207-210`) is noise next to refill. Keep the existing
  `ponytail:` note, and spend the attention on Blocker 3 instead: a refill
  inside a batch is expensive because it *writes*, not because it parses.

### [Nit] 16. "DRC-clean" must use the existing severity filter
- **Evidence:** `tests/test_drc_oracle.py:27-28` defines clean as
  `severity == "error"`. A hand-written pour with no same-net copper is clean
  by that definition but emits `[isolated_copper]` as a **warning** (proved).
- **Rationale:** `assert not violations` on the new fixture will fail for a
  reason unrelated to the feature. Reuse `errors(rep)`; and build the fixture's
  pour around GND pads so the warning does not appear at all.

### [Nit] 17. `_pts()` admits two-point zones and caps at 256
- **Evidence:** `view_commands.py:62-65` (`_pts(v, lo=2)`, `MAX_POINTS = 256`).
  Zones need ≥ 3 non-collinear points; a detailed board-edge pour can exceed
  256 vertices.
- **Rationale:** A 2-point zone is accepted by our model, kept by KiCad, and
  fills nothing (proved: 0 DRC violations, zone still in the file) — an
  invisible no-op the user cannot tell from a bug. Give `add-zone` its own
  arity/self-intersection check and a higher cap (the coordinate limit,
  `COORD_LIMIT`, is fine).

---

## Brief claims, checked

| Brief claim | Verdict | Evidence |
|---|---|---|
| `pcb_model` already reads zones and can change a zone's net | **Half true** | Net atom read/written (`:948-967`, `:1114-1121`); no outline, no fills, no keep-out, net code lost for KiCad-written zones |
| `ITEM_HEADS` includes zone, gr_line, gr_rect | True | `:44-45` (also gr_circle/gr_arc/gr_poly/gr_text/gr_text_box/dimension/group) |
| Zone draw/edit does not exist | True | no `add-zone`/`edit-zone` op; no zone tool (`editor.ts:49` tools = select/route/via) |
| Filled zones render | True, fills only | `render.ts:92-101`; outlines and keep-outs never drawn |
| Neither clearance stack sees zones | True | `scene.ts:224-258`, `obstacles_from` `:1244-1258`, `items()` has no zones (`:665-681`) |
| Edge.Cuts and graphics render only; no draw commands | True for render, **false for edit** | graphics render via `_graphic`; nothing selects/deletes them (`scene.ts` no graphics) |
| `kicad-cli pcb drc --refill-zones --save-board` is the oracle | True on 10.0.7 | `--save-board` "must be used with --refill-zones"; no-op byte-exact on a zone-free KiCad-written board |
| Command layer + ledger + dry-run from phase 4 is the template | True, with a refill-shaped hole | `apply()` dry run executes handlers against the real path (`:207-222`) |
| "Zones render but cannot be created" | Misleading | Unfilled/keep-out zones render as nothing |

---

## Ordered work items

Sizes are relative effort for one implementer; "S" ≈ well under a day, "M" ≈
multi-day including tests.

| # | Item | Size | Depends on | Done when |
|---|---|---|---|---|
| 1 | **Zoned fixture** `samples/rc_led_zone/` (GND pour over pads + 1 keep-out), produced by `kicad-cli --refill-zones --save-board`, committed pre-filled | S | — | `pytest` fixture loads, `zones[0].fills` non-empty, DRC has 0 errors (existing `errors()` filter) |
| 2 | **Zone model read**: `pcb_model` exposes outline / keepout / fills per layer and resolves net *name → code* | S | 1 | unit test on the fixture: net "GND" resolves to its code; keep-out reports `keepout=True`, `fills=[]` |
| 3 | **`add-zone` / `edit-zone` commands** + node template (KiCad-canonical text, `(net "NAME")`, keep-out without `(fill ...)`), validation ≥3 pts, closing, self-intersection, layers, force/unlock | S | 2 | command test: add → edit outline → delete → undo restores bytes exactly on the fixture |
| 4 | **Zone renderer**: draw outlines (dashed unfilled, hatch keep-out) on the zone's layers | S | — | a never-refilled zone is visible and hit-testable |
| 5 | **Zone selection + inspector** (drop the `kind !== "zone"` special-cases at `editor.ts:120,144,299`, add zones to `allItems`/`itemsInBox`), inspector shows net/layer/keep-out + Refill button | S | 4 | click a zone → inspector; delete works from UI; window-select includes zones |
| 6 | **Zone tool UI** (polygon clicks, rubber band, Enter/close, Esc, net picker, keep-out toggle) | M | 3,4 | e2e: draw four corners → zone document appears with the chosen net |
| 7 | **Refill endpoint + UI + ledger barrier**: `POST /api/v1/pcb/refill` under `_LOCK`, 503 without kicad-cli, session `.bak`, ledger barrier, returns fresh document + violation counts; toolbar button + `B` | M | 1 | pytest oracle: refill on fixture → 0 errors, fills present, second refill byte-identical; e2e clicks the button and sees the fill |
| 8 | **Server zone clearance**: zone obstacles (fills for pours per layer, outline for keep-outs, net name→code, same-net skip only for pours, keep-outs block `""` too) with edge grid + inside test; `_route_check` and `obstacles_from` | M | 2 | test: route across another net's pour refused; route across own pour allowed; route through keep-out refused; kicad-cli DRC agrees on all three |
| 9 | **Client zone clearance**: edge-grid index per fill in `scene.ts`, `_clearanceScan` includes pours/keep-outs, bbox prefilter | M | 4,8 | vitest: clearance to a fill boundary and to a point inside a fill; route preview detours at a pour |
| 10 | **`add-graphic` / `add-pcb-text`** (line/rect/arc/circle, any layer incl. Edge.Cuts, stroke/fill template) + graphics hit test, selection, delete, drag | M | — | e2e: draw rect on Edge.Cuts, select it, delete it, DRC still clean |
| 11 | **Edge.Cuts closed-loop UX** (rect tool one command; polyline snapping + close on Enter) | M | 10 | e2e draws an outline and the board's DRC report has 0 errors |
| 12 | **Dimensions** — full template (`format` + `style` + `gr_text`), loader entry, renderer with arrows, hit test — **or cut** with a parity note | M | 10 | dimension survives a refill byte-wise and is selectable; if cut, row split and marked ✗ with reason |
| 13 | **Stackup** — parse `(setup (stackup ...))` into the document + read-only panel — **or cut** | S | — | if shipped: panel lists copper/dielectric thickness; if cut: parity row split (layers ✓, stackup ✗, netclass ✗) |
| 14 | **Parity doc + e2e isolation + oracle wiring**: split row 69, tick rows 66-68, second e2e project for destructive shape tests, `pytest.mark.skipif` for kicad-cli | S | 7,11 | parity rows reflect reality; full suites green with and without kicad-cli |

Suggested merge split (the brief offers "one merge if the review prefers"):
**A** = 1,2,3,4,5,6 (zones draw/edit, visible, selectable — no refill, no
clearance); **B** = 7 (refill contract); **C** = 8,9 (clearance; must land
before A's zone tool is advertised, since a pour the router ignores is a bug);
**D** = 10,11,12,13,14 (shapes). Do **not** merge A without C if the UI ships
a "draw zone" button — that is the decorative-pour failure the brief's own
key decision 3 names.

---

## What makes this merge risky

- **Byte-exact round-trip of fills.** Not a code risk on a KiCad-written
  board: one unrelated edit on the refilled fixture produced a 9-line diff and
  left 474 fill points untouched. It *is* a fixture risk: `sexpr.dumps`
  re-serializes the whole tree in pcbnew's prettify style
  (`netloomcore/sexpr.py:152-205`), so any hand-written or older-tool board gets
  reformatted/reordered on first save (macropad: 2421/2473 lines). The new
  fixture must be machine-written by kicad-cli, never hand-authored — that
  single rule removes the whole class of "undo is not byte-exact" surprises.
- **Refill rewriting the file wholesale.** 5k diff lines on a foreign-written
  board, 13 KB of fill added on rc_led, and a full reorder in between. Any
  test that holds a document or ledger across a refill is comparing two
  different files. Pin refill as a barrier (Blocker 5) and assert idempotence
  as the regression test.
- **Dry-run cost / batch atomicity.** Parse cost is 52 ms at 540 KB — fine.
  The hazard is semantic: refill inside a batch executes during the dry pass
  (Blocker 3). Any refill-in-command implementation will pass single-command
  tests and corrupt multi-command batches.
- **Clearance expectations flipping existing behaviour.** Once zones enter
  `_route_check`, boards with pours refuse routes they used to accept. That is
  correct, but it changes the meaning of `--force` and of any recorded
  `test_drc_oracle` fixture; run the routing suite against the new fixture,
  not only rc_led.
- **Test coverage holes.** The oracle tests skip when `kicad-cli` is missing
  (`tests/test_drc_oracle.py:17-19`), and e2e cannot run without Chrome — so
  refill and zone clearance can merge "green" while never executing. Wire the
  refill test into the same skip marker and state in the brief that CI without
  kicad-cli does not cover goal 5.

# Phase 5 — Board shapes (design)

Status: review-resolved 2026-10-28. Sources: `phase5-board-shapes-brief.md`
(revised) + `goldfish-phase5/` (swarm + Stages 5-7 + resolve).

## 1. The Problem

The editor can route and inspect a board but cannot define one. Graphics,
texts and zone fills already RENDER (`render.ts:102,151`), but nothing can
create them, and none of the three kinds is selectable: the editor's kind
inference and hit guards (`editor.ts:120,144,299,131`), `findHit`
(`editor.ts:84-101`) and `flashBox` skip them, and the agent cannot see them
(`MODEL_EDIT_OPS` is keyed by document kind; `GET /model-items` lists
tracks/vias/pads only). Zone outlines do not render at all, so a keep-out is
invisible yet hit-testable.

Measured context (swarm): zone FILLS are not clearance obstacles —
kicad-cli DRC is clean for copper crossing a refilled fill (the filler
carves a channel); a zone flags only when its fill is stale. Keep-outs are
the enforcement case: net-less zones, no fill, outline blocks copper
(`items_not_allowed`). `--refill-zones --save-board` rewrites the whole
board (no inverse; 2,421/2,473 lines reordered on a 16.6k-line board). No
committed board has a zone.

## 2. Terminology

- **Zone**: the board object (outline + net + layer set + fill settings).
- **Zone fill**: the poured copper geometry inside a zone; derived, yields
  on refill; NOT an obstacle for clearance.
- **Keep-out**: a net-less zone with per-rule flags (tracks, vias, pads,
  copperpour, footprints) and no fill; its outline is a hard obstacle.
- **Barrier**: an operation with no undo across it (refill); state before it
  survives as a `.bak` copy.
- **Obstacle consumers** (name them everywhere): `scene.ts`
  `_clearanceScan` (preview), `view_commands._route_check` (server),
  `pcb_edit.py` (CLI edits).

## 3. Overview

Six merged slices, each green:

- **S0 Fixture**: build `samples/rc_led_zone/` (refilled rc_led + one
  keep-out) before anything depends on it.
- **S1 Selection + agent visibility**: the editor guards, `findHit`,
  `flashBox`, `allItems`/`itemsInBox`, `PcbHit` cases
  (`zone | graphic | text`), `MODEL_EDIT_OPS` entries, `GET /model-items`.
- **S2 Graphics + Edge.Cuts**: `add-graphic` / `add-text` commands backed by
  purpose-built `PcbModel` methods; Edge.Cuts outline drawing.
- **S3a Zones + keep-outs (headless)**: `add-zone` method + node template;
  keep-out flags through `load.py` -> `document.py`; server keep-out
  geometry (polygon branch in `obstacle_gap`, `% 4` wrap fix, via identity
  through `via_collisions`); insertion refusal in `_route_check`.
- **S3b Zone/keep-out UI**: tools, inspector, flag matrix, outline editing.
- **S4 Refill barrier**: dedicated endpoint + fixture oracles.

## 4. Goals

1. Zones, graphics and texts are selectable (guards, `findHit`, `flashBox`,
   `PcbHit`) and visible to the agent through `GET /model-items`
   (`PcbModel.items()` gained `zones`/`graphics`/`texts`). `MODEL_EDIT_OPS` is
   unchanged: the agent CREATES nothing here, it only sees and deletes.
   `allItems`/`itemsInBox` cover graphics + texts; zones stay out of bulk
   select because they cannot be dragged (deliberate).
2. Graphics/text/Edge.Cuts drawn in-app keep `kicad-cli drc` clean and undo
   byte-exact.
3. Zones draw with the node template pcbnew itself writes (hatch, connect_pads,
   min_thickness, keepout/placement for rule areas, fill with thermal_gap /
   thermal_bridge_width / island_removal_mode, polygon); `priority` and
   `fill yes` are NOT emitted — the file inherits KiCad's defaults; editing carries the existing
   `filled_polygon` children so the pour survives.
4. Keep-outs carry the five per-rule flags end to end; `add-track`,
   `add-via`, `drag-track` refuse copper inside a keep-out whose flags
   disallow it (exact message: `refused: keep-out <name> forbids <type>`);
   `force` bypasses as documented; kicad-cli DRC stays the authority for
   unmodelled rules.
5. Refill is a barrier: `POST /api/v1/pcb/refill` holds `_BOARD_LOCK` (the
   same lock every command write takes, so no edit lands mid-rewrite), copies
   the board to an unconditional `<board>.bak`, runs `kicad-cli pcb drc
   --refill-zones --save-board --format json` and parses top-level
   `violations`, then appends ONE ledger entry `{barrier: true, target:
   <basename>}`. `EditModel.undo` raises `BarrierError` when the newest
   applied entry for that board is the barrier, so undo refuses across a
   refill while later edits still undo normally; other files' undo is
   untouched (the ledger is project-wide — never truncate). The rewritten
   file invalidates the document cache by its own stat. Response
   `{fills_before, fills_after, kicad_cli_version, backup, drc}`.
6. Parity (`docs/design/netloom-v6-parity.md`): rows 66 (zone draw/edit), 67
   (refill), 68 (graphics+text; dimensions cut — ticked with note); row 50
   already ticks zone selection; row 69 stays ✗ (contains the cut
   net-class editor).

## 5. Non-Goals

- Dimensions (unparsed, unrendered; KiCad deletes minimal nodes).
- Net-class editor, stackup editing (row 69 stays ✗).
- Pours as clearance obstacles (fills yield; DRC reports staleness).
- Indexing zone-polygon scans (`_EdgeGrid` lift) until a board with many
  keep-outs measures slow.
- Stale-fill detection machinery (DRC reports it; the UI says "run refill
  after editing zones").
- Zone priority, thermal tuning, footprint/symbol editors.

## 6. Technical Plan

### S0 — Fixture (DONE)
`samples/rc_led_zone/` = rc_led + GND pour (F.Cu, 440-point fill) + net-less
keep-out (rect 122-127/110-115 mm, tracks+vias+copperpour forbidden), both
zones authored via pcbnew, then refilled with `kicad-cli pcb drc
--refill-zones --save-board`. Verified: 0 DRC violations, 1.2 s refill,
board loads with 2 zones (net/keepout/layers/fills correct), a track inside
the keep-out yields `items_not_allowed`, and a second refill is
byte-identical.

Measured: DRC JSON has TOP-LEVEL `violations` (plus `unconnected_items`,
`ignored_checks`, `included_severities`) — not `sheets[]` as phase 4
recorded. Refill rewrote 18,190 -> 30,062 bytes on first run, 0 on second.

### S1 — Selection + agent visibility (DONE)
`web/src/pcb/editor.ts`: kind inference (`131`) and the three guards
(`120/144/299`) accept `zone|graphic|text`; `findHit` and `flashBox` cover
them; `allItems`/`itemsInBox` include them. `web/src/api/types.ts`: `PcbHit`
gains `{zone?, graphic?, text?}`. `scripts/netloom/netloom.py`:
`MODEL_EDIT_OPS` gains the new op names for `pcb`; `GET /model-items`
(`netloom.py:3232`) returns the three kinds. `pcb_model._geom`/`_ghost`
gain `gr_*`, text and zone-outline cases (the approval card currently
reports "0 removed").

### S2 — Graphics + Edge.Cuts (DONE)
`PcbModel.add_graphic(kind, points, layer, width)` and
`add_text(text, at, layer, size, angle)` building nodes with KiCad 10 child order
(measured against pcbnew 10 output: line/arc carry no `fill`, rect/circle
do; gr_text keeps the angle inside `at`)
(stroke/fill/uuid; text angle inside `at`); command ops `add-graphic`,
`add-text`; removal via the existing `delete`; edits = delete+add in one
ledger step. UI: polyline/rect/circle/arc tools, text tool, inspector.
Oracle: drawn closed Edge.Cuts outline on the S0 fixture keeps DRC clean
(passing: a drawn rect replacing rc_led's outline leaves the DRC result
identical).

UI (shipped): ONE `ShapeTool` with a kind switch
(line|rect|circle|arc|poly|text|zone|keepout) instead of five near-identical
tools. Editing a drawn shape means delete + redraw (no in-place edit op); add
and delete are byte-exact through undo.
Out of scope: agent-side *creation* of graphics — the CLI (`pcb_edit.py`)
and `MODEL_EDIT_OPS` keep their current vocabulary; graphics ride the
`/api/v1/pcb/commands` path the UI uses. Add CLI ops only if the agent
needs to draw.

### S3a — Zones + keep-outs (headless) (DONE)
`PcbModel.add_zone(points, net, layers, keepout_flags)` with the full
template; `set-zone-outline(uuid, points)` rides the generic `replace` op, so every
other child (including `filled_polygon`) survives an outline edit — no
delete+add, no lost pour.
Zone net parsing: `_geom` keeps net 0 + netname for the file's legacy format,
and `_zone_spec`/`keepouts_from` use the resolved net NAME (fixed: obstacles no
longer see net 0).
Keep-out flags: `netloomcore/board/load.py:315` and `document.py:124` forward
the five booleans (not one bool). Server geometry: polygon branch in
`obstacle_gap`, `% 4` wrap fix in `shape_distance_to_segment`, via
identity through `via_collisions`; `_route_check` refuses insertion inside
a disallowed keep-out with the message from goal 4.

### S3b — Zone/keep-out UI (DONE — reuses ShapeTool)
Shipped as ShapeTool kinds: `zone` (Z) draws a polygon and commits
`add-zone` on the ACTIVE net + active layer; `keepout` (K) draws a net-less
rule area with tracks/vias/copperpour forbidden. Both end with Enter or a
double click; zone outlines already render (S1). Not built: inspector flag
matrix and outline point dragging — the tool sets the default flags, edits
go through the API.

### S4 — Refill barrier (DONE)
`POST /api/v1/pcb/refill` per goal 5. Oracles: `fills_before > 0` on the
S0 fixture; second refill produces a byte-identical board; DRC from the
JSON report parsed (the exit code is not trustworthy); undo after refill
refuses with a clear message.

### Files touched (shipped)
`scripts/netloom/pcb_model.py` (add_graphic/add_text/add_zone/set_zone_outline,
keepouts_from/keepout_hits, _zone_spec/_graphic_spec/_text_spec,
items(), _geom), `scripts/netloom/view_commands.py` (add-graphic/add-text/
add-zone/set-zone-outline, `_route_check` keep-out refusal, undo ->
BarrierError), `scripts/netloom/view_api_v1.py` (refill endpoint, `_BOARD_LOCK`),
`scripts/netloom/edit_session.py` (`BarrierError`, barrier refusal in undo),
`netloomcore/board/load.py` + `netloomcore/board/document.py` (keep-out flags),
`web/src/pcb/{scene,editor,render,shapes}.ts`, `web/src/api/{types,client}.ts`,
`web/src/app/pcbWorkspace.ts`, `web/index.html`, `samples/rc_led_zone/`,
`docs/design/netloom-v6-parity.md`, tests: `tests/test_pcb_model.py`,
`tests/test_view_commands.py`, `tests/test_view_api_v1.py`,
`web/test/{pcb-scene,shapes}.test.ts`, `web/e2e/pcb.e2e.ts`.
Untouched on purpose: `netloom.py` (agent ops), `pcb_edit.py`,
`agent_core.py`. Shipped ≈ 1,000 lines, not the 1,500-1,900 first estimated.

## 7. Alternatives Considered

- **Pours as obstacles** (original brief): rejected — measured wrong and
  unaffordable (17 ms per 6,922-point scan).
- **Generic `add-items`/`replace` for shapes**: rejected — no command
  surface, no uuid minting, no node text builder; purpose-built model
  methods match `segment_node`/`via_node`.
- **`backup_once` + "new session" for refill**: rejected — `backup_once`
  skips when session/board match and `accept_entry` filters by target
  only; unconditional copy + targeted ledger delete is the honest shape.
- **Dimensions in scope**: rejected (no parser/renderer/hit test).
- **`_EdgeGrid` lift now**: rejected — hand-drawn outlines are small.

## 8. Risks & Limits

- Refill is destructive and non-undoable by design (barrier + `.bak`); the
  `.bak` holds the state before the MOST RECENT refill, so a second refill
  overwrites the first backup.
- Keep-out enforcement covers the modelled flags on new insertion only;
  DRC is the authority for everything else.
- Zone fill staleness is warned, not fixed.
- ~1,500-1,900 lines over ~18 files, six merged slices.

## 9. Acceptance Checklist

- [ ] Selectability: click a graphic/text/zone in the e2e fixture selects
      it (`PcbHit.kind`), inspector shows it; agent `model-items` lists it.
- [ ] Edge.Cuts: draw a closed outline on `rc_led_zone` -> `kicad-cli pcb
      drc` reports 0 `invalid_outline`.
- [ ] Graphics/text undo: add and delete each -> byte-exact file after undo
      (full-text comparison). In-place edit is not built; edit = delete +
      redraw.
- [ ] Zone outline edit keeps the pour: `fills_before == fills_after`
      (count of `filled_polygon` children) after `set-zone-outline`.
- [ ] Keep-out: inserting a track inside a flagged keep-out returns
      `refused: keep-out <name> forbids track`; with `force: true` it
      commits and DRC reports `items_not_allowed`.
- [ ] Refill: response `fills_before > 0`; second refill byte-identical
      (`save2 == save1`); undo after refill refuses with the barrier
      message.
- [ ] Fixture: `samples/rc_led_zone/` loads with 0 DRC errors.
- [ ] Parity: rows 66, 67, 68 ticked (68 with the dimensions note); row
      69 ✗ with note; row 50 untouched.
- [ ] Full suite green per slice; final full run green.

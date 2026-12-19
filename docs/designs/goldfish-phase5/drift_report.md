Status: applied 2026-10-28 (code: inspector labels, refill board lock, temp cleanup; spec: goals 1/5, template, set-zone-outline, .bak ceiling, files list)

# Phase 5 drift report — spec vs shipped code

Audit of `docs/designs/phase5-board-shapes.md` (214 lines, review-resolved 2026-10-28)
against the live tree at `08b710e` (commits `13ba2cb 244bcfd 8e3f9a7 584963d 29ff24a
7b02124 45caaec`). Read-only; nothing in the repo was edited.

Method: read every claimed file, then exercised the claims — `pytest -q` (236 passed),
`vitest run` (45 passed), `kicad-cli 10.0.7` DRC on `samples/rc_led_zone` (0 violations),
and three live probes: refill of a newly added zone (fills 1 -> 2), `drag-track` into the
fixture keep-out (refused), and a kicad-cli round trip of a drawn arc (survives).

Verdicts: MATCHES = spec claim true in code; MISSING = claimed but absent or different;
EXTRA = shipped and not in the spec.

## Summary

| # | Claim (spec line) | Verdict | Sev |
|---|---|---|---|
| 1 | `add_graphic`/`add_text`/`add_zone`/`set_zone_outline` exist, node order measured (L119-126, L138-143) | MATCHES | — |
| 2 | Zone template is "full" incl. `priority` (L63-65) | MISSING (`priority`, `fill yes`) | Nit |
| 3 | `edit-zone` = delete+add keeping `filled_polygon` (L139-140) | MISSING (op is `set-zone-outline`/`replace`) | Nit |
| 4 | Keep-outs absolute in `_route_check`, exact message (L66-70, L146-148, L205-207) | MATCHES | — |
| 5 | Flags reach clients load.py -> document.py -> types.ts (L144-145) | MATCHES | — |
| 6 | Refill: `.bak`, barrier entry, BarrierError, idempotent, top-level `violations` (L71-77, L158-162, L208-210) | MATCHES | — |
| 7 | Refill: "ledger entries for THIS FILE deleted" (L74-76) | MISSING | Major |
| 8 | Refill: "endpoint under `_LOCK`" (L71-72) | MISSING (no such lock) | Major |
| 9 | Refill: "session epoch bumped" (L75-76) | MISSING (no epoch exists) | Nit |
| 10 | `MODEL_EDIT_OPS` gains the new pcb ops (L59-60, L114) | MISSING | Major |
| 11 | `allItems`/`itemsInBox` include zones (L112) | MISSING | Major |
| 12 | Selectability acceptance incl. "inspector shows it" (L197-198) | MISSING (inspector says "Zone" for graphics/texts) | Major |
| 13 | `PcbHit` lives in `types.ts` (L112-113) | MISSING (it is `scene.ts:10`) | Nit |
| 14 | editor.ts line refs 84-101/120/144/299/131 (L10-12, L110-112) | MISSING (stale numbers) | Nit |
| 15 | `obstacle_gap` polygon branch, `% 4` wrap (L146-147) | MISSING as written (poly in `shape_distance_to_segment`, `% len(corners)`) | Nit |
| 16 | `add_text(text, at, size, layer)` / `add_zone(..., keepout_flags)` (L120-121, L139) | MISSING (arg order / name) | Nit |
| 17 | ShapeTool kinds + keys G B O A P T Z K (L131-132, L150-156) | MATCHES | — |
| 18 | Parity 66/67/68 ticked, 69 ✗, 50 untouched (L78-81, L212-213) | MATCHES | — |
| 19 | S0 fixture numbers (440-pt fill, 122-127/110-115, 0 DRC) (L96-107, L211) | MATCHES | — |
| 20 | Files list "all touched, ~18" (L164-172) | MISSING (5 named files untouched, 6 touched files unlisted) | Nit |
| 21 | Graphics/text undo "add, edit, delete" (L201-202) | MISSING (no graphic/text edit op or UI) | Nit |
| 22 | Zone edit keeps the pour (L203-204) | MATCHES | — |
| 23 | Edge.Cuts acceptance (L199-200) | MATCHES | — |
| 24 | Full suite green (L214) | MATCHES | — |

## Findings

### M1 — `MODEL_EDIT_OPS` never gained the phase-5 ops (Major)
Spec L59-60 ("visible to the agent (`MODEL_EDIT_OPS` ops + `/model-items`)") and L114
("`MODEL_EDIT_OPS` gains the new op names for `pcb`"). Code: `scripts/netloom/netloom.py:1703-1717`
lists pcb ops `move-items, move-track-endpoint, delete-items, add-track, add-via, undo, redo`
only — no `add-graphic`, `add-text`, `add-zone`, `set-zone-outline`. `netloom.py` was last
touched 2026-10-25 (`3b52e29`), i.e. not by any phase-5 commit, so the model-edit gate rejects
those ops as "bad op" (`netloom.py:1848-1849`). The spec contradicts itself: L133-136 says the
agent vocabulary is deliberately unchanged, which is what shipped. Fix the spec, not the code —
unless agent-side drawing was intended, in which case this is the missing slice.

### M2 — zones are excluded from select-all (Major)
Spec L112: "`allItems`/`itemsInBox` include them". Code: `web/src/pcb/scene.ts:193-203` builds
`allItems` from footprints/tracks/vias/graphics/texts and carries the comment "Zones stay out:
they cannot be dragged"; `itemsInBox` (`scene.ts:205-233`) has no zone loop. `web/test/pcb-scene.test.ts:45-52`
asserts exactly that (`expect(items).not.toContain("z1")`). Graphics and texts are included;
zones are not. The behaviour is deliberate and defensible — the spec sentence is wrong.

### M3 — the inspector reports every graphic and text as a "Zone" (Major)
Spec L197-198: "click a graphic/text/zone ... selects it (`PcbHit.kind`), inspector shows it".
Hit testing is right (`scene.ts:180-190`; `web/test/pcb-scene.test.ts:30-43`), but the panel's
chain (`web/src/app/pcbWorkspace.ts:329-365`) is `fp -> track -> via -> else`, and the `else`
renders `<h2>Zone</h2>` only. Selecting an Edge.Cuts rect or a text therefore shows "Zone" with
net "—" and no layer/size/text. Also no e2e test clicks a shape to assert `PcbHit.kind`
(`web/e2e/pcb.e2e.ts` covers drawing a rect, drawing a keep-out and refill only), so the
acceptance box is met at unit level, not as written.

### M4 — refill never deletes this board's ledger entries (Major)
Spec L74-76: "ledger entries for THIS FILE deleted (`target == basename`; the ledger is
project-wide — never truncate)". Code: `scripts/netloom/view_api_v1.py:753-761` reads the ledger,
appends one `refill-barrier` entry and writes the whole list back. No filter, no delete. Effect
today is benign — the barrier entry is newest, so `undo_target` picks it and `edit_session.py:339-342`
raises (`no undo across the refill barrier — restore X.bak to go back`), mapped to a 400 at
`view_commands.py:581-586`; post-refill edits undo until they hit the barrier. But the ledger
keeps every pre-refill entry forever and `tests/test_view_api_v1.py:291-322` does not test the
deletion. Stated mechanism: absent.

### M5 — refill is not serialised; `_LOCK` does not exist (Major)
Spec L71-72: "endpoint under `_LOCK`". `scripts/netloom/view_api_v1.py` defines only `_CACHE_LOCK`
(L76) and `_STATE_LOCK` (L79); `refill_board` (`L715-768`) takes neither, and the route
(`L818-819`) calls it directly. The server is `ThreadingHTTPServer` (`netloom.py:3933`), so a
command write can land while `kicad-cli --save-board` is rewriting the whole file — the one
operation with no inverse. Note this is not unique to refill: `apply_commands` is unlocked too,
so the spec's claim is simply about an architecture that was never built. Highest-risk item
here, because refill is the destructive one.

### N1 — zone template is not "full" (Nit)
Spec L63-65 names `priority` and `layers[]` in the template. `pcb_model.py:1291-1333` emits
`layers` (keep-outs) / `net`+`layer` (pours), `uuid`, `name?`, `hatch`, `connect_pads`,
`min_thickness`, `keepout?`, `placement?`, `fill`, `polygon` — no `priority`, and the pour `fill`
lacks the `yes` token that pcbnew writes (`samples/rc_led_zone/rc_led_zone.kicad_pcb:887`).
Both are accepted by kicad-cli 10.0.7 and normalised on refill; I verified a newly added B.Cu
pour gains a `filled_polygon` after refill (fills 1 -> 2). The `priority` claim is wrong about
KiCad too — the pcbnew-authored fixture has no `priority` either.

### N2 — `edit-zone` was never the shipped op (Nit)
Spec L139-140: "`edit-zone` = delete+add carrying `filled_polygon` children". Shipped:
`set-zone-outline` (`pcb_model.py:1335-1353`, `view_commands.py:553-555`) via a `replace` op that
swaps only the `polygon` child and keeps every other child — strictly better than delete+add
(undo stays byte-exact, test at `tests/test_view_commands.py:291-326`). No `edit-zone` string
exists anywhere in `scripts/netloom`.

### N3 — no session epoch (Nit)
Spec L75-76: "session epoch bumped (stale undo refuses)". There is no epoch concept in
`scripts/netloom` (grep: only unrelated timestamp uses in `netloom.py:295`, `freshness.py:13`).
Undo refusal is the barrier entry alone. Outcome matches the acceptance box; the mechanism named
in the spec does not exist.

### N4 — `PcbHit` is in `scene.ts`, not `types.ts` (Nit)
Spec L112-113. `PcbHit` is `web/src/pcb/scene.ts:8-21` (with `zone?`, `graphic?`, `text?`);
`web/src/api/types.ts` only gained `Zone.flags` (`types.ts:279-289`).

### N5 — stale editor.ts line references (Nit)
Spec L10-12 and L110-112 cite `editor.ts:84-101` (`findHit`), `120/144/299` (guards), `131`
(kind inference). Live: `findHit` 95-125, kind inference 155-160, the zone drag guard 327.

### N6 — geometry wording (Nit)
Spec L146-147: "polygon branch in `obstacle_gap`, `% 4` wrap fix in
`shape_distance_to_segment`". `obstacle_gap` (`pcb_model.py:303-311`) has no polygon branch; the
fallthrough calls `shape_distance_to_segment` (`L283-297`), which handles poly pads and wraps
with `% len(corners)` (L293), not `% 4`. The fix is present and generalised; the sentence is not.
Keep-outs do not go through `obstacle_gap` at all — they are a separate absolute check
(`keepouts_from`/`keepout_hits`, `pcb_model.py:1471-1508`).

### N7 — signatures differ from the spec (Nit)
Spec L120-121: `add_text(text, at, size, layer)`; live `add_text(self, text, at, layer="F.SilkS", size=1.27, angle=0.0)`
(`pcb_model.py:1355`). Spec L139: `add_zone(points, net, layers, keepout_flags)`; live param is
`keepout=` (`pcb_model.py:1291`).

### N8 — the Files list is wrong in both directions (Nit)
Spec L164-172 claims "all touched, ~18" and names `netloom.py`, `pcb_edit.py`, `agent_core.py`,
`tests/test_drc_oracle.py`, `web/test/scene.test.ts`. None of those five is in
`git diff --name-only 13ba2cb^..45caaec`; their last commits are 2026-10-19/25/26. Unlisted but
touched: `web/src/pcb/shapes.ts`, `web/index.html`, `tests/test_pcb_model.py`,
`tests/test_view_api_v1.py`, `web/test/shapes.test.ts`, `web/test/pcb-scene.test.ts`. Actual:
20 code/test files + 5 fixture files; ~1,000 code/test insertions (the 3,886 total includes the
~2,900-line fixture). The size estimate L193 ("1,500-1,900 lines") is correspondingly high.

### N9 — "graphics/text edit" was never built (Nit)
Spec L201-202: "add, edit, delete each -> byte-exact after undo". `tests/test_view_commands.py:248-271`
adds five graphics and a text, then undoes six times and compares the whole file — add and
undo are real, "edit" is not: there is no edit op and no UI affordance to modify an existing
graphic or text (the zone equivalent is `set-zone-outline`). The acceptance box overstates.

### N10 — keep-out test uses the uuid, not a name (Nit)
Spec L205-207/68: `refused: keep-out <name> forbids <type>`. Code `view_commands.py:145-147`
uses `ko["name"] or ko["uuid"][:8]`; the S0 keep-out is unnamed, so a real refusal reads
`refused: keep-out 52db8ce1 forbids track` (I reproduced this with `drag-track`). Named
keep-outs print the name. The message template matches; `<name>` is a name-or-prefix.

## Shipped behaviour the spec does not mention (EXTRA)

- `add_graphic` also emits `(fill no)` for `gr_poly` (`pcb_model.py:1281-1283`). The spec's
  measured note (L121-123) covers line/arc/rect/circle only; poly is undocumented. kicad-cli
  accepts and round-trips it (verified: drawn arc/poly survive `--save-board`).
- Refill returns two extra fields beyond goal 5's list: `file`, `backup` (`view_api_v1.py:763-768`),
  and drops the temp dir only on the success path (`L733-751`), so a failed parse leaks `/tmp/refill-*`.
- Refill overwrites `<board>.bak` on every run (`L736`), so only the most recent pre-refill state
  is recoverable; two refills discard the original. Consistent with "unconditional", not with
  "state before it survives" (L32-33) read as the first refill's state.
- Keep-out geometry tests the centreline only (`keepout_hits`, `pcb_model.py:1500-1507`): a track
  whose stroke clips the outline but whose centreline stays outside is allowed, leaving it to DRC.
  Spec L70 covers this in spirit ("DRC stays the authority") but not in the "absolute" wording.

## What is actually true (spot-checked, not just read)

- `add_graphic`/`add_text`/`add_zone`/`set_zone_outline` exist and build the stated child order;
  a drawn rect matches pcbnew byte-for-byte in child order and `(fill no)`.
- Keep-outs are net-independent and clearance-independent in `_route_check`; `add-track`,
  `add-via` and `drag-track` all hit it; `force` bypasses; DRC then reports `items_not_allowed`.
- `tracks/vias/pads/copperpour/footprints` survive `load.py:313-320` -> `document.py:119-127` ->
  `types.ts:279-289`; the fixture parses as `{tracks:true, vias:true, pads:false, copperpour:true, footprints:false}`.
- Refill: `.bak` unconditional, barrier entry with empty forward/inverse, `BarrierError` surfaced
  as HTTP 400 with "no undo across the refill barrier", second run byte-identical (test + manual),
  `fills_before > 0`, `kicad_cli_version` read from the report's `kicad_version`.
- ShapeTool: 8 kinds in `shapes.ts:6`, `SHAPE_POINTS`/`isPolyLike`/`shapeOp`, toolbar buttons
  `web/index.html:75-83`, keys `g b o a p t z k` in `pcbWorkspace.ts:440`, poly/zone/keepout
  close on Enter or double click (`editor.ts:822-841`).
- Parity: rows 66, 67, 68 ticked with notes; 69 (`board setup: stackup, layers, net classes`) ✗;
  row 50 selection still lists zone (`docs/design/netloom-v6-parity.md:50,66-69`).
- Fixture `samples/rc_led_zone/` exists, 440-point fill, keep-out spans 122-127 x 110-115 with
  tracks/vias/copperpour `not_allowed`, and `kicad-cli pcb drc` reports 0 violations.
- Suites: `pytest -q` 236 passed; `vitest run` 45 passed.

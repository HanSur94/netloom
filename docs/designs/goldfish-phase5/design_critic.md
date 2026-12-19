# Design Critic — Phase 5 board shapes (BRAINSTORM)

Target: `docs/designs/phase5-board-shapes-brief.md`. Read-only critique; no
repo files touched. Numbers below were measured on this checkout, not estimated
(`kicad-cli 10.0.7`, `.scratch-autoroute/macropad.kicad_pcb`, 131 tracks, 41
vias, 2 GND pours).

## Blockers

### B1 — A pour is not an obstacle; "zone-aware clearance" as specified refuses legal routes

**Severity:** Blocker
**Evidence:** `docs/designs/phase5-board-shapes-brief.md:15-17,51-53`;
`web/src/pcb/scene.ts:206-258`; `netloomcore/board/document.py:119-125`;
`netloomcore/board/load.py:301-316`.

**Rationale:** A filled zone is *derived* geometry: KiCad recomputes it after
every edit, and a pour of another net yields — it opens a hole around the new
track. Routing a track across a GND pour is therefore legal, not a clearance
violation; the only illegal case is a keep-out (`tracks not_allowed`) or a
stale fill that was never refilled. The brief makes the fill a hard obstacle in
both stacks, which inverts that: on macropad the F.Cu GND pour outline covers
`(0.5,6)-(75.7,94.75)`, i.e. the whole board, so "other-net fill polygons are
obstacles" refuses *every non-GND route on F.Cu* — the router becomes unusable
on exactly the boards that have pours. It also makes shove meaningless: a pour
has no movable identity, so `_clearanceScan` returning a zone hit leaves the
shove planner (`web/src/pcb/editor.ts:598-620`) with nothing to push.

Mitigation: split the concept the brief runs together. Keep-outs (outlines,
static, no fill, few vertices) are hard obstacles in both stacks. Pours are not
obstacles at all — the existing refill→DRC path is what keeps them honest. If
any pour awareness is kept, it must be an explicit "refilled/stale" annotation
plus a warning, never a refusal.

### B2 — Client-side polygon clearance per probe kills the interactive router

**Severity:** Blocker
**Evidence:** `web/src/pcb/scene.ts:224-258`; `web/src/pcb/editor.ts:549-620`;
`web/src/pcb/walk.ts:64-70`.

**Rationale:** `clearance()`/`clearanceHit()` run on **every pointer move**
(`editor.ts:560-566,582`) and inside the walkaround `blocked()` callback, which
budgets 40,000 lattice expansions (`walk.ts:69`). `_clearanceScan` is a linear
scan over pads/tracks/vias with no spatial index. Measured with the real
macropad pour (6,922 vertices): one segment-vs-polygon scan is 0.66 ms, so
100 probes ≈ 66 ms per pointer move (≈15 fps) and a worst-case walkaround ≈26 s.
Two pours double it; a 4-layer board with pours on every layer quadruples it.
The current scan is fine at 131 tracks because it is arithmetic on a few dozen
items — that is not the same cost class as 7k-vertex polygons.

Mitigation: pours never enter the per-probe path (see B1). If a distant future
version needs pour occupancy, rasterize it onto the 0.25 mm lattice walkaround
already uses (`walk.ts:68`) and dilate by the required clearance at build time —
never per-probe edge iteration.

### B3 — Refill is not an undoable command and is not a no-op

**Severity:** Blocker
**Evidence:** `docs/designs/phase5-board-shapes-brief.md:14,49-50,57-58`;
`scripts/netloom/edit_session.py:98-121`; measured refill on macropad.

**Rationale:** The ledger stores semantic `forward`/`inverse` op dicts, not file
snapshots (`edit_session.py:98-121`), so `kicad-cli ... --refill-zones
--save-board` has no inverse op. Measured on an *unchanged* board: 1.15 s,
file grew 553,299 → 559,068 bytes, 16,670 → 16,722 lines, **4,894 changed
lines** — KiCad re-emits every fill polygon. So a refill is a whole-file rewrite
even when nothing changed, and the brief's "undo byte-exact" verification cannot
cover it. Storing a 553 KB snapshot per refill in the JSONL ledger is not an
option either.

Mitigation: declare refill derived-cache maintenance, not a ledger command —
outside undo, like KiCad itself (undoing a refill is not a user-facing action).
Scope the byte-exact test to zone/graphic commands only. Add a `stale fill`
flag on the document so the UI can say "pours out of date" instead of pretending
the file is current. Also note the version coupling this measurement exposes:
fills regenerate with the CLI's own algorithm, so a user whose KiCad differs
from the server's sees every pour change on their first refill.

## Majors

### M1 — Editing a zone outline leaves the old fill in place (stale copper)

**Severity:** Major
**Evidence:** `scripts/netloom/pcb_model.py:948-967` (existing `set-zone-net`),
`scripts/netloom/pcb_model.py:1114-1121`; `netloomcore/board/load.py:305-310`.

**Rationale:** `filled_polygon` children are written by the filler, not by the
editor. `_apply_set_zone_net` already rewrites a zone's net and leaves the fill
untouched, so the repo ships a stale-fill bug today (a GND zone renamed to VCC
keeps a fill computed with GND clearances). `edit-zone` on outline points would
be worse: fill outside the new outline, a clearance stack checking copper that
will not exist after the next refill, and a DRC that disagrees with the view.
The brief asks "stale fill?" nowhere.

Mitigation: every zone mutation must remove `filled_polygon` children in the
same op and mark the zone unfilled in the ghost/doc; the render then shows the
outline only until refill. That is one line of intent with a visible, honest
state, and it costs no new command.

### M2 — Keep-outs are modelled as a boolean with no constraint kinds

**Severity:** Major
**Evidence:** `netloomcore/board/load.py:314-315` (`keepout` = child presence);
`netloomcore/board/document.py:124`; `web/src/api/types.ts:284`;
`netloomcore/board/connectivity.py:98`; `docs/designs/phase5-board-shapes-brief.md:44-46`.

**Rationale:** A KiCad keep-out carries per-rule permissions (tracks, vias,
pads, copper pour, footprints, each `allowed`/`not_allowed`). The model reduces
it to `true/false`, connectivity skips keep-out zones entirely, and the brief's
`add-zone (... keep-out flag)` cannot express "blocks pours, allows tracks" —
which is the common case (a pour keep-out around an antenna or a mounting hole
where you still want to route). A keep-out written without explicit permissions
enforces nothing, so the risk is a drawn keep-out that DRC silently ignores:
the feature looks done and does nothing. There is also no fixture: zero
`(keepout` occurrences anywhere in this checkout.

Mitigation: payload = explicit per-kind flags with one documented default (all
copper) plus a UI "all copper" toggle on top; a parsed keep-out keeps the flags;
both stacks check the flags they act on (tracks/vias for routing, copperpour for
fills). Add a KiCad-authored keep-out fixture — hand-written s-expressions are
not evidence that KiCad accepts the node.

### M3 — Zone layers are plural; `add-zone` takes one layer

**Severity:** Major
**Evidence:** `netloomcore/board/load.py:301-305` (`layers` + `layer` fallback);
`scripts/netloom/pcb_model.py:262-266` (`layer_match` already handles `*.Cu`);
`docs/designs/phase5-board-shapes-brief.md:44-46`.

**Rationale:** Mounting-hole and board-edge keep-outs are the main keep-out use
case and are `(layers "F.Cu" "B.Cu")` or `*.Cu`. A single-layer `add-zone`
cannot create them, so the most common keep-out needs a second command edit or
is impossible. The read model, the document payload and `layer_match` all
already speak plural.

Mitigation: `add-zone`/`edit-zone` take `layers: string[]` from the start; it is
the same amount of code as a scalar and avoids a v2 of both commands.

### M4 — "Zone clearance in the same merge as zone drawing" is the wrong unit

**Severity:** Major
**Evidence:** `docs/designs/phase5-board-shapes-brief.md:70-75`;
`web/src/pcb/scene.ts:63-75` (`segPadGap` already does segment-vs-polygon);
`scripts/netloom/pcb_model.py:269-277` (`obstacle_gap`);

**Rationale:** The keep-out half is small and honest: a static polygon obstacle
that reuses `segPadGap` client-side and one new `obstacle_gap` branch
server-side, both with a handful of vertices. The pour half is a different
feature: it needs a new data structure (B2), a staleness policy and refill
coupling (B3, M1), and it is semantically wrong as a refusal (B1). Bundling
them means the cheap, correct half is blocked by the expensive, contested half,
and the merge cannot be reviewed on its own merits.

Mitigation: merge A = graphics/Edge.Cuts; merge B = zones (draw/edit/delete,
keep-outs with flags, refill, stale-fill state, keep-out obstacles in both
stacks). Drop pours-as-obstacles from phase 5; if it ever returns it belongs
with the router and the raster, in its own phase.

### M5 — "Zones selectable/editable in the inspector" conflicts with an existing deliberate exclusion

**Severity:** Major
**Evidence:** `web/src/pcb/editor.ts:120`, `:144`, `:299`;
`web/src/pcb/scene.ts:137-141`, `:146-172`.

**Rationale:** Zone hits are knowingly discarded on click (`hit.kind !== "zone"`
in three places) so a pour cannot swallow clicks on the copper beneath it, and
`allItems`/`itemsInBox` exclude zones entirely — select-all, box-select and the
inspector cannot reach a zone today. Flipping the exclusion makes every
pour-covered track, pad and via unselectable on F.Cu, which is a worse
regression than not editing zones in the UI.

Mitigation: name the policy in the brief before building it — KiCad's answer is
a click-through preference / modifier. Cheapest: zones are hit-testable only
when the zone layer is the active layer and nothing else is under the cursor, or
only via the outline edge (the existing `pointInPoly` on the *outline*, not the
fill). Either way, box-select and the inspector need a zone branch that the
brief currently assumes exists.

### M6 — `add-dimension` writes geometry nothing reads

**Severity:** Major
**Evidence:** `netloomcore/board/load.py:338-368` (zone, `gr_text`, `gr_*`; no
`dimension` head); `netloomcore/board/document.py:60-143` (payload has no
dimensions); `scripts/netloom/pcb_model.py:44` (`dimension` only in `ITEM_HEADS`).

**Rationale:** `ITEM_HEADS` lists `dimension`, so delete/undo plumbing accepts
it, but the document builder has no `dimension` branch: a created dimension
never appears in the payload, the canvas, the inspector or the ghost diff. It
also has zero routing/DRC value and the node is one of the fussiest in the
format (format/prefix/suffix/arrow/extension nodes). This is the clearest YAGNI
cut in the brief.

Mitigation: drop `add-dimension` from phase 5; keep `gr_line`/`gr_rect`/`gr_arc`
(Edge.Cuts + copper) and `gr_text`, which already have a read path
(`load.py:364-367`, `document.py:45-49`). If dimensions are wanted, add the read
path first and the draw command second.

### M7 — Two commands will set a zone's net (`set-zone-net` and `edit-zone`)

**Severity:** Major
**Evidence:** `scripts/netloom/pcb_model.py:1197-1201`, `:948-967`;
`docs/designs/phase5-board-shapes-brief.md:44-46`.

**Rationale:** `set-zone-net` exists today with its own ledger op, inverse,
ghost entry and validation. `edit-zone (outline points, net, keep-out)` adds a
second path for the same field. Two ops for one effect is the drift shape the
phase-4 review already called out for clearance: the undo semantics, the
dry-run and the client preview must each know both, and they will diverge in
what they invalidate (fill invalidation, per M1, would land in one and not the
other).

Mitigation: make `edit-zone` the only zone-field command and have it delegate
the net assignment to the existing `_apply_set_zone_net` body — one op kind,
one inversion, one place to drop `filled_polygon`.

## Nits

### N1 — Refill holds the global edit lock for ~1.2 s

**Severity:** Nit
**Evidence:** `scripts/netloom/view_commands.py:190-233` (`_LOCK` around apply);
measured 1.15 s refill.

**Rationale:** Any refill triggered from a command serializes behind every other
edit and vice versa. Acceptable at one user, but the UI needs a busy state and
the route must not be re-validated against a half-written board. Keep refill
inside the same lock deliberately (it writes the same file), just do not let the
toolbar fire it per edit.

### N2 — The "partial rules" refusal cannot see zone-specific custom rules

**Severity:** Nit
**Evidence:** `scripts/netloom/view_commands.py:112-118`;
`scripts/netloom/board_rules.py:232-277`, `:425-430`.

**Rationale:** `_dru_rules` records a rule in `dropped` only when a *constraint*
is unsupported or the condition fails to parse. A rule whose condition tests
`A.Type == 'Zone'` parses fine, never matches a track, and is not dropped — so
the guard that refuses non-force edits when the resolver cannot mirror DRC stays
silent while the zone clearance the user wrote in `.kicad_dru` is ignored. Pours
are commonly tuned this way (pour-to-track clearance as a custom rule).

Mitigation: when a custom rule's condition references a type/class the resolver
never evaluates for the item kind being checked, record it as dropped. Cheap:
the resolver already knows which fields it uses.

### N3 — Unknown obstacle kinds fail as a KeyError dressed up as a bad command

**Severity:** Nit
**Evidence:** `scripts/netloom/pcb_model.py:269-277`, `:214-233`;
`scripts/netloom/view_commands.py:218-222`.

**Rationale:** `obstacle_gap` falls through to `pad_shape(obs)` for anything
that is not `segment`/`via`, and `pad_shape` indexes `obs["at"]`/`obs["size"]`.
Adding zone dicts to `items()` without a new branch yields
`bad add-track command: 'at'` — a misleading error that will be debugged as a
client bug. Add the zone branch in the same commit that adds the data.

### N4 — The "DRC-clean oracle" cannot use the exit code

**Severity:** Nit
**Evidence:** `scripts/netloom/kicad_drc.py:76-77` (adds `--refill-zones`, no
`--save-board`, no `--exit-code-violations`); measured refill run on macropad:
`rc=0` with 42 violations reported.

**Rationale:** The refill run reports violations but exits 0 unless
`--exit-code-violations` is passed, and the existing wrapper returns
`EXIT_VIOLATIONS` when it *does* parse violations. The oracle must read the JSON
report of the same refill run (no second 1.2 s pass) and must not treat
"violations exist" as "refill failed" — mid-route boards always have violations.

### N5 — The server needs no zone payload at all; the client already ships every fill point

**Severity:** Nit
**Evidence:** `scripts/netloom/view_commands.py:119-122` (`m.items()` on the
in-process model); `scripts/netloom/pcb_model.py:665-681`;
measured document payload.

**Rationale:** Answering the question the brief leaves implicit: `_route_check`
runs inside the same process as the parsed board, so zone geometry costs zero
payload bytes server-side — it is a parse-side field, not a wire field. On the
client the document already carries every fill vertex: 221,212 of 543,573 bytes
(40.7% of the payload) for two pours on this small board. So "how big would the
payload get" is not a reason to split the stacks; the reason is B1/B2. Put that
sentence in the brief, otherwise the next reader assumes a geometry channel has
to be designed.

### N6 — Do not write an Edge.Cuts closure validator

**Severity:** Nit
**Evidence:** `netloomcore/board/document.py:100-108` (`outline_bbox` derived from
Edge.Cuts graphics).

**Rationale:** An unclosed or self-intersecting outline is a DRC error, and the
refill/DRC pass is already in the same feature. A hand-written topology check
would be a second, weaker oracle for a rule kicad-cli owns. Draw the lines, run
the same check, report the DRC message.

## Reduced scope the brief should adopt

1. Graphics/Edge.Cuts: `gr_line`, `gr_rect`, `gr_arc` + `gr_text`. No
   `add-dimension` (M6), no generic "any layer" art surface.
2. Zones: `add-zone`/`edit-zone`/`delete-zone` with `layers[]`, keep-out flags
   (M2), fill invalidation on every zone mutation (M1), `edit-zone` as the only
   net setter (M7).
3. Refill: derived-cache refresh outside the ledger (B3), stale-fill flag, DRC
   report from the same run (N4).
4. Keep-out obstacles in both stacks: yes, they are cheap and static. Pours as
   obstacles: no (B1, B2, M4).

# Phase 4 — Board rules and routing (design)

## 1. The Problem

The v6 PCB editor routes tracks today with one hard-coded clearance preview
(0.2 mm) and no knowledge of the project's own rules. Track width, via size
and clearance are set per board in `.kicad_pro` net classes and `.kicad_dru`
custom rules; the editor ignores all of it. Two consequences:

- The on-screen preview disagrees with what the project actually allows, so
  the user routes copper that the board's DRC rejects afterwards.
- Track dragging moves segments by translation only, breaking the
  45-degree postures pcbnew keeps, and blocked routes have no way around
  obstacles.

Goal state: the router resolves width, via size and clearance from the
project's own rules (preview and enforcement), D-drag keeps 45-degree
postures with byte-exact undo, and a blocked route walks around existing
copper or pushes one track out of the way — with kicad-cli DRC as the final
authority.

## 2. Overview

Two merges, both ending merge-ready per the parity-doc phase contract
(commands in `view_commands.py`, validated, undoable, agent-attributed;
oracle tests against kicad-cli where one exists; Playwright coverage):

- **Merge 1 — rules end to end + D-drag.** One rule resolution used by
  client preview and server enforcement; net-class width/via defaults;
  D-drag keeps 45-degree postures (tracks and vias) with byte-exact undo.
- **Merge 2 — walkaround + shove.** A* walkaround around copper and a
  single-level push-and-shove with an explicit ceiling; rule-sized vias;
  Playwright for both.

## 3. Terminology

- **D-drag**: the editor gesture that drags a placed track segment while
  keeping 45-degree postures (pcbnew's D key behavior).
- **Ledger**: the undo journal in `pcb_model`/`sch_model`; every edit is
  one ledger step and undo restores the file byte-exact.
- **Walkaround**: the router detours a blocked route around existing
  copper instead of crossing it.
- **Shove**: the router displaces one blocking track out of the way;
  single-level means exactly one track moves, no cascade.
- **Per-pair clearance**: KiCad resolves clearance per pair of copper
  objects as the maximum of the two nets' clearances; the editor must do
  the same or its preview disagrees with DRC.
- **Posture**: the router's policy of axis- and 45-degree-only track legs
  between clicked corners.
- **Corner smoothing**: the walkaround post-processing that drops
  intermediate waypoints when the shorter chord stays on postures and
  clear of copper.
- **Shove latch**: the per-gesture single shove candidate, recomputed on
  every pointer move and cleared when the route no longer conflicts.
- **`approx` flag**: payload marker that a custom rule was dropped or
  unsupported; when set, non-force edits are refused (section 6, merge-1
  item 3: dropped rules refuse non-force edits).

## 4. Goals

1. Preview and enforcement agree: the editor shows the same per-pair
   clearance, track width and via size the server will accept, both
   derived from `.kicad_pro` net classes and the routing subset of
   `.kicad_dru`.
2. D-drag on a segment keeps 45-degree postures; diagonals slide, not
   free-translate; vias drag axis-aligned. One ledger step, byte-exact
   undo.
3. A route blocked by copper walks around it (A*) with pcbnew-style
   45-degree output; where the walkaround is unreasonable, one track is
   shoved and moved back on undo; otherwise the edit is refused and the
   file left untouched.
4. kicad-cli DRC is the authority: oracle tests prove a compliant route
   is clean and a forced violation flags; the 400-refusal behavior
   change for violating edits is stated in the plan and merge notes.
5. Every suite green at each merge boundary: pytest, vitest, typecheck,
   vite build, Playwright e2e.
6. Parity doc rows 58-60 (merge 1) and 61 (merge 2) checked off;
   `netloom` skill re-synced to the merged state.

## 5. Non-Goals

- Differential pairs and length tuning / meanders (own phase-4.x pass).
- Cascade shove beyond one track; autorouter UI; zone editing, Edge.Cuts
  drawing, board setup (phase 5).
- Symbol/footprint editors.
- A general rules engine beyond the routing subset KiCad supports in
  `.kicad_dru`.

## 6. Technical Plan

### Current shape (already in the tree)

```
web editor (editor.ts RouteTool)
   │ payload lookups (editor.ts:196-222) ── diverges in 4 constants ──┐
   ▼                                                                  │
POST /api/v1/pcb/<rel>/add-track|add-via|drag-track (view_api_v1)     │
   ▼                                                                  │
view_commands.py ─ _route_check ─ board_rules.clearance_for(project)  │
   ▼ (CommandError → 400, force:true bypasses)                        │
pcb_model.py (ledger, byte-exact undo) ── netloomcore/sexpr.py ── .kicad_pcb
```

`board_rules.py` (421 lines): `RuleSet` loads `.kicad_pro` net classes +
patterns and the routing subset of `.kicad_dru` (clearance, track width,
via size; conditions over NetClass/NetName/Layer/Type; last matching rule
wins per constraint). `attach()` stamps the resolved rules onto PCB
documents; `summary()` builds the API payload. `editor.ts` consumes the
payload for live preview. Enforcement (`_route_check`) calls
`board_rules` directly; `doc.rules` is the payload-side summary object,
not the enforcement path.

### What changes (merge 1)

1. **Per-pair clearance.** `board_rules.clearance_for(project, net_a,
   net_b, layer, kind)` returns the maximum of both nets' clearances
   (KiCad pair semantics). `_route_check` passes the obstacle's net; the
   editor preview applies the same max per obstacle (the per-obstacle
   pattern already exists at editor.ts:588).
2. **One payload table.** Replace `by_net` (layer-less) and
   `layer_rules` (net-blind) with one server-resolved per-(net,layer)
   table. The client reads only this table; it stops re-deriving rules.
   The four divergent default constants (board_rules DEFAULTS 0.2,
   client.ts, editor.ts 0.25, view_commands.py:236 0.25) become one set;
   the other three copies are deleted.
3. **Dropped rules refuse, not warn.** `_load` records every dropped or
   unsupported rule. When any rule was dropped, `_route_check` refuses
   (400) unless `force: true`; `approx` in the payload is the signal the
   client shows and the server enforces. A broken `.kicad_dru` degrades
   to `DEFAULTS` without killing the API (`attach()` inside
   `document()`'s try/except, `sources` reflect what parsed).
4. **Vias: both layers + hole.** Via clearance checks F.Cu and B.Cu and
   the drill (drill/2 + clearance), not just the placed layer.
5. **D-drag.** Slide the grabbed segment keeping 45-degree postures
   (neighbors' shared corners follow — the existing drag logic), drag
   vias axis-aligned; one ledger step; undo oracle is byte-exact file
   equality. No split-at-grab (parity row 60 does not require it; add
   only if a parity gap shows in practice).
6. **Attribution.** The API passes the acting agent id (request field)
   into `apply`; the ledger stores it; tests assert it. Current state:
   edit_session.py generates random `s-<hex8>` sessions and the API
   passes no actor — both must go.
7. **kicad-cli DRC oracle tests.** Compliant route against the sample's
   net classes is clean (`kicad-cli pcb drc` exit 0, zero
   clearance/tracks_crossing markers); a deliberately too-close
   cross-net fixture flags by marker name.
8. **Suite first.** Before feature work: re-run pytest and record the
   result with the kicad-cli version. The suite currently drifts
   (208/1 vs 209/209 across kicad-cli 10.0.6/10.0.7 on
   `test_erc_positions_land_on_pins`); pin the kicad-cli version or fix
   the oracle constants as step one.
9. **Hygiene.** Gitignore untracked junk (`.gjc/`, `.netloom-inbox/`,
   `*.lck`); `git add` the untracked sources (board_rules.py, walk.ts,
   the routing test files); pin the working Node version (build fails
   under Node 25, passes under 22).

### What changes (merge 2)

> Superseded 2026-10-26: the authoritative merge-2 plan is section 8
> "Merge 2 — walkaround + single-level shove". The items below are kept
> only as the original brainstorm sketches.


10. **Interaction contract.** Walkaround triggers when an A* detour
    exists within the 40k-node bound; shove triggers only when
    walkaround fails; `shove: {track_uuid, dx, dy}` rides in the same
    ledger step; fallback chain is walkaround → shove → 400 refusal
    with a human-readable message and the file untouched.
11. **Walkaround.** Keep the A* (walk.ts) but fix before shipping: heap
    for the open set (no re-sort per expansion); bbox prefilter for
    neighbour checks — add a spatial index only when a 40k-node board
    measurably janks. Post-process the path to 45-degree postures with
    per-diagonal re-validation; `# ponytail:` header keeps the
    single-level ceiling documented.
12. **Shove.** Single-level push with the endpoint guard: refuse to
    shove a track whose endpoints are pad/via-attached (a shove must
    never open a circuit). Shoved tracks are cross-checked against each
    other, not just uuid-exempted; undo restores byte-exact (oracle:
    full-file equality).
13. **Playwright.** e2e for walkaround (blocked route detours), shove
    (one track moves, undo restores), via placement with rule-sized
    diameters, on top of the existing width-preset and D-drag specs.

### Data flow after merge 1

```
.kicad_pro + .kicad_dru ── RuleSet (server, exception-proof) ──┐
                                                               ▼
                             summary() per-(net,layer) table ── editor.ts preview
                                                               ▼
                             add-track/add-via/drag-track ─ _route_check (per-pair max)
                                                               ▼
                             pcb_model ledger ── netloomcore/sexpr.py ── kicad-cli DRC (authority)
```

## 7. Alternatives Considered

- **Full push-and-shove with cascade now.** Rejected: the largest item
  of the parity plan; shipping it inside an already-red diff risks never
  landing anything. Single-level shove with the documented ceiling
  covers everyday routing; cascade is phase 4.x.
- **Client-side rule resolution as the source of truth.** Rejected: the
  server must refuse violations regardless of what the client thinks;
  two implementations already drifted (layer_rules semantics, four
  default constants). One server-side resolver feeding one payload is
  the smallest correct split.
- **Full KiCad condition grammar (regex conditions, specificity
  ladder).** Rejected for this phase: the routing subset with
  last-match-wins covers net-class/drc usage today; dropped rules now
  refuse edits instead of silently diverging. Full grammar only if
  boards using regex conditions actually show up.
- **Raw A* output (8-direction staircases) without post-processing.**
  Rejected: board quality and file bloat; pcbnew users expect 45-degree
  postures. Post-processing with per-diagonal DRC re-validation is
  cheaper than a smarter search.
- **Track-drag as pure translation shipped as-is.** Rejected: it breaks
  postures pcbnew keeps; the slide logic is small once the neighbours'
  shared-corner logic exists.
- **One big merge-ready commit for all of phase 4.** Rejected by the
  review swarm: rules+drag is verifiable now, walkaround/shove needs
  its own oracles; two merges keep each reviewable.

## 8. Detailed Implementation Plan (delta against the live tree)

Verified starting state (2026-10-25, uncommitted WIP +458/-40 plus
untracked board_rules.py/walk.ts/test files):

- Root-cause fixes already IN: `import board_rules` at
  view_api_v1.py:56; `DEFAULTS` name key at board_rules.py:31-34.
- Server shove + one-step undo implemented and tested
  (view_commands.py:234-284, test_routing_commands.py:57-76);
  walkaround + shove wired in editor.ts:565-594; payload lookups in
  editor.ts:196-222.

### Merge 1 — rules end to end + D-drag

1. `pytest -q` with `kicad-cli --version` recorded; fix or pin the
   `test_erc_positions_land_on_pins` drift (208/1 vs 209/209 across
   kicad-cli 10.0.6/10.0.7) — first step, no feature work before green.
2. `scripts/netloom/board_rules.py`: per-pair `clearance_for(project, a, b,
   layer, kind)`; drop-recording in `_load`; per-(net,layer) table in
   `summary()`; `approx` flag; single `DEFAULTS` set stays canonical.
3. `scripts/netloom/view_commands.py`: `_route_check` takes the obstacle's
   net and applies the pair max; via = both layers + drill; refuse
   (400) when rules were dropped unless `force`; delete the divergent
   default constant at :236; D-drag slide + axis-aligned via drag (no
   split-at-grab).
4. `scripts/netloom/view_api_v1.py`: keep the import fix; `attach()` inside
   the try/except; pass the acting agent id into `apply`.
5. `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/pcb/editor.ts`:
   consume the per-(net,layer) table; delete client-side default
   constants and the rules re-derivation; via preview shows the
   resolved diameter; D-drag sends `force: true` (user gesture).
6. Tests:
   - `tests/test_board_rules.py`: no-`.kicad_pro` project; broken
     `.kicad_dru` degrade; dropped-rule refusal + `approx` flag;
     per-pair max case.
   - `tests/test_routing_commands.py`: diagonal-slide assertions,
     axis-aligned via drag, byte-exact undo equality.
   - NEW `tests/test_drc_oracle.py`: kicad-cli DRC oracle — compliant
     fixture clean (exit 0, zero markers), forced violation flags;
     skip when kicad-cli absent.
   - Playwright: extend D-drag and width-preset specs with a
     preview==enforcement assertion (previewed value equals the
     accepted value on both e2e fixture projects).
7. `docs/design/netloom-v6-parity.md`: tick rows 58 (clearance), 59
   (width/via), 60 (drag track/via); state the 400-refusal behavior
   change for API callers in the merge notes.
8. `.gitignore` + `git add` the untracked sources and test files; pin
   the Node version note in the repo docs.

### Merge 2 — walkaround + single-level shove

> Superseded 2026-10-26 by the merge-2 brainstorm
> (`docs/designs/merge2-walkaround-shove-brief.md`, 6-lens Goldfish
> swarm) and corrected by the Stage 5-7 review (see
> `docs/designs/goldfish-merge2/`). This section is authoritative.

1. **Commit path** (`web/src/pcb/editor.ts` RouteTool). The paths that
   commit raw `posture()` legs today are click, dblclick, and
   anchor-finish — all three must commit `this.live`; Enter already does;
   V inserts a via and is not a finish path. After corner smoothing, the
   first/last waypoint re-anchors to the clicked pad/via point
   (`scene.anchor` precedent), then the end chord is re-validated against
   the `blocked` closure; if it fails, the lattice endpoint is kept — a
   detour never lands arbitrary-angle copper off its pad.
2. **Corner smoothing** (`web/src/pcb/walk.ts`, owns the procedure).
   Staircase waypoints are smoothed by iterating: skip W[i+1] when the
   chord W[i]..W[i+2] is axis- or 45-aligned AND passes the existing
   `blocked` closure; otherwise keep W[i+1]. Output stays within
   `posture()`'s axis/45 constraints, so the existing clearance check
   validates every smoothed segment unchanged.
3. **Shove** (`scripts/netloom/view_commands.py`). Schema narrows from the
   current <=16 entries including vias to exactly one track entry
   (`len(shove) <= 1`, no vias). Primitive: a helper
   `_shove_segment(model, uuid, dx, dy)` extracted from `_drag_track`'s
   move that drags the shared endpoints of touching segments, WITHOUT
   force semantics — the shove's own guards (locked target, pad/via-
   attached endpoints) refuse regardless of the caller's force flag;
   force governs the route clearance check only. dx/dy clamped to ±25 mm
   (a new bound at the shove command; `_num` otherwise allows ±10000).
   The moved-vs-new-route cross-check compares the shoved track's final
   segment against the new route's segments with the pair clearance and
   refuses regardless of force. No Edge.Cuts containment machinery.
4. **Interaction contract + shove preview.** Walkaround triggers when a
   detour exists within the 40k-node bound — the bound is the only
   ceiling (no detour cost cap; the consent click gates absurd detours).
   Shove engages only when walkaround fails and exactly one blocker
   passes the guards. The client mirrors the lock/endpoint guards before
   offering a shove (endpoint attachment from the doc's pads list), and
   `Track.locked` joins the board document payload (one field, owned by
   the board document builder) — an offer the server would refuse is
   never shown. The displaced track position renders pre-commit
   (`render.ts`), and the status line names the required action: "shoved
   a <net> track aside — click again to commit the route with the shove".
   A route commit never moves other nets' copper without that flagged
   state. Otherwise 400 refusal, file untouched. The shove latch is
   recomputed per pointer move and cleared when the route is clean.
5. **All-or-nothing batches** (`scripts/netloom/view_commands.py` +
   `view_api_v1.py`). The server pre-validates the whole command batch in
   a throwaway dry model (`EditModel.dry`, `preview_move` precedent)
   before the real apply; `apply()` rejects the batch with one 400 when
   any command fails the dry run. No rollback-via-undo, no two-pass on
   the live model.
6. **Walkaround performance** (`web/src/pcb/walk.ts`). Binary heap for
   the open set, a closed set so visited nodes never re-expand (today
   stale nodes re-expand and burn the 40k budget), bbox prefilter for
   neighbour checks; the routing grid constant gets one owner (walk.ts
   imports GRID from editor.ts). The spatial index ships only if the
   pointer-move handler measures over 16 ms on the 40k-node synthetic
   fixture — measured by a `performance.now()` wrapper around the move
   handler, max per gesture logged once per route in the e2e perf check,
   threshold recorded in the walk.ts ponytail header.
7. **Verification.** `tests/test_routing_commands.py`: heap output,
   corner-smoothing output, guard refusals (locked / pad-attached /
   via-attached), shove byte-exact undo oracle (full-file equality).
   `tests/test_drc_oracle.py`: committed detour DRC-clean (no
   unconnected_items). `web/e2e/routing.e2e.ts`: walkaround commits the
   detour, shove moves one track + undo restores, rule-sized via, shove
   preview/status UI.
8. **Docs.** Parity row 61 ticked with the single-level ceiling note;
   phase-4-done paragraph; `netloom` seams re-synced; zones-blindness
   recorded as phase-5 scope.

### Acceptance checklist (whole phase)

- [ ] pytest / vitest / typecheck / build / Playwright all green on
      both merges, with the kicad-cli version recorded.
- [ ] Per-pair clearance: a cross-net fixture pair resolves to the
      max of the two nets' clearances, both in `_route_check` and the
      editor preview.
- [ ] Preview == enforcement on every sample board and e2e fixture
      (byte-equal values, not just matching kinds).
- [ ] kicad-cli DRC oracle: compliant fixture clean (exit 0, zero
      clearance/tracks_crossing markers), violation fixture flagged.
- [ ] D-drag: horizontal and diagonal slide keep 45-degree postures
      (coordinate asserts on a 3-segment fixture); via drag
      axis-aligned; undo byte-exact.
- [ ] Walkaround: detour is 45-degree postured and DRC-clean; shove:
      one track moves, pad/via-attached tracks are refused, undo
      restores byte-exact.
- [ ] Dropped/unsupported rules: edits refused (400) unless `force`,
      `approx` visible in the payload.
- [ ] A broken `.kicad_dru` degrades to defaults; no server crash.
- [ ] Ledger entries carry the acting agent id.
- [ ] Parity rows 58-60 / 61 checked off; merge notes state the
      400-refusal behavior change; `netloom` skill re-synced.

## 9. Risks & Limits

- **Single-level shove**: one track moves, no cascade; documented
  ceiling, upgrade path is cascade shove (phase 4.x).
- **40k-node walkaround bound**: boards above the bound get a refusal
  message, not a hang.
- **Routing-subset rules**: conditions outside the supported subset
  refuse edits (conservative) rather than silently accepting; full
  grammar is future work.
- **kicad-cli version drift**: oracles are sensitive to kicad-cli
  versions (ERC units changed between 10.0.6 and 10.0.7); the version
  is pinned and recorded per run.
- **400-refusal migration**: scripted callers that placed copper near
  other nets now get 400 without `force: true`; stated in merge notes.

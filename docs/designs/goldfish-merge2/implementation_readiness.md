# Goldfish — Implementation Readiness (merge 2: walkaround + single-level shove)

* **Persona:** egm-implementation-readiness, Mode BRAINSTORM (gap analysis: current tree -> merge-ready)
* **Date:** 2026-10-26
* **Basis:** brief `merge2-walkaround-shove-brief.md`, phase-4 design items 9-13 and acceptance checklist, live tree at f5e6f7e. Verified live: `tests/test_routing_commands.py` 8/8 pass, vitest 33/33 pass. Parity row 61 still unchecked, as expected.

## Verdict

The merge is finishable and the wiring from merge 1 holds, but the tree is
not close to merge-ready. Three trust-boundary holes in the shove path, a
missing post-processing stage that the brief makes a hard requirement, and a
live client bug that commits unwanted shoves stand between the current tree
and the acceptance checklist. Estimated remaining work: 2-3 focused days,
in the order given at the bottom.

## Findings

### [Blocker] 1. No 45-degree post-processing — the client commits raw staircases today

* **Evidence:** `web/src/pcb/walk.ts` `walkaround()` returns the raw
  8-direction grid path (lines 69-77). `web/src/pcb/editor.ts` line 580
  assigns that path straight to `live`; `finish()` (line 666) commits every
  grid point as `add-track` points. No smoothing/diagonalizing helper exists
  anywhere in the tree. Brief key decision 2: "no committed staircases."
* **Rationale:** Every walkaround commit today produces 0.25 mm staircase
  segments — the exact output the merge exists to prevent. It also collides
  with `MAX_POINTS = 256` in `view_commands.py` (line 35): a detour longer
  than 255 grid steps (~64 mm at 0.25 mm grid, nothing near the 40k-node
  ceiling) is 400-refused mid-gesture. Post-processing is not polish; it is
  what makes the commit path fit the server schema.

### [Blocker] 2. Endpoint guard missing on both client and server — shove can silently open a circuit

* **Evidence:** `editor.ts` lines 589-606 pick the first blocking track and
  plan a translation; nothing checks whether that track's endpoints sit on
  pads or vias. `view_commands.py` `_add_track` shove branch (lines 287-310)
  translates start/end unconditionally; `_route_check` only measures
  clearance, never connectivity.
* **Rationale:** Shoving a pad- or via-attached track detaches it from its
  anchor. The board saves cleanly, DRC clearance stays silent, and the net
  is open. The brief (goal 2) and phase-4 checklist ("pad/via-attached
  tracks are refused") both make the guard mandatory. `m.items()` already
  returns pads with `at` (pcb_model.py line 681), so the server guard is a
  lookup in the existing shove branch, not new plumbing. Same-net
  corner-joint detaches (track-to-track, no pad) remain unguarded even
  after this — an accepted ceiling the merge notes must name.

### [Blocker] 3. Server never cross-checks shoved tracks against each other or against the new route

* **Evidence:** `_route_check` removes every target uuid from the obstacle
  list (view_commands.py lines 121-122) and only checks targets against
  obstacles. Shoved tracks are targets, so: (a) two shoved tracks are never
  checked against each other; (b) the new route is never checked against a
  shoved track's *new* position. The client's `clearOfLeg`/`clearOfRest`
  checks (editor.ts lines 599-600) are the only thing standing between a
  hand-crafted `shove:` payload and committed overlapping copper.
* **Rationale:** `view_commands.py` is the trust boundary — its own
  docstring says agent callers send JSON directly. The schema accepts up to
  16 shove entries (line 280) while the UI only ever sends one. An agent
  (or a stale client doc) can shove a track into the new route or into
  another shoved track and the server commits it. Fix: in `_route_check`,
  re-add moved targets as obstacles for the other targets (or a pairwise
  target-vs-target pass). Cheap; the collision machinery already exists.

### [Major] 4. Stale-shove bug: `this.shove` latches and is committed even when the conflict disappears

* **Evidence:** `editor.ts` sets `this.shove` inside `move()` (line 602)
  and only clears it in `cancel()`/`finish()`. The search loop is guarded
  by `!this.shove` (line 589), so once latched it is never re-evaluated. If
  the user then moves the cursor somewhere with no conflict, `ok` is true,
  the shove branch is skipped — and `finish()` (line 673) still attaches
  the stale shove to `cmds[0]`.
* **Rationale:** The server will happily move a track that nothing collides
  with (its `_route_check` passes because the shoved position is legal).
  Result: an unsolicited, hard-to-notice board edit on every route that
  briefly touched a blocker. The interaction contract (shove only when
  walkaround failed *and the conflict persists at commit*) must be enforced
  client-side by recomputing or clearing the shove on every `move()`.

### [Major] 5. Walkaround performance: sorted-array open set plus full-board scan per neighbour per pointer-move

* **Evidence:** `walk.ts` line 63 re-sorts the whole open set every
  expansion (O(n log n) per pop, up to 40k pops). The `blocked` callback
  (`editor.ts` line 577) calls `scene.clearance`, which is an O(pads +
  tracks + vias) full-board scan (`scene.ts` `_clearanceScan`, lines
  224-256) with no bbox prefilter. Worst case per pointer move: 8 x 40k
  neighbour probes x full-board scan.
* **Rationale:** This is the freeze risk the brief names, and it is also an
  e2e flakiness source: Playwright pointer moves trigger the search
  synchronously, so a busy fixture board turns into timing-dependent test
  runs. Phase-4 item 9 already pins the fix (binary heap, bbox prefilter in
  the blocked callback, spatial index only if measured jank). The heap is
  ~20 lines; the prefilter is a per-obstacle bbox check against the segment
  bbox inflated by clearance. No new dependencies.

### [Major] 6. Byte-exact undo oracle missing for shove

* **Evidence:** `tests/test_routing_commands.py`
  `test_shove_moves_the_obstacle_in_one_step` (line 57) asserts track count
  after undo — not file bytes. The drag-track test (line 107) shows the
  byte-exact pattern (`open(pcb).read() == original`) but it was never
  applied to the shove path.
* **Rationale:** Brief key decision 4: "oracle-asserted for shove too." The
  shove ledger step is two `set-track-end` ops plus `add-segments`; float
  round-tripping through sexpr serialization is exactly the place
  byte-exactness silently breaks, and track count would still pass. One
  more assertion block in the existing test closes this.

### [Major] 7. Verification path for "detour DRC-clean" is unpinned, and three e2e tests are missing

* **Evidence:** `tests/test_drc_oracle.py` covers baseline-clean and
  forced-violation only — no detour test. `web/e2e/routing.e2e.ts` has 3
  tests (width preset, D-drag, rules table); the brief's goal 4 requires
  Playwright for walkaround, shove, and rule-sized vias. None exist.
* **Rationale:** The walker is TypeScript and the DRC oracle is Python; the
  design doc says "walkaround detour is DRC-clean" without saying how the
  path crosses the language boundary. The lazy correct path: the e2e
  walkaround test commits a real route through the UI, then calls the
  check API and asserts zero clearance errors — one test covers both the
  Playwright requirement and the oracle requirement. This decision should
  be pinned in the brief before implementation, not discovered by the
  implementer.

### [Major] 8. Walkaround endpoints are grid-snapped, not the actual anchors

* **Evidence:** `walk.ts` lines 45-50 round start/target to the 0.25 mm
  lattice and the returned path begins/ends at the snapped points. The
  caller splices this between `this.last()` and the committed run —
  `finish()`'s 1e-6 dedupe (line 669) keeps a micro-segment of up to
  ~0.18 mm at each joint.
* **Rationale:** Micro-segments at anchor joints are DRC-invisible but
  produce ugly geometry and can fail the 45-degree posture assertion the
  merge must add. The post-processing stage must restore exact endpoints
  (start at `a`, end at `b`) after diagonalizing.

### [Nit] 9. Shove is attached to `cmds[0]` regardless of which run collided

* **Evidence:** `editor.ts` line 673. With vias mid-route the blocking
  track can belong to a later run/layer; the shove rides on the first
  add-track. Harmless to the server (uuid-keyed) and silently dropped if
  `cmds` is empty.
* **Rationale:** Works, but couples unrelated commands and hides intent.
  Attach the shove to the run whose layer the blocker is on, or document
  the cmds[0] convention.

### [Nit] 10. Server shove cap of 16 entries exceeds the single-level scope

* **Evidence:** `view_commands.py` line 280.
* **Rationale:** The decided scope is exactly one shoved track. Tightening
  the cap to 1 shrinks the attack surface behind finding 3; leaving it at
  16 is acceptable only if the cross-check lands. Either way, note it.

### [Nit] 11. Docs/skill tail work is still open

* **Evidence:** `docs/design/netloom-v6-parity.md` row 61 still unchecked; no
  phase-4-done paragraph; `netloom` skill not re-synced (heap+prefilter
  walkaround, endpoint guard, shove refusal behavior).
* **Rationale:** Required by brief goal 5 and phase-4 item 13. Mechanical,
  but it is part of "merge-ready," not an afterthought.

## What "merge-ready" means concretely

Suites that must pass (merge-1 baseline plus new tests): pytest (220 + the
new shove-undo/guard/cross-check tests), vitest (33 + post-processing
tests), typecheck, build, e2e (50 + walkaround/shove/rule-sized-via tests),
with the kicad-cli version recorded in the merge notes.

Where the pieces live:

* **45-degree post-processing:** new exported function in `walk.ts` (merge
  collinear points, diagonalize staircase runs into 45-degree legs, restore
  exact endpoints). Pure geometry, unit-tested in `web/test/routing.test.ts`
  next to the existing walker tests.
* **Per-diagonal re-validation without per-move API calls:** client-side in
  `RouteTool.move()` — after post-processing, run each *new* diagonal leg
  through the existing `legGaps()`/`scene.clearance` pair-clearance path and
  reject legs that fail (fall back to refusal, per decision 2 — never commit
  an unvalidated diagonal). The server then re-validates every committed
  segment once, at commit, through the existing `_route_check` loop over
  point pairs (view_commands.py lines 311-314). One API call per route, zero
  per move. The re-validation matters because diagonalization changes the
  swept geometry — a diagonal can clip an obstacle the staircase cleared.
* **Endpoint guard:** `editor.ts` shove search (skip pad/via-attached
  tracks, via `scene.anchor`/pad lookup) plus the authoritative refusal in
  `_add_track`'s shove branch using `items()["pads"]` and `items()["vias"]`
  proximity on the target's endpoints -> 400, file untouched.
* **Cross-check:** `_route_check` gains a pass where moved targets are
  obstacles for the other targets.

## Remaining work, in order

1. `walk.ts`: binary heap open set; bbox prefilter in the blocked callback
   (scene side); post-processing with endpoint restore + per-leg
   re-validation hook. vitest: 45-degree asserts, endpoint fidelity, ceiling
   test stays.
2. `editor.ts` RouteTool: consume the post-processed detour; re-validate
   each diagonal leg; fix the stale-shove latch (recompute per move, clear
   when `ok`); keep the status-text hooks for e2e.
3. `view_commands.py`: endpoint guard refusal; target-vs-target
   cross-check; keep the one-ledger-step `m.edit` shape.
4. pytest: shove byte-exact undo oracle; endpoint-guard refusal
   (pad-attached, via-attached); cross-check refusals. Existing 8 stay
   green.
5. e2e: walkaround commit (assert 0/45/90-degree committed segments + check
   API reports zero clearance errors — doubles as the DRC oracle); shove
   commit (obstacle moved, undo restores); rule-sized via mid-route on a
   class-routed net. Keep fixture geometry small to bound the A* and avoid
   timing flakiness; assert on polled status text, not fixed sleeps.
6. Parity row 61 (with the single-level ceiling note), phase-4-done
   paragraph, `netloom` skill re-sync, merge notes stating the 400-refusal
   behavior for pad-attached shoves.

## Merge-risk flags

* **Undo byte-exactness:** mechanism proven by the drag-track oracle, but
  unproven for the shove op mix until finding 6's test lands. Low risk,
  unverified — do not merge on the track-count assertion alone.
* **40k-node ceiling:** stays documented as the refusal path; after the heap
  lands the ceiling is hit rarely enough that the existing "walkaround
  failed" status suffices. Without the heap, the ceiling is also the e2e
  flake generator.
* **Endpoint-detach edge cases:** pad/via-attached covered by the guard;
  same-net corner joints (track-end on track-end) still detach silently.
  Accepted ceiling — name it in the merge notes or extend the guard.
* **e2e flakiness:** pointer-move-driven A* plus status-text assertions are
  timing-sensitive on CI; mitigate with tiny fixture geometry and polled
  assertions. The existing `until()` helper pattern is the right shape.

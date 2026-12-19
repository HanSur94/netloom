# Goldfish Re-Audit (Stage-7 resolution check) — merge-2 corrected section

Persona: egm-design (Design Critic), Mode: REVIEW (re-audit).
Target: `docs/designs/phase4-board-rules-routing.md` lines 259-330.
Baseline: `goldfish-merge2/goldfish_review_report.md` (12 fixes, Status: resolved)
and the Stage 5-7 reports in the same directory.
Code verified live: `web/src/pcb/editor.ts`, `web/src/pcb/walk.ts`,
`web/src/pcb/scene.ts`, `scripts/netloom/view_commands.py`,
`scripts/netloom/view_bulk.py`, `scripts/netloom/edit_session.py`.

## Findings (stress test of the corrected design)

### R1 — [Blocker] Re-anchor after smoothing ships arbitrary-angle end chords that were never posture- or closure-validated; the fix contradicts the merge's own acceptance criterion

- **Evidence:** phase4-board-rules-routing.md:282-284 ("After corner
  smoothing, the first/last waypoint re-anchors to the clicked pad/via
  point") vs :285-289 (smoothing validates chords only when axis/45-aligned
  AND `blocked` passes) vs :345-346 (acceptance: "detour is 45-degree
  postured"). walk.ts:45-50 (path endpoints are snapped lattice points);
  editor.ts:577 (the `blocked` closure is clearance-only and runs at trigger
  time, before re-anchor).
- **Finding & Recommendation:** The two fixes interact in the wrong order.
  Smoothing runs on the snapped-lattice path and validates each retained
  chord (axis/45 + blocked). Re-anchoring then replaces W[0]/W[-1] with the
  true pad/via point, which is off-lattice (footprint pad centres are not on
  the 0.25 mm grid). The two end chords become arbitrary-angle segments that
  were never passed through `blocked` and are not axis/45-aligned. The server
  cannot catch the posture violation — `_route_check` is clearance-only
  (view_commands.py:102-163) — so committed copper violates the phase's own
  45-degree goal (doc :60-61, :67) and the acceptance checklist as written.
  Fix: either re-anchor before smoothing, or (better) after re-anchor
  re-validate the two end hops — they must be axis/45-aligned AND pass the
  `blocked` closure; on failure, keep the snapped endpoint and refuse / fall
  through to shove/400. State that the end chords are part of the validated
  path.

### R2 — [Major] The re-anchor condition is vacuous, and the original fix's re-validation/refusal clause was dropped during resolution

- **Evidence:** doc :283 ("when within one grid step");
  goldfish_review_report.md item 1 — the accepted fix text read "re-validate
  both end hops against the blocked closure, and refuse (fall through to
  shove/400) when either fails"; that clause does not appear in the corrected
  section.
- **Finding & Recommendation:** When the click anchored (scene.anchor),
  walkaround snaps the target to at most sqrt(2)/2 grid steps from it — the
  "within one grid step" condition is always true, a tautology, and its
  implied else-branch (no re-anchor) is dead code. When the click did not
  anchor (free space), there is nothing to re-anchor to. The part of the fix
  that carried the failure behavior — re-validate the end hops and refuse —
  was silently dropped. The section therefore specifies no behavior for the
  failure mode the fix exists to prevent. Restore the re-validation and the
  refuse/fall-through path, or state explicitly that end hops are re-checked
  where they are committed.

### R3 — [Major] The moved-vs-new-route cross-check's force interplay is unclassified — `force: true` can shove copper into the route

- **Evidence:** doc :294-296 ("force governs the route clearance check only")
  vs :297-299 (cross-check "with the pair clearance"); view_commands.py:110-111
  (`_route_check` returns immediately when force is set; the moved track rides
  `targets` at :313-314, so today force skips every check on it).
- **Finding & Recommendation:** The cross-check is a pair-clearance check of
  the moved track against the new route — the doc does not say whether it is
  a shove guard (force-immune, like the locked/endpoint guards) or a route
  clearance check (force-governed). An implementer following the doc places
  it in `_route_check`, where `force: true` bypasses it — and the API is
  agent-facing, so agents send force. The result is exactly the hole fix 4
  was written to close: a forced commit moves copper into the new route and
  ships a guaranteed DRC violation. State explicitly: the moved-vs-new-route
  cross-check refuses regardless of the caller's force flag.

### R4 — [Major] The client's shove offer does not mirror the server's guards — the preview promises shoves the server refuses

- **Evidence:** doc :293-295 (guards refuse regardless of force) and
  :304-307 (consent clause); editor.ts:599-601 (the offer checks only
  clearance geometry — no lock check, no pad/via-attached endpoint check);
  view_bulk.py:604-606 (`check_unlocked` honors force today, so the new guard
  must bypass it deliberately).
- **Finding & Recommendation:** A locked or endpoint-attached blocker passes
  the client's geometric checks; the client then shows "shoved a track aside
  — click to commit" (editor.ts:604) and the server refuses the whole
  command. That is the preview-vs-enforcement disagreement phase-4 goal 1
  exists to kill (doc :60-61). Either the offer must run the same guards
  client-side (note: lock state is not currently on the client's track
  payload — a payload change may be needed; state which), or the doc must
  declare the mismatch as accepted. As written, neither is stated.

### R5 — [Nit] Fix 11's ownership direction is backwards and creates an import cycle

- **Evidence:** doc :317-318 ("walk.ts imports GRID from editor.ts");
  editor.ts:12 (editor already imports walk.ts) and editor.ts:15 (GRID is a
  private, non-exported const); walk.ts:3 ("Pure geometry (no DOM)").
- **Finding & Recommendation:** Following the doc literally makes the pure
  geometry module depend on the editor module, forming an import cycle. It
  only works because the default parameter `grid = GRID` is evaluated at
  call time, not module-init time — a TDZ hazard the moment anyone moves it
  to module scope. The low-level module should own the constant: move GRID to
  walk.ts (or geom), editor imports from walk. Same one line, flipped
  direction.

### R6 — [Nit] "Clamped to ±25 mm at the existing `_num` bound" — `_num` refuses, it does not clamp

- **Evidence:** doc :296; view_commands.py:48-53 (raises CommandError "out of
  range"; current bounds are ±10000, not ±25).
- **Finding & Recommendation:** A literal implementer writes a clamp; the
  named mechanism rejects. Say "bounded to ±25 mm" or "validated via `_num`'s
  lo/hi arguments".

### R7 — [Nit] "Click must commit `this.live`" invites committing stale live legs

- **Evidence:** doc :279-281; editor.ts:610 (`live` is computed in `move()`),
  :531-541 (`down()` currently computes fresh posture legs for the click
  point).
- **Finding & Recommendation:** `this.live` was computed at the last
  pointer-move position; a click that lands where no move preceded it (tap,
  stylus) commits a stale detour if the fix literally pushes `this.live`.
  The fix must recompute live at the click point with the same walkaround
  logic `move()` uses, then commit that. One sentence closes it.

### R8 — [Nit] Shove validity per-op still unpinned (S7 M8 / S5 nit 6 survivor)

- **Evidence:** doc :290-291 (schema) — no statement that `shove` is valid
  only on add-track; view_commands.py:432-442 (`_add_via` never reads
  `shove`; a stray entry is silently ignored). editor.ts:673 attaches to
  cmds[0], which is always an add-track for a routed gesture today, but
  agents can post arbitrary batches.
- **Finding & Recommendation:** An agent sending `shove` on add-via gets a
  silently dropped shove, not a refusal. One line in item 3: the server
  rejects `shove` on any op other than add-track.

### R9 — [Nit] Endpoint-attached guard detection unspecified (S7 M3 folded into fix 5 without its mechanism)

- **Evidence:** doc :293-294; view_commands.py:347-348 (the 1e-3 same-point
  epsilon is the only in-tree precedent).
- **Finding & Recommendation:** Epsilon, either/both-endpoint rule,
  pad-layer matching, and refuse-the-shove-entry-vs-whole-command scope are
  all unstated. Mechanism-level detail, but the refusal scope is a
  user-visible behavior difference. One sentence each where it matters.

## The 12 fixes: verification

All twelve landed in the corrected section. Statuses and evidence:

| # | Fix | Status | Evidence (doc lines unless noted) |
|---|-----|--------|-----------------------------------|
| 1 | Re-anchor after smoothing | LANDED | :282-284 — but see R1/R2 |
| 2 | Corner smoothing concrete, walk.ts-owned | LANDED | :285-289 |
| 3 | Dry-model pre-validation, all-or-nothing | LANDED | :309-314; `EditModel.dry` exists (edit_session.py:290-295), `preview_move` precedent (view_commands.py:209-225) |
| 4 | Moved-vs-new-route cross-check present | LANDED | :297-299 — force interplay unclassified, R3 |
| 5 | `_shove_segment` without force semantics; guards ignore caller force | LANDED | :290-296 |
| 6 | 2x cap deleted | LANDED | :301-303 ("no detour cost cap") |
| 7 | ±25 mm clamp | LANDED | :296 — wording wrong, R6 |
| 8 | Consent clause | LANDED | :304-307 |
| 9 | §6 supersession pointer | LANDED | :158-161 |
| 10 | Finish-path list correct | LANDED, matches code | :278-281 vs editor.ts:533-535 (click pushes posture), :630-633 (Enter), :618-620 (dblclick), :636-645 (V = via, continues), :537-539 (anchor-finish) |
| 11 | Grid single owner | LANDED, wrong direction | :317-318 — circular import, R5 |
| 12 | Test files named | LANDED | :320-326 |

## Interactions that hold up (no new findings)

- **Dry model × shove cross-check:** the dry run executes the same
  `_add_track` code path, so the cross-check runs in the dry pass; a shove in
  cmd[0] is covered against later commands' route legs because the moved
  track becomes an obstacle for subsequent commands in the sequential apply.
  This holds only while the cross-check lives in `_add_track` — the R3
  placement question applies.
- **Guards-ignore-force × merge-1 force contract:** no break. Merge 1
  documents force as a clearance-check bypass only (doc :126-128, :367-368);
  fix 5 preserves exactly that scope and the corrected section states it
  (:295-296). `_drag_track`'s D-drag force path is untouched.
- **Perf gate** gained its number (16 ms / 40k-node fixture, :318-319) —
  S5 nit 5 / S7 N1 closed.
- **Survivor (cosmetic):** "rule-sized via" still rides the e2e list without
  the merge-1-leftover qualifier (S5 nit 7 / S7 N2).

## Tally

- Blocker: 1 (R1)
- Major: 3 (R2, R3, R4)
- Nit: 5 (R5, R6, R7, R8, R9)

The 12 fixes landed. The corrected section is not implementation-ready until
R1 is resolved: as written, the re-anchor fix ships end chords that violate
the merge's own 45-degree acceptance criterion, and R3/R4 leave the
force-governed cross-check and the preview-vs-enforcement gap open on the
feature's headline path.

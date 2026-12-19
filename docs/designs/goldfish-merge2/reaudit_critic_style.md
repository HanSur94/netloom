# Re-audit Report — egm-style (Stage 7, Mode: REVIEW, pass 2)

Target: `docs/designs/phase4-board-rules-routing.md`
- Terminology section (lines 35-56)
- Corrected "Merge 2 — walkaround + single-level shove" section (lines 271-329)
- Prior findings: `goldfish-merge2/review_critic_style.md`

## Resolved in the corrected text

- B1 (string-pulling jargon): replaced with a plain iteration rule (line 286-288); "Corner smoothing" now has a Terminology entry (lines 50-52). The `blocked` closure is anchored by the step's owner `web/src/pcb/walk.ts`.
- M1 (posture undefined): Terminology entry added (lines 48-49).
- M2 (neighbour-following guarded move): the confusing parenthetical and "guarded" are gone; the extraction source `_drag_track` is named. Residual wording below (N7).
- M3 (shove latch undefined): Terminology entry added (lines 53-54).
- M4 (perf gate without budget/fixture): budget (16 ms) and fixture (40k-node synthetic) named (lines 317-319). Residual how below (N10).
- M6 (no test file names): all three test files named in item 7 (lines 320-326). Placement error below (MAJ-1).
- N2 step format: both merges now lead with bold labels; the blockquote colon issue is gone. "AND" remains (N2).
- N7 (2x cost cap unstated): cost cap deleted; consent click is the gate (line 302-303).

## Findings

### Blockers

None.

### Majors

**MAJ-1 — Client-side tests are assigned to a Python server test file.**
- Evidence: lines 320-321: "`tests/test_routing_commands.py`: heap output, corner-smoothing output, guard refusals ...". Items 2 and 6 put the heap and corner smoothing in `web/src/pcb/walk.ts` (client TypeScript). `test_routing_commands.py` is a server-side pytest file; it cannot import or exercise walk.ts.
- Suggested fix: Move "heap output, corner-smoothing output" to a client spec, e.g. `web/src/pcb/walk.test.ts` (vitest); keep guard refusals and the shove undo oracle in `tests/test_routing_commands.py`.

**MAJ-2 — "Shove preview" is still specified only inside the e2e test list.**
- Evidence: lines 325-326 list "shove preview/status UI" in `web/e2e/routing.e2e.ts`; the plan describes only the post-commit flagged state (line 306: "shoved a <net> track aside — click to commit"). Nothing states what the pre-commit preview renders, where it lives, or when it shows.
- Suggested fix: Add one clause to item 4: "while the latch is set, the editor renders the displaced track at its prospective position and the status line shows the flagged state." Or delete "shove preview" from the e2e list.

### Nits

**N1 — Process noise remains in the supersession note.**
- Evidence: line 274: "(..., 6-lens Goldfish swarm)".
- Suggested fix: Keep the brief pointer, cut "6-lens Goldfish swarm".

**N2 — Capitalised "AND" where the doc uses lowercase conjunctions.**
- Evidence: line 288: "axis- or 45-aligned AND passes".
- Suggested fix: "and".

**N3 — Passive constructions persist where the doc uses imperative steps.**
- Evidence: line 286 "are smoothed"; lines 307-308 "is recomputed ... and cleared"; Terminology lines 53-54 same pattern.
- Suggested fix: Imperative: "smooth the staircase waypoints by iterating"; "recompute the shove latch on every pointer move and clear it when the route is clean".

**N4 — "No new validation machinery." kept after the reuse it was meant to replace.**
- Evidence: line 289, immediately after "passes the existing `blocked` closure", which already states the reuse.
- Suggested fix: Delete the sentence; it is redundant filler.

**N5 — Two compact-jargon phrases unchanged.**
- Evidence: line 328 "`netloom` seams re-synced" (the rest of the doc says "`netloom` skill re-synced", lines 77, 352); lines 328-329 "zones-blindness recorded as phase-5 scope".
- Suggested fix: "`netloom` skill re-synced"; "record that the router ignores copper zones; assign the fix to phase 5".

**N6 — "anchor-finish" is still an undefined gesture name.**
- Evidence: line 281: "anchor-finish commits `this.live`".
- Suggested fix: Cite the handler (e.g. "the anchored-segment finish handler in RouteTool") or spell out the gesture.

**N7 — "neighbour-following move" survives as unexplained jargon.**
- Evidence: line 293: "extracted from `_drag_track`'s neighbour-following move".
- Suggested fix: "extracted from the `_drag_track` move that drags the shared endpoints of touching segments", or drop the adjective; `_drag_track` is already named as the source.

**N8 — "40k-node bound" still has no named constant home.**
- Evidence: lines 301, 319 (also line 170).
- Suggested fix: Name the constant and file once, e.g. "`MAX_NODES = 40000` in walk.ts".

**N9 — Subjective adjective in the ceiling clause.**
- Evidence: line 303: "the consent click gates absurd detours".
- Suggested fix: "the consent click is the gate" — the adjective adds no information the mechanism does not carry.

**N10 — Perf gate names budget and fixture but not the measurement mechanism.**
- Evidence: lines 318-319: "measures over 16 ms on the 40k-node synthetic fixture".
- Suggested fix: "wraps the pointer-move handler in `performance.now()` timing on the 40k-node synthetic fixture; record the result in the merge notes."

# Critic Report — egm-style (Stage 7, Mode: REVIEW)

Target: `docs/designs/phase4-board-rules-routing.md`, lines 259-293
("### Merge 2 — walkaround + single-level shove", corrected plan steps 1-6).

## Findings

### Blockers

**B1 — Core algorithm of the merge is specified only in undefined project jargon.**
- Evidence: lines 267-269: "staircase output is post-processed to 45-degree postures via greedy string-pulling over the existing `blocked` closure — no new validation machinery."
- Rationale: "greedy string-pulling" is not a defined term here or in section 3 (Terminology), and "the existing `blocked` closure" names neither a file nor a signature. This is the central change of merge 2, and an implementer who has not read walk.ts cannot write it from this text.
- Suggested fix: Add a Terminology entry for string-pulling (e.g., "repeatedly remove a path point when the straight segment between its neighbours stays clear of obstacles") and cite `blocked` by file and line (e.g., "the `blocked(x, y)` closure in walk.ts:NN"). Drop "no new validation machinery" or replace it with the concrete fact: "the post-processor reuses the same clearance check as the A* search."

### Majors

**M1 — "posture" used as a technical noun, never defined.**
- Evidence: line 268 "post-processed to 45-degree postures"; also line 267 `posture()` legs. The term appears throughout the doc (lines 13, 18, 30, 58) but section 3 defines only D-drag, Ledger, Walkaround, Shove, Per-pair clearance, and the `approx` flag.
- Rationale: "posture" is load-bearing vocabulary for every acceptance criterion in the phase; a fresh reader cannot tell whether it means segment angles, bend sequences, or endpoint orientations.
- Suggested fix: Add a Terminology entry: "Posture: the shape of a routed connection built only from horizontal, vertical, and 45-degree diagonal segments; pcbnew keeps postures when dragging."

**M2 — "neighbour-following guarded move" is undefined jargon for the shove primitive.**
- Evidence: lines 271-273: "the shove primitive is `_drag_track`'s neighbour-following guarded move (whole-track translation detaches mid-run joints)".
- Rationale: "neighbour-following" describes code behavior an outsider cannot see; the parenthetical states a consequence ("detaches mid-run joints") without saying whether that consequence is intended, avoided, or guarded against.
- Suggested fix: Plain form: "the shove reuses the D-drag move: translating a segment also moves the shared endpoints of the segments touching it. Translating a whole track instead would detach its mid-run joints, so the segment move is the one to use."

**M3 — "stale-shove latch" is an undefined state variable in a passive sentence.**
- Evidence: lines 280-281: "The stale-shove latch is recomputed per pointer move and cleared when the route is clean."
- Rationale: "latch" names no variable, file, or type; "clean" is undefined (DRC-clean? no blockers under the cursor?); the passive voice hides who recomputes it.
- Suggested fix: Name the field and its owner, imperative form: "RouteTool recomputes `pendingShove` on every pointer move and clears it when the displayed route has no blockers."

**M4 — Performance gate promises measurement without a fixture name or a budget.**
- Evidence: lines 283-285: "the spatial index ships only when a named perf fixture measures the pointer-move handler over budget."
- Rationale: No fixture is named in the doc and "over budget" has no number. This is a verification promise with no how; an implementer cannot decide when the spatial index is owed.
- Suggested fix: "the spatial index ships only when the `walk-perf` fixture (40k-node board) measures the pointer-move handler above NN ms; record the measurement in the merge notes."

**M5 — "shove preview/status UI" is a deliverable that exists only inside a test list.**
- Evidence: lines 288-289: "Playwright for walkaround, shove, rule-sized vias, and the shove preview/status UI."
- Rationale: No step in the plan specifies this UI — what it shows, where it lives, or what states it has. Testing an unspecified UI is not actionable.
- Suggested fix: Add one clause to step 2 or 3 describing it (e.g., "the status line shows `shove: <uuid> dx dy` while a shove is pending") or delete it from the test list.

**M6 — Step 5 (Verification) names no test files, breaking the doc's own pattern.**
- Evidence: lines 286-289 vs. merge-1 step 6 (lines 241-252), which names `tests/test_board_rules.py`, `tests/test_routing_commands.py`, `tests/test_drc_oracle.py`, and the Playwright specs individually.
- Rationale: Formatting inconsistency plus lost actionability; "unit tests" without locations forces the implementer to guess placement.
- Suggested fix: Name the files: "`tests/test_routing_commands.py`: guard refusals, byte-exact shove undo oracle; `web/src/pcb/walk.test.ts` (or vitest equivalent): heap and posture output; `tests/test_drc_oracle.py`: detour DRC-clean; Playwright spec names."

### Nits

**N1 — Process noise in the supersession note.**
- Evidence: lines 261-263: "(`docs/designs/merge2-walkaround-shove-brief.md`, 6-lens Goldfish swarm)."
- Suggested fix: Keep the pointer to the brief, cut "6-lens Goldfish swarm" — provenance of the brainstorm does not help an implementer.

**N2 — Step formatting diverges from merge 1.**
- Evidence: merge-1 steps (lines 224-257) lead with file paths in backticks; merge-2 steps (lines 265-292) lead with bold labels. Line 277 uses a capitalised "AND"; the blockquote at lines 261-263 ends with "The corrected plan:" but the plan list sits outside the quote.
- Suggested fix: Pick one step format (file path first, matching merge 1), use "and", and either fold the corrected plan into the blockquote or end the note before the colon.

**N3 — Passive constructions where the doc elsewhere uses imperative steps.**
- Evidence: line 268 "staircase output is post-processed", line 275 "displacement clamped", lines 280-281 "latch is recomputed ... and cleared".
- Suggested fix: Imperative form: "post-process the staircase output...", "clamp the displacement to the board outline", "recompute ... and clear ...".

**N4 — "no new validation machinery" is filler.**
- Evidence: line 269.
- Suggested fix: Cut it, or state the reuse concretely (see B1).

**N5 — Two compact-jargon phrases in step 6.**
- Evidence: lines 290-292: "`netloom` seams re-synced" (line 70 says "`netloom` skill re-synced") and "zones-blindness recorded as phase-5 scope".
- Suggested fix: "netloom skill re-synced" for consistency; "record that the router ignores copper zones and assign the fix to phase 5."

**N6 — "anchor-finish" is an undefined gesture name.**
- Evidence: line 266: "(click, Enter, V, anchor-finish)".
- Suggested fix: Name the gesture in RouteTool terms (e.g., "finishing from an anchored segment") or cite the handler.

**N7 — "costs <= 2x the straight-line length" leaves the cost function unstated.**
- Evidence: lines 277-278.
- Suggested fix: "the detour's total path length is at most twice the straight-line distance between its endpoints."

**N8 — "40k-node bound" is a magic number with no named home.**
- Evidence: lines 277 and 283.
- Suggested fix: Name the constant and file once (e.g., "`MAX_NODES = 40000` in walk.ts") so the bound has one owner.

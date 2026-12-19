# Implementation Review — egm-style (Stage 9, Mode: REVIEW)

Target: `docs/designs/phase4-board-rules-routing.md`, "Merge 2 — walkaround
+ single-level shove" (lines 271-329). Open Stage-8 style residuals carried
over and re-checked against the current text; all four are still present.

## Blockers

None.

## Majors

**MAJ-1 — The 16 ms gate still names no measurement mechanism.** (carry-over)
- Evidence: lines 318-319: "The spatial index ships only if the
  pointer-move handler measures over 16 ms on the 40k-node synthetic
  fixture."
- Rationale: A conditional deliverable with no how: no timing call, no
  comparison point, no place the number is recorded. An implementer
  cannot decide when the spatial index is owed, and a reviewer cannot
  check whether it shipped.
- Suggested fix: "Wrap the pointer-move handler in `performance.now()`
  timing on the 40k-node synthetic fixture; ship the spatial index only
  if the handler exceeds 16 ms. Record the measured value in the merge
  notes."

**MAJ-2 — 'shove preview/status UI' remains a deliverable that exists only
inside a test list.** (carry-over)
- Evidence: lines 325-326: "shove preview/status UI" inside
  `web/e2e/routing.e2e.ts`.
- Rationale: No work item states what the preview renders, where it
  lives, or when it shows. The only UI the plan describes is the
  post-commit flagged state (line 306). Testing an unspecified UI is
  not actionable.
- Suggested fix: Add one clause to item 4: "while the latch is set, the
  editor renders the displaced track at its prospective position and
  the status line shows the flagged consent state." Or delete "shove
  preview" from the e2e list.

## Nits

**N1 — 'neighbour-following move' survives as unexplained jargon.** (carry-over)
- Evidence: line 293: "extracted from `_drag_track`'s neighbour-following
  move".
- Suggested fix: "extracted from the `_drag_track` move that translates
  a segment together with the shared endpoints of the segments touching
  it", or drop the adjective; `_drag_track` is already the named source.

**N2 — "No new validation machinery." is redundant filler; the same pattern
repeats at lines 299-300.** (carry-over)
- Evidence: line 289, immediately after "passes the existing `blocked`
  closure", which already states the reuse. Lines 299-300: "No Edge.Cuts
  containment machinery."
- Suggested fix: Delete line 289. Move the Edge.Cuts rejection into the
  section-7 rejection list or delete it.

**N3 — Capitalised "AND"/"WITHOUT" where the doc uses lowercase
conjunctions.**
- Evidence: line 288: "axis- or 45-aligned AND passes"; line 293:
  "move, WITHOUT force semantics".
- Suggested fix: "and"; "without".

**N4 — Passive constructions where the doc uses imperative steps.**
- Evidence: line 283 "re-anchors"; line 286 "are smoothed"; lines
  307-308 "is recomputed ... and cleared". Line 308 "when the route is
  clean" also diverges from the Terminology wording "no longer
  conflicts" (line 54).
- Suggested fix: Imperative: "re-anchor the first/last waypoint";
  "smooth the staircase waypoints by iterating"; "recompute the shove
  latch on every pointer move; clear it when the route no longer
  conflicts".

**N5 — Two compact-jargon phrases in item 8.**
- Evidence: line 328: "`netloom` seams re-synced" (the rest of the doc
  writes "`netloom` skill re-synced"); lines 328-329: "zones-blindness
  recorded as phase-5 scope".
- Suggested fix: "`netloom` skill re-synced"; "record that the router
  ignores copper zones; assign the fix to phase 5".

**N6 — "anchor-finish" is an undefined gesture name.**
- Evidence: line 281: "anchor-finish commits `this.live`".
- Suggested fix: Cite the handler (e.g. "the anchored-segment finish
  handler in RouteTool") or spell the gesture out.

**N7 — "40k-node bound" has no named constant home.**
- Evidence: lines 301, 319.
- Suggested fix: Name the constant and file once, e.g. "`MAX_NODES =
  40000` in walk.ts".

**N8 — Subjective adjective in the ceiling clause.**
- Evidence: line 303: "the consent click gates absurd detours".
- Suggested fix: "the consent click is the gate"; the mechanism carries
  the meaning without the adjective.

**N9 — Process noise in the supersession note.**
- Evidence: line 274: "(..., 6-lens Goldfish swarm)".
- Suggested fix: Keep the brief pointer, cut "6-lens Goldfish swarm".

**N10 — "like the others" names no referent.**
- Evidence: line 280: "it must commit `this.live` like the others".
- Suggested fix: "like Enter and dblclick".

**N11 — UI string in nested double quotes; "follows the flagged ... state"
hides the action.**
- Evidence: lines 306-307: 'the commit follows the flagged "shoved a
  <net> track aside — click to commit" state'.
- Suggested fix: Use backticks for the UI string and name the act:
  "unless the user clicked the flagged `shoved a <net> track aside —
  click to commit` affordance to accept the shove".

**N12 — "the existing `_num` bound" references a bound without naming it.**
- Evidence: line 296: "dx/dy clamped to ±25 mm at the existing `_num`
  bound".
- Suggested fix: State the bound explicitly, e.g. "add a
  `SHOVE_LIMIT_MM = 25` bound in the shove command and clamp dx/dy to
  it".

**N13 — "real" filler in two spots.**
- Evidence: line 279: "The real finish paths"; line 312: "before the
  real apply".
- Suggested fix: "The finish paths in the code today"; "before apply".

**N14 — "rule-sized via" shorthand is undefined next to merge 1's wording.**
- Evidence: line 325: "rule-sized via" in the e2e list.
- Suggested fix: "via sized by the rule-resolved diameter" (matches
  merge 1 item 5).

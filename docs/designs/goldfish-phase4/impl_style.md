# Style Review — Implementation Plan (lines 186-278)

Reviewer: Style Goldfish (egm-style), Stage-9 Implementation Readiness.
Scope: lines 186-278 of `phase4-board-rules-routing.md` only. Terms defined
in sections 1-6 count as defined; terms never defined anywhere count as
jargon.

## Blocker

### B1. Parity-doc row ranges are wrong
- Evidence: Item 7 (lines 232-233): "tick rows 58-61 (track width/via size,
  clearance from rules, drag track/via)". Parity rows are: 58 = clearance
  from rules, 59 = track width / via size, 60 = drag track (D) / drag via,
  61 = walkaround + push-and-shove. Row 61 is merge-2 work, yet item 7
  includes it while its own parenthetical lists only merge-1 items. Item 13
  (lines 258-259): "check off rows 61-62 (walkaround/shove with the ceiling
  note)" — row 62 is "differential pairs, length tuning / meanders", which
  section 4 declares a non-goal (phase-4.x). An implementer following these
  steps would mark parity rows for work that is not done and for a feature
  the doc explicitly excludes.
- Fix: Merge 1 ticks rows 58-60. Merge 2 ticks row 61 only. Delete 62 from
  item 13.

## Major

### M1. 'ledger' undefined (rubric-banned word)
- Evidence: items 2, 3, 10 and the checklist (lines 203-204, 209, 246, 276)
  all lean on "ledger" / "ledger step", but the doc only names it, never
  explains it ("pcb_model ledger", "one ledger step"). The earlier style
  critic raised this (critic_style.md, M2); the term is still undefined in
  this section.
- Fix: define once at the plan head, e.g. "ledger = the pcb_model
  append-only edit log that makes undo byte-exact."

### M2. 'collinear merge' undefined (rubric-banned word)
- Evidence: item 9 (line 243): "post-process paths to 45-degree postures
  with collinear merge." No definition exists anywhere in the doc (also
  lines 134, 176). The implementer must guess the algorithm.
- Fix: define: "collinear merge = delete the intermediate vertex where
  three consecutive path points are collinear, leaving no redundant kinks."

### M3. 'nearest-neighbour' undefined in the step that depends on it
- Evidence: item 3 (line 208): "slide diagonals in pcbnew posture
  (nearest-neighbour, no free translation)". Nearest-neighbour of what, in
  which space? Without the snap rule the core D-drag slide cannot be
  implemented. (Line 114 uses the same undefined phrase.)
- Fix: state the rule: "a dragged diagonal snaps to the nearest 45-degree
  orientation; orthogonal segments stay orthogonal; no free translation."

### M4. "the 400-refusal behavior change" is never stated
- Evidence: item 7 (lines 233-234) and the checklist (lines 277-278) both
  instruct the implementer to "note the 400-refusal behavior change for API
  callers", but the plan never states what that change is. Item 2 changes
  resolver failure from 500 to doc-without-rules; item 5 restricts
  force:true to user gestures. Neither is called a 400-refusal change, and
  the old vs new behavior for API callers is never spelled out. The note
  cannot be written, and the implementer cannot tell which change the note
  describes.
- Fix: state the change in item 5, e.g. "Non-gesture violating edits that
  previously passed with force:true now return 400." Then the note step
  has something to note.

### M5. "(untracked, exists)" assumes the author's working tree
- Evidence: item 6 (lines 220, 223). The test files are untracked, so a
  fresh checkout has neither file; the plan never says to add/commit them,
  and they are absent from the section-5 list of untracked files (only
  board_rules.py / walk.ts). The phrasing "untracked, exists" is itself
  contradictory on a naive read.
- Fix: add to merge 1: "`git add` the untracked test files and commit them
  with this merge," or state plainly "these files exist only in the
  working tree."

### M6. "cross-checked against each other (not just uuid-exempted)" is cryptic
- Evidence: item 10 (lines 246-247). Cross-checked against what — clearance
  between shoved tracks? With what result on failure? "uuid-exempted" is
  never explained, and the validation semantics are the risky part of shove.
- Fix: spell it out: "after a shove, validate each shoved track against
  every other shoved track for clearance instead of exempting only the
  moved track's own uuid from checks."

## Nit

### N1. "leaves the suite green" — suite unnamed
- Evidence: line 188. "The suite" is defined only in goal 5.
- Fix: "each item leaves pytest, vitest, tsc, build, and Playwright green
  (see the acceptance checklist)."

### N2. "Old plumbing tests ... get explicit force: true" — passive, actor unclear
- Evidence: lines 209-210. Who sets force:true — the tests' call sites or
  the server? "Plumbing tests" is also undefined.
- Fix: "Update the old _drag_track tests' call sites to pass force: true
  explicitly."

### N3. "acting session/agent id" — one id or two, into which field?
- Evidence: item 2 (line 203) and checklist (line 276). "currently
  session: null" names a field, but "session/agent" leaves the payload
  shape open.
- Fix: name the field and value: "write the acting agent id into the
  ledger entry's session field" (or whichever field is correct).

### N4. "add-track with `shove:`" — request shape unspecified
- Evidence: item 10 (line 245). Not stated whether shove is a query
  parameter, a body field, or what values it takes.
- Fix: "add-track accepts a `shove: true` body field; when true, ...".

### N5. "re-sync skill netloom (seams + pitfalls: ...)" — no file, no operation
- Evidence: item 13 (line 260). "Re-sync" names no file and no edit; an
  implementer must guess where the skill lives and what the update is.
- Fix: "update the netloom skill at <path>: add single client/server rule
  truth, the approx flag, and heap+spatial-index walkaround to its
  pitfalls/seams lists."

### N6. "is 45-degree postured" — awkward grammar
- Evidence: item 12 (line 254).
- Fix: "the walkaround path contains only 45-degree segments (no
  staircases)."

### N7. "(it is present on this machine: 10.0.6)" — environment fluff
- Evidence: line 229. The skip-when-absent clause already covers absence;
  the parenthetical is machine state, not a spec.
- Fix: delete the parenthetical.

### N8. "(tested, not assumed)" — promises verification without saying how
- Evidence: checklist (lines 267-268). The method exists (item 6's
  Playwright assertion preview value == accepted value), but the
  parenthetical is rhetorical and adds no signal.
- Fix: delete the parenthetical, or cite the test: "(see merge 1, item 6:
  Playwright asserts preview value == accepted value)."

### N9. 'D-drag' first use in the plan is undefined
- Evidence: line 191 (merge 1 title) and items 3, 5, 6. Section 5.3
  describes the semantics but the term itself (the editor's drag-track
  gesture) is never unpacked.
- Fix: define at first plan use: "D-drag (the editor's drag-track
  gesture)."

Counts: 1 blocker, 6 major, 9 nit.

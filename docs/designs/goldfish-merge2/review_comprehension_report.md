# Goldfish Comprehension Review — merge-2 design section (lines 259-293)

Persona: egm-comprehension (naive reader), Mode: REVIEW.
Target: `docs/designs/phase4-board-rules-routing.md` lines 259-293.
Baseline: `docs/designs/merge2-walkaround-shove-brief.md`, Stage-5 swarm
(`docs/designs/goldfish-merge2/`, esp. `review_zoom_out_report.md`).
Standard: re-implementation standard — a fresh reader must build the thing
from the section alone without guessing behaviorally significant contracts.

## Explain-back: what a fresh reader understands from the section

Merge 2 ships two blocked-route behaviors. Six work items:

1. **Commit path**: in `editor.ts` RouteTool, every way of ending a route
   (the section names click, Enter, V, anchor-finish) must commit the route
   currently displayed (`this.live`) instead of raw `posture()` legs. The
   A* staircase is converted to 45-degree postures by "greedy
   string-pulling over the existing `blocked` closure".
2. **Shove schema + primitive**: the server accepts at most one shove
   entry, tracks only, no vias. The move is `_drag_track`'s
   neighbour-following move. An endpoint guard refuses pad/via-attached
   targets; `check_unlocked` applies; displacement is "clamped to the
   board outline".
3. **Interaction contract**: walkaround triggers when an A* detour exists
   within 40k nodes and costs <= 2x the straight-line length; shove only
   when walkaround fails and exactly one blocker passes the guard;
   otherwise a 400 refusal with the file untouched. `finish()` commits
   all-or-nothing. A "stale-shove latch" is recomputed per pointer move.
4. **Walkaround performance**: binary heap, bbox prefilter; a spatial
   index only when a named perf fixture shows the pointer-move handler
   "over budget".
5. **Verification**: unit tests (heap, posture, guard refusals, byte-exact
   shove undo), a kicad-cli DRC oracle (detour clean), Playwright for
   walkaround, shove, rule-sized vias, and a "shove preview/status UI".
6. **Docs**: parity row 61 ticked, phase-4-done paragraph, skill re-sync,
   zones-blindness deferred to phase 5.

Verification story as understood: unit + oracle + e2e, kicad-cli DRC final
authority. That is the skeleton; the findings below are where the section
cannot be built from without guessing.

## Findings

### B1 — [Blocker] "Greedy string-pulling over the existing `blocked` closure" is an unspecified algorithm with an unspecified home and no failure mode
- **Scope:** lines 267-269 (item 1).
- **Why it blocks/misleads:** A naive reader cannot answer: (a) which
  algorithm — funnel, line-of-sight shortcut, collinear merge? "Greedy
  string-pulling" names a family, not a procedure; (b) where it lives —
  inside `walkaround()` in walk.ts, or in editor.ts where the `blocked`
  closure exists (the closure is created at the walkaround call site, so
  the phrase points two directions at once); (c) what validates each
  pulled chord — "no new validation machinery" implies the `blocked`
  closure re-checks each candidate chord, but that is exactly the kind of
  thing that must be said, not implied; (d) the failure mode — when a
  pulled diagonal fails `blocked`, does the algorithm keep the original
  staircase sub-path (violating "no staircases" from the brief's Key
  Decision 2), refuse, or fall through to shove? Each answer is a
  different implementation and a different observable route.
- **What must be pinned:** the algorithm in one sentence (shortcut
  endpoints while the chord passes `blocked`, or name the funnel), the
  owning file/function, the per-chord validation rule, and the fallback
  when no pull succeeds.

### B2 — [Blocker] The endpoint guard's trigger condition and refusal scope are undefined
- **Scope:** lines 273-274 (item 2: "endpoint guard refuses
  pad/via-attached targets server-side").
- **Why it blocks/misleads:** The guard is the safety core of the merge
  ("a shove must never open a circuit", line 162-163) and every word of
  its condition is a guess: which helper determines attachment (an
  existing one is not named; a new one is not specified); is attachment
  geometric coincidence (which epsilon — `_drag_track`'s neighbour match
  uses 1e-3, the section never says) or a connectivity-graph lookup (which
  source?); how are *pad* attachments detected at all in the command layer
  (pads belong to footprints — a track endpoint on a pad is a coordinate
  coincidence, but the section never says that is how it is detected);
  does one attached endpoint refuse or must both be attached. Worst: the
  refusal *scope* is unstated — the brief says "pad/via-attached endpoints
  refuse the shove, not the route" (the route commits without the shove),
  the section says only "refuses pad/via-attached targets", which also
  reads as "the whole command 400s". Those are opposite user-visible
  behaviors.
- **What must be pinned:** the helper (or "new helper `_attached(m, seg)`"
  with its rule), the epsilon, the either/both rule, and
  refuse-the-shove-entry vs refuse-the-command, with the error text the
  client surfaces.

### B3 — [Blocker] "`finish()` commits all-or-nothing" names a goal, not a mechanism
- **Scope:** line 280 (item 3).
- **Why it blocks/misleads:** Today `apply()` runs commands sequentially
  and each command persists through its own `m.edit`; a late refusal
  leaves earlier commands of the batch persisted. "All-or-nothing" can be
  built three ways with different contracts: pre-validate every command
  in the batch before any `m.edit` (needs a validate-without-apply path
  that does not exist), apply-then-rollback via ledger undo on failure
  (undo of a batch leaves its own ledger entries — is that acceptable?),
  or apply inside a dry-run/throwaway model and write once (which model
  API?). The section does not say which layer owns it (client `finish()`
  or server `apply()`), whether `apply()`'s contract changes for *all*
  callers or only route commits, or what the error response looks like
  after a rolled-back batch. An implementer picks one blind; a reviewer
  cannot check the choice.
- **What must be pinned:** the mechanism (one of the three, named), the
  owning layer, and whether all-or-nothing is a property of every
  `apply()` batch or of the route commit only.

### M1 — [Major] The finish-path list is incomplete and mislabels V; "commit the displayed route" is never stated in code terms
- **Scope:** lines 265-267 (item 1).
- **Why it blocks/misleads:** The section enumerates "click, Enter, V,
  anchor-finish". The tool also finishes on `dblclick()` — a reader
  working from the doc would leave the double-click path committing stale
  geometry. "V" is not a finish path at all: it commits the live legs,
  places a via, and *continues* routing on the other layer — calling it a
  finish path invites an implementer to terminate the gesture on V. And
  the defect being fixed is never located: a reader cannot tell which
  paths currently commit `posture()` legs (the plain click; anchor-finish
  rides the same click path) versus which already commit `this.live`
  (Enter, V). "Commits the displayed route (`this.live`)" is the goal
  state; the delta — replace the `posture()` push in the click path with
  `this.live.slice(1)` — is the thing an implementer needs and the section
  never says.
- **What must be pinned:** the exhaustive list of finish points (click,
  anchor-finish click, dblclick, Enter; V and Escape named as
  continue/cancel, not finish), and the one-line code-level description
  of the change per path.

### M2 — [Major] The shove schema's accept/reject behavior after the cap is half-pinned
- **Scope:** lines 270-271 (item 2).
- **Why it blocks/misleads:** "Exactly one track entry (`len(shove) <= 1`,
  no vias)" pins the count but not the wire format or the rejection
  semantics: the field is `uuid` in the live code and `track_uuid` in the
  superseded step 10 — the section names neither. What does the server do
  with a via uuid — 400 with what message, or silently skip? Is a `shove`
  field on a non-add-track op (add-via currently never reads it) rejected
  or ignored — the Stage-5 report flagged this as still open and the
  section does not close it. Is `<= 1` intentional (empty list = plain
  add-track) while the prose says "exactly one"? And `dx/dy` validation
  bounds are nowhere (see M6 for the clamp).
- **What must be pinned:** the exact JSON shape with field names; via
  uuid → 400 with the message; shove on any op other than add-track →
  400; and the dx/dy numeric bounds at the existing `_num` validation
  point.

### M3 — [Major] "Costs <= 2x the straight-line length" measures an unstated quantity between unstated points, and stays hard against the Stage-5 recommendation
- **Scope:** lines 276-278 (item 3).
- **Why it blocks/misleads:** Straight-line of what, between which
  endpoints — last committed corner to cursor, or route start to final
  target? Cost of which path — the raw A* grid path or the post-string-pull
  path (the two differ by up to ~30% on staircases)? Is "cost" Euclidean
  length? The number itself was flagged in Stage 5 (zoom-out finding 1)
  as a guessed constant with the wrong baseline — the two-leg `posture()`
  path being replaced is already up to 1.41x the straight line, so a hard
  2x cap refuses detours walkaround exists for — with the recommendation
  to make it advisory or a named sanity bound. The section keeps it as a
  hard trigger with no rationale and no measurement definition, so the
  reader cannot tell whether the Stage-5 objection was considered and
  rejected or simply not incorporated.
- **What must be pinned:** the measured quantity (raw vs pulled path),
  the two endpoints, the unit, and either "advisory ordering, not a hard
  cap" per Stage 5 or a one-line rationale for keeping it hard plus the
  constant's name.

### M4 — [Major] The trigger contract's edge cases are undecidable: the 40k ceiling, multiple blockers, and the dropped "axis-aligned" qualifier
- **Scope:** lines 276-280 (item 3).
- **Why it blocks/misleads:** (a) "Walkaround fails" has at least three
  readings — A* returned null, A* hit the 40k expansion ceiling, or the
  detour exceeded the 2x cap. The doc's own Risks section (line 322-323)
  says boards above the 40k bound get a *refusal*; item 3's "shove only
  when walkaround fails" reads as shove-on-ceiling. A blocked dense board
  gets opposite treatment depending on the reading. (b) "Exactly one
  blocker passes the guard" — a blocker is never defined (first blocking
  obstacle per leg? any obstacle violating clearance against any live
  leg?), and the cases "two blockers pass the guard" and "the single
  blocker fails the guard" both map to "otherwise 400 refusal" only by
  charitable reading; the brief had "exactly one axis-aligned blocker" and
  the section silently drops "axis-aligned", leaving diagonal blockers
  unaddressed (the client's shove plan returns zero displacement for
  diagonals — is a diagonal blocker an automatic refusal?).
- **What must be pinned:** the three-way enumeration of walkaround
  outcomes and which lead to shove vs refusal; the blocker definition and
  the multi-blocker rule; whether diagonal blockers are shoveable.

### M5 — [Major] The shove primitive's move semantics are not stated
- **Scope:** lines 271-273 (item 2).
- **Why it blocks/misleads:** "The shove primitive is `_drag_track`'s
  neighbour-following guarded move" names existing machinery but not the
  contract of reusing it: `_drag_track` clamps motion to the perpendicular
  of an axis-aligned segment and *projects* displacement perpendicular for
  a diagonal — does the shove path pass the client's dx/dy through that
  same projection (changing the requested shove), and is that intended?
  "Neighbour-following" is never spelled out — same-net segments sharing
  an endpoint within 1e-3 move along, coincident vias move along, pads
  stay anchored — a reader must reverse-engineer all three rules from the
  parenthetical "(whole-track translation detaches mid-run joints)",
  which explains the why and none of the what. Whether the guarded move
  re-runs `_route_check` over the moved set (it does in `_drag_track`)
  is unstated for the shove path.
- **What must be pinned:** one sentence each: displacement handling
  (pass-through vs perpendicular projection), the neighbour rules
  (segment joints, vias, pads) with the epsilon, and that the moved set
  is clearance-checked before commit.

### M6 — [Major] "Displacement clamped to the board outline" names a concept that exists nowhere in the section, against the Stage-5 recommendation
- **Scope:** line 275 (item 2).
- **Why it blocks/misleads:** "The board outline" is not defined in this
  document, not in the Terminology section, and not linked — a naive
  reader cannot tell whether it means a bounding box, an Edge.Cuts
  polygon, or a payload field, or which helper computes it. Stage 5
  (zoom-out finding 2) verified no Edge.Cuts handling exists in the
  command path and recommended the brainstorm's cheaper one-line
  alternative: clamp |dx|,|dy| to a few mm at the existing `_num` bounds,
  recording outline containment as a known gap. The section keeps the
  outline clamp — the one place it adds scope beyond what Stage 5
  blessed — without acknowledging the recommendation or the missing
  machinery it implies.
- **What must be pinned:** either "clamp |dx|,|dy| to N mm at `_num`,
  Edge.Cuts containment recorded as a known gap" (the Stage-5 line) or a
  definition of the outline source and the containment test.

### M7 — [Major] The shove-consent clause is missing from the interaction contract
- **Scope:** lines 276-281 (item 3).
- **Why it blocks/misleads:** The brief's Key Decision 3 is the whole
  consent model: the status line flags "shoved a <net> track aside —
  click to commit", and a bare route commit never moves another net's
  copper. Item 3 lists triggers and the latch fix but never states that a
  shove rides only an explicit click-to-commit of the flagged route.
  Stage 5 (zoom-out finding 3) asked for one sentence restating the
  consent gesture; the section under review is identical in this respect,
  so the asked-for sentence was never added. An implementer reading only
  this doc learns when a shove triggers but not that committing it
  requires the flagged-route click — and auto-escalation into other nets'
  copper is the contract's core risk.
- **What must be pinned:** one sentence: a shove is committed only by an
  explicit click on the flagged route; no other finish path may carry a
  shove.

### M8 — [Major] The routing grid's ownership is never stated while walk.ts is being rewritten
- **Scope:** lines 282-285 (item 4).
- **Why it blocks/misleads:** The walkaround lattice and the editor snap
  lattice must agree for "commit `this.live`" to land on committable
  points; today the constant lives in two places with no owner
  (Stage-5 zoom-out finding 4: `grid = 0.25` in walk.ts, `GRID = 0.25` in
  editor.ts, neither referencing the other). The section rewrites
  walk.ts's internals — heap, prefilter, post-processing — the cheapest
  possible moment to give the grid one owner — and says nothing about it.
  A naive reader of the section does not learn which grid the search uses
  or that it must match the snap grid.
- **What must be pinned:** one line naming the single owner of the
  routing-grid constant (shared import), per the Stage-5 fix.

### M9 — [Major] The verification item lists test kinds but no fixtures, and one listed UI has no owner
- **Scope:** lines 286-289 (item 5).
- **Why it blocks/misleads:** "Byte-exact shove undo oracle = full-file
  equality" — equality of which bytes (the .kicad_pcb only, or also the
  ledger, which appends on undo and therefore cannot be equal)? "Detour
  DRC-clean" — which board, generated how, asserted by which marker
  names? The one fixture that pins the merge's core safety property — a
  mid-run shove asserting kicad-cli reports no `unconnected_items` (the
  existing shove fixture is a free-floating obstacle, the case that can
  never break) — is absent. "The shove preview/status UI" is required of
  Playwright while no work item builds or references any preview
  rendering, and the section neither keeps the superseded render-layer
  scope nor declares it a non-goal (Stage-5 finding 3). "Rule-sized vias"
  is merge-1 leftover verification riding this list with no statement to
  that effect (Stage-5 nit 7).
- **What must be pinned:** named fixtures (board files or generators),
  the byte target of the undo oracle, a mid-run shove DRC fixture with
  the `unconnected_items` assertion, and whether the render-layer shove
  preview is in scope or the status line is the whole UI.

### M10 — [Major] The supersession note leaves two full plans that differ, with no stated winner
- **Scope:** lines 261-263 (supersession block) vs the brief's goals.
- **Why it blocks/misleads:** The pointer says the section is "superseded
  by the merge-2 brainstorm" and then presents "the corrected plan" — so
  which document is authoritative? The brief said the phase-4 doc "gets a
  pointer line, killing the scope triplication"; instead the doc embeds a
  complete second plan, and the two differ: the brief has the consent
  clause (absent here, M7), "exactly one axis-aligned blocker"
  ("axis-aligned" dropped here, M4), and "refuse the shove, not the
  route" (absent here, B2). A reader holding both documents cannot tell
  whether these drops are deliberate corrections or editing losses.
- **What must be pinned:** one line declaring which document wins on
  conflict, or restoring the dropped clauses so the two agree.

### N1 — [Nit] "Stale-shove latch" and "cleared when the route is clean" are insider vocabulary
- **Scope:** lines 280-281. A fresh reader meets "latch" with no
  antecedent — it refers to the `this.shove` field's set-once-never-reset
  bug, which the section assumes as known. "Clean" is undefined (all legs
  pass clearance?). One clause — "the stored shove candidate
  (`this.shove`) is recomputed on every pointer move and reset to null
  whenever the live route passes clearance" — makes it self-contained.

### N2 — [Nit] `check_unlocked` is used but never defined or linked
- **Scope:** line 274. Not in section 3 Terminology; a fresh reader
  cannot tell it is the locked-item refusal helper or whether `force`
  bypasses it on shove targets.

### N3 — [Nit] The spatial-index trigger still has no number
- **Scope:** lines 284-285. "A named perf fixture measures the
  pointer-move handler over budget" — no ms threshold, no fixture name,
  no measurement method. Both Stage-5 comprehension (M1) and zoom-out
  (finding 5) asked for a number; one number (e.g. >16 ms on the named
  fixture board) or "no spatial index this merge" closes it.

### N4 — [Nit] Which command carries the shove client-side is unstated
- **Scope:** item 2/3 boundary. The client currently attaches the shove
  to the first command, which is wrong when a via switches layers
  (Stage-5 nit 6). The section pins the server schema but not the client
  attachment rule ("the add-track command of the run whose live leg
  triggered the shove").

### N5 — [Nit] The refusal's effect on in-flight UI state is undefined
- **Scope:** line 279 ("otherwise 400 refusal, file untouched"). The file
  is covered; the gesture is not: does a refusal cancel the in-progress
  route, leave it for the next click, or revert the cursor? Playwright
  needs this to write an assertion.

### N6 — [Nit] Docs item vocabulary: row-61 tick standard, "phase-4-done paragraph", "netloom seams"
- **Scope:** lines 290-292. Ticked as ✓ or ◐ given the single-level
  ceiling is a claim decision, not a fact, and the section doesn't say
  which. "Phase-4-done paragraph" names no file or location. "netloom
  seams re-synced" is insider vocabulary with no path or definition of
  what re-syncing is.

## Contradiction check vs brief and Stage-5 (summary)

- **2x cap advisory (Stage-5 finding 1):** not adopted; cap kept hard,
  still undefined as a measurement (M3).
- **Magnitude clamp instead of Edge.Cuts (Stage-5 finding 2):** not
  adopted; "board outline" clamp kept and undefined (M6).
- **Consent clause (brief Key Decision 3, Stage-5 finding 3):** still
  absent (M7).
- **Grid single-owner (Stage-5 finding 4):** unaddressed (M8).
- Brief-vs-section drift on "axis-aligned blocker" and "refuse the shove,
  not the route" with no stated authority (M4, B2, M10).

## Tally

- Blockers: 3 (string-pulling spec, endpoint-guard condition,
  all-or-nothing mechanism)
- Majors: 10 (finish paths, shove schema details, 2x cap, trigger edge
  cases, primitive semantics, outline clamp, consent clause, grid owner,
  fixtures, supersession authority)
- Nits: 6 (latch vocabulary, check_unlocked, perf number, client
  attachment, refusal UI state, docs vocabulary)

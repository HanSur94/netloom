# Goldfish Critic Review — Structural (merge-2 design section)

Persona: egm-structural (Structural Validator), Mode: REVIEW.
Target: `docs/designs/phase4-board-rules-routing.md` lines 259-293 (the
superseding merge-2 section) against the feature-spec standard, the rest of
the same document, the brief (`docs/designs/merge2-walkaround-shove-brief.md`),
and the Stage-5/6 reports (`goldfish-merge2/review_zoom_out_report.md`,
`goldfish-merge2/review_comprehension_report.md`). Live tree verified at
`web/src/pcb/editor.ts`, `scripts/netloom/view_commands.py`,
`scripts/netloom/view_bulk.py`, `web/src/pcb/walk.ts`.

## Verdict

Heading placement and list syntax are clean, and the supersession pointer's
target file exists. The structural failures are elsewhere: the supersession
note covers only section 8 while section 6 keeps the old merge-2 plan, so the
document now carries two contradictory plans for the same merge; item 1's
finish-path enumeration does not match the live code; and four contradictions
the Stage-5/6 reports already raised (2x cap, outline clamp, consent clause,
grid ownership) are still unresolved in the text with no recorded decision.

## Findings

### 1. [Major] The supersession pointer covers only section 8; section 6 items 10-13 keep the old merge-2 plan and now contradict the new one
- **Evidence:** pointer at phase4-board-rules-routing.md:261-263 sits under
  the section-8 merge-2 heading only. The brief limits its own supersession
  to "the merge-2 lines in ... section 8 (steps 9-13)"
  (merge2-walkaround-shove-brief.md:99-101). Section 6 "What changes
  (merge 2)" (phase4-board-rules-routing.md:149-169) was never touched and
  now conflicts with the new plan: item 12 (lines 162-166) still requires
  "Shoved tracks are cross-checked against each other", which the new
  `len(shove) <= 1` schema (line 271) deletes (zoom-out verdict,
  review_zoom_out_report.md:14-15); item 11 (lines 159-161) still requires
  "per-diagonal re-validation", which the new plan replaces with
  string-pulling over the existing `blocked` closure and "no new validation
  machinery" (lines 267-269; brief:35-39); item 10 (line 153) still names
  the wire field `track_uuid`, which exists in no version of the code (live
  field is `uuid`, view_commands.py:290).
- **Rationale:** A reader following the document top-down meets the old
  contract in section 6 and the new contract in section 8, and nothing says
  which wins. Two active, contradictory plans for one merge is the exact
  "scope triplication" the pointer was created to kill (zoom-out
  report:155-157); it merely moved.
- **Fix:** extend the supersession note to cover section 6 items 10-13
  (rewrite them to two lines pointing at section 8), or declare in one
  sentence that section 8 supersedes all earlier merge-2 text.

### 2. [Major] Item 1's finish-path enumeration does not match the live tree, making the step untestable
- **Evidence:** phase4-board-rules-routing.md:265-267 lists "click, Enter,
  V, anchor-finish" as finish paths that must switch from `posture()` legs
  to `this.live`. Live code: the plain click commits `posture()` legs
  (editor.ts:533-535) and anchor-finish rides that same path
  (editor.ts:536-540) — these two are the actual defect. Enter already
  pushes `this.live.slice(1)` (editor.ts:630-634); V also pushes
  `this.live.slice(1)` and then *continues* routing on the other layer
  (editor.ts:636-645), so it is not a finish path at all. `dblclick()`
  (editor.ts:618-619) is a real finish path the list omits, and it commits
  without ever pushing `this.live` — the worst of the existing paths.
- **Rationale:** The claim "every finish path ... commits the displayed
  route, not the raw `posture()` legs" implies all listed paths currently
  misbehave; in fact Enter and V already commit the detour, and the one
  path that silently drops the live legs is not mentioned. A Playwright
  author cannot enumerate the finish paths from this section.
- **Fix:** enumerate click, anchor-finish click, dblclick, Enter as finish
  points; name V as continue-routing and Escape as cancel; state which of
  them already commit `this.live` today (comprehension M1,
  review_comprehension_report.md:106-124, still unincorporated).

### 3. [Major] The 2x detour cost cap stays hard against the Stage-5 recommendation, with no decision recorded
- **Evidence:** phase4-board-rules-routing.md:277-278 ("costs <= 2x the
  straight-line length" as a hard trigger condition). Zoom-out finding 1
  (review_zoom_out_report.md:26-49) showed the constant is a guessed
  example measured against the wrong baseline (the replaced two-leg
  `posture()` path is already up to 1.41x the straight line) and
  recommended advisory ordering or a named sanity bound; comprehension M3
  (review_comprehension_report.md:143-160) concurred and asked for the
  measured quantity, endpoints, and unit. The section repeats the brief's
  wording (merge2-walkaround-shove-brief.md:79-82) unchanged.
- **Rationale:** Section and brief agree with each other but contradict
  both Stage-5/6 reports, and the section gives no sign the objection was
  considered. A hard cap converts found, valid detours into 400 refusals;
  if that is the deliberate decision, the doc must say so and name the
  constant.
- **Fix:** one line: advisory ordering (shove preferred under the cap,
  walkaround still committable) or a named constant with rationale and the
  measurement definition.

### 4. [Major] "Displacement clamped to the board outline" is kept against the Stage-5 magnitude-clamp recommendation; no outline machinery exists
- **Evidence:** phase4-board-rules-routing.md:275. Zoom-out finding 2
  (review_zoom_out_report.md:51-71) verified no Edge.Cuts or board-outline
  handling exists in the command path (`obstacles_from` is
  segments/vias/pads only; the only outline is the payload-side
  `outline_bbox` in netloomcore/board/document.py, which the command layer
  never sees) and recommended clamping |dx|,|dy| to a few mm at the
  existing `_num` bounds (view_commands.py:48-53, currently ±10000 mm per
  COORD_LIMIT at :36). Comprehension M6
  (review_comprehension_report.md:202-217) asked for the same. The section
  keeps the brief's outline clamp (merge2-walkaround-shove-brief.md:78)
  with no definition of the outline source.
- **Rationale:** This is the one place the section adds scope beyond what
  Stage 5 blessed: an undefined containment test inside the trust boundary
  instead of a one-line bound at the existing validation point. The
  contradiction between the section/brief and the Stage-5/6 reports is
  unresolved and unacknowledged.
- **Fix:** clamp |dx|,|dy| to a named few-mm constant at `_num`; record
  Edge.Cuts containment as a known gap next to the zones note
  (line 291-292).

### 5. [Major] The shove-consent clause is still absent from the interaction contract
- **Evidence:** phase4-board-rules-routing.md:276-281 lists triggers and
  the latch fix but never states that a shove commits only via an explicit
  click on the flagged route. The clause exists in the brief's Key
  Decision 3 (merge2-walkaround-shove-brief.md:105-106) and in the live
  status line (editor.ts:604, "shoved a <net> track aside — click to
  commit"). Zoom-out finding 3 (review_zoom_out_report.md:73-93) and
  comprehension M7 (review_comprehension_report.md:219-234) both asked for
  one sentence; it was never added.
- **Rationale:** The consent gesture is the only thing standing between a
  preview and an unsolicited edit of another net's copper; the contract
  item that Playwright will drive does not contain it. Three documents now
  disagree by omission, and the drop is silent.
- **Fix:** one sentence in item 3: a shove is committed only by an explicit
  click on the flagged route; no other finish path may carry a shove.

### 6. [Major] Routing-grid single ownership is unaddressed while item 4 rewrites walk.ts
- **Evidence:** phase4-board-rules-routing.md:282-285 (item 4) says nothing
  about the grid. Live tree: `grid = 0.25` default in walk.ts:41 and
  `GRID = 0.25` in editor.ts:15, neither referencing the other (verified;
  also zoom-out finding 4, review_zoom_out_report.md:95-109, and
  comprehension M8, review_comprehension_report.md:236-248). The leftover
  client fallback constants (`CLEARANCE = 0.2`, `DEFAULT_RULE`,
  editor.ts:14-17) also survive despite merge 1's "client stops
  re-deriving rules" (phase4-board-rules-routing.md:112-117).
- **Rationale:** The detour lattice and the snap lattice must agree for
  "commit `this.live`" to land on committable points. The section rewrites
  walk.ts's internals — the cheapest moment to give the constant one
  owner — and stays silent. The contradiction with the Stage-5/6 reports
  is unresolved.
- **Fix:** one line naming the single owner (shared import); one sentence
  blessing or deleting the editor.ts fallback constants.

### 7. [Nit] List numbering restarts at 1 in the merge-2 section, breaking the document's cross-merge numbering convention
- **Evidence:** section 8 merge-1 items run 1-8
  (phase4-board-rules-routing.md:224-257); the replaced merge-2 steps were
  numbered 9-13 (the brief still calls them "steps 9-13",
  merge2-walkaround-shove-brief.md:100); section 6 continues numbering
  across merges (items 1-9 merge 1, 10-13 merge 2). The new merge-2 items
  restart at 1-6 (lines 265-292).
- **Rationale:** Cosmetic, but the restart severs the doc's own
  cross-referencing convention and will confuse any later "step N"
  citation.
- **Fix:** continue at 9, or renumber merge 1 to match a restart scheme.

### 8. [Nit] The supersession note is the document's only blockquote and does not state which document wins on conflict
- **Evidence:** phase4-board-rules-routing.md:261-263 — the only `>` lines
  in the file, dangling between the `###` heading and the list with no
  introductory sentence; the wording "Superseded ... The corrected plan:"
  never says whether the brief or this section is authoritative where they
  differ (and they differ: consent clause, "axis-aligned blocker", "refuse
  the shove, not the route" — comprehension M10,
  review_comprehension_report.md:270-282). The pointer target itself is
  correct: `docs/designs/merge2-walkaround-shove-brief.md` exists, and the
  2026-10-26 date matches the brief's swarm date (brief:22).
- **Rationale:** The pointer is accurate as a link and ambiguous as a
  ruling. One clause — "this section supersedes the brief where they
  differ" (or the reverse) — closes it.
- **Fix:** add the authority clause; consider promoting the note out of
  the blockquote into a plain sentence under the heading.

### 9. [Nit] Item 5 packs all verification into one semicolon line and requires a "shove preview/status UI" no work item owns
- **Evidence:** phase4-board-rules-routing.md:286-289 — a single
  semicolon-joined line, where merge 1's test item uses sub-bullets
  (lines 241-252). "The shove preview/status UI" (line 289) has no owning
  build item: no item touches render.ts/scene.ts, and the section neither
  keeps nor declares that scope a non-goal (zoom-out finding 3,
  review_zoom_out_report.md:80-84, unresolved). "Rule-sized vias" (line
  289) is merge-1 leftover verification riding this list without saying so
  (zoom-out nit 7, review_zoom_out_report.md:131-137, unresolved).
- **Rationale:** Formatting asymmetry aside, a test item that names an UI
  with no builder is not a testable step.
- **Fix:** sub-bullet the test kinds; state whether the status line is the
  whole shove UI; label rule-sized vias as merge-1 leftover.

### 10. [Nit] The spatial-index trigger still has no number
- **Evidence:** phase4-board-rules-routing.md:284-285 — "a named perf
  fixture measures the pointer-move handler over budget": no ms threshold,
  no fixture name. Flagged by zoom-out finding 5
  (review_zoom_out_report.md:111-119) and comprehension N3
  (review_comprehension_report.md:297-302); both asked for one number.
- **Rationale:** "Over budget" without a value is decided by whoever is
  tired that day; the condition is not testable as written.
- **Fix:** one number (e.g. pointer-move handler over 16 ms on the named
  fixture board) or "no spatial index this merge".

### 11. [Nit] Item 6 names deliverables without locations
- **Evidence:** phase4-board-rules-routing.md:290-292 — "phase-4-done
  paragraph" names no file or section; "netloom seams re-synced" names no
  path and defines no operation; the row-61 tick mark (✓ vs ◐ given the
  single-level ceiling) is unspecified (parity row 61 currently reads
  "walkaround, then push-and-shove | ✗", docs/design/netloom-v6-parity.md:61).
  Comprehension N6 (review_comprehension_report.md:317-322) covers the
  same ground.
- **Rationale:** A docs step a fresh reader cannot locate is not a
  completable step.
- **Fix:** name the file for the paragraph, the tick character, and the
  skill path for the re-sync.

## Checked and found structurally correct (no findings)

- Heading hierarchy: `### Merge 2` nests correctly under `## 8. Detailed
  Implementation Plan` (line 210), mirroring `### Merge 1` (line 222); no
  skipped levels.
- Live-tree claims in item 2 that could be verified are accurate: the
  current shove schema accepts up to 16 entries including vias
  (view_commands.py:280, 303-309), uses whole-track translation
  (:298-301), and calls no endpoint guard or lock check; `check_unlocked`
  exists at view_bulk.py:604 and is already the command layer's lock
  helper (view_commands.py:236, 245), so requiring it on the shove target
  names real machinery.
- The parenthetical "(whole-track translation detaches mid-run joints)"
  (line 273) correctly describes the live `set-track-end` ops
  (view_commands.py:298-301).
- The acceptance checklist (lines 294-316) is consistent with the new
  section's shove/walkaround expectations.

## Tally

- Blockers: 0
- Majors: 6 (supersession scope, finish-path list, 2x cap, outline clamp,
  consent clause, grid owner)
- Nits: 5 (numbering, blockquote/authority wording, verification item
  shape, perf number, docs locations)

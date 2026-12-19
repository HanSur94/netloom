# Implementation Readiness — phase4-board-rules-routing.md §7 (lines 186-278)

Persona: egm-implementation-readiness · Mode: REVIEW · 2026-10-25
Standard: implementation-readiness-standard.md (zero-decision rule).
Prior context read: critic_report.md, intermediate_zoom_out_report.md (M1-M10, N1-N8).
Live checks: scripts/netloom/board_rules.py, view_api_v1.py, view_commands.py,
tests/, web/e2e/ (this session, read-only).

## Verdict

The plan fails the zero-decision rule. It predates the Stage 7-8 findings and
carries none of the five binding design changes (per-pair clearance,
per-(net,layer) payload, dropped-rule refusal, via two-layer + drill, shove
endpoint guard); two steps (7, 13) tick parity rows that contradict the
two-merge split, and merge 2 has no interaction contract. Executing it as
written produces the exact wrong-clearance and wrong-schema behavior the prior
reviews proved, while leaving the suite green — the worst failure mode this
standard exists to catch. The two root-cause fixes (import board_rules,
DEFAULTS name key) are present in the tree but not recorded as done; the plan
restates them as fresh work. Merge 1 can be rescued by targeted edits; merge 2
cannot start until its contract is written.

## Blockers

### B1 — Per-pair clearance (M1) absent from every step; the plan builds scalar clearance
- Severity: Blocker
- Evidence: plan step 3 ("_route_check consumes the attached doc.rules (unchanged)"), step 5 ("ruleFor/clearanceFor become lookups ... instead of re-deriving"). Critic B1 / zoom-out M1: clearance is resolved per pair (max of target and obstacle nets); board_rules.py:331, view_commands.py:121-128, editor.ts:217-221, 553, 580-590 are scalar today.
- Rationale: KiCad takes the max of both nets' clearances per pair. The plan never adds an `other_net` parameter, never says where the max is applied, and never touches the scene.ts scan callbacks (editor.ts:553/580) that must resolve per obstacle pair. An implementer following "unchanged" ships the known defect: preview == server == wrong, kicad-cli rejects copper both consumers accept. Acceptance item "client preview == server enforcement" holds vacuously. This is a design decision (signature change + both-consumer max) the plan leaves to the implementer.

### B2 — Payload redesign (M2) missing; step 5 names the rejected lossy schema
- Severity: Blocker
- Evidence: plan step 5 "lookups into the server payload (by_net, layer_rules, defaults)". Zoom-out M2: by_net is layer-less (board_rules.py:343-347), layer_rules is net-blind (348-352); both must be replaced by one server-resolved per-(net,layer) table.
- Rationale: step 5 encodes exactly the schema the prior review proved lossy (HV-on-F.Cu leaks to all nets; layer-conditional width/via never reach by_net). The per-(net,layer) table is a genuine payload redesign — schema shape, keying, and fallback semantics are all design decisions the implementer would have to invent. Step 4's types ("approx and rules-summary types") cannot be written against an undesigned schema.

### B3 — Dropped-rule 400 refusal (M3) is cited but never implemented
- Severity: Blocker
- Evidence: doc line 56 and 84 cite "the 400-refusal behavior change"; plan step 7 and acceptance item 8 ("merge notes state the 400-refusal behavior change") reference it, but no step 1-13 creates it. Step 1 only adds the `approx` flag; step 3 leaves `_route_check` "unchanged". Zoom-out M3: drop-recording plumbing is absent today (board_rules.py:264 sets `condition = None` and records nothing); refusal is approx's real consumer.
- Rationale: the plan is internally contradictory — it announces a contract change to API callers that nothing in the plan implements. The implementer must design refusal semantics (when, what error, force bypass, per-command vs global) from scratch. Without it, boards with hasNetclass/regex conditions still get silently reduced enforcement, and goal 4 stays false for exactly those boards.

### B4 — Merge-2 interaction contract (M8) undefined; merge 2 cannot start
- Severity: Blocker
- Evidence: plan steps 9-13. Zoom-out M8: no user gesture/entry point for walkaround/shove, no shove entry semantics beyond uuid/dx/dy (view_commands.py:242-244), no direct→walkaround→shove fallback chain, no behavior at maxExpand exhaustion or would-be cascade.
- Rationale: step 12's Playwright tests ("walkaround detours a blocked route; shove moves one track") have nothing to drive — there is no command schema or trigger to call. Step 10 says "add-track with `shove:`" but does not define the shove object, the interaction decision rule, or exhaustion behavior. This is three sentences of contract the plan simply omits.

## Majors

### M4 — Via two-layer + drill still missing; step 3 ships the known defect
- Severity: Major
- Evidence: plan step 3 ("_route_check ... unchanged"); zoom-out M4: view_commands.py:120-123 checks the via's own layer only, no drill/hole clearance, and the client preview (scene.ts clearanceHit) must apply the same or preview≠enforcement returns. Step 6's oracle (tracks_crossing-style clean/violation) does not exercise via-on-other-layer or hole clearance.
- Rationale: an F.Cu via within clearance of a B.Cu track passes server and preview while kicad-cli flags it — the defect phase 4 exists to eliminate. The plan leaves both the server fix and the client-side mirror to the implementer, including the undecided hole-clearance semantics (which rule value applies to drill). No oracle covers either hole.

### M5 — Shove endpoint detachment (M5 in zoom-out) unhandled; step 10 specifies the insufficient cross-check
- Severity: Major
- Evidence: plan step 10 ("shoved tracks ... cross-checked against each other (not just uuid-exempted)"). Zoom-out M5: whole-track translation detaches pad/via endpoints (view_commands.py:259-264, walk.ts:18), silent open circuit, no DRC backstop.
- Rationale: the cross-check covers clearance only. The plan never says refuse-vs-truncate for a displaced pad/via-attached endpoint, so the implementer must decide the safety policy. Step 12 has no shove-endpoint oracle.

### M6 — Walkaround 45° transform still named "collinear merge", which cannot produce diagonals
- Severity: Major
- Evidence: plan step 9 ("post-process paths to 45-degree postures with collinear merge"). Zoom-out M6: collinear merge of an 8-direction staircase cannot create 45° diagonals; corner-cutting needs per-cut clearance re-validation and must flow through server-side `_route_check`.
- Rationale: the step names a transform that does not do what the acceptance item requires ("Walkaround outputs 45-degree postures"). The implementer must design the actual corner-cut/revalidate transform and its server interaction — an impactful algorithm decision left open. The 45° claim is unverifiable as written.

### M7 — Parity-row bookkeeping still wrong (rows 58-60/61)
- Severity: Major
- Evidence: plan step 7 ("tick rows 58-61") — row 61 is walkaround/shove, a merge-2 deliverable; plan step 13 ("check off rows 61-62") — row 62 is differential pairs, a stated non-goal. Rows: 58 clearance, 59 width/via, 60 drag, 61 walkaround/shove.
- Rationale: executing the plan literally marks walkaround done at merge 1 and differential pairs done at merge 2, corrupting the parity doc. Fix is mechanical: merge 1 = rows 58-60, merge 2 = row 61, drop 62.

### M9 — D-drag geometry under-specified: no grab point in schema, no neighbor re-posturing rule
- Severity: Major
- Evidence: plan step 3 ("split-at-grab on the segment under the cursor, slide diagonals in pcbnew posture (nearest-neighbour, no free translation)"). Live check: no "grab" field exists in view_commands.py (drag-track schema is uuid/dx/dy, lines 287-296). Zoom-out M9: the neighbor re-posturing rule (which far endpoint moves, how 45s are kept) is unnamed, and split-at-grab is scope, not parity — the prior review says defer it (no pcbnew oracle exists).
- Rationale: "split-at-grab" requires the client to send a grab point and the server to accept it, plus undesigned split/merge ledger semantics for the split segment. "Slide diagonals ... nearest-neighbour" does not state which endpoints move, so goal 2 (posture after drag, no free translation) is not derivable into code. Step 6's test can only assert "posture after drag" against an unspecified rule — the test author decides the geometry, which is the design decision this standard forbids.

## Nits

### N1 — Plan does not record the two root-cause fixes as done; restates in-tree work as fresh
- Severity: Nit
- Evidence: plan step 2 ("keep the `import board_rules` fix"), step 1 (DEFAULTS "with `name` key" as work to do), step 6 ("covers the fixed `class`/`name` bug"). Live check: `import board_rules  # noqa: E402` exists at view_api_v1.py:56; `DEFAULTS = {"name": "Default", "clearance": 0.2, ...}` exists at board_rules.py:31-34. Git: board_rules.py and both test files are untracked; view_api_v1.py is modified.
- Rationale: neither fix is recorded as done-and-verified; step 1 presents already-written code as a task, and step 6 simultaneously calls the bug "fixed". An implementer cannot tell fresh work from existing work, inflating the diff and the review surface (Stage 5 F1 / zoom-out: rewrite as a delta list). One line each: "import fix — in tree, verified" and "DEFAULTS name key — in tree, verified".

### N2 — rules.ts mirror (N1 in zoom-out) still in the plan
- Severity: Nit
- Evidence: plan step 4 ("import the single set from one new TS module (web/src/pcb/rules.ts) mirroring board_rules.DEFAULTS").
- Rationale: a second cross-language source of truth is the exact drift class this phase exists to kill (doc lines 165-168). Prior review: drop the module; payload defaults are the client's only truth, at most one pre-load fallback constant.

### N3 — Spatial index is YAGNI
- Severity: Nit
- Evidence: plan step 9 ("index obstacle segments spatially").
- Rationale: no measurement exists, no client-side spatial structure precedent exists in web/src, and the 40k-node ceiling is already documented. Prior review says delete it; heap fix stays.

### N4 — Session/agent id source unspecified
- Severity: Nit
- Evidence: plan step 2 ("pass the acting session/agent id into the edit commands (ledger attribution, currently `session: null`)").
- Rationale: the plan never says where the id comes from (header? body? which field?). Also the parenthetical misdescribes the code: edit_session.py resolves no-session edits to "default" (zoom-out N2). One sentence each closes it.

### N5 — Unnamed files: plumbing tests and Playwright specs
- Severity: Nit
- Evidence: plan step 3 ("old plumbing tests ... get explicit `force: true`") — no file names; step 6 ("extend the existing D-drag and width-preset specs") — no spec paths. Live check: specs live under web/e2e/ (routing.e2e.ts, pcb.e2e.ts); the test files named in step 6 do exist untracked in tests/.
- Rationale: the implementer must hunt for which tests force-clear and which spec files hold D-drag and width presets. File-exactness is the standard; the names are one line each.

### N6 — "Each item leaves the suite green" is unverifiable for steps 4-5
- Severity: Nit
- Evidence: plan line 188 ("Order matters: each item leaves the suite green"); steps 4-5 switch the client's source of truth (delete client constants, server-payload lookups) while step 6 is where tests change.
- Rationale: mid-sequence, existing vitest/Playwright expectations against the old client constants (one known disagreement: 0.2 vs 0.25, zoom-out N3) will fail before step 6 lands. Either reorder test updates in lockstep with client steps or drop the per-item-green claim and state the green points (end of each merge).

## Acceptance checklist audit

Items are verifiable only where the steps define the behavior. Failing as
written: item 2 (preview == server) is vacuous without B1/B2; item 3 (DRC
oracles) cannot pass honestly without pair-clearance and via-hole oracles
(B1, M4); item 5 (walkaround 45°) is unachievable via collinear merge (M6);
item 8 (400-refusal note) cites behavior no step implements (B3). Items 4, 6,
7 are verifiable once M9, the delta-list rewrite, and N4 are fixed.

## Bottom line

4 blockers, 5 majors, 6 nits. Merge 1 needs: per-pair resolution in both
consumers (B1), the per-(net,layer) payload schema written down (B2), the
refusal path implemented or the contract note deleted (B3), via two-layer +
drill in server and client with oracles (M4), D-drag geometry pinned (M9),
parity rows corrected (M7), and the two done fixes recorded as done (N1).
Merge 2 cannot start until the interaction contract (B4) exists, and carries
M5/M6 with it. No finding re-architects the resolver, the ledger, or the
two-merge split.

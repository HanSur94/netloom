# Comprehension Report — phase4-board-rules-routing.md

Naive-reader audit (persona egm-comprehension, Mode REVIEW). Scope: lines 1-185 (feature) and 186-278 (implementation). Baseline read: docs/design/netloom-v6-parity.md lines 78-131 plus spot checks of the parity table (rows 58-61), scripts/netloom/board_rules.py (DEFAULTS) and web/src/pcb/walk.ts (ponytail header). Critique only; findings ordered by severity.

## Findings

### B1 [Blocker] — The preview==enforcement acceptance test is not defined testably
- Scope: goal 1 (lines 46-48), merge 1 item 1 (lines 104-105), test item (lines 230-231), acceptance checklist (lines 267-268).
- Why: this is the phase's central acceptance criterion ("tested, not assumed"), yet nothing in the doc makes it executable. No sample boards are enumerated; no mechanism is stated for comparing a previewed value with a server-accepted value (unit test over the summary payload? Playwright reading editor state against a server response?); no pass threshold (every net on every sample? per-constraint equality?). Line 231 asserts "preview value == accepted value" where "accepted value" is an observable the doc never defines anywhere. An implementer of the acceptance test guesses fixtures, harness, and assertion.
- Pin down: the exact fixture list (which .kicad_pro/.kicad_dru variants, including a no-.kicad_pro and a broken-.kicad_dru board); the harness that obtains both values; the equality assertion per constraint (clearance, track width, via diameter); and what "what the server accepts at commit" means operationally (commit with previewed values succeeds; commit with deviating values 400s?).

### B2 [Blocker] — Walkaround/shove have no interaction contract: trigger, entry point, or request shape
- Scope: goal 3 (lines 52-54), merge 2 items 6/7 (lines 130-143), items 10/11 (lines 245-250).
- Why: the doc never says how a user causes a walkaround or a shove. Is walkaround a mode on add-track, an automatic fallback when the direct route fails clearance, or a separate command/gesture? There is no UI entry point, no request path, and the `shove:` parameter on add-track (line 245) has no defined shape or semantics (boolean? target net id? displacement hint?). The shove trigger "where the walkaround is unreasonable" (line 53) is undefined and untestable. Merge 2 cannot start: the trigger is what the Playwright tests (lines 141-143, 256-257) have to drive.
- Pin down: the user gesture and request path for walkaround and for shove; the decision rule direct → walkaround → shove (A* failure? node-budget exhaustion? path-length ratio?); the shove request schema.

### M3 [Major] — Parity-row bookkeeping contradicts the two-merge split
- Scope: merge 1 item 7 (lines 232-233), merge 2 item 13 (line 258); parity doc rows 58-61.
- Why: merge 1 is told to tick rows 58-61, but row 61 *is* "walkaround, then push-and-shove" (parity doc line 61), which the design assigns to merge 2. Merge 2 is then told to "check off rows 61-62" — row 62 does not exist in the parity doc (rows 58, 59, 60, 61 are the routing rows; no 62). Following the doc literally marks walkaround/shove done at merge 1 and ticks a nonexistent row at merge 2.
- Pin down: merge 1 = rows 58-60; merge 2 = row 61 only; delete the reference to row 62.

### M4 [Major] — Ceiling behavior undefined: what happens at the 40k-node bound and at shove-cascade
- Scope: lines 41, 136-137, 162-163, 243-244; goal 3.
- Why: "explicit ceiling" is named (single-level shove, 40k-node walkaround bound) but the behavior at the ceiling is never stated. Does walkaround fail, fall back to shove, fall back to a forced direct route, or 400? Is maxExpand exhaustion the definition of "walkaround is unreasonable"? If the shove would need a cascade, what does the command return? None of this is testable as written.
- Pin down: the fallback chain at node-budget exhaustion and the refusal/error contract when a shove would cascade.

### M5 [Major] — D-drag geometry is under-specified: no assertable expected result
- Scope: goal 2 (lines 49-51), merge 1 item 3 (lines 113-118), item 3 (lines 206-208), tests (lines 223-225).
- Why: "slide diagonals like pcbnew (nearest-neighbour posture, no free translation)" defines neither the neighbour metric (nearest posture to the cursor? to the drag vector? nearest grid point?) nor the resulting coordinates, so the test's "posture after drag" assertion has no expected value an implementer could write. Split-at-grab is likewise unpinned: do the two halves keep their anchors while the grab point becomes a corner that moves with the cursor? Do collinear halves re-merge afterward? What happens when the cursor moves past a segment endpoint (clamp? keep sliding)? Dragging an endpoint/vertex vs a midpoint, and multi-segment drags, are unaddressed.
- Pin down: the exact coordinate rule for a diagonal segment under drag (metric, clamp behavior, split semantics, post-drag collinear merge), with one worked numeric example.

### M6 [Major] — "Drag vias axis-aligned" has no referent for a point object
- Scope: lines 50, 116, 208; tests (line 224).
- Why: a via has no orientation; "axis-aligned" is undefined for it (movement locked to one axis? via must remain on grid? aligned to what?). An implementer cannot implement or test via-drag from this sentence.
- Pin down: the via movement constraint (free on-grid movement, x/y axis lock, or otherwise).

### M7 [Major] — kicad-cli oracle assertions: "clean" and the violation fixture are undefined
- Scope: merge 1 item 4 (lines 119-122), tests (lines 226-229, 255), checklist (line 269).
- Why: "assert the former is clean" never defines clean — exit code 0? zero violations of error severity while warnings/annotations are tolerated? The fixture is also missing: which sample board, which nets/layers, and what the forced violation is (geometry + magnitudes) such that the reported token is exactly `tracks_crossing` and not a clearance token or something else. Merge 2's "walkaround detour is DRC-clean" (line 255) adds the question of whether the detour's endpoints connect to pads and whether unconnected/connectivity checks are part of "clean".
- Pin down: fixture boards; construction of the forced violation; the severity filter; exact expected report tokens and exit codes for both oracles.

### M8 [Major] — Net-class vs custom-rule precedence and the approx-trigger set are undefined
- Scope: lines 88-94, 109-111, 169-173, 193-199.
- Why: "last matching rule wins per constraint" orders custom rules among themselves but never says how .kicad_pro net-class values combine with .kicad_dru custom rules (do custom rules always override net classes? only when a rule matches a net?). And "a custom rule was dropped or a condition unsupported" (lines 110-111, 197-198) never enumerates the unsupported set — regex conditions are named at 169-173, but the closed list of supported condition vocabulary (and everything else → approx) is not. The approx flag cannot be re-derived from the doc.
- Pin down: the precedence rule between net classes and custom rules; the closed list of supported conditions; everything else → approx.

### M9 [Major] — Enforcement contract for D-drag contradicts goal 4's 400-refusal
- Scope: lines 83-84, 116-118, 218, 276-277; goal 4 (lines 55-57).
- Why: goal 4 says violating edits are refused with 400 (force:true as the bypass), but the plan keeps `force: true` on every drag-track user gesture (line 116), so drags can commit violations with no refusal. The doc never states whether drags are exempt from the 400 behavior or are forced-then-flagged, so the "400-refusal behavior change" merge note (line 277) cannot be written and API callers don't know the drag contract.
- Pin down: whether drag-track enforces clearance at commit, whether its force is unconditional, and the exact wording of the behavior-change note for drags.

### M10 [Major] — Ledger attribution source unspecified
- Scope: lines 123, 202-204, 276.
- Why: "pass the acting session/agent id into the edit commands" — the doc never says where the server reads it from (request header? JSON body? auth middleware?), so the implementer invents the contract and the checklist item (line 276) can't be verified against a defined source.
- Pin down: the request field/header carrying the session/agent id and its propagation into the ledger op.

### M11 [Major] — Shove mechanics: displacement rule and cross-check semantics undefined
- Scope: lines 137-140, 245-247, 252-253.
- Why: "one blocked track is displaced" gives no displacement rule (direction, magnitude, posture preservation of the shoved track). "Cross-checked against each other, not just exempted by uuid" doesn't say what is checked — clearance between the two shoved tracks? each shoved track still passing _route_check against everything except the exempted pair? The shove param shape is unstated (see B2). The byte-exact undo oracle (lines 138-139, 252) is fine, but the shove operation it wraps is not.
- Pin down: the displacement algorithm; the exact cross-check assertion; the shove request schema.

### N12 [Nit] — DEFAULTS tuple not key-mapped in the doc
- Scope: lines 193-194.
- Why: "values 0.2/0.2/0.6/0.3" invites transposition; the code (board_rules.py lines 31-37) defines clearance 0.2, track_width 0.2, via_diameter 0.6, via_drill 0.3. State the key order.

### N13 [Nit] — "Four disagreeing default constants" only shows two values
- Scope: lines 101-104.
- Why: four constants are named but only the track_width disagreement (0.2 vs 0.25) is given; the other divergent defaults are unstated.

### N14 [Nit] — "Sample boards" never enumerated; test bookkeeping loose
- Scope: lines 104-105, 267-268; line 210; lines 28-29, 220-224.
- Why: acceptance runs "on every sample board" but no fixture list exists (which rule variants: with/without .kicad_pro, with regex rules, broken .kicad_dru). The "old plumbing tests" that get explicit force:true (line 210) are unnamed, and it's unclear whether the 209/209 count includes the untracked test files. The Node-version pin (line 126) doesn't name its target doc file.

### N15 [Nit] — summary() payload schema not specified
- Scope: lines 92-94, 211-214, 215-217.
- Why: client changes in both merges depend on the exact JSON shape (classes, custom rules, by_net, layer_rules, defaults — field names and types). The schema exists in code, but the design should state it or point at the exact function so the client/server contract is reviewable.

## Explain-back (what the doc says will be built, why, how verified)

- What: Merge 1 — one server-side rule resolver (board_rules.RuleSet over .kicad_pro net classes and the routing subset of .kicad_dru) becomes the single source of truth; summary() feeds the client preview and _route_check feeds enforcement; the read path degrades to defaults with an approx flag; D-drag gains split-at-grab, diagonal slide, and via drag with one-ledger-step byte-exact undo; edits carry session/agent attribution; kicad-cli DRC oracle tests are added. Merge 2 — the existing walk.ts A* is fixed (binary heap, spatial index, 45-degree post-processing) and a single-level shove is added to add-track with byte-exact undo; Playwright e2e for walkaround, shove, and rule-sized vias.
- Why: the editor's hard-coded 0.2 mm clearance preview ignores project rules, so users route copper the board's DRC rejects; drag breaks 45-degree postures; blocked routes have no way around obstacles. kicad-cli DRC is declared the final authority.
- How verified: whole suite green per merge (pytest, vitest, tsc, vite, Playwright); preview==enforcement on every sample board; DRC oracles (compliant route clean, forced violation flags tracks_crossing); byte-exact undo oracles; approx-flag degrade test; parity rows 58-61 ticked and the netloom skill re-synced. The verification items themselves are where the doc is weakest — see B1, B2, M3-M7.

Status: resolved

# Goldfish Annotated Review Report

**Target:** `docs/designs/phase4-board-rules-routing.md` (full file)
**Sources:** zoom_out_report, comprehension_report, critic_report, intermediate_zoom_out_report, implementation_readiness_report (stages 5-9)

## Prioritized Findings & AI Suggestions

### 1. Plan ignores the design's own correctness findings [egm-implementation-readiness] — High
* **Scope:** L186-278 (Detailed Implementation Plan)
* **Discrepancy:** Per-pair clearance, per-(net,layer) payload redesign, dropped-rule 400 refusal appear in goals/checklist but no step implements them; step 3 says `_route_check` 'unchanged', step 5 keeps the lossy by_net/layer_rules schema.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Rewrite section 7 as a delta against the live tree with steps: (a) `board_rules.clearance_for(project, net_a, net_b, layer, kind)` returning max(net_a, net_b) per KiCad pair semantics, consumed by `_route_check` and the editor preview; (b) replace by_net+layer_rules with one per-(net,layer) resolved table in the payload; (c) drop-recording: `_load` records dropped/unsupported rules, `_route_check` refuses (400) when any rule was dropped unless force — `approx` becomes the refusal signal in the payload.

### 2. Merge-2 interaction contract undefined [egm-implementation-readiness] — High
* **Scope:** L186-278 steps 9-13
* **Discrepancy:** No trigger, no `shove:` schema, no fallback chain; Playwright tests have nothing to drive.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Add a subsection defining: walkaround triggers when A* detour exists within the 40k-node bound; shove triggers only when walkaround fails; `shove: {track_uuid, dx, dy}` recorded in the same ledger step; fallback chain walkaround → shove → 400 with a human-readable refusal; refused routes leave the file untouched.

### 3. Parity-row bookkeeping wrong [egm-structural, egm-style] — High
* **Scope:** L232-234, L258
* **Discrepancy:** Merge 1 ticks 58-61 (row 61 = walkaround/shove, merge 2); merge 2 ticks 61-62 (row 62 = differential pairs, a non-goal).
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Merge 1 checks rows 58 (clearance), 59 (width/via presets), 60 (drag track/via); merge 2 checks row 61 (walkaround, push-and-shove). No row 62.

### 4. Plan restates already-done work; must be a delta [egm-codebase-details] — High
* **Scope:** L186-278
* **Discrepancy:** Root-cause fixes already in tree (view_api_v1.py:56 import; board_rules.py:31-34 DEFAULTS name key). Server shove + one-step undo implemented and tested (view_commands.py:234-284, test_routing_commands.py:57-76); walkaround + shove live in editor.ts:565-594; step-5 payload lookups exist (editor.ts:196-222).
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Rewrite section 7 as "Delta: what exists vs what remains", starting from a verified `git status` + suite run; mark the two bug fixes as DONE (with file:line), and reduce merge 2 to: interaction contract, per-pair/via/drill correctness, 45-degree post-processing, endpoint guard on shove, oracles + Playwright.

### 5. Suite-green claim refuted (208/1) [egm-codebase-details] — High
* **Scope:** L26-27, checklist
* **Discrepancy:** Latest live run: 208 passed, 1 failed (`test_erc_positions_land_on_pins`, 100x ERC unit drift vs kicad-cli 10.0.7). My earlier run was 209/209 — kicad-cli version drift between runs.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** First plan step: re-run the full suite, record the result and kicad-cli version; fix or document the ERC drift (pin kicad-cli version or update the oracle constants) before feature work. Remove the absolute 'green' claim.

### 6. `_route_check` mechanism claim false [egm-codebase-details] — Medium
* **Scope:** L96-97 (step 3)
* **Discrepancy:** view_commands.py:102-133 resolves via `board_rules.clearance_for(project, ...)`, never reads `doc.rules`.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Step 3 text: `_route_check` calls `board_rules` directly; `doc.rules` is the payload-side summary object for the editor, not the enforcement path. One resolver, two consumers — enforcement via direct call, preview via payload.

### 7. Attribution claim misdescribes code; mechanism undecided [egm-structural, egm-codebase-details] — Medium
* **Scope:** L123-124, goal 5
* **Discrepancy:** edit_session.py:238 generates random `s-<hex8>` sessions; view_api_v1.py:709 passes no actor into apply — not 'session: null' and not 'default'; mechanism undecided.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Correct the claim to the verified state; add a decision to the plan: the API passes the acting agent id (header or body field) into `apply`, ledger stores it, tests assert it. One sentence, no new abstraction.

### 8. Fifth divergent default constant [egm-codebase-details] — Medium
* **Scope:** L89-91 (merge 1 item 4)
* **Discrepancy:** view_commands.py:236 server default width 0.25 vs board_rules DEFAULTS 0.2 (plus the client.ts/editor.ts pair).
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** The unification step enumerates all four copies incl. view_commands.py:236 and deletes three.

### 9. Via one-layer + drill; shove endpoint guard; 45-degree transform [egm-design, egm-zoom-out] — Medium
* **Scope:** L101-105, L117-128, L135-141
* **Discrepancy:** Via clearance checks one layer, drill unmodeled; shove translates whole tracks and can detach pad/via endpoints (open circuit); 'collinear merge' cannot produce 45-degree postures.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Design text: via clearance = both layers + hole (drill/2 + clearance); shove refuses when either endpoint is pad/via-attached (or breaks the attachment and re-connects — choose refuse, simpler); replace 'collinear merge' with 'per-diagonal re-validation against DRC + 45-degree corner rounding', and say walkaround output is post-validated with kicad-cli DRC before commit.

### 10. D-drag grab point missing from command schema [egm-design] — Medium
* **Scope:** L103-108
* **Discrepancy:** Split-at-grab asserted without the grab point in the schema.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Drop split-at-grab (parity row 60 needs 45-degree slide + via drag only; stage 8 YAGNI cut). Keep: drag slides the segment maintaining 45s, neighbors' shared corners follow (existing code), vias drag axis-aligned. Add grab point only if a parity gap shows later.

### 11. Unsupported rules dropped silently; enforcement on reduced set [egm-design, egm-zoom-out] — Medium
* **Scope:** L54-57, L62-64
* **Discrepancy:** board_rules.py:262-264 drops hasNetclass/regex/inequality conditions with no record; server still enforces the reduced set, so accepted copper can fail kicad-cli DRC.
* **AI Suggestion:** PROPOSE FIX (absorbed into Finding 1c)

### 12. Spatial index premature [egm-zoom-out stage 5] — Low
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Keep the heap for the open set; defer the spatial index — bbox prefilter first, index only when a 40k-node board measurably janks.

### 13. Scope inflation: plan re-describes implemented work [egm-zoom-out stage 5] — Low
* **AI Suggestion:** PROPOSE FIX (absorbed into Finding 4)

### 14. Style: undefined terms + unverified claims [egm-style x2] — Low
* **Discrepancy:** 'D-drag', 'ledger', 'L-item', 'collinear merge', 'nearest-neighbour', 'review swarm' undefined; 'used most often' unverified; '400-refusal behavior change' referenced but never stated; '(untracked, exists)' assumes the author's tree.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Add a Terminology paragraph after the Overview (D-drag, ledger, walkaround, shove, clearance pair semantics). Delete the frequency claim. State the 400 behavior once in the plan with the force escape hatch. Replace '(untracked, exists)' with paths + a 'git add' note in the commit steps.

### 15. Comprehension gaps: fixtures/thresholds/oracle definitions [egm-comprehension] — Medium
* **Discrepancy:** preview==enforcement test has no fixture/harness/threshold; kicad-cli 'clean' undefined (severity filter, fixture); D-drag expected coordinates unassertable; shove/40k fallback undefined.
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** Checklist pins: preview==enforcement asserts byte-equal values for every sample board's net pairs (the two e2e fixture projects); oracle 'clean' = `kicad-cli pcb drc` exit 0 and zero `tracks_crossing`/clearance markers on the fixture board; violation fixture = a deliberately too-close cross-net pair flagged by name; D-drag oracle = specific coordinate asserts for horizontal and diagonal drags on a 3-segment fixture; fallback = refusal with the file untouched (Finding 2).

## Summary
- PROPOSE FIX: 15 (grouped from ~40 raw findings; overlaps absorbed into the 5 High items)
- CONTEST: 0
- Applying all = one rewrite of section 7 into a delta plan + targeted edits to sections 2/3/5 + terminology + checklist.

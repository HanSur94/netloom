# Design Critique — phase4-board-rules-routing.md (lines 1-185)

Persona: egm-design (Design Critic, REVIEW) · Standard: feature-spec-standard
Scope read: problem, overview, goals, non-goals, technical plan, alternatives.
Grounded against: scripts/netloom/board_rules.py, view_commands.py, view_api_v1.py,
pcb_model.py, web/src/pcb/editor.ts, scene.ts, walk.ts.

## Blockers

### B1. Clearance is resolved per-target-net only; KiCad DRC resolves per pair
- Evidence: board_rules.py:331-332 (`clearance(net)` -> single float);
  view_commands.py:121-128 (`_route_check` passes only the target net's
  `clearance_for(...)` to `segment_collisions`); editor.ts:217-223
  (`clearanceFor(net, layer)`), scene.ts:207 (one `clearance` threshold).
- Rationale: KiCad computes clearance between two copper items as the larger of
  the two nets' clearances (net classes or custom rules). Routing a 0.2 mm net
  past a 0.5 mm power net: client preview says OK (0.3 > 0.2), server accepts
  (0.3 > 0.2), kicad-cli DRC flags it. Preview and enforcement "agree" — both
  are wrong, so goal 1 (doc:46-48) and goal 4's authority claim (doc:55-57)
  both fail, and the oracle test only catches this if it happens to route near
  a higher-clearance net.
- Fix: clearance must be a function of both nets: `clearance_for(net, layer,
  other_net)`; `_route_check` must resolve the pair value against each
  obstacle's net, and the payload must give the client enough to do the same
  (per-net-pair resolution or obstacle-net-aware preview).

### B2. Via clearance is checked on one layer only; vias span all copper layers
- Evidence: view_commands.py:119-128 — for `kind == "via"` the check reuses the
  track branch with `layer = t["layer"]` (the via's layer); `segment_collisions`
  (pcb_model.py:280-298) applies `layer_match(layer, obs.layers)`, so a B.Cu
  track within clearance of a via added on F.Cu is never examined. Drill/hole
  clearance is not modeled at all.
- Rationale: a via placed near a B.Cu track passes `_route_check` and the
  preview; kicad-cli flags the violation. That is precisely the
  "editor accepts, DRC rejects" defect phase 4 exists to eliminate, and the
  plan's via work (doc:41, 116, 143) only mentions rule-sized diameters, never
  multi-layer enforcement.
- Fix: for vias, run the clearance check against obstacles on every copper
  layer the via spans (or at minimum all layers present in `items`), and state
  what happens with via-to-pad (annular ring) and hole clearance.

## Majors

### M1. Unsupported custom rules are dropped silently, and enforcement still runs on the reduced rule set
- Evidence: board_rules.py:84-89 (tokenizer accepts only `A.NetClass|NetName|
  Layer|Type ==/!=`); board_rules.py:262-264 (`parse_condition` failure ->
  `condition = None` -> rule skipped in `_dru_rules`, no record kept).
  KiCad boards routinely use `A.hasNetclass('X')`, `A.intersectsCourtyard`,
  regex and inequality conditions — all dropped by this parser.
- Rationale: the `approx` flag (doc:110-112) only makes the client show a
  warning; the server still enforces the *reduced* clearance and accepts edits
  kicad-cli rejects. Worse, the plan never says the drop-detection plumbing
  (`_dru_rules` recording drops) will be added — today nothing records them, so
  the flag has no data to read. Enforcement under a dropped rule must be
  conservative: when any clearance/track_width/via rule is dropped, `_route_check`
  should refuse (400) unless `force`, not silently enforce the wrong value.
- Also: the doc's "last matching rule wins" (doc:91-92) happens to match
  KiCad's documented bottom-up evaluation (later rules evaluated first), but
  the design never states that equivalence or its per-constraint caveat; a
  fresh reader cannot tell whether this is a deliberate property or luck.

### M2. `layer_rules` in the summary payload is net-blind and leaks compound conditions to every net
- Evidence: board_rules.py:362-370 (`_literal_layer` extracts a layer from
  compound conditions like `A.Layer == "F.Cu" && A.NetClass == "HV"`);
  board_rules.py:348-352 (layer_rules keyed by layer only); editor.ts:217-222
  (`clearanceFor` returns `layer_rules[layer].clearance` for *every* net on
  that layer).
- Rationale: the client preview then applies the HV-on-F.Cu clearance to signal
  nets on F.Cu while the server resolves per net — preview and enforcement
  diverge, violating the merge-1 acceptance "on every sample board, the
  previewed clearance/width/via equals what the server accepts at commit"
  (doc:104-105). This is the exact "layer_rules semantics drift" the doc
  claims to be killing (doc:166).
- Fix: drop the lossy layer_rules map or scope it by net; have the client
  resolve clearance through the same condition-evaluating code path the server
  uses, or ship a per-(net,layer) resolved table.

### M3. D-drag re-posturing of neighbor segments is unspecified; current code breaks 45-degree postures
- Evidence: view_commands.py:316-337 — for each adjacent segment only the
  shared endpoint moves; a 45-degree neighbor becomes an arbitrary-angle
  segment. The plan (doc:113-118) says "slide them like pcbnew ... split long
  segments at the grab point" but never defines the re-posturing algorithm,
  nor that the grab point must be added to the drag-track schema (today the
  server receives only uuid/dx/dy, view_commands.py:290-292).
- Rationale: goal 2's acceptance ("diagonals behave like pcbnew") is
  unverifiable without the mechanism; splitting at the grab point creates new
  segments whose add/delete must be ledger ops for byte-exact undo, which is
  also unstated.
- Fix: specify exactly how each neighbor's far endpoint is adjusted to keep
  45-degree posture (slide along axis, per pcbnew), add the grab point to the
  command, and enumerate the inverse ops for split/merge in the ledger.

### M4. Shove can silently break connectivity (pad/via-attached endpoints get detached)
- Evidence: walk.ts:18-29 (`shovePlan` translates the whole track); server side
  applies a `translate` op to the moved track (view_commands.py:268-271) with
  no check that its endpoints remain on pads/vias.
- Rationale: the single-level shove (doc:137-140) covers clearance
  cross-checking only. Pushing a track whose endpoint lands on a footprint pad
  detaches the connection; kicad-cli DRC does not reliably flag open
  connections, so the board is silently broken. The design's cross-check item
  ("not just exempted by uuid") is necessary but not sufficient.
- Fix: refuse (or truncate) a shove whose displaced endpoint is pad/via-attached,
  or shove only the interior span; state which, and add an oracle for it.

### M5. Walkaround post-processing to 45-degree postures can re-introduce clearance violations
- Evidence: doc:132-135 promises "post-processed to 45-degree postures
  (collinear merge)". Collinear merge of consecutive grid points cannot produce
  45-degree postures from an 8-direction staircase — that requires replacing
  two axis steps with a corner-cutting diagonal, which passes sqrt(2)/2 closer
  to any obstacle sitting at the inner corner than either axis leg did.
- Rationale: without mandating a clearance re-check of every post-processed
  diagonal, the committed walkaround can violate DRC even though every A*
  expansion was blocked-checked. The plan names only "collinear merge", so the
  stated acceptance (pcbnew-style 45-degree output, doc:52-53) is either
  underspecified or unachievable as written.
- Fix: specify the staircase-to-45 transform and require per-diagonal
  re-validation against obstacles (and feed the result through the server-side
  `_route_check`, which already covers it).

### M6. No Risks & Limits section — feature-spec-standard compliance gap
- Evidence: sections of the reviewed range (doc:5-183): Problem, Overview,
  Goals, Non-Goals, Technical Plan, Alternatives. The standard requires the
  spec to "explicitly call out its own constraints ... potential failure
  modes, security implications, scalability limits, and how they will be
  mitigated." The only risk notes are scattered `ponytail:` comments
  (doc:135-136) and the `approx` flag.
- Rationale: failure modes that matter here (stale rule cache after
  .kicad_dru edits, A* non-termination/`maxExpand` exhaustion UX, force-bypass
  auditability, concurrent editors on one board) have no home in the document.
- Fix: add a short Risks & Limits section naming each and its mitigation; the
  alternatives rule is satisfied, this one is not.

## Nits

### N1. Stale rules payload after .kicad_dru/.kicad_pro edits
- Evidence: view_api_v1.py:158-172 caches the PCB document (with `rules`
  stamped by `board_rules.attach`, view_api_v1.py:168-169) keyed only on the
  pcb file's stat. `rules_for` re-checks mtimes (board_rules.py:390-405) but
  only runs when `document()` re-runs.
- Rationale: editing the dru file without touching the pcb file leaves the
  preview on stale rules until the pcb file is rewritten. Latent bug for phase
  5's setup UI; one sentence in Risks would cover it.

### N2. Walkaround snaps start/end to the 0.25 mm grid and the caller must bridge the gap
- Evidence: walk.ts:45-51 snaps both endpoints to grid multiples; the returned
  path starts at the snapped point, and the first/last legs from the user's
  actual cursor are left to the caller (editor.ts:567).
- Rationale: endpoint displacement up to ~0.177 mm per axis, and the bridge
  legs can be off-grid or diagonal — unstated in the design. Document it or
  snap only the interior.

### N3. Unknown nets share netcode -1 and are treated as the same net
- Evidence: view_commands.py:115 (`codes.get(net, -1)`); pcb_model.py:283-289
  skips obstacles with the same netcode.
- Rationale: clearance between two different unknown nets is never checked.
  Low probability, silently wrong; a `netcode: None means distinct` rule would
  close it.

### N4. Oracle tests only name `tracks_crossing`; the pair-clearance and via-multilayer holes (B1, B2) have no planned oracle
- Evidence: doc:119-122 specifies one compliant route and one forced violation
  asserting `tracks_crossing`.
- Rationale: the most dangerous divergences from kicad-cli are cross-class
  clearance and multi-layer via clearance, which produce different DRC codes
  (`clearance` violations, `tracks_crossing` is for shorts). Add oracles that
  force those two cases; otherwise the suite stays green while B1/B2 ship.

### N5. `force: true` is not attributable to gesture vs agent
- Evidence: doc:116-117 ("drag-track keeps force: true for the user gesture");
  `_route_check` (view_commands.py:109-110) cannot tell who sent the override.
- Rationale: with agent attribution being added (doc:123-124), record whether a
  forced, DRC-failing edit came from a human gesture or an agent; the audit
  ledger otherwise hides the riskiest edits.

### N6. `by_net` in the payload is resolved layer-less, so layer-conditional width/via rules never reach the client's per-net values
- Evidence: board_rules.py:343-347 (`for_net(net)` without layer); editor.ts:197-201.
- Rationale: server validates clearance only (not width), so the consequence is
  a cosmetic width/via-size preview divergence on boards with layer-conditional
  rules — but goal 1 claims preview equals server for width and via size too.
  Either resolve per (net, layer) or narrow the acceptance criterion.

## Standard compliance summary
- Problem: covered. Goals/Non-Goals: covered. Architecture + data flow: covered.
- Alternatives: covered (six, each with a stated reason).
- Risks & Limits: missing (M6).

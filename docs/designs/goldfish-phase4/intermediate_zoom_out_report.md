# Intermediate Zoom Out — phase4-board-rules-routing.md (Stage 8 of 9)

Persona: egm-zoom-out (Skeptical Architect) · Mode: REVIEW · Date: 2026-10-25
Target: docs/designs/phase4-board-rules-routing.md (full file)
Baseline: zoom_out_report.md (Stage 5), comprehension_report.md (Stage 6),
critic_report.md + critic_design.md / critic_structural.md / critic_style.md (Stage 7).
Live verification this stage: scripts/netloom/board_rules.py, view_commands.py,
edit_session.py, kicad_drc.py, web/src/pcb/walk.ts, editor.ts.

## Verdict

The design is salvageable by targeted edits. No finding forces a change to the
architecture: the single server-side resolver, one-payload-two-consumers flow,
the ledger with byte-exact undo, kicad-cli-as-authority, and the two-merge split
all survive. The document itself, however, carries a false core claim and needs
substantive edits — several findings are real design changes to resolution
semantics and enforcement policy, not wording.

### Architecture changes vs wording

Real design changes (bounded, no re-architecture):

- **Per-pair clearance (M1).** `clearance()` gains `other_net`; both consumers
  take max(target, obstacle). This does NOT break the single-source payload
  design — the payload keeps carrying per-net resolved values and the max is
  applied at consultation — and it does NOT break the editor.ts consumption
  model: editor.ts:588 already resolves per-obstacle clearance in the shove
  cross-check path, so the scalar→pair change is a patterned edit, not a
  rewrite. It does break the scalar-clearance assumption baked into
  scene.ts's single-threshold scan callbacks (editor.ts:553, 580), which must
  resolve per obstacle pair.
- **Payload granularity (M2).** by_net is layer-less (board_rules.py:345) and
  layer_rules is net-blind (348-352). Replace both with one server-resolved
  per-(net,layer) table. This is the only genuine payload redesign; the
  resolver→payload→consumer flow is untouched.
- **Conservative refusal on dropped rules (M3).** Small code, real API
  contract change; drop-recording plumbing must be added first (absent today).
- **Via multi-layer + drill (M4), shove endpoint guard (M5), walkaround 45°
  transform (M6).** Targeted fixes in existing functions; M4 and M6 must land
  in both consumers or preview≠enforcement returns.

Wording / scope only: Risks & Mitigations section (M10), parity-row
bookkeeping (M7), attribution wording and source (N2), constants count (N3),
jargon definitions (N4), frequency claim (N5), oracle reuse (N6), small gaps
(N7), approx UI scope (N8).

YAGNI cuts: spatial index (delete from plan; heap stays), split-at-grab
(defer until a pcbnew oracle demonstrates the divergence), rules.ts mirror
(delete — it re-introduces the cross-language drift class this phase exists to
kill).

Under-scoped: merge-2 interaction contract (M8), oracles for the pair-clearance
and via-multi-layer holes (critic N4) — without them the suite stays green
while the two wrong-clearance classes ship.

### Two-merge split

Still right, contents shift. Merge 1 absorbs M1-M4 (board_rules/_route_check
work, verifiable with oracles); merge 2 keeps walkaround + shove + M5/M6/M8.
Merge 1's "What changes" must be rewritten as a delta list: Stage 5 F1 showed
most of it already sits in the uncommitted tree, so the claimed diff inflates
the review surface and the merge risk.

## Findings

### M1 [Major] — Per-pair clearance invalidates the acceptance criterion; the architecture survives
- Evidence: board_rules.py:331 (`clearance(net)` → scalar); view_commands.py:121-128
  (`_route_check` passes target-net clearance only); editor.ts:217-221
  (`clearanceFor(net, layer)` scalar), editor.ts:553, 580-590 (per-obstacle
  clearance computed but never maxed with the target's).
- Rationale: KiCad resolves clearance per pair (max of both nets' values).
  Both consumers can agree with each other and still accept copper kicad-cli
  rejects, so goal 1's "preview equals what the server accepts" holds vacuously
  while goal 4's authority claim fails. Fix: resolution signature gains
  other_net; max applied at both consumers; acceptance re-stated as
  preview == server == kicad-cli per pair. Blocker for the document as
  written; not a blocker for the architecture.

### M2 [Major] — Payload schema is lossy in both dimensions; replace by_net + layer_rules
- Evidence: board_rules.py:343-347 (`by_net` built via `for_net(net)` with no
  layer); 348-352 (layer_rules keyed by layer only, extracted from compound
  conditions by `_literal_layer`); editor.ts:219 (layer_rules[layer] applied to
  every net on that layer).
- Rationale: the client leaks an HV-on-F.Cu clearance to all nets, and
  layer-conditional width/via rules never reach by_net. The payload as
  designed cannot carry what pair-aware preview needs — which is precisely the
  "layer_rules semantics drift" the doc claims to be killing (doc:165-168).
  Minimal fix: one server-resolved per-(net,layer) table replaces both maps.
  Single-truth survives; the schema as designed does not.

### M3 [Major] — Dropped rules are enforced as if absent; approx is a warning on top of wrong enforcement
- Evidence: board_rules.py:264 (`condition = None` on parse failure; nothing
  records the drop); doc:109-112 (approx flag only).
- Rationale: boards routinely use hasNetclass/regex conditions, all dropped.
  The server then accepts edits kicad-cli rejects — goal 4's claim is false
  for exactly those boards. Fix: when any clearance/width/via rule is dropped,
  `_route_check` refuses (400) unless force; approx becomes the refusal
  rationale. Drop-recording plumbing must be added first — today the flag has
  no data to read.

### M4 [Major] — Via clearance checked on one layer; drill unmodeled; preview side untouched
- Evidence: view_commands.py:120-123 (via branch: `a = b = t["at"]`, `layer`
  remains the via's own layer into `segment_collisions`).
- Rationale: an F.Cu via within clearance of a B.Cu track passes server and
  preview; kicad-cli flags it — the exact defect phase 4 exists to eliminate.
  Targeted fix in `_route_check` (all copper layers the via spans + hole), but
  the client preview (scene.ts clearanceHit) must apply the same or
  preview≠enforcement returns. Critic N4: oracles for pair-clearance and
  via-multi-layer are required — the doc's single named oracle
  (`tracks_crossing`) stays green while both holes ship.

### M5 [Major] — Shove detaches pad/via-attached endpoints: silent open circuit
- Evidence: view_commands.py:259-264 (whole-segment set-track-end ops);
  walk.ts:18 (shovePlan translates the whole track); no endpoint-connectivity
  check anywhere in the shove path.
- Rationale: cross-checking shoved tracks against each other only covers
  clearance. A shoved endpoint leaving its pad/via is a silent disconnect that
  kicad-cli does not reliably flag. Fix: refuse (or truncate) a shove whose
  displaced endpoint is pad/via-attached; state which; add an oracle.

### M6 [Major] — Walkaround "collinear merge → 45°" is unachievable as written; spatial index is YAGNI
- Evidence: doc:132-135 vs walk.ts:57-63 (8-direction lattice, sorted-array
  open set, no post-processing in code).
- Rationale: collinear merge of an 8-direction staircase cannot create 45°
  diagonals; corner-cutting replaces two axis steps with a diagonal passing
  closer to any obstacle at the inner corner, so every cut needs clearance
  re-validation, and the result must flow through server-side `_route_check`.
  Specify the transform, not just its name. Keep the binary-heap fix (bounded,
  ~25 lines). Delete the spatial index: no measurement exists, no client-side
  spatial structure precedent exists in web/src, and the 40k ceiling is
  already documented (Stage 5 F2).

### M7 [Major] — Parity-row bookkeeping contradicts the merge split and the doc's own non-goals
- Evidence: doc:232-233 (merge 1 ticks rows 58-61, but row 61 =
  walkaround/shove = merge 2); doc:258 (merge 2 ticks "61-62"; row 62 =
  differential pairs, a stated non-goal at doc:65); parity doc rows:
  58=clearance, 59=width/via, 60=drag, 61=walkaround.
- Rationale: following the checklist literally marks walkaround done at merge 1
  and differential pairs done at merge 2. Wording fix, but it corrupts the
  parity doc if executed: merge 1 = rows 58-60; merge 2 = row 61; delete 62.

### M8 [Major] — Merge-2 interaction contract undefined: trigger, schema, fallback chain
- Evidence: doc:130-143, 245-250; view_commands.py:242-244 shows only "shove
  must be a short list".
- Rationale: no user gesture or entry point for walkaround/shove, no shove
  entry semantics beyond uuid/dx/dy, no decision rule direct → walkaround →
  shove, no behavior at maxExpand exhaustion or a would-be cascade. Merge 2
  cannot start; its Playwright tests have nothing to drive. Under-scoped, not
  over-scoped: three sentences of contract close it.

### M9 [Major] — D-drag geometry under-specified; split-at-grab is scope, not parity
- Evidence: doc:113-118; view_commands.py:287-296 (drag-track schema is
  uuid/dx/dy only — no grab point); 316-337 (only shared endpoints move; a 45°
  neighbor becomes an arbitrary-angle segment).
- Rationale: goal 2 is unverifiable without the neighbor re-posturing rule
  (which far endpoint moves, how the posture is kept) and the grab-point
  schema. Split-at-grab: parity row 60 requires slide + via drag only, and no
  pcbnew oracle exists — defer it (Stage 5 F3) instead of adding segment
  split/merge ledger ops to the most-used interaction.

### M10 [Major] — Risks & Mitigations section missing (standard compliance)
- Evidence: doc §6 Alternatives runs straight into §7 Implementation; no risks
  section anywhere in the 278-line file.
- Rationale: required by feature-spec-standard (critic B1 / structural B1).
  Concrete entries it must name: stale rules cache after a .kicad_dru edit
  without a pcb rewrite (view_api_v1.py:158-172 caches on pcb stat;
  board_rules mtime re-check only runs when document() re-runs), maxExpand
  exhaustion UX, force-bypass auditability, concurrent editors. Pure addition;
  no architecture impact.

### N1 [Nit] — rules.ts mirror re-introduces the drift class this phase exists to kill
- doc:213-214. A second cross-language source of truth is exactly the "two
  implementations drifted" disease (doc:165-168). Drop the module; payload
  defaults are the client's only truth, at most one pre-load fallback constant.

### N2 [Nit] — Attribution claim misdescribes the code; source unspecified
- doc:123-124 says "session: null"; edit_session.py:52-53,238 resolve
  no-session edits to "default". Comprehension M10: the doc never says where
  the session/agent id comes from (header? body?). One sentence each.

### N3 [Nit] — "Four disagreeing default constants" not derivable
- doc:101-103. At least five track-width sites exist (structural N2:
  client.ts:54, editor.ts:16,228,485,521, view_commands.py:236) and one real
  disagreement (0.2 vs 0.25). Drop the count or name the sites.

### N4 [Nit] — Undefined vocabulary: D-drag, ledger, postures, parity L-item, review swarm
- style M1-M4, N7. Each term carries a central requirement or rationale;
  define once at first use or a fresh reader cannot evaluate goal 2 or the
  cascade-shove rejection.

### N5 [Nit] — Usage-frequency claim unverified, stated twice
- doc:15-16, 178-179. Cite the parity row or downgrade "used most often" to
  "a core routing interaction" in both places.

### N6 [Nit] — Oracle must reuse kicad_drc.py, not hand-parse tokens
- doc:119-122 asserts `tracks_crossing` "per the CLI's report format".
  kicad_drc.py:33,49 already parse that report; shell out and hand it to
  flatten(). Hand-parsing the token is the drift risk the phase exists to
  eliminate (Stage 5 F6).

### N7 [Nit] — Small gaps, one sentence each
- walk.ts snaps path endpoints to the 0.25 mm grid and the caller bridges the
  gap (walk.ts:45-48) — unstated (critic N2). Unknown nets share netcode -1
  and are treated as the same net, so distinct unknown nets are never
  clearance-checked (view_commands.py:115) — critic N3. summary() payload
  schema is never stated in the doc though both merges' client work depends on
  it (comprehension N15). DEFAULTS tuple "0.2/0.2/0.6/0.3" lacks key order
  (comprehension N12).

### N8 [Nit] — approx consumer: server refusal signal yes, UI banner optional
- With M3, approx becomes the 400-refusal rationale — that is its real
  consumer. The doc's "client can show approximate rules" (doc:110-112) stays
  unspecified; do not wire UI for it this phase.

## Bottom line

0 blockers. Edits, in order: rewrite §5 as a delta list (Stage 5 F1); fix the
payload to a per-(net,layer) table with pair-max in both consumers (M1/M2);
conservative refusal on dropped rules (M3); via multi-layer + drill with
oracles (M4); pin D-drag geometry, defer split-at-grab (M9); then the wording
set (M7, M10, N1-N8). Merge 2 starts only after the M8 contract exists, and
carries M5/M6 with it. Nothing here justifies re-architecting the resolver,
the ledger, or the merge split.

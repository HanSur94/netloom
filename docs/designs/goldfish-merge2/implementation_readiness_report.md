# Merge 2 — Stage 9 Implementation Readiness Test, consolidated

Reviewers: egm-implementation-readiness, egm-codebase-details, egm-style.
Range: design doc lines ~259-330. 2026-10-26.

## 🔴 Blockers (decisions needed before implementation)

1. **Re-anchor failure behavior undecided.** Replacing lattice endpoints
   with pad/via points creates arbitrary-angle end chords nothing
   validates. DECISION: after re-anchoring, re-validate the end chord
   against the `blocked` closure; on failure keep the lattice endpoint
   (anchor refused). Blocks items 1-2.
2. **Moved-vs-new-route cross-check force classification.** `force:true`
   bypasses `_route_check` while the moved track rides targets — forced
   commits could shove copper into the new route. DECISION: the
   cross-check refuses regardless of force (one clause). Blocks item 3.
3. **Client shove offer doesn't mirror server guards** and lock state is
   absent from the client payload (Track.locked). Preview would promise
   shoves the server 400s — breaks preview==enforcement on the headline
   path. DECISION: mirror the guards client-side; add `Track.locked` to
   the payload (one field); endpoint attachment computable from the doc's
   pads list. Blocks item 4.

## 🟡 Major

- Finish-path enumeration factually wrong: only Enter commits
  `this.live` (editor.ts:631-633); dblclick (618-620) and anchor-finish
  (533-539) commit raw posture legs. The doc's fix list must name all
  three paths.
- A* closed set omitted (walk.ts:62-91): stale-node re-expansion burns
  the 40k maxExpand budget → spurious walkaround failures on dense
  boards. Blocks item 6.
- 16 ms perf gate: measurement mechanism still unspecified
  (performance.now wrapper, where recorded).
- 'shove preview/status UI' has no owning work item — only the e2e test
  list mentions it.
- Style residuals: 'neighbour-following move' jargon, redundant 'No new
  validation machinery.', passive constructions, nested-quoted consent
  string hides the required user action.

## ✅ Verified

- Baselines: pytest 220 passed (kicad-cli 10.0.7), vitest 33 passed,
  tsc clean at f5e6f7e + doc-only dirt. Stage-8 verdict holds:
  architecture survives; these are decision-level doc fixes, none
  architectural.

## Verdict

Not ready as written. Three one-paragraph decisions + five wording
fixes, then items 1-8 all executable.

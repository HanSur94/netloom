# Merge 2 — Stage 7 re-audit, consolidated (cap reached)

Reviewers: egm-design, egm-structural, egm-style. 2026-10-26. The one
allowed re-audit after resolution; all 12 fixes verified landed.

## 🔴 Blocker

1. **Re-anchor ships off-lattice end chords.** Replacing validated lattice
   endpoints with pad/via points creates arbitrary-angle end chords never
   posture- or closure-validated (contradicts the acceptance checklist,
   walk.ts:45-50). Fix for the draft: after re-anchoring, re-validate the
   end chord against the `blocked` closure; if it fails, keep the lattice
   endpoint (detour anchor refused).

## 🟡 Major (fixes-introduced or fix-incomplete)

- Finish-path enumeration still wrong: only Enter commits `this.live`
  today; dblclick (editor.ts:618-620) and anchor-finish (536-539) commit
  raw `posture()` legs — the doc's corrected list (from the resolve
  report) was itself wrong.
- Verification assigns heap + corner-smoothing tests to
  tests/test_routing_commands.py (Python); both are walk.ts (TypeScript)
  — they belong in web/src/pcb/walk.test.ts / web/test/routing.test.ts.
- Shove clamp says "±25 mm at the existing `_num` bound" — no such bound
  exists; `_num` defaults to ±COORD_LIMIT = ±10000 mm
  (view_commands.py:36,48). Correct: tighten the shove dx/dy range to
  ±25 mm as a new bound in the shove command.
- Moved-vs-new-route cross-check vs force interplay: force:true bypasses
  `_route_check` (view_commands.py:110-111), reopening the hole — the
  cross-check must run regardless of force.
- Client shove offer checks only clearance geometry (editor.ts:599-601),
  no lock/endpoint guards — preview would promise shoves the server
  refuses (violates preview==enforcement). Client mirrors the guards or
  marks the offer unverifiable.
- Shove schema stated as current state ("exactly one track") but live
  code accepts ≤16 entries incl. vias (view_commands.py:280,303-309) —
  needs a delta marker.
- 'shove preview/status UI' still has no owning work item.
- Terminology 'see section 5.3' is a dangling reference (no 5.3 exists).
- Merge-2 brief still asserts the rejected 2x cap / outline clamp /
  V-as-finish-path — needs a superseded marker.

## Convergence cap

The 1-re-audit cap is reached: Stage 7 will not be re-run again. The
residuals above are carried into the Stage-8 checkpoint as documented
open items (each is a one-line doc edit; none changes the architecture).

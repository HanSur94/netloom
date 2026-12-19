Status: resolved

# Goldfish Annotated Review Report (merge 2, round 2 — Stage 8+9)

**Target:** `docs/designs/phase4-board-rules-routing.md` lines ~259-330
**Sources:** review_intermediate_zoom_out_report (S8), implementation_readiness_report (S9), reaudit_consolidated (residuals)

## Prioritized Findings & AI Suggestions

### 1. Re-anchor failure behavior [S8 blocker, S9 B1] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 1: after re-anchoring, re-validate the end
  chord against the `blocked` closure; on failure keep the lattice
  endpoint and the detour anchor is refused (route stays clear or the
  commit falls back to refusal, never arbitrary-angle copper).

### 2. Cross-check force classification [S9 B2] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 3 gains the clause: the moved-vs-new-route
  cross-check refuses regardless of the caller's force flag (force
  governs route clearance only — consistent with the shove guards).

### 3. Client shove offer mirrors guards; Track.locked in payload [S9 B3] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 4: the client mirrors the lock/endpoint guards
  before offering a shove (endpoint attachment from the doc's pads
  list); `Track.locked` joins the board document payload (one field,
  owned by the board document builder) so the lock guard is computable
  client-side; unverifiable offers are never shown.

### 4. Finish-path enumeration wrong [S9 M1, re-audit] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 1: the paths needing the fix are click,
  dblclick, and anchor-finish (all commit raw posture legs today);
  Enter already commits `this.live`; V inserts a via (not a finish
  path).

### 5. A* closed set omitted [S8, S9 M2] — High
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 6: add a closed set (visited nodes never
  re-expand) alongside the heap; the 40k bound measures expansions of
  open nodes only.

### 6. 16 ms perf gate mechanism [S9 style MAJ-1] — Low
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 6: measure via a `performance.now()` wrapper
  around the pointer-move handler, max value per gesture printed to the
  console in the e2e perf check; threshold recorded in the walk.ts
  ponytail header.

### 7. Shove preview/status UI ownership [S9 style MAJ-2] — Low
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** item 4 owns it: render the shoved track's displaced
  position pre-commit (render.ts), plus the existing consent status
  line.

### 8. Style residuals [S9 style] — Low
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** spell out 'drags the shared endpoints of touching
  segments' instead of 'neighbour-following move'; delete the redundant
  'No new validation machinery.'; make consent sentence name the click
  explicitly; fix passives.

### 9. Doc-hygiene residuals [re-audit] — Low
* **AI Suggestion:** PROPOSE FIX
* **Proposed Edit:** merge2-walkaround-shove-brief.md gets a superseded
  header; Terminology 'see section 5.3' dangling reference corrected to
  the refusal rule's real home; item 3 schema stated as a delta
  ('narrows from <=16 entries incl. vias to exactly one track').

## Summary
- PROPOSE FIX: 9
- CONTEST: 0

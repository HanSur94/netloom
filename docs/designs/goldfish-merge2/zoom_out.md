# Goldfish Zoom-Out — merge 2 (walkaround + single-level shove)

Persona: egm-zoom-out (Skeptical Architect), Mode: BRAINSTORM.
Scope audited: docs/designs/merge2-walkaround-shove-brief.md against the tree
at web/src/pcb/{walk,editor,scene}.ts, scripts/netloom/{view_commands,pcb_model,pcb_edit}.py,
netloomcore/board/connectivity.py, tests/.

## Findings

### 1. [Major] Per-diagonal server re-validation is reinvented, and at the wrong altitude
- **Dimension:** YAGNI & code minimization / reinventing the wheel.
- **Evidence:** Brief goal 1: "output post-processed to 45-degree postures with
  per-diagonal re-validation against the server's `_route_check`". But:
  (a) the client already has a pair-aware clearance predicate fed by the
  merge-1 `by_net_layer` table — `RouteTool.move` builds the walkaround
  `blocked` closure as `scene.clearance(p, q, w, layer, net) < req`
  (editor.ts:577), with `req` already the KiCad pair max (editor.ts:565-572);
  (b) the server already re-validates every committed segment in
  `_add_track` via `_route_check` (view_commands.py:311-314) and 400-refuses —
  which is already the terminal state of the brief's own fallback chain.
- **Rationale:** A per-diagonal server call during preview is N HTTP round
  trips per pointer-move — a latency dead-end. A per-diagonal server call at
  commit is what commit already does, batched, once. Either reading adds
  nothing.
- **Alternative / reuse:** Re-validate each post-processed diagonal with the
  same client-side `blocked` closure used for the grid steps (zero new code
  paths). Keep the existing commit-time `_route_check` 400 as the server
  backstop. Delete the line item.

### 2. [Major] The shoved-track cross-check is self-inflicted scope — cap shove at one entry instead
- **Dimension:** YAGNI / simplest fix at the trust boundary.
- **Evidence:** The server accepts up to 16 shove entries
  (view_commands.py:280-281), while the scope decision is "push exactly one
  blocking track aside" and the client produces exactly one
  (`this.shove` singular, editor.ts:489, 602). `_route_check` excludes all
  target uuids from the obstacle set (view_commands.py:121-122), so two
  shoved tracks are never checked against each other — the "cross-check"
  work item exists only to patch that self-created hole.
- **Rationale:** Single-level scope + a multi-entry schema = code written to
  defend a case the product never generates. The cross-check is avoidable
  work, not necessary work.
- **Alternative / reuse:** Change the existing "shove must be a short list"
  guard to `len(shove) <= 1`. One line, and shoved-vs-shoved collision is
  unreachable; delete the cross-check task. If multi-shove ever arrives with
  cascade (phase 4.x), that phase can build its own validation.

### 3. [Major] Endpoint guard: pin it server-side, and it must cover via shove targets too
- **Dimension:** Root-problem focus / architectural placement.
- **Evidence:** The shove handler translates vias as well as tracks
  (`by_via` branch, view_commands.py:303-309). Translating a via detaches
  every track ending at its center — the same silent open circuit the guard
  exists to prevent — yet the brief only mentions "track whose endpoints are
  pad/via-attached". The brief also never says which layer the guard lives
  in; view_commands.py's own docstring defines it as the trust boundary
  ("commands arrive as JSON from the browser (or an agent)"), so a
  client-only guard is bypassable by any API caller.
- **Rationale:** Refuse-instead-of-reroute is the minimal correct behavior
  (rerouting pads = cascade by another name). But half a guard — tracks
  only, client only — leaves the bypass and the via case open, and
  kicad-cli's unconnected-items check only catches it after the write.
- **Alternative / reuse:** One attachment check inside `_add_track`'s shove
  loop, applied to both seg and via entries, reusing the `m.items()` /
  `obstacles_from` data already loaded two lines above. Refuse with
  CommandError like every other guard there. No new module.

### 4. [Nit] Bbox prefilter over spatial index: correct call — and the index pattern already exists if ever needed
- **Dimension:** Premature optimization avoided.
- **Evidence:** `_clearanceScan` (scene.ts:224-258) brute-scans all pads,
  tracks, vias per query; walkaround fires it per neighbour per expansion
  (40k-node ceiling, 0.25 mm grid), only when the direct posture is blocked.
- **Rationale:** A bbox reject inside the existing scan is a few lines and
  kills the common case; a full spatial index built per doc change is
  speculative without measured jank. The brief's "spatial index only if
  measured jank" deferral is right — keep it.
- **Reuse:** If jank is ever measured, copy the grid-bucket pattern already
  in-tree (`_EdgeGrid`, netloomcore/board/connectivity.py:119-140) instead of
  designing a new index.

### 5. [Nit] 45-degree post-processing is not DRC duplication — keep it, but build it from existing pieces
- **Dimension:** Contrarian challenge answered; reuse.
- **Evidence:** `_route_check`/kicad-cli check clearance; post-processing is
  a geometry transform — different jobs. Deleting it would commit raw
  8-direction staircases that no other tool here produces: the CLI actively
  refuses non-45° segments (`is_45_90`, pcb_edit.py:116), and pcbnew users
  never draw staircases. Note the inconsistency it exposes: the API path
  (`view_commands._add_track`) accepts arbitrary angles while the CLI
  refuses them — worth a one-line decision in the contract, not new code.
- **Alternative / reuse:** Greedy string-pulling over the walkaround path
  using the existing `blocked` closure and the `posture()`/45-constraint
  semantics (editor.ts:467, pcb_model.constrain_to_45). One function, no
  validation machinery.

### 6. [Nit] The binary heap is the one perf fix worth its lines — no existing util to reuse
- **Dimension:** Premature-optimization check, passed.
- **Evidence:** `open.sort()` per expansion (walk.ts:63) at the 40k ceiling
  is the freeze the brief cites. Searched web/src for an existing priority
  queue — none.
- **Rationale:** ~25 boring lines in walk.ts. Justified by a named,
  reachable worst case, not speculation.

### 7. [Nit] The DRC-oracle and e2e "goals" are mostly already built
- **Dimension:** Reinventing the wheel (in the plan, not the code).
- **Evidence:** `tests/test_drc_oracle.py` already wires
  `view_api_v1.run_check` as the kicad-cli oracle with the MINI_BOARD
  fixture pattern (merge 1); `web/e2e/routing.e2e.ts` and
  `web/test/routing.test.ts` exist with shove/walkaround coverage;
  `tests/test_routing_commands.py` already tests one-step shove + ledger.
- **Rationale:** Goal 4 should read "add detour/shove-refusal cases to the
  existing oracle and e2e files", not imply a new verification workstream.

## Verdict
Cut items 1 and 2 (a deletion and a one-line cap replace both), pin the
guard server-side including vias, and the merge shrinks to: heap, bbox
prefilter, staircase→45 string-pulling on the existing predicate, one
server guard, contract doc, test cases in existing files. Nothing else in
the brief is YAGNI — single-level shove and the endpoint refusal are the
right size for the stated parity goal.

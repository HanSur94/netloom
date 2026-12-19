# Merge 2 — Stage 7 Critic Review, consolidated

Reviewers: egm-design, egm-structural, egm-style (feature-spec-standard).
Range: docs/designs/phase4-board-rules-routing.md lines 259-293. 2026-10-26.

## 🔴 Blockers

1. **Committing this.live drops the anchor.** walkaround returns
   grid-snapped endpoints (walk.ts:45-50,69-77); no connectivity module
   exists server-side and `_route_check` is clearance-only — copper would
   miss its pad/via with nothing to catch it. The commit path must
   re-anchor detour ends to the target pad/via before commit.
2. **String-pulling as named cannot deliver item 1.** Greedy
   string-pulling over the clearance-only `blocked` closure cannot
   enforce 45-degree postures; the algorithm is unspecified in both
   mechanisms and its failure mode (no pull possible). Both terms
   undefined (style B1). Replace with a concrete procedure: pull chords
   only when the chord is axis/45-aligned AND `blocked` passes; else
   keep the previous waypoint; name the owning file (walk.ts).
3. **All-or-nothing assigned to the wrong layer.** finish() already
   sends one batch; server `apply()` persists per-command
   (view_commands.py:194-205). Fix: pre-validate the whole batch in a
   throwaway dry model (EditModel.dry — `preview_move` precedent) before
   the real apply; reject rollback-via-undo and same-model two-pass.
4. **Moved-vs-new-route cross-check silently dropped.** `_route_check`
   tests targets vs obstacles only (view_commands.py:119-163,311-317):
   an agent can shove copper INTO the new route and the server accepts
   it. With `len(shove) <= 1` the cross-check is one comparison:
   the shoved track's final position vs the new route's segments.
5. **`_drag_track` primitive extraction + force policy unpinned.** The
   neighbour-following closure is inline, entangled with force:true
   D-drag semantics and its own ledger step. Extracting it without a
   force policy lets force:true shove a locked/attached track through
   every guard.

## 🟡 Major

- 2x detour cost cap should not exist: no cap in code today, pcbnew has
  none, the consent click already gates absurdity, and only the raw path
  exists at trigger time. Keep the 40k bound as the only ceiling
  (design M5; Stage-5 advisory).
- Edge.Cuts clamp kept against Stage-5's one-line magnitude clamp
  (outline machinery doesn't exist in the command path).
- Shove-consent clause still absent from item 3 (lives only in the
  editor.ts:604 status line).
- Supersession pointer covers only section 8 — section 6 items 10-13
  keep the old plan (cross-check, per-diagonal re-validation,
  track_uuid field) and contradict the new one.
- Finish-path list wrong: dblclick (editor.ts:618-619) drops live legs
  and is omitted; Enter/V already commit this.live (632,639); V is not a
  finish path.
- Routing grid two owners (walk.ts:41, editor.ts:15) while item 4
  rewrites walk.ts.
- Style: 'posture', 'neighbour-following guarded move', 'stale-shove
  latch', 'clean' undefined; perf gate has no named fixture/ms budget;
  'shove preview/status UI' exists only inside a test list; verification
  names no test files (merge-1 pattern broken).

## 🟢 Nits (17) — per-lens reports

# Goldfish Design Critic — merge 2 (walkaround + single-level shove)

Persona: egm-design, Mode BRAINSTORM. Read-only audit of
`docs/designs/merge2-walkaround-shove-brief.md` against the live tree
(`web/src/pcb/walk.ts`, `web/src/pcb/editor.ts` RouteTool,
`scripts/netloom/view_commands.py`, `scripts/netloom/pcb_model.py`,
`tests/test_routing_commands.py`, `docs/designs/phase4-board-rules-routing.md` §8).

Verdict up front: the scope lever (single-level, no cascade) is right, and the
hardening list (heap, bbox prefilter, endpoint guard, cross-check, byte-exact
undo) is the correct checklist — but the brief as written contains one
concept-level viability hole (whole-track translation) and one prescription
that is unbuildable as stated (per-diagonal server re-validation). Fix both in
the brief before Playwright tests encode them.

---

## B1 — [Blocker] Whole-track translation is a silent open-circuit machine; the endpoint guard makes the feature ~empty

**Evidence:** view_commands.py:296-301 (shove = two `set-track-end` ops, pure
translation); brief:40-41 (guard refuses only pad/via-attached tracks);
editor.ts:596-602 (same translation client-side); pcb_model.py:288-289
(`segment_collisions` skips same-net obstacles — the server *cannot* see the
break); tests/test_routing_commands.py:57-76 (the only shove fixture is a
free-floating obstacle — the degenerate case).

**Rationale:** Every track in the middle of a routed run shares both endpoints
with same-net neighbours. Translating it by (dx, dy) opens a gap of exactly
|(dx,dy)| at both ends. KiCad connectivity is geometric — that is an open
circuit. `_route_check` is clearance-only and skips same-net copper by design,
so nothing server-side catches it; the pad/via endpoint guard does not cover
track-to-track joints at all. And once you extend the guard to "any attached
endpoint," essentially no track on a real board is shoveable — the feature
degenerates to floating stubs, which barely exist. The concept fails in both
directions: unguarded it corrupts nets, fully guarded it never fires.

**Mitigation:** make the shove primitive the machinery that already exists two
functions down: `_drag_track`'s neighbour-following (view_commands.py:358-388)
moves coincident same-net ends and coincident vias along, pads stay anchored.
That is still single-level with respect to *other* nets (no cascade), but
connectivity-safe. The endpoint guard then shrinks to what actually moves. The
DRC-oracle fixture must shove a mid-run track and assert kicad-cli reports no
`unconnected_items` — the current fixture (floating obstacle) pins only the
case that can never break.

## B2 — [Blocker] "Per-diagonal re-validation against the server's `_route_check`" is unimplementable as written and contradicts merge 1

**Evidence:** brief:37-39; `_route_check` is a server-side function over the
board model behind a global `_LOCK` (view_commands.py:102-163, apply at
:183-205); no dry-run/validate endpoint exists; merge-1 decision "one server
resolver feeding one payload, the client stops re-deriving rules"
(phase4-board-rules-routing.md:189-193, acceptance item :283-285
"preview == enforcement").

**Rationale:** Taken literally this is an HTTP round trip per diagonal per
pointer-move — tens of serialized board-model loads per second under a global
lock. It also re-splits the single source of truth merge 1 just unified: if the
client can validate diagonals with server semantics, that logic lives client-
side and drifts again. Dimension: Cost & Quota — this is the only point in the
concept with real QPS risk, and it sits on the hottest path (pointermove).

**Mitigation:** pin in the brief: post-processing re-validates each merged
diagonal **client-side** via `scene.clearance` against the merge-1
per-(net,layer) payload (preview==enforcement is already an acceptance
criterion, so this is equivalent and free); the server's `_route_check` remains
the single commit-time authority, which already runs inside `_add_track`
(view_commands.py:314) at no extra cost. Do not add a validate endpoint.

## M3 — [Major] Shove state is set-once-never-reset within a gesture

**Evidence:** editor.ts:489 (field), :589 (`!this.shove` loop guard), :602
(set), :673 (committed whenever set), cleared only in `cancel()` :683.

**Rationale:** (a) Find a shove, then move the pointer so the route becomes
clean — the stale shove still rides the commit and rewrites another net's
copper for no reason. (b) Once set, the shove search never runs again, so later
blocked moves show "walkaround failed" while a stale shove silently waits to be
committed. (c) The stored dx/dy was computed against an older live leg;
`clearOfLeg`/`clearOfRest` are not rechecked against the final geometry
client-side. The server catches the worst cases with a 400, but "preview said
shove OK, commit says 400" is exactly the trust erosion phase 4 exists to kill.
**Mitigation:** `this.shove = null` at the top of `move()`; recompute per move;
commit only a shove validated against the final legs.

## M4 — [Major] Shove bypasses the lock system; the via branch severs whole nets

**Evidence:** the shove path (view_commands.py:283-310) never calls
`view_bulk.check_unlocked` — contrast `_unlocked` (:229-237) and `_footprint`
(:240-246); via branch :303-309.

**Rationale:** A locked track is the board's explicit do-not-touch marker;
today any caller (agent or script) that attaches a `shove` entry moves it
without `force`. And the server accepts via shoves the UI never generates:
translating a via detaches every same-net track landing on it — the same
open-circuit hole as B1 with no guard planned (the guard is about *track*
endpoints). **Mitigation:** `check_unlocked` on every shove target; delete the
via branch (the client cannot produce it) or restrict it to vias with no
coincident track ends.

## M5 — [Major] Shove attaches to `cmds[0]`: wrong-run targeting and silent drop

**Evidence:** editor.ts:673; the add-via branch (view_commands.py:432-442)
never reads `shove`.

**Rationale:** With a via layer-switch the blocked leg is in the *last* run,
but the shove rides the *first* add-track command. Worse: if every run filters
out under 2 points, `cmds[0]` is an add-via and the shove is silently ignored —
the preview promised a shove and the commit delivers a bare crossing route,
followed by a confusing 400 from a later command in the same batch.
**Mitigation:** attach the shove to the add-track command of the run whose live
leg triggered it; server-side, reject `shove` on any op that is not add-track.

## M6 — [Major] The fallback chain auto-escalates into modifying other nets' copper without consent; no detour quality bound

**Evidence:** editor.ts:574-607 (walkaround, then shove, all inside one
pointermove); :604 ("click to commit" — the commit click is the ordinary corner
click); brief:44-46.

**Rationale:** pcbnew keeps walkaround and shove as distinct router modes
precisely because their blast radii differ. Here one ordinary corner click can
rewrite net-1 copper. The chain also has no cost cap: an A* "success" within
40k nodes can be a 100 mm detour around a 1 mm blockage, and since walkaround
wins by existing (not by being reasonable), shove/refusal never gets its turn.
On the question posed — refuse-instead-of-reroute for the endpoint guard is the
correct call for single-level scope; the problem is what surrounds it.
**Mitigation:** arm shove with an explicit gesture (modifier key or mode
toggle); cap detour cost (e.g. path length ≤ 2× direct distance) before
declaring walkaround success; keep the 400 refusal as the honest terminal
state.

## M7 — [Major] Pointer-move cost budget is undefined (Cost & Quota)

**Evidence:** editor.ts:577 runs `walkaround` synchronously per pointermove;
walk.ts:62-91: up to 40k expansions × 8 neighbours, each neighbour a board-wide
`scene.clearance` scan; brief:36-38 defers the spatial index to "measured jank"
with no budget or fixture named.

**Rationale:** ~60 pointer events/sec × worst-case 320k clearance calls on the
main thread freezes the UI exactly on the dense boards where walkaround fires.
"Measure jank first" without a number is how the spatial index never ships.
**Mitigation:** pin a frame budget (≤16 ms per pointermove), rAF-throttle or
debounce the search, and put a named perf fixture (a board of N tracks) in the
acceptance checklist with the measured number recorded — same discipline the
phase already applies to the kicad-cli version.

## M8 — [Major] Shove displacement is unbounded at the trust boundary; no board-edge check exists

**Evidence:** view_commands.py:291 (`_num` defaults to ±COORD_LIMIT = ±10000
mm, :36); obstacles are segments/vias/pads only
(pcb_model.py:1243-1257 `obstacles_from`) — no Edge.Cuts anywhere in
`_route_check`.

**Rationale:** One API call moves another net's track up to ten metres
off-board and `_route_check` passes it (no obstacles out there, no edge
containment). Bounding the input is a trust-boundary basic.
**Mitigation:** clamp |dx|,|dy| to a single-level-sane range (a few mm);
document the missing Edge.Cuts containment check as a known gap (or add it for
moved copper).

## N9 — [Nit] Schema mismatch: contract pins `shove: {track_uuid, dx, dy}` singular; server takes a 16-entry list

**Evidence:** phase4-board-rules-routing.md:152-154; view_commands.py:279-281;
editor.ts:673 sends a one-element list.
**Mitigation:** single-level = single entry — pin `len(shove) == 1` server-side,
or document the list as the intentional multi-shove escape hatch for agents.

## N10 — [Nit] Brief overstates the in-tree state: shove undo test asserts count, not bytes

**Evidence:** brief:16-17 ("undo is tested"); test_routing_commands.py:73-76
(`len(restored["tracks"]) == len(before["tracks"])` only — contrast the drag
test's byte-exact compare at :87 and :107).
**Mitigation:** full-file equality assert for the shove undo, as the drag test
already does; fix the brief's claim.

## N11 — [Nit] A* burns the 40k budget on stale nodes; the endpoint splice commits an unchecked hop

**Evidence:** walk.ts:86-90 (no closed set / no lazy deletion — stale open-set
entries re-expand and count against `maxExpand`); walk.ts:44-51 returns the
*snapped* start/target; editor.ts:610-612 splices `live.slice(1)` assuming
`live[0] === this.last()` — silently dropping the snapped start and committing
a sub-grid, non-45°, never-clearance-checked hop from the last corner to
`live[1]`.
**Mitigation:** add a closed set with the heap; keep the exact `from`/`end` as
path endpoints and validate first/last hops in the 45-degree post-processing.

## N12 — [Nit] Zones are invisible to walkaround and shove; multi-net pair-max under-preview is inherited

**Evidence:** pcb_model.py:1243-1257 (`obstacles_from`: segments/vias/pads, no
zones); editor.ts:562-564 ponytail comment (first blocker only); walkaround's
`blocked()` closes over a `req` computed from the first blocker
(editor.ts:565-577).

**Rationale:** A detour can thread through a filled zone or hug a
higher-clearance third net; preview says ok, server 400s at commit (documented
ceiling) — but zone blindness is *server-side too*, so zone encroachment is
caught by nobody until kicad-cli DRC. **Mitigation:** include a filled-zone
fixture in the DRC oracle; state zone blindness in the parity row note; re-derive
`req` per obstacle inside the walkaround callback (cheap: only on blockers).

## N13 — [Nit] Single-shot shove amount; route gesture spans N ledger entries

**Evidence:** editor.ts:593-601 (one fixed amount, `continue` on failure — a 2×
amount often works when a 45° crossing dilutes the perpendicular gain);
finish() commits N commands = N `m.edit` entries (view_commands.py:194-198), so
one undo does not restore the pre-route board for multi-run routes — and the
shove lives in the *first* entry, so partial undo can leave the moved track
without its route.
**Mitigation:** retry once with 2× amount before declaring shove impossible;
document per-command undo granularity (or group a route gesture into one ledger
entry).

---

### Tally
- Blockers: 2 (B1 shove translation/connectivity, B2 per-diagonal server re-validation)
- Majors: 6 (M3 stale shove state, M4 lock bypass + via branch, M5 cmds[0] targeting, M6 consent + detour bound, M7 perf budget, M8 unbounded displacement)
- Nits: 5 (N9 schema, N10 overstated test, N11 A* stale nodes + splice, N12 zones/multi-net, N13 amount retry + undo granularity)

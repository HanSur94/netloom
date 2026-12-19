# Keep-out awareness in the routing preview (bugfix spec)

Status: review-resolved (see goldfish-keepout-preview/readiness.md). Bug evidence: `web/e2e/hunt.e2e.ts`
(`SERVER REFUSAL: edit failed: refused: keep-out … forbids track`).

## 1. The Problem

The router shows a live clearance verdict while you draw. Keep-outs are not
part of that verdict: `PcbScene.hit()` knows zones, but the clearance scan and
`RouteTool`'s blocked check only walk tracks, vias and pads. So a route drawn
straight through a keep-out looks legal for its whole length, and the refusal
arrives only after Enter — as a 6 s toast, with the drawn path discarded.

The server is correct (phase 5 S3a enforces insertion). The client simply
cannot predict it, so the user pays for a full route to learn a fact the
preview could have stated at the first click.

## 2. Options

- **A. Full keep-out geometry in `_clearanceScan`**: polygon vs segment per
  pointer move for every keep-out. Correct, but the scan runs on every move
  inside a 40k-expansion A* budget; polygon tests are the expensive kind and
  keep-outs multiply the cost.
- **B. Status quo, better message**: keep the refusal, clarify the toast.
  Cheapest, but the drawn route is still thrown away.
- **C. Cheap predicate at the commit boundary + live hint**: one
  segment-vs-polygon test on the *current cursor segment only* (not the whole
  board), plus a "inside keep-out <name>" hint while the cursor is inside.
  Cost is O(keep-outs × points of one segment); no A* involvement.

## 3. Recommendation

**C**, because the failure is a *local* fact about the segment being drawn,
not a global clearance question: the exact test the server runs is a point/
segment-vs-polygon check on the candidate segment. Reusing it client-side for
one segment is cheap and gives the same answer at the same moment.

Reuse: `pointInPoly` and a new `segmentsTouch` (the TS twin of the Python
`segments_intersect`). The keep-out payload is already in `PcbDocument.zones`
with `keepout` + `flags`, so no API change.

## 4. Design

1. `web/src/pcb/scene.ts`: `keepoutAt(p: Pt, layer: string, kind: "track"|"via"): Zone | null`
   and `segKeepout(a: Pt, b: Pt, layer: string): Zone | null` — point-in-poly
   or edge crossing, honouring `z.flags.tracks` / `z.flags.vias` and
   `z.layers`.
2. `web/src/pcb/editor.ts` `RouteTool`: the verdict lives on `state.route.ok`
   (the existing preview flag) — there is no `state.blocked`. Three gates, all
   using the whole candidate polyline (`[last(), ...live]`, because posture
   returns 2 legs and walkaround N):
   - `move()`: keep-out hit forces `ok = false` and wins the status line
     (`refused: keep-out <name> forbids track`); set AFTER the walkaround/shove
     block, or walkaround resets `ok = true`.
   - `down()`: a folded leg that crosses a keep-out is not pushed (the click is
     refused, the route stays where it was).
   - `finish()`: authoritative gate over every run — a hit cancels without
     sending `add-track` (this is what stops multi-click routes).
   - mid-route `V` (via at the live end): refused when either F.Cu or B.Cu is
     blocked for vias (the server checks both layers).
3. `ViaTool.down()`: same two-layer refusal before committing.
4. Message text matches the server exactly: `refused: keep-out <label> forbids
   <track|via>`, label = `z.name` else `uuid.slice(0, 8)` — the server uses
   `name or uuid[:8]` with no `#`.
5. Flags: `z.keepout === true && z.flags?.[key] === true` — a missing flag means
   ALLOWED (server `keepouts_from` default), so an unflagged rule area never
   blocks the preview.

## 4a. Risks

- Drag (`editor.ts` sends `force: true`) bypasses `_route_check` server-side, so
  dragging existing copper through a keep-out is NOT refused by the server and
  the client gate does not cover it either — DRC (`items_not_allowed`) is the
  only net there. Out of scope; documented.
- Re-anchoring in `finish()` can move the endpoint; the finish gate runs after
  the routes are final, so a re-anchored point inside a keep-out is caught.
- Many keep-outs make the per-move predicate O(keep-outs × points of the live
  path); hand-drawn counts are small, and the test is one segment at a time.

## 5. Non-goals

- Keep-outs in `_clearanceScan` (option A) — revisit only if a board shows
  preview/permit disagreements elsewhere.
- Enforcing pads/copperpour/footprints flags client-side (DRC owns them).
- Rerouting the user's path automatically.

## 6. Acceptance

- A route whose segment crosses a keep-out never sends `add-track`: the
  attempt stays in the tool with the hint `keep-out <name> forbids track`.
- A via placed inside a keep-out with `vias: true` is refused the same way.
- A route through a keep-out-free area is unaffected (existing e2e green).
- `web/e2e/hunt.e2e.ts` asserts the hint appears **before** Enter, and that
  no track lands.

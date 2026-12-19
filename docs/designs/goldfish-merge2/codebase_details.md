# Goldfish — codebase-details audit of merge2-walkaround-shove-brief.md

Mode: BRAINSTORM (claim verification against live tree @ f5e6f7e, merge 1 HEAD).
Tree state: `git status` clean except the brief itself; no merge-2 code exists yet.
Server tests: `pytest tests/test_routing_commands.py` — 8/8 pass. Web vitest not run (content reviewed only).

## Verdict

The brief's *Analysis* section is almost entirely accurate — every code claim in it verified true. The problem is the *Overview*: "walkaround + shove are wired in editor.ts ... This merge is the correctness and hardening pass, not a greenfield build" undersells the delta. The walkaround detour never reaches the committed route on the mouse path, the shove it commits can be stale and attached to the wrong run, and three real gaps (zones, batch atomicity, guard placement) are not mentioned anywhere in the brief.

## Findings

### [Blocker] 1. Walkaround preview is discarded on the mouse commit path
- **Evidence:** `web/src/pcb/editor.ts:533-535` — `down()` commits `posture(this.last(), end)` legs; the comment at `:531` ("commit the live legs") contradicts the code. Only Enter (`:632`) and V (`:639`) push `this.live` (which `move()` may have replaced with the detour at `:580`). Anchor-finish (`:537-538`) and dblclick (`:618-619`) call `finish()`, which uses `run.points` only (`:668-670`).
- **Rationale:** User sees a valid detour preview, clicks a corner or an anchor to finish, and the straight clearance-violating legs are committed instead — the server then 400s a route the preview said was OK. Goal 4's Playwright tests for walkaround will fail unless they drive Enter exclusively. "Wired in editor.ts" is true for the preview only; the commit-path rework belongs in the brief's scope, and the interaction contract (goal 3) cannot be pinned until one canonical commit behavior is chosen.

### [Major] 2. Shove is computed once, never re-evaluated, and attached to the wrong run's command
- **Evidence:** `web/src/pcb/editor.ts:589` loop guard `!this.shove` — once set at `:602`, `this.shove` is never cleared or recomputed in `move()`; only `cancel()` (`:683`) resets it. `finish()` attaches it to `cmds[0]` (`:673`), the *first* run, though it was computed against the *last* run's live legs.
- **Rationale:** Cursor moves back to a clear position → stale shove still displaces another net's track at commit (server re-validates clearance, so no DRC hit — just silent, unrequested copper movement). After a via (second run), the shove rides on a command whose legs it was never computed against. The brief's "single-level shove" goal says nothing about the shove lifecycle; this is a correctness bug in existing wiring, not hardening.

### [Major] 3. Shove undo test asserts track count, not bytes
- **Evidence:** `tests/test_routing_commands.py:74-76` — after undo only `len(restored["tracks"]) == len(before["tracks"])`. The byte-exact oracle (`open(pcb).read() == original`) exists only in the drag test (`:87`, `:107`).
- **Rationale:** Brief line 16-17 ("undo is tested") is technically true but materially weaker than goal 2's "byte-exact undo oracle ... for shove too" (line 61-62). The current assertion passes even if undo restores the shoved track at the wrong position. Upgrading it is a two-line change using the existing pattern — but the brief should not imply the oracle already exists.

### [Major] 4. Zones are invisible to both clearance stacks; the kicad-cli oracle will disagree
- **Evidence:** client `_clearanceScan` (`web/src/pcb/scene.ts:224-258`) loops footprints/pads, tracks, vias — no zones. Server `obstacles_from` (`scripts/netloom/pcb_model.py:1243-1257`) builds segment/via/pad obstacles — no zones.
- **Rationale:** Consistent on both sides, but undocumented: walkaround will detour across a filled copper zone, the server will accept it, and goal 4's kicad-cli DRC oracle ("detour DRC-clean") will flag it. The non-goal "zone editing (phase 5)" covers editing, not clearance. Brief must either state the ceiling or add zones to `obstacles_from`.

### [Major] 5. "400 refusal, file untouched" holds per command, not per batch
- **Evidence:** `view_commands.apply` (`scripts/netloom/view_commands.py:194-198`) applies commands sequentially; each `m.edit` writes. `RouteTool.finish()` sends one batch of add-track(s) + add-via(s) (`editor.ts:666-676`). CommandError → 400 mapping confirmed at `scripts/netloom/view_api_v1.py:719-720`.
- **Rationale:** If command N of a route batch refuses, commands 1..N-1 are already persisted — partial route on disk, and the client gets a failure for a commit that half-landed. The single-command shove refusal is atomic, but the contract claim as written ("400 refusal, file untouched") is false for multi-leg routes with vias. Pin per-command atomicity in the contract or make `apply` all-or-nothing.

### [Major] 6. Endpoint guard has no specified home; the server trust boundary is unguarded today
- **Evidence:** no pad/via-attachment check client-side (`editor.ts:589-606`) or server-side (`view_commands.py:287-310` — any segment/via uuid is translated on request).
- **Rationale:** Brief goal 2 ("refuse to shove a track whose endpoints are pad/via-attached") doesn't say where the guard lives. The preview guard alone leaves the API open: any agent can POST a raw `shove:` today and silently detach a pad-connected endpoint — the exact "silent open circuit" the brief names. The guard belongs in `_add_track` (server), mirrored in the preview. Say so.

### [Nit] 7. "shove: schema undefined" is half-stale
- **Evidence:** a de-facto schema exists in validation code: `view_commands.py:279-310` (list ≤ 16 of `{uuid, dx, dy}`; segment and via targets). What is missing is documentation and typing: client `Command` is `{ op: string } & Record<string, unknown>` (`web/src/api/client.ts:75`); `types.ts` has no shove field.
- **Rationale:** Pinning the contract means documenting existing behavior, not designing it. The brief should say the schema already exists in code and is untyped/undocumented.

### [Nit] 8. Shove `clearOfRest` uses the shoved net's self-clearance only
- **Evidence:** `editor.ts:598-600` — `tReq = ed.clearanceFor(t.net, t.layer)` checked with a single `req` against all obstacles; pair semantics would need max per obstacle net.
- **Rationale:** Same under-preview ceiling the code already admits for the main path (`:562-564`, "the server decides"). Acceptable inside the ceiling; the contract should state it once, for both paths.

### [Nit] 9. "Quadratic-ish" understates the walkaround cost model
- **Evidence:** open-set re-sorted every expansion (`walk.ts:63`); no decrease-key — every relaxation pushes a duplicate (`:89`), so stale entries accumulate and are sorted too. `blocked` callback (`:84`) is a full O(pads+tracks+vias) scan with no early break (`scene.ts:238-256`; `note` filters but the loops complete). Triggered per `pointermove` (`web/src/editor/canvasView.ts:136-145`), no throttle, up to `maxExpand = 40000` (`walk.ts:42`) expansions × 8 neighbours.
- **Rationale:** Realistic worst case per mouse event is 40k × 8 × full-board scan. The binary heap (goal 1) fixes the sort but not the duplicate-push blowup or the scan; the bbox prefilter is the load-bearing half of goal 1 and should not be the optional part.

### [Nit] 10. "40k-node ceiling stays documented" is already satisfied
- **Evidence:** `walk.ts:4-6` ponytail comment names `maxExpand`; default 40000 at `:42`.
- **Rationale:** No work needed; drop from goal 1 or mark done.

## Claim-by-claim verification (brief Analysis section)

| Brief claim | Verdict | Evidence |
|---|---|---|
| walk.ts re-sorts open set per expansion | TRUE | `walk.ts:63` (`open.sort` inside the while loop) |
| full-board clearance scan per neighbour per pointer-move | TRUE | `walk.ts:84` → `scene.clearance` → `_clearanceScan` full scan (`scene.ts:224-258`); called from `move()` (`editor.ts:577`) on every `pointermove` (`canvasView.ts:136`) |
| output is raw 8-direction staircases, not 45° postures | TRUE | `walk.ts:31-34` (8 DIRS), no post-processing; committed raw via Enter (`editor.ts:632`) |
| shove translates whole tracks, can detach pad/via endpoints | TRUE | `editor.ts:594-602`, `view_commands.py:287-310`; no attachment check anywhere |
| shoved tracks uuid-exempted, not cross-checked against each other | TRUE | client: `editor.ts:600` (exempts `t.uuid` only); server: `view_commands.py:121-122` excludes *all* target uuids from obstacles, so moved-vs-moved pairs are never checked (latent: client sends 1, server accepts 16) |
| interaction contract undefined | TRUE (with nit 7) | triggers exist only as code in `move()` (`editor.ts:574-608`); no doc; Command untyped |
| server records shoved tracks in the same ledger step | TRUE | `view_commands.py:311-317` — one `m.edit("route-track", ops)` covering set-track-end ops + add-segments; test `:57-76` confirms one undo step |
| walkaround + shove "wired" in editor.ts | MISLEADING | preview yes (`:577`, `:588-607`); mouse commit path discards the detour (finding 1) |
| undo is tested | TRUE but weak | count-only assertion (finding 3) |
| fallback: 400 refusal, file untouched | PER-COMMAND ONLY | `view_api_v1.py:719-720`; partial batch possible (finding 5) |

## Actual remaining delta (vs the brief's "hardening pass" framing)

In the brief, accurately scoped: binary heap + bbox prefilter (goal 1), 45° post-process with per-diagonal `_route_check` re-validation (goal 1 — currently zero server re-validation of detours; client checks `legGaps` against the scene only, `editor.ts:581`), moved-vs-moved cross-check or server-side cap of shove list to 1 (goal 2), byte-exact shove undo oracle (goal 2), contract doc + typed schema (goal 3), parity row 61 tick (`docs/design/netloom-v6-parity.md:61`, currently ✗) + phase-4-done + skill resync (goal 5).

Missing from the brief: (1) commit-path rework so clicks/anchor/dblclick commit `this.live` [Blocker 1]; (2) shove lifecycle — recompute/clear per move, attach to the triggering run's command [Major 2]; (3) endpoint guard placement server-side [Major 6]; (4) zone clearance decision [Major 4]; (5) batch atomicity statement or all-or-nothing apply [Major 5].

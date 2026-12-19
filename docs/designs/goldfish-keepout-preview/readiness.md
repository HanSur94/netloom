Status: resolved 2026-10-28 — blockers (state.blocked, finish-gate/multi-click) and the flag-default, live-path, ordering, via-layer and message-text majors are all addressed in the spec §4 and the code.

# Implementation readiness — keep-out awareness in the routing preview

Mode: REVIEW. Target: `docs/designs/keepout-preview.md` (all 71 lines), against
`netloom` @ 178c10a. Persona: egm-implementation-readiness.

Verdict: **not implementable as written.** Two blockers: the spec's central
state field does not exist, and the place it wants the check (`move()`) is not
the place the command is sent. Four of the named code seams are real; the rest
of the design leaves predicate scope, layer rules, defaults and message text to
the implementer.

---

## Blocker 1 — `state.blocked` is invented, and `move()` cannot refuse anything

**Severity:** Blocker
**Evidence:** `web/src/pcb/render.ts:23-36` (`PcbViewState` has hover, selected,
net, layer, hidden, ratsnest, drag, sel, box, route, markers, flash — no
`blocked`); `web/src/pcb/render.ts:13-21` (`RoutePreview.ok: boolean`);
`web/src/pcb/render.ts:336` (`r.ok ? layer : this.t.bad`); `web/tsconfig.json`
(`strict: true`). `web/src/pcb/editor.ts:574-660` (`move()` never touches
`runs`; it only writes `this.live` and `ed.state.route` at :656-659);
`editor.ts:715-740` (`finish()` is the only place `add-track` is produced).

**Why it blocks:** §4.2 says "set `state.blocked`" — that field does not exist
and adding it means a new render path, while the existing signal `route.ok`
already paints the preview red. Under `strict` the implementer hits a type
error and has to choose between two designs the spec does not arbitrate. Worse:
"refuse to extend the run there" has no hook in `move()`, because `move()` does
not extend the run at all. Acceptance §6 ("never sends `add-track`") cannot be
met by any `move()` change: Enter (`editor.ts:679-684`), double-click
(`:664-669`), the anchor-finish in `down()` (`:562-570`) and `v` (`:685-695`)
all reach `finish()` regardless of what `move()` set.

**What must be pinned:** the single signal (recommended: force `ok = false` in
`state.route`, reuse `t.bad`, plus `host.status`; do not add a field), *and* an
explicit gate in `finish()` (refuse to send when the keep-out flag is set, keep
the tool alive, keep the preview) — or the equivalent gate on Enter/dblclick.
State which of the two: field+render change, or `ok`.

## Blocker 2 — Multi-click runs commit forbidden legs before anyone tests them

**Severity:** Blocker
**Evidence:** `web/src/pcb/editor.ts:560-571` — `down()` pushes
`legs.slice(1)` into `run.points` and only then calls `this.move(e)`.
`editor.ts:586-593` — `move()` recomputes `this.live` from `last()` only; it
never looks at `run.points`. `editor.ts:656-658` — only `this.live` is
exported to the preview.

**Why it blocks:** §4.2/§2-C test "the current cursor segment only" and the
start point. A user clicking corner by corner through a keep-out is never
tested on the legs already folded into `run.points`; the preview looks legal
for every leg except the newest, and Enter sends them all. This is the exact
class of defect the bug report describes, one click later. The spec's own
acceptance dooms it: "a route whose segment crosses a keep-out never sends
`add-track`".

**What must be pinned:** test the whole candidate run at commit time, not just
the newest leg — i.e. in `down()`/`finish()` walk every consecutive pair in
`[...run.points, ...this.live]` for each run and each via, and refuse the
commit as a whole. Say whether a blocked click is dropped (run keeps its
previous shape) or the tool cancels; the current `down()` semantics (push then
move) leave both behaviours plausible.

## Major — `z.flags.tracks` will not compile, and the default is the wrong way round

**Severity:** Major
**Evidence:** `web/src/api/types.ts:279-290`, `flags?: Record<string, boolean>`
(optional, :286); `web/tsconfig.json` `strict: true`;
`scripts/netloom/pcb_model.py:1498` — `if not ko["flags"].get(key, False)`;
`pcb_model.py:1475` — keep-outs with `outline` shorter than 3 points are
dropped; `pcb_model.py:1471-1480` — `keepouts_from` coerces a missing map to
`{}`.

**Why it blocks:** `z.flags.tracks` is a strict-mode error ("possibly
undefined"), and if forced with `!` it diverges from the server: a keep-out
with no flags entry is **allowed** server-side, so the client would refuse
routes the server accepts. The implementer also has to know to skip zones with
`keepout === false` and outlines under 3 points, or a plain copper pour starts
blocking routes.

**What must be pinned:** exact predicate — `z.keepout && z.flags?.[key] === true
&& z.outline.length >= 3`, plus a sentence that absent flags mean "allowed",
because that is the server's default.

## Major — the "live segment" is not `last()` → cursor

**Severity:** Major
**Evidence:** `editor.ts:586` — `live = posture(this.last(), end, ...)`
returns two legs for any diagonal; `editor.ts:607-620` — `walkaround` +
`smoothCorners` can return many legs; `editor.ts:589-593` — `legGaps()` already
iterates every leg of `this.live`.

**Why it blocks:** §2-C and §4.2 describe one segment. On an X/Y-diagonal move
the drawn path is two legs; on a detour it is N. Testing only `last()`→cursor
either misses a keep-out that only the intermediate corner enters, or flags a
straight chord the user is not actually drawing. The preview the user sees is
`this.live` (`editor.ts:656-658`), so the verdict must be over `this.live`.

**What must be pinned:** the test loops legs of `this.live` exactly like
`legGaps()`, and the same loop is used at commit time.

## Major — ordering against walkaround and the clearance status

**Severity:** Major
**Evidence:** `editor.ts:606-654` — `if (!ok)` runs walkaround, smoothing and
shove and can set `ok = true` again at `:618`/`:649`;
`editor.ts:655` — the only unconditional status write is the clearance failure
message.

**Why it blocks:** if the keep-out result is ANDed into `ok` before `:606`,
the walkaround branch runs (it is blind to zones, `scene.ts:265-315`), finds a
copper-clear detour, and returns `ok = true` — the keep-out verdict silently
disappears. If the flag is set before `:655`, the clearance message overwrites
the keep-out hint. Either way the implementer must guess where the check goes.

**What must be pinned:** the keep-out test runs after the walkaround/shove block,
ANDs into `ok` (no walkaround for a keep-out hit), and the keep-out status is
written last, with a defined precedence over the clearance message.

## Major — via coverage: wrong layers, and the V-key path is missing

**Severity:** Major
**Evidence:** `scripts/netloom/view_commands.py:131-134` — a via is checked against
`t["layer"] or "F.Cu"` **and** `"B.Cu"`; `pcb_model.py:296-300` — `layer_match`
is exact membership or the literal `"*.Cu"`; `editor.ts:685-695` — `v`
mid-route pushes `this.live`, then queues an `add-via` at `this.last()` with no
check; `editor.ts:537-548` — the starting layer can be reassigned to a pad's
copper or the hit track's layer before the run starts.

**Why it blocks:** `keepoutAt(p, layer, "via")` with one layer cannot answer the
server's question (both copper layers are tested). And §4.3 only covers
`ViaTool.down()`; a middle-of-route via inside a keep-out still goes into the
same batch, so the refusal costs the entire drawn route — the harm the spec set
out to remove. `down()` must test the *resolved* layer, not `ed.state.layer`.

**What must be pinned:** vias test F.Cu and B.Cu; layer matching mirrors
`layer_match` (`layer in z.layers || "*.cu"` handling, not the client's
`visible()`); the V-key path calls the same predicate before pushing the via;
the start-of-run check uses the post-resolution `layer`.

## Major — the client text does not match the server text

**Severity:** Major
**Evidence:** `scripts/netloom/view_commands.py:144-147` —
`"refused: keep-out %s forbids %s" % (label, t["kind"])`, `label = ko["name"] or
ko["uuid"][:8]`; `web/src/app/pcbWorkspace.ts:397` — toast is
`edit failed: <message>`; `docs/designs/keepout-preview.md:52,67` — hint
`keep-out <name> forbids track`, and §4.4 `#<first 8 of uuid>`.

**Why it blocks:** the spec is internally consistent but not server-consistent:
there is no `#` before the uuid prefix, and the server carries a `refused: `
prefix. The e2e assertion in §6 is written against the client string, so two
"authoritative" texts now exist for one fact, and the unnamed-zone case will
show `#a1b2c3d4` in the hint and `a1b2c3d4` in the toast for the same zone.
Kind is only ever `track` or `via` server-side; the spec never says the client
must use the same words.

**What must be pinned:** one literal format string, character for character
(case, hyphen count in "keep-out", `#` or not), used by both the hint and the
e2e assertion — and a note that the toast remains `refused: keep-out …` so the
e2e's `/keep-out/i` match keeps working.

## Major — the premise "the server is correct" is false on the drag path

**Severity:** Major
**Evidence:** `web/src/pcb/editor.ts:379` — connected drag commits
`{ op: "drag-track", …, force: true }`; `scripts/netloom/view_commands.py:111-112`
— `_route_check` returns immediately when `force` is set (`:483` is the drag
call site, so the check is skipped on every drag).

**Why it blocks:** a track can be dragged through a keep-out with no refusal
today. §1's "the server is correct (phase 5 S3a enforces insertion)" and §3's
"gives the same answer at the same moment" hold for insertion only. An
implementer reading the spec literally will build a predicate the server does
not apply on drag, then file the mismatch as a regression in this change.

**What must be pinned:** either declare drag explicitly out of scope (with the
`force: true` reason), or state that drag parity is a separate server change.
Do not leave "the server is correct" unqualified.

## Major — standard gap: no Risks & Mitigations

**Severity:** Major
**Evidence:** `docs/designs/keepout-preview.md:57-62` (Non-goals only); the
feature-spec standard requires failure modes, security/scalability limits and
their mitigations.

**Why it blocks:** three risks are load-bearing and unstated: stale preview
after a zone is moved/rotated in the same session; cost with many keep-outs on
pointer move; and false positives from the flags default (see the flags
finding). The reviewer cannot judge whether the trade-off was considered.

**What must be pinned:** a Risks section naming those three, each with a
mitigation or an accepted-limit sentence.

---

## Nits

- **`segmentsTouch` duplicates `segSeg`.** `web/src/pcb/scene.ts:113` already
  returns 0 on touch or crossing (the distance twin of Python
  `segments_intersect`/`seg_seg_distance`), and `scene.ts:96-111` (`segPadGap`)
  is the exact "point-in-poly or edge crossing" loop to copy. Write the
  predicate in four lines over `segSeg(...) === 0`; `web/src/core/geom.ts` has
  no geometry of this kind and is the wrong home for it — the spec's "new
  `segmentsTouch`" invites a third twin.
- **Hint is never cleared.** `editor.ts:655` writes status only on failure, so
  a keep-out hint survives the cursor leaving the zone until something else
  writes the status bar. Pin the clear (rewrite the routing base line, or
  `status("")` on a clean move) or the e2e will pass while the UI lies.
- **`finish()` re-anchors the endpoint past the predicate.** `editor.ts:722-731`
  moves the last waypoint onto a same-net pad/via within 8 px, validated only
  by `clearanceHit` — an anchor inside a keep-out escapes the new check. Either
  re-test the post-anchor chord or state it as accepted.
- **Predicate placement is unspecified.** §4.1 says `scene.ts` but not whether
  `keepoutAt` is a `PcbScene` method or a free function over `doc.zones`; every
  other helper there is free (`pointInPoly`, `segSeg`). Pick one signature.
- **"existing 53 e2e green" is unverifiable.** `grep -c "test(" web/e2e/*.e2e.ts`
  totals 55 declarations in the tree; pin the actual baseline or drop the
  number.

---

## Verified against the live tree (no change needed from the spec)

- `pointInPoly` is exported: `web/src/pcb/scene.ts:66`. No new point-in-poly.
- `PcbScene.hit()` already returns zone hits (`scene.ts:181-187`) — the spec's
  claim holds.
- `_clearanceScan` walks pads, tracks, vias only (`scene.ts:265-315`) — the bug
  premise holds.
- `Zone` carries `keepout` and optional `flags` in the document payload
  (`types.ts:279-290`; producer `pcb_model.py:801-806`) — no API change needed.
- The hint channel exists: `PcbEditorHost.status` (`editor.ts:26`) renders into
  `#st-hint` (`web/src/app/shell.ts:186`), which is what `web/e2e/hunt.e2e.ts:35`
  reads.
- Server enforcement is real for `add-track` and `add-via`:
  `view_commands.py:347`, `:533`, `:144-147`.
- Client-drawn keep-outs always carry explicit flags
  (`web/src/pcb/shapes.ts:26-29`), so the flags default only bites imported
  zones.

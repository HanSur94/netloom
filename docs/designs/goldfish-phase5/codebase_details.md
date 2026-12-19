# Goldfish BRAINSTORM — egm-codebase-details: phase-5 board-shapes brief

* **Target:** `docs/designs/phase5-board-shapes-brief.md` (untracked in git)
* **Verified against:** the live tree at `8d34aba` (phase 4 merge 2), kicad-cli 10.0.7
* **Lens:** every factual claim in *Analysis* checked against code; real delta size;
  observability of the pieces the brief adds (refill subprocess, second clearance stack)
* **Date:** 2026-10-28

The brief's Analysis is mostly true but points at the wrong files in two places
(`set-zone-net` is library-only dead code; `kicad_fab.py` has no DRC step) and
understates one thing badly: the real delta is 4x what a reader of this brief would
budget, because there are **three** command surfaces, not one, and zone-aware clearance
cannot be done naively at the existing 16 ms pointer budget.

---

## Part 1 — Claim-by-claim verification of the Analysis

| # | Brief claim (line) | Verdict | Evidence |
|---|---|---|---|
| 1 | `pcb_model` already reads zones and can change a zone's net (`set-zone-net`) (28-29) | **True but lite, and unreachable** | `pcb_model.py:1114-1121` `zones()` returns uuid/layer/layers/net/netname only — outline, fills and keepout are *not* read (the zone branch of `_geom` is `pcb_model.py:984-991`, net only). Net change works: `set-zone-net` apply at `pcb_model.py:948-969`, API at `1197-1201`. But no command layer exposes it: absent from `view_commands.py:482-544` (`_apply_pcb`), absent from `PCBEDIT_OPS` (`netloom.py:2145`), no `pcb_edit.py` subparser (`pcb_edit.py:301-370`). Only exercised by `tests/test_pcb_model.py:140-157`. |
| 2 | `ITEM_HEADS` includes `zone`, `gr_line`, `gr_rect` (29) | **True, and wider than stated** | `pcb_model.py:44-45`: 14 heads — segment, via, footprint, zone, arc, gr_line, gr_rect, gr_circle, gr_arc, gr_poly, gr_text, gr_text_box, dimension, group. Membership buys find/delete/add-items/replace; it does **not** buy geometry (`_geom` `973-992` raises for every head but segment/via/footprint/zone) or any command. |
| 3 | Filled zones render (`scene`) (31) | **True, wrong file named** | Renderer is `web/src/pcb/render.ts:92-101` (per-layer loop, `z.fills`, alpha 0.42). `web/src/pcb/scene.ts` is hit-test/clearance, it draws nothing. Payload chain: file node `filled_polygon` → `netloomcore/board/load.py:307-312` → `netloomcore/board/document.py:126` → wire key **`fills`** (`web/src/api/types.ts:279-287`), each `{layer, pts}`; `outline` from `(polygon (pts ...))` at `load.py:305,316`. So: file says `filled_polygon`, payload says `fills`. |
| 4 | Neither clearance stack sees fills (31-33) | **True** | Client `_clearanceScan` `web/src/pcb/scene.ts:224-258` iterates footprints/pads, tracks, vias — no zones. Server `obstacles_from` `pcb_model.py:1244-1258` builds segment/via/pad only, from `items()` `pcb_model.py:665-681` which returns `{nets, segments, vias, pads}`. The cited merge-2 finding exists verbatim: `docs/designs/goldfish-merge2/codebase_details.md:26-27`. |
| 5 | Edge.Cuts and graphics render only; no draw commands (34) | **True** | Three tools only, `web/src/pcb/editor.ts:53` (`select | route | via`; classes at 283/479/728). Graphics rendering `render.ts:102` and `render.ts:218-250`; texts `render.ts:360-395`. No zone/graphic/text op in `_apply_pcb` (`view_commands.py:482-544`) nor in `PCBEDIT_OPS` (`netloom.py:2145`). |
| 6 | `kicad-cli pcb drc --refill-zones --save-board` is the oracle; `kicad_fab.py` (v5) already shells kicad-cli (35-36) | **Flags true; attribution wrong** | Flags verified on kicad-cli 10.0.7 (`--save-board` "must be used with --refill-zones"). But `kicad_fab.py:24` `STEPS = (gerbers, drill, pos, stats)` — it has **no** drc step and never passes `--refill-zones`. The helper that already carries the flag is `kicad_drc.py:58-59, 76-77`, and it does **not** pass `--save-board`, i.e. today's DRC never writes the board. |
| 7 | Command layer + ledger + dry-run pre-validation from phase 4 are the template (37-39) | **True, but it is only one of three surfaces** | Dry run: `view_commands.py:196-222`. Ledger + one `.bak` per session: `edit_session.py:46-54`, `pcb_model.py:362-368`. Second surface: `netloom.build_pcb_edit_argv` whitelist (`netloom.py:2145`, body `2213-2303`, 91 lines) → `pcb_edit.py` subparsers (`301-370`) for `POST /pcb-edit` (`netloom.py:3549`). |

---

## Part 2 — Findings

### Blocker 1 — Zone-aware clearance as specified cannot hold the router's latency contract, and the helper it would reuse is buggy

**Evidence.** The only real zoned board in the tree is `.scratch-autoroute/macropad.kicad_pcb`:
2 zones, fill polygons of **6,922** and **4,319** points (`netloomcore/board/load.py:307-312`).
Measured on this machine, one poly-vs-segment distance scan over the 6,922-point fill in
Python: **17.1 ms**. The walkaround calls `scene.clearance(...)` once per A* edge as its
blocked predicate (`web/src/pcb/editor.ts:582`, smoothing at `586`, shove test at `598`);
`web/src/pcb/walk.ts:8` already records "bbox prefilter for obstacle scans is deferred
behind the 16 ms pointer-move measurement". 50 expansions x 17 ms = **857 ms per pointer
move**. The TS side is faster per point but the same O(6,922) per call.

Two concrete traps for whoever implements it:
* `obstacle_gap` (`pcb_model.py:269-277`) sends any unknown `kind` into `pad_shape(obs)`,
  which indexes `obs["at"]`/`obs["size"]` (`pcb_model.py:214-233`). A `{"kind": "zone"}`
  obstacle raises `KeyError`, it does not fail open.
* `shape_distance_to_segment` (`pcb_model.py:249-259`) wraps with `corners[(i + 1) % 4]`
  while iterating `len(corners)`. For a 4-corner pad that is correct; for a 6,922-point
  fill it tests the first four corners 1,730 times and reports a wrong gap **silently**.
  The fix is one character class (`% len(corners)`), and it is safe for pads because
  `len == 4` there — but it is a prerequisite, not an optional cleanup.

**Rationale.** Goal 3 is written as "treats filled-zone polygons as obstacles" with no
mention of a spatial index, bbox prefilter, or coarse grid. Implemented literally it turns
a 16 ms interaction into a ~1 s one, and it does so in the *routing* path the phase's own
predecessor just measured. The phase would ship a correct-but-unusable router and nobody
would notice until a user drags on a poured board.

**Requirement for the brief.** State the perf contract and the mechanism: per-fill bbox
(precomputed once per document, not per call), reject bbox misses before any
point-in-poly, and a coarse grid over fill edges if the 16 ms budget still fails. Add the
`% len(corners)` fix to the scope, and add one timing assertion (pointer-move clearance on a
zoned fixture < 16 ms) to goal 5. Without a measured ceiling this regression is invisible
in review.

---

### Blocker 2 — Refill writes the board outside the ledger, the session backup and the undo stack

**Evidence.** I ran the oracle on a `/tmp` copy of the zoned board:
`kicad-cli pcb drc --refill-zones --save-board` (kicad-cli 10.0.7) rewrote it —
16,670 → 16,722 lines, **38 changed hunks, 5,017-line diff**, item counts identical
(131 segments, 41 vias, 38 footprints, 2 zones) i.e. a reorder plus a full fill rewrite.
Meanwhile `pcb_model.save()` is temp + `os.replace` with "one `.bak` per session"
(`pcb_model.py:9-11`, `edit_session.py:46-54`), every removed item records its
`index` for byte-exact reinsert (`pcb_model.py:749-759`), and every edit is a ledger
entry with a `seq` (`edit_session.py:222-260`).

So after one refill: the session `.bak` no longer holds the pre-edit bytes, every stored
`index` refers to the pre-refill layout, and the refill itself is not a ledger entry —
it cannot be undone, has no `seq`, and is invisible to `m.undo()`. Goal 5's
"undo byte-exact" is false across a refill as the brief is written.

**Requirement.** Pick one and write it down:
(a) refill is a ledger op that records the pre-refill file hash (and, since it cannot be
inverted from the ledger, refuses to run when the session has un-undone edits), or
(b) refill is declared non-undoable, takes the edit lock, and closes the current session
(forcing a fresh `.bak`) before writing.
Either way the parity row must stop claiming byte-exact undo in the same breath as refill.

---

### Major 1 — `set-zone-net` is presented as existing capability; it is unreachable from every surface a user or agent can touch

**Evidence.** `pcb_model.set_zone_net` (`pcb_model.py:1197-1201`), apply
(`948-969`), inverse (`pcb_model.py:466-468`). Grep for the op name outside `pcb_model.py`
returns exactly one hit: `tests/test_pcb_model.py:153`. No `set-zone-net` in
`_apply_pcb` (`view_commands.py:482-544`), none in `PCBEDIT_OPS` (`netloom.py:2145`),
no `pcb_edit.py` subparser, no `web/src` string, no HTTP route in `view_api_v1.py`.

**Rationale.** The brief uses it to argue that zone *net* editing is already paid for and
only outline draw/edit is new. That is wrong by roughly 60 lines across three files (op +
validation in `_apply_pcb`, whitelist branch in `build_pcb_edit_argv`, subparser in
`pcb_edit.py`) — small, but it belongs in the delta, and it is exactly the kind of "we
already have it" that a reviewer approves and an implementer then discovers.

**Requirement.** Say "library-level only, needs wiring"; do not count it as done.

---

### Major 2 — The refill oracle has no clean fixture and no faithful attribution

**Evidence.** Every committed board has zero zones: `samples/rc_led/rc_led.kicad_pcb`,
`demos/live-demo/rc_led.kicad_pcb`, `demos/rc_led-loop/rc_led.kicad_pcb`,
`samples/broken/drc_fail.kicad_pcb` (`grep -c filled_polygon` = 0; refill on rc_led printed
"Platine gespeichert" and changed nothing meaningful). The only zoned board is gitignored
(`.gitignore:7` → `.scratch-autoroute/`) and, after refill, DRC reports **34 violations**:
`drill_out_of_range` 17, `clearance` 8, `via_diameter` 5, `tracks_crossing` 1,
`courtyards_overlap` 1, `npth_inside_courtyard` 1, `pth_inside_courtyard` 1.

**Rationale.** Goal 5 promises "refill DRC-clean on a zoned fixture". No such fixture
exists, and the only candidate is not clean for reasons unrelated to zones. A test written
against "0 violations" will either fail forever or be weakened to "no new violations" —
which is a different, weaker oracle the brief should state. Creating a genuinely clean
zoned fixture (correct drill sizes, no courtyard overlaps) is unbudgeted work.

**Requirement.** Name the oracle precisely: violation multiset before vs after refill, and
commit the fixture. Also fix the attribution from Major 1's neighbour: the template to
extend is `kicad_drc.py`, not `kicad_fab.py`.

---

### Major 3 — Three command surfaces, not one: the brief names a third of the command delta

**Evidence.** (1) `view_commands._apply_pcb` (`view_commands.py:482-544`, 9 ops in 62
lines) behind `POST /api/v1/pcb/commands` (`view_api_v1.py:708-726`, used by
`web/src/api/client.ts:77`). (2) `netloom.build_pcb_edit_argv` (`netloom.py:2213-2303`,
91 lines, whitelist `PCBEDIT_OPS` at 2145) behind `POST /pcb-edit`
(`netloom.py:3549`) → (3) `pcb_edit.py` subparsers (`301-370`) → `pcb_model`.
Both 1 and 2 are trust boundaries with their own tests
(`tests/test_pcb_edit_ui.py:64-80` asserts malformed params return `None`).

**Rationale.** Six new ops x three surfaces, each with its own validation and refusals, is
~250 lines of the phase and the part most likely to drift (a `delete-zone` that works
through `/commands` but 400s through `/pcb-edit` is a support ticket, not a bug report).
The brief's Key Decision 1 ("no new write path") is true only for surface 1.

**Requirement.** State that both POST paths and `pcb_edit.py` learn the ops, and add one
test asserting op parity between `PCBEDIT_OPS` and `_apply_pcb` for the zone/graphic set.

---

### Major 4 — Keep-outs are drawn by goal 1, are not obstacles in goal 3, and render invisibly today

**Evidence.** `keepout` is parsed (`netloomcore/board/load.py:315`) and shipped
(`netloomcore/board/document.py:123-125`). A keepout zone has **no** `filled_polygon` in the
file, so `render.ts:92-101` draws nothing for it; and nothing in `render.ts` draws
`z.outline` at all (`grep outline` → no draw path). It is still clickable
(`scene.ts:137-141` tests `z.outline`). Goal 3 defines zone clearance as "filled-zone
polygons as obstacles for other nets" — a keepout has no net and no fill, so routing
straight through one is accepted by both stacks.

**Rationale.** The same phase promises a keepout tool and a clearance model that ignores
keepouts. Drawing one would produce an invisible object that the router ignores — the
"decorative" failure the brief itself calls a bug in decision 3.

**Requirement.** Keepout = hard barrier on `outline` (no net, no clearance lookup), in
*both* stacks, and its outline must render (hatch or dashed) or the tool is unusable.

---

### Major 5 — Ghost diffs (the agent approval surface) are silently empty for every graphic and for zone outline edits

**Evidence.** `_geom` (`pcb_model.py:973-992`) has cases only for segment/via/footprint/zone
and raises otherwise; `_ghost` (`pcb_model.py:824-835`) catches that `ValueError` and
returns. `_apply_translate` (`909-923`) computes `before = self._geom(node)` inside the same
try, so a zone or `gr_line` translate emits `{changed: []}`. That dict is the wire contract
(`web/src/api/types.ts:473-481`) whose added/changed/removed **counts** the agent ghost card
renders at the approve/dismiss gate (`web/src/app/chat.ts:302`), classed "destructive".

**Rationale.** `delete-zone` or `delete-graphic` will show "0 removed" at the moment a human
is asked to approve a destructive board edit. That is an audit-trail hole in the one place
the product asks for consent.

**Requirement.** `_geom` gains `zone` (outline points + net + layers) and generic
`gr_*`/`dimension`/`gr_text` cases (start/end/at/center/points), or `_ghost` falls back to
`{uuid, head, bbox}` instead of dropping the entry. Also: a zone outline edit must clear
`filled_polygon` children (or mark the zone stale) — the model currently leaves fills
standing, so an edited outline renders the old pour (`render.ts:92-101`) until a manual
refill.

---

### Major 6 — The refill subprocess has no version gate, no exit-code truth, no lock, no timeout, no telemetry

**Evidence.**
* Version: `common.kicad_cli` (`common.py:126-130`) resolves the binary, never checks a
  version. `--save-board` is newer than the KiCad 7/8 era and requires `--refill-zones`
  (verified in the 10.0.7 help text). On an older install the flag set fails as a usage
  error, and the failure mode a wrapper will produce from that is a silent no-op refill.
* Exit code: `kicad_drc.py:72-80` deliberately does **not** pass `--exit-code-violations`;
  my run reported 34 violations and `exit=0`. Any refill wrapper keying on exit status
  cannot tell clean from dirty — it must read the JSON report (`kicad_drc.py:83-91`).
* Locale: kicad-cli's human output is localized (this box printed
  `0 Verstöße gefunden` / `Platine gespeichert`). Never parse stdout.
* Lock/serialisation: `_MODELS`/`_LOCK` (`view_commands.py:38-39`), `apply` holds the lock
  for the whole batch (`view_commands.py:190`). A refill is a seconds-long subprocess; run
  outside the lock and it races the edit path, run inside and every other edit blocks.
* Cache: `_model` self-heals on external rewrite via the `_saved_text` compare
  (`view_commands.py:172-179`), so the cache is fine *if* the refill goes through this
  process — it will not be fine if refill is a separate CLI invocation while the server
  keeps a model in memory.
* Client: `web/src/api/client.ts:18` is a bare `fetch` with no timeout, so a 120 s refill
  hangs the pane with no cancel.

**Requirement.** Refill returns `{zones, fills_before, fills_after, bytes_before,
bytes_after, kicad_cli_version, violations_before, violations_after}`, refuses below a
stated minimum `kicad-cli` version, runs under the edit lock with an explicit subprocess
timeout, and the client gets a timeout plus a "board rewritten by refill" state change.
Without `fills_before/after` and a version in the response, "my pour disappeared" is
unanswerable at 3 AM — the fill count is the only signal that distinguishes
"refill failed" from "zone had no net".

---

### Major 7 — Real delta: ~1,500-1,900 lines over ~12 files, about 4x the closest comparable feature

**Evidence (measured, not guessed).** The closest end-to-end comparable, `add-track`:
model builder+apply ~50 (`pcb_model.py:98-109, 791-809`), validation + command ~54
(`view_commands.py:297-350`), whitelist ~30 (`netloom.py:2229-2253`), CLI subparser ~10
(`pcb_edit.py:327-335`), client tool **249** (`RouteTool`, `editor.ts:479-727`), tests ~120
(`tests/test_pcb_edit.py`). That is ~500 lines for **one** command with no geometry beyond
a polyline.

This phase adds: 2 model readers (`zone` geometry, fills into `items()`), 1 polygon
distance function + the `%4` fix, 6 command ops on 2 surfaces + 6 CLI subparsers, a refill
op, zone clearance in TS *and* Python, keepout as a barrier, 5 render paths (zone outline,
keepout hatch, text, dimension, arc/circle), 3-4 canvas tools, an inspector section, a
zoned fixture, plus pytest/vitest/Playwright coverage. Grounded estimate by analogy:

| Slice | Rough lines |
|---|---|
| `pcb_model.py` (builders, `_geom`, items/obstacles, refill op) | 200 |
| `view_commands._apply_pcb` (6 ops + validation + refill) | 190 |
| `netloom` whitelist + `pcb_edit.py` subparsers | 210 |
| `scene.ts` (zone clearance w/ bbox index, keepout, hit/box-select) | 100 |
| `render.ts` (outline/keepout/text/dimension/arc) | 50 |
| `editor.ts` (polygon tool, graphic tool, text/dimension tool) | 350-450 |
| inspector rows | 80 |
| tests (pytest ~350, vitest ~120, e2e ~150) | 620 |
| **Total** | **~1,800-1,900** |

**Rationale.** The brief carries no size estimate at all; its only sizing signal is the
three-way merge split, which per `goldfish-phase5/structural.md:Finding 1` contradicts its
own decision 3. An "M" effort tag on the parity rows (`docs/design/netloom-v6-parity.md:66-69`)
covers this only if arcs/circles/dimensions are cut from `add-graphic` — a canvas arc tool
is not an M.

**Requirement.** Either cut `gr_arc`/`gr_circle`/`add-dimension` to a follow-up (leaving
line/rect/text, which is one tool with a mode switch), or state the estimate. Also budget
the fixture and the e2e canvases: `docs/design/netloom-v6-parity.md:62` already records
walkaround/shove e2e deferred *for lack of a maze fixture* (`docs/design/netloom-v6-parity.md:61`) — draw-zone/draw-outline e2e has
the same problem and the brief promises it in goal 5.

---

### Nit 1 — Zone selection is only half-wired

`allItems` (`scene.ts:145-153`) and `itemsInBox` (`155-172`) skip `doc.zones`, though
single-click hit works (`scene.ts:137-141`) and `PcbHit` (`10-18`) carries no zone object —
so the inspector cannot show layers/keepout without a second lookup. The parity doc's
Selection row already claims zones ✓ (`netloom-v6-parity.md:50`). Goal 4's "selectable" needs
three edits here, and `PcbHit` needs a `zone` field.

### Nit 2 — "`scene`" is the wrong file for "renders"

Zone drawing lives in `render.ts:92-101`; `scene.ts` is derived data for hit-test,
routing and clearance (its own header line 1). A reader following the brief opens the
wrong file to check the rendering claim.

### Nit 3 — Zone `layer` vs `layers` is unspecified

`pcb_model.zones()` returns both keys (`1114-1120`), and `layer` is `None` for a
multi-layer zone; `netloomcore/board/load.py:302-304` normalises the other way. A new
`add-zone` command taking "layer" plus "keep-out flag" should say single-layer or
`(layers ...)` list, because the fill polygons are per layer
(`load.py:307-312`) and the clearance code keys on layer.

### Nit 4 — `delete-zone` already exists; do not add a command for it

`_apply_delete` (`pcb_model.py:811-822`) resolves uuids through `find()` →
`item_nodes()` over all of `ITEM_HEADS` (`574-582`), and the `delete` op is exposed at
`view_commands.py:533`. Deleting a zone (or any graphic) by uuid already works today; it
is only the *ghost* entry that is missing (Major 5). Goal 1 should drop `delete-zone` and
keep `delete`, so the phase does not ship a second delete path.

---

## Part 3 — What the brief gets right (for the record)

* The zone-blindness diagnosis and its merge-2 citation are exact.
* `kicad-cli pcb drc --refill-zones --save-board` is real, works, and is the right
  authority; never write a home-grown filler.
* `ITEM_HEADS` really does carry zone/gr_line/gr_rect (and more), so paste/duplicate/delete
  plumbing is genuinely reusable.
* Routing zones through the existing command+ledger+dry-run contract is the correct
  architecture for surface 1.

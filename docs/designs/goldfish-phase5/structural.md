# Goldfish BRAINSTORM — egm-structural: phase-5 board-shapes brief

* **Target:** `docs/designs/phase5-board-shapes-brief.md` (the brief)
* **Compared against:** `docs/designs/phase4-board-rules-routing.md`,
  `docs/designs/merge2-walkaround-shove-brief.md`, `docs/design/netloom-v6-parity.md`,
  `docs/designs/goldfish-merge2/structural.md`, and the live tree
* **Lens:** document structure, template compliance, cross-document consistency,
  structural debt the plan introduces
* **Date:** 2026-10-28

All findings are Dimension: Long-Term Tech Debt & Maintainability.

---

## Finding 1 — Blocker: the staged merge order (b)/(c) ships zone drawing without zone clearance, which decision 3 calls a bug

**Evidence:** brief:73-74: "Zone clearance ships in the same merge as zone drawing —
a pour the router ignores is a bug, not a feature." brief:75-76: "Merge order:
(a) graphics/outline, (b) zones + refill, (c) zone-aware clearance, or one merge if
the review prefers." The goal list runs the other way again: zones are goals 1-2
(brief:44-50), clearance goal 3 (brief:51-53), graphics goal 1's tail; the merge
order puts graphics first and splits goals 1-2 across (a) and (b).

**Rationale:** The staging is the only actionable part of a concepts brief, and it
lands on exactly the state decision 3 forbids: pours drawn, router blind. The two
lists also disagree about order, so whichever a reader follows, the other one is
wrong. A reviewer cannot approve a staging that contradicts its own invariant.

**Maintainability requirement:** One order, stated once. If graphics-first is wanted
for review size, make the zone merge "zones + refill + clearance" and move decision
3's sentence into it; do not leave a split that violates it.

## Finding 2 — Blocker: scope item 4 (board setup read-only) has no goal, no command, no test, yet goal 6 ticks its parity row, and that row also carries the net-class editor the brief cuts

**Evidence:** brief:20 scope item 4 "Board setup: read-only stackup/layers display".
Goals 1-5 (brief:44-60) never mention board setup. brief:61-62 goal 6: "board setup
read-only ticked". brief:22-24 cuts the net-class editor and stackup editing.
Parity doc:69 row text: "board setup: stackup, layers, net classes editor" — ✗ M.
No command in goal 1 touches layers or stackup; no test in goal 5 covers them.

**Rationale:** Two errors in one line. (a) A scope item with zero goals and zero
verification silently drops, and the phase gate cannot see it because the row is
claimed ticked. (b) The row cannot be ✓ while its own text includes the net-class
editor, which the brief explicitly cuts; stackup *editing* is also cut while the row
reads as editing. "Board setup read-only" is also not the same feature as the row it
is being used to close.

**Maintainability requirement:** Either drop scope item 4 and leave row 69 ✗, or add
a goal plus a test for the read-only display. Split parity row 69 into
"stackup/layers display (read-only)" and "net classes editor" so half a row can be
ticked honestly, and make goal 6 name the row numbers it ticks.

## Finding 3 — Major: zone geometry would gain a second parser; goal 3 names no owner and no shared representation

**Evidence:** `netloomcore/board/load.py:303-316` `_zone` parses the outline, every
`filled_polygon` per layer, and the `keepout` child; that is what reaches the client
(`netloomcore/board/document.py:124-126` → `web/src/api/types.ts:279-287`).
`scripts/netloom/pcb_model.py` does not import netloomcore, and its `zones()`
(pcb_model.py:1114-1121) returns uuid/layers only — no outline, no fills, no keepout.
`obstacles_from` (pcb_model.py:1244-1258) yields segments, vias and pads only, and
`_route_check` consumes exactly that (view_commands.py:119-122). Goal 3 (brief:51-53)
covers both sides in one sentence.

**Rationale:** Server-side zone clearance cannot reuse the client's zone data. It
needs either a second `filled_polygon` parser inside pcb_model or an import edge from
pcb_model to netloomcore's loader. The repo already carries two board parsers; having the
newer one re-implement KiCad fill parsing is the largest piece of permanent debt in
this phase, described in the brief as one bullet.

**Maintainability requirement:** Name one owner for the zone/fill representation
(e.g. pcb_model reads zones through `netloomcore.board.load._zone`, or `obstacles_from`
consumes the netloomcore document) and say that both stacks consume it. Goal 3 must name
the function, not "both stacks".

## Finding 4 — Major: keep-outs cannot be covered by goal 3's "obstacles for other nets" rule, and the server does not parse keep-outs at all

**Evidence:** brief:51-53 "treats filled-zone polygons as obstacles for other nets
(per layer)"; brief:45-46 keep-out flag on `add-zone`/`edit-zone`; parity row 66
requires keep-outs. KiCad keep-outs are net-less zones: `netloomcore/board/load.py:315`
sets `keepout` from a child node, and connectivity deliberately skips them
(`netloomcore/board/connectivity.py:98`: `if z["net"] and not z["keepout"]`).
pcb_model's `zones()` never reads the flag (pcb_model.py:1114-1121) and
`obstacles_from` has no zone entries at all.

**Rationale:** A net-equality filter inside the clearance scan discards every
keep-out, because a keep-out has no net. The phase would tick "keep-outs" (row 66)
while the router keeps crossing them — the same decorative-feature failure goal 2
exists to prevent, moved one item over.

**Maintainability requirement:** State the rule separately: keep-outs block copper of
every net on their layers, independent of the pair-clearance rule; give keep-out
parsing one owner server-side.

## Finding 5 — Major: refill rewrites the whole board outside the ledger; "all undoable" and byte-exact undo are undefined for it

**Evidence:** brief:49-50 refill is "action (toolbar + command)"; brief:47-48 says
the commands are "all undoable"; the ledger is a JSONL inverse-op journal loaded
from the file text (`scripts/netloom/edit_session.py:225-247`, `edit()`/`record()`/
`undo()` at 306-336). kicad-cli 10.0.7 `pcb drc --refill-zones --save-board` does
not patch fills in place: run on `.scratch-autoroute/orig/macropad-orig.kicad_pcb`
(16 670 lines) it produced 2 473 added / 2 421 removed diff lines with every item
uuid preserved and `filled_polygon` count unchanged (2 → 2) — a whole-file
re-serialisation.

**Rationale:** The refill write bypasses `edit()`, so it has no seq, no inverse and
cannot be undone; later undo/redo replays inverse ops against a file the ledger never
recorded. Either "all undoable" excludes refill (then say so) or the plan needs a
snapshot op it does not have. The rewrite also means every refill reshuffles ~15 % of
a board's line layout, so byte-exact round-trip assertions and any test that diffs a
board across a refill need an explicit exemption.

**Maintainability requirement:** Declare refill non-undoable (with model reload, doc
reload for the new fills, and a status line), or add one ledger snapshot op. Say
whether `--save-board`'s re-serialisation is byte-stable for the tests.

## Finding 6 — Major: goal 3 trusts fills that only a manual refill refreshes; stale-fill state is named nowhere

**Evidence:** brief:31-33 (router crosses a pour today), brief:51-53 (clearance reads
filled-zone polygons), parity row 67 (refill is its own user action, like pcbnew's
B). `netloomcore/board/load.py:306-313` reports only `filled_polygon` children that
already exist in the file, so a zone drawn before a refill contributes nothing, and
an edited zone contributes its previous shape.

**Rationale:** After `add-zone`/`edit-zone` and before refill the clearance stack
reads stale geometry: a new pour is invisible (router crosses it, DRC flags it) and
an edited pour is a phantom (router refuses copper that is no longer there). The
brief's central claim — "without this, drawing zones is decorative" — therefore holds
only after an out-of-band action no goal owns.

**Maintainability requirement:** One decision line: zone edits mark fills stale, the
client shows that state (or refills on commit), and the clearance stacks are not
authoritative while fills are stale. Add the acceptance test "draw zone, route across
it, refill, DRC flags the crossing".

## Finding 7 — Major: goal 3 has no oracle; goal 5's tests cover drawing and refill, not clearance

**Evidence:** brief:57-60 verification names "vitest for the zone-polygon hit tests"
and "refill DRC-clean on a zoned fixture". brief:51-53 is the clearance goal.
`scene.clearance`/`_clearanceScan` (web/src/pcb/scene.ts:207-258) currently scans
pads, tracks and vias only; segment-vs-polygon distance is new code on both stacks.

**Rationale:** The riskiest geometry in the phase — segment vs polygon, per layer,
with pair clearance, implemented twice in two languages — is the only part with no
pass/fail check. Hit tests are a different function on different inputs; a DRC-clean
refill asserts nothing about routing across a pour.

**Maintainability requirement:** One shared fixture set (segment crossing a pour edge,
tangent, fully inside, net-less keep-out) asserted in vitest and pytest with the same
expected gaps, plus the route-across-a-pour DRC oracle from Finding 6.

## Finding 8 — Major: four new commands duplicate existing ops, and the three add-* commands name no builder owner

**Evidence:** brief:44-48. `delete` already removes any `ITEM_HEADS` uuid
(view_commands.py:533-534 → `pcb_model.delete_items`, pcb_model.py:1157), zones
included, so `delete-zone` is a second name for one write. `edit-zone (outline
points, net, keep-out)` overlaps `set-zone-net` (pcb_model.py:1196-1201) and the
generic `translate`/`move-items` path (view_commands.py:492-496). `add-graphic`,
`add-pcb-text` and `add-dimension` can only land as raw sexpr through `add-items`
(pcb_model.py:449-452, 886-890) — no op or module owns building a `zone`, `gr_*`,
`gr_text` or `dimension` node. Vocabulary: existing PCB commands are per-primitive
(`add-track`, `add-via`, `drag-track`), while the schematic already names the same
object class `add-drawing` (view_commands.py:631).

**Rationale:** Two write paths for one field (zone net) is the drift class phase 4
spent a merge deleting (four clearance constants → one table). Three add-* names with
no shared builder means three places to re-implement point parsing, layer validation
and uuid stamping; `add-pcb-text` also breaks the existing `add-drawing` naming.

**Maintainability requirement:** Fold `set-zone-net` into `edit-zone` or state it is
deprecated; drop `delete-zone` and use `delete`; name the builder module/function per
new node type and align the text command name with `add-drawing` or say why the PCB
namespace diverges.

## Finding 9 — Major: dimension creation is one bullet but the heaviest node in the list; no owner, no shape, no validity contract

**Evidence:** brief:47-48 `add-dimension`; brief:18-19 groups "text, dimensions" in one
scope line. The tree already treats dimensions as their own class:
`scripts/netloom/board_sync.py:46` lists `dimension` beside `pad`/`zone`/`group`;
`scripts/netloom/view_bulk.py:647` must special-case the
`at` angle for `gr_text`/`gr_text_box`/`dimension` on rotate. `ITEM_HEADS` carries it
(pcb_model.py:44-45) but no create path and no geometry model for its
`pts`/`height`/`format`/`style` blocks exists.

**Rationale:** A KiCad dimension is a compound node with its own child text and
measurable geometry — a small subsystem, not a toolbar entry. Bundled with
`gr_line` under one command and one goal bullet, it is the item that slips and the
item whose tests nobody writes. The same gap covers polygon/outline validity: closed
loop, ≥3 points, non-self-intersecting, and the Edge.Cuts closed-loop check that no
goal mentions.

**Maintainability requirement:** Give dimensions their own goal (or cut them), name
the builder and the fields it writes, and the oracle (DRC clean plus a byte-stable
round-trip after move). State the polygon/outline validity rules and where they are
enforced.

## Finding 10 — Major: goal 6 cannot be checked — no row numbers, one goal mapped to no row, five rows to six goals

**Evidence:** brief:61-62. Parity rows: 65 render filled zones (already ✓),
66 draw/edit zones + keep-outs, 67 refill, 68 Board (Edge.Cuts, graphics, text,
dimensions), 69 board setup. Goal 3 (zone clearance) maps to none of them — if it
slips, every row still ticks. Phase 4's equivalent pinned numbers ("rows 58-60 … and
61", phase4 doc:77-78); this brief does not.

**Rationale:** The parity table is the phase gate. A goal list that cannot be walked
row by row hides exactly the goal the brief says makes the rest non-decorative, and
"six goals / six rows" is not what the table contains (four open rows), so a reader
cannot reconstruct the mapping.

**Maintainability requirement:** Goal 6 names rows 66-69 and the owning goal for
each, and either adds a parity note under 66/67 for "routing respects pours" or states
that goal 3 is an internal prerequisite whose failure blocks the tick.

## Finding 11 — Nit: the Analysis's ITEM_HEADS inventory is partial but reads as the whole list, and "render only" is narrower than the tree

**Evidence:** brief:28-30 names zone, gr_line, gr_rect; `pcb_model.py:44-45` already
carries zone, arc, gr_line, gr_rect, gr_circle, gr_arc, gr_poly, gr_text, gr_text_box,
dimension, group. brief:34 "Edge.Cuts and graphics render only": move-items,
rotate-items, delete and duplicate already handle zones and graphics
(view_commands.py:492-533; view_bulk.py:637-650).

**Rationale:** A planner working from that line adds heads that exist, and goal 1's
"edit" half has no defined remainder while appearing to promise new edit work that is
already shipped. The actual delta is creation plus text content plus arc/rect reshape.

**Maintainability requirement:** List what exists and state the delta explicitly.

## Finding 12 — Nit: heading truncates the template section name

**Evidence:** brief:68 "## Key Decisions & Staging"; template and
`docs/designs/merge2-walkaround-shove-brief.md:102` use "Key Decisions & Staging for
Next Steps" — the same deviation raised in `goldfish-merge2/structural.md:117-128`.

**Rationale:** Heading names are what downstream drafting and review steps match on.

**Maintainability requirement:** Match the template heading.

## Finding 13 — Nit: refill cites the wrong in-tree precedent and abbreviates the command

**Evidence:** brief:35-36 cites `kicad_fab.py` (v5) as the kicad-cli-shelling
precedent; the DRC wrapper that already owns `--refill-zones` is
`scripts/netloom/kicad_drc.py:58-59, 76-77`, and it does not pass `--save-board` today
(the flag appears in no `.py` in the repo). brief:50 writes
`kicad-cli --refill-zones --save-board`, dropping `pcb drc` (brief:14 has the exact
form; verified against kicad-cli 10.0.7 `pcb drc --help`).

**Rationale:** Pointing at the fab script invites a second kicad-cli invocation site
in view_commands with its own timeout and error handling. The reuse is one flag in
`kicad_drc.py`.

**Maintainability requirement:** Name `kicad_drc.py` as the refill owner and add the
single flag there.

## Finding 14 — Nit: references without paths

**Evidence:** brief:31-33 "merge-2 review finding", brief:35-36 "`kicad_fab.py` (v5)",
brief:61-62 "parities" / "the parity doc" (never named). The repo splits
`docs/design/` (parity doc) from `docs/designs/` (phase docs and briefs), so the
obvious guess lands in the wrong directory — raised before at
`goldfish-merge2/structural.md:130-143`.

**Rationale:** The brief is the intake for drafting and for reviewers who were not in
the brainstorm.

**Maintainability requirement:** Full paths on first use:
`docs/design/netloom-v6-parity.md` rows 65-69, `docs/designs/phase4-board-rules-routing.md`
§8, `scripts/netloom/kicad_fab.py`.

## Finding 15 — Nit: scope (four items) and goals (six items) are two restatements with different order and grouping

**Evidence:** brief:12-20 vs brief:43-62. Scope: zones / clearance /
outline+graphics / board setup. Goals: commands / refill / clearance / UI /
verification / parities. Board setup appears only in scope item 4 and in goal 6's
parenthetical; refill is the tail of scope item 1 and goal 2.

**Rationale:** Two lists, no mapping, and one item leaking between them (Finding 2).
Any later document citing "the goals" has to pick a list.

**Maintainability requirement:** One list; scope items become goals or are deleted.

---

## Not-issues (checked)

- Template compliance is otherwise intact: Overview / Analysis / Goals vs. Non-Goals /
  Key Decisions present, author and date block as in the merge-2 brief, H1 then H2
  only, no skipped levels, no malformed markdown.
- The refill command at brief:14 is real and exact on kicad-cli 10.0.7
  (`--save-board` requires `--refill-zones`, as written).
- Goals 1, 2, 4 and 5 are individually testable; the problems above are coverage and
  ownership, not vague wording.
- Terminology (keep-out, refill, pair clearance, ledger) matches phase-4 §3 and the
  parity doc; the phase-5 scope paragraph matches parity doc:134-135.
- Zone fills already reach the client payload (`types.ts:279-287`), so goal 3 needs no
  new client payload field — the gap is server-side parsing and ownership
  (Finding 3), not payload shape.
- `ITEM_HEADS` already accepts zone, gr_* and dimension, so move/rotate/delete/
  duplicate need no head additions.

# Phase 5 — Goldfish swarm, consolidated (2026-10-28)

Six lenses reviewed `phase5-board-shapes-brief.md` + measured the live tree.
The original brief's core premise (pours as router obstacles) is wrong; the
swarm's evidence (all measured, file:line in the raw transcripts):

## Killed premises

- **Pours are not clearance obstacles.** kicad-cli DRC is clean when a
  track/via crosses a refilled pour (the filler carves a channel); a zone
  flags only when its fill is stale. Blocking pours refuses every non-GND
  route board-wide (macropad's GND pour covers the board) and leaves shove
  nothing to move. Cost is also prohibitive: 6,922-point fill = 17 ms per
  poly-vs-segment scan → ~857 ms per pointer move inside the A* budget.
- **add-dimension is unbuildable as scoped**: nothing parses or renders
  dimensions; a minimal node is silently deleted by KiCad on next load.
- **delete-zone already exists** via the generic `delete` op (byte-exact
  round-trip proved).
- **Refill cannot be an apply() command**: dry-run would rewrite twice;
  `--save-board` rewrites the whole board (2,421/2,473 lines reordered on
  a 16.6k-line board), has no inverse, invalidates the cached model.
- **Row 69 cannot be ticked** (contains the net-class editor we cut).

## Corrections that became the plan

- **Keep-outs are the real clearance case**: no fills, outline blocks ALL
  nets (incl. net 0), five per-type permission flags (tracks, vias, pads,
  copperpour, footprints), DRC = `items_not_allowed`. Our readers collapse
  them to a boolean — must carry the flags.
- **Zone drawing needs no new op kinds**: `add-items`/`replace`/`delete`
  already round-trip byte-exactly. Work = template + validation + UI +
  keep-out clearance + refill semantics.
- **Zone net parsing is broken for obstacles**: `_geom` maps
  `(net "GND")` to net 0 — fix before any obstacle use.
- **Visibility gap**: `scene.ts` never reads `doc.graphics/texts` and draws
  only zone fills — drawn keep-outs/graphics are invisible and
  unselectable; the agent's `MODEL_EDIT_OPS`/`list-items` can't see them
  either. Visibility + selection is a first-class goal, not UI polish.
- **Refill = barrier endpoint**: own route under `_LOCK`, session .bak,
  ledger closed for the file, full reload, no undo; response carries
  fills_before/after + kicad-cli version; parse the DRC JSON (exit code
  lies: 34 violations, exit 0); idempotence test (2nd refill = 0 diff).
- **Fixture**: create `samples/rc_led_zone/` by refilling + one keep-out
  (proved: 1.4 s, +13 KB, 0 DRC errors). No zoned fixture exists today.
- **Performance**: keep-out outlines are small/static (cheap); lift the
  private `_EdgeGrid` from `netloomcore/board/connectivity.py` when pouring
  geometry into the scan; pours stay out of the scan.
- **Three command surfaces** per op: `view_commands`, `netloom`
  whitelist, `pcb_edit` subparsers (~250 lines for six ops).
- **Ghost diffs** lack gr_*/zone cases — the agent approval card shows
  "0 removed" for a graphic/zone delete.
- **Stale fills after zone edits** (already true of shipped
  `set-zone-net`): edit-zone must carry `filled_polygon` children or the
  pour vanishes; a stale-fill warning is the honest answer.

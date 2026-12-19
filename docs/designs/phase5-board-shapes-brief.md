# Phase 5 — Board shapes (concepts brief, revised after swarm)

* **Author:** ultracoder (EGM brainstorm)
* **Date:** 2026-10-28 (revised; original premise rejected by the swarm)

## Overview

The editor can route and inspect but cannot define a board. This phase
makes boards drawable: graphics and Edge.Cuts, zones (draw/edit/keep-outs),
keep-out enforcement in the router, and refill as an explicit barrier
operation. Pours are NOT clearance obstacles (swarm finding, measured) —
keep-outs are.

Scope (swarm-corrected):
1. **Visibility + selection first**: the client reads and hit-tests
   `zones`, `graphics`, `texts` (today they are invisible to `scene`); the
   agent's `MODEL_EDIT_OPS` and `list-items` see them too.
2. **Graphics/outline**: `gr_line|gr_rect|gr_arc|gr_circle` + PCB text via
   the existing `add-items`/`replace`/`delete` ops (byte-exact proven);
   Edge.Cuts drawing; toolbar + selection + inspector.
3. **Zones**: add/edit zone (net, `layers[]`, full KiCad template incl.
   `fill` clause; `filled_polygon` carried on edit), keep-out zones with
   per-type permission flags (tracks, vias, pads, copperpour), no fills.
4. **Keep-out clearance**: both stacks treat keep-out OUTLINES as hard
   obstacles for every net (incl. net 0 / ""). Pours stay out of the
   clearance scan (documented; refill staleness is a separate warning).
5. **Refill**: dedicated endpoint (not an apply() command) under `_LOCK`:
   session .bak, ledger closed for the file, forced doc reload, no undo;
   response carries fills_before/after and the kicad-cli version; DRC
   parsed from the JSON report (exit code is not trustworthy); idempotence
   test (second refill = zero diff).
6. **Fixture**: new `samples/rc_led_zone/` built by refilling rc_led + one
   keep-out (proved feasible: 1.4 s, +13 KB, 0 DRC errors).

## Analysis (swarm, 2026-10-28)

- Pours yield on refill; kicad-cli DRC is clean for copper crossing a
  refilled pour. Blocking pours would refuse every non-GND route and cost
  17 ms per 6,922-point scan (~857 ms per pointer move).
- Keep-outs have no fills; their outline blocks everything (DRC:
  `items_not_allowed`); the readers currently collapse the five flags to
  one boolean.
- `set-zone-net` exists in the model but no product op calls it; `_geom`
  parses `(net "GND")` as net 0 — both fixed on the way.
- `scene.ts` never reads `doc.graphics/texts`; only zone fills render, so
  keep-outs would be invisible; the agent tools can't see zones at all.
- Refill rewrites the file wholesale (no inverse, reorders on non-KiCad
  boards); it is a barrier, not an edit.
- No zoned fixture exists; every committed board has 0 zones.
- Three command surfaces per op (`view_commands`, `netloom` whitelist,
  `pcb_edit` subparsers). Real delta ≈ 1,500-1,900 lines over ~12 files.

## Goals vs. Non-Goals

* **Goals:** the six scope items above; parity rows for zones
  (draw/edit, keep-outs), refill, Edge.Cuts/graphics/text ticked. Row 69
  (board setup) stays unticked — it includes the net-class editor.
* **Non-Goals:** dimensions (unparsed/unrendered — cut), net-class editor,
  stackup editing, pour-occlusion avoidance in the router, zone priority,
  thermal tuning, footprint/symbol editors.

## Key Decisions & Staging

1. Keep-outs enforce; pours don't (measured behavior of KiCad itself).
2. Refill is a barrier endpoint with explicit non-undoable semantics.
3. No new op kinds: graphics/zones ride `add-items`/`replace`/`delete`.
4. Work order: (a) visibility+selection, (b) graphics/outline,
   (c) zones+keep-outs+their clearance, (d) refill endpoint + fixture.
   Each merged green; (c) includes its clearance — same invariant as
   phase 4.
5. Row 69 stays ✗ with a note (net-class editor cut).

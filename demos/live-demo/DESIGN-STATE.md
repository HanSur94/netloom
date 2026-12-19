STAGE: 5 Fab

# rc_led - live-demo (full loop, agent-driven)

## History

- 22:40 **Setup** - copy of samples/rc_led in place; eda-view v3 watching :8797
- 22:41 **Spec** - netclasses + DRC probe
- 22:41 **Spec** - netclass values recorded (`reports/spec-rules.json`), probe DRC 0/0.
- 22:41 **Placement** - courtyard / outline legality
- 22:41 **Placement** - courtyard/outline findings: 0 (gate green).
- 22:42 **Routing** - bare board -> Freerouting
- 22:42 **Routing** - bare board -> Freerouting: 13 tracks / 0 vias / 0 unconnected, 3.0 s.
- 22:43 **Validation** - DRC on copper + ERC
- 22:43 **Validation** - DRC 0/0, ERC 0/0, copper residuals: none.
- 22:43 **Fab** - gerbers / drill / position + BOM
- 22:44 **Fab** - 29 files under `fab/` (gerbers, drill, pos, stats, bom).

### Viewer chat 864f4500 "please add an led" (agent change)

- 22:42 **Setup** - backups `rc_led.kicad_{sch,pcb}.bak-add-led`; baseline DRC 0/0 + ERC 0/0.
- 22:45 **Schematic** - R2 (1k) + D2 (LED 0805) mirror the R1/D1 branch; +3V3/GND rails
  extended, label `LED2_A`; ERC 0/0; netlist: +3V3{R2.1}, LED2_A{R2.2,D2.2}, GND{D2.1}.
- 22:46 **Board** - R2 at (120,108), D2 at (119.975,113); 7 tracks hand-routed, clearances
  pre-audited: +3V3 feed over the top (y=101), GND return under D1 into D1.1, LED2_A vertical.
- 22:47 **Validation** - DRC 0/0 (all copper categories clean, 0 unconnected);
  parity 0 errors / 10 warnings — the same two artifact classes as the untouched baseline
  (baseline 6: footprint lib-nickname mismatch + board-vs-/net naming on label nets;
  the change adds the identical warnings for D2/R2).
- 22:47 **Fab** - `fab/` regenerated: bom.csv 6 rows (D2, R2 added), pos.csv incl. D2/R2.

### Viewer chat ace4afc9 "hi" (greeting, no change)

- 20:18 Greeting answered in chat: board re-probed DRC 0/0 (1.0 s), `fab/` bundle intact.
  No design change; state stays at stage 5 (Fab). Awaiting next request.

### Viewer chat 6a415c06 "hi" (greeting, no change)

- 21:48 Greeting answered in chat: no board touch from this run - the follow-up
  "cna oyu add another led ?" (b60c1fb0) is claimed by its own run (t_bb9aba93), which owns the
  board files; rc_led.kicad_pcb/sch unchanged (mtime 2026-10-13T22:46:21+02:00), last verified DRC 0/0, stage 5 intact.

### Viewer chat b60c1fb0 "cna oyu add another led ?" (agent change)

- 21:50 **Setup** - backups `rc_led.kicad_{sch,pcb}.bak-add-led3` (house convention); baseline probe
  DRC 0/0 + ERC 0/0.
- 21:52 **Schematic** - R3 (1k) + D3 (LED 0805) cloned from the R2/D2 blocks (+17.78 mm x offset);
  +3V3 rail extended from the R2.1 tap and GND rail from the D2-K tap (junctions added), label
  `LED3_A`; ERC 0/0; netlist: +3V3{R3.1}, /LED3_A{R3.2,D3.2}, GND{D3.1}.
- 21:56 **Board** - R3 at (127.5,108), D3 at (127.475,113); 5 tracks @0.3 mm: +3V3 continues the
  y=101 top run to x=126.5875 then descends into R3.1; LED3_A vertical at x=128.4125; GND from
  D3.1 down to the y=114.6 rail, back to the existing rail end at the D2.1 drop. Clearances
  pre-audited against live pad data: top run 0.85 mm off the board edge, right-side copper
  1.07 mm off the edge, GND rail 0.75 mm under the LED pads.
- 21:57 **Validation** - DRC 0 errors / 14 warnings - the same two pre-existing artifact classes
  as every earlier run (8x `footprint_symbol_mismatch` lib-nickname, all 8 parts incl. untouched
  C1/J1/R1/D1; 6x `net_conflict` label-net naming on LED_A/LED2_A/LED3_A x2 nodes). Class-set
  equivalent baseline: 10. Copper categories clean, 0 unconnected, 0 vias.
- 21:58 **Fab** - `fab/` regenerated: 29 files; `bom.csv` 8 rows (D3, R3 added); `pos.csv` incl.
  D3/R3. Renders: `reports/after/{board,sch}`.

### Viewer chat 5433ed06 "4 mounting holes on the board edges" (agent change)

- 23:14 **Setup** - backup `rc_led.kicad_pcb.bak-mount-holes`; baseline probe DRC 0/0.
- 23:15 **Placement/Board** - H1..H4 = `MountingHole_3.2mm_M3_Tight` (NPTH 3.2mm M3,
  `local-footprints/live-demo.pretty/`, courtyard hole+0.6mm - the stock 3.45mm screw-head
  courtyard does not fit this 30x18 board next to J1/D3) at (102.15,102.15) (127.85,102.15)
  (102.15,115.85) (127.85,115.85): walls 0.55mm, nearest copper 1.30mm, nearest foreign
  courtyard 2.28mm (J1), all pre-audited numerically with live pad/track/courtyard data.
  Third LED branch (R3/D3) nudged -3.0mm in x (-> 124.5 / 124.475) to free the right edge;
  its 5 segments re-routed 1:1 (endpoints edited IN PLACE: board.Remove() corrupts SWIG
  proxies for objects created afterwards on KiCad 10 - do not remove+re-add when a remap fits).
- 23:16 **Validation** - DRC 0 errors / 18 warnings: 8x footprint_symbol_mismatch + 6x
  net_conflict (both pre-existing classes) + 4x extra_footprint (mounting holes have no
  schematic symbol - expected for mechanical parts). Copper categories clean, 0 unconnected;
  report `reports/drc-mount-holes.json`.
- 23:17 **Fab** - `fab/` regenerated: 29 files; drill `rc_led.drl` now has T2C3.200
  (NonPlated/PTH-attr labeled) with the 4 hole coords; bom.csv 8 rows + pos.csv 8 refs
  (holes are exclude_from_bom/exclude_from_pos_files). Render `reports/after/board/rc_led.png`.
  Change script (audit trail): `add_mount_holes_pcb.py`.

### Viewer chat e9a33bcb "what di you build ?" (question, no change)

- 11:53 Answered in chat with the board summary; read-only probe DRC 0/0 (25 tracks, 0 vias,
  12 footprints incl. 4 NPTH M3, 5 named nets, 30x18 mm 2-layer), `fab/` bundle intact (29 files).
  No design change; state stays at stage 5 (Fab).

## Notes (cont.)

## Notes

- Viewer chat request 864f4500 ('please add an led'): the board already carried D1 (LED 0805)
  + R1 (1k), so the change request was implemented as a SECOND indicator branch
  R2 (1k) + D2 (LED 0805) from +3V3 to GND — same topology as the first LED.
- Change scripts (audit trail): `add_led_sch.py`, `add_led_pcb.py` (both idempotent guards).
- Renders: `reports/before/`, `reports/after/{board,sch}/`; reports: `reports/` (DRC, ERC,
  netlist-after-add-led.net, loop-summary.json).
- Viewer chat request b60c1fb0 ('cna oyu add another led ?'): the board already carried two
  branches (D1/R1, D2/R2), so the change was implemented as a THIRD identical branch
  R3 (1k) + D3 (LED 0805) from +3V3 to GND. Change scripts (audit trail): `add_led3_sch.py`,
  `add_led3_pcb.py` (both with idempotent guards).
- Mounting holes are plain NPTH (no annular ring, not grounded). If plated/grounded holes are wanted, swap to a `_Pad` variant and tie them to GND.

### Viewer chat e221cf45 "quick led pulse sim in spice" (sim, no board change)

- 13:21 **Validation/sim** - `sim/led_pulse.cir`: one indicator branch as built, +3V3 -> R1 1k ->
  D1 (LED 0805) -> GND, driven by `PULSE(0 3.3 1m 100u 100u 4m 10m)` (4 ms on / 10 ms period),
  `.tran 10u 20m`; V1 sits on the ground side (-3.3 V) so `I(V1)` reads positive.
  Deck + `sim/led_pulse.raw` (2055 pts, viewer SIM pane) + `sim/led_pulse.json` measures.
- Results: i_on 1.355 mA, Vf 1.945 V, i_avg(20 ms) 0.548 mA (40% duty), i_off ~3e-18 A,
  i_peak = i_on (no edge overshoot). LED model is generic red 0805 - tune Is/N/Rs for a real part.
- Board untouched: DRC/fab state stays stage 5 as verified at 11:54.

### Viewer chat 463d8ab8 "what the design state ?" (question, no change)

- 13:24 Answered in chat: stage 5 (Fab), rc_led 30x18 mm / 2 layers / 12 footprints / 25 tracks /
  0 vias / 6 nets; live probe DRC 0 errors 0 warnings (1.2 s); fab/ = 29 files, bom 8 rows;
  git tree clean. Open items named: generic LED model, locally tuned M3 hole courtyard, fab not ordered.
  No design change.

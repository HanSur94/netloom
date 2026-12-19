---
name: pcb-routing
description: Route a board in a sensible order, power and critical nets first, and finish with a design rules check
tools: model.list-items, design.set-netclass, design.set-diff-pairs, design.set-stackup, design.set-rules, design.autoroute, model.pcb.add-track, model.pcb.add-via, model.pcb.add-zone, design.ground-plane, design.stitch-vias, design.refill-zones, run.kicad_drc
---
Route the board in this order.

1. List the nets with model.list-items and sort them into power, ground, critical signals and the rest.
2. Give power nets a wider netclass with design.set-netclass and check the clearance rules with design.set-rules. Propose differential pairs (USB, Ethernet) with design.set-diff-pairs and stackup thickness or material with design.set-stackup.
3. Route the critical nets by hand where their path matters: model.pcb.add-track with the layer (F.Cu, In1.Cu .. B.Cu) and model.pcb.add-via where a track changes layer. On a 4, 6 or 8 layer board keep one inner layer as the ground plane.
4. Keep copper away where it must not go (antenna, mounting holes, isolation gaps) with model.pcb.add-zone and keepout.
5. Run design.autoroute for the rest, then look for nets that stay unrouted and fix them.
6. Add pours with model.pcb.add-zone or design.ground-plane and fill them with design.refill-zones. Where pours on two layers need to be tied together, add design.stitch-vias (mode grid or edge); it does not fill, so run design.refill-zones again afterwards.
7. Run run.kicad_drc on the routed board.
8. Report to the user: nets routed, nets left, and the DRC result.

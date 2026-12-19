---
name: pcb-design-workflow
description: Guide a board from schematic to fabrication files in the right order
tools: run.kicad_erc, design.update-pcb, design.board-outline, design.autoplace, design.autoroute, run.kicad_drc, run.bom, run.export-fab
---
Take the design through the stages in order. Finish and check a stage before the next one.

1. Schematic: run run.kicad_erc and fix errors; every part needs a footprint.
2. Board: draw the outline with design.board-outline and bring the schematic over with design.update-pcb.
3. Placement: run design.autoplace, then check connectors, mounting and clearances.
4. Routing: run design.autoroute (see the pcb-routing skill for the details).
5. Check: run run.kicad_drc until there are no errors.
6. Output: run run.bom and run.export-fab.
7. Report to the user what was done in each stage and what is left.

---
name: fab
description: Check the board and export the fabrication files
tools: run.kicad_drc, run.bom, run.export-fab, run.fab-package, run.export-3d
---
Prepare the board for manufacturing.

1. Run run.kicad_drc. If there are errors, stop and report them: do not export a board that fails the check.
2. Run run.bom to make sure the bill of materials is complete.
3. Run run.fab-package for the JLCPCB order. Go through its audit: a part without an LCSC code gets one (design.search-parts, then set-field LCSC), and a rotation offset is reported for the user to check in the preview.
4. Run run.export-fab when the user wants the plain gerbers, drill and positions, and run.export-3d (step) when the board goes into an enclosure.
5. Report which files were written and where, and any warnings.

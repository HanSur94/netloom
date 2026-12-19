---
name: route
description: Autoroute the board, then check it with the design rules check
arguments: nets
tools: design.autoroute, run.kicad_drc, model.list-items
---
Route the board and verify the result.

1. List the nets with model.list-items; if a nets argument is given, route only those nets.
2. Run design.autoroute.
3. Run run.kicad_drc on the routed board.
4. Report how many nets are routed, which ones are not, and any DRC violations.

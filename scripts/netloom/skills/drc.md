---
name: drc
description: Run the design rules check on the board and explain each violation
tools: run.kicad_drc, model.list-items
---
Run the board design rules check and explain the result. Do not edit anything.

1. Run run.kicad_drc.
2. Group the violations by kind (clearance, unconnected, track width, courtyard, edge clearance, ...).
3. For each group name the nets and references involved and where on the board it is.
4. Say how to fix each group and report to the user. A clean run is reported as clean.

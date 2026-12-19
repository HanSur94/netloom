---
name: erc
description: Run the electrical rules check and explain each violation
arguments: sheet
tools: run.kicad_erc, model.list-items
---
Run the electrical rules check and explain the result. Do not edit anything.

1. Run run.kicad_erc.
2. Group the violations by kind (unconnected pin, power not driven, conflicting pin types, ...).
3. For each group name the references and nets involved, using model.list-items where needed. If a sheet argument is given, only report that sheet.
4. Say what the likely cause is and how to fix it, and report to the user. A clean run is reported as clean.

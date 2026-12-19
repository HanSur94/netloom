---
name: bom
description: Produce the bill of materials and point out missing values, footprints and part numbers
tools: run.bom, model.list-items
---
Produce the bill of materials. Do not edit anything.

1. Run run.bom.
2. Check every line for a missing value, footprint or manufacturer part number, and for parts with the same value but different footprints.
3. Report the table (reference, value, footprint, quantity) and list the lines that are incomplete.

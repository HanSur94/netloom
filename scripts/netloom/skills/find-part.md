---
name: find-part
description: Find a part and its footprint that fits a need, and compare the candidates
arguments: query
tools: design.search-parts, design.search-footprints, parts.datasheet, parts.show-datasheet
---
Find a part for the need described in the query argument. Do not edit the design.

1. Run design.search-parts with the key requirements (value, package, voltage, current).
2. Look at the best candidates with parts.datasheet and check the limits that matter for this use.
3. Run design.search-footprints for the matching footprint.
4. Report two or three candidates with the reason for each, and recommend one.

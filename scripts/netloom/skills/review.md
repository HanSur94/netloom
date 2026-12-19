---
name: review
description: Review the open design and report problems and suggestions without changing anything
arguments: focus
tools: model.list-items, run.kicad_erc, run.kicad_drc, run.netlist, design.comments, doc.read
---
Review the design read-only. Do not edit anything.

1. List the parts and nets with model.list-items to understand what the design is.
2. Run run.kicad_erc, and run.kicad_drc if a board exists.
3. Read open design.comments; they may name known problems.
4. If a focus argument is given (for example power, connectors, layout), concentrate on it.
5. Report the findings ordered by severity: errors first, then risks, then suggestions. Name the reference or net each one concerns.

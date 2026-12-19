---
name: rebuild-pdf
description: Rebuild a schematic from a PDF page as a staged design and report what is uncertain
tools: design.read-example, design.rebuild-plan, plan.read, plan.update, design.rebuild-example, run.kicad_erc
---
Rebuild the schematic on one PDF page. Work in exactly this order.

1. Read the page with design.read-example. Use the page number given in the message as page. If the result is a missing_dependency error, report it to the user word for word (it names requirements-pdf.txt) and stop. If the page has no text layer and the image path is used, say in your answer that the result is low confidence.
2. Write the plan card with design.rebuild-plan. Keep it current with plan.read and plan.update.
3. Ask the user about unclear parts or nets instead of guessing. An unreadable part is asked about or left as a placeholder, never given an invented value.
4. Stage the design with design.rebuild-example.
5. Check it with run.kicad_erc.

End your final answer with these report sections, each under its own heading, and write 'none' where a section is empty.

## Placeholders

## Guessed values

## Unread nets

## ERC result

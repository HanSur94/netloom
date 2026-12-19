---
name: simulate
description: Run a SPICE simulation of the circuit and describe the result
arguments: analysis
tools: design.run-spice, run.netlist, model.list-items
---
Simulate the circuit and describe what the result shows. Do not edit the design.

1. Look at the parts with model.list-items and the netlist with run.netlist to pick meaningful probes (inputs, outputs, supply).
2. Run design.run-spice with the analysis given in the analysis argument (default: a transient or operating-point analysis that fits the circuit).
3. Report the key values and compare them with what the circuit should do. Point out anything that looks wrong.

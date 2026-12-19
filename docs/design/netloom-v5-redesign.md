# netloom v5 — redesign decisions & plan (2026-10-18, Hannes)

## Decisions (settled)

1. **Engine: hybrid.** Own fast in-memory sch/pcb model for interactive editing
   (drag = milliseconds); KiCad CLI remains the authority for DRC/ERC, BOM and
   fab output. *(Q1 defaulted to 1a — override if wrong.)*
2. **Layout: canvas-first.** The design fills the window; panels slide over it
   (ProtoFlow-style), no fixed 3-column workbench.
3. **Agent: in-process, seconds latency.** Small edits act freely; destructive
   ones (delete, rewire, fab/order, anything touching Edge.Cuts) gate first.
4. **Migration: new v5 shell**, port existing panes into it incrementally; old
   page stays working until parity, then swap the default.
5. **Derived artifacts track the design (hard rule).** Every manual/agent edit
   stamps the source and marks dependents stale (fab, BOM, DRC, sim, renders).
   Cheap artifacts (renders, BOM) auto-rebuild; expensive ones (fab export) stay
   one click but warn "board changed since last export". DRC gate stays: no fab
   export with open errors.

Interaction patterns (all four): direct manipulation on canvas with live
feedback; agent ghost previews (propose → one-click apply/undo); command palette
(Cmd-K, every tool keyboard-reachable); guided wizards for multi-step jobs
(fab, sim, parts).

## Architecture

- `scripts/netloom/sch_model.py` + `pcb_model.py`: load from KiCad files into an
  in-memory model, edit ops (place/move/rotate/delete symbols & wires; tracks/
  vias/zones-lite), dirty tracking, ghost diffs, write-back via temp +
  os.replace. Round-trip validated against kicad-cli (tests must prove a
  load→edit→save→load cycle keeps DRC results stable).
- Existing `kicad_*` CLIs stay the verify/fab authority (unchanged contracts).
  `pcb_edit.py` ops migrate onto the model; the CLI keeps working as a wrapper.
- `netloom.py` gains: `/v5` static serving, a model session per project, the
  ghost-preview pipeline (diff → overlay → apply/undo), and the freshness
  tracker (source mtime/digest → stale set). In-process agent loop (chat →
  tools → ghosts); heavy jobs (autoroute, big generation) still background.
- `scripts/netloom/v5/` static dir (page shell, js, css) — new surface, allowed to
  be a few files. The old single-file page stays untouched until swap.

## Milestones

- **M1** v5 shell skeleton: canvas-first layout, sliding panels, status bar,
  command palette scaffold, served at `/v5` alongside the old page.
- **M2** engine: sch/pcb models with edit ops + write-back + ghost diffs;
  tests for round-trip + ops.
- **M3** canvas editing on v5: PCB overlay (port G4b, now model-backed) + new
  schematic overlay (place/move/wire/label/delete, undo/redo).
- **M4** in-process agent: chat → tool calls → ghost previews; small edits
  auto-apply, destructive ones gate (existing gate mechanism).
- **M5** freshness layer + wizards (fab/sim/parts) + remaining panes ported +
  swap default to v5.

## Risks

- Model write-back fidelity (mitigate: round-trip tests vs kicad-cli on
  samples; .bak + undo ledger kept).
- v5 parity drag (mitigate: old page remains default until M5 explicitly swaps).
- In-process agent blocking the server (mitigate: all tool runs stay in
  background threads; the agent loop yields between tool calls).

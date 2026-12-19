import { describe, expect, it } from "vitest";
import { resolvePlace, type UiState } from "../src/app/agentPlace";

const ui = (over: Partial<UiState> = {}): UiState => ({
  view: "sch", files: { sch: "main.kicad_sch", pcb: "main.kicad_pcb" }, panes: {}, dialogs: {}, ...over,
});

describe("resolvePlace", () => {
  it("puts a sch place in the shown file on the canvas without navigation", () => {
    const t = resolvePlace({ tag: "sch", view: "sch", at: [10, 20], file: "main.kicad_sch" }, ui());
    expect(t).toMatchObject({ kind: "canvas", view: "sch", file: "main.kicad_sch", at: [10, 20], nav: null });
  });
  it("uses the ids when there is no point; no file in the place means the shown file", () => {
    const t = resolvePlace({ tag: "pcb", view: "pcb", ids: ["a", "b"] }, ui({ view: "pcb" }));
    expect(t).toMatchObject({ kind: "canvas", view: "pcb", ids: ["a", "b"], nav: null });
    expect((t as { at?: unknown }).at).toBeUndefined();
  });
  it("sends a place in another workspace to that view's tab; nav opens view, file and spot", () => {
    const t = resolvePlace({ tag: "pcb", view: "pcb", at: [1, 2], ids: ["t1"] }, ui());
    expect(t).toMatchObject({
      kind: "control", selector: "#views [data-view=pcb]",
      nav: { kind: "view", view: "pcb", file: "main.kicad_pcb", at: [1, 2], ids: ["t1"] },
    });
    expect(t.tag).toContain("PCB");
  });
  it("sends a place in another file of the same view to a control; the tag names the file", () => {
    const t = resolvePlace({ tag: "sch", view: "sch", at: [5, 6], file: "power.kicad_sch" }, ui());
    expect(t.kind).toBe("control");
    expect(t.tag).toContain("power.kicad_sch");
    expect(t).toMatchObject({ nav: { kind: "view", view: "sch", file: "power.kicad_sch", at: [5, 6] } });
  });
  it("counts a named file as off-screen when the view has none open", () => {
    expect(resolvePlace({ tag: "sch", view: "sch", file: "x.kicad_sch" }, ui({ files: {} })).kind).toBe("control");
  });
  it("resolves an open pane to the pane element", () => {
    const t = resolvePlace({ tag: "checks", pane: "checks" }, ui({ panes: { checks: "open" } }));
    expect(t).toMatchObject({ kind: "pane", nav: null });
  });
  it("resolves a folded or closed pane to the control that opens it", () => {
    for (const state of ["folded", "closed"] as const) {
      const t = resolvePlace({ tag: "checks", pane: "checks" }, ui({ panes: { checks: state } }));
      expect(t).toMatchObject({ kind: "control", nav: { kind: "pane", pane: "checks" } });
    }
    const t = resolvePlace({ tag: "parts", pane: "parts" }, ui());
    expect(t).toMatchObject({ kind: "control", selector: "#parts-btn", nav: { kind: "pane", pane: "parts" } });
  });
  it("resolves a closed dialog to its opener and an open one to itself", () => {
    const closed = resolvePlace({ tag: "board setup", pane: "board-setup" }, ui({ dialogs: { "board-setup": false } }));
    expect(closed).toMatchObject({ kind: "control", nav: { kind: "pane", pane: "board-setup" } });
    const open = resolvePlace({ tag: "board setup", pane: "board-setup" }, ui({ dialogs: { "board-setup": true } }));
    expect(open.kind).toBe("pane");
  });
  it("resolves the checks pane and opener for the shown workspace", () => {
    const open = resolvePlace({ tag: "checks", pane: "checks" }, ui({ view: "pcb", panes: { checks: "open" } }));
    expect(open).toMatchObject({ kind: "pane", selector: "[data-ws=pcb] aside.checks" });
    const closed = resolvePlace({ tag: "checks", pane: "checks" }, ui({ view: "pcb" }));
    expect(closed).toMatchObject({ kind: "control", selector: "[data-ws=pcb] [data-act=erc], [data-ws=pcb] [data-act=drc]" });
    expect(closed.kind === "control" && closed.selector).not.toContain("data-ws=sch");
  });
  it("puts a board spot on the 3D canvas while the 3D view is shown", () => {
    const t = resolvePlace({ tag: "pcb", view: "pcb", at: [3, 4] }, ui({ view: "3d" }), "moving R1");
    expect(t).toMatchObject({ kind: "canvas", view: "3d", at: [3, 4], nav: null, tag: "moving R1" });
    // no point to project: still the PCB tab
    expect(resolvePlace({ tag: "pcb", view: "pcb", ids: ["a"] }, ui({ view: "3d" })).kind).toBe("control");
    // schematic places are not on the board
    expect(resolvePlace({ tag: "sch", view: "sch", at: [1, 1] }, ui({ view: "3d" })).kind).toBe("control");
  });
  it("names what the agent does from the activity label, with where for off-screen places", () => {
    const sch = ui();
    expect(resolvePlace({ tag: "pcb", view: "pcb", at: [1, 2] }, sch, "moving R1").tag).toBe("moving R1: PCB main.kicad_pcb");
    expect(resolvePlace({ tag: "checks", pane: "checks" }, sch, "running ERC").tag).toBe("running ERC: Checks (ERC/DRC)");
    expect(resolvePlace({ tag: "checks", pane: "checks" }, ui({ panes: { checks: "open" } }), "running ERC").tag).toBe("running ERC: Checks (ERC/DRC)");
    expect(resolvePlace({ tag: "sch", view: "sch", at: [1, 2] }, sch, "placing R9").tag).toBe("placing R9");
  });
  it("keeps the position for keep, for no place and for unknown panes", () => {
    expect(resolvePlace({ tag: "doc", keep: true }, ui())).toEqual({ kind: "keep", tag: "doc" });
    expect(resolvePlace(undefined, ui(), "reading")).toEqual({ kind: "keep", tag: "reading" });
    expect(resolvePlace({ tag: "x", pane: "nonsense" }, ui()).kind).toBe("keep");
  });
});

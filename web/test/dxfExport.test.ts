import { describe, expect, it, vi } from "vitest";
import { DXF_LAYER_GROUPS, dxfDefaults, dxfResultLine, submitDxf, toggleLayer } from "../src/app/dxfExport";

describe("DXF dialog defaults", () => {
  it("only Edge.Cuts, one file, no drill holes", () => {
    expect(dxfDefaults()).toEqual({ layers: ["Edge.Cuts"], per_layer: false, drill_holes: false });
  });
  it("offers outline, copper, silkscreen, mask and user layers", () => {
    const all = DXF_LAYER_GROUPS.flatMap((g) => g.layers);
    for (const l of ["Edge.Cuts", "F.Cu", "B.Cu", "F.SilkS", "B.SilkS", "F.Mask", "B.Mask", "Dwgs.User", "Cmts.User"]) expect(all).toContain(l);
  });
  it("hands out a fresh object each time", () => {
    dxfDefaults().layers.push("F.Cu");
    expect(dxfDefaults().layers).toEqual(["Edge.Cuts"]);
  });
});

describe("DXF dialog owns the keys", () => {
  it("shell.ts counts the open DXF dialog in dialogOpen() and in the editor-key guard", async () => {
    const { readFileSync } = await import("node:fs");
    const src = readFileSync(new URL("../src/app/shell.ts", import.meta.url), "utf8");
    const dialogOpen = src.slice(src.indexOf("private dialogOpen()"), src.indexOf("private focusFind()"));
    expect(dialogOpen).toContain("this.dxfDialog.isOpen");
    expect(src).toContain("this.fabQuote.isOpen || this.dxfDialog.isOpen) return; // these dialogs own their keys");
  });
});

describe("DXF result line", () => {
  it("names the file for one layer or one file", () => {
    expect(dxfResultLine("rc_led", { layers: ["Edge.Cuts"], per_layer: true })).toBe("Downloads rc_led.dxf");
    expect(dxfResultLine("rc_led", { layers: ["Edge.Cuts", "F.Cu"], per_layer: false })).toBe("Downloads rc_led.dxf");
  });
  it("names the zip for several layers, one per layer", () => {
    expect(dxfResultLine("rc_led", { layers: ["Edge.Cuts", "F.Cu", "B.Cu"], per_layer: true })).toBe("Downloads rc_led-dxf.zip (3 files, one per layer)");
  });
  it("is empty without a layer", () => {
    expect(dxfResultLine("rc_led", { layers: [], per_layer: false })).toBe("");
  });
});

describe("toggleLayer", () => {
  it("adds and removes without mutating", () => {
    const a = ["Edge.Cuts"];
    expect(toggleLayer(a, "F.Cu", true)).toEqual(["Edge.Cuts", "F.Cu"]);
    expect(toggleLayer(a, "Edge.Cuts", false)).toEqual([]);
    expect(a).toEqual(["Edge.Cuts"]);
  });
});

describe("DXF confirm", () => {
  it("starts the dxf export with the chosen options", () => {
    const start = vi.fn();
    expect(submitDxf("rc_led.kicad_pcb", { layers: ["Edge.Cuts", "F.Cu"], per_layer: true, drill_holes: true }, start)).toBe(true);
    expect(start).toHaveBeenCalledWith("rc_led.kicad_pcb", "dxf", { layers: ["Edge.Cuts", "F.Cu"], per_layer: true, drill_holes: true });
  });
  it("is impossible without a layer", () => {
    const start = vi.fn();
    expect(submitDxf("x.kicad_pcb", { layers: [], per_layer: false, drill_holes: false }, start)).toBe(false);
    expect(start).not.toHaveBeenCalled();
  });
});

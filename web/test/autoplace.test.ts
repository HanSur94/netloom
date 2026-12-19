import { describe, expect, it } from "vitest";
import { AUTOPLACE_DEFAULTS, AutoplacePopover, autoplaceBody, autoplaceSummary } from "../src/app/autoplace";

describe("autoplace options", () => {
  it("sends nothing for the defaults, so the server's own defaults apply", () => {
    expect(autoplaceBody(AUTOPLACE_DEFAULTS, ["R1"])).toEqual({ body: {} });
  });

  it("sends exactly the options that were changed", () => {
    expect(autoplaceBody({ side: "both", effort: 4, spacing: "0.8", decoupling: false, connectors: false, onlySelected: true }, ["R1", "C2"])).toEqual({
      body: { side: "both", effort: 4, spacing: 0.8, decoupling: false, connectors: false, only: ["R1", "C2"] },
    });
  });

  it("refuses a bad effort or spacing and an empty selection before any request", () => {
    expect(autoplaceBody({ ...AUTOPLACE_DEFAULTS, effort: 0 }, [])).toEqual({ error: "effort must be 1 to 12" });
    expect(autoplaceBody({ ...AUTOPLACE_DEFAULTS, effort: NaN }, [])).toEqual({ error: "effort must be 1 to 12" });
    expect(autoplaceBody({ ...AUTOPLACE_DEFAULTS, spacing: "abc" }, [])).toEqual({ error: "spacing must be 0 to 20 mm" });
    expect(autoplaceBody({ ...AUTOPLACE_DEFAULTS, onlySelected: true }, [])).toEqual({ error: "select the parts to place first" });
  });

  it("sums a run up: placed, edge, decoupling, locked, left over", () => {
    expect(autoplaceSummary({ ok: true, applied: false, placed: [], note: "every part is already inside the outline" })).toEqual(["every part is already inside the outline"]);
    expect(autoplaceSummary({
      ok: true, applied: true, placed: [{ ref: "U1", at: [1, 2], rot: 0 }],
      connectors: [{ ref: "J1", edge: "left" }],
      decoupled: [{ cap: "C1", ic: "U1", pin: "8", gap_mm: 1.25 }],
      decoupling_far: ["C4"], skipped_locked: ["K1"], not_placed: ["U2"], suggested_size: [40, 30],
    })).toEqual([
      "1 part placed",
      "on the edge: J1 (left)",
      "at their IC pin: C1 → U1.8 (1.25 mm)",
      "further than 3 mm from their pin: C4",
      "locked, left where they are: K1",
      "no room for: U2",
    ]);
  });

  it("sends by_sections only when it differs from the board default", () => {
    const on = { ...AUTOPLACE_DEFAULTS, bySections: true };
    const off = { ...AUTOPLACE_DEFAULTS, bySections: false };
    expect(autoplaceBody(on, [], false)).toEqual({ body: { by_sections: true } });
    expect(autoplaceBody(off, [], true)).toEqual({ body: { by_sections: false } });
    expect(autoplaceBody(on, [], true)).toEqual({ body: {} });
    expect(autoplaceBody(off, [], false)).toEqual({ body: {} });
    expect(autoplaceBody(AUTOPLACE_DEFAULTS, [], true)).toEqual({ body: {} });
  });

  it("names the sections that fell back to the whole board, and only then", () => {
    const base = { ok: true, applied: true, placed: [{ ref: "U1", at: [1, 2] as [number, number], rot: 0 }] };
    expect(autoplaceSummary({ ...base, sections_failed: ["Power", "Sensors"] })).toEqual([
      "1 part placed",
      "whole board, did not fit their strip: Power, Sensors",
    ]);
    expect(autoplaceSummary({ ...base, sections_failed: [] })).toEqual(["1 part placed"]);
    expect(autoplaceSummary(base)).toEqual(["1 part placed"]);
  });
});

describe("autoplace popover By sections", () => {
  // The suite runs without a DOM: a bare element that records what the popover writes.
  const open = (count: number) => {
    const el = {
      innerHTML: "", hidden: true,
      classList: { add() {} }, setAttribute() {}, addEventListener() {},
      querySelector: () => ({ focus() {}, value: "" }),
    };
    const pop = new AutoplacePopover(el as unknown as HTMLElement, {
      file: () => "a.kicad_pcb", selectedRefs: () => [], adopt() {}, sectionCount: () => count,
    });
    pop.open();
    return el.innerHTML;
  };

  it("is checked when the board has sections, and says how many", () => {
    const html = open(3);
    expect(html).toContain("By sections");
    expect(html).toMatch(/data-opt="bySections" checked> By sections/);
    expect(html).toContain("(3 in the schematic)");
  });

  it("is unchecked when the board has none", () => {
    const html = open(0);
    expect(html).toMatch(/data-opt="bySections"> By sections/);
    expect(html).toContain("(none in the schematic)");
  });
});

import { describe, expect, it } from "vitest";
import { netRowLabel, netSections, type OutlineNet } from "../src/app/netGroups";

const n = (name: string, group: OutlineNet["group"], extra: Partial<OutlineNet> = {}): OutlineNet => ({ name, pins: null, group, cls: null, drc: 0, ...extra });

describe("netSections", () => {
  it("orders Power, Ground, Signal, keeps the outline order inside, and drops empty sections", () => {
    const s = netSections([n("LED_A", "signal"), n("GND", "ground"), n("+3V3", "power"), n("B", "signal")]);
    expect(s.map((x) => [x.title, x.nets.map((m) => m.name)])).toEqual([
      ["Power", ["+3V3"]],
      ["Ground", ["GND"]],
      ["Signal", ["LED_A", "B"]],
    ]);
    expect(netSections([n("GND", "ground")]).map((x) => x.title)).toEqual(["Ground"]);
  });

  it("gives no sections for no nets", () => {
    expect(netSections([])).toEqual([]);
  });
});

describe("netRowLabel", () => {
  it("names the class and the DRC error count", () => {
    expect(netRowLabel(n("USB_D+", "signal", { cls: "USB_90R", drc: 2 }))).toBe("USB_D+ · class USB_90R · 2 DRC errors");
    expect(netRowLabel(n("A", "signal", { drc: 1 }))).toBe("A · 1 DRC error");
    expect(netRowLabel(n("GND", "ground"))).toBe("GND");
  });
});

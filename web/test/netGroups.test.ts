import { describe, expect, it } from "vitest";
import { boardNetGroup, classForNet, globMatch, isGroundName, schematicNetGroup } from "../src/app/netGroups";

describe("ground by name", () => {
  it("is case-insensitive over the known names", () => {
    for (const n of ["GND", "gnd", "AGND", "DGND", "PGND", "GNDA", "GNDD", "VSS", "0V", "Earth", "/GND"]) expect(isGroundName(n), n).toBe(true);
  });
  it("matches the whole name only", () => {
    for (const n of ["GND_SENSE", "LED_A", "+3V3", ""]) expect(isGroundName(n), n).toBe(false);
  });
});

describe("board net group, by name", () => {
  it("calls supply names Power", () => {
    for (const n of ["+3V3", "VCC", "VCC_3V3", "VDD", "VBUS", "VIN", "VBAT1"]) expect(boardNetGroup(n), n).toBe("power");
  });
  it("calls ground names Ground and the rest Signal", () => {
    expect(boardNetGroup("AGND")).toBe("ground");
    expect(boardNetGroup("LED_A")).toBe("signal");
  });
});

describe("schematic net group, by power symbol", () => {
  it("is Power when a power symbol touches a non-ground net", () => {
    expect(schematicNetGroup("+3V3", [{ ref: "#PWR01" }, { ref: "R1" }])).toBe("power");
    expect(schematicNetGroup("RAIL", [{ ref: "U1", power: true }])).toBe("power");
  });
  it("is Ground when a power symbol touches a ground name", () => {
    expect(schematicNetGroup("GND", [{ ref: "#PWR02" }])).toBe("ground");
  });
  it("is Ground by name even without a power symbol (label-only nets)", () => {
    expect(schematicNetGroup("AGND", [{ ref: "U1" }])).toBe("ground");
    expect(schematicNetGroup("/VSS", [{ ref: "R1" }])).toBe("ground");
  });
  it("is Signal with only ordinary pins, even when named VCC", () => {
    expect(schematicNetGroup("VCC", [{ ref: "R1" }, { ref: "U1" }])).toBe("signal");
    expect(schematicNetGroup("LED_A", [{ ref: "D1" }])).toBe("signal");
  });
  it("ignores a PWR_FLAG", () => {
    expect(schematicNetGroup("LED_A", [{ ref: "#FLG01" }])).toBe("signal");
  });
});

describe("glob matching", () => {
  it("supports * and ? over the whole name, case-sensitively", () => {
    expect(globMatch("VBUS*", "VBUS_IN")).toBe(true);
    expect(globMatch("+?V", "+5V")).toBe(true);
    expect(globMatch("GND", "AGND")).toBe(false);
    expect(globMatch("gnd", "GND")).toBe(false);
    expect(globMatch("A.C", "ABC")).toBe(false);
    expect(globMatch("A.C", "A.C")).toBe(true);
  });
  it("takes the first matching pattern in pattern order, not class-list order", () => {
    const patterns = [
      { pattern: "+*", netclass: "Power" },
      { pattern: "LED*", netclass: "HighSpeed" },
      { pattern: "*_A", netclass: "Power" },
    ];
    expect(classForNet(patterns, "LED_A")).toBe("HighSpeed");
    expect(classForNet(patterns, "+3V3")).toBe("Power");
    expect(classForNet(patterns, "X_A")).toBe("Power");
    expect(classForNet(patterns, "GND")).toBeNull();
    expect(classForNet([{ pattern: "*", netclass: "Default" }], "X")).toBeNull();
  });
});

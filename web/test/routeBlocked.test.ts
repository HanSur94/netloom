import { describe, expect, it } from "vitest";
import { blockedText } from "../src/pcb/walk";

describe("a rule stops the track", () => {
  it("names the distance, the other net and what the rule needs", () => {
    expect(blockedText(0.09, 0.127, "DIS")).toBe("Blocked: 0.09 mm to DIS, needs 0.127 mm");
  });
  it("speaks of copper when the blocker has no net or is not a track or via", () => {
    expect(blockedText(0.1, 0.2, "")).toBe("Blocked: 0.1 mm to copper without a net, needs 0.2 mm");
    expect(blockedText(0.1, 0.2)).toBe("Blocked: 0.1 mm to other copper, needs 0.2 mm");
  });
  it("says touches when the track would overlap", () => {
    expect(blockedText(-0.05, 0.2, "GND")).toBe("Blocked: touches GND, needs 0.2 mm");
  });
});

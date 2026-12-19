import { describe, expect, it } from "vitest";
import { clampHeight, tabLabel } from "../src/app/bottomPanel";

describe("bottom panel", () => {
  it("names a status bar button with its count, and without one when there is nothing", () => {
    expect(tabLabel("checks", 0)).toBe("Checks");
    expect(tabLabel("checks", 2)).toBe("Checks 2");
    expect(tabLabel("log", 12)).toBe("Log 12");
    expect(tabLabel("activity", 1)).toBe("Activity 1");
  });

  it("keeps the height between a readable minimum and 60 % of the stage", () => {
    expect(clampHeight(232, 800)).toBe(232);
    expect(clampHeight(20, 800)).toBe(120);
    expect(clampHeight(900, 800)).toBe(480);
    expect(clampHeight(300, 150)).toBe(120); // a tiny window: the minimum wins
    expect(clampHeight(Number.NaN, 800)).toBe(232);
  });
});

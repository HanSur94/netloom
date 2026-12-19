import { describe, expect, it } from "vitest";
import { clampWidth, keyWidth, keyWidthIn, maxWidth, parseStoredWidth } from "../src/app/paneResize";

describe("pane resize", () => {
  it("limits the width to 180px and 45% of the window", () => {
    expect(maxWidth(1000)).toBe(450);
    expect(clampWidth(100, 1000)).toBe(180);
    expect(clampWidth(300, 1000)).toBe(300);
    expect(clampWidth(900, 1000)).toBe(450);
  });
  it("never lets a tiny window push the maximum under the minimum", () => {
    expect(clampWidth(300, 200)).toBe(180);
  });
  it("reads a stored width: missing or invalid falls back, out of range is clamped", () => {
    expect(parseStoredWidth(null, 1000)).toBeNull();
    expect(parseStoredWidth("", 1000)).toBeNull();
    expect(parseStoredWidth("abc", 1000)).toBeNull();
    expect(parseStoredWidth("NaN", 1000)).toBeNull();
    expect(parseStoredWidth("Infinity", 1000)).toBeNull();
    expect(parseStoredWidth("320", 1000)).toBe(320);
    expect(parseStoredWidth("5", 1000)).toBe(180);
    expect(parseStoredWidth("9999", 1000)).toBe(450);
  });
  it("steps 16px, 64px with shift, Home resets, other keys do nothing", () => {
    expect(keyWidth("ArrowRight", false, 236, 1000)).toBe(252);
    expect(keyWidth("ArrowLeft", false, 236, 1000)).toBe(220);
    expect(keyWidth("ArrowRight", true, 236, 1000)).toBe(300);
    expect(keyWidth("ArrowLeft", true, 200, 1000)).toBe(180);
    expect(keyWidth("ArrowRight", true, 440, 1000)).toBe(450);
    expect(keyWidth("Home", false, 400, 1000)).toBe(248);
    expect(keyWidth("a", false, 400, 1000)).toBeNull();
  });
  it("a pane at the right widens with Left and stays within its own limits", () => {
    expect(keyWidthIn("ArrowLeft", false, 336, 336, 240, 684, true)).toBe(352);
    expect(keyWidthIn("ArrowRight", true, 336, 336, 240, 684, true)).toBe(272);
    expect(keyWidthIn("ArrowRight", true, 260, 336, 240, 684, true)).toBe(240);
    expect(keyWidthIn("ArrowLeft", true, 660, 336, 240, 684, true)).toBe(684);
    expect(keyWidthIn("Home", false, 500, 300, 240, 684, true)).toBe(300);
    expect(keyWidthIn("x", false, 500, 300, 240, 684, true)).toBeNull();
  });
});

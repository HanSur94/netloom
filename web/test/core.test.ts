import { describe, expect, it } from "vitest";
import { arcCircle, distSeg } from "../src/core/geom";
import { displayText, textBox } from "../src/core/text";
import { Viewport } from "../src/core/viewport";

describe("Viewport", () => {
  it("round-trips screen and world coordinates", () => {
    const vp = new Viewport();
    vp.scale = 7.5;
    vp.ox = 120;
    vp.oy = -40;
    const w = vp.toWorld(310, 222);
    expect(vp.toScreen(w)).toEqual([310, 222]);
  });

  it("keeps the point under the cursor fixed when zooming", () => {
    const vp = new Viewport();
    const before = vp.toWorld(200, 150);
    vp.zoomAt(200, 150, 3.3);
    const after = vp.toWorld(200, 150);
    expect(after[0]).toBeCloseTo(before[0], 9);
    expect(after[1]).toBeCloseTo(before[1], 9);
  });

  it("refuses to fit into a canvas without size, then fits and centres", () => {
    const vp = new Viewport();
    expect(vp.fit([0, 0, 100, 50], 0, 0)).toBe(false);
    expect(vp.fitted).toBe(false);
    expect(vp.fit([0, 0, 100, 50], 1000, 600, 0)).toBe(true);
    expect(vp.scale).toBe(10);
    expect(vp.toScreen([50, 25])).toEqual([500, 300]);
  });
});

describe("text boxes", () => {
  it("anchors horizontal text by justification", () => {
    expect(textBox([10, 10], 0, "left", "bottom", 4, 1)).toEqual([10, 9, 14, 10]);
    expect(textBox([10, 10], 0, "right", "top", 4, 1)).toEqual([6, 10, 10, 11]);
    expect(textBox([10, 10], 0, "center", "center", 4, 2)).toEqual([8, 9, 12, 11]);
  });

  it("vertical text reads upward from a left-justified anchor", () => {
    // reading direction is -y, glyph 'down' is +x
    expect(textBox([10, 10], 90, "left", "bottom", 4, 1)).toEqual([9, 6, 10, 10]);
  });

  it("strips KiCad markup", () => {
    expect(displayText("~{RESET}")).toBe("RESET");
    expect(displayText("V_{CC}")).toBe("VCC");
  });
});

describe("geometry", () => {
  it("measures distance to a segment", () => {
    expect(distSeg([5, 3], [0, 0], [10, 0])).toBe(3);
    expect(distSeg([-4, 3], [0, 0], [10, 0])).toBe(5);
  });

  it("finds the arc circle and its sweep direction", () => {
    // upper half circle (Y down): start right, through top, end left
    const a = arcCircle([1, 0], [0, -1], [-1, 0])!;
    expect(a.c[0]).toBeCloseTo(0);
    expect(a.c[1]).toBeCloseTo(0);
    expect(a.r).toBeCloseTo(1);
    expect(a.ccw).toBe(true); // visually counter-clockwise through the top
    expect(arcCircle([0, 0], [1, 1], [2, 2])).toBeNull();
  });
});

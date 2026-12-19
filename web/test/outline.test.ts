import { describe, expect, it } from "vitest";
import { BOARD_SIZES, arcPath, parsePoints, planSummary, presetBody, previewSvg } from "../src/app/outlineDialog";
import type { OutlinePlan } from "../src/api/types";

const plan: OutlinePlan = {
  layer: "OUTLINE", unit: "mm", width_mm: 40, height_mm: 30, loops: 3,
  graphics: [
    { kind: "line", points: [[0, 0], [40, 0]] },
    { kind: "arc", points: [[40, 25], [38.5355, 28.5355], [35, 30]] },
    { kind: "circle", points: [[20, 15], [22, 15]] },
  ],
  holes: [{ at: [4, 4], diameter: 3.2 }],
  skipped: { TEXT: 2 },
};

describe("outline dialog", () => {
  it("reads polygon points, one pair per line, and says what is wrong", () => {
    expect(parsePoints("0, 0\n30 0\n15,20")).toEqual([[0, 0], [30, 0], [15, 20]]);
    expect(parsePoints("0,0; 30,0; 15,20")).toHaveLength(3);
    expect(parsePoints("0,0\n30,0")).toBe("a polygon needs 3 or more points");
    expect(parsePoints("0,0\nx,1\n2,2")).toContain("is not an x, y pair");
    expect(parsePoints("0,0,1\n1,1\n2,2")).toContain("is not an x, y pair");
  });

  it("builds a preset request with exactly the fields of the shape", () => {
    expect(presetBody("rect", { width: "50", height: "30", corner_radius: "9" })).toEqual({ body: { shape: "rect", width: 50, height: 30 } });
    expect(presetBody("rounded", { width: "50", height: "30", corner_radius: "2.5" })).toEqual({ body: { shape: "rounded", width: 50, height: 30, corner_radius: 2.5 } });
    expect(presetBody("circle", { diameter: "40" })).toEqual({ body: { shape: "circle", diameter: 40 } });
    expect(presetBody("polygon", { points: "0,0\n30,0\n15,20" })).toEqual({ body: { shape: "polygon", points: [[0, 0], [30, 0], [15, 20]] } });
  });

  it("refuses empty, zero and non-numeric dimensions before any request", () => {
    expect(presetBody("rect", { width: "", height: "30" })).toEqual({ error: "Width must be a number above 0" });
    expect(presetBody("rect", { width: "50", height: "0" })).toEqual({ error: "Height must be a number above 0" });
    expect(presetBody("circle", { diameter: "abc" })).toEqual({ error: "Diameter must be a number above 0" });
    expect(presetBody("polygon", { points: "1,1" })).toEqual({ error: "a polygon needs 3 or more points" });
  });

  it("offers the board sizes in order, only 100 x 100 carries the JLCPCB note", () => {
    expect(BOARD_SIZES.map((z) => [z.width, z.height])).toEqual([[50, 50], [80, 80], [100, 100], [100, 160]]);
    expect(BOARD_SIZES.filter((z) => z.note).map((z) => z.id)).toEqual(["100x100"]);
  });

  it("draws arcs through their mid point on the right side", () => {
    // quarter circle round (35, 25), clockwise on screen from the right to the bottom
    expect(arcPath([40, 25], [38.5355, 28.5355], [35, 30])).toBe("M40 25A5 5 0 0 1 35 30");
    // the same ends through the far side: the long way round, the other direction
    expect(arcPath([40, 25], [31.4645, 21.4645], [35, 30])).toBe("M40 25A5 5 0 1 0 35 30");
    expect(arcPath([0, 0], [1, 0], [2, 0])).toBe("M0 0L2 0");
  });

  it("previews every graphic, the hole candidates dashed, and sums the plan up", () => {
    const svg = previewSvg(plan);
    expect(svg.match(/<path /g)).toHaveLength(2);
    expect(svg).toContain('<circle cx="20" cy="15" r="2"/>');
    expect(svg).toContain('class="hole" cx="4" cy="4" r="1.6"');
    expect(planSummary(plan)).toBe("40 × 30 mm, 3 loops, 1 mounting-hole candidate, not imported: 2 TEXT");
    expect(planSummary({ ...plan, unit: "in", loops: 1, holes: [], skipped: {} })).toBe("40 × 30 mm, 1 loop, 0 mounting-hole candidates, file unit in");
  });
});

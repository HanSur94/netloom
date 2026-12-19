// ShapeTool payloads: what the UI commits is what the server validates.
import { describe, expect, it } from "vitest";
import { previewShape, shapeOp } from "../src/pcb/shapes";

describe("shapeOp", () => {
  it("builds add-graphic payloads with per-kind width", () => {
    expect(shapeOp("line", [[0, 0], [5, 0]], "F.SilkS"))
      .toMatchObject({ op: "add-graphic", kind: "line", layer: "F.SilkS", width: 0.1 });
    expect(shapeOp("rect", [[0, 0], [5, 3]], "Edge.Cuts").width).toBe(0.15);
    expect(shapeOp("arc", [[0, 0], [1, 1], [2, 0]], "F.SilkS").points).toHaveLength(3);
  });

  it("rejects too few points and empty text", () => {
    expect(() => shapeOp("arc", [[0, 0], [1, 1]], "F.SilkS")).toThrow(/arc needs 3/);
    expect(() => shapeOp("poly", [[0, 0], [1, 1]], "F.SilkS")).toThrow(/poly needs 3/);
    expect(() => shapeOp("text", [[1, 2]], "F.SilkS", "  ")).toThrow(/empty/);
  });

  it("builds zone and keep-out payloads: net required, keep-out net-less", () => {
    const poly: [number, number][] = [[0, 0], [5, 0], [5, 4]];
    expect(shapeOp("zone", poly, "F.Cu", "", "GND"))
      .toMatchObject({ op: "add-zone", net: "GND", layers: ["F.Cu"] });
    expect(() => shapeOp("zone", poly, "F.Cu", "", "")).toThrow(/pick a net/);
    const ko = shapeOp("keepout", poly, "F.Cu");
    expect(ko).toMatchObject({ op: "add-zone", layers: ["F.Cu", "B.Cu"] });
    const six = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"];
    expect(shapeOp("keepout", poly, "In2.Cu", "", "", six).layers).toEqual(six);
    const eight = [...six.slice(0, 5), "In5.Cu", "In6.Cu", "B.Cu"];
    expect(shapeOp("keepout", poly, "In6.Cu", "", "", eight).layers).toEqual(eight);
    expect(ko.keepout).toMatchObject({ tracks: true, vias: true, copperpour: true });
    expect(() => shapeOp("keepout", [[0, 0], [1, 1]], "F.Cu")).toThrow(/3\+ points/);
  });

  it("builds add-text at the clicked point", () => {
    expect(shapeOp("text", [[1, 2]], "F.SilkS", "REV A"))
      .toMatchObject({ op: "add-text", text: "REV A", at: [1, 2], layer: "F.SilkS" });
  });
});

describe("previewShape", () => {
  it("rect rubber-bands to a closed 4-corner box", () => {
    const p = previewShape("rect", [[0, 0]], [5, 3])!;
    expect(p.closed).toBe(true);
    expect(p.pts).toEqual([[0, 0], [5, 0], [5, 3], [0, 3]]);
  });

  it("circle previews centre and radius while dragging", () => {
    const p = previewShape("circle", [[10, 10]], [13, 14])!;
    expect(p.circle!.r).toBeCloseTo(5);
    expect(p.circle!.c).toEqual([10, 10]);
  });

  it("arc samples the circumcircle through the three clicks", () => {
    const p = previewShape("arc", [[0, 0], [1, 1]], [2, 0])!;
    expect(p.pts.length).toBeGreaterThan(10);
    expect(p.closed).toBe(false);
  });

  it("poly follows the cursor and never closes early", () => {
    expect(previewShape("poly", [[0, 0], [1, 0]], [2, 2])!.pts).toEqual([[0, 0], [1, 0], [2, 2]]);
    expect(previewShape("poly", [[0, 0]], [1, 0])!.closed).toBe(false);
  });

  it("text has no rubber band", () => {
    expect(previewShape("text", [[0, 0]], [1, 1])).toBeNull();
  });
});

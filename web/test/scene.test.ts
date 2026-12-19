import { describe, expect, it } from "vitest";
import type { LabelItem, SchDocument, SymbolItem } from "../src/api/types";
import type { Measurer } from "../src/core/text";
import { labelShape, SchScene } from "../src/sch/scene";
import { normalizeSchematic } from "../src/api/client";

// 0.6 mm per character per mm of text height: deterministic widths
const measurer: Measurer = { width: (t, size) => t.length * 0.6 * size };

function resistor(): SymbolItem {
  return {
    uuid: "r1", lib_id: "Device:R", ref: "R1", value: "1k", unit: 1, at: [50, 50], rot: 0,
    mirror: null, matrix: [1, 0, 0, 1], power: false, dnp: false, in_bom: true, on_board: true,
    missing: false,
    graphics: [{ t: "rect", a: [49, 47.46], b: [51, 52.54], w: 0.254, fill: "none" }],
    pins: [
      { number: "1", name: "", type: "passive", shape: "line", at: [50, 46.19], end: [50, 47.46], hidden: false, net: 0 },
      { number: "2", name: "", type: "passive", shape: "line", at: [50, 53.81], end: [50, 52.54], hidden: false, net: 1 },
    ],
    pin_texts: [],
    fields: [
      { name: "Reference", text: "R1", at: [52, 49], angle: 0, size: 1.27, jh: "left", jv: "center", hidden: false, bold: false, italic: false },
    ],
    bbox: [49, 46.19, 51, 53.81],
  };
}

function doc(): SchDocument {
  return {
    version: 1, file: "t.kicad_sch", rev: "x", uuid: "u", paper: { size: "A4", w: 297, h: 210, portrait: false }, title_block: {},
    bbox: [0, 0, 100, 100],
    symbols: [resistor()],
    wires: [{ uuid: "w1", kind: "wire", pts: [[50, 46.19], [50, 40]], w: 0.15, net: 0 }],
    junctions: [],
    no_connects: [],
    labels: [{ uuid: "l1", kind: "local", text: "VIN", at: [50, 40], spin: 0, angle: 0, jh: "left", shape: "", size: 1.27, net: 0 }],
    texts: [],
    graphics: [],
    images: [],
    sheets: [],
    nets: [
      { id: 0, name: "/VIN", pins: [["R1", "1"]], items: ["w1", "l1"] },
      { id: 1, name: "unconnected-(R1-Pad2)", pins: [["R1", "2"]], items: [] },
    ],
  };
}

describe("legacy schematic responses", () => {
  it("defaults fields added after older servers", () => {
    const legacy = doc() as unknown as Record<string, unknown>;
    delete legacy.images;
    delete legacy.title_block;
    delete (legacy.paper as Record<string, unknown>).portrait;
    const normalized = normalizeSchematic(legacy as unknown as SchDocument);
    expect(normalized.images).toEqual([]);
    expect(normalized.title_block).toEqual({});
    expect(normalized.paper.portrait).toBe(false);
    expect(() => new SchScene(normalized, measurer)).not.toThrow();
  });
});

describe("SchScene.itemsInPolygon", () => {
  const scene = new SchScene(doc(), measurer);
  const around = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];

  it("picks items whose bounding-box centre is inside the polygon", () => {
    // the symbol centre (~51, 50) and the wire centre (50, 43.1) are inside; the label (centre y 39.4) is not
    expect(scene.itemsInPolygon(around(45, 42, 55, 56)).sort()).toEqual(["r1", "w1"]);
  });

  it("rejects an item the polygon only crosses", () => {
    // the symbol box (49..53.5, with its reference field) is cut at x 52, but its centre (51.25) is outside
    expect(scene.itemsInPolygon(around(52, 45, 60, 55))).toEqual([]);
  });

  it("picks nothing from a polyline of fewer than 3 points", () => {
    expect(scene.itemsInPolygon([[0, 0], [100, 100]])).toEqual([]);
  });
});

describe("SchScene.hit", () => {
  const scene = new SchScene(doc(), measurer);

  it("prefers a pin over the wire that ends on it", () => {
    const hit = scene.hit([50, 46.3], 0.5)!;
    expect(hit.kind).toBe("pin");
    expect(hit.pin).toBe(0);
    expect(hit.net).toBe(0);
  });

  it("hits the wire along its length and reports its net", () => {
    const hit = scene.hit([50.1, 43], 0.3)!;
    expect(hit).toMatchObject({ kind: "wire", uuid: "w1", net: 0 });
  });

  it("selects the symbol from its body or its reference text", () => {
    expect(scene.hit([50, 50], 0.2)).toMatchObject({ kind: "symbol", uuid: "r1" });
    expect(scene.hit([52.5, 49], 0.2)).toMatchObject({ kind: "symbol", uuid: "r1" });
  });

  it("hits a label by its text box", () => {
    expect(scene.hit([51, 39.4], 0.1)).toMatchObject({ kind: "label", uuid: "l1", net: 0 });
  });

  it("misses empty space", () => {
    expect(scene.hit([10, 10], 0.5)).toBeNull();
  });

  it("includes visible fields in the symbol box and the scene bounds", () => {
    const box = scene.symbolBoxes.get("r1")!;
    expect(box[2]).toBeGreaterThan(53); // "R1" text extends right of the body
    expect(scene.bounds[1]).toBeLessThanOrEqual(39); // label text above the wire end
  });
});

describe("labelShape", () => {
  const base: LabelItem = { uuid: "g", kind: "global", text: "SDA", at: [10, 10], spin: 0, angle: 0, jh: "left", shape: "input", size: 1, net: null };

  it("puts an input global label's tip on its anchor", () => {
    const s = labelShape(base, measurer);
    expect(s.outline![0]).toEqual([10, 10]);
    expect(s.box[0]).toBe(10);
    expect(s.box[2]).toBeGreaterThan(10 + 1.8); // text width 1.8 plus padding
  });

  it("mirrors a label spun 180 degrees to grow leftwards", () => {
    const s = labelShape({ ...base, spin: 180, jh: "right" }, measurer);
    expect(s.box[2]).toBe(10);
    expect(s.box[0]).toBeLessThan(10 - 1.8);
  });
});

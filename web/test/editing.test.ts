import { describe, expect, it } from "vitest";
import type { PcbDocument, SchDocument } from "../src/api/types";
import { diffBoard, diffSchematic } from "../src/app/diff";
import { posture } from "../src/pcb/editor";
import { ortho } from "../src/sch/editor";
import { si } from "../src/sim/plot";

describe("routing posture", () => {
  it("goes straight then 45 degrees", () => {
    expect(posture([0, 0], [10, 4])).toEqual([[0, 0], [6, 0], [10, 4]]);
    expect(posture([0, 0], [10, 4], true)).toEqual([[0, 0], [4, 4], [10, 4]]);
    expect(posture([0, 0], [5, 5])).toEqual([[0, 0], [5, 5]]);
    expect(posture([0, 0], [0, 7])).toEqual([[0, 0], [0, 7]]);
  });

  it("draws schematic wires as an L", () => {
    expect(ortho([0, 0], [5, 3])).toEqual([[0, 0], [5, 0], [5, 3]]);
    expect(ortho([0, 0], [5, 3], true)).toEqual([[0, 0], [0, 3], [5, 3]]);
  });
});

describe("board diff", () => {
  const base = {
    version: 1, kind: "pcb", file: "b.kicad_pcb", rev: "a", layers: [], copper: ["F.Cu", "B.Cu"],
    bbox: [0, 0, 10, 10], outline_bbox: null, nets: ["GND"], zones: [], graphics: [], texts: [],
    ratsnest: [], unrouted: 0, vias: [],
    footprints: [{ uuid: "f1", ref: "R1", value: "1k", lib: "R", props: {}, at: [1, 1], rot: 0, side: "F", locked: false, attrs: [], bbox: [0, 0, 2, 2], courtyard: null, graphics: [], texts: [], pads: [] }],
    tracks: [],
  } as unknown as PcbDocument;

  it("names moved parts and new tracks and frames them", () => {
    const next = structuredClone(base);
    next.footprints[0].at = [5, 1];
    next.footprints[0].bbox = [4, 0, 6, 2];
    next.tracks = [{ uuid: "t1", t: "seg", a: [0, 0], b: [3, 0], w: 0.25, layer: "F.Cu", net: "GND", locked: false }];
    const d = diffBoard(base, next);
    expect(d.changed).toEqual(["f1"]);
    expect(d.added).toEqual(["t1"]);
    expect(d.summary).toBe("moved R1; routed 1 track on GND");
    expect(d.focus).toEqual([0, 0, 6, 2]);
  });
});

describe("schematic drawing diff", () => {
  it("flashes and frames agent-added graphics", () => {
    const a = { symbols: [], wires: [], labels: [], texts: [], graphics: [], images: [], junctions: [], no_connects: [] } as unknown as SchDocument;
    const b = structuredClone(a);
    b.graphics = [{ uuid: "g1", t: "rect", a: [1, 2], b: [3, 4], w: 0, fill: "none" }];
    const d = diffSchematic(a, b);
    expect(d.added).toEqual(["g1"]);
    expect(d.summary).toBe("added 1 drawing");
    expect(d.focus).toEqual([1, 2, 3, 4]);
  });
});

describe("SI formatting", () => {
  it("picks engineering prefixes", () => {
    expect(si(0.00022, "s")).toBe("220 µs");
    expect(si(4700, "Ω")).toBe("4.7 kΩ");
    expect(si(0)).toBe("0");
  });
});

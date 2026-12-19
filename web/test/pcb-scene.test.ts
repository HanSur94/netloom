// PCB scene selection: zones (incl. keep-outs without fill), graphics and texts
// are hit-testable and appear in the item lists. Regression for phase-5 S1.
import { describe, expect, it } from "vitest";
import type { PcbDocument } from "../src/api/types";
import { PcbScene } from "../src/pcb/scene";

function doc(): PcbDocument {
  const rule = { class: "", clearance: 0.2, track_width: 0.25, via_diameter: 0.6, via_drill: 0.3 };
  return {
    version: 1, kind: "pcb", file: "t.kicad_pcb", rev: "x",
    layers: [{ name: "F.Cu", type: "signal", user: "F.Cu", color: "#f00" },
             { name: "Edge.Cuts", type: "user", user: "Edge.Cuts", color: "#fff" }],
    copper: ["F.Cu"], bbox: [0, 0, 40, 40], outline_bbox: [0, 0, 40, 40],
    nets: ["GND"], footprints: [],
    tracks: [{ uuid: "t1", t: "seg", a: [5, 20], b: [9, 20], w: 0.25, layer: "F.Cu", net: "GND", locked: false }],
    vias: [],
    zones: [
      { uuid: "z1", net: "", layers: ["F.Cu", "B.Cu"], name: "KO-TRACKS", keepout: true,
        flags: { tracks: true, vias: false },
        outline: [[10, 10], [20, 10], [20, 20], [10, 20]], fills: [] },
      { uuid: "z2", net: "GND", layers: ["F.Cu"], name: "", keepout: false,
        flags: {},
        outline: [[30, 30], [35, 30], [35, 35]], fills: [] },
    ],
    graphics: [{ uuid: "g1", t: "poly", layer: "Edge.Cuts", w: 0.1, filled: false, pts: [[0, 0], [40, 0]] }],
    texts: [{ uuid: "x1", text: "REV A", at: [30, 30], angle: 0, layer: "F.Cu", size: 1,
              thick: 0.15, jh: "center", jv: "center", mirror: false }],
    ratsnest: [], unrouted: 0,
    rules: { classes: [], custom: [], defaults: rule, by_net_layer: {}, sources: { pro: false, dru: false },
             approx: false, dropped: [] },
  };
}

const all = () => true;

describe("PcbScene selection", () => {
  it("hits a keep-out on its outline even though it has no fill", () => {
    const s = new PcbScene(doc());
    const h = s.hit([15, 10.05], 0.2, "F.Cu", all);
    expect(h?.kind).toBe("zone");
    expect(h?.zone?.keepout).toBe(true);
    expect(h?.uuid).toBe("z1");
  });

  it("hits graphics on their stroke and texts in their box", () => {
    const s = new PcbScene(doc());
    expect(s.hit([20, 0.05], 0.2, "Edge.Cuts", all)?.graphic?.uuid).toBe("g1");
    expect(s.hit([30, 30], 0.2, "F.Cu", all)?.text?.text).toBe("REV A");
  });

  it("keep-outs are absolute: point and crossing are found, flags gate the kind", () => {
    const s = new PcbScene(doc());
    expect(s.keepoutAt([15, 15], "F.Cu", "tracks")?.name).toBe("KO-TRACKS");
    expect(s.keepoutSeg([5, 15], [25, 15], "F.Cu", "tracks")?.uuid).toBe("z1");
    expect(s.keepoutSeg([25, 25], [26, 26], "F.Cu", "tracks")).toBeNull();
  });

  it("vias pass a tracks-only keep-out and a pour is never a keep-out", () => {
    const s = new PcbScene(doc());
    expect(s.keepoutAt([15, 15], "F.Cu", "vias")).toBeNull();
    expect(s.keepoutAt([31, 31], "F.Cu", "tracks")).toBeNull();   // z2 is a pour
    expect(s.keepoutAt([15, 15], "B.SilkS", "tracks")).toBeNull(); // wrong layer
  });

  it("a keep-out without flags allows everything (server default)", () => {
    const d = doc();
    d.zones[0].flags = {};
    const s = new PcbScene(d);
    expect(s.keepoutAt([15, 15], "F.Cu", "tracks")).toBeNull();
  });

  it("lists graphics and texts for select-all, but not zones", () => {
    const s = new PcbScene(doc());
    const items = s.allItems(all);
    expect(items).toContain("g1");
    expect(items).toContain("x1");
    expect(items).not.toContain("z1");
  });

  it("box-selects a graphic that the window touches", () => {
    const s = new PcbScene(doc());
    expect(s.itemsInBox([18, -1, 22, 1], true, all)).toContain("g1");
  });
});

describe("PcbScene.itemsInPolygon", () => {
  const around = (x0: number, y0: number, x1: number, y1: number): [number, number][] => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
  const withParts = (): PcbDocument => {
    const d = doc();
    d.footprints = [{ uuid: "f1", ref: "R1", at: [10, 30], bbox: [8, 29, 12, 31] }] as unknown as PcbDocument["footprints"];
    d.vias = [{ uuid: "v1", at: [10, 5], d: 0.6, drill: 0.3, net: "GND" }] as unknown as PcbDocument["vias"];
    return d;
  };

  it("picks footprints, tracks and vias whose bounding-box centre is inside", () => {
    const s = new PcbScene(withParts());
    expect(s.itemsInPolygon(around(0, 0, 12, 32), all).sort()).toEqual(["f1", "t1", "v1"]);
  });

  it("rejects a track the polygon edge crosses but whose centre is outside", () => {
    const s = new PcbScene(withParts());
    // the track spans x 4.9..9.1 (centre 7); the loop's right edge at x 6 cuts it
    expect(s.itemsInPolygon(around(0, 15, 6, 25), all)).toEqual([]);
  });

  it("skips tracks on hidden layers like the box select", () => {
    const s = new PcbScene(withParts());
    expect(s.itemsInPolygon(around(0, 15, 12, 25), (l) => l !== "F.Cu")).toEqual([]);
  });
});

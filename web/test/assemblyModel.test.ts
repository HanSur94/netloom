import { describe, expect, it } from "vitest";
import {
  anglesOf, autoExit, cableEnd, cablePath, cableType, findingsFor, formatMa, nextCableId, parseMa, schematicOf, straightWires,
  swapWires, toAssembly, toAssemblyDir, toWorld, typeName, wireLook, worldTransform,
} from "../src/app/assemblyModel";
import type { AsmBoardInfo, AsmCable, AsmCableType, AsmResolved } from "../src/api/types";

const info = (over: Partial<AsmBoardInfo> = {}): AsmBoardInfo => ({
  outline: [100, 100, 130, 118], center: [115, 109], size: [30, 18], thickness: 1.6,
  connectors: [{ ref: "J1", value: "", lib: "", side: "F", at: [105, 109],
                 pads: [{ number: "1", net: "+3V3", at: [104, 109] }, { number: "2", net: "GND", at: [106, 109] }] }],
  holes: [], refs: ["J1"], rev: "r", ...over,
});

const cable: AsmCable = {
  id: "W1", from: { board: "a", ref: "J1" }, to: { board: "b", ref: "J1" }, length_mm: 150, type: "",
  wires: [{ n: 1, from: "1", to: "1" }, { n: 2, from: "2", to: "2" }, { n: 3, from: "3", to: "4" }, { n: 4, from: "4", to: "3" }],
};

/** Rounded, and -0 made 0, for exact comparisons. */
const r6 = (v: number) => +v.toFixed(6) + 0;

describe("assembly placement", () => {
  it("puts the outline centre at x, y and turns about it like KiCad (y down)", () => {
    expect(toAssembly(info(), { x: 10, y: 5, z: 2, rot: 0 }, 115, 109)).toEqual([10, 5, 2]);
    const p = toAssembly(info(), { x: 0, y: 0, z: 0, rot: 90 }, 125, 109);
    expect(p[0]).toBeCloseTo(0);
    expect(p[1]).toBeCloseTo(-10);   // right of the centre turns to above it on screen
  });

  it("tilts about x and y like the server (right-handed, y up the screen)", () => {
    // the top edge (y = 100, above the centre on screen) lifts when tilted about x
    const top = toAssembly(info(), { x: 0, y: 0, z: 0, rot: 0, rx: 90 }, 115, 100);
    expect(top.map(r6)).toEqual([0, 0, 9]);
    // the right edge goes down when tilted about y
    const right = toAssembly(info(), { x: 0, y: 0, z: 0, rot: 0, ry: 90 }, 125, 109);
    expect(right.map(r6)).toEqual([0, 0, -10]);
    expect(toAssemblyDir({ x: 0, y: 0, z: 0, rot: 0, rx: 90 }, [0, 0, 1]).map(r6)).toEqual([0, 1, 0]);
  });

  it("gives three.js the same placement as the model, in all six degrees", () => {
    const place = { x: 40, y: 5, z: 12, rot: 30, rx: 20, ry: -35 };
    const t = worldTransform(info(), place);
    const m = t.matrix;
    for (const [x, y, h] of [[125, 109, 0], [100, 118, 1.6], [130, 100, 5]]) {
      // a board point through the three.js chain: offset, turn, position
      const l = [x / 1000 + t.offset[0], h / 1000, y / 1000 + t.offset[2]];
      const world = [0, 1, 2].map((r) => m[r * 3] * l[0] + m[r * 3 + 1] * l[1] + m[r * 3 + 2] * l[2] + t.position[r]);
      const want = toWorld(toAssembly(info(), place, x, y, h));
      world.forEach((v, i) => expect(v).toBeCloseTo(want[i], 9));
    }
  });
});

describe("rotation gizmo", () => {
  it("reads rot, ry and rx back from the turn three.js holds", () => {
    for (const turn of [{ rot: 30, ry: -35, rx: 20 }, { rot: -120, ry: 10, rx: 75 }, { rot: 0, ry: 0, rx: 0 }, { rot: 45, ry: 90, rx: 0 }]) {
      const t = worldTransform(info(), { x: 0, y: 0, z: 0, ...turn });
      expect(anglesOf(t.matrix)).toEqual(turn);
    }
  });
});

describe("cables", () => {
  const res: AsmResolved = {
    file: "x.assembly.json",
    assembly: { schema: "netloom-assembly/1", name: "x", cables: [cable], boards: [
      { id: "a", name: "A", pcb: "a/a.kicad_pcb", place: { x: 0, y: 0, z: 0, rot: 0 } },
      { id: "b", name: "B", pcb: "b/b.kicad_pcb", place: { x: 50, y: 0, z: 0, rot: 0 } }] },
    boards: { a: info(), b: info() }, problems: {}, checks: [
      { kind: "crossed", severity: "warning", message: "", cable: "W1", wires: [3, 4] },
      { kind: "net-mismatch", severity: "warning", message: "", cable: "W2", wire: 1 }],
    cable_types: [],
  };

  it("puts the plug on top of the connector and leaves it upward", () => {
    const e = cableEnd(res, { board: "b", ref: "J1" })!;
    expect(e.exit).toBe("up");
    expect(e.dir.map(r6)).toEqual([0, 0, 1]);
    expect(e.start[0]).toBeCloseTo(40);
    expect(e.start[2]).toBeCloseTo(1.6 + 3 + 5);       // board, connector height, plug
    expect(e.plug.center[2]).toBeCloseTo(1.6 + 3 + 2.5);
    expect(e.plug.gender).toBeNull();                   // the footprint does not say
    expect(cableEnd(res, { board: "b", ref: "J9" })).toBeNull();
  });

  it("leaves sideways when set, and turns with the board", () => {
    const side = cableEnd(res, { board: "b", ref: "J1", exit: "right" })!;
    expect(side.dir.map(r6)).toEqual([1, 0, 0]);
    const turned: AsmResolved = { ...res, assembly: { ...res.assembly, boards: [
      res.assembly.boards[0], { ...res.assembly.boards[1], place: { x: 50, y: 0, z: 0, rot: 90 } }] } };
    const t = cableEnd(turned, { board: "b", ref: "J1", exit: "right" })!;
    expect(t.dir.map(r6)).toEqual([0, -1, 0]);   // right turns to up the screen
  });

  it("picks the plug that mates and the edge a right-angle connector faces", () => {
    const male = info({ connectors: [{ ...info().connectors[0], lib: "PinHeader_1x02_P2.54mm_Horizontal", gender: "male" }] });
    const r: AsmResolved = { ...res, boards: { a: info(), b: male } };
    const e = cableEnd(r, { board: "b", ref: "J1" })!;
    expect(e.plug.gender).toBe("female");
    expect(e.exit).toBe("left");                        // J1 sits 5 mm from the left edge
    expect(cableEnd(r, { board: "b", ref: "J1", plug: "male" })!.plug.gender).toBe("male");
    expect(autoExit(male, male.connectors[0], [128, 109])).toBe("right");
  });

  it("leaves straight out of each plug and arcs wider when longer", () => {
    const up: [number, number, number] = [0, 0, 1];
    const short = cablePath([0, 0, 5], up, [50, 0, 5], up, 50);
    const long = cablePath([0, 0, 5], up, [50, 0, 5], up, 150);
    expect(short[0]).toEqual([0, 0, 5]);
    expect(long[long.length - 1]).toEqual([50, 0, 5]);
    expect(short[1][2]).toBeGreaterThan(5);             // rises out of the plug first
    // stiff: the extra length of a longer cable goes into a wider arc, not into sag
    const high = (pts: number[][]) => Math.max(...pts.map((p) => p[2]));
    expect(high(long)).toBeGreaterThan(high(short));
    const low = (pts: number[][]) => Math.min(...pts.map((p) => p[2]));
    expect(low(short)).toBeGreaterThanOrEqual(5);        // a short one does not hang below its plugs
  });

  it("swaps the far ends of two wires", () => {
    expect(swapWires(cable, 3, 4).wires.slice(2)).toEqual([{ n: 3, from: "3", to: "3" }, { n: 4, from: "4", to: "4" }]);
    expect(swapWires(cable, 3, 9)).toBe(cable);
  });

  it("maps pin to pin and numbers new cables", () => {
    const pads = info().connectors[0].pads;
    expect(straightWires(pads, pads.slice(0, 1))).toEqual([{ n: 1, from: "1", to: "1" }]);
    expect(nextCableId(res.assembly)).toBe("W2");
  });

  it("finds the findings of a cable and of one wire", () => {
    expect(findingsFor(res.checks, "W1").length).toBe(1);
    expect(findingsFor(res.checks, "W1", 4).length).toBe(1);
    expect(findingsFor(res.checks, "W1", 1).length).toBe(0);
  });
});

describe("helpers", () => {
  it("reads and writes power budgets", () => {
    expect(parseMa("+3V3=500, VCC = 12 mA, junk")).toEqual({ "+3V3": 500, VCC: 12 });
    expect(formatMa({ "+3V3": 500 })).toBe("+3V3=500");
  });

  it("finds the schematic next to a board", () => {
    expect(schematicOf("m/m.kicad_pcb", ["m/m.kicad_sch"])).toBe("m/m.kicad_sch");
    expect(schematicOf("m/m.kicad_pcb", [])).toBeNull();
  });
});

describe("cable types", () => {
  const types: AsmCableType[] = [
    { id: "jst-sh", label: "JST-SH 1.0 mm (Qwiic, STEMMA QT)", pitch_mm: 1, max_a: 1, awg: 28, dia_mm: 0.9 },
    { id: "idc-ribbon", label: "IDC ribbon 2.54 mm (two rows)", pitch_mm: 2.54, max_a: 1, awg: 28, dia_mm: 0.8 },
  ];

  it("names a catalog type without its note and keeps free text", () => {
    expect(cableType(types, "jst-sh")?.awg).toBe(28);
    expect(cableType(types, "Grove 4-pin")).toBeUndefined();
    expect(typeName(types, "jst-sh")).toBe("JST-SH 1.0 mm");
    expect(typeName(types, "Grove 4-pin")).toBe("Grove 4-pin");
  });

  it("draws a wire as thick as its type, a ribbon flat at 1.27 mm", () => {
    expect(wireLook(types[0])).toEqual({ spacing: 0.9 * 1.05, radius: 0.45 });
    expect(wireLook(types[1]).spacing).toBe(1.27);
    expect(wireLook(undefined).radius).toBe(0.5);
  });
});

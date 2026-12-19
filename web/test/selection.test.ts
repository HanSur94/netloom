import { describe, expect, it } from "vitest";
import type { Pt } from "../src/api/types";
import { clipboard, lassoSelects, moveCutHere, pointInPolygon, type Clip, type MoveHost } from "../src/editor/selection";

const square: Pt[] = [[0, 0], [10, 0], [10, 10], [0, 10]];
// an L shape: the notch (top right quadrant) is outside
const ell: Pt[] = [[0, 0], [10, 0], [10, 5], [5, 5], [5, 10], [0, 10]];

describe("pointInPolygon", () => {
  it("reports points inside and outside a convex polygon", () => {
    expect(pointInPolygon([5, 5], square)).toBe(true);
    expect(pointInPolygon([11, 5], square)).toBe(false);
    expect(pointInPolygon([5, -1], square)).toBe(false);
  });

  it("handles a concave polygon", () => {
    expect(pointInPolygon([2, 8], ell)).toBe(true);
    expect(pointInPolygon([8, 2], ell)).toBe(true);
    expect(pointInPolygon([8, 8], ell)).toBe(false);
  });

  it("closes implicitly from the last point to the first", () => {
    const tri: Pt[] = [[0, 0], [10, 0], [0, 10]]; // the hypotenuse is the closing edge
    expect(pointInPolygon([1, 8], tri)).toBe(true);
    expect(pointInPolygon([8, 8], tri)).toBe(false);
  });

  it("contains nothing with fewer than 3 points", () => {
    expect(pointInPolygon([1, 1], [])).toBe(false);
    expect(pointInPolygon([1, 1], [[0, 0]])).toBe(false);
    expect(pointInPolygon([1, 0], [[0, 0], [2, 0]])).toBe(false);
  });
});

describe("lassoSelects", () => {
  it("picks a box whose centre is inside the polygon", () => {
    expect(lassoSelects(square, [4, 4, 6, 6])).toBe(true);
  });

  it("rejects a box whose centre is outside even if an edge crosses it", () => {
    expect(lassoSelects(square, [8, 4, 14, 6])).toBe(false); // centre x = 11, edge x = 10 crosses the box
  });
});

describe("a cut pasted into another file", () => {
  const cut = (): Clip => ({ kind: "sch", file: "a.kicad_sch", uuids: ["u1", "u2"], center: [10, 10], cut: true });
  const host = (over: Partial<MoveHost> & { log: string[] }): MoveHost => ({
    commit: async (cmds) => { over.log.push(`paste ${cmds[0].from_file}`); return [{ uuids: ["n1", "n2"] }]; },
    status: (t) => over.log.push(`status ${t}`),
    file: () => "b.kicad_sch",
    removeFrom: async (file, uuids) => { over.log.push(`remove ${file} ${uuids.join(",")}`); return null; },
    ...over,
  });

  it("pastes, then removes the originals from their file, and the clipboard follows the items", async () => {
    const log: string[] = [];
    const c = cut();
    clipboard.set(c);
    const picked: string[][] = [];
    await moveCutHere(host({ log }), (u) => picked.push(u), c, [5, 0]);
    expect(log).toEqual(["paste a.kicad_sch", "remove a.kicad_sch u1,u2", "status moved 2 items here from a.kicad_sch; undo in both files takes it back"]);
    expect(picked).toEqual([["n1", "n2"]]);
    expect(clipboard.get("sch")).toEqual({ kind: "sch", file: "b.kicad_sch", uuids: ["n1", "n2"], center: [15, 10], cut: false });
  });

  it("removes nothing when the paste was refused, and the cut still stands", async () => {
    const log: string[] = [];
    const c = cut();
    clipboard.set(c);
    await moveCutHere(host({ log, commit: async () => null }), () => undefined, c, [5, 0]);
    expect(log).toEqual([]);
    expect(clipboard.get("sch")).toBe(c);
  });

  it("says so when the originals could not be removed", async () => {
    const log: string[] = [];
    const c = cut();
    clipboard.set(c);
    await moveCutHere(host({ log, removeFrom: async () => "the file is read-only" }), () => undefined, c, [0, 0]);
    expect(log[log.length - 1]).toBe("status pasted 2 items, but the originals are still in a.kicad_sch: the file is read-only");
  });
});

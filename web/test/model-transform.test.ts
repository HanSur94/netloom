// Pure maths for the 3D model transform correction and auto-align (no DOM, no renderer).
import { describe, expect, it } from "vitest";
import {
  applyMat4,
  autoAlign,
  boardPointsToFootprint,
  modelBoxToFootprint,
  modelCorrection,
  modelMatrix,
  type ModelTransform,
  type Placement,
  type Vec3,
} from "../src/board3d/modelTransform";

const ID: ModelTransform = { offset: [0, 0, 0], rotate: [0, 0, 0], scale: [1, 1, 1] };
const T = 1.6;
const F0: Placement = { x: 50, y: 30, rotation: 0, side: "F", thickness: T };
const F90: Placement = { ...F0, rotation: 90 };
const F37: Placement = { ...F0, rotation: 37 };
const B120: Placement = { x: 20, y: 70, rotation: 120, side: "B", thickness: T };
const OLD: ModelTransform = { offset: [1.5, -2, 0.7], rotate: [10, 20, 30], scale: [1, 2, 1.5] };

const close = (a: ArrayLike<number>, b: ArrayLike<number>, d = 9) => {
  expect(a.length).toBe(b.length);
  for (let i = 0; i < a.length; i++) expect(a[i]).toBeCloseTo(b[i], d);
};
const withT = (o: Partial<ModelTransform>): ModelTransform => ({ ...ID, ...o });
const move = (p: Placement, to: ModelTransform, pt: Vec3): Vec3 => {
  const c = applyMat4(modelCorrection(p, ID, to), pt);
  return [c[0] - pt[0], c[1] - pt[1], c[2] - pt[2]];
};
const PT: Vec3 = [0.06, 0.004, 0.025];

describe("modelCorrection", () => {
  it.each([["F rot 37", F37], ["B rot 120", B120]])("is the identity for equal transforms (%s)", (_n, p) => {
    close(modelCorrection(p, OLD, OLD), [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
  });

  it("offset z +1 mm moves away from the board on the footprint side", () => {
    close(move(F37, withT({ offset: [0, 0, 1] }), PT), [0, 0.001, 0]);
    close(move(B120, withT({ offset: [0, 0, 1] }), PT), [0, -0.001, 0]);
  });

  it("offset x/y move in the board plane and turn with the rotation", () => {
    close(move(F0, withT({ offset: [1, 0, 0] }), PT), [0.001, 0, 0]);
    close(move(F90, withT({ offset: [1, 0, 0] }), PT), [0, 0, -0.001]);
    close(move(F0, withT({ offset: [0, 1, 0] }), PT), [0, 0, -0.001]);
    close(move(F90, withT({ offset: [0, 1, 0] }), PT), [-0.001, 0, 0]);
  });

  it("rotate z 90 turns about the normal through the footprint origin", () => {
    const c = modelCorrection(F0, ID, withT({ rotate: [0, 0, 90] }));
    const origin: Vec3 = [0.05, T / 1000, 0.03];
    close(applyMat4(c, origin), origin);
    // footprint-local (10,0,5) -> (0,-10,5)
    close(applyMat4(c, [0.06, T / 1000 + 0.005, 0.03]), [0.05, T / 1000 + 0.005, 0.04]);
  });

  it("scale 2 doubles the distance from the footprint origin", () => {
    const c = modelCorrection(F0, ID, withT({ scale: [2, 2, 2] }));
    // footprint-local (10,5,3) -> (20,10,6)
    close(applyMat4(c, [0.06, T / 1000 + 0.003, 0.025]), [0.07, T / 1000 + 0.006, 0.02]);
  });
});

describe("modelMatrix rotation order", () => {
  it("applies x first, then y, then z, each negated", () => {
    // Rx(-90): (0,1,0) -> (0,0,-1); Rz(-90) leaves that fixed.
    close(applyMat4(modelMatrix(withT({ rotate: [90, 0, 90] })), [0, 1, 0]), [0, 0, -1]);
    // Swapped order (z first, then x) would give (1,0,0).
    const zThenX = applyMat4(
      modelMatrix(withT({ rotate: [90, 0, 0] })),
      applyMat4(modelMatrix(withT({ rotate: [0, 0, 90] })), [0, 1, 0]),
    );
    close(zThenX, [1, 0, 0]);
  });
});

describe("conversion helpers", () => {
  it("model box: top side, 90 degrees", () => {
    const p: Placement = { x: 10, y: 20, rotation: 90, side: "F", thickness: T };
    const b = modelBoxToFootprint(p, { min: [0.012, 0.0016, 0.015], max: [0.014, 0.0036, 0.019] });
    close(b.min, [1, -4, 0]);
    close(b.max, [5, -2, 2]);
  });
  it("model box: top side, oblique angle", () => {
    const p: Placement = { x: 0, y: 0, rotation: 45, side: "F", thickness: T };
    const pt: Vec3 = [(10 * Math.SQRT1_2) / 1000, 0.0016, (-10 * Math.SQRT1_2) / 1000];
    const b = modelBoxToFootprint(p, { min: pt, max: pt });
    close(b.min, [10, 0, 0]);
    close(b.max, [10, 0, 0]);
  });
  it("model box: bottom side", () => {
    const p: Placement = { x: 10, y: 20, rotation: 0, side: "B", thickness: T };
    const pt: Vec3 = [0.013, -0.002, 0.018];
    const b = modelBoxToFootprint(p, { min: pt, max: pt });
    close(b.min, [-3, 2, 2]);
  });
  it("pads convert board mm to footprint coordinates", () => {
    const obl: Placement = { x: 0, y: 0, rotation: 45, side: "F", thickness: T };
    close(boardPointsToFootprint(obl, [[10 * Math.SQRT1_2, -10 * Math.SQRT1_2]])[0], [10, 0]);
    const p90: Placement = { x: 10, y: 20, rotation: 90, side: "F", thickness: T };
    close(boardPointsToFootprint(p90, [[12, 15]])[0], [5, -2]);
    const b: Placement = { x: 10, y: 20, rotation: 0, side: "B", thickness: T };
    close(boardPointsToFootprint(b, [[13, 18]])[0], [-3, 2]);
  });
});

describe("autoAlign", () => {
  const box = { min: [-2, -1, 0.5] as Vec3, max: [4, 3, 2.5] as Vec3 };
  const pads: [number, number][] = [[10, 10], [14, 12]];
  it("puts bottom at z=0 and centres over the pads, keeping rotation and scale", () => {
    const t: ModelTransform = { offset: [1, 2, 3], rotate: [5, 6, 7], scale: [1, 1, 2] };
    const r = autoAlign(box, t, pads);
    close(r.offset, [12, 12, 2.5]);
    expect(r.rotate).toEqual(t.rotate);
    expect(r.scale).toEqual(t.scale);
  });
  it("is stable on an aligned model", () => {
    const t: ModelTransform = { offset: [1, 2, 3], rotate: [0, 0, 0], scale: [1, 1, 1] };
    const aligned = { min: [10, 9, 0] as Vec3, max: [14, 13, 2] as Vec3 };
    close(autoAlign(aligned, t, pads).offset, t.offset, 6);
    close(autoAlign(aligned, t, pads).offset, [1, 2, 3], 6);
  });
  it("centres on the footprint origin without pads", () => {
    close(autoAlign(box, ID, []).offset, [-1, -1, -0.5]);
  });
});

describe("round trip", () => {
  it.each([["F", { ...F90, x: 40, y: 25 }], ["B", { ...B120, rotation: 90, x: 40, y: 25 }]])(
    "aligned model sits on the board surface over the pads (%s)",
    (_n, pl) => {
      const lo: Vec3 = [0.03, pl.side === "F" ? 0.004 : -0.006, 0.02];
      const hi: Vec3 = [0.035, pl.side === "F" ? 0.007 : -0.003, 0.03];
      const local = modelBoxToFootprint(pl, { min: lo, max: hi });
      const boardPads: [number, number][] = [[41, 24], [45, 28]];
      const next = autoAlign(local, ID, boardPointsToFootprint(pl, boardPads));
      const c = modelCorrection(pl, ID, next);
      const pts: Vec3[] = [];
      for (const x of [lo[0], hi[0]]) for (const y of [lo[1], hi[1]]) for (const z of [lo[2], hi[2]]) pts.push(applyMat4(c, [x, y, z]));
      const ys = pts.map((q) => q[1]);
      const xs = pts.map((q) => q[0]);
      const zs = pts.map((q) => q[2]);
      if (pl.side === "F") expect(Math.min(...ys)).toBeCloseTo(T / 1000, 9);
      else expect(Math.max(...ys)).toBeCloseTo(0, 9);
      expect((Math.min(...xs) + Math.max(...xs)) / 2).toBeCloseTo(0.043, 9);
      expect((Math.min(...zs) + Math.max(...zs)) / 2).toBeCloseTo(0.026, 9);
    },
  );
});

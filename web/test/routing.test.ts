import { describe, expect, it } from "vitest";
import type { Pt } from "../src/api/types";
import { isAxisAligned, shovePlan, smoothCorners, walkaround } from "../src/pcb/walk";

describe("shovePlan", () => {
  it("pushes a horizontal track perpendicular to the colliding point", () => {
    const plan = shovePlan([0, 0], [4, 0], [1, 1], 0.3);
    expect(plan.dx).toBe(0);
    expect(plan.dy).toBeCloseTo(0.3, 6);
    expect(shovePlan([0, 0], [4, 0], [1, -1], 0.3).dy).toBeCloseTo(-0.3, 6);
  });

  it("pushes a vertical track sideways", () => {
    expect(shovePlan([0, 0], [0, 4], [1, 1], 0.25).dx).toBeCloseTo(0.25, 6);
    expect(isAxisAligned([0, 0], [2, 2])).toBeNull();
  });
});

describe("walkaround", () => {
  // a vertical wall at x=2 spanning y in [-2, 2]
  const wall = (p: Pt, q: Pt) =>
    Math.min(p[0], q[0]) <= 2 && 2 <= Math.max(p[0], q[0]) &&
    Math.min(p[1], q[1]) <= 2 && -2 <= Math.max(p[1], q[1]);

  it("detours around an obstacle instead of crossing it", () => {
    const path = walkaround([0, 0], [6, 0], wall, 0.25);
    expect(path).not.toBeNull();
    expect(path!.length).toBeGreaterThan(2);
    for (let i = 1; i < path!.length; i++) expect(wall(path![i - 1], path![i])).toBe(false);
    expect(path![0]).toEqual([0, 0]);
    const last = path![path!.length - 1];
    expect(last[0]).toBeCloseTo(6, 6);
    expect(last[1]).toBeCloseTo(0, 6);
  });

  it("returns null when the target is unreachable", () => {
    // a closed box around the start: every escape route crosses a wall
    const orient = (p: Pt, q: Pt, r: Pt) => (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]);
    const cross = (p: Pt, q: Pt, c: Pt, d: Pt) => {
      if ((p[0] === q[0] && p[1] === q[1])) return false;
      const o1 = orient(p, q, c);
      const o2 = orient(p, q, d);
      const o3 = orient(c, d, p);
      const o4 = orient(c, d, q);
      return o1 * o2 <= 0 && o3 * o4 <= 0; // touching counts as blocked
    };
    const walls: [Pt, Pt][] = [
      [[-1, -5], [-1, 5]], [[5, -5], [5, 5]],
      [[-1, -5], [5, -5]], [[-1, 5], [5, 5]],
    ];
    const sealed = (p: Pt, q: Pt) => walls.some(([c, d]) => cross(p, q, c, d));
    expect(walkaround([0, 0], [6, 0], sealed, 0.25, 20000)).toBeNull();
  });
});

describe("smoothCorners", () => {
  it("drops a waypoint when the 45-degree chord is clear", () => {
    const never = () => false;
    expect(smoothCorners([[0, 0], [0, 1], [1, 1]], never)).toEqual([[0, 0], [1, 1]]);
  });
  it("keeps the waypoint when the chord is blocked", () => {
    const blocked = (a: Pt, b: Pt) => a[1] === 0 && b[1] === 1;
    expect(smoothCorners([[0, 0], [0, 1], [1, 1]], blocked)).toEqual([[0, 0], [0, 1], [1, 1]]);
  });
  it("keeps the waypoint when the chord is not on a posture", () => {
    const never = () => false;
    const path: Pt[] = [[0, 0], [2, 1], [4, 2]];
    expect(smoothCorners(path, never)).toEqual(path);
  });
});

describe("walkaround heap", () => {
  it("finds the same detour around a wall as the sorted-array A* did", () => {
    // wall of blocked cells between (0,0) and (6,0); must detour around
    const wall = new Set(["3,-1", "3,0", "3,1", "3,2"]);
    const blocked = (_p: Pt, q: Pt) => {
      const k = (x: number, y: number) => `${Math.round(x / 0.25)},${Math.round(y / 0.25)}`;
      return wall.has(k(q[0], q[1]));
    };
    const path = walkaround([0, 0], [6, 0], blocked, 0.25);
    expect(path).not.toBeNull();
    for (let i = 1; i < path!.length; i++) {
      expect(blocked(path![i - 1], path![i])).toBe(false);
    }
    expect(path![0]).toEqual([0, 0]);
    expect(path![path!.length - 1]).toEqual([6, 0]);
  });
});

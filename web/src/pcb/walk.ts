// Routing helpers: walkaround path search, corner smoothing, and the
// single-level shove plan. Pure geometry (no DOM), unit-tested in
// test/routing.test.ts.
//
// ponytail: walkaround is a uniform 8-direction grid A* limited to
// `maxExpand` node expansions (heap open set + closed set, no re-expansion).
// The bbox prefilter for obstacle scans is deferred behind the 16 ms
// pointer-move measurement (merge-2 spec item 6); add it only when a real
// board measures over budget.

import type { Pt } from "../api/types";
export const isAxisAligned = (a: Pt, b: Pt): "h" | "v" | null => {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  if (Math.abs(dy) < 1e-6) return "h";
  if (Math.abs(dx) < 1e-6) return "v";
  return null;
};

/** Orthogonal push that moves an axis-aligned track away from point p. */
export function shovePlan(a: Pt, b: Pt, p: Pt, amount: number): { dx: number; dy: number } {
  const axis = isAxisAligned(a, b);
  if (axis === "h") {
    const dy = (p[1] - a[1] >= 0 ? 1 : -1) * amount;
    return { dx: 0, dy };
  }
  if (axis === "v") {
    const dx = (p[0] - a[0] >= 0 ? 1 : -1) * amount;
    return { dx, dy: 0 };
  }
  return { dx: 0, dy: 0 }; // diagonal: no perpendicular push, caller falls back
}

/** Drop intermediate waypoints when the shorter chord stays on an
 * axis/45-degree posture AND passes `blocked`; keeps the endpoints. */
export function smoothCorners(path: Pt[], blocked: (p: Pt, q: Pt) => boolean): Pt[] {
  if (path.length < 3) return path;
  const out: Pt[] = [path[0]];
  let i = 1;
  while (i < path.length - 1) {
    const a = out[out.length - 1];
    const c = path[i + 1];
    const dx = c[0] - a[0];
    const dy = c[1] - a[1];
    const onPosture = Math.abs(dx) < 1e-6 || Math.abs(dy) < 1e-6
      || Math.abs(Math.abs(dx) - Math.abs(dy)) < 1e-6;
    if (onPosture && !blocked(a, c)) {
      i++;          // chord is clean: skip the waypoint in between
      continue;
    }
    out.push(path[i]);
    i++;
  }
  out.push(path[path.length - 1]);
  return out;
}

const DIRS: Pt[] = [
  [1, 0], [-1, 0], [0, 1], [0, -1],
  [1, 1], [1, -1], [-1, 1], [-1, -1],
];

/** Shortest grid path from a to b whose every step passes `blocked`. */
export function walkaround(
  a: Pt,
  b: Pt,
  blocked: (p: Pt, q: Pt) => boolean,
  grid = 0.25,
  maxExpand = 40000,
): Pt[] | null {
  const key = (p: Pt) => `${Math.round(p[0] / grid)},${Math.round(p[1] / grid)}`;
  const sx = Math.round(a[0] / grid) * grid;
  const sy = Math.round(a[1] / grid) * grid;
  const tx = Math.round(b[0] / grid) * grid;
  const ty = Math.round(b[1] / grid) * grid;
  const start: Pt = [sx, sy];
  const target: Pt = [tx, ty];
  if (key(start) === key(target)) return [a, b];
  const octile = (p: Pt) => {
    const dx = Math.abs(p[0] - target[0]) / grid;
    const dy = Math.abs(p[1] - target[1]) / grid;
    return Math.max(dx, dy) + (Math.SQRT2 - 1) * Math.min(dx, dy);
  };
  // A* over the lattice: g via maps, binary-heap open set, closed set so
  // visited nodes never re-expand (stale re-expansions used to burn the
  // maxExpand budget on dense boards).
  const g = new Map<string, number>([[key(start), 0]]);
  const came = new Map<string, string>();
  const closed = new Set<string>();
  const heap: [number, string][] = [];
  const push = (f: number, k: string): void => {
    heap.push([f, k]);
    let i = heap.length - 1;
    while (i > 0) {
      const pi = (i - 1) >> 1;
      if (heap[pi][0] <= heap[i][0]) break;
      [heap[pi], heap[i]] = [heap[i], heap[pi]];
      i = pi;
    }
  };
  const pop = (): [number, string] => {
    const top = heap[0];
    const last = heap.pop()!;
    if (heap.length) {
      heap[0] = last;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1;
        const r = 2 * i + 2;
        let m = i;
        if (l < heap.length && heap[l][0] < heap[m][0]) m = l;
        if (r < heap.length && heap[r][0] < heap[m][0]) m = r;
        if (m === i) break;
        [heap[m], heap[i]] = [heap[i], heap[m]];
        i = m;
      }
    }
    return top;
  };
  push(octile(start), key(start));
  let expanded = 0;
  while (heap.length && expanded < maxExpand) {
    const [, curKey] = pop();
    if (closed.has(curKey)) continue;
    closed.add(curKey);
    expanded++;
    const [cx, cy] = curKey.split(",").map(Number);
    const cur: Pt = [cx * grid, cy * grid];
    if (curKey === key(target)) {
      const path: Pt[] = [target];
      let k = curKey;
      while (k !== key(start)) {
        const [px, py] = k.split(",").map(Number);
        path.push([px * grid, py * grid]);
        k = came.get(k)!;
      }
      path.push(start);
      return path.reverse();
    }
    for (const [dx, dy] of DIRS) {
      const nx = cx + dx;
      const ny = cy + dy;
      const nKey = `${nx},${ny}`;
      if (closed.has(nKey)) continue;
      const n: Pt = [nx * grid, ny * grid];
      if (blocked(cur, n)) continue;
      const cost = g.get(curKey)! + Math.hypot(dx, dy);
      if (g.has(nKey) && cost >= g.get(nKey)!) continue;
      g.set(nKey, cost);
      came.set(nKey, curKey);
      push(cost + octile(n), nKey);
    }
  }
  return null;
}

/** What the status line says when a rule stops the track: how close, to what, and what the rule needs. */
export function blockedText(gap: number, req: number, net?: string): string {
  const mm = (v: number) => String(Number(v.toFixed(3)));
  const to = net ? net : net === "" ? "copper without a net" : "other copper";
  return gap <= 0 ? `Blocked: touches ${to}, needs ${mm(req)} mm` : `Blocked: ${mm(gap)} mm to ${to}, needs ${mm(req)} mm`;
}

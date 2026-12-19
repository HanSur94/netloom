import type { Box, Pt } from "../api/types";

export const emptyBox = (): Box => [Infinity, Infinity, -Infinity, -Infinity];

export function boxAdd(b: Box, p: Pt, pad = 0): Box {
  b[0] = Math.min(b[0], p[0] - pad);
  b[1] = Math.min(b[1], p[1] - pad);
  b[2] = Math.max(b[2], p[0] + pad);
  b[3] = Math.max(b[3], p[1] + pad);
  return b;
}

export function boxMerge(b: Box, o: Box): Box {
  if (o[0] > o[2]) return b;
  boxAdd(b, [o[0], o[1]]);
  return boxAdd(b, [o[2], o[3]]);
}

export const boxEmpty = (b: Box) => b[0] > b[2] || b[1] > b[3];

export function boxContains(b: Box, p: Pt, tol = 0): boolean {
  return p[0] >= b[0] - tol && p[0] <= b[2] + tol && p[1] >= b[1] - tol && p[1] <= b[3] + tol;
}

export function boxesTouch(a: Box, b: Box): boolean {
  return a[0] <= b[2] && b[0] <= a[2] && a[1] <= b[3] && b[1] <= a[3];
}

export function distSeg(p: Pt, a: Pt, b: Pt): number {
  const vx = b[0] - a[0];
  const vy = b[1] - a[1];
  const len2 = vx * vx + vy * vy;
  const t = len2 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * vx + (p[1] - a[1]) * vy) / len2)) : 0;
  return Math.hypot(p[0] - (a[0] + t * vx), p[1] - (a[1] + t * vy));
}

export const dist = (a: Pt, b: Pt) => Math.hypot(a[0] - b[0], a[1] - b[1]);

/** Circle through three points (null when collinear). */
export function arcCircle(s: Pt, m: Pt, e: Pt): { c: Pt; r: number; a0: number; a1: number; ccw: boolean } | null {
  const [ax, ay] = s;
  const [bx, by] = m;
  const [cx, cy] = e;
  const d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by));
  if (Math.abs(d) < 1e-12) return null;
  const ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d;
  const uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d;
  const a0 = Math.atan2(ay - uy, ax - ux);
  const am = Math.atan2(by - uy, bx - ux);
  const a1 = Math.atan2(cy - uy, cx - ux);
  const tau = Math.PI * 2;
  const span = (x: number) => ((x % tau) + tau) % tau;
  // canvas "anticlockwise" in a Y-down space = visually counter-clockwise
  const ccw = span(am - a0) > span(a1 - a0);
  return { c: [ux, uy], r: Math.hypot(ax - ux, ay - uy), a0, a1, ccw };
}

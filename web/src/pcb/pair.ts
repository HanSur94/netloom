// Differential-pair routing geometry: a centreline is routed once and the two
// tracks of the pair run parallel to it, (width + gap) / 2 to each side.

import type { Pt } from "../api/types";
import { dist } from "../core/geom";

/** A confirmed pair the route tool can lay down together. */
export interface DiffPairSpec {
  base: string;
  positive: string;
  negative: string;
  /** Track width of each of the two tracks, mm. */
  width: number;
  /** Edge-to-edge gap between the two tracks, mm. */
  gap: number;
}

/** The pair that contains `net`, or undefined. */
export function pairOf(pairs: DiffPairSpec[], net: string): DiffPairSpec | undefined {
  return net ? pairs.find((p) => p.positive === net || p.negative === net) : undefined;
}

/** Longest miter, in multiples of the offset, before a sharp corner is clamped. */
const MITER_LIMIT = 4;

/** `pts` shifted by `d` to its left (d > 0) or right (d < 0); every segment
    stays parallel to its original and exactly |d| away from it. */
export function offsetPolyline(pts: Pt[], d: number): Pt[] {
  const p = pts.filter((q, i) => i === 0 || dist(q, pts[i - 1]) > 1e-9);
  if (p.length < 2) return p.map((q) => [q[0], q[1]] as Pt);
  const normals: Pt[] = [];
  for (let i = 1; i < p.length; i++) {
    const l = dist(p[i - 1], p[i]);
    normals.push([-(p[i][1] - p[i - 1][1]) / l, (p[i][0] - p[i - 1][0]) / l]);
  }
  return p.map((q, i) => {
    if (i === 0) return [q[0] + normals[0][0] * d, q[1] + normals[0][1] * d] as Pt;
    if (i === p.length - 1) return [q[0] + normals[i - 1][0] * d, q[1] + normals[i - 1][1] * d] as Pt;
    const a = normals[i - 1];
    const b = normals[i];
    let mx = a[0] + b[0];
    let my = a[1] + b[1];
    const ml = Math.hypot(mx, my);
    if (ml < 1e-9) return [q[0] + a[0] * d, q[1] + a[1] * d] as Pt; // 180° reversal
    mx /= ml;
    my /= ml;
    const k = Math.min(1 / (mx * a[0] + my * a[1]), MITER_LIMIT);
    return [q[0] + mx * d * k, q[1] + my * d * k] as Pt;
  });
}

/** The two tracks of a pair around a centreline: [left, right]. Their
    centres are `width + gap` apart everywhere. */
export function pairTracks(center: Pt[], width: number, gap: number): [Pt[], Pt[]] {
  const off = (width + gap) / 2;
  return [offsetPolyline(center, off), offsetPolyline(center, -off)];
}

const unit = (a: Pt, b: Pt): Pt => {
  const l = dist(a, b) || 1;
  return [(b[0] - a[0]) / l, (b[1] - a[1]) / l];
};
const dot = (a: Pt, b: Pt) => a[0] * b[0] + a[1] * b[1];

/** The direction of travel, at right angles to the pad axis, in which the pad `l` is on the
    left and the pad `r` on the right. */
export function travel(l: Pt, r: Pt): Pt {
  const v = unit(r, l);
  return [v[1], -v[0]];
}

/** The tip of the stub on which a pair arrives at the end pads `a` (net that started at the
    pad on the left of travel when `aLeft`) and `b` around `mid`: it arrives in the direction
    that keeps each net on its own side. */
export function endStub(mid: Pt, a: Pt, b: Pt, aLeft: boolean, len = 1): Pt {
  const t = aLeft ? travel(a, b) : travel(b, a);
  return [mid[0] - t[0] * len, mid[1] - t[1] * len];
}

/** The centreline of a pair route with a short stub at each pad pair, so the pair leaves
    and enters a pad pair at right angles to the line through its two pads — the tracks then
    meet their own pads from outside instead of running along the pad row over the other
    pads. The pad on the left of the travel direction must carry the left track, so the side
    the pair leaves (and arrives) on fixes which net is on which side; of the two choices the
    one that turns least wins. `a` is the net that starts at `a0`; `b` is its partner. */
export function pairCentre(
  center: Pt[], a0: Pt, b0: Pt, ends: { a: Pt; b: Pt } | null, stub = 1,
): { center: Pt[]; aLeft: boolean } {
  const n = center.length;
  if (n < 2) return { center, aLeft: true };
  const across = travel;
  const dir0 = unit(center[0], center[1]);
  const dir1 = unit(center[n - 2], center[n - 1]);
  let best: { center: Pt[]; aLeft: boolean; score: number } | null = null;
  for (const aLeft of [true, false]) {
    const t0 = aLeft ? across(a0, b0) : across(b0, a0);
    const out: Pt[] = center.map((q) => [q[0], q[1]] as Pt);
    let score = dot(t0, dir0);
    let head: Pt[] = [];
    let tail: Pt[] = [];
    if (dot(t0, dir0) < 0.9999) {
      const s = Math.min(stub, dist(center[0], center[1]) / 2);
      head = [[center[0][0] + t0[0] * s, center[0][1] + t0[1] * s]];
    }
    if (ends) {
      const t1 = aLeft ? across(ends.a, ends.b) : across(ends.b, ends.a);
      score += dot(t1, dir1);
      if (dot(t1, dir1) < 0.9999) {
        const s = Math.min(stub, dist(center[n - 2], center[n - 1]) / 2);
        tail = [[center[n - 1][0] - t1[0] * s, center[n - 1][1] - t1[1] * s]];
      }
    }
    const pts = [out[0], ...head, ...out.slice(1, n - 1), ...tail, out[n - 1]];
    if (!best || score > best.score + 1e-9) best = { center: pts, aLeft, score };
  }
  return { center: best!.center, aLeft: best!.aLeft };
}

/** The tip of a stub of length `len` that leaves the middle `mid` of the pad pair a–b at right
    angles to the pad axis, on the side `toward` lies on; null while `toward` is (nearly) on
    the pad axis and no side is preferred. */
export function padStub(mid: Pt, a: Pt, b: Pt, toward: Pt, len = 1): Pt | null {
  const v = unit(a, b);
  let n: Pt = [-v[1], v[0]];
  const side = dot(n, [toward[0] - mid[0], toward[1] - mid[1]]);
  if (Math.abs(side) < 0.05) return null;
  if (side < 0) n = [-n[0], -n[1]];
  return [mid[0] + n[0] * len, mid[1] + n[1] * len];
}

/** Which side (+1 = left of a→b, -1 = right) the point p is on. */
export function sideOf(a: Pt, b: Pt, p: Pt): 1 | -1 {
  return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0 ? 1 : -1;
}

export const midpoint = (a: Pt, b: Pt): Pt => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];

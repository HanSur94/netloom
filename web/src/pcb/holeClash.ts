// What the hole tool's preview checks on the client: is the courtyard circle of
// a mounting hole at `at` outside the board, over the edge, or on top of a pad,
// track, via or another part? The server decides when the click arrives; this
// only colours the preview, so box-shaped approximations are enough.

import type { Box, PcbDocument, Pt } from "../api/types";
import { distSeg } from "../core/geom";
import { snapSet } from "./measure";

/** Even-odd test against the Edge.Cuts segments (an outline without edges is outside). */
function insideOutline(p: Pt, edges: [Pt, Pt][]): boolean {
  let inside = false;
  for (const [a, b] of edges) {
    if ((a[1] > p[1]) !== (b[1] > p[1]) && p[0] < ((b[0] - a[0]) * (p[1] - a[1])) / (b[1] - a[1]) + a[0]) inside = !inside;
  }
  return inside;
}

/** The distance from `p` to the box (0 inside it). */
function boxDist(p: Pt, b: Box): number {
  return Math.hypot(Math.max(b[0] - p[0], 0, p[0] - b[2]), Math.max(b[1] - p[1], 0, p[1] - b[3]));
}

/** True when a hole whose courtyard has radius `r` at `at` would clash as far as the client can see. */
export function holeClashes(doc: PcbDocument, at: Pt, r: number): boolean {
  const { edges } = snapSet(doc);
  if (!edges.length || !insideOutline(at, edges)) return true;
  if (edges.some(([a, b]) => distSeg(at, a, b) < r)) return true;
  for (const fp of doc.footprints) {
    if (fp.courtyard && boxDist(at, fp.courtyard) < r) return true;
    for (const p of fp.pads) {
      const reach = p.circle ? p.circle[1] : Math.max(p.size[0], p.size[1]) / 2;
      if (Math.hypot(at[0] - p.at[0], at[1] - p.at[1]) < r + reach) return true;
    }
  }
  for (const t of doc.tracks) {
    const pts = t.pts && t.pts.length > 1 ? t.pts : t.m ? [t.a, t.m, t.b] : [t.a, t.b];
    for (let i = 1; i < pts.length; i++) if (distSeg(at, pts[i - 1], pts[i]) < r + t.w / 2) return true;
  }
  return doc.vias.some((v) => Math.hypot(at[0] - v.at[0], at[1] - v.at[1]) < r + v.d / 2);
}

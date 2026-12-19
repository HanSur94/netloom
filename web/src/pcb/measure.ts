// Ruler maths for the PCB measure tool: what the ruler snaps to (pad and via
// centres, track ends, corners and edges of the board outline) and the
// numbers it shows. Pure: no canvas.

import type { PcbDocument, Pt } from "../api/types";

export interface SnapSet {
  points: Pt[]; // pad / via centres, track ends, outline corners
  edges: [Pt, Pt][]; // board outline segments
}

export interface Ruler { a: Pt; b: Pt }

/** Everything a ruler end may land on. */
export function snapSet(doc: PcbDocument): SnapSet {
  const points: Pt[] = [];
  const edges: [Pt, Pt][] = [];
  for (const f of doc.footprints) for (const p of f.pads) points.push(p.at);
  for (const v of doc.vias) points.push(v.at);
  for (const t of doc.tracks) points.push(t.a, t.b);
  for (const g of doc.graphics) {
    if (g.layer !== "Edge.Cuts" || !g.pts) continue;
    const pts = g.t === "polygon" ? [...g.pts, g.pts[0]] : g.pts;
    pts.forEach((p, i) => {
      points.push(p);
      if (i) edges.push([pts[i - 1], p]);
    });
  }
  return { points, edges };
}

function nearestOnSegment(p: Pt, a: Pt, b: Pt): Pt {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const len2 = dx * dx + dy * dy;
  const t = len2 ? Math.max(0, Math.min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2)) : 0;
  return [a[0] + t * dx, a[1] + t * dy];
}

/** The snap target within `tol` of `p`: a point wins over an edge; null when nothing is near. */
export function snapRuler(p: Pt, set: SnapSet, tol: number): Pt | null {
  let best: Pt | null = null;
  let bestD = tol;
  for (const q of set.points) {
    const d = Math.hypot(q[0] - p[0], q[1] - p[1]);
    if (d <= bestD) {
      best = q;
      bestD = d;
    }
  }
  if (best) return best;
  for (const [a, b] of set.edges) {
    const q = nearestOnSegment(p, a, b);
    const d = Math.hypot(q[0] - p[0], q[1] - p[1]);
    if (d <= bestD) {
      best = q;
      bestD = d;
    }
  }
  return best;
}

const r3 = (v: number): number => Math.round(v * 1000) / 1000;

/** dx, dy and distance of a ruler in mm (three decimals), plus its angle in degrees. */
export function rulerValues(r: Ruler): { dx: number; dy: number; d: number; angle: number } {
  const dx = r.b[0] - r.a[0];
  const dy = r.b[1] - r.a[1];
  const angle = Math.atan2(-dy, dx) * (180 / Math.PI); // board y points down
  return { dx: r3(Math.abs(dx)), dy: r3(Math.abs(dy)), d: r3(Math.hypot(dx, dy)), angle: Math.round(((angle + 360) % 360) * 10) / 10 };
}

const mm = (v: number): string => v.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");

/** "2.54 mm, dx 2.54, dy 0" */
export function rulerLabel(r: Ruler): string {
  const v = rulerValues(r);
  return `${mm(v.d)} mm, dx ${mm(v.dx)}, dy ${mm(v.dy)}`;
}

/** Snap to a grid that starts at `origin` instead of the board's (0, 0). */
export function snapToOrigin(p: Pt, step: number, origin: Pt): Pt {
  return [origin[0] + Math.round((p[0] - origin[0]) / step) * step, origin[1] + Math.round((p[1] - origin[1]) / step) * step];
}

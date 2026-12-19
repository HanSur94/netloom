// Board-shape command payloads (pure): the editor's ShapeTool and the tests
// both go through here, so what the UI commits is what the server validates.

import type { Pt } from "../api/types";

export type ShapeKind = "line" | "rect" | "circle" | "arc" | "poly" | "text" | "zone" | "keepout";

export const SHAPE_POINTS: Record<ShapeKind, number | null> = {
  line: 2, rect: 2, circle: 2, arc: 3, poly: null, text: 1,
  zone: null, keepout: null,
};

/** Multi-click kinds close with Enter / a double click. */
export const isPolyLike = (kind: ShapeKind): boolean =>
  kind === "poly" || kind === "zone" || kind === "keepout";

export interface ShapePreview {
  pts: Pt[];                 // rubber band (arcs sampled)
  closed: boolean;
  circle?: { c: Pt; r: number };
}

/** Circumcircle of three points (null when they are collinear). */
function circumcentre(a: Pt, b: Pt, c: Pt): { c: Pt; r: number } | null {
  const d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]));
  if (Math.abs(d) < 1e-9) return null;
  const ux = ((a[0] ** 2 + a[1] ** 2) * (b[1] - c[1]) + (b[0] ** 2 + b[1] ** 2) * (c[1] - a[1])
    + (c[0] ** 2 + c[1] ** 2) * (a[1] - b[1])) / d;
  const uy = ((a[0] ** 2 + a[1] ** 2) * (c[0] - b[0]) + (b[0] ** 2 + b[1] ** 2) * (a[0] - c[0])
    + (c[0] ** 2 + c[1] ** 2) * (b[0] - a[0])) / d;
  const centre: Pt = [ux, uy];
  return { c: centre, r: Math.hypot(a[0] - ux, a[1] - uy) };
}

/** What to draw while the ShapeTool is still collecting points. */
export function previewShape(kind: ShapeKind, pts: Pt[], at: Pt | null): ShapePreview | null {
  if (!at && !pts.length) return null;
  const cursor = at ?? pts[pts.length - 1];
  if (kind === "text") return null;
  if (kind === "circle" && pts.length) return { pts: [], closed: true, circle: { c: pts[0], r: Math.hypot(cursor[0] - pts[0][0], cursor[1] - pts[0][1]) } };
  if (kind === "rect" && pts.length) {
    const [x0, y0] = pts[0];
    const x1 = at ? at[0] : x0, y1 = at ? at[1] : y0;
    return { pts: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], closed: true };
  }
  if (kind === "arc" && pts.length >= 2) {
    const [a, b] = pts;
    const c = at ? at : b;
    const circ = circumcentre(a, b, c);
    if (circ) {
      const t0 = Math.atan2(a[1] - circ.c[1], a[0] - circ.c[0]);
      const t2 = Math.atan2(c[1] - circ.c[1], c[0] - circ.c[0]);
      const mid = Math.atan2(b[1] - circ.c[1], b[0] - circ.c[0]);
      // sweep through the middle point
      let sweep = t2 - t0;
      const inSweep = (t: number) => ((t - t0) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI) <= ((sweep % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI);
      if (!inSweep(mid)) sweep -= Math.sign(sweep || 1) * 2 * Math.PI;
      const out: Pt[] = [];
      for (let i = 0; i <= 24; i++) {
        const t = t0 + (sweep * i) / 24;
        out.push([circ.c[0] + circ.r * Math.cos(t), circ.c[1] + circ.r * Math.sin(t)]);
      }
      return { pts: out, closed: false };
    }
  }
  return { pts: [...pts, cursor], closed: kind === "zone" || kind === "keepout" ? false : false };
}

/** Command payload for a drawn shape; throws with a user-facing message. */
export function shapeOp(kind: ShapeKind, points: Pt[], layer: string, text = "", net = "",
  copper: string[] = ["F.Cu", "B.Cu"]):
  { op: string; [k: string]: unknown } {
  if (kind === "text") {
    if (!text.trim()) throw new Error("text is empty");
    return { op: "add-text", text, at: points[0], layer, size: 1.27 };
  }
  if (kind === "zone" || kind === "keepout") {
    if (points.length < 3) throw new Error(`${kind} needs 3+ points`);
    if (kind === "keepout") {
      // a keep-out covers every copper layer of the board, inner ones too
      return { op: "add-zone", points, layers: [...copper],
               keepout: { tracks: true, vias: true, pads: false, copperpour: true, footprints: false } };
    }
    if (!net) throw new Error("pick a net for the zone (select a pad or track first)");
    return { op: "add-zone", points, net, layers: [layer] };
  }
  const need = SHAPE_POINTS[kind] ?? 3;
  if (points.length < need) throw new Error(`${kind} needs ${need} points`);
  return { op: "add-graphic", kind, points, layer,
           width: kind === "rect" || kind === "circle" || kind === "poly" ? 0.15 : 0.1 };
}

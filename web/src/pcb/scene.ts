// Derived board data for hit testing, routing and clearance previews.

import type { Box, Footprint, PcbDocument, PcbGraphic, PcbPad, PcbText, Pt, Track, Via, Zone } from "../api/types";
import { boxContains, dist, distSeg } from "../core/geom";
import { lassoSelects, pointInPolygon, selects } from "../editor/selection";
import { canonLayer } from "./theme";

export type PcbHitKind = "pad" | "track" | "via" | "footprint" | "zone" | "graphic" | "text";

export interface PcbHit {
  kind: PcbHitKind;
  uuid: string; // footprint uuid for pads/footprints
  net: string;
  fp?: Footprint;
  pad?: PcbPad;
  track?: Track;
  via?: Via;
  zone?: Zone;
  graphic?: PcbGraphic;
  text?: PcbText;
}


/** Distance from p to a board graphic's stroke (0 on the line itself). */
export function graphicDistance(p: Pt, g: PcbGraphic): number {
  if (g.t === "circle" && g.c && g.r !== undefined) return Math.abs(dist(p, g.c) - g.r);
  const pts = g.pts || [];
  if (pts.length === 1) return dist(p, pts[0]);
  let d = Infinity;
  for (let i = 1; i < pts.length; i++) d = Math.min(d, distSeg(p, pts[i - 1], pts[i]));
  return d;
}

export function graphicBox(g: PcbGraphic): Box | null {
  if (g.t === "circle" && g.c && g.r !== undefined)
    return [g.c[0] - g.r, g.c[1] - g.r, g.c[0] + g.r, g.c[1] + g.r];
  const pts = g.pts || [];
  if (!pts.length) return null;
  const xs = pts.map((q) => q[0]), ys = pts.map((q) => q[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

/** Board-text box: height = size, width ~ 0.8 * size per character. */
export function textBox(t: PcbText): Box {
  const w = Math.max(1, t.text.length) * t.size * 0.8;
  const h = t.size;
  return [t.at[0] - w / 2, t.at[1] - h / 2, t.at[0] + w / 2, t.at[1] + h / 2];
}

export function zoneBox(z: Zone): Box | null {
  if (z.outline.length < 2) return null;
  const xs = z.outline.map((q) => q[0]), ys = z.outline.map((q) => q[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

export function padCopper(pad: PcbPad, copper: string[]): string[] {
  const out = new Set<string>();
  for (const l of pad.layers) {
    if (l === "*.Cu") copper.forEach((c) => out.add(c));
    else if (l === "F&B.Cu") ["F.Cu", "B.Cu"].forEach((c) => out.add(c));
    else if (l.endsWith(".Cu")) out.add(l);
  }
  return [...out];
}

/** Distance from p to a pad's copper (0 inside). */
export function padDistance(p: Pt, pad: PcbPad): number {
  if (pad.circle) return Math.max(0, dist(p, pad.circle[0]) - pad.circle[1]);
  let best = Infinity;
  for (const poly of pad.polys) {
    if (pointInPolygon(p, poly)) return 0;
    for (let i = 0; i < poly.length; i++) best = Math.min(best, distSeg(p, poly[i], poly[(i + 1) % poly.length]));
  }
  return best;
}

export function trackPoints(t: Track): Pt[] {
  return t.pts && t.pts.length ? t.pts : [t.a, t.b];
}

/** A track's bounding box, widened by half its width. */
function trackBox(t: Track): Box {
  const pts = trackPoints(t);
  const hw = t.w / 2;
  return [Math.min(...pts.map((p) => p[0])) - hw, Math.min(...pts.map((p) => p[1])) - hw,
    Math.max(...pts.map((p) => p[0])) + hw, Math.max(...pts.map((p) => p[1])) + hw];
}

function viaBox(v: Via): Box {
  const r = v.d / 2;
  return [v.at[0] - r, v.at[1] - r, v.at[0] + r, v.at[1] + r];
}

export function trackDistance(p: Pt, t: Track): number {
  const pts = trackPoints(t);
  let best = Infinity;
  for (let i = 1; i < pts.length; i++) best = Math.min(best, distSeg(p, pts[i - 1], pts[i]));
  return Math.max(0, best - t.w / 2);
}

/** Minimum distance between segment a-b (half width hw) and pad copper. */
function segPadGap(a: Pt, b: Pt, hw: number, pad: PcbPad): number {
  if (pad.circle) return Math.max(0, distSeg(pad.circle[0], a, b) - pad.circle[1] - hw);
  let best = Infinity;
  for (const poly of pad.polys) {
    if (pointInPolygon(a, poly) || pointInPolygon(b, poly)) return 0;
    for (let i = 0; i < poly.length; i++) {
      const c = poly[i];
      const d = poly[(i + 1) % poly.length];
      best = Math.min(best, segSeg(a, b, c, d));
    }
  }
  return Math.max(0, best - hw);
}

export function segSeg(a: Pt, b: Pt, c: Pt, d: Pt): number {
  const o = (p: Pt, q: Pt, r: Pt) => (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]);
  const d1 = o(c, d, a);
  const d2 = o(c, d, b);
  const d3 = o(a, b, c);
  const d4 = o(a, b, d);
  if (d1 * d2 < 0 && d3 * d4 < 0) return 0;
  return Math.min(distSeg(a, c, d), distSeg(b, c, d), distSeg(c, a, b), distSeg(d, a, b));
}

export class PcbScene {
  fpByUuid = new Map<string, Footprint>();
  bounds: Box;

  constructor(public doc: PcbDocument) {
    for (const fp of doc.footprints) this.fpByUuid.set(fp.uuid, fp);
    this.bounds = doc.outline_bbox ?? doc.bbox;
  }

  hit(p: Pt, tol: number, layer: string, visible: (l: string) => boolean): PcbHit | null {
    const doc = this.doc;
    const onActive = (layers: string[]) => layers.includes(layer);
    // vias, then pads (active layer first), tracks (active layer first), footprints
    for (const v of doc.vias) if (dist(p, v.at) <= v.d / 2 + tol) return { kind: "via", uuid: v.uuid, net: v.net, via: v };
    let padHit: PcbHit | null = null;
    for (const fp of doc.footprints) {
      if (!boxContains(fp.bbox, p, tol)) continue;
      for (const pad of fp.pads) {
        const cu = padCopper(pad, doc.copper);
        if (!cu.some(visible)) continue;
        if (padDistance(p, pad) <= tol) {
          const h: PcbHit = { kind: "pad", uuid: fp.uuid, net: pad.net, fp, pad };
          if (onActive(cu)) return h;
          padHit = padHit || h;
        }
      }
    }
    let trackHit: PcbHit | null = null;
    for (const t of doc.tracks) {
      if (!visible(t.layer)) continue;
      if (trackDistance(p, t) <= tol) {
        const h: PcbHit = { kind: "track", uuid: t.uuid, net: t.net, track: t };
        if (t.layer === layer) return padHit && padHit.pad && onActive(padCopper(padHit.pad, doc.copper)) ? padHit : h;
        trackHit = trackHit || h;
      }
    }
    if (padHit) return padHit;
    if (trackHit) return trackHit;
    let fpHit: Footprint | null = null;
    let area = Infinity;
    for (const fp of doc.footprints) {
      const b = fp.courtyard ?? fp.bbox;
      if (!boxContains(b, p, tol)) continue;
      const a = (b[2] - b[0]) * (b[3] - b[1]);
      if (a < area) {
        area = a;
        fpHit = fp;
      }
    }
    if (fpHit) return { kind: "footprint", uuid: fpHit.uuid, net: "", fp: fpHit };
    for (const g of doc.graphics) {
      if (!visible(g.layer)) continue;
      if (graphicDistance(p, g) <= g.w / 2 + tol) return { kind: "graphic", uuid: g.uuid, net: "", graphic: g };
    }
    for (const t of doc.texts) {
      if (!visible(t.layer)) continue;
      if (boxContains(textBox(t), p, tol)) return { kind: "text", uuid: t.uuid, net: "", text: t };
    }
    for (const z of doc.zones) {
      if (!z.layers.some(visible)) continue;
      const inside = z.outline.length > 2 && pointInPolygon(p, z.outline);
      const n = z.outline.length;
      const near = n > 1 && z.outline.some((a, i) => distSeg(p, a, z.outline[(i + 1) % n]) <= tol);
      if (inside || near) return { kind: "zone", uuid: z.uuid, net: z.net, zone: z };
    }
    return null;
  }

  /** Keep-outs that forbid `kind` on `layer`. A missing flag means ALLOWED
      (same default as the server's keepouts_from). */
  private keepoutsFor(layer: string, kind: "tracks" | "vias"): Zone[] {
    return this.doc.zones.filter((z) =>
      z.keepout === true && z.flags?.[kind] === true &&
      z.layers.includes(layer) && z.outline.length >= 3);
  }

  /** Keep-out containing the point, or null. */
  keepoutAt(p: Pt, layer: string, kind: "tracks" | "vias"): Zone | null {
    return this.keepoutsFor(layer, kind).find((z) => pointInPolygon(p, z.outline)) ?? null;
  }

  /** Keep-out the segment enters or crosses, or null. */
  keepoutSeg(a: Pt, b: Pt, layer: string, kind: "tracks" | "vias"): Zone | null {
    for (const z of this.keepoutsFor(layer, kind)) {
      if (pointInPolygon(a, z.outline) || pointInPolygon(b, z.outline)) return z;
      const n = z.outline.length;
      for (let i = 0; i < n; i++) {
        if (segSeg(a, b, z.outline[i], z.outline[(i + 1) % n]) <= 1e-9) return z;
      }
    }
    return null;
  }

  /** Every selectable item (select all): footprints, copper, graphics, texts.
      Zones stay out: they cannot be dragged, so bulk-select would mislead. */
  allItems(visible: (layer: string) => boolean): string[] {
    const d = this.doc;
    return [
      ...d.footprints.map((f) => f.uuid),
      ...d.tracks.filter((t) => visible(t.layer)).map((t) => t.uuid),
      ...d.vias.map((v) => v.uuid),
      ...d.graphics.filter((g) => visible(g.layer)).map((g) => g.uuid),
      ...d.texts.filter((t) => visible(t.layer)).map((t) => t.uuid),
    ];
  }

  /** Items picked by a selection box (window: fully inside; crossing: touched). */
  itemsInBox(box: Box, crossing: boolean, visible: (layer: string) => boolean): string[] {
    const out: string[] = [];
    for (const f of this.doc.footprints) if (selects(box, crossing, f.courtyard ?? f.bbox)) out.push(f.uuid);
    for (const t of this.doc.tracks) {
      if (!visible(t.layer)) continue;
      const pts = trackPoints(t);
      if (selects(box, crossing, trackBox(t), pts.slice(1).map((p, i) => [pts[i], p] as [Pt, Pt]))) out.push(t.uuid);
    }
    for (const v of this.doc.vias) if (selects(box, crossing, viaBox(v))) out.push(v.uuid);
    for (const g of this.doc.graphics) {
      if (!visible(g.layer)) continue;
      const b = graphicBox(g);
      if (b && selects(box, crossing, b)) out.push(g.uuid);
    }
    for (const t of this.doc.texts) {
      if (!visible(t.layer)) continue;
      if (selects(box, crossing, textBox(t))) out.push(t.uuid);
    }
    return out;
  }

  /** Footprints, tracks and vias picked by a lasso: bounding-box centre inside the polygon. */
  itemsInPolygon(poly: Pt[], visible: (layer: string) => boolean): string[] {
    return [
      ...this.doc.footprints.filter((f) => lassoSelects(poly, f.courtyard ?? f.bbox)).map((f) => f.uuid),
      ...this.doc.tracks.filter((t) => visible(t.layer) && lassoSelects(poly, trackBox(t))).map((t) => t.uuid),
      ...this.doc.vias.filter((v) => lassoSelects(poly, viaBox(v))).map((v) => v.uuid),
    ];
  }

  /** Tracks and vias of a net (U: select the net's copper). */
  netCopper(net: string): string[] {
    return [...this.doc.tracks.filter((t) => t.net === net), ...this.doc.vias.filter((v) => v.net === net)].map((x) => x.uuid);
  }

  /** Closest connection anchor (pad centre, via, track end) of a net near p. */
  anchor(p: Pt, net: string, tol: number, layer?: string): Pt | null {
    let best: Pt | null = null;
    let bd = tol;
    const consider = (q: Pt) => {
      const d = dist(p, q);
      if (d <= bd) {
        bd = d;
        best = q;
      }
    };
    for (const fp of this.doc.footprints) {
      for (const pad of fp.pads) {
        if (pad.net !== net) continue;
        if (layer && !padCopper(pad, this.doc.copper).includes(layer)) continue;
        if (padDistance(p, pad) <= tol) consider(pad.at);
      }
    }
    for (const v of this.doc.vias) if (v.net === net) consider(v.at);
    for (const t of this.doc.tracks) {
      if (t.net !== net || (layer && t.layer !== layer)) continue;
      consider(t.a);
      consider(t.b);
    }
    return best;
  }

  /** Smallest clearance between a new segment and other-net copper on layer. */
  clearance(a: Pt, b: Pt, width: number, layer: string, net: string): number {
    return this._clearanceScan(a, b, width, layer, net, Infinity)?.gap ?? Infinity;
  }

  /** First offending item within `req` clearance (for shove planning). */
  clearanceHit(
    a: Pt,
    b: Pt,
    width: number,
    layer: string,
    net: string,
    req: number,
    exclude?: string,
  ): { gap: number; track?: Track; via?: Via } | null {
    return this._clearanceScan(a, b, width, layer, net, req, exclude);
  }

  private _clearanceScan(
    a: Pt,
    b: Pt,
    width: number,
    layer: string,
    net: string,
    req: number,
    exclude?: string,
  ): { gap: number; track?: Track; via?: Via } | null {
    const hw = width / 2;
    let best: { gap: number; track?: Track; via?: Via } | null = null;
    const note = (gap: number, track?: Track, via?: Via) => {
      if (gap < req && (!best || gap < best.gap)) best = { gap, track, via };
    };
    for (const fp of this.doc.footprints) {
      for (const pad of fp.pads) {
        if (pad.net === net && net) continue;
        if (!padCopper(pad, this.doc.copper).includes(layer)) continue;
        note(segPadGap(a, b, hw, pad));
      }
    }
    for (const t of this.doc.tracks) {
      if (t.uuid === exclude) continue;
      if (t.layer !== layer || (t.net === net && net)) continue;
      const pts = trackPoints(t);
      let gap = Infinity;
      for (let i = 1; i < pts.length; i++) gap = Math.min(gap, segSeg(a, b, pts[i - 1], pts[i]) - hw - t.w / 2);
      note(gap, t);
    }
    for (const v of this.doc.vias) {
      if (v.net === net && net) continue;
      note(distSeg(v.at, a, b) - hw - v.d / 2, undefined, v);
    }
    return best;
  }
}

export const isCopper = (layer: string) => canonLayer(layer).endsWith(".Cu");

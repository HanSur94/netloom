// Client-side derived geometry for one schematic document: label outlines
// and text boxes (they need glyph widths, which only the client can measure)
// plus hit testing. Everything else is drawn straight from the document.

import type { Box, HJust, ImageItem, LabelItem, Pt, SchDocument, SheetGraphic, SymbolItem, TextPrim } from "../api/types";
import { arcCircle, boxAdd, boxContains, boxMerge, dist, distSeg, emptyBox } from "../core/geom";
import { displayText, Measurer, textAxes, textBox } from "../core/text";
import { lassoSelects, selects } from "../editor/selection";

export interface LabelShape {
  label: LabelItem;
  outline: Pt[] | null; // closed polygon (global / hier), world mm
  text: { at: Pt; angle: number; jh: HJust; jv: "center" | "bottom" };
  box: Box;
}

export interface FieldBox {
  sym: SymbolItem;
  index: number;
  box: Box;
}

export type HitKind = "pin" | "wire" | "junction" | "label" | "symbol" | "sheet" | "text" | "no-connect" | "graphic" | "image";

export interface Hit {
  kind: HitKind;
  uuid: string;
  net: number | null;
  sym?: SymbolItem;
  pin?: number;
}

const LABEL_GAP = 0.25; // text above a local label's wire, as fraction of size

function labelFrame(l: LabelItem) {
  const { x, y } = textAxes(l.angle);
  const dir = l.jh === "left" ? 1 : -1; // label grows away from its anchor
  const at = (u: number, v: number): Pt => [
    l.at[0] + dir * u * x[0] + v * y[0],
    l.at[1] + dir * u * x[1] + v * y[1],
  ];
  return { at, x, y, dir };
}

export function labelShape(l: LabelItem, m: Measurer): LabelShape {
  const text = displayText(l.text);
  const w = m.width(text, l.size);
  const { at } = labelFrame(l);
  if (l.kind === "local" || l.kind === "directive") {
    const anchor = at(0, -l.size * LABEL_GAP);
    const t = { at: anchor, angle: l.angle, jh: l.jh, jv: "bottom" as const };
    return { label: l, outline: null, text: t, box: textBox(anchor, l.angle, l.jh, "bottom", w, l.size) };
  }
  const half = l.size * 0.75;
  const pad = l.size * 0.45;
  const shape = l.shape || "passive";
  if (l.kind === "hier") {
    // small flag at the anchor, text beyond it
    const s = l.size;
    const flag: Pt[] =
      shape === "input"
        ? [at(0, 0), at(s / 2, -s / 2), at(s, -s / 2), at(s, s / 2), at(s / 2, s / 2)]
        : shape === "output"
          ? [at(0, -s / 2), at(s / 2, -s / 2), at(s, 0), at(s / 2, s / 2), at(0, s / 2)]
          : shape === "bidirectional" || shape === "tri_state"
            ? [at(0, 0), at(s / 2, -s / 2), at(s, 0), at(s / 2, s / 2)]
            : [at(0, -s / 2), at(s, -s / 2), at(s, s / 2), at(0, s / 2)];
    const tAt = at(s + pad, 0);
    const box = boxMerge(textBox(tAt, l.angle, l.jh, "center", w, l.size), polyBox(flag));
    return { label: l, outline: flag, text: { at: tAt, angle: l.angle, jh: l.jh, jv: "center" }, box };
  }
  // global label: tip(s) per shape around a padded text body
  const tipStart = shape === "input" || shape === "bidirectional" || shape === "tri_state";
  const tipEnd = shape === "output" || shape === "bidirectional" || shape === "tri_state";
  const t0 = tipStart ? half : 0;
  const len = t0 + pad + w + pad + (tipEnd ? half : 0);
  const body0 = t0;
  const body1 = len - (tipEnd ? half : 0);
  const outline: Pt[] = [];
  if (tipStart) outline.push(at(0, 0));
  outline.push(at(body0, -half), at(body1, -half));
  if (tipEnd) outline.push(at(len, 0));
  outline.push(at(body1, half), at(body0, half));
  const center = at(t0 + pad + w / 2, 0);
  return {
    label: l,
    outline,
    text: { at: center, angle: l.angle, jh: "center", jv: "center" },
    box: polyBox(outline),
  };
}

function polyBox(pts: Pt[]): Box {
  const b = emptyBox();
  for (const p of pts) boxAdd(b, p);
  return b;
}

export const IMAGE_PX_MM = 25.4 / 96;
export const imageSize = (i: ImageItem): Pt => i.px ? [i.px[0] * IMAGE_PX_MM * i.scale, i.px[1] * IMAGE_PX_MM * i.scale] : [10 * i.scale, 10 * i.scale];
export const imageBox = (i: ImageItem): Box => {
  const size = imageSize(i);
  return [i.at[0], i.at[1], i.at[0] + size[0], i.at[1] + size[1]];
};

export function graphicBox(g: SheetGraphic): Box {
  const b = emptyBox();
  if (g.t === "rect") { boxAdd(b, g.a); boxAdd(b, g.b); }
  else if (g.t === "poly" || g.t === "bezier") g.pts.forEach((p) => boxAdd(b, p));
  else if (g.t === "circle") { boxAdd(b, [g.c[0] - g.r, g.c[1] - g.r]); boxAdd(b, [g.c[0] + g.r, g.c[1] + g.r]); }
  else if (g.t === "arc") {
    const a = arcCircle(g.s, g.m, g.e);
    // ponytail: full-circle arc bounds over-select slightly; tighten if that bothers large sheets
    if (a) { boxAdd(b, [a.c[0] - a.r, a.c[1] - a.r]); boxAdd(b, [a.c[0] + a.r, a.c[1] + a.r]); }
    else { boxAdd(b, g.s); boxAdd(b, g.e); }
  } else if (g.t === "text") boxAdd(b, g.at, g.size);
  return b;
}

export function textPrimBox(t: TextPrim, m: Measurer): Box {
  return textBox(t.at, t.angle, t.jh, t.jv, m.width(displayText(t.text), t.size), t.size);
}

export class SchScene {
  labels: LabelShape[];
  fields: FieldBox[] = [];
  symbolBoxes = new Map<string, Box>(); // body + visible fields
  bounds: Box;
  netByUuid = new Map<string, number>();

  constructor(public doc: SchDocument, private m: Measurer) {
    this.labels = doc.labels.map((l) => labelShape(l, m));
    const all = emptyBox();
    for (const sym of doc.symbols) {
      const b: Box = [...sym.bbox];
      sym.fields.forEach((f, i) => {
        if (f.hidden || !f.text) return;
        const fb = textBox(f.at, f.angle, f.jh, f.jv, m.width(displayText(f.text), f.size), f.size);
        this.fields.push({ sym, index: i, box: fb });
        boxMerge(b, fb);
      });
      this.symbolBoxes.set(sym.uuid, b);
      boxMerge(all, b);
    }
    for (const w of doc.wires) for (const p of w.pts) boxAdd(all, p);
    for (const l of this.labels) boxMerge(all, l.box);
    for (const s of doc.sheets) {
      boxAdd(all, s.at);
      boxAdd(all, [s.at[0] + s.size[0], s.at[1] + s.size[1]]);
    }
    for (const t of doc.texts) boxAdd(all, t.at, t.size);
    for (const g of doc.graphics) boxMerge(all, graphicBox(g));
    for (const i of doc.images) boxMerge(all, imageBox(i));
    for (const n of doc.nets) for (const u of n.items) this.netByUuid.set(u, n.id);
    this.bounds = all[0] <= all[2] ? all : [0, 0, doc.paper.w, doc.paper.h];
  }

  /** World box of any item by uuid (change flashes, focus). */
  boxOf(uuid: string): Box | null {
    const sym = this.symbolBoxes.get(uuid);
    if (sym) return sym;
    const label = this.labels.find((l) => l.label.uuid === uuid);
    if (label) return label.box;
    const w = this.doc.wires.find((x) => x.uuid === uuid);
    if (w) {
      const b = emptyBox();
      w.pts.forEach((p) => boxAdd(b, p, 0.3));
      return b;
    }
    const j = this.doc.junctions.find((x) => x.uuid === uuid);
    if (j) return [j.at[0] - 0.6, j.at[1] - 0.6, j.at[0] + 0.6, j.at[1] + 0.6];
    const n = this.doc.no_connects.find((x) => x.uuid === uuid);
    if (n) return [n.at[0] - 0.7, n.at[1] - 0.7, n.at[0] + 0.7, n.at[1] + 0.7];
    const s = this.doc.sheets.find((x) => x.uuid === uuid);
    if (s) return [s.at[0], s.at[1], s.at[0] + s.size[0], s.at[1] + s.size[1]];
    const g = this.doc.graphics.find((x) => x.uuid === uuid);
    if (g) return graphicBox(g);
    const i = this.doc.images.find((x) => x.uuid === uuid);
    if (i) return imageBox(i);
    const t = this.doc.texts.find((x) => x.uuid === uuid);
    if (t) return textBox(t.at, t.angle, t.jh, t.jv, this.m.width(displayText(t.text), t.size), t.size);
    return null;
  }

  /** Every editable item, in drawing order (select all). */
  allItems(): string[] {
    const d = this.doc;
    return [...d.symbols, ...d.wires, ...d.labels, ...d.junctions, ...d.no_connects, ...d.texts, ...d.graphics, ...d.images, ...d.sheets].map((x) => x.uuid);
  }

  /** Items picked by a selection box (window: fully inside; crossing: touched). */
  itemsInBox(box: Box, crossing: boolean): string[] {
    return this.pickItems((bbox, segs) => selects(box, crossing, bbox, segs));
  }

  /** Items picked by a lasso: bounding-box centre inside the polygon. */
  itemsInPolygon(poly: Pt[]): string[] {
    return this.pickItems((bbox) => lassoSelects(poly, bbox));
  }

  private pickItems(picks: (bbox: Box, segs?: [Pt, Pt][]) => boolean): string[] {
    const out: string[] = [];
    const d = this.doc;
    for (const s of d.symbols) if (picks(this.symbolBoxes.get(s.uuid)!)) out.push(s.uuid);
    for (const w of d.wires) {
      const segs = w.pts.slice(1).map((p, i) => [w.pts[i], p] as [Pt, Pt]);
      const b = emptyBox();
      w.pts.forEach((p) => boxAdd(b, p));
      if (picks(b, segs)) out.push(w.uuid);
    }
    for (const l of this.labels) if (picks(l.box)) out.push(l.label.uuid);
    for (const x of [...d.junctions, ...d.no_connects, ...d.texts, ...d.graphics, ...d.images, ...d.sheets]) {
      const b = this.boxOf(x.uuid);
      if (b && picks(b)) out.push(x.uuid);
    }
    return out;
  }

  /** Pin connection point or wire end near p (wire snapping). */
  snapPoint(p: Pt, tol: number): Pt | null {
    let best: Pt | null = null;
    let bd = tol;
    const consider = (q: Pt) => {
      const d = dist(p, q);
      if (d <= bd) {
        bd = d;
        best = q;
      }
    };
    for (const sym of this.doc.symbols) for (const pin of sym.pins) consider(pin.at);
    for (const w of this.doc.wires) {
      consider(w.pts[0]);
      consider(w.pts[w.pts.length - 1]);
    }
    for (const l of this.doc.labels) consider(l.at);
    return best;
  }

  /** Topmost item under world point p; tol is in mm (a few screen px). */
  hit(p: Pt, tol: number): Hit | null {
    const doc = this.doc;
    // 1) pin connection points and pin lines: the most specific target
    let best: Hit | null = null;
    let bestD = Infinity;
    for (const sym of doc.symbols) {
      const sb = this.symbolBoxes.get(sym.uuid)!;
      if (!boxContains(sb, p, tol + 1)) continue;
      sym.pins.forEach((pin, i) => {
        if (pin.hidden) return;
        const d = Math.min(dist(p, pin.at) * 0.7, distSeg(p, pin.at, pin.end));
        if (d <= tol && d < bestD) {
          bestD = d;
          best = { kind: "pin", uuid: sym.uuid, sym, pin: i, net: pin.net };
        }
      });
    }
    if (best) return best;
    // 2) labels
    for (let i = this.labels.length - 1; i >= 0; i--) {
      const l = this.labels[i];
      if (boxContains(l.box, p, tol)) return { kind: "label", uuid: l.label.uuid, net: l.label.net };
    }
    // 3) junctions, no-connect flags, then wires
    for (const j of doc.junctions) {
      if (dist(p, j.at) <= j.d / 2 + tol) return { kind: "junction", uuid: j.uuid, net: j.net };
    }
    for (const n of doc.no_connects) {
      if (dist(p, n.at) <= 0.7 + tol) return { kind: "no-connect", uuid: n.uuid, net: null };
    }
    for (const w of doc.wires) {
      for (let k = 1; k < w.pts.length; k++) {
        if (distSeg(p, w.pts[k - 1], w.pts[k]) <= w.w / 2 + tol) {
          return { kind: "wire", uuid: w.uuid, net: w.net };
        }
      }
    }
    // 4) symbol fields, then bodies (smallest body wins when nested)
    for (const f of this.fields) {
      if (boxContains(f.box, p, tol / 2)) return { kind: "symbol", uuid: f.sym.uuid, sym: f.sym, net: null };
    }
    let body: SymbolItem | null = null;
    let area = Infinity;
    for (const sym of doc.symbols) {
      const b = sym.bbox;
      if (!boxContains(b, p, tol)) continue;
      const a = (b[2] - b[0]) * (b[3] - b[1]);
      if (a < area) {
        area = a;
        body = sym;
      }
    }
    if (body) return { kind: "symbol", uuid: body.uuid, sym: body, net: null };
    // 5) drawings, sheets and notes
    for (let i = doc.graphics.length - 1; i >= 0; i--) {
      if (boxContains(graphicBox(doc.graphics[i]), p, tol)) return { kind: "graphic", uuid: doc.graphics[i].uuid, net: null };
    }
    for (let i = doc.images.length - 1; i >= 0; i--) {
      if (boxContains(imageBox(doc.images[i]), p, tol)) return { kind: "image", uuid: doc.images[i].uuid, net: null };
    }
    for (const s of doc.sheets) {
      const b: Box = [s.at[0], s.at[1], s.at[0] + s.size[0], s.at[1] + s.size[1]];
      if (boxContains(b, p, tol)) return { kind: "sheet", uuid: s.uuid, net: null };
    }
    for (const t of doc.texts) {
      const b = textBox(t.at, t.angle, t.jh, t.jv, this.m.width(displayText(t.text), t.size), t.size);
      if (boxContains(b, p, tol)) return { kind: "text", uuid: t.uuid, net: null };
    }
    return null;
  }
}

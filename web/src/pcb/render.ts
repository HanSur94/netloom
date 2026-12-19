// Canvas renderer for a resolved board. Layers are drawn back to front with
// the active side on top (inactive layers dimmed, like pcbnew); text is drawn
// in screen space so it stays crisp.

import type { Box, Footprint, PcbGraphic, PcbPad, PcbText, Pt, Track } from "../api/types";
import type { PcbDiffMarks } from "../app/gitDiff";
import { DIFF_COLORS } from "../core/diffColors";
import { boxesTouch } from "../core/geom";
import { EM_PER_CAP, FONT_FAMILY } from "../core/text";
import type { Viewport } from "../core/viewport";
import { isCrossing, normBox, SelBox } from "../editor/selection";
import { graphicBox, padCopper, PcbHit, PcbScene, textBox, trackPoints, zoneBox } from "./scene";
import { previewShape, ShapeKind } from "./shapes";
import { canonLayer, pcbTheme, PcbTheme } from "./theme";

export interface RoutePreview {
  points: Pt[]; // committed corners + live end
  layer: string;
  width: number;
  ok: boolean;
  vias: Pt[];
  /** The displaced position of the single-level shove candidate (ghost). */
  shoveTrack?: { a: Pt; b: Pt; na: Pt; nb: Pt; w: number } | null;
}

/** One mounting hole under the cursor: drill, courtyard, and whether the client sees a clash. */
export interface HolePreview { at: Pt; size: string; mm: number; r: number; clash: boolean }

export interface PcbViewState {
  hover: PcbHit | null;
  selected: PcbHit | null;
  net: string | null;
  layer: string; // active layer
  hidden: Set<string>; // hidden layers
  ratsnest: boolean;
  drag: { fp?: string; items?: Set<string>; dx: number; dy: number; ends?: Map<string, { a?: Pt; b?: Pt; at?: Pt }> } | null;
  sel: Set<string>; // every selected item (footprints, tracks, vias)
  box: SelBox | null; // selection rectangle being dragged
  lasso: Pt[] | null; // lasso polyline being dragged (world space)
  route: RoutePreview | null;
  /** In-progress board shape (ShapeTool). */
  shape: { kind: string; pts: Pt[]; at: Pt | null } | null;
  markers: { at: Pt; severity: string }[];
  flash: Map<string, number>; // uuid -> expiry (ms)
  /** Persistent revision-diff marks (read-only preview). */
  diff?: PcbDiffMarks | null;
  /** Measure tool: the ruler being dragged, or the last one. */
  ruler: { a: Pt; b: Pt } | null;
  /** Hole tool: the hole being placed, at the snapped cursor. */
  hole?: HolePreview | null;
  /** Grid origin moved by the user (view only); null = the board's (0, 0). */
  gridOrigin: Pt | null;
  /** Aux / drill origin saved in the board; null = (0, 0). */
  auxOrigin: Pt | null;
}

const MIN_TEXT_PX = 3.2;

import { rulerLabel } from "./measure";

/** The screen rectangle of a layer's `bounds` (board mm) under `vp`. */
export function boundsToScreen(vp: Viewport, b: [number, number, number, number]): { x: number; y: number; w: number; h: number } {
  const [x0, y0] = vp.toScreen([b[0], b[1]]);
  const [x1, y1] = vp.toScreen([b[2], b[3]]);
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

/** A Gerber layer image drawn over the board. */
export interface GerberOverlay { name: string; bounds: [number, number, number, number]; img: HTMLImageElement; visible: boolean }

const GERBER_ALPHA = 0.55;

export class PcbRenderer {
  /** Gerber layers of a fab job, drawn on top of the board; set by the PCB view. */
  gerber: GerberOverlay[] = [];
  private ctx: CanvasRenderingContext2D;
  private dpr = 1;
  private s = 1;
  private vp!: Viewport;
  private t: PcbTheme = pcbTheme();
  private st!: PcbViewState;

  constructor(private canvas: HTMLCanvasElement) {
    this.ctx = canvas.getContext("2d")!;
  }

  size() {
    return { w: this.canvas.clientWidth, h: this.canvas.clientHeight };
  }

  /** Origin markers and the ruler (screen space, on top of the board). */
  private origins(st: PcbViewState): void {
    const { ctx } = this;
    const cross = (at: Pt, color: string, tag: string) => {
      const [x, y] = this.vp.toScreen(at);
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(x - 10, y);
      ctx.lineTo(x + 10, y);
      ctx.moveTo(x, y - 10);
      ctx.lineTo(x, y + 10);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(x, y, 5, 0, Math.PI * 2);
      ctx.stroke();
      ctx.font = "600 10px ui-monospace, Menlo, monospace";
      ctx.textBaseline = "bottom";
      ctx.fillText(tag, x + 8, y - 6);
    };
    if (st.gridOrigin) cross(st.gridOrigin, this.t.select, "grid 0,0");
    if (st.auxOrigin) cross(st.auxOrigin, this.t.marker, "drill 0,0");
    const r = st.ruler;
    if (!r) return;
    const a = this.vp.toScreen(r.a);
    const b = this.vp.toScreen(r.b);
    ctx.strokeStyle = this.t.select;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(a[0], a[1]);
    ctx.lineTo(b[0], b[1]);
    ctx.stroke();
    const len = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    const nx = (-(b[1] - a[1]) / len) * 6;
    const ny = ((b[0] - a[0]) / len) * 6;
    ctx.beginPath();
    for (const p of [a, b]) {
      ctx.moveTo(p[0] - nx, p[1] - ny);
      ctx.lineTo(p[0] + nx, p[1] + ny);
    }
    ctx.stroke();
    const label = rulerLabel(r);
    ctx.font = "600 12px ui-monospace, Menlo, monospace";
    const w = ctx.measureText(label).width + 12;
    const mx = (a[0] + b[0]) / 2;
    const my = (a[1] + b[1]) / 2 - 16;
    ctx.fillStyle = "rgba(12, 16, 22, 0.88)";
    ctx.fillRect(mx - w / 2, my - 10, w, 20);
    ctx.fillStyle = "#e9ebee";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(label, mx, my);
    ctx.textAlign = "left";
  }

  draw(scene: PcbScene | null, vp: Viewport, st: PcbViewState): boolean {
    const { ctx, canvas } = this;
    this.t = pcbTheme();
    this.vp = vp;
    this.st = st;
    this.dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth;
    const H = canvas.clientHeight;
    const pw = Math.round(W * this.dpr);
    const ph = Math.round(H * this.dpr);
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = this.t.background;
    ctx.fillRect(0, 0, W, H);
    if (!scene) return false;
    this.s = vp.scale;
    const view = vp.visible(W, H);
    const doc = scene.doc;
    this.world();
    if (doc.outline_bbox) {
      const b = doc.outline_bbox;
      ctx.fillStyle = this.t.board;
      ctx.fillRect(b[0], b[1], b[2] - b[0], b[3] - b[1]);
    }
    this.grid(view);

    const visible = (l: string) => !st.hidden.has(canonLayer(l));
    const order = this.layerOrder(doc.layers.map((l) => l.name), st.layer, doc.copper);
    for (const layer of order) {
      if (!visible(layer)) continue;
      const active = layer === st.layer || !layer.endsWith(".Cu");
      ctx.globalAlpha = active ? 1 : 0.55;
      const color = this.t.layer(layer);
      for (const z of doc.zones) {
        for (const f of z.fills) {
          if (f.layer !== layer) continue;
          ctx.fillStyle = color;
          ctx.globalAlpha = (active ? 1 : 0.55) * 0.42;
          this.path(f.pts, true);
          ctx.fill();
          ctx.globalAlpha = active ? 1 : 0.55;
        }
      }
      for (const z of doc.zones) {
        if (!z.layers.includes(layer) || z.outline.length < 2) continue;
        ctx.strokeStyle = color;
        ctx.lineWidth = Math.max(this.px, 0.05);
        if (z.keepout) ctx.setLineDash([4 * this.px + 2, 3 * this.px + 2]);
        this.path(z.outline, true);
        ctx.stroke();
        if (z.keepout) ctx.setLineDash([]);
      }
      for (const g of doc.graphics) if (g.layer === layer) this.graphic(g, color);
      for (const fp of doc.footprints) {
        if (!boxesTouch(fp.bbox, view)) continue;
        this.withFp(fp, () => {
          for (const g of fp.graphics) if (g.layer === layer) this.graphic(g, color);
        });
      }
      if (layer.endsWith(".Cu")) {
        for (const t of doc.tracks) if (t.layer === layer) this.track(t, color);
        for (const fp of doc.footprints) {
          if (!boxesTouch(fp.bbox, view)) continue;
          this.withFp(fp, () => {
            for (const pad of fp.pads) {
              if (padCopper(pad, doc.copper).includes(layer)) {
                this.pad(pad, pad.type === "thru_hole" ? this.t.pth : color);
              }
            }
          });
        }
      }
    }
    ctx.globalAlpha = 1;
    // vias + holes above all copper
    for (const v of doc.vias) {
      const off = this.off(v.uuid);
      const moved = this.st.drag?.ends?.get(v.uuid)?.at;
      const at: Pt = moved ?? [v.at[0] + off[0], v.at[1] + off[1]];
      ctx.fillStyle = this.t.via;
      this.circle(at, v.d / 2);
      ctx.fillStyle = this.t.hole;
      this.circle(at, v.drill / 2);
    }
    for (const fp of doc.footprints) {
      if (!boxesTouch(fp.bbox, view)) continue;
      this.withFp(fp, () => {
        for (const pad of fp.pads) {
          if (!pad.drill) continue;
          ctx.fillStyle = this.t.hole;
          const r = Math.min(pad.drill[0], pad.drill[1]) / 2;
          this.circle(pad.at, r);
        }
      });
    }
    // net highlight on top of everything copper
    if (st.net) this.netHighlight(scene, st.net);
    // texts
    for (const layer of order) {
      if (!visible(layer)) continue;
      const color = this.t.layer(layer);
      for (const t of doc.texts) if (t.layer === layer) this.text(t, color, [0, 0]);
      for (const fp of doc.footprints) {
        if (!boxesTouch(fp.bbox, view)) continue;
        for (const t of fp.texts) if (t.layer === layer) this.text(t, color, this.fpOff(fp.uuid));
      }
    }
    this.padNumbers(scene, view);
    if (st.ratsnest) this.ratsnest(scene);
    this.route(st.route);
    this.holePreview(st.hole);
    this.shapeDraft(st);
    this.overlays(scene);
    return this.flashing();
  }

  private layerOrder(all: string[], active: string, copper: string[]): string[] {
    const front = active.startsWith("B.") ? "B." : "F.";
    const back = front === "F." ? "B." : "F.";
    const user = (prefix: string) => all.filter((l) => l.startsWith(prefix) && !l.endsWith(".Cu"));
    const cu = [...copper].reverse();
    if (front === "B.") cu.reverse();
    const out = [...user(back), ...cu.filter((l) => l !== active), active, ...user(front)];
    for (const l of all) if (!out.includes(l)) out.push(l);
    // Edge.Cuts last so the outline is always visible
    return out.filter((l) => l !== "Edge.Cuts").concat(all.includes("Edge.Cuts") ? ["Edge.Cuts"] : []);
  }

  // ---- transforms --------------------------------------------------------- //

  private world(): void {
    const d = this.dpr;
    this.ctx.setTransform(d * this.vp.scale, 0, 0, d * this.vp.scale, d * this.vp.ox, d * this.vp.oy);
  }

  private get px() {
    return 1 / this.s;
  }

  private off(uuid: string): Pt {
    const d = this.st.drag;
    return d && d.items?.has(uuid) ? [d.dx, d.dy] : [0, 0];
  }

  /** Drag offset of a footprint (moved alone or as part of a selection). */
  private fpOff(uuid: string): Pt {
    const d = this.st.drag;
    return d && (d.fp === uuid || d.items?.has(uuid)) ? [d.dx, d.dy] : [0, 0];
  }

  private withFp(fp: Footprint, fn: () => void): void {
    const d = this.st.drag;
    if (d && (d.fp === fp.uuid || d.items?.has(fp.uuid))) {
      this.ctx.save();
      this.ctx.translate(d.dx, d.dy);
      fn();
      this.ctx.restore();
    } else fn();
  }

  // ---- primitives --------------------------------------------------------- //

  private path(pts: Pt[], close: boolean): void {
    const { ctx } = this;
    ctx.beginPath();
    pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
    if (close) ctx.closePath();
  }

  private circle(c: Pt, r: number): void {
    this.ctx.beginPath();
    this.ctx.arc(c[0], c[1], Math.max(r, this.px * 0.6), 0, Math.PI * 2);
    this.ctx.fill();
  }

  private graphic(g: PcbGraphic, color: string): void {
    const { ctx } = this;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = Math.max(g.w, this.px);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    if (g.t === "circle" && g.c && g.r !== undefined) {
      ctx.beginPath();
      ctx.arc(g.c[0], g.c[1], g.r, 0, Math.PI * 2);
      if (g.filled) ctx.fill();
      ctx.stroke();
      return;
    }
    const pts = g.pts || [];
    if (!pts.length) return;
    if (g.t === "bezier" && pts.length === 4) {
      ctx.beginPath();
      ctx.moveTo(pts[0][0], pts[0][1]);
      ctx.bezierCurveTo(pts[1][0], pts[1][1], pts[2][0], pts[2][1], pts[3][0], pts[3][1]);
      ctx.stroke();
      return;
    }
    this.path(pts, g.t === "polygon");
    if (g.filled && g.t === "polygon") ctx.fill();
    if (g.w > 0 || !g.filled) ctx.stroke();
  }

  private track(t: Track, color: string): void {
    const { ctx } = this;
    const off = this.off(t.uuid);
    const ends = this.st.drag?.ends?.get(t.uuid);
    const sel = this.st.selected?.uuid === t.uuid;
    ctx.strokeStyle = sel ? this.t.select : color;
    ctx.lineWidth = Math.max(t.w, this.px);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    const base = trackPoints(t);
    const pts = ends
      ? base.map((p, i) => (i === 0 && ends.a ? ends.a : i === base.length - 1 && ends.b ? ends.b : p) as Pt)
      : base.map((p) => [p[0] + off[0], p[1] + off[1]] as Pt);
    this.path(pts, false);
    ctx.stroke();
  }

  private pad(pad: PcbPad, color: string): void {
    const { ctx } = this;
    ctx.fillStyle = color;
    if (pad.circle) {
      this.circle(pad.circle[0], pad.circle[1]);
      return;
    }
    for (const poly of pad.polys) {
      this.path(poly, true);
      ctx.fill();
    }
  }

  private grid(view: [number, number, number, number]): void {
    let g = 1;
    while (g * this.s < 10) g *= 2.5;
    const nx = (view[2] - view[0]) / g;
    const ny = (view[3] - view[1]) / g;
    if (nx * ny > 40000) return;
    const { ctx } = this;
    ctx.fillStyle = this.t.grid;
    const d = 1.2 * this.px;
    for (let x = Math.ceil(view[0] / g) * g; x <= view[2]; x += g) {
      for (let y = Math.ceil(view[1] / g) * g; y <= view[3]; y += g) ctx.fillRect(x - d / 2, y - d / 2, d, d);
    }
  }

  private netHighlight(scene: PcbScene, net: string): void {
    const { ctx } = this;
    const doc = scene.doc;
    ctx.globalAlpha = 0.85;
    for (const t of doc.tracks) if (t.net === net && !this.st.hidden.has(canonLayer(t.layer))) this.track(t, this.t.net);
    for (const fp of doc.footprints) {
      this.withFp(fp, () => {
        for (const pad of fp.pads) if (pad.net === net) this.pad(pad, this.t.net);
      });
    }
    ctx.fillStyle = this.t.net;
    for (const v of doc.vias) if (v.net === net) this.circle(v.at, v.d / 2);
    ctx.globalAlpha = 1;
  }

  private ratsnest(scene: PcbScene): void {
    const { ctx } = this;
    ctx.strokeStyle = this.t.ratsnest;
    ctx.lineWidth = this.px;
    ctx.setLineDash([]);
    ctx.beginPath();
    for (const w of scene.doc.ratsnest) {
      ctx.moveTo(w.a[0], w.a[1]);
      ctx.lineTo(w.b[0], w.b[1]);
    }
    ctx.stroke();
  }

  /** Dashed rubber band for the shape being drawn. */
  private shapeDraft(st: PcbViewState): void {
    const d = st.shape;
    if (!d) return;
    const p = previewShape(d.kind as ShapeKind, d.pts, d.at);
    if (!p) return;
    const { ctx } = this;
    ctx.save();
    ctx.strokeStyle = this.t.layer(st.layer);
    ctx.globalAlpha = 0.9;
    ctx.lineWidth = this.px * 1.5;
    ctx.setLineDash([this.px * 4, this.px * 3]);
    if (p.circle) {
      ctx.beginPath();
      ctx.arc(p.circle.c[0], p.circle.c[1], Math.max(p.circle.r, this.px), 0, Math.PI * 2);
      ctx.stroke();
    } else if (p.pts.length >= 2) {
      this.path(p.pts, p.closed);
      ctx.stroke();
    }
    ctx.setLineDash([]);
    ctx.restore();
  }

  /** The hole being placed: dashed courtyard, drill, crosshair and a tag (screen space). */
  private holePreview(h: HolePreview | null | undefined): void {
    if (!h) return;
    const { ctx } = this;
    const [x, y] = this.vp.toScreen(h.at);
    const color = h.clash ? this.t.bad : this.t.select;
    const s = this.vp.scale;
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.setLineDash([6, 4]);
    ctx.beginPath();
    ctx.arc(x, y, h.r * s, 0, Math.PI * 2);
    ctx.globalAlpha = 0.1;
    ctx.fill();
    ctx.globalAlpha = 1;
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.lineWidth = 2;
    ctx.fillStyle = this.t.hole;
    ctx.beginPath();
    ctx.arc(x, y, (h.mm / 2) * s, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x - 8, y);
    ctx.lineTo(x + 8, y);
    ctx.moveTo(x, y - 8);
    ctx.lineTo(x, y + 8);
    ctx.stroke();
    const text = `${h.size} · ${h.clash ? "clash" : `${h.mm.toFixed(1)} mm`}`;
    ctx.font = "11px ui-monospace, Menlo, monospace";
    const w = ctx.measureText(text).width + 14;
    const bx = x + 46;
    const by = y - 44 - 11;
    ctx.fillStyle = "rgba(12, 16, 22, 0.88)";
    ctx.beginPath();
    ctx.roundRect(bx, by, w, 22, 5);
    ctx.fill();
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = "#e9ebee";
    ctx.textBaseline = "middle";
    ctx.fillText(text, bx + 7, by + 11);
    ctx.restore();
  }

  private route(r: RoutePreview | null): void {
    if (!r || r.points.length < 2) return;
    const { ctx } = this;
    ctx.globalAlpha = 0.8;
    ctx.strokeStyle = r.ok ? this.t.layer(r.layer) : this.t.bad;
    ctx.lineWidth = Math.max(r.width, this.px);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    this.path(r.points, false);
    ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.strokeStyle = this.t.select;
    ctx.lineWidth = this.px;
    this.path(r.points, false);
    ctx.stroke();
    ctx.fillStyle = this.t.via;
    for (const v of r.vias) this.circle(v, 0.3);
    if (r.shoveTrack) {
      const g = r.shoveTrack;
      ctx.globalAlpha = 0.35;
      ctx.strokeStyle = this.t.select;
      ctx.lineWidth = Math.max(g.w, this.px);
      this.path([g.a, g.b], false);
      ctx.stroke();
      ctx.globalAlpha = 0.9;
      ctx.setLineDash([this.px * 3, this.px * 2]);
      this.path([g.na, g.nb], false);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.globalAlpha = 1;
    }
  }

  // ---- text --------------------------------------------------------------- //

  private text(t: PcbText, color: string, off: Pt): void {
    const cap = t.size * this.s;
    if (cap < MIN_TEXT_PX || !t.text) return;
    const { ctx } = this;
    const [sx, sy] = this.vp.toScreen([t.at[0] + off[0], t.at[1] + off[1]]);
    let angle = t.angle;
    if (angle > 90 && angle <= 270) angle -= 180; // keep upright (pcbnew default)
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.translate(sx, sy);
    ctx.rotate((-angle * Math.PI) / 180);
    if (t.mirror) ctx.scale(-1, 1);
    ctx.font = `${cap * EM_PER_CAP}px ${FONT_FAMILY}`;
    ctx.fillStyle = color;
    ctx.textAlign = t.jh;
    ctx.textBaseline = "alphabetic";
    const base = t.jv === "top" ? cap : t.jv === "center" ? cap / 2 : 0;
    t.text.split("\n").forEach((line, i) => ctx.fillText(line, 0, base + i * cap * 1.6));
    ctx.restore();
  }

  private padNumbers(scene: PcbScene, view: [number, number, number, number]): void {
    const { ctx } = this;
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = this.t.dark ? "rgba(255,255,255,0.92)" : "rgba(0,0,0,0.85)";
    for (const fp of scene.doc.footprints) {
      if (!boxesTouch(fp.bbox, view)) continue;
      const off = this.fpOff(fp.uuid);
      for (const pad of fp.pads) {
        const size = Math.min(pad.size[0], pad.size[1]) * this.s;
        if (size < 14 || !pad.number) continue;
        const [x, y] = this.vp.toScreen([pad.at[0] + off[0], pad.at[1] + off[1]]);
        const label = size > 40 && pad.net ? `${pad.number} ${pad.net}` : pad.number;
        ctx.font = `${Math.min(size * 0.45, 14)}px ${FONT_FAMILY}`;
        ctx.fillText(label.length > 18 ? label.slice(0, 17) + "…" : label, x, y);
      }
    }
    ctx.restore();
  }

  // ---- overlays ----------------------------------------------------------- //

  private overlays(scene: PcbScene): void {
    const { ctx } = this;
    const st = this.st;
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.globalAlpha = GERBER_ALPHA;
    for (const g of this.gerber) {
      if (!g.visible || !g.img.complete || !g.img.naturalWidth) continue;
      const r = boundsToScreen(this.vp, g.bounds);
      ctx.drawImage(g.img, r.x, r.y, r.w, r.h);
    }
    ctx.globalAlpha = 1;
    const outline = (hit: PcbHit | null, color: string, dashed: boolean) => {
      if (!hit) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = dashed ? 1 : 1.6;
      ctx.setLineDash(dashed ? [4, 3] : []);
      let box: [number, number, number, number] | null = null;
      if (hit.kind === "footprint" && hit.fp) box = hit.fp.courtyard ?? hit.fp.bbox;
      if (hit.kind === "pad" && hit.pad) {
        const p = hit.pad;
        const r = Math.max(p.size[0], p.size[1]) / 2;
        box = [p.at[0] - r, p.at[1] - r, p.at[0] + r, p.at[1] + r];
      }
      if (hit.kind === "via" && hit.via) {
        const r = hit.via.d / 2;
        box = [hit.via.at[0] - r, hit.via.at[1] - r, hit.via.at[0] + r, hit.via.at[1] + r];
      }
      if (hit.kind === "track" && hit.track) {
        const pts = trackPoints(hit.track);
        const xs = pts.map((p) => p[0]);
        const ys = pts.map((p) => p[1]);
        const hw = hit.track.w / 2;
        box = [Math.min(...xs) - hw, Math.min(...ys) - hw, Math.max(...xs) + hw, Math.max(...ys) + hw];
      }
      if (!box) return;
      const off = st.drag && (st.drag.fp === hit.uuid || st.drag.items?.has(hit.uuid)) ? [st.drag.dx, st.drag.dy] : [0, 0];
      const a = this.vp.toScreen([box[0] + off[0], box[1] + off[1]]);
      const b = this.vp.toScreen([box[2] + off[0], box[3] + off[1]]);
      ctx.strokeRect(a[0] - 3, a[1] - 3, b[0] - a[0] + 6, b[1] - a[1] + 6);
    };
    if (st.hover && st.hover.uuid !== st.selected?.uuid) outline(st.hover, this.t.hover, true);
    outline(st.selected, this.t.select, false);
    ctx.setLineDash([]);
    // the rest of a multi-selection
    ctx.strokeStyle = this.t.select;
    ctx.lineWidth = 1.6;
    for (const u of st.sel) {
      if (st.selected?.uuid === u) continue;
      const box = flashBox(scene, u);
      if (!box) continue;
      const off = this.fpOff(u);
      const a = this.vp.toScreen([box[0] + off[0], box[1] + off[1]]);
      const b = this.vp.toScreen([box[2] + off[0], box[3] + off[1]]);
      ctx.strokeRect(a[0] - 3, a[1] - 3, b[0] - a[0] + 6, b[1] - a[1] + 6);
    }
    if (st.box) {
      const r = normBox(st.box);
      const a = this.vp.toScreen([r[0], r[1]]);
      const b = this.vp.toScreen([r[2], r[3]]);
      const crossing = isCrossing(st.box);
      ctx.setLineDash(crossing ? [5, 4] : []);
      ctx.strokeStyle = crossing ? "#3fbf7f" : this.t.select;
      ctx.fillStyle = crossing ? "rgba(60, 190, 120, 0.08)" : "rgba(90, 160, 255, 0.08)";
      ctx.lineWidth = 1;
      ctx.fillRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
      ctx.strokeRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
      ctx.setLineDash([]);
    }
    // the lasso: the pointer path, closed back to its start
    if (st.lasso && st.lasso.length > 1) {
      ctx.beginPath();
      st.lasso.forEach((p, i) => {
        const [x, y] = this.vp.toScreen(p);
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      ctx.closePath();
      ctx.fillStyle = "rgba(90, 160, 255, 0.08)";
      ctx.strokeStyle = this.t.select;
      ctx.lineWidth = 1;
      ctx.setLineDash([5, 4]);
      ctx.fill();
      ctx.stroke();
      ctx.setLineDash([]);
    }
    this.origins(st);
    for (const m of st.markers) {
      const [x, y] = this.vp.toScreen(m.at);
      ctx.strokeStyle = this.t.marker;
      ctx.fillStyle = m.severity === "error" ? this.t.marker : "rgba(255,180,0,0.9)";
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + 7, y - 12);
      ctx.lineTo(x - 7, y - 12);
      ctx.closePath();
      ctx.fill();
    }
    if (st.diff) this.diffMarks(scene, st.diff);
    // flashes: items an agent just changed
    const now = performance.now();
    for (const [uuid, until] of st.flash) {
      const left = until - now;
      if (left <= 0) continue;
      const box = flashBox(scene, uuid);
      if (!box) continue;
      const a = this.vp.toScreen([box[0], box[1]]);
      const b = this.vp.toScreen([box[2], box[3]]);
      const pulse = 0.5 + 0.5 * Math.sin(now / 120);
      ctx.globalAlpha = Math.min(1, left / 600) * (0.5 + 0.5 * pulse);
      ctx.strokeStyle = this.t.changed;
      ctx.lineWidth = 2.5;
      ctx.strokeRect(a[0] - 5, a[1] - 5, b[0] - a[0] + 10, b[1] - a[1] + 10);
    }
    ctx.restore();
  }

  /** Revision diff: removed items as ghosts at their old position, then a box per added / changed / removed item. */
  private diffMarks(scene: PcbScene, d: PcbDiffMarks): void {
    const { ctx } = this;
    const g = d.ghosts;
    const boxes: [Box | null, string, boolean][] = [];
    for (const u of d.added) boxes.push([flashBox(scene, u), DIFF_COLORS.added, false]);
    for (const u of d.changed) boxes.push([flashBox(scene, u), DIFF_COLORS.changed, false]);
    ctx.save();
    ctx.globalAlpha = 0.55;
    ctx.strokeStyle = DIFF_COLORS.removed;
    ctx.lineCap = "round";
    for (const t of g.tracks) {
      const pts = trackPoints(t);
      ctx.lineWidth = Math.max(1.5, t.w * this.vp.scale);
      ctx.beginPath();
      pts.forEach((p, i) => {
        const [x, y] = this.vp.toScreen(p);
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      ctx.stroke();
      boxes.push([[Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1])), Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))], DIFF_COLORS.removed, true]);
    }
    ctx.lineWidth = 1.5;
    for (const v of g.vias) {
      const [x, y] = this.vp.toScreen(v.at);
      ctx.beginPath();
      ctx.arc(x, y, Math.max(2, (v.d / 2) * this.vp.scale), 0, Math.PI * 2);
      ctx.stroke();
      boxes.push([[v.at[0] - v.d / 2, v.at[1] - v.d / 2, v.at[0] + v.d / 2, v.at[1] + v.d / 2], DIFF_COLORS.removed, true]);
    }
    const path = (pts: Pt[], close: boolean) => {
      if (pts.length < 2) return;
      ctx.beginPath();
      pts.forEach((p, i) => {
        const [x, y] = this.vp.toScreen(p);
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      if (close) ctx.closePath();
      ctx.stroke();
    };
    for (const gr of g.graphics ?? []) {
      if (gr.t === "circle" && gr.c && gr.r !== undefined) {
        const [x, y] = this.vp.toScreen(gr.c);
        ctx.beginPath();
        ctx.arc(x, y, Math.max(1, gr.r * this.vp.scale), 0, Math.PI * 2);
        ctx.stroke();
      } else path(gr.pts ?? [], gr.t === "polygon");
      boxes.push([graphicBox(gr), DIFF_COLORS.removed, true]);
    }
    for (const z of g.zones ?? []) {
      path(z.outline, true);
      boxes.push([zoneBox(z), DIFF_COLORS.removed, true]);
    }
    for (const tx of g.texts ?? []) boxes.push([textBox(tx), DIFF_COLORS.removed, true]);
    for (const fp of g.footprints) {
      boxes.push([fp.courtyard ?? fp.bbox, DIFF_COLORS.removed, true]);
      for (const pad of fp.pads) {
        const [x, y] = this.vp.toScreen(pad.at);
        ctx.strokeRect(x - 2, y - 2, 4, 4);
      }
    }
    ctx.globalAlpha = 1;
    ctx.lineWidth = 2;
    for (const [box, color, dashed] of boxes) {
      if (!box) continue;
      const a = this.vp.toScreen([box[0], box[1]]);
      const b = this.vp.toScreen([box[2], box[3]]);
      ctx.strokeStyle = color;
      ctx.setLineDash(dashed ? [5, 4] : []);
      ctx.strokeRect(a[0] - 4, a[1] - 4, b[0] - a[0] + 8, b[1] - a[1] + 8);
    }
    ctx.restore();
  }

  private flashing(): boolean {
    const now = performance.now();
    for (const until of this.st.flash.values()) if (until > now) return true;
    return false;
  }
}

export function flashBox(scene: PcbScene, uuid: string): [number, number, number, number] | null {
  const fp = scene.fpByUuid.get(uuid);
  if (fp) return fp.courtyard ?? fp.bbox;
  const t = scene.doc.tracks.find((x) => x.uuid === uuid);
  if (t) {
    const pts = trackPoints(t);
    return [Math.min(...pts.map((p) => p[0])), Math.min(...pts.map((p) => p[1])), Math.max(...pts.map((p) => p[0])), Math.max(...pts.map((p) => p[1]))];
  }
  const v = scene.doc.vias.find((x) => x.uuid === uuid);
  if (v) return [v.at[0] - v.d / 2, v.at[1] - v.d / 2, v.at[0] + v.d / 2, v.at[1] + v.d / 2];
  const z = scene.doc.zones.find((x) => x.uuid === uuid);
  const zb = z ? zoneBox(z) : null;
  if (zb) return zb;
  const g = scene.doc.graphics.find((x) => x.uuid === uuid);
  const gb = g ? graphicBox(g) : null;
  if (gb) return gb;
  const tx = scene.doc.texts.find((x) => x.uuid === uuid);
  if (tx) return textBox(tx);
  return null;
}

// Canvas renderer for a resolved schematic. Geometry is drawn in world
// space (mm) under the camera transform; text is drawn in screen space so it
// stays crisp, and is skipped when it would be unreadably small.

import type { Box, HJust, ImageItem, Prim, Pt, SymbolItem, VJust } from "../api/types";
import { arcCircle, boxesTouch, distSeg } from "../core/geom";
import { displayText, EM_PER_CAP, FONT_FAMILY } from "../core/text";
import type { Viewport } from "../core/viewport";
import { isCrossing, normBox, SelBox } from "../editor/selection";
import type { SchDiffMarks } from "../app/gitDiff";
import { DIFF_COLORS } from "../core/diffColors";
import { graphicBox, imageSize } from "./scene";
import type { Hit, SchScene } from "./scene";
import { schTheme, Theme } from "./theme";

let theme: Theme = schTheme();

export interface ViewState {
  hover: Hit | null;
  selected: Hit | null;
  net: number | null; // highlighted net id
  drag: Drag | null; // items + attached pins being dragged
  sel: Set<string>; // every selected item (selected = the primary one)
  box: SelBox | null; // selection rectangle being dragged
  lasso: Pt[] | null; // lasso polyline being dragged (world space)
  ghost: SymbolItem | null; // symbol being placed (world space)
  wire: Pt[] | null; // wire being drawn
  graphic: Prim | null; // drawing / bus preview
  flash: Map<string, number>; // uuid -> expiry (performance.now ms)
  diff?: SchDiffMarks | null; // persistent revision-diff marks (read-only preview)
  markers: { at: Pt; severity: string }[]; // ERC
  netColors?: Map<number, string>; // probed nets (simulation)
  preview?: { lines: Pt[][]; cuts: Pt[][]; marks: Pt[]; notes: { at: Pt; text: string; dir?: string }[] } | null; // review list ghost
  pins?: { at: Pt; n: number; resolved: boolean; active: boolean }[]; // comment pins
  tags?: Tag[]; // value call-outs pinned to world points (simulation)
}

export interface Drag {
  uuids: Set<string>;
  dx: number;
  dy: number;
  connections: Pt[];
  /** The server's routing for an offset (preview-move): drawn while it matches dx / dy. */
  routed?: { dx: number; dy: number; wires: Map<string, Pt[]>; extra: Pt[][]; junctions: Pt[] } | null;
}

export interface Tag {
  at: Pt;
  text: string;
  color: string;
}

const MIN_TEXT_PX = 3.2;
const TAG_FONT = "ui-monospace, SFMono-Regular, Menlo, monospace"; // below this cap height, text is not drawn
const GRID = 1.27;

interface DrawText {
  text: string;
  at: Pt;
  angle: number;
  size: number;
  jh: HJust;
  jv: VJust;
}

export class SchRenderer {
  private ctx: CanvasRenderingContext2D;
  private dpr = 1;
  private w = 0;
  private h = 0;
  private s = 1;
  private images = new Map<string, { data: string; img: HTMLImageElement }>();
  private vp!: Viewport;
  private st!: ViewState;

  constructor(private canvas: HTMLCanvasElement, private invalidate: () => void) {
    this.ctx = canvas.getContext("2d")!;
  }

  size(): { w: number; h: number } {
    return { w: this.canvas.clientWidth, h: this.canvas.clientHeight };
  }

  /** Draw one frame; true while a change flash is still animating. */
  draw(scene: SchScene | null, vp: Viewport, st: ViewState): boolean {
    const { ctx, canvas } = this;
    theme = schTheme();
    this.dpr = window.devicePixelRatio || 1;
    this.w = canvas.clientWidth;
    this.h = canvas.clientHeight;
    const pw = Math.round(this.w * this.dpr);
    const ph = Math.round(this.h * this.dpr);
    if (canvas.width !== pw || canvas.height !== ph) {
      canvas.width = pw;
      canvas.height = ph;
    }
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.fillStyle = theme.background;
    ctx.fillRect(0, 0, this.w, this.h);
    if (!scene) return false;
    this.st = st;
    this.s = vp.scale;
    this.vp = vp;
    const view = vp.visible(this.w, this.h);
    this.world(vp);
    this.paper(scene);
    this.grid(view);
    const doc = scene.doc;
    for (const g of doc.graphics) {
      const [ox, oy] = this.dragOff(g.uuid);
      this.ctx.save();
      this.ctx.translate(ox, oy);
      this.prim(g, theme.note);
      this.ctx.restore();
    }
    for (const i of doc.images) this.image(i);
    if (st.graphic) this.prim(st.graphic, theme.ghost, "transparent");
    for (const s of doc.sheets) this.sheet(s);
    const probed = (net: number | null) => (net !== null ? st.netColors?.get(net) : undefined);
    const routed = st.drag?.routed && st.drag.routed.dx === st.drag.dx && st.drag.routed.dy === st.drag.dy ? st.drag.routed : null;
    for (const w of doc.wires) {
      const on = st.net !== null && w.net === st.net;
      const pc = probed(w.net);
      const color = on ? theme.net : pc ?? (w.kind === "wire" ? theme.wire : theme.bus);
      const pts = routed && w.kind === "wire" ? routed.wires.get(w.uuid) : this.dragWire(scene, w);
      if (pts) this.polyline(pts, on || pc ? Math.max(w.w, 0.1524) * 2 : w.w, color);
    }
    if (st.drag) for (const link of routed ? routed.extra : this.dragLinks(scene)) this.polyline(link, 0.1524, theme.wire);
    for (const sym of doc.symbols) {
      if (!boxesTouch(scene.symbolBoxes.get(sym.uuid)!, view)) continue;
      this.symbol(sym, st);
    }
    if (routed) {
      this.ctx.fillStyle = theme.junction;
      const r = (doc.junctions[0]?.d ?? 0.9144) / 2; // KiCad's default dot: 36 mil
      for (const at of routed.junctions) this.circle(at, r, true);
    }
    for (const j of routed ? [] : doc.junctions) {
      this.ctx.fillStyle = st.net !== null && j.net === st.net ? theme.net : probed(j.net) ?? theme.junction;
      const [ox, oy] = this.dragOff(j.uuid);
      this.circle([j.at[0] + ox, j.at[1] + oy], j.d / 2, true);
    }
    for (const n of doc.no_connects) {
      const [ox, oy] = this.dragOff(n.uuid);
      this.noConnect([n.at[0] + ox, n.at[1] + oy]);
    }
    for (const l of scene.labels) {
      if (!boxesTouch(l.box, view)) continue;
      const on = st.net !== null && l.label.net === st.net;
      const color = on ? theme.net : labelColor(l.label.kind);
      const [ox, oy] = this.dragOff(l.label.uuid);
      if (l.outline) this.outline(ox || oy ? l.outline.map((p) => [p[0] + ox, p[1] + oy] as Pt) : l.outline, color);
    }
    // --- text pass (screen space) ---
    for (const sym of doc.symbols) {
      if (!boxesTouch(scene.symbolBoxes.get(sym.uuid)!, view)) continue;
      this.symbolText(sym);
    }
    for (const l of scene.labels) {
      if (!boxesTouch(l.box, view)) continue;
      const on = st.net !== null && l.label.net === st.net;
      this.text({ text: l.label.text, size: l.label.size, ...l.text }, on ? theme.net : labelColor(l.label.kind), false, this.dragOff(l.label.uuid));
    }
    for (const t of doc.texts) if (!t.hidden) this.text(t, theme.note, false, this.dragOff(t.uuid));
    for (const s of doc.sheets) {
      for (const f of s.fields) if (!f.hidden) this.text(f, theme.sheet);
      for (const p of s.pins) {
        // pins sit on the sheet edge and point out; their names read inward
        const jh = p.spin === 0 || p.spin === 90 ? "right" : "left";
        const pad = p.size * 0.6;
        const inward: Pt = p.spin === 0 ? [-pad, 0] : p.spin === 180 ? [pad, 0] : p.spin === 90 ? [0, pad] : [0, -pad];
        this.text(
          { text: p.name, at: [p.at[0] + inward[0], p.at[1] + inward[1]], angle: p.spin % 180 === 0 ? 0 : 90, size: p.size, jh, jv: "center" },
          theme.sheet,
        );
      }
    }
    if (st.ghost) this.ghost(st.ghost);
    if (st.wire && st.wire.length > 1) {
      this.world(vp);
      this.ctx.setLineDash([0.6, 0.4]);
      this.polyline(st.wire, 0.1524, theme.wire);
      this.ctx.setLineDash([]);
    }
    this.overlays(scene, vp, st);
    this.review(vp, st);
    if (st.diff) this.diffMarks(scene, vp, st.diff);
    return this.flashing(scene, vp, st);
  }

  private ghost(sym: SymbolItem): void {
    this.world(this.vp);
    this.ctx.globalAlpha = 0.75;
    for (const g of sym.graphics) this.prim(g, theme.ghost, "transparent");
    for (const pin of sym.pins) if (!pin.hidden) this.polyline([pin.at, pin.end], 0.1524, theme.ghost);
    this.ctx.globalAlpha = 1;
    for (const t of sym.pin_texts) this.text(t, theme.ghost);
    for (const f of sym.fields) if (!f.hidden) this.text(f, theme.ghost);
  }

  /** Revision diff: removed items as ghosts at their old position, then a box per added / changed / removed item. */
  private diffMarks(scene: SchScene, vp: Viewport, d: SchDiffMarks): void {
    const { ctx } = this;
    const g = d.ghosts;
    this.world(vp);
    ctx.globalAlpha = 0.55;
    for (const s of g.symbols) {
      for (const p of s.graphics) this.prim(p, DIFF_COLORS.removed, "transparent");
      for (const pin of s.pins) if (!pin.hidden) this.polyline([pin.at, pin.end], 0.1524, DIFF_COLORS.removed);
    }
    for (const w of g.wires) this.polyline(w.pts, Math.max(w.w, 0.1524), DIFF_COLORS.removed);
    ctx.globalAlpha = 1;
    const boxes: [Box | null, string, boolean][] = [];
    for (const u of d.added) boxes.push([scene.boxOf(u), DIFF_COLORS.added, false]);
    for (const u of d.changed) boxes.push([scene.boxOf(u), DIFF_COLORS.changed, false]);
    for (const it of [...g.symbols, ...g.wires, ...g.labels, ...g.drawings]) boxes.push([ghostBox(it), DIFF_COLORS.removed, true]);
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.lineWidth = 2;
    for (const [box, color, dashed] of boxes) {
      if (!box) continue;
      const a = vp.toScreen([box[0], box[1]]);
      const b = vp.toScreen([box[2], box[3]]);
      ctx.strokeStyle = color;
      ctx.setLineDash(dashed ? [5, 4] : []);
      ctx.strokeRect(a[0] - 4, a[1] - 4, b[0] - a[0] + 8, b[1] - a[1] + 8);
    }
    ctx.restore();
  }

  private flashing(scene: SchScene, vp: Viewport, st: ViewState): boolean {
    const now = performance.now();
    let live = false;
    const { ctx } = this;
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    for (const [uuid, until] of st.flash) {
      const left = until - now;
      if (left <= 0) continue;
      live = true;
      const box = scene.boxOf(uuid);
      if (!box) continue;
      const a = vp.toScreen([box[0], box[1]]);
      const b = vp.toScreen([box[2], box[3]]);
      ctx.globalAlpha = Math.min(1, left / 600) * (0.55 + 0.45 * Math.sin(now / 120));
      ctx.strokeStyle = theme.changed;
      ctx.lineWidth = 2.5;
      ctx.strokeRect(a[0] - 5, a[1] - 5, b[0] - a[0] + 10, b[1] - a[1] + 10);
    }
    ctx.globalAlpha = 1;
    for (const m of st.markers) {
      const [x, y] = vp.toScreen(m.at);
      ctx.fillStyle = m.severity === "error" ? theme.missing : "rgba(230,160,0,0.95)";
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + 7, y - 12);
      ctx.lineTo(x - 7, y - 12);
      ctx.closePath();
      ctx.fill();
    }
    ctx.restore();
    return live;
  }

  /** Ghost of a review list (auto-connect, cleanup) and the comment pins. */
  private review(vp: Viewport, st: ViewState): void {
    const { ctx } = this;
    const pv = st.preview;
    if (pv) {
      this.world(vp);
      ctx.setLineDash([0.6, 0.4]);
      for (const l of pv.lines) this.polyline(l, 0.25, theme.ghost);
      for (const l of pv.cuts) this.polyline(l, 0.4, theme.missing);
      ctx.setLineDash([]);
    }
    if (!pv && !st.pins?.length) return;
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    if (pv) {
      for (const m of pv.marks) {
        const [x, y] = vp.toScreen(m);
        ctx.strokeStyle = theme.missing;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(x, y, 6, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.font = "600 11px ui-monospace, Menlo, monospace";
      ctx.textBaseline = "bottom";
      ctx.fillStyle = theme.ghost;
      for (const n of pv.notes) {
        const [x, y] = vp.toScreen(n.at);
        // text extends the way the written label does; no dir = at the pin end
        if (n.dir === "left") { ctx.textAlign = "right"; ctx.fillText(n.text, x - 4, y - 4); }
        else if (n.dir === "up") { ctx.textAlign = "left"; ctx.fillText(n.text, x + 4, y - 8); }
        else if (n.dir === "down") { ctx.textAlign = "left"; ctx.fillText(n.text, x + 4, y + 14); }
        else { ctx.textAlign = "left"; ctx.fillText(n.text, x + 8, y - 4); }
      }
    }
    for (const p of st.pins ?? []) {
      const [x, y] = vp.toScreen(p.at);
      ctx.globalAlpha = p.resolved ? 0.45 : 1;
      ctx.fillStyle = p.active ? theme.net : theme.changed;
      ctx.beginPath();
      ctx.arc(x, y - 10, 9, 0, Math.PI * 2);
      ctx.moveTo(x - 5, y - 3);
      ctx.lineTo(x, y + 2);
      ctx.lineTo(x + 5, y - 3);
      ctx.fill();
      ctx.fillStyle = "#0b1220";
      ctx.font = "600 10px ui-monospace, Menlo, monospace";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(String(p.n), x, y - 10);
      ctx.textAlign = "left";
      ctx.globalAlpha = 1;
    }
    ctx.restore();
  }

  // ---- transforms ------------------------------------------------------ //

  private world(vp: Viewport): void {
    const d = this.dpr;
    this.ctx.setTransform(d * vp.scale, 0, 0, d * vp.scale, d * vp.ox, d * vp.oy);
  }

  private get px(): number {
    return 1 / this.s; // one CSS pixel in mm
  }

  // ---- primitives (world) ---------------------------------------------- //

  private lw(w: number): number {
    return Math.max(w, this.px);
  }

  private polyline(pts: Pt[], w: number, color: string): void {
    const { ctx } = this;
    ctx.strokeStyle = color;
    ctx.lineWidth = this.lw(w);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
    ctx.stroke();
  }

  private circle(c: Pt, r: number, fill: boolean): void {
    this.ctx.beginPath();
    this.ctx.arc(c[0], c[1], Math.max(r, this.px), 0, Math.PI * 2);
    if (fill) this.ctx.fill();
    else this.ctx.stroke();
  }

  private outline(pts: Pt[], color: string): void {
    const { ctx } = this;
    ctx.strokeStyle = color;
    ctx.lineWidth = this.lw(0.1524);
    ctx.lineJoin = "miter";
    ctx.beginPath();
    pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
    ctx.closePath();
    ctx.stroke();
  }

  private prim(g: Prim, color: string, fillColor = theme.bodyFill): void {
    const { ctx } = this;
    if (g.t === "text") return; // text pass
    ctx.strokeStyle = color;
    ctx.lineWidth = this.lw(g.w);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    switch (g.t) {
      case "rect":
        ctx.rect(Math.min(g.a[0], g.b[0]), Math.min(g.a[1], g.b[1]), Math.abs(g.b[0] - g.a[0]), Math.abs(g.b[1] - g.a[1]));
        break;
      case "poly":
        g.pts.forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1])));
        break;
      case "bezier":
        if (g.pts.length === 4) {
          ctx.moveTo(g.pts[0][0], g.pts[0][1]);
          ctx.bezierCurveTo(g.pts[1][0], g.pts[1][1], g.pts[2][0], g.pts[2][1], g.pts[3][0], g.pts[3][1]);
        }
        break;
      case "circle":
        ctx.arc(g.c[0], g.c[1], g.r, 0, Math.PI * 2);
        break;
      case "arc": {
        const a = arcCircle(g.s, g.m, g.e);
        if (a) ctx.arc(a.c[0], a.c[1], a.r, a.a0, a.a1, a.ccw);
        else {
          ctx.moveTo(g.s[0], g.s[1]);
          ctx.lineTo(g.e[0], g.e[1]);
        }
        break;
      }
    }
    if (g.fill === "outline") {
      ctx.fillStyle = color;
      ctx.fill();
    } else if (g.fill === "background" || g.fill === "color") {
      ctx.fillStyle = fillColor;
      ctx.fill();
    }
    ctx.stroke();
  }

  private image(item: ImageItem): void {
    let entry = this.images.get(item.uuid);
    if (!entry || entry.data !== item.data) {
      const img = new Image();
      img.onload = this.invalidate;
      img.src = `data:image/png;base64,${item.data}`;
      entry = { data: item.data, img };
      this.images.set(item.uuid, entry);
    }
    if (!entry.img.complete || !entry.img.naturalWidth) return;
    const [w, h] = imageSize(item);
    const [ox, oy] = this.dragOff(item.uuid);
    this.ctx.drawImage(entry.img, item.at[0] + ox, item.at[1] + oy, w, h);
  }

  private noConnect(at: Pt): void {
    const { ctx } = this;
    const r = 0.635;
    ctx.strokeStyle = theme.noConnect;
    ctx.lineWidth = this.lw(0.1524);
    ctx.beginPath();
    ctx.moveTo(at[0] - r, at[1] - r);
    ctx.lineTo(at[0] + r, at[1] + r);
    ctx.moveTo(at[0] + r, at[1] - r);
    ctx.lineTo(at[0] - r, at[1] + r);
    ctx.stroke();
  }

  private paper(scene: SchScene): void {
    const { ctx } = this;
    const { w, h } = scene.doc.paper;
    ctx.fillStyle = theme.paper;
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = theme.paperEdge;
    ctx.lineWidth = this.px;
    ctx.strokeRect(0, 0, w, h);
  }

  private grid(view: Box): void {
    let g = GRID;
    while (g * this.s < 9) g *= 2;
    const nx = (view[2] - view[0]) / g;
    const ny = (view[3] - view[1]) / g;
    if (nx * ny > 40000) return;
    const { ctx } = this;
    ctx.fillStyle = theme.grid;
    const d = 1.2 * this.px;
    const x0 = Math.ceil(view[0] / g) * g;
    const y0 = Math.ceil(view[1] / g) * g;
    for (let x = x0; x <= view[2]; x += g) {
      for (let y = y0; y <= view[3]; y += g) ctx.fillRect(x - d / 2, y - d / 2, d, d);
    }
  }

  private sheet(s: SchScene["doc"]["sheets"][number]): void {
    const { ctx } = this;
    ctx.fillStyle = theme.sheetFill;
    ctx.fillRect(s.at[0], s.at[1], s.size[0], s.size[1]);
    ctx.strokeStyle = theme.sheet;
    ctx.lineWidth = this.lw(0.1524);
    ctx.strokeRect(s.at[0], s.at[1], s.size[0], s.size[1]);
  }

  private dragOff(uuid: string): Pt {
    const d = this.st.drag;
    return d && d.uuids.has(uuid) ? [d.dx, d.dy] : [0, 0];
  }

  private dragWire(scene: SchScene, w: SchScene["doc"]["wires"][number]): Pt[] {
    const d = this.st.drag;
    if (!d) return w.pts;
    const shift = (p: Pt): Pt => [p[0] + d.dx, p[1] + d.dy];
    if (d.uuids.has(w.uuid)) return w.pts.map(shift);
    if (w.kind !== "wire" || w.pts.length < 2) return w.pts;
    let pts = w.pts;
    for (const i of [0, w.pts.length - 1]) {
      const p = w.pts[i];
      if (!d.connections.some((q) => same(p, q))) continue;
      const a = i === 0 ? w.pts[1] : w.pts[w.pts.length - 2];
      if (scene.doc.junctions.some((j) => strictlyOn(j.at, p, a))) continue; // a link preserves the taps
      if (pts === w.pts) pts = [...w.pts];
      pts[i] = shift(p);
    }
    return pts;
  }

  private dragLinks(scene: SchScene): Pt[][] {
    const d = this.st.drag;
    if (!d) return [];
    const links = new Map<string, Pt[]>();
    for (const w of scene.doc.wires) {
      if (w.kind !== "wire" || w.pts.length < 2 || d.uuids.has(w.uuid)) continue;
      for (const p of d.connections) {
        const endpoint = same(p, w.pts[0]) || same(p, w.pts[w.pts.length - 1]);
        const a = same(p, w.pts[0]) ? w.pts[1] : w.pts[w.pts.length - 2];
        const busy = endpoint && scene.doc.junctions.some((j) => strictlyOn(j.at, p, a));
        const tapped = w.pts.slice(1).some((b, i) => strictlyOn(p, w.pts[i], b));
        if (busy || tapped) links.set(`${p[0]},${p[1]}`, [p, [p[0] + d.dx, p[1] + d.dy]]);
      }
    }
    return [...links.values()];
  }

  private symbol(sym: SymbolItem, st: ViewState): void {
    const { ctx } = this;
    const off = this.dragOff(sym.uuid);
    ctx.save();
    ctx.translate(off[0], off[1]);
    ctx.globalAlpha = sym.dnp ? 0.45 : 1;
    const color = sym.missing ? theme.missing : theme.body;
    for (const g of sym.graphics) this.prim(g, color);
    for (const pin of sym.pins) {
      if (pin.hidden) continue;
      const on = st.net !== null && pin.net === st.net;
      const pc = pin.net !== null ? st.netColors?.get(pin.net) : undefined;
      this.polyline([pin.at, pin.end], on || pc ? 0.3 : 0.1524, on ? theme.net : pc ?? theme.pin);
    }
    ctx.restore();
  }

  // ---- text (screen space) ---------------------------------------------- //

  private symbolText(sym: SymbolItem): void {
    this.ctx.globalAlpha = sym.dnp ? 0.45 : 1;
    const off = this.dragOff(sym.uuid);
    for (const g of sym.graphics) if (g.t === "text") this.text(g, sym.missing ? theme.missing : theme.body, false, off);
    for (const t of sym.pin_texts) this.text(t, t.role === "pin-number" ? theme.pinNumber : theme.pinName, false, off);
    for (const f of sym.fields) {
      if (f.hidden || !f.text) continue;
      const color =
        f.name === "Reference" ? theme.reference : f.name === "Value" ? theme.value : theme.field;
      this.text(f, color, f.bold, off);
    }
    this.ctx.globalAlpha = 1;
  }

  private text(t: DrawText, color: string, bold = false, off: Pt = [0, 0]): void {
    const cap = t.size * this.s;
    if (cap < MIN_TEXT_PX || !t.text) return;
    const { ctx } = this;
    const [sx, sy] = this.vp.toScreen([t.at[0] + off[0], t.at[1] + off[1]]);
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.translate(sx, sy);
    if (t.angle === 90) ctx.rotate(-Math.PI / 2);
    ctx.font = `${bold ? "600 " : ""}${cap * EM_PER_CAP}px ${FONT_FAMILY}`;
    ctx.fillStyle = color;
    ctx.textAlign = t.jh;
    ctx.textBaseline = "alphabetic";
    const lines = displayText(t.text).split("\n");
    const pitch = cap * 1.6;
    const total = (lines.length - 1) * pitch;
    const base = t.jv === "top" ? cap : t.jv === "center" ? cap / 2 - total / 2 : -total;
    lines.forEach((line, i) => ctx.fillText(line, 0, base + i * pitch));
    ctx.restore();
  }

  // ---- overlays ---------------------------------------------------------- //

  private overlays(scene: SchScene, vp: Viewport, st: ViewState): void {
    const { ctx } = this;
    ctx.save();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    const mark = (hit: Hit | null, color: string, dashed: boolean) => {
      if (!hit) return;
      ctx.strokeStyle = color;
      ctx.lineWidth = dashed ? 1 : 1.5;
      ctx.setLineDash(dashed ? [4, 3] : []);
      const [ox, oy] = this.dragOff(hit.uuid); // the outline travels with a dragged item
      if (hit.kind === "pin" && hit.sym && hit.pin !== undefined) {
        const at = hit.sym.pins[hit.pin].at;
        const p = vp.toScreen([at[0] + ox, at[1] + oy]);
        ctx.beginPath();
        ctx.arc(p[0], p[1], 5, 0, Math.PI * 2);
        ctx.stroke();
        return;
      }
      let box: Box | undefined;
      if (hit.kind === "symbol") box = scene.symbolBoxes.get(hit.uuid);
      else if (hit.kind === "label") box = scene.labels.find((l) => l.label.uuid === hit.uuid)?.box;
      else if (hit.kind === "sheet") {
        const s = scene.doc.sheets.find((x) => x.uuid === hit.uuid);
        if (s) box = [s.at[0], s.at[1], s.at[0] + s.size[0], s.at[1] + s.size[1]];
      }
      if (box) {
        const a = vp.toScreen([box[0] + ox, box[1] + oy]);
        const b = vp.toScreen([box[2] + ox, box[3] + oy]);
        ctx.strokeRect(a[0] - 3, a[1] - 3, b[0] - a[0] + 6, b[1] - a[1] + 6);
      }
    };
    if (st.hover && (!st.selected || st.hover.uuid !== st.selected.uuid || st.hover.pin !== st.selected.pin)) {
      mark(st.hover, theme.hover, true);
    }
    mark(st.selected, theme.select, false);
    // the rest of a multi-selection
    ctx.strokeStyle = theme.select;
    ctx.lineWidth = 1.5;
    ctx.setLineDash([]);
    for (const u of st.sel) {
      if (st.selected && st.selected.uuid === u && st.sel.size === 1) continue;
      const [ox, oy] = this.dragOff(u);
      const w = scene.doc.wires.find((x) => x.uuid === u);
      if (w) {
        ctx.globalAlpha = 0.45;
        ctx.lineWidth = 5;
        ctx.beginPath();
        w.pts.forEach((p, i) => {
          const q = vp.toScreen([p[0] + ox, p[1] + oy]);
          if (i) ctx.lineTo(q[0], q[1]);
          else ctx.moveTo(q[0], q[1]);
        });
        ctx.stroke();
        ctx.globalAlpha = 1;
        ctx.lineWidth = 1.5;
        continue;
      }
      const box = scene.boxOf(u);
      if (!box) continue;
      const a = vp.toScreen([box[0] + ox, box[1] + oy]);
      const b = vp.toScreen([box[2] + ox, box[3] + oy]);
      ctx.strokeRect(a[0] - 3, a[1] - 3, b[0] - a[0] + 6, b[1] - a[1] + 6);
    }
    // the selection rectangle: solid = window (inside), dashed = crossing (touching)
    if (st.box) {
      const r = normBox(st.box);
      const a = vp.toScreen([r[0], r[1]]);
      const b = vp.toScreen([r[2], r[3]]);
      const crossing = isCrossing(st.box);
      ctx.setLineDash(crossing ? [5, 4] : []);
      ctx.strokeStyle = crossing ? theme.net : theme.select;
      ctx.fillStyle = crossing ? "rgba(60, 170, 90, 0.08)" : "rgba(70, 130, 220, 0.08)";
      ctx.lineWidth = 1;
      ctx.fillRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
      ctx.strokeRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
      ctx.setLineDash([]);
    }
    // the lasso: the pointer path, closed back to its start, in the selection box's colours
    if (st.lasso && st.lasso.length > 1) {
      ctx.beginPath();
      st.lasso.forEach((p, i) => {
        const [x, y] = vp.toScreen(p);
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      ctx.closePath();
      ctx.fillStyle = "rgba(70, 130, 220, 0.08)";
      ctx.strokeStyle = theme.select;
      ctx.lineWidth = 1;
      ctx.setLineDash([5, 4]);
      ctx.fill();
      ctx.stroke();
      ctx.setLineDash([]);
    }
    ctx.setLineDash([]);
    for (const t of st.tags ?? []) this.tag(t, vp);
    ctx.restore();
  }

  /** A pill with a leader dot, up and right of its world point. */
  private tag(t: Tag, vp: Viewport): void {
    const { ctx } = this;
    const [x, y] = vp.toScreen(t.at);
    if (x < -200 || y < -50 || x > this.w + 50 || y > this.h + 50) return;
    ctx.font = `600 10.5px ${TAG_FONT}`;
    const w = ctx.measureText(t.text).width + 10;
    const bx = x + 7;
    const by = y - 22;
    ctx.fillStyle = t.color;
    ctx.beginPath();
    ctx.arc(x, y, 2.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = t.color;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(bx, by + 16);
    ctx.stroke();
    ctx.fillStyle = theme.paper;
    ctx.beginPath();
    ctx.roundRect(bx, by, w, 16, 4);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = t.color;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(t.text, bx + 5, by + 8.5);
  }
}

function labelColor(kind: string): string {
  return kind === "global" ? theme.globalLabel : kind === "hier" ? theme.hierLabel : theme.label;
}

function same(a: Pt, b: Pt): boolean {
  return a[0] === b[0] && a[1] === b[1];
}

function strictlyOn(p: Pt, a: Pt, b: Pt): boolean {
  if (same(p, a) || same(p, b)) return false;
  const tol = 1e-4;
  return p[0] >= Math.min(a[0], b[0]) - tol && p[0] <= Math.max(a[0], b[0]) + tol &&
    p[1] >= Math.min(a[1], b[1]) - tol && p[1] <= Math.max(a[1], b[1]) + tol && distSeg(p, a, b) <= tol;
}

/** World box of an item that is not in the shown document (a removed ghost). */
function ghostBox(it: object): Box | null {
  const o = it as { pts?: Pt[]; at?: Pt; pins?: { at: Pt; end: Pt }[] };
  const pts: Pt[] = [...(o.pts ?? []), ...(o.pins ?? []).flatMap((p) => [p.at, p.end])];
  if (o.at) pts.push(o.at);
  if (!pts.length) return graphicBox(it as Parameters<typeof graphicBox>[0]);
  const pad = o.pins || o.pts ? 0.3 : 1.2;
  return [Math.min(...pts.map((p) => p[0])) - pad, Math.min(...pts.map((p) => p[1])) - pad, Math.max(...pts.map((p) => p[0])) + pad, Math.max(...pts.map((p) => p[1])) + pad];
}

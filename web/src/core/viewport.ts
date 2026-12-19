import type { Box, Pt } from "../api/types";

/** Camera for one document: screen = world * scale + offset (CSS px). */
export class Viewport {
  scale = 4; // px per mm
  ox = 0;
  oy = 0;
  fitted = false;

  static readonly MIN = 0.2;
  static readonly MAX = 400;

  toScreen(p: Pt): Pt {
    return [p[0] * this.scale + this.ox, p[1] * this.scale + this.oy];
  }

  toWorld(sx: number, sy: number): Pt {
    return [(sx - this.ox) / this.scale, (sy - this.oy) / this.scale];
  }

  /** Zoom by `factor` keeping the world point under (sx, sy) fixed. */
  zoomAt(sx: number, sy: number, factor: number): void {
    const before = this.toWorld(sx, sy);
    this.scale = Math.min(Viewport.MAX, Math.max(Viewport.MIN, this.scale * factor));
    this.ox = sx - before[0] * this.scale;
    this.oy = sy - before[1] * this.scale;
  }

  panBy(dx: number, dy: number): void {
    this.ox += dx;
    this.oy += dy;
  }

  /** Fit `box` into a w x h canvas. Returns false (and stays unfitted)
   *  while the canvas has no size yet, so the caller can retry on resize. */
  fit(box: Box, w: number, h: number, margin = 32): boolean {
    if (w < 2 || h < 2 || !(box[2] >= box[0]) || !(box[3] >= box[1])) return false;
    const bw = Math.max(box[2] - box[0], 1);
    const bh = Math.max(box[3] - box[1], 1);
    const s = Math.min((w - 2 * margin) / bw, (h - 2 * margin) / bh);
    this.scale = Math.min(Viewport.MAX, Math.max(Viewport.MIN, s));
    this.ox = w / 2 - ((box[0] + box[2]) / 2) * this.scale;
    this.oy = h / 2 - ((box[1] + box[3]) / 2) * this.scale;
    this.fitted = true;
    return true;
  }

  /** World box currently visible in a w x h canvas. */
  visible(w: number, h: number): Box {
    const a = this.toWorld(0, 0);
    const b = this.toWorld(w, h);
    return [a[0], a[1], b[0], b[1]];
  }
}

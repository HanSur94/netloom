import type { Box, HJust, Pt, VJust } from "../api/types";

/** Glyph height (KiCad text size) -> CSS font size: KiCad sizes the cap
 *  height; a monospace em box is ~1.35x its cap height. Monospace also
 *  matches KiCad's stroke font advance (~0.8 x height) closely. */
export const EM_PER_CAP = 1.35;
export const FONT_FAMILY = 'ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace';

export interface Measurer {
  /** width in mm of `text` at glyph height `size` mm */
  width(text: string, size: number): number;
}

/** Canvas-backed measurer (measures once per text at a reference size). */
export class CanvasMeasurer implements Measurer {
  private ctx: CanvasRenderingContext2D;
  private cache = new Map<string, number>();
  private static REF = 100; // px per mm at measurement time

  constructor() {
    const c = document.createElement("canvas");
    this.ctx = c.getContext("2d")!;
    this.ctx.font = `${CanvasMeasurer.REF * EM_PER_CAP}px ${FONT_FAMILY}`;
  }

  width(text: string, size: number): number {
    let w = this.cache.get(text);
    if (w === undefined) {
      w = this.ctx.measureText(text).width / CanvasMeasurer.REF;
      this.cache.set(text, w);
    }
    return w * size;
  }
}

/** KiCad text markup -> plain display text: ~{overbar}, _{sub}, ^{super}. */
export function displayText(text: string): string {
  return text.replace(/[~_^]\{([^}]*)\}/g, "$1");
}

/** Unit vectors of a text frame: reading direction and "down" (Y-down world).
 *  angle 90 reads bottom-to-top. */
export function textAxes(angle: number): { x: Pt; y: Pt } {
  return angle === 90 ? { x: [0, -1], y: [1, 0] } : { x: [1, 0], y: [0, 1] };
}

/** World-space corner box of a justified text. */
export function textBox(
  at: Pt,
  angle: number,
  jh: HJust,
  jv: VJust,
  width: number,
  height: number,
): Box {
  const { x, y } = textAxes(angle);
  const u0 = jh === "left" ? 0 : jh === "right" ? -width : -width / 2;
  const v0 = jv === "top" ? 0 : jv === "bottom" ? -height : -height / 2;
  const corners: Pt[] = [
    [u0, v0],
    [u0 + width, v0],
    [u0, v0 + height],
    [u0 + width, v0 + height],
  ];
  const box: Box = [Infinity, Infinity, -Infinity, -Infinity];
  for (const [u, v] of corners) {
    const px = at[0] + u * x[0] + v * y[0];
    const py = at[1] + u * x[1] + v * y[1];
    box[0] = Math.min(box[0], px);
    box[1] = Math.min(box[1], py);
    box[2] = Math.max(box[2], px);
    box[3] = Math.max(box[3], py);
  }
  return box;
}

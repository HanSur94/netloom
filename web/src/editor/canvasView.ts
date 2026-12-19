// Shared plumbing of the 2D editors: camera, input -> tool dispatch, wheel
// zoom, space-to-pan, resize-aware fitting and frame scheduling (with a
// continuous loop while something animates, e.g. agent change flashes).

import type { Box, Pt } from "../api/types";
import { Viewport } from "../core/viewport";

export interface PointerInfo {
  sx: number;
  sy: number;
  world: Pt;
  button: number;
  shift: boolean;
  alt: boolean;
  mod: boolean; // cmd / ctrl
  panKey: boolean;
}

export interface Tool {
  readonly name: string;
  down(e: PointerInfo): void;
  move(e: PointerInfo): void;
  up(e: PointerInfo): void;
  dblclick?(e: PointerInfo): void;
  key?(e: KeyboardEvent): boolean; // true = consumed
  cancel(): void;
}

const WHEEL_ZOOM = 1.0018;

export abstract class CanvasView {
  readonly vp = new Viewport();
  protected tool!: Tool;
  private frame = 0;
  private space = false;
  private lastMove: PointerInfo | null = null;
  onCursor: (p: Pt | null) => void = () => undefined;
  onZoom: (s: number) => void = () => undefined;
  active = true;

  constructor(protected canvas: HTMLCanvasElement) {
    this.bind();
  }

  /** Draw a frame; return true to keep animating. */
  protected abstract paint(): boolean;
  protected abstract contentBounds(): Box | null;

  get pointer(): PointerInfo | null {
    return this.lastMove;
  }

  setTool(tool: Tool): void {
    this.tool?.cancel();
    this.tool = tool;
    this.redraw();
  }

  redraw(): void {
    if (this.frame || !this.active) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      if (this.paint()) this.redraw();
    });
  }

  fit(): void {
    const b = this.contentBounds();
    if (b && this.vp.fit(b, this.canvas.clientWidth, this.canvas.clientHeight)) this.onZoom(this.vp.scale);
    this.redraw();
  }

  ensureFit(): void {
    if (!this.vp.fitted) this.fit();
  }

  zoomBy(f: number): void {
    this.vp.zoomAt(this.canvas.clientWidth / 2, this.canvas.clientHeight / 2, f);
    this.onZoom(this.vp.scale);
    this.redraw();
  }

  /** Centre the view on a world box, zooming in if it is tiny on screen. */
  focus(box: Box, minScale = 6): void {
    const w = this.canvas.clientWidth;
    const h = this.canvas.clientHeight;
    const bw = Math.max(box[2] - box[0], 0.5);
    const bh = Math.max(box[3] - box[1], 0.5);
    const want = Math.min((0.35 * w) / bw, (0.35 * h) / bh);
    if (this.vp.scale < minScale || bw * this.vp.scale > w * 0.8 || bh * this.vp.scale > h * 0.8) {
      this.vp.scale = Math.min(Math.max(this.vp.scale, minScale), want);
      this.onZoom(this.vp.scale);
    }
    this.vp.ox = w / 2 - ((box[0] + box[2]) / 2) * this.vp.scale;
    this.vp.oy = h / 2 - ((box[1] + box[3]) / 2) * this.vp.scale;
    this.redraw();
  }

  panBy(dx: number, dy: number): void {
    this.vp.panBy(dx, dy);
    this.redraw();
  }

  /** The cursor to go back to while a pan shows the grabbing hand; null outside a pan. */
  private cursorAfterPan: string | null = null;

  setCursor(c: string): void {
    // a tool that changes during a pan (Esc, a tool key) sets what comes back afterwards
    if (this.cursorAfterPan !== null) this.cursorAfterPan = c;
    else this.canvas.style.cursor = c;
  }

  private endPan(): void {
    if (this.cursorAfterPan === null) return;
    this.canvas.style.cursor = this.cursorAfterPan;
    this.cursorAfterPan = null;
  }

  private info(e: MouseEvent): PointerInfo {
    const r = this.canvas.getBoundingClientRect();
    const sx = e.clientX - r.left;
    const sy = e.clientY - r.top;
    return {
      sx, sy, world: this.vp.toWorld(sx, sy), button: e.button, shift: e.shiftKey, alt: e.altKey,
      mod: e.metaKey || e.ctrlKey, panKey: this.space,
    };
  }

  /** Key handling for the active editor (called by the app shell). */
  key(e: KeyboardEvent): boolean {
    // only the select tool has Cmd/Ctrl shortcuts: in any other tool a letter with a
    // modifier belongs to the browser (Cmd+R reloads, it does not rotate the ghost)
    if ((e.metaKey || e.ctrlKey || e.altKey) && this.tool?.name !== "select") return false;
    return this.tool?.key?.(e) ?? false;
  }

  private bind(): void {
    const c = this.canvas;
    let panning: { x: number; y: number } | null = null;
    c.addEventListener("pointerdown", (e) => {
      c.setPointerCapture(e.pointerId);
      const i = this.info(e);
      if (e.button === 1 || e.button === 2 || (e.button === 0 && this.space)) {
        panning = { x: i.sx, y: i.sy };
        this.cursorAfterPan = c.style.cursor || "default";
        c.style.cursor = "grabbing";
        return;
      }
      this.tool.down(i);
    });
    c.addEventListener("pointermove", (e) => {
      const i = this.info(e);
      this.lastMove = i;
      this.onCursor(i.world);
      if (panning) {
        this.panBy(i.sx - panning.x, i.sy - panning.y);
        panning = { x: i.sx, y: i.sy };
        return;
      }
      this.tool.move(i);
    });
    c.addEventListener("pointerup", (e) => {
      if (panning) {
        panning = null;
        this.endPan();
        return;
      }
      this.tool.up(this.info(e));
    });
    c.addEventListener("pointercancel", () => {
      panning = null;
      this.endPan();
      this.tool.cancel();
    });
    c.addEventListener("pointerleave", () => this.onCursor(null));
    c.addEventListener("dblclick", (e) => this.tool.dblclick?.(this.info(e)));
    c.addEventListener("contextmenu", (e) => e.preventDefault());
    c.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const i = this.info(e);
        if (e.shiftKey && !e.ctrlKey) {
          this.panBy(-e.deltaY, -e.deltaX);
          return;
        }
        const unit = e.deltaMode === 1 ? 33 : e.deltaMode === 2 ? 400 : 1;
        const pinch = e.ctrlKey ? 6 : 1;
        this.vp.zoomAt(i.sx, i.sy, Math.pow(WHEEL_ZOOM, -e.deltaY * unit * pinch));
        this.onZoom(this.vp.scale);
        this.redraw();
        if (this.lastMove) this.tool.move(this.info(e));
      },
      { passive: false },
    );
    window.addEventListener("keydown", (e) => {
      if (e.key === " " && !isTyping(e) && !isActivating(e)) {
        this.space = true;
        if (this.active) e.preventDefault();
      }
    });
    window.addEventListener("keyup", (e) => {
      if (e.key === " ") this.space = false;
    });
    // the keyup of a held space goes to the other app after Cmd+Tab
    window.addEventListener("blur", () => { this.space = false; });
    new ResizeObserver(() => {
      this.ensureFit();
      this.redraw();
    }).observe(c);
  }
}

export function isTyping(e: KeyboardEvent): boolean {
  const t = e.target as HTMLElement | null;
  return !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
}

/**
 * Enter or Space on a focused button, link or tab outside the editor views (project pane,
 * top bar, panels): the key presses that control. Inside a view the editor keeps both keys,
 * since a clicked toolbar button stays focused while Enter ends a wire and Space pans.
 */
export function isActivating(e: KeyboardEvent): boolean {
  if (e.key !== "Enter" && e.key !== " ") return false;
  const t = e.target as HTMLElement | null;
  const control = t?.closest?.(CONTROL);
  if (!control || control.closest("[data-ws]")) return false;
  // only a control the keyboard went to: a button clicked with the mouse keeps the focus too,
  // and Space over the canvas must still pan then
  return control !== clicked;
}

// The control the pointer last pressed, while it still has the focus. (:focus-visible cannot
// tell: the browser turns it on for a clicked button as soon as a key goes down.)
let clicked: Element | null = null;
const CONTROL = "button, a[href], summary, [role=button], [role=tab], [role=option], [role=menuitem]";
if (typeof window !== "undefined") {
  window.addEventListener("pointerdown", (e) => { clicked = (e.target as Element | null)?.closest?.(CONTROL) ?? null; }, true);
  window.addEventListener("focusin", (e) => { if (clicked && !clicked.contains(e.target as Node)) clicked = null; }, true);
  window.addEventListener("keydown", (e) => { if (e.key === "Tab") clicked = null; }, true);
}

/** Canvas-relative point -> point in the app stage, where overlays (agent
 * cursors, the inline text box) and the test hook are positioned. */
export function toStage(canvas: HTMLElement, p: Pt): Pt {
  const stage = document.getElementById("stage");
  if (!stage) return p;
  const c = canvas.getBoundingClientRect();
  const s = stage.getBoundingClientRect();
  return [p[0] + c.left - s.left, p[1] + c.top - s.top];
}

/** Snap a world point to a grid. */
export const snapTo = (p: Pt, g: number): Pt => [Math.round(p[0] / g) * g, Math.round(p[1] / g) * g];

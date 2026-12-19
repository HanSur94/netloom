// Waveform plot: linear or log x, auto-scaled y over the visible range, an
// optional phase axis (AC), a crosshair readout, drag-to-zoom and wheel
// zoom on x. Pure canvas; the trace list lives in the DOM next to it.

import { isDark } from "../ui/themeMode";

export interface PlotTrace {
  name: string;
  color: string;
  values: (number | null)[];
  visible: boolean;
  phase?: (number | null)[];
}

export interface PlotData {
  x: number[];
  xLog: boolean;
  xUnit: string;
  yUnit: string;
  traces: PlotTrace[];
  showPhase: boolean;
  /** reference lines: horizontal at y values, vertical at x values */
  markers?: { y: number[]; x: number[] };
}

const PAD = { l: 64, r: 58, t: 14, b: 30 };
const PREFIX: [number, string][] = [
  [1e12, "T"], [1e9, "G"], [1e6, "M"], [1e3, "k"], [1, ""], [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"], [1e-12, "p"], [1e-15, "f"],
];

export function si(v: number, unit = "", digits = 3): string {
  if (!isFinite(v)) return "—";
  if (v === 0) return `0 ${unit}`.trim();
  const a = Math.abs(v);
  for (const [f, p] of PREFIX) {
    if (a >= f * 0.9995) return `${+(v / f).toPrecision(digits)} ${p}${unit}`.trim();
  }
  return `${v.toExponential(2)} ${unit}`.trim();
}

function niceTicks(lo: number, hi: number, n = 6): number[] {
  if (!(hi > lo)) return [lo];
  const raw = (hi - lo) / n;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v);
  return out;
}

export class Plot {
  private ctx: CanvasRenderingContext2D;
  data: PlotData | null = null;
  private range: [number, number] | null = null;
  private resizer: ResizeObserver;
  /** x range that set() and reset() return to; null = the full range */
  baseRange: [number, number] | null = null;
  private hoverX: number | null = null;
  private dragFrom: number | null = null;
  private dragTo: number | null = null;
  /** called with the visible x range whenever the plot is drawn with data */
  onView: (range: [number, number]) => void = () => undefined;
  onReadout: (x: number | null, values: { name: string; color: string; v: number | null }[]) => void = () => undefined;

  constructor(private canvas: HTMLCanvasElement) {
    this.ctx = canvas.getContext("2d")!;
    canvas.addEventListener("pointermove", (e) => {
      const x = this.pxToX(e.offsetX);
      this.hoverX = x;
      if (this.dragFrom !== null) this.dragTo = x;
      this.draw();
      this.readout();
    });
    canvas.addEventListener("pointerleave", () => {
      this.hoverX = null;
      this.draw();
      this.onReadout(null, []);
    });
    canvas.addEventListener("pointerdown", (e) => {
      canvas.setPointerCapture(e.pointerId);
      this.dragFrom = this.pxToX(e.offsetX);
      this.dragTo = null;
    });
    canvas.addEventListener("pointerup", () => {
      if (this.dragFrom !== null && this.dragTo !== null && this.data) {
        const a = Math.min(this.dragFrom, this.dragTo);
        const b = Math.max(this.dragFrom, this.dragTo);
        const [x0, x1] = this.xRange();
        const span = this.data.xLog ? Math.log10(x1 / x0) : x1 - x0;
        const sel = this.data.xLog ? Math.log10(b / a) : b - a;
        if (sel > span * 0.01) this.range = [a, b];
      }
      this.dragFrom = this.dragTo = null;
      this.draw();
    });
    canvas.addEventListener("dblclick", () => this.reset());
    canvas.addEventListener(
      "wheel",
      (e) => {
        if (!this.data) return;
        e.preventDefault();
        const [x0, x1] = this.xRange();
        const at = this.pxToX(e.offsetX);
        const f = Math.pow(1.0015, e.deltaY);
        const full = this.fullRange();
        if (this.data.xLog) {
          const la = Math.log10(at);
          let lo = la - (la - Math.log10(x0)) * f;
          let hi = la + (Math.log10(x1) - la) * f;
          lo = Math.max(lo, Math.log10(full[0]));
          hi = Math.min(hi, Math.log10(full[1]));
          this.range = [Math.pow(10, lo), Math.pow(10, hi)];
        } else {
          const lo = Math.max(full[0], at - (at - x0) * f);
          const hi = Math.min(full[1], at + (x1 - at) * f);
          this.range = [lo, hi];
        }
        this.draw();
      },
      { passive: false },
    );
    this.resizer = new ResizeObserver(() => this.draw());
    this.resizer.observe(canvas);
  }

  set(data: PlotData | null, keepRange = false): void {
    this.data = data;
    if (!keepRange) this.range = this.baseRange && [...this.baseRange];
    this.draw();
  }

  reset(): void {
    this.range = this.baseRange && [...this.baseRange];
    this.draw();
  }

  /** The visible x range (null while there is no data). */
  viewRange(): [number, number] | null {
    return this.data && this.data.x.length ? this.xRange() : null;
  }

  dispose(): void {
    this.resizer.disconnect();
  }

  /** The plot as a PNG on the theme's background. */
  toPng(): Promise<Blob> {
    this.draw();
    const out = document.createElement("canvas");
    out.width = this.canvas.width;
    out.height = this.canvas.height;
    const c = out.getContext("2d")!;
    c.fillStyle = isDark() ? "#1b1d21" : "#ffffff";
    c.fillRect(0, 0, out.width, out.height);
    c.drawImage(this.canvas, 0, 0);
    return new Promise((resolve, reject) =>
      out.toBlob((b) => (b ? resolve(b) : reject(new Error("could not encode the image"))), "image/png"),
    );
  }

  private fullRange(): [number, number] {
    const x = this.data!.x;
    return [x[0], x[x.length - 1]];
  }

  private xRange(): [number, number] {
    return this.range || this.fullRange();
  }

  private plotW() {
    return this.canvas.clientWidth - PAD.l - PAD.r;
  }

  private xToPx(x: number): number {
    const [x0, x1] = this.xRange();
    const t = this.data!.xLog ? Math.log10(x / x0) / Math.log10(x1 / x0) : (x - x0) / (x1 - x0);
    return PAD.l + t * this.plotW();
  }

  private pxToX(px: number): number {
    if (!this.data) return 0;
    const [x0, x1] = this.xRange();
    const t = Math.min(1, Math.max(0, (px - PAD.l) / this.plotW()));
    return this.data.xLog ? x0 * Math.pow(x1 / x0, t) : x0 + t * (x1 - x0);
  }

  private index(x: number): number {
    const xs = this.data!.x;
    let lo = 0;
    let hi = xs.length - 1;
    while (hi - lo > 1) {
      const mid = (lo + hi) >> 1;
      if (xs[mid] < x) lo = mid;
      else hi = mid;
    }
    return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
  }

  private readout(): void {
    if (!this.data || this.hoverX === null) return;
    const i = this.index(this.hoverX);
    this.onReadout(
      this.data.x[i],
      this.data.traces.filter((t) => t.visible).map((t) => ({ name: t.name, color: t.color, v: t.values[i] })),
    );
  }

  draw(): void {
    const { ctx, canvas } = this;
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.clientWidth;
    const H = canvas.clientHeight;
    if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
      canvas.width = Math.round(W * dpr);
      canvas.height = Math.round(H * dpr);
    }
    const dark = isDark();
    const fg = dark ? "#9aa0a8" : "#555b63";
    const gridC = dark ? "rgba(255,255,255,0.07)" : "rgba(0,0,0,0.08)";
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const d = this.data;
    ctx.font = "11px ui-monospace, Menlo, monospace";
    ctx.fillStyle = fg;
    if (!d || d.x.length < 2) {
      ctx.textAlign = "center";
      ctx.fillText(d ? "not enough points to plot" : "run a simulation to see waveforms", W / 2, H / 2);
      return;
    }
    const [x0, x1] = this.xRange();
    this.onView([x0, x1]);
    const i0 = Math.max(0, this.index(x0) - 1);
    const i1 = Math.min(d.x.length - 1, this.index(x1) + 1);
    let lo = Infinity;
    let hi = -Infinity;
    let plo = Infinity;
    let phi = -Infinity;
    for (const t of d.traces) {
      if (!t.visible) continue;
      for (let i = i0; i <= i1; i++) {
        const v = t.values[i];
        if (v !== null && isFinite(v)) {
          lo = Math.min(lo, v);
          hi = Math.max(hi, v);
        }
        const p = d.showPhase && t.phase ? t.phase[i] : null;
        if (p !== null && p !== undefined) {
          plo = Math.min(plo, p);
          phi = Math.max(phi, p);
        }
      }
    }
    // horizontal markers (thresholds) always belong to the range, whatever x window is shown
    const markerY = d.markers ? d.markers.y.filter((v) => isFinite(v)) : [];
    for (const v of markerY) {
      lo = Math.min(lo, v);
      hi = Math.max(hi, v);
    }
    if (!isFinite(lo)) {
      lo = -1;
      hi = 1;
    }
    if (hi - lo < 1e-15) {
      const m = Math.abs(hi) || 1;
      lo -= m * 0.1;
      hi += m * 0.1;
    }
    const padY = (hi - lo) * 0.06;
    lo -= padY;
    hi += padY;
    const plotH = H - PAD.t - PAD.b;
    const yToPx = (v: number) => PAD.t + (1 - (v - lo) / (hi - lo)) * plotH;
    // grid + y ticks
    ctx.strokeStyle = gridC;
    ctx.lineWidth = 1;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (const v of niceTicks(lo, hi)) {
      const y = Math.round(yToPx(v)) + 0.5;
      ctx.beginPath();
      ctx.moveTo(PAD.l, y);
      ctx.lineTo(W - PAD.r, y);
      ctx.stroke();
      ctx.fillText(d.yUnit === "dB" ? `${+v.toPrecision(3)} dB` : si(v, d.yUnit), PAD.l - 6, y);
    }
    // x ticks
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    const xt: number[] = [];
    if (d.xLog) {
      for (let e = Math.floor(Math.log10(x0)); e <= Math.ceil(Math.log10(x1)); e++) {
        const v = Math.pow(10, e);
        if (v >= x0 && v <= x1) xt.push(v);
      }
    } else xt.push(...niceTicks(x0, x1, 8));
    for (const v of xt) {
      const x = Math.round(this.xToPx(v)) + 0.5;
      ctx.beginPath();
      ctx.moveTo(x, PAD.t);
      ctx.lineTo(x, H - PAD.b);
      ctx.stroke();
      ctx.fillText(si(v, d.xUnit), x, H - PAD.b + 6);
    }
    // phase axis
    let pToPx: ((v: number) => number) | null = null;
    if (d.showPhase && isFinite(plo)) {
      const a = Math.floor(plo / 45) * 45;
      const b = Math.ceil(phi / 45) * 45 || 45;
      pToPx = (v: number) => PAD.t + (1 - (v - a) / (b - a || 1)) * plotH;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      for (let v = a; v <= b; v += 45) ctx.fillText(`${v}°`, W - PAD.r + 6, pToPx(v));
    }
    // traces
    ctx.save();
    ctx.beginPath();
    ctx.rect(PAD.l, PAD.t, W - PAD.l - PAD.r, plotH);
    ctx.clip();
    for (const t of d.traces) {
      if (!t.visible) continue;
      const line = (vals: (number | null)[], map: (v: number) => number, dash: number[]) => {
        ctx.strokeStyle = t.color;
        ctx.lineWidth = 1.6;
        ctx.setLineDash(dash);
        ctx.beginPath();
        let pen = false;
        for (let i = i0; i <= i1; i++) {
          const v = vals[i];
          if (v === null || v === undefined || !isFinite(v)) {
            pen = false;
            continue;
          }
          const x = this.xToPx(d.x[i]);
          const y = map(v);
          if (pen) ctx.lineTo(x, y);
          else ctx.moveTo(x, y);
          pen = true;
        }
        ctx.stroke();
      };
      line(t.values, yToPx, []);
      if (pToPx && t.phase) line(t.phase, pToPx, [5, 4]);
    }
    ctx.setLineDash([]);
    ctx.restore();
    // markers
    if (d.markers) {
      ctx.save();
      ctx.beginPath();
      ctx.rect(PAD.l, PAD.t, W - PAD.l - PAD.r, plotH);
      ctx.clip();
      ctx.strokeStyle = dark ? "rgba(255,200,80,0.7)" : "rgba(180,100,0,0.7)";
      ctx.lineWidth = 1;
      ctx.setLineDash([6, 4]);
      for (const v of markerY) {
        const y = Math.round(yToPx(v)) + 0.5;
        ctx.beginPath();
        ctx.moveTo(PAD.l, y);
        ctx.lineTo(W - PAD.r, y);
        ctx.stroke();
      }
      for (const v of d.markers.x) {
        if (v < x0 || v > x1) continue;
        const x = Math.round(this.xToPx(v)) + 0.5;
        ctx.beginPath();
        ctx.moveTo(x, PAD.t);
        ctx.lineTo(x, H - PAD.b);
        ctx.stroke();
      }
      ctx.restore();
    }
    // frame
    ctx.strokeStyle = fg;
    ctx.globalAlpha = 0.5;
    ctx.strokeRect(PAD.l + 0.5, PAD.t + 0.5, W - PAD.l - PAD.r, plotH);
    ctx.globalAlpha = 1;
    // zoom selection + crosshair
    if (this.dragFrom !== null && this.dragTo !== null) {
      const a = this.xToPx(this.dragFrom);
      const b = this.xToPx(this.dragTo);
      ctx.fillStyle = dark ? "rgba(77,163,255,0.15)" : "rgba(21,101,192,0.12)";
      ctx.fillRect(Math.min(a, b), PAD.t, Math.abs(b - a), plotH);
    }
    if (this.hoverX !== null) {
      const i = this.index(this.hoverX);
      const x = Math.round(this.xToPx(d.x[i])) + 0.5;
      ctx.strokeStyle = fg;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(x, PAD.t);
      ctx.lineTo(x, H - PAD.b);
      ctx.stroke();
      ctx.setLineDash([]);
      for (const t of d.traces) {
        const v = t.visible ? t.values[i] : null;
        if (v === null || !isFinite(v)) continue;
        ctx.fillStyle = t.color;
        ctx.beginPath();
        ctx.arc(x, yToPx(v), 3.5, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }
}

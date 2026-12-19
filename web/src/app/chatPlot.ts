// An agent's ```netloom-plot block as a plot: parse the block, fetch the
// downsampled stored result, draw it with the sim workspace's Plot. The
// values live only in memory here (Plot's data), never in the DOM.

import { ApiError, simResultDownsampled, simResultUrl } from "../api/client";
import type { SimResult, SimResultRecord } from "../api/types";
import { PROBE_COLORS } from "../sim/probes";
import { Plot, si } from "../sim/plot";
import type { PlotData } from "../sim/plot";

export interface PlotSpec {
  resultId: string;
  /** trace names to draw; empty = every trace of the result */
  traces: string[];
  /** initial x range, restored by double-click */
  x?: [number, number];
  markers?: { thresholds: number[]; period?: number };
}

const ID_RE = /^sr-[0-9a-f]{12}$/;
const MAX_PERIOD_LINES = 500;

const finite = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** The body of a netloom-plot fence -> a spec, or the reason it is not one.
 *  Same keys the server accepts (netloom.parse_plot_spec). */
export function parsePlotBlock(body: string): { spec: PlotSpec } | { error: string } {
  let data: unknown;
  try {
    data = JSON.parse(body);
  } catch (e) {
    return { error: `invalid JSON: ${(e as Error).message}` };
  }
  if (typeof data !== "object" || data === null || Array.isArray(data)) return { error: "the block must be a JSON object" };
  const o = data as Record<string, unknown>;
  const rid = ["result_id", "result", "id"].map((k) => o[k]).find((v) => typeof v === "string" && v !== "");
  if (typeof rid !== "string") return { error: "result id missing" };
  if (!ID_RE.test(rid)) return { error: "invalid result id" };
  const traces = o.traces ?? [];
  if (!Array.isArray(traces)) return { error: "traces must be a list" };
  if (!traces.every((t) => typeof t === "string")) return { error: "traces must be a list of names" };
  const spec: PlotSpec = { resultId: rid, traces: traces as string[] };
  if (o.x != null) {
    const x = o.x;
    if (!Array.isArray(x) || x.length !== 2 || !finite(x[0]) || !finite(x[1]) || !(x[0] < x[1])) {
      return { error: "x must be [from, to] with from < to" };
    }
    spec.x = [x[0], x[1]];
  }
  if (o.markers != null) {
    const m = o.markers;
    if (typeof m !== "object" || Array.isArray(m)) return { error: "markers must be an object" };
    const { thresholds = [], period } = m as Record<string, unknown>;
    if (!Array.isArray(thresholds) || !thresholds.every(finite)) return { error: "markers.thresholds must be a list of numbers" };
    if (period != null && !(finite(period) && period > 0)) return { error: "markers.period must be a positive number" };
    spec.markers = { thresholds: thresholds as number[], ...(period != null ? { period: period as number } : {}) };
  }
  return { spec };
}

export interface ChatPlotDeps {
  /** builds the Plot on the canvas (tests pass a stand-in) */
  createPlot?: (canvas: HTMLCanvasElement) => Plot;
  /** save a file: a URL or a Blob under this filename */
  download?: (href: string | Blob, filename: string) => void;
  /** put a PNG on the clipboard; rejects when that is not possible */
  copyImage?: (png: Blob) => Promise<void>;
  /** open the stored result in the Simulation workspace (full data); the button needs this */
  openInSim?: (resultId: string) => void;
  /** ms between polls while the result is still running */
  pollMs?: number;
}

export interface ChatPlot {
  el: HTMLElement;
  /** draw again (the theme changed, or the element was moved) */
  redraw(): void;
  /** stop polling and release the Plot */
  dispose(): void;
}

function saveFile(href: string | Blob, filename: string): void {
  const url = typeof href === "string" ? href : URL.createObjectURL(href);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  if (typeof href !== "string") setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function writeClipboard(png: Blob): Promise<void> {
  const clip = typeof navigator !== "undefined" ? navigator.clipboard : undefined;
  if (!clip || typeof clip.write !== "function" || typeof ClipboardItem === "undefined") throw new Error("clipboard unavailable");
  await clip.write([new ClipboardItem({ "image/png": png })]);
}

const h = <K extends keyof HTMLElementTagNameMap>(tag: K, cls: string, text?: string): HTMLElementTagNameMap[K] => {
  const e = document.createElement(tag);
  e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};

/** Vertical marker lines: multiples of the period inside the x range. */
function periodLines(period: number, [x0, x1]: [number, number]): number[] {
  const out: number[] = [];
  for (let k = Math.ceil(x0 / period); k * period <= x1 && out.length < MAX_PERIOD_LINES; k++) out.push(k * period);
  return out;
}

/** What Plot gets for a done result, or the reason the block cannot be drawn. */
export function buildPlotData(spec: PlotSpec, result: SimResult): PlotData | string {
  if (!result.x || !Array.isArray(result.x.values)) return "this result has no x axis to plot";
  const all = result.traces || [];
  const names = spec.traces.length ? spec.traces : all.map((t) => t.name);
  const picked = [];
  for (const n of names) {
    const t = all.find((tr) => tr.name === n);
    if (!t) return `trace "${n}" is not in this result`;
    picked.push(t);
  }
  if (!picked.length) return "this result has no traces";
  const xs = result.x.values;
  const range: [number, number] = spec.x ?? [xs[0], xs[xs.length - 1]];
  return {
    x: xs,
    xLog: !!result.x.log,
    xUnit: result.x.unit || "",
    yUnit: picked[0].unit || "",
    showPhase: false,
    // colour by the trace's place in the whole result (= probe order), as in the sim workspace
    traces: picked.map((t) => ({ name: t.name, color: PROBE_COLORS[all.indexOf(t) % PROBE_COLORS.length], values: t.values, visible: true })),
    markers: spec.markers && {
      y: spec.markers.thresholds,
      x: spec.markers.period ? periodLines(spec.markers.period, range) : [],
    },
  };
}

export function mountChatPlot(spec: PlotSpec, deps: ChatPlotDeps = {}): ChatPlot {
  const createPlot = deps.createPlot ?? ((c) => new Plot(c));
  const download = deps.download ?? saveFile;
  const copyImage = deps.copyImage ?? writeClipboard;
  const pollMs = deps.pollMs ?? 1500;

  const el = h("div", "chat-plot");
  let plot: Plot | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let gone = false;

  const showError = (msg: string) => {
    plot?.dispose();
    plot = null;
    const e = h("div", "chat-plot-error", msg);
    e.setAttribute("role", "alert");
    el.replaceChildren(e);
  };

  const showPlaceholder = () => {
    const p = h("div", "chat-plot-wait");
    p.append(h("progress", "chat-plot-progress"), h("span", "", "Loading simulation result…"));
    el.replaceChildren(p);
  };

  const showPlot = (data: PlotData) => {
    const canvas = h("canvas", "chat-plot-canvas");
    const legend = h("div", "chat-plot-legend");
    for (const t of data.traces) {
      const item = h("span", "chat-plot-key");
      const sw = h("span", "chat-plot-swatch");
      sw.style.background = t.color;
      item.append(sw, h("span", "", t.name));
      legend.append(item);
    }
    const readout = h("div", "chat-plot-readout", "Hover the plot to read values");
    const status = h("span", "chat-plot-status");
    status.setAttribute("aria-live", "polite");
    const btn = (label: string, fn: () => void) => {
      const b = h("button", "chat-plot-btn", label);
      b.type = "button";
      b.addEventListener("click", fn);
      return b;
    };
    const csv = btn("Download CSV", () => download(simResultUrl(spec.resultId, ".csv"), `${spec.resultId}.csv`));
    const img = btn("Copy image", async () => {
      if (!plot) return;
      try {
        const png = await plot.toPng();
        try {
          await copyImage(png);
          status.textContent = "Image copied";
        } catch {
          download(png, `${spec.resultId}.png`);
          status.textContent = "Clipboard unavailable: image downloaded";
        }
      } catch (e) {
        status.textContent = (e as Error).message;
      }
    });
    const bar = h("div", "chat-plot-bar");
    bar.append(csv, img, btn("Open in Simulation", () => deps.openInSim?.(spec.resultId)), status);
    el.replaceChildren(canvas, legend, readout, bar);

    const p = createPlot(canvas);
    plot?.dispose();
    plot = p;
    p.baseRange = spec.x ?? null;
    p.onView = ([a, b]) => canvas.setAttribute("data-x-range", `${a},${b}`); // the view, for tests and readers of the DOM; no values
    p.onReadout = (x, vals) => {
      readout.textContent = x === null ? "Hover the plot to read values" : [`${si(x, data.xUnit)}`, ...vals.map((v) => `${v.name} ${v.v === null ? "—" : si(v.v, data.yUnit)}`)].join("   ");
    };
    p.set(data);
  };

  const apply = (rec: SimResultRecord) => {
    if (rec.state === "running") {
      timer = setTimeout(poll, pollMs);
      return;
    }
    if (rec.state === "failed") return showError(rec.error || "the simulation failed");
    if (!rec.result || typeof rec.result !== "object") return showError("this result has no data");
    const data = buildPlotData(spec, rec.result);
    if (typeof data === "string") return showError(data);
    showPlot(data);
  };

  const poll = async () => {
    try {
      const rec = await simResultDownsampled(spec.resultId);
      if (!gone) apply(rec);
    } catch (e) {
      if (gone) return;
      showError(e instanceof ApiError && e.status === 404 ? `result ${spec.resultId} not found` : e instanceof Error ? e.message : String(e));
    }
  };

  showPlaceholder();
  void poll();
  return {
    el,
    redraw() {
      if (plot?.data) plot.set(plot.data, true);
    },
    dispose() {
      gone = true;
      clearTimeout(timer);
      plot?.dispose();
      plot = null;
    },
  };
}

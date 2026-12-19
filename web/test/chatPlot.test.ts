import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { buildPlotData, mountChatPlot, parsePlotBlock } from "../src/app/chatPlot";
import type { PlotSpec } from "../src/app/chatPlot";
import { Plot } from "../src/sim/plot";
import type { PlotData } from "../src/sim/plot";
import { PROBE_COLORS } from "../src/sim/probes";

const ID = "sr-0123456789ab";
const block = (o: unknown) => JSON.stringify(o);

describe("parsePlotBlock", () => {
  it("accepts a plain block under result_id, result or id", () => {
    expect(parsePlotBlock(block({ result_id: ID, traces: ["v(out)"] }))).toEqual({ spec: { resultId: ID, traces: ["v(out)"] } });
    expect(parsePlotBlock(block({ result: ID }))).toEqual({ spec: { resultId: ID, traces: [] } });
    expect(parsePlotBlock(block({ id: ID, traces: [] }))).toEqual({ spec: { resultId: ID, traces: [] } });
  });
  it("reads the x range and markers", () => {
    const r = parsePlotBlock(block({ result_id: ID, traces: ["a"], x: [0, 2e-3], markers: { thresholds: [1.5, 3.3], period: 1e-3, other: 1 } }));
    expect(r).toEqual({ spec: { resultId: ID, traces: ["a"], x: [0, 2e-3], markers: { thresholds: [1.5, 3.3], period: 1e-3 } } });
  });
  it("rejects what cannot be a plot", () => {
    const err = (b: string) => (parsePlotBlock(b) as { error: string }).error;
    expect(err("{nope")).toMatch(/invalid JSON/);
    expect(err("[1]")).toMatch(/JSON object/);
    expect(err("3")).toMatch(/JSON object/);
    expect(err(block({ traces: [] }))).toMatch(/missing/);
    expect(err(block({ result_id: "sr-xyz" }))).toMatch(/invalid result id/);
    expect(err(block({ result_id: `${ID}0` }))).toMatch(/invalid result id/);
    expect(err(block({ result_id: ID, traces: "v(out)" }))).toMatch(/traces must be a list/);
    expect(err(block({ result_id: ID, x: [2, 1] }))).toMatch(/x must be/);
    expect(err(block({ result_id: ID, markers: { period: -1 } }))).toMatch(/period/);
    expect(err(block({ result_id: ID, markers: { thresholds: "1" } }))).toMatch(/thresholds/);
  });
});

// ---- a minimal DOM: vitest runs in node here ---------------------------------
class FakeEl {
  className = "";
  textContent = "";
  style: Record<string, string> = {};
  children: FakeEl[] = [];
  attrs: Record<string, string> = {};
  handlers: Record<string, ((...a: unknown[]) => unknown)[]> = {};
  constructor(public tag: string) {}
  append(...c: FakeEl[]) {
    this.children.push(...c);
  }
  replaceChildren(...c: FakeEl[]) {
    this.children = c;
  }
  setAttribute(k: string, v: string) {
    this.attrs[k] = v;
  }
  addEventListener(ev: string, fn: (...a: unknown[]) => unknown) {
    (this.handlers[ev] ||= []).push(fn);
  }
  click() {
    return Promise.all((this.handlers.click || []).map((f) => f()));
  }
  all(): FakeEl[] {
    return this.children.flatMap((c) => [c, ...c.all()]);
  }
  byClass(cls: string) {
    return this.all().filter((e) => e.className.split(" ").includes(cls));
  }
  text(): string {
    return this.textContent + this.children.map((c) => c.text()).join(" ");
  }
}

const TRACES = [
  { name: "v(a)", unit: "V", values: [0, 1, 2, 3] },
  { name: "v(b)", unit: "V", values: [3, 2, 1, 0] },
  { name: "v(c)", unit: "V", values: [1, 1, 1, 1] },
];
const RESULT = { x: { name: "time", values: [0, 1e-3, 2e-3, 3e-3], unit: "s", log: false }, traces: TRACES };
const reply = (body: unknown, status = 200) => ({ ok: status < 300, status, json: async () => body });

class FakePlot {
  data: PlotData | null = null;
  baseRange: [number, number] | null = null;
  onReadout: Plot["onReadout"] = () => undefined;
  disposed = false;
  png = new Blob(["png"], { type: "image/png" });
  set(d: PlotData) {
    this.data = d;
  }
  dispose() {
    this.disposed = true;
  }
  toPng = vi.fn(async () => this.png);
}

let fetchMock: ReturnType<typeof vi.fn>;
let plots: FakePlot[];
const flush = async () => {
  for (let i = 0; i < 10; i++) await Promise.resolve();
};
const fakePlot = () => {
  const p = new FakePlot();
  plots.push(p);
  return p as unknown as Plot;
};
const mount = (spec: Partial<PlotSpec>, extra = {}) => mountChatPlot({ resultId: ID, traces: [], ...spec }, { createPlot: fakePlot, ...extra });
const root = (m: ReturnType<typeof mountChatPlot>) => m.el as unknown as FakeEl;

beforeEach(() => {
  vi.useFakeTimers();
  plots = [];
  vi.stubGlobal("document", { createElement: (t: string) => new FakeEl(t) });
  fetchMock = vi.fn(async () => reply({ ok: true, state: "done", result: RESULT }));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("mountChatPlot loading", () => {
  it("asks only for the downsampled form and shows a placeholder while pending", async () => {
    let release!: (v: unknown) => void;
    fetchMock.mockImplementationOnce(() => new Promise((r) => (release = r)));
    const m = mount({});
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([`/api/v1/sim/results/${ID}/downsampled`]);
    expect(root(m).byClass("chat-plot-progress")).toHaveLength(1);
    expect(plots).toHaveLength(0);
    release(reply({ ok: true, state: "done", result: RESULT }));
    await flush();
    expect(root(m).byClass("chat-plot-progress")).toHaveLength(0);
    expect(plots).toHaveLength(1);
  });

  it("polls while the record runs, then draws", async () => {
    fetchMock
      .mockResolvedValueOnce(reply({ ok: true, state: "running" }))
      .mockResolvedValueOnce(reply({ ok: true, state: "running" }))
      .mockResolvedValueOnce(reply({ ok: true, state: "done", result: RESULT }));
    const m = mount({}, { pollMs: 100 });
    await flush();
    expect(root(m).byClass("chat-plot-progress")).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(100);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(plots).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(100);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    expect(plots).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("stops polling once disposed", async () => {
    fetchMock.mockResolvedValue(reply({ ok: true, state: "running" }));
    const m = mount({}, { pollMs: 100 });
    await flush();
    m.dispose();
    await vi.advanceTimersByTimeAsync(1000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("mountChatPlot drawing", () => {
  it("draws only the named traces with probe colours, units from the result, legend and readout", async () => {
    const m = mount({ traces: ["v(c)", "v(a)"] });
    await flush();
    const d = plots[0].data!;
    expect(d.traces.map((t) => t.name)).toEqual(["v(c)", "v(a)"]);
    // colours follow the trace's position in the whole result (= probe order), not in the block's list
    expect(d.traces.map((t) => t.color)).toEqual([PROBE_COLORS[2], PROBE_COLORS[0]]);
    expect([d.xUnit, d.yUnit, d.xLog]).toEqual(["s", "V", false]);
    const keys = root(m).byClass("chat-plot-key");
    expect(keys.map((k) => k.text().trim())).toEqual(["v(c)", "v(a)"]);
    expect(keys.map((k) => k.byClass("chat-plot-swatch")[0].style.background)).toEqual([PROBE_COLORS[2], PROBE_COLORS[0]]);
    const readout = root(m).byClass("chat-plot-readout")[0];
    plots[0].onReadout(1e-3, [{ name: "v(c)", color: "x", v: 1 }, { name: "v(a)", color: "y", v: null }]);
    expect(readout.textContent).toContain("1 ms");
    expect(readout.textContent).toContain("v(c) 1 V");
    expect(readout.textContent).toContain("v(a) —");
  });

  it("draws every trace when the block names none, and keeps values out of the DOM", async () => {
    const m = mount({});
    await flush();
    expect(plots[0].data!.traces.map((t) => t.name)).toEqual(["v(a)", "v(b)", "v(c)"]);
    const dump = JSON.stringify(root(m), (k, v) => (k === "handlers" ? undefined : v));
    expect(dump).not.toContain("0.002");
    expect(dump).not.toMatch(/"values"/);
  });

  it("hands the markers and the initial x range to Plot", async () => {
    mount({ x: [1e-3, 2e-3], markers: { thresholds: [1.5], period: 5e-4 } });
    await flush();
    expect(plots[0].baseRange).toEqual([1e-3, 2e-3]);
    expect(plots[0].data!.markers).toEqual({ y: [1.5], x: [1e-3, 1.5e-3, 2e-3] });
  });

  it("gives no base range without an x in the block", async () => {
    mount({});
    await flush();
    expect(plots[0].baseRange).toBeNull();
    expect(plots[0].data!.markers).toBeUndefined();
  });
});

describe("mountChatPlot errors", () => {
  const errorOf = (m: ReturnType<typeof mountChatPlot>) => root(m).byClass("chat-plot-error")[0]?.textContent;

  it("shows the server's error text for a failed record", async () => {
    fetchMock.mockResolvedValue(reply({ ok: true, state: "failed", error: "ngspice: singular matrix" }));
    const m = mount({});
    await flush();
    expect(errorOf(m)).toBe("ngspice: singular matrix");
    expect(plots).toHaveLength(0);
  });
  it("shows a message for a 404", async () => {
    fetchMock.mockResolvedValue(reply({ ok: false, reason: "not found" }, 404));
    const m = mount({});
    await flush();
    expect(errorOf(m)).toContain(ID);
    expect(errorOf(m)).toMatch(/not found/);
  });
  it("shows a message for a network error", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));
    const m = mount({});
    await flush();
    expect(errorOf(m)).toMatch(/unreachable/);
  });
  it("names a trace the result does not have", async () => {
    const m = mount({ traces: ["v(a)", "v(zz)"] });
    await flush();
    expect(errorOf(m)).toContain("v(zz)");
    expect(plots).toHaveLength(0);
  });
  it("copes with a done record without data and with a Plot that throws", async () => {
    fetchMock.mockResolvedValueOnce(reply({ ok: true, state: "done", result: null }));
    const m = mount({});
    await flush();
    expect(errorOf(m)).toMatch(/no data/);
    const m2 = mountChatPlot({ resultId: ID, traces: [] }, {
      createPlot: () => {
        throw new Error("no canvas");
      },
    });
    await flush();
    expect(errorOf(m2)).toBe("no canvas");
  });
});

describe("buildPlotData", () => {
  it("draws period lines from the first multiple inside the full range", () => {
    const d = buildPlotData({ resultId: ID, traces: [], markers: { thresholds: [], period: 1e-3 } }, RESULT as never) as PlotData;
    expect(d.markers!.x.map((v) => +v.toFixed(6))).toEqual([0, 0.001, 0.002, 0.003]);
  });
});

describe("actions", () => {
  const btn = (m: ReturnType<typeof mountChatPlot>, label: string) => root(m).byClass("chat-plot-btn").find((b) => b.textContent === label)!;

  it("downloads the full CSV under a name with the result id", async () => {
    const download = vi.fn();
    const m = mount({ traces: ["v(a)"] }, { download });
    await flush();
    await btn(m, "Download CSV").click();
    expect(download).toHaveBeenCalledWith(`/api/v1/sim/results/${ID}.csv`, `${ID}.csv`);
  });

  it("writes the PNG to the clipboard", async () => {
    const download = vi.fn();
    const copyImage = vi.fn(async () => undefined);
    const m = mount({}, { download, copyImage });
    await flush();
    await btn(m, "Copy image").click();
    expect(copyImage).toHaveBeenCalledWith(plots[0].png);
    expect(download).not.toHaveBeenCalled();
  });

  it("downloads the PNG when the clipboard rejects", async () => {
    const download = vi.fn();
    const m = mount({}, {
      download,
      copyImage: vi.fn(async () => {
        throw new Error("denied");
      }),
    });
    await flush();
    await btn(m, "Copy image").click();
    expect(download).toHaveBeenCalledWith(plots[0].png, `${ID}.png`);
  });

  it("downloads the PNG when there is no async clipboard", async () => {
    vi.stubGlobal("navigator", {});
    const download = vi.fn();
    const m = mount({}, { download });
    await flush();
    await btn(m, "Copy image").click();
    expect(download).toHaveBeenCalledWith(plots[0].png, `${ID}.png`);
  });
});

// ---- Plot's range state with a stand-in canvas -------------------------------
describe("Plot reset", () => {
  const canvas = () => {
    const ctx = new Proxy({}, { get: () => () => undefined, set: () => true });
    return { getContext: () => ctx, addEventListener: () => undefined, clientWidth: 400, clientHeight: 200, width: 0, height: 0 };
  };
  const data = (): PlotData => ({
    x: [0, 1, 2, 3, 4],
    xLog: false,
    xUnit: "s",
    yUnit: "V",
    traces: [{ name: "a", color: "#fff", values: [0, 1, 2, 3, 4], visible: true }],
    showPhase: false,
  });
  beforeEach(() => {
    vi.stubGlobal("window", { devicePixelRatio: 1 });
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        disconnect() {}
      },
    );
  });

  it("returns to the full range without a base range", () => {
    const p = new Plot(canvas() as never);
    p.set(data());
    expect(p.viewRange()).toEqual([0, 4]);
    p.reset();
    expect(p.viewRange()).toEqual([0, 4]);
  });

  it("starts at and resets to the block's range", () => {
    const p = new Plot(canvas() as never);
    p.baseRange = [1, 2];
    p.set(data());
    expect(p.viewRange()).toEqual([1, 2]);
    p.reset();
    expect(p.viewRange()).toEqual([1, 2]);
  });

  it("draws a threshold line outside the trace range, even after a zoom", () => {
    const calls: { fn: string; args: unknown[] }[] = [];
    const ctx = new Proxy({}, { get: (_t, k) => (...args: unknown[]) => void calls.push({ fn: String(k), args }), set: () => true });
    const cv = { getContext: () => ctx, addEventListener: () => undefined, clientWidth: 400, clientHeight: 200, width: 0, height: 0 };
    const p = new Plot(cv as never);
    const d = data();
    d.markers = { y: [10], x: [] };
    // PAD.t = 14, plot height 200-14-30 = 156: a dashed line must be stroked inside it
    const dashedLineYs = () => {
      const ys: number[] = [];
      let dashed = false;
      let last: number | null = null;
      for (const c of calls) {
        if (c.fn === "setLineDash") dashed = (c.args[0] as number[]).length > 0;
        else if (c.fn === "moveTo") last = c.args[1] as number;
        else if (c.fn === "lineTo" && dashed && last !== null && last === (c.args[1] as number)) ys.push(last);
      }
      return ys;
    };
    p.set(d);
    const ys = dashedLineYs();
    expect(ys.length).toBe(1);
    expect(ys[0]).toBeGreaterThanOrEqual(14);
    expect(ys[0]).toBeLessThanOrEqual(14 + 156);
    // zoom into a stretch where the trace stays far below the threshold
    calls.length = 0;
    p.baseRange = [0, 1];
    p.set(d);
    const ys2 = dashedLineYs();
    expect(ys2.length).toBe(1);
    expect(ys2[0]).toBeGreaterThanOrEqual(14);
    expect(ys2[0]).toBeLessThanOrEqual(14 + 156);
  });
});

describe("mountChatPlot Open in Simulation", () => {
  const openBtn = (m: ReturnType<typeof mountChatPlot>) => root(m).all().filter((e) => e.tag === "button" && e.textContent === "Open in Simulation");

  it("offers the button once drawn and hands the result id to the callback", async () => {
    const openInSim = vi.fn();
    const m = mount({}, { openInSim });
    expect(openBtn(m)).toHaveLength(0);
    await flush();
    const [b] = openBtn(m);
    expect(b).toBeDefined();
    await b.click();
    expect(openInSim).toHaveBeenCalledTimes(1);
    expect(openInSim).toHaveBeenCalledWith(ID);
  });

  it("has no button when the result cannot be drawn", async () => {
    fetchMock.mockResolvedValueOnce(reply({ ok: true, state: "failed", error: "boom" }));
    const m = mount({}, { openInSim: vi.fn() });
    await flush();
    expect(openBtn(m)).toHaveLength(0);
  });
});

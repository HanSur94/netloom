import { beforeEach, describe, expect, it, vi } from "vitest";
import { Plot } from "../src/sim/plot";
import type { PlotData } from "../src/sim/plot";

// canvas 400x200; PAD.t = 14, PAD.b = 30 -> plot area spans y 14..170
const TOP = 14;
const BOTTOM = 170;
const LEFT = 64;

type Call = [string, unknown[]];
const recorder = () => {
  const calls: Call[] = [];
  const ctx = new Proxy(
    {},
    {
      get:
        (_t, k: string) =>
        (...a: unknown[]) => {
          calls.push([k, a]);
        },
      set: () => true,
    },
  );
  const canvas = { getContext: () => ctx, addEventListener: () => undefined, clientWidth: 400, clientHeight: 200, width: 0, height: 0 };
  return { calls, canvas };
};

/** y pixels of the dashed marker lines (moveTo at the left edge while the marker dash [6, 4] is set) */
const markerYs = (calls: Call[]): number[] => {
  const out: number[] = [];
  let on = false;
  for (const [k, a] of calls) {
    if (k === "setLineDash") on = (a[0] as number[]).length === 2 && (a[0] as number[])[0] === 6;
    else if (on && k === "moveTo" && (a[0] as number) === LEFT) out.push(a[1] as number);
  }
  return out;
};
/** x pixels of the dashed vertical marker lines */
const markerXs = (calls: Call[]): number[] => {
  const out: number[] = [];
  let on = false;
  for (const [k, a] of calls) {
    if (k === "setLineDash") on = (a[0] as number[]).length === 2 && (a[0] as number[])[0] === 6;
    else if (on && k === "moveTo" && (a[1] as number) === TOP) out.push(a[0] as number);
  }
  return out;
};
const fillTexts = (calls: Call[]) => calls.filter(([k]) => k === "fillText");

const data = (markers?: PlotData["markers"]): PlotData => ({
  x: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
  xLog: false,
  xUnit: "s",
  yUnit: "V",
  // 0..5 over the first half, then flat at 2.5
  traces: [{ name: "a", color: "#fff", values: [0, 1, 2, 3, 4, 5, 2.5, 2.5, 2.5, 2.5], visible: true }],
  showPhase: false,
  markers,
});

describe("Plot y range with horizontal markers", () => {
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
  const draw = (d: PlotData, base?: [number, number]) => {
    const { calls, canvas } = recorder();
    const p = new Plot(canvas as never);
    if (base) p.baseRange = base;
    p.set(d);
    return calls;
  };
  const inside = (y: number) => y > TOP && y < BOTTOM;

  it("a threshold above the traces lies inside the plot area", () => {
    const ys = markerYs(draw(data({ y: [5.5], x: [] })));
    expect(ys).toHaveLength(1);
    expect(inside(ys[0])).toBe(true);
  });
  it("a threshold below the traces lies inside the plot area", () => {
    const ys = markerYs(draw(data({ y: [-1], x: [] })));
    expect(ys).toHaveLength(1);
    expect(inside(ys[0])).toBe(true);
  });
  it("stays inside after zooming to a section far from the threshold", () => {
    const ys = markerYs(draw(data({ y: [5.5], x: [] }), [6, 9]));
    expect(ys).toHaveLength(1);
    expect(inside(ys[0])).toBe(true);
  });
  it("ignores non-finite marker values", () => {
    const withBad = draw(data({ y: [NaN, Infinity, -Infinity, 5.5], x: [] }));
    const plain = draw(data({ y: [5.5], x: [] }));
    expect(fillTexts(withBad)).toEqual(fillTexts(plain));
    expect(markerYs(withBad)).toEqual(markerYs(plain));
  });
  it("draws exactly the same without markers as with an empty markers.y", () => {
    const none = draw(data());
    const empty = draw(data({ y: [], x: [] }));
    expect(fillTexts(empty)).toEqual(fillTexts(none));
    // the marker block only adds clip/dash calls; every stroke position is unchanged
    const lines = (c: Call[]) => c.filter(([k]) => k === "moveTo" || k === "lineTo");
    expect(lines(empty)).toEqual(lines(none));
    expect(lines(none).length).toBeGreaterThan(0);
  });
  it("x markers are still clipped to the visible x range", () => {
    const calls = draw(data({ y: [], x: [1, 7] }), [6, 9]);
    // vertical marker lines start at the top pad; only x=7 is inside [6, 9]
    expect(markerXs(calls)).toHaveLength(1);
  });
});

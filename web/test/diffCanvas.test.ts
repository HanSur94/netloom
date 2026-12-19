// The canvases draw persistent diff marks: three styles, removed items as
// ghosts at their old position, nothing drawn without marks.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PcbDocument, SchDocument } from "../src/api/types";
import { diffMarks } from "../src/app/gitDiff";
import { DIFF_COLORS } from "../src/core/diffColors";
import { Viewport } from "../src/core/viewport";
import { PcbRenderer, PcbViewState } from "../src/pcb/render";
import { PcbScene } from "../src/pcb/scene";
import { SchRenderer, ViewState } from "../src/sch/render";
import { SchScene } from "../src/sch/scene";

interface Call { op: string; style: string; at: number[] }

/** A canvas context that records which colour every stroke was drawn in. */
function recorder(): { ctx: CanvasRenderingContext2D; calls: Call[] } {
  const calls: Call[] = [];
  const state: Record<string, unknown> = { strokeStyle: "", fillStyle: "" };
  const ctx = new Proxy(state, {
    get(t, k: string) {
      if (k in t) return t[k];
      return (...a: number[]) => {
        if (k === "stroke" || k === "strokeRect" || k === "fillRect" || k === "arc") calls.push({ op: k, style: String(t.strokeStyle), at: a });
        return { width: 1 };
      };
    },
    set(t, k: string, v) { t[k] = v; return true; },
  }) as unknown as CanvasRenderingContext2D;
  return { ctx, calls };
}

const canvas = (ctx: CanvasRenderingContext2D) =>
  ({ getContext: () => ctx, clientWidth: 400, clientHeight: 300, width: 400, height: 300 }) as unknown as HTMLCanvasElement;

beforeEach(() => {
  vi.stubGlobal("window", { devicePixelRatio: 1, matchMedia: () => ({ matches: true }) });
  vi.stubGlobal("document", { documentElement: { dataset: { theme: "dark" } }, body: { classList: { contains: () => false } } });
});
afterEach(() => vi.unstubAllGlobals());

const strokes = (calls: Call[], color: string) => calls.filter((c) => c.op === "strokeRect" && c.style === color);

const sch = (p: Record<string, unknown>): SchDocument =>
  ({ version: 1, file: "t.kicad_sch", rev: "x", uuid: "u", paper: { size: "A4", w: 297, h: 210, portrait: false }, title_block: {},
     symbols: [], wires: [], junctions: [], no_connects: [], labels: [], texts: [], graphics: [], images: [], sheets: [], nets: [], ...p }) as unknown as SchDocument;
const wire = (uuid: string, x: number) => ({ uuid, kind: "wire", pts: [[x, 10], [x + 5, 10]], w: 0, net: null });

describe("schematic diff marks", () => {
  const older = sch({ wires: [wire("keep", 0), wire("gone", 30), wire("chg", 50)] });
  const newer = sch({ wires: [wire("keep", 0), wire("chg", 55), wire("new", 70)] });

  function frame(diff: ViewState["diff"]): Call[] {
    const { ctx, calls } = recorder();
    const r = new SchRenderer(canvas(ctx), () => undefined);
    const vp = new Viewport();
    const scene = new SchScene(newer, { width: (t: string, s: number) => t.length * s });
    r.draw(scene, vp, { flash: new Map(), markers: [], sel: new Set(), diff } as unknown as ViewState);
    return calls;
  }

  it("draws added, changed and removed items in three distinct colours", () => {
    const calls = frame(diffMarks("sch", older, newer));
    expect(strokes(calls, DIFF_COLORS.added)).toHaveLength(1);
    expect(strokes(calls, DIFF_COLORS.changed)).toHaveLength(1);
    // the removed wire is not in the shown document: drawn from the older one, at its old x = 30..35
    const removed = strokes(calls, DIFF_COLORS.removed);
    expect(removed).toHaveLength(1);
    expect(removed[0].at[0]).toBeLessThan(30 * 4 + 40);
    expect(new Set([DIFF_COLORS.added, DIFF_COLORS.changed, DIFF_COLORS.removed]).size).toBe(3);
  });

  it("draws nothing extra without marks", () => {
    const calls = frame(null);
    for (const c of Object.values(DIFF_COLORS)) expect(strokes(calls, c)).toHaveLength(0);
  });

  it("marks do not expire with time", () => {
    const marks = diffMarks("sch", older, newer);
    const now = vi.spyOn(performance, "now").mockReturnValue(1e9);
    expect(strokes(frame(marks), DIFF_COLORS.added)).toHaveLength(1);
    now.mockRestore();
  });
});

describe("board diff marks", () => {
  const rule = { class: "", clearance: 0.2, track_width: 0.25, via_diameter: 0.6, via_drill: 0.3 };
  const board = (tracks: unknown[], vias: unknown[] = []): PcbDocument =>
    ({ version: 1, kind: "pcb", file: "t.kicad_pcb", rev: "x",
       layers: [{ name: "F.Cu", type: "signal", user: "F.Cu", color: "#f00" }], copper: ["F.Cu"],
       bbox: [0, 0, 40, 40], outline_bbox: [0, 0, 40, 40], nets: ["GND"], footprints: [], tracks, vias, zones: [], graphics: [], texts: [],
       rules: { defaults: rule, by_net_layer: {} }, unrouted: 0 }) as unknown as PcbDocument;
  const track = (uuid: string, y: number) => ({ uuid, t: "seg", a: [5, y], b: [9, y], w: 0.25, layer: "F.Cu", net: "GND", locked: false });
  const older = board([track("keep", 5), track("gone", 20), track("chg", 30)], [{ uuid: "v1", at: [10, 10], d: 0.6, drill: 0.3, layers: ["F.Cu", "B.Cu"], net: "GND" }]);
  const newer = board([track("keep", 5), track("chg", 31), track("new", 35)]);

  it("draws added / changed boxes and the removed track and via as ghosts", () => {
    const { ctx, calls } = recorder();
    const r = new PcbRenderer(canvas(ctx));
    const vp = new Viewport();
    const st = { hover: null, selected: null, net: null, layer: "F.Cu", hidden: new Set(), drag: null, route: null, shape: null, agent: null,
      box: null, lasso: null, ruler: null, gridOrigin: null, auxOrigin: null, flash: new Map(), markers: [], sel: new Set(), ratsnest: false, diff: diffMarks("pcb", older, newer) } as unknown as PcbViewState;
    try { r.draw(new PcbScene(newer), vp, st); } catch (e) { throw new Error(`draw failed: ${e}`); }
    expect(strokes(calls, DIFF_COLORS.added)).toHaveLength(1);
    expect(strokes(calls, DIFF_COLORS.changed)).toHaveLength(1);
    // removed: dashed boxes for the track and the via, from the older document
    expect(strokes(calls, DIFF_COLORS.removed)).toHaveLength(2);
  });
});

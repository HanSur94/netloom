import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Command } from "../src/api/client";
import type { PcbDocument } from "../src/api/types";
import { HOLE_SIZES } from "../src/app/holesPanel";
import { PcbEditor } from "../src/pcb/editor";
import { holeClashes } from "../src/pcb/holeClash";
import { PcbRenderer, PcbViewState } from "../src/pcb/render";
import { PcbScene } from "../src/pcb/scene";
import { Viewport } from "../src/core/viewport";

function doc(): PcbDocument {
  const rule = { class: "", clearance: 0.2, track_width: 0.25, via_diameter: 0.6, via_drill: 0.3 };
  return {
    version: 1, kind: "pcb", file: "t.kicad_pcb", rev: "x",
    layers: [{ name: "F.Cu", type: "signal", user: "F.Cu", color: "#f00" }],
    copper: ["F.Cu"], bbox: [0, 0, 40, 30], outline_bbox: [0, 0, 40, 30],
    nets: ["GND"],
    footprints: [{
      uuid: "f1", ref: "R1", value: "1k", lib: "R", props: {}, at: [30, 20], rot: 0, side: "F", locked: false, attrs: [],
      bbox: [29, 19, 31, 21], courtyard: [28.5, 18.5, 31.5, 21.5], graphics: [], texts: [],
      pads: [{ uuid: "p1", number: "1", type: "smd", shape: "rect", at: [30, 20], angle: 0, size: [1, 1], layers: ["F.Cu"],
        drill: null, net: "GND", polys: [], circle: null }],
    }],
    tracks: [{ uuid: "t1", t: "seg", a: [5, 10], b: [15, 10], w: 0.25, layer: "F.Cu", net: "GND", locked: false }],
    vias: [{ uuid: "v1", at: [10, 25], d: 0.6, drill: 0.3, layers: ["F.Cu"], net: "GND" }],
    zones: [],
    graphics: [{ uuid: "g1", t: "polygon", layer: "Edge.Cuts", w: 0.1, filled: false, pts: [[0, 0], [40, 0], [40, 30], [0, 30]] }],
    texts: [], ratsnest: [], unrouted: 0,
    rules: { classes: [], custom: [], defaults: rule, by_net_layer: {}, sources: { pro: false, dru: false }, approx: false, dropped: [] },
  };
}

describe("the client's view of a hole's courtyard", () => {
  const d = doc();
  const r = 3.45;
  it("is clear on free board", () => expect(holeClashes(d, [20, 15], r)).toBe(false));
  it("clashes outside the outline", () => expect(holeClashes(d, [45, 15], r)).toBe(true));
  it("clashes closer to the edge than the courtyard radius", () => {
    expect(holeClashes(d, [3, 15], r)).toBe(true);
    expect(holeClashes(d, [4, 15], r)).toBe(false);
  });
  it("clashes on a pad, a track and a via", () => {
    expect(holeClashes(d, [30, 20], r)).toBe(true);
    expect(holeClashes(d, [10, 12], r)).toBe(true);
    expect(holeClashes(d, [10, 25], r)).toBe(true);
  });
  it("clashes without any outline", () => expect(holeClashes({ ...d, graphics: [] }, [20, 15], r)).toBe(true));
});

const noop = () => undefined;

describe("the hole tool", () => {
  let sent: { cmds: Command[]; label: string }[];
  let status: string[];
  let toasts: string[];
  let ed: PcbEditor;
  let tools: string[];
  let refuse: string | null;
  let holes: unknown[];

  beforeEach(() => {
    vi.stubGlobal("window", { addEventListener: noop, devicePixelRatio: 1 });
    vi.stubGlobal("requestAnimationFrame", noop);
    vi.stubGlobal("ResizeObserver", class { observe = noop; });
    const canvas = { addEventListener: noop, getContext: () => null, style: {}, clientWidth: 400, clientHeight: 300 };
    holes = []; sent = []; status = []; toasts = []; tools = []; refuse = null;
    ed = new PcbEditor(canvas as unknown as HTMLCanvasElement, {
      commit: async (cmds, label, refused) => {
        sent.push({ cmds, label });
        if (refuse) { refused?.(refuse); return null; }
        for (const c of cmds) {
          if (c.op === "add-mounting-hole") holes.push(c.at);
          else if (c.op === "undo") holes.pop();
        }
        return [{}];
      },
      selection: noop,
      status: (t) => status.push(t),
      toast: (t) => toasts.push(t),
      toolChanged: (n) => tools.push(n),
    });
    ed.active = false;
    ed.setDocument(doc(), false);
  });
  afterEach(() => vi.unstubAllGlobals());

  const at = (x: number, y: number, button = 0) =>
    ({ sx: 0, sy: 0, world: [x, y] as [number, number], button, shift: false, alt: false, mod: false, panKey: false });
  const key = (k: string) => ed.key({ key: k, metaKey: false, ctrlKey: false, altKey: false } as KeyboardEvent);

  it("previews at the grid-snapped cursor, clear on free board and clashing on a pad", () => {
    ed.startHole("M3");
    expect(tools.at(-1)).toBe("hole");
    ed.tools.hole.move(at(20.1, 15.13));
    expect(ed.state.hole).toMatchObject({ at: [20, 15.25], clash: false, size: "M3", mm: 3.2, r: 3.45 });
    ed.tools.hole.move(at(30.05, 20.02));
    expect(ed.state.hole).toMatchObject({ at: [30, 20], clash: true });
  });

  it("sends one add-mounting-hole command with the snapped point and size on a click", async () => {
    ed.startHole("M2.5");
    ed.tools.hole.move(at(20.1, 15.13));
    ed.tools.hole.down(at(20.1, 15.13));
    await Promise.resolve();
    expect(sent).toHaveLength(1);
    expect(sent[0].cmds).toEqual([{ op: "add-mounting-hole", size: "M2.5", at: [20, 15.25] }]);
    expect(sent[0].label).toBe("mounting hole M2.5 placed at 20.00, 15.25 mm");
    await vi.waitFor(() => expect(tools.at(-1)).toBe("select"));
    expect(holes).toEqual([[20, 15.25]]);
    await ed.host.commit([{ op: "undo" }], "undo");
    expect(holes).toEqual([]);
    expect(ed.state.hole).toBeNull();
  });

  it("sends the click even when the preview is red", () => {
    ed.startHole("M3");
    ed.tools.hole.down(at(30, 20));
    expect(sent).toHaveLength(1);
  });

  it("ignores other buttons", () => {
    ed.startHole("M3");
    ed.tools.hole.down(at(20, 15, 2));
    expect(sent).toHaveLength(0);
  });

  it("shows a refusal with the panel's wording, stays in the tool, and places nothing", async () => {
    refuse = "the hole would overlap R1";
    ed.startHole("M3");
    ed.tools.hole.down(at(30, 20));
    await vi.waitFor(() => expect(toasts).toEqual(["Not placed: the hole would overlap R1. The board is unchanged."]));
    expect(tools.at(-1)).toBe("hole");
  });

  it("Esc leaves the tool and sends nothing", () => {
    ed.startHole("M3");
    ed.tools.hole.move(at(20, 15));
    expect(key("Escape")).toBe(true);
    expect(tools.at(-1)).toBe("select");
    expect(ed.state.hole).toBeNull();
    expect(sent).toHaveLength(0);
  });

  it("knows the courtyard radius of every library size", () => {
    expect(HOLE_SIZES.map((h) => h.courtyard)).toEqual([2.45, 2.95, 3.45]);
  });
});

describe("the hole preview on the canvas", () => {
  it("is drawn in screen space at the cursor, not under the board's world transform", () => {
    vi.stubGlobal("window", { devicePixelRatio: 1 });
    let tf = [1, 0, 0, 1, 0, 0];
    const stack: number[][] = [];
    const arcs: { tf: number[]; args: number[] }[] = [];
    const state: Record<string, unknown> = {};
    const ctx = new Proxy(state, {
      get(t, k: string) {
        if (k in t) return t[k];
        if (k === "measureText") return () => ({ width: 40 });
        return (...a: number[]) => {
          if (k === "setTransform") tf = a;
          if (k === "save") stack.push(tf);
          if (k === "restore") tf = stack.pop() ?? tf;
          if (k === "arc") arcs.push({ tf: [...tf], args: a });
        };
      },
      set(t, k: string, v) { t[k] = v; return true; },
    }) as unknown as CanvasRenderingContext2D;
    const canvas = { getContext: () => ctx, clientWidth: 400, clientHeight: 300, width: 400, height: 300 } as unknown as HTMLCanvasElement;
    const vp = new Viewport();
    vp.scale = 5; vp.ox = 10; vp.oy = 20;
    const st = { hover: null, selected: null, net: null, layer: "F.Cu", hidden: new Set(), drag: null, route: null, shape: null,
      box: null, lasso: null, ruler: null, gridOrigin: null, auxOrigin: null, flash: new Map(), markers: [], sel: new Set(),
      ratsnest: false, hole: { at: [20, 15], size: "M3", mm: 3.2, r: 3.45, clash: false } } as unknown as PcbViewState;
    new PcbRenderer(canvas).draw(new PcbScene(doc()), vp, st);
    const [sx, sy] = vp.toScreen([20, 15]);
    const ring = arcs.filter((a) => a.args[0] === sx && a.args[1] === sy);
    expect(ring.length).toBeGreaterThanOrEqual(2);
    for (const a of ring) expect(a.tf).toEqual([1, 0, 0, 1, 0, 0]);
  });
});

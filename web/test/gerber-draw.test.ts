import { describe, expect, it } from "vitest";
import { Viewport } from "../src/core/viewport";
import { boundsToScreen, GerberOverlay, PcbRenderer } from "../src/pcb/render";

// The renderer's overlay pass with a recording 2D context: what is drawn, where, and what is skipped.
function setup() {
  const draws: { img: unknown; x: number; y: number; w: number; h: number; alpha: number }[] = [];
  const ctx = new Proxy({ globalAlpha: 1 } as Record<string, unknown>, {
    get(t, k: string) {
      if (k in t) return t[k];
      if (k === "drawImage") return (img: unknown, x: number, y: number, w: number, h: number) => draws.push({ img, x, y, w, h, alpha: t.globalAlpha as number });
      return () => undefined;
    },
    set(t, k: string, v) { t[k] = v; return true; },
  }) as unknown as CanvasRenderingContext2D;
  const r = new PcbRenderer({ getContext: () => ctx, clientWidth: 400, clientHeight: 300 } as unknown as HTMLCanvasElement);
  const vp = new Viewport();
  vp.scale = 4; vp.ox = 10; vp.oy = 20;
  const priv = r as unknown as { vp: Viewport; st: unknown; overlays(scene: unknown): void };
  priv.vp = vp;
  priv.st = { hover: null, selected: null, sel: new Set(), markers: [], flash: new Map(), diff: null, box: null, lasso: null, drag: null };
  const run = () => { draws.length = 0; priv.overlays({ doc: { footprints: [] } }); return draws; };
  return { r, vp, run };
}

const layer = (name: string, o: Partial<GerberOverlay> = {}): GerberOverlay =>
  ({ name, bounds: [0, 0, 20, 10], img: { complete: true, naturalWidth: 10 } as HTMLImageElement, visible: true, ...o });

describe("gerber overlay drawing", () => {
  it("draws each visible, loaded layer once at its screen rect, translucent", () => {
    const { r, vp, run } = setup();
    r.gerber = [layer("F.Cu"), layer("B.Cu")];
    const d = run();
    expect(d).toHaveLength(2);
    expect(d[0]).toMatchObject({ ...boundsToScreen(vp, [0, 0, 20, 10]), img: r.gerber[0].img });
    expect(d[1].img).toBe(r.gerber[1].img);
    expect(d[0].alpha).toBeGreaterThan(0);
    expect(d[0].alpha).toBeLessThan(1);
  });

  it("skips a layer switched off, and draws it again when switched on", () => {
    const { r, run } = setup();
    r.gerber = [layer("F.Cu"), layer("B.Cu")];
    r.gerber[0].visible = false;
    expect(run().map((x) => x.img)).toEqual([r.gerber[1].img]);
    r.gerber[0].visible = true;
    expect(run()).toHaveLength(2);
  });

  it("skips a layer whose image has not loaded, and draws nothing for []", () => {
    const { r, run } = setup();
    r.gerber = [layer("F.Cu", { img: { complete: false, naturalWidth: 0 } as HTMLImageElement })];
    expect(run()).toHaveLength(0);
    r.gerber = [];
    expect(run()).toHaveLength(0);
  });
});

import { describe, expect, it } from "vitest";
import { Viewport } from "../src/core/viewport";
import { boundsToScreen } from "../src/pcb/render";

describe("gerber overlay placement", () => {
  it("maps bounds in mm to a screen rectangle through the viewport", () => {
    const vp = new Viewport();
    vp.scale = 4; vp.ox = 10; vp.oy = 20;
    expect(boundsToScreen(vp, [0, 0, 50, 30])).toEqual({ x: 10, y: 20, w: 200, h: 120 });
  });

  it("keeps the same board position after pan and zoom", () => {
    const vp = new Viewport();
    vp.scale = 8; vp.ox = -30; vp.oy = 5;
    const r = boundsToScreen(vp, [10, 5, 20, 15]);
    expect(r).toEqual({ x: 50, y: 45, w: 80, h: 80 });
    expect(vp.toWorld(r.x, r.y)).toEqual([10, 5]);
  });
});

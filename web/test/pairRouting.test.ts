import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Command } from "../src/api/client";
import type { PcbDocument, PcbPad, Pt } from "../src/api/types";
import { showPair } from "../src/app/pcbWorkspace";
import { PcbEditor } from "../src/pcb/editor";
import { offsetPolyline, pairCentre, pairTracks } from "../src/pcb/pair";
import type { DiffPairSpec } from "../src/pcb/pair";

const W = 0.2;
const GAP = 0.15;
const PITCH = W + GAP;

/** Distance from p to the infinite line through a and b. */
const lineDist = (p: Pt, a: Pt, b: Pt) =>
  Math.abs((b[0] - a[0]) * (a[1] - p[1]) - (a[0] - p[0]) * (b[1] - a[1])) / Math.hypot(b[0] - a[0], b[1] - a[1]);

describe("pair geometry", () => {
  const check = (center: Pt[]) => {
    const [left, right] = pairTracks(center, W, GAP);
    expect(left).toHaveLength(center.length);
    expect(right).toHaveLength(center.length);
    for (let i = 1; i < center.length; i++) {
      const [a, b] = [center[i - 1], center[i]];
      const len = Math.hypot(b[0] - a[0], b[1] - a[1]);
      for (const [line, sign] of [[left, 1], [right, -1]] as [Pt[], number][]) {
        const dx = line[i][0] - line[i - 1][0];
        const dy = line[i][1] - line[i - 1][1];
        // parallel to the centreline segment, same direction
        expect(Math.abs(dx * (b[1] - a[1]) - dy * (b[0] - a[0])) / len).toBeLessThan(1e-6);
        expect(dx * (b[0] - a[0]) + dy * (b[1] - a[1])).toBeGreaterThan(0);
        // PITCH / 2 from the centreline, on its own side
        expect(lineDist(line[i - 1], a, b)).toBeCloseTo(PITCH / 2, 6);
        expect(lineDist(line[i], a, b)).toBeCloseTo(PITCH / 2, 6);
        const side = (b[0] - a[0]) * (line[i][1] - a[1]) - (b[1] - a[1]) * (line[i][0] - a[0]);
        expect(Math.sign(side)).toBe(sign);
      }
      // centre to centre of the two tracks: PITCH
      expect(lineDist(left[i], right[i - 1], right[i])).toBeCloseTo(PITCH, 6);
    }
  };

  it("offsets a straight centreline by (width + gap) / 2 on each side", () => {
    check([[0, 0], [10, 0]]);
    const [l, r] = pairTracks([[0, 0], [10, 0]], W, GAP);
    expect(l).toEqual([[0, PITCH / 2], [10, PITCH / 2]]);
    expect(r).toEqual([[0, -PITCH / 2], [10, -PITCH / 2]]);
  });

  it("keeps both tracks parallel through a 45° bend", () => {
    check([[0, 0], [10, 0], [20, 10]]);
    check([[0, 0], [10, 10], [20, 10], [20, 0]]);
  });

  it("drops repeated points and returns copies for a single point", () => {
    expect(offsetPolyline([[1, 1], [1, 1], [5, 1]], 1)).toEqual([[1, 2], [5, 2]]);
    expect(offsetPolyline([[1, 1]], 1)).toEqual([[1, 1]]);
  });
});

const noop = () => undefined;

function pad(uuid: string, number: string, at: Pt, net: string, h = 0.3, hy = h): PcbPad {
  return { uuid, number, type: "smd", shape: "rect", at, angle: 0, size: [2 * h, 2 * hy] as [number, number], layers: ["F.Cu"],
    drill: null, net, circle: null,
    polys: [[[at[0] - h, at[1] - hy], [at[0] + h, at[1] - hy], [at[0] + h, at[1] + hy], [at[0] - h, at[1] + hy]] as Pt[]] };
}

function fp(uuid: string, ref: string, at: Pt, pads: ReturnType<typeof pad>[]) {
  return { uuid, ref, value: "", lib: "X", props: {}, at, rot: 0, side: "F", locked: false, attrs: [],
    bbox: [at[0] - 2, at[1] - 2, at[0] + 2, at[1] + 2], courtyard: [at[0] - 2, at[1] - 2, at[0] + 2, at[1] + 2],
    graphics: [], texts: [], pads };
}

const J_DP: Pt = [5, 10];
const J_DN: Pt = [5, 11];
const U_DP: Pt = [25, 20];
const U_DN: Pt = [25, 21];

function doc(): PcbDocument {
  const rule = { class: "", clearance: 0.2, track_width: 0.5, via_diameter: 0.6, via_drill: 0.3 };
  return {
    version: 1, kind: "pcb", file: "t.kicad_pcb", rev: "x",
    layers: [{ name: "F.Cu", type: "signal", user: "F.Cu", color: "#f00" }],
    copper: ["F.Cu"], bbox: [0, 0, 40, 30], outline_bbox: [0, 0, 40, 30],
    nets: ["GND", "USB_D+", "USB_D-"],
    footprints: [
      fp("j1", "J1", [5, 10.5], [pad("j1p1", "1", J_DP, "USB_D+"), pad("j1p2", "2", J_DN, "USB_D-"), pad("j1p3", "3", [5, 12], "GND")]),
      fp("u1", "U1", [25, 20.5], [pad("u1p1", "1", U_DP, "USB_D+"), pad("u1p2", "2", U_DN, "USB_D-"), pad("u1p3", "3", [25, 22], "GND")]),
    ],
    tracks: [], vias: [], zones: [],
    graphics: [{ uuid: "g1", t: "polygon", layer: "Edge.Cuts", w: 0.1, filled: false, pts: [[0, 0], [40, 0], [40, 30], [0, 30]] }],
    texts: [], ratsnest: [], unrouted: 0,
    rules: { classes: [], custom: [], defaults: rule, by_net_layer: {}, sources: { pro: false, dru: false }, approx: false, dropped: [] },
  } as unknown as PcbDocument;
}

const spec: DiffPairSpec = { base: "USB_D", positive: "USB_D+", negative: "USB_D-", width: W, gap: GAP };

describe("pair routing in the route tool", () => {
  let sent: Command[][];
  const statuses: string[] = [];
  let pairState: boolean[];
  let ed: PcbEditor;

  beforeEach(() => {
    vi.stubGlobal("window", { addEventListener: noop, devicePixelRatio: 1 });
    vi.stubGlobal("requestAnimationFrame", noop);
    vi.stubGlobal("ResizeObserver", class { observe = noop; });
    const canvas = { addEventListener: noop, getContext: () => null, style: {}, clientWidth: 400, clientHeight: 300 };
    sent = []; pairState = [];
    ed = new PcbEditor(canvas as unknown as HTMLCanvasElement, {
      commit: async (cmds) => { sent.push(cmds); return [{}]; },
      selection: noop, status: (s: string) => { if (s) statuses.push(s); }, toolChanged: noop,
      pairChanged: (on) => pairState.push(on),
    });
    ed.active = false;
    ed.setDocument(doc(), false);
    ed.vp.scale = 40; // pads are 1 mm apart: the hit tolerance must stay below that
    ed.setPairs([spec]);
    ed.use("route");
  });
  afterEach(() => vi.unstubAllGlobals());

  const at = (p: Pt) => ({ sx: 0, sy: 0, world: p, button: 0, shift: false, alt: false, mod: false, panKey: false });
  const key = (k: string) => ed.key({ key: k, metaKey: false, ctrlKey: false, altKey: false } as KeyboardEvent);
  const route = (from: Pt, to: Pt) => {
    const t = ed.tools.route;
    t.down(at(from));
    t.move(at(to));
    t.down(at(to));
  };
  const tracks = () =>
    sent.flat().filter((c) => c.op === "add-track") as unknown as { net: string; width: number; points: Pt[] }[];
  const near = (a: Pt, b: Pt) => expect(Math.hypot(a[0] - b[0], a[1] - b[1])).toBeLessThan(1e-6);

  it("is off by default and key P toggles it, is consumed, and is reported to the host", () => {
    expect(ed.pairOn).toBe(false);
    expect(key("p")).toBe(true);
    expect(ed.pairOn).toBe(true);
    expect(key("P")).toBe(true);
    expect(ed.pairOn).toBe(false);
    expect(pairState).toEqual([true, false]);
  });

  it("routes two tracks with the pair width, one per net, a pitch apart", () => {
    key("p");
    route(J_DP, U_DP);
    const t = tracks();
    expect(t).toHaveLength(2);
    expect(t.map((c) => c.net).sort()).toEqual(["USB_D+", "USB_D-"]);
    for (const c of t) expect(c.width).toBe(W); // not the class width 0.5
    const dp = t.find((c) => c.net === "USB_D+")!.points;
    const dn = t.find((c) => c.net === "USB_D-")!.points;
    // interior (offset) points are the centreline shifted by PITCH on each side: the centre-to-centre distance of the offset lines is PITCH
    const inner = (pts: Pt[]) => pts.slice(1, -1);
    expect(inner(dp).length).toBe(inner(dn).length);
    expect(inner(dp).length).toBeGreaterThanOrEqual(2);
    for (let i = 1; i < inner(dp).length; i++) {
      const [a, b] = [inner(dn)[i - 1], inner(dn)[i]];
      expect(lineDist(inner(dp)[i], a, b)).toBeCloseTo(PITCH, 6);
      expect(lineDist(inner(dp)[i - 1], a, b)).toBeCloseTo(PITCH, 6);
    }
  });

  it("starts each track on its own connector pad and ends it on its own IC pad", () => {
    key("p");
    route(J_DP, U_DP);
    const dp = tracks().find((c) => c.net === "USB_D+")!.points;
    const dn = tracks().find((c) => c.net === "USB_D-")!.points;
    near(dp[0], J_DP);
    near(dn[0], J_DN);
    near(dp[dp.length - 1], U_DP);
    near(dn[dn.length - 1], U_DN);
  });

  it("ends on the own pad whichever pair pad of the IC is clicked", () => {
    key("p");
    route(J_DP, U_DN);
    const dp = tracks().find((c) => c.net === "USB_D+")!.points;
    const dn = tracks().find((c) => c.net === "USB_D-")!.points;
    near(dp[0], J_DP);
    near(dp[dp.length - 1], U_DP);
    near(dn[0], J_DN);
    near(dn[dn.length - 1], U_DN);
  });

  it("starts from the negative pad too", () => {
    key("p");
    route(J_DN, U_DP);
    const dp = tracks().find((c) => c.net === "USB_D+")!.points;
    const dn = tracks().find((c) => c.net === "USB_D-")!.points;
    near(dp[0], J_DP);
    near(dn[0], J_DN);
    near(dn[dn.length - 1], U_DN);
  });

  describe("pads side by side along the route direction", () => {
    // pad rows like the USB fixture: D+ / D- / GND along x at J1 and U1
    const row = (): PcbDocument => {
      const d = doc();
      d.footprints = <PcbDocument["footprints"]>(<unknown>[
        fp("j1", "J1", [100, 100], [pad("a", "1", [99.6, 100], "USB_D+", 0.2, 0.6), pad("b", "2", [100.4, 100], "USB_D-", 0.2, 0.6), pad("c", "3", [101.6, 100], "GND", 0.2, 0.6)]),
        fp("u1", "U1", [130, 100], [pad("d", "1", [129.6, 100], "USB_D+", 0.2, 0.6), pad("e", "2", [130.4, 100], "USB_D-", 0.2, 0.6), pad("f", "3", [131.6, 100], "GND", 0.2, 0.6)]),
      ]);
      d.bbox = [90, 90, 140, 110];
      return d;
    };
    const R_DP: Pt = [99.6, 100];
    const R_DN: Pt = [100.4, 100];
    const U_P: Pt = [129.6, 100];
    const U_N: Pt = [130.4, 100];

    // a track must not run over a pad of another net (pads are 0.6 square)
    const overForeignPad = (pts: Pt[], net: string) => {
      for (const f of ed.scene!.doc.footprints)
        for (const p of f.pads)
          if (p.net !== net)
            for (let i = 1; i < pts.length; i++) {
              const [a, b] = [pts[i - 1], pts[i]];
              for (let k = 0; k <= 200; k++) {
                const x = a[0] + ((b[0] - a[0]) * k) / 200;
                const y = a[1] + ((b[1] - a[1]) * k) / 200;
                if (Math.abs(x - p.at[0]) < 0.3 && Math.abs(y - p.at[1]) < 0.3) return true;
              }
            }
      return false;
    };
    const cross = (a: Pt, b: Pt, c: Pt, d: Pt) => {
      const o = (p: Pt, q: Pt, r: Pt) => Math.sign((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]));
      return o(a, b, c) * o(a, b, d) < 0 && o(c, d, a) * o(c, d, b) < 0;
    };

    it("leaves the pad row sideways and never runs over a foreign pad or across the partner", () => {
      ed.setDocument(row(), false);
      ed.vp.scale = 40;
      key("p");
      route(R_DP, U_P);
      const t = tracks();
      expect(t).toHaveLength(2);
      const dp = t.find((c) => c.net === "USB_D+")!.points;
      const dn = t.find((c) => c.net === "USB_D-")!.points;
      near(dp[0], R_DP); near(dn[0], R_DN);
      near(dp[dp.length - 1], U_P); near(dn[dn.length - 1], U_N);
      expect(overForeignPad(dp, "USB_D+")).toBe(false);
      expect(overForeignPad(dn, "USB_D-")).toBe(false);
      for (let i = 1; i < dp.length; i++)
        for (let j = 1; j < dn.length; j++) expect(cross(dp[i - 1], dp[i], dn[j - 1], dn[j])).toBe(false);
    });

    // every track the backend would be sent must keep the board clearance to foreign copper
    const clearOfCopper = () => {
      const t = tracks();
      expect(t).toHaveLength(2);
      for (const c of t)
        for (let i = 1; i < c.points.length; i++)
          expect(ed.scene!.clearance(c.points[i - 1], c.points[i], c.width, "F.Cu", c.net)).toBeGreaterThanOrEqual(0.2);
    };
    const bends: [string, Pt[]][] = [
      ["straight", []],
      ["bend above", [[110, 95]]],
      ["bend below", [[110, 105]]],
      ["bend right next to the GND pad", [[103, 99]]],
    ];
    for (const gap of [GAP, 0.4]) {
      for (const [name, via] of bends) {
        it(`keeps clear of the GND pad: ${name}, gap ${gap}`, () => {
          ed.setDocument(row(), false);
          ed.vp.scale = 40;
          ed.setPairs([{ ...spec, gap }]);
          key("p");
          const t = ed.tools.route;
          t.down(at(R_DP));
          for (const p of via) { t.move(at(p)); t.down(at(p)); }
          t.move(at(U_P));
          t.down(at(U_P));
          clearOfCopper();
        });
      }
    }

    it("refuses a pair that cannot clear the copper instead of sending it", () => {
      const d = row();
      // a foreign pad right on the way out of the pad row, on both sides
      d.footprints[0].pads.push(pad("x1", "4", [99.6, 100.9], "GND", 0.2, 0.6), pad("x2", "5", [100.4, 100.9], "GND", 0.2, 0.6),
        pad("x3", "6", [99.6, 99.1], "GND", 0.2, 0.6), pad("x4", "7", [100.4, 99.1], "GND", 0.2, 0.6));
      ed.setDocument(d, false);
      ed.vp.scale = 40;
      key("p");
      route(R_DP, U_P);
      expect(tracks()).toHaveLength(0);
      expect(statuses[statuses.length - 1]).toMatch(/^Blocked/);
    });

    it("pairCentre fixes the sides so each net meets its own pad on that side", () => {
      const out = pairCentre([[100, 100], [130, 100]], R_DP, R_DN, { a: U_P, b: U_N });
      expect(out.center.length).toBeGreaterThan(2);
      // the first stub is perpendicular to the pad axis
      expect(Math.abs(out.center[1][0] - out.center[0][0])).toBeLessThan(1e-9);
      const [l, r] = pairTracks(out.center, W, GAP);
      const [dp, dn] = out.aLeft ? [l, r] : [r, l];
      // D+ starts next to its pad (x 99.6), D- next to its pad (x 100.4); same at U1
      expect(dp[0][0]).toBeLessThan(dn[0][0]);
      expect(dp[dp.length - 1][0]).toBeLessThan(dn[dn.length - 1][0]);
    });
  });

  it("routes a single track as before on a net outside any confirmed pair", () => {
    key("p");
    route([5, 12], [25, 22]);
    const t = tracks();
    expect(t).toHaveLength(1);
    expect(t[0]).toMatchObject({ net: "GND", width: 0.5 });
    near(t[0].points[0], [5, 12]);
  });

  it("treats a pair that is not in the confirmed list as a single net", () => {
    ed.setPairs([]);
    key("p");
    route(J_DP, U_DP);
    expect(tracks()).toHaveLength(1);
    expect(tracks()[0].net).toBe("USB_D+");
  });

  it("routes a single track from the anchor of the pad with pair off", () => {
    route(J_DP, U_DP);
    const t = tracks();
    expect(t).toHaveLength(1);
    expect(t[0]).toMatchObject({ net: "USB_D+", width: 0.5 });
    near(t[0].points[0], J_DP);
    near(t[0].points[t[0].points.length - 1], U_DP);
  });
});

describe("pair button", () => {
  const fake = () => {
    const attrs: Record<string, string> = {};
    const cls = new Set<string>();
    return {
      attrs,
      cls,
      setAttribute: (k: string, v: string) => void (attrs[k] = v),
      classList: { toggle: (c: string, on: boolean) => void (on ? cls.add(c) : cls.delete(c)) },
    };
  };
  it("shows the switch state with aria-pressed and the selection highlight", () => {
    const b = fake();
    showPair(b, true);
    expect(b.attrs["aria-pressed"]).toBe("true");
    expect(b.cls.has("sel")).toBe(true);
    showPair(b, false);
    expect(b.attrs["aria-pressed"]).toBe("false");
    expect(b.cls.has("sel")).toBe(false);
  });
});

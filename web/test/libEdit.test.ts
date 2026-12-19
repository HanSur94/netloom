import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FpEditPane } from "../src/app/fpEdit";
import { libFootprintPackages, libFootprintPackageStock } from "../src/api/client";
import * as S from "../src/app/symEditModel";
import * as F from "../src/app/fpEditModel";
import type { FpDesc, SymDesc } from "../src/api/types";

const sym = (): SymDesc => {
  let s = S.emptySymbol("T");
  s = S.addPin(s, [-7.5, 0.2], 1);
  s = S.addPin(s, [7.7, 0.1], 1);
  return s;
};

describe("symbol editor model", () => {
  it("snaps to the 1.27 mm grid", () => {
    expect(S.snap(1.3)).toBe(1.27);
    expect(S.snapPt([-7.5, 0.2])).toEqual([-7.62, 0]);
  });
  it("adds numbered pins that point at the body", () => {
    const s = sym();
    expect(s.pins.map((p) => [p.number, p.at, p.angle])).toEqual([["1", [-7.62, 0], 0], ["2", [7.62, 0], 180]]);
    expect(S.nextNumber({ ...s, pins: [{ ...s.pins[0], number: "2" }] })).toBe("1");
    expect(S.pinEnd(s.pins[1])).toEqual([5.08, 0]);
  });
  it("edits, moves and removes without touching the input", () => {
    const s = sym();
    const e = S.editPin(s, 0, { name: "IN", type: "input" });
    expect(e.pins[0].name).toBe("IN");
    expect(s.pins[0].name).toBe("P1");
    const m = S.moveSel(s, { kind: "pin", index: 0 }, [0.3, 2.6]);
    expect(m.pins[0].at).toEqual([-7.62, 2.54]);
    expect(S.moveSel(s, { kind: "pin", index: 0 }, [0.2, 0.2])).toBe(s);
    const g = S.moveSel(s, { kind: "graphic", index: 0 }, [1.27, 0]);
    expect(g.graphics[0].a).toEqual([-3.81, 5.08]);
    expect(S.removeSel(s, { kind: "pin", index: 0 }).pins.map((p) => p.number)).toEqual(["2"]);
    expect(S.removeSel(s, { kind: "graphic", index: 0 }).graphics).toEqual([]);
  });
  it("leaves a locked shape where it is", () => {
    const s: SymDesc = { ...sym(), graphics: [{ unit: 0, kind: "arc", locked: true, raw: "(arc)", data: {} }] };
    expect(S.moveSel(s, { kind: "graphic", index: 0 }, [2.54, 0])).toBe(s);
  });
  it("adds rectangles and polylines, dropping empty ones", () => {
    const s = sym();
    expect(S.addRect(s, [0, 0], [0.1, 3], 1)).toBe(s);
    expect(S.addRect(s, [0, 0], [2.5, 2.5], 1).graphics[1]).toMatchObject({ kind: "rect", a: [0, 0], b: [2.54, 2.54], unit: 1 });
    expect(S.addPoly(s, [[0, 0], [0.1, 0.1]], 1)).toBe(s);
    expect(S.addPoly(s, [[0, 0], [2.5, 0], [2.6, 0.1], [2.5, 2.5]], 2).graphics[1].pts).toEqual([[0, 0], [2.54, 0], [2.54, 2.54]]);
  });
  it("units: a tab shows its own and the shared items; removing a unit drops its items", () => {
    let s = S.setUnits(sym(), 2);
    s = S.addPin(s, [0, 7.62], 2);
    expect(s.pins.filter((p) => S.inUnit(p, 1)).length).toBe(2);
    expect(s.pins.filter((p) => S.inUnit(p, 2)).length).toBe(1);
    expect(s.graphics.filter((g) => S.inUnit(g, 2)).length).toBe(1);
    expect(S.setUnits(s, 1).pins.length).toBe(2);
    expect(S.setUnits(s, 0).units).toBe(1);
  });
  it("draws the unit with indexes, selection and flagged pins", () => {
    const s = sym();
    const svg = S.symbolEditSvg(s, 1, { kind: "pin", index: 1 }, new Set([0]));
    expect(svg).toContain('data-pin="0"');
    expect(svg).toContain('data-pin="1"');
    expect(svg).toContain('data-graphic="0"');
    expect(svg.match(/#c62828/g)?.length).toBeGreaterThan(0);       // pin 0 is flagged
    expect(svg.match(/#1565c0/g)?.length).toBeGreaterThan(0);       // pin 1 is selected
    expect(S.symbolEditSvg(S.setUnits(s, 2), 2, null)).not.toContain("data-pin");
    expect([...S.flaggedPins([{ level: "error", code: "x", text: "", pins: [3, 4] }, { level: "warning", code: "y", text: "" }])]).toEqual([3, 4]);
  });
  it("the view box holds every pin with a margin, Y flipped", () => {
    const s = S.addPin(sym(), [0, 10.16], 1);
    const [x0, y0, x1, y1] = S.viewBox(s, 1);
    expect(x0).toBeLessThan(-7.62);
    expect(x1).toBeGreaterThan(7.62);
    expect(y0).toBeLessThan(-10.16);
    expect(y1).toBeGreaterThan(5.08);
  });
});

const fp = (): FpDesc => F.addPad(F.addPad(F.emptyFootprint("T"), [-1.02, 0]), [1.03, 0.01]);

describe("footprint editor model", () => {
  it("adds numbered pads on the 0.05 mm grid", () => {
    const d = fp();
    expect(d.pads.map((p) => [p.number, p.at])).toEqual([["1", [-1, 0]], ["2", [1.05, 0]]]);
    expect(F.nextPadNumber({ ...d, pads: [{ ...d.pads[0], number: "A7" }] })).toBe("1");
  });
  it("a new pad takes the shape of the selected one", () => {
    const d = F.editPad(fp(), 0, { size: [2, 0.5], shape: "rect" });
    const n = F.addPad(d, [0, 2], d.pads[0]).pads[2];
    expect([n.number, n.size, n.shape]).toEqual(["3", [2, 0.5], "rect"]);
    n.size[0] = 9;
    expect(d.pads[0].size).toEqual([2, 0.5]);                         // not shared
  });
  it("switching the pad type brings layers and a drill", () => {
    const d = F.editPad(fp(), 0, { type: "thru_hole" });
    expect(d.pads[0]).toMatchObject({ type: "thru_hole", layers: ["*.Cu", "*.Mask"], drill: 0.6, shape: "circle" });
    const back = F.editPad(d, 0, { type: "smd" });
    expect(back.pads[0]).toMatchObject({ type: "smd", layers: ["F.Cu", "F.Paste", "F.Mask"], drill: null });
  });
  it("moves and removes", () => {
    const d = fp();
    expect(F.moveSel(d, { kind: "pad", index: 0 }, [0.26, -0.5]).pads[0].at).toEqual([-0.75, -0.5]);
    expect(F.moveSel(d, { kind: "pad", index: 0 }, [0.01, 0.01])).toBe(d);
    expect(F.removeSel(d, { kind: "pad", index: 0 }).pads.map((p) => p.number)).toEqual(["2"]);
  });
  it("adds an array, optionally in place of its template", () => {
    const d = fp();
    const more = [F.defaultPad("A1", [0, 3]), F.defaultPad("A2", [1, 3])];
    expect(F.addArray(d, more).pads.map((p) => p.number)).toEqual(["1", "2", "A1", "A2"]);
    expect(F.addArray(d, more, 0).pads.map((p) => p.number)).toEqual(["2", "A1", "A2"]);
  });
  it("draws a courtyard around everything", () => {
    const d = F.withCourtyard(fp());
    const c = d.graphics.find((g) => g.layer === "F.CrtYd")!;
    expect(c.a).toEqual([-1.8, -0.75]);
    expect(c.b).toEqual([1.8, 0.75]);
    expect(F.withCourtyard(d).graphics.filter((g) => g.layer === "F.CrtYd").length).toBe(1);
  });
  it("draws pads with indexes, selection and flags", () => {
    const d = F.editPad(fp(), 1, { type: "thru_hole" });
    const svg = F.footprintEditSvg(d, { kind: "pad", index: 0 }, new Set([1]));
    expect(svg).toContain('data-pad="0"');
    expect(svg).toContain(F.FP_COLORS.sel);
    expect(svg).toContain(F.FP_COLORS.bad);
    expect(svg).toContain(F.FP_COLORS.pth);
    expect([...F.flaggedPads([{ level: "error", code: "pad-overlap", text: "", pads: [0, 1] }])]).toEqual([0, 1]);
  });
  it("builds array requests and names what is wrong", () => {
    const pad = F.defaultPad("1", [0, 0]);
    const base = { kind: "grid", rows: "2", cols: "3", pitch_x: "0.8", pitch_y: "", numbering: "jedec", count: "8", radius: "3", start_angle: "", rotate: true };
    expect(F.arrayRequest(base, pad)).toMatchObject({ kind: "grid", rows: 2, cols: 3, pitch_x: 0.8, pitch_y: 0.8, numbering: "jedec" });
    expect(F.arrayRequest({ ...base, rows: "0" }, pad)).toMatch(/rows/);
    expect(F.arrayRequest({ ...base, pitch_x: "0" }, pad)).toMatch(/pitch/);
    expect(F.arrayRequest({ ...base, kind: "circular" }, pad)).toMatchObject({ kind: "circular", count: 8, radius: 3, start_angle: 0, rotate: true });
    expect(F.arrayRequest({ ...base, kind: "circular", radius: "" }, pad)).toMatch(/radius/);
  });
});

describe("footprint editor: Package generator", () => {
  const settle = () => new Promise((r) => setTimeout(r, 0));
  const STOCK = "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm";
  /** A server stand-in: names, and per name a stock id or a thing that fails; every call is logged. */
  function server(names: string[], stock: Record<string, string | null | Error | Promise<string | null>> = {}) {
    const log: string[] = [];
    const api: F.PackageApi = {
      packages: async () => { log.push("packages"); return names; },
      stock: async (n) => {
        log.push(`stock ${n}`);
        const s = stock[n] ?? null;
        if (s instanceof Error) throw s;
        return s;
      },
    };
    return { api, log };
  }

  it("lists Package next to Chip, SOIC and BGA", () => {
    expect(Object.keys(F.GEN_KINDS)).toEqual(["chip", "soic", "bga", "package"]);
    expect(F.GEN_KINDS.package).toBe("Package (by name)");
  });

  it("takes its names from the server, in the server's order, and picks the first", async () => {
    const s = server(["QFN-32-EP", "DIP-8", "A-1"]);
    const p = new F.PackagePicker(s.api, () => {});
    const load = p.load();
    expect(p.status).toBe("loading");
    await load;
    expect(p.status).toBe("ready");
    expect(p.names).toEqual(["QFN-32-EP", "DIP-8", "A-1"]);
    expect(p.picked).toBe("QFN-32-EP");
    await settle();
    expect(s.log).toEqual(["packages", "stock QFN-32-EP"]);
  });

  it("fetches the names again every time and shows what the server says now", async () => {
    let names = ["A"];
    const p = new F.PackagePicker({ packages: async () => names, stock: async () => null }, () => {});
    await p.load();
    names = ["B", "C"];
    await p.load();
    expect(p.names).toEqual(["B", "C"]);
  });

  it("keeps the server's message when the names fetch fails", async () => {
    const p = new F.PackagePicker({ packages: async () => { throw new Error("boom"); }, stock: async () => null }, () => {});
    await p.load();
    expect(p.status).toBe("failed");
    expect(p.error).toBe("boom");
    expect(p.names).toEqual([]);
  });

  it("shows the stock id for a lib_id and none for null or a failed lookup", async () => {
    const s = server(["QFN-32-EP", "TSSOP-14", "DIP-8"], { "QFN-32-EP": STOCK, "DIP-8": new Error("x") });
    const p = new F.PackagePicker(s.api, () => {});
    await p.load();
    await settle();
    expect(p.stock).toBe(STOCK);
    p.pick("TSSOP-14");
    expect(p.stock).toBeNull();           // gone at once
    await settle();
    expect(p.stock).toBeNull();           // lib_id null
    p.pick("QFN-32-EP");
    await settle();
    expect(p.stock).toBe(STOCK);
    p.pick("DIP-8");
    await settle();
    expect(p.stock).toBeNull();           // failed lookup is silent
    expect(s.log.filter((l) => l.startsWith("stock"))).toEqual(["stock QFN-32-EP", "stock TSSOP-14", "stock QFN-32-EP", "stock DIP-8"]);
  });

  it("drops a late stock reply for a name that is no longer picked", async () => {
    let release!: (v: string) => void;
    const late = new Promise<string | null>((r) => { release = r; });
    const s = server(["A", "B"], { A: late });
    const p = new F.PackagePicker(s.api, () => {});
    await p.load();
    p.pick("B");
    release("Lib:Late");
    await settle();
    expect(p.picked).toBe("B");
    expect(p.stock).toBeNull();
  });

  it("drops names and stock that arrive after cancel or after a newer load", async () => {
    let release!: (v: string[]) => void;
    const slow = new Promise<string[]>((r) => { release = r; });
    let changes = 0;
    const p = new F.PackagePicker({ packages: () => slow, stock: async () => STOCK }, () => { changes++; });
    const first = p.load();
    p.cancel();
    const before = changes;
    release(["A"]);
    await first;
    expect(p.names).toEqual([]);
    expect(changes).toBe(before);
    expect(p.status).toBe("idle");
  });
});

// The pane without a DOM: every queried element is a stub that keeps what was written to it.
class Stub {
  innerHTML = ""; textContent = ""; value = ""; hidden = false; disabled = false; checked = false; dataset: Record<string, string> = {};
  classList = { toggle() {}, add() {}, remove() {} };
  style: Record<string, string> = {};
  setAttribute() {}
  querySelectorAll() { return []; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 100, height: 100 }; }
  closest() { return null; }
  focus() {}
  addEventListener() {}
}
function mountPane() {
  const els = new Map<string, Stub>();
  const handlers: Record<string, (e: unknown) => void> = {};
  const el = {
    innerHTML: "",
    addEventListener: (t: string, h: (e: unknown) => void) => { handlers[t] = h; },
    querySelector: (sel: string) => { if (!els.has(sel)) els.set(sel, new Stub()); return els.get(sel); },
    querySelectorAll: () => [],
  };
  const pane = new FpEditPane(el as unknown as HTMLElement, { toast() {}, saved() {} });
  const click = (act: string) => handlers.click({ target: { closest: (s: string) => (s === "[data-act]" ? { dataset: { act } } : null) } });
  const change = (name: string, value: string) => {
    // like a real select: the panel's field holds what was chosen
    const field = els.get(`[data-panel] [name=${name}]`) ?? new Stub();
    field.value = value;
    els.set(`[data-panel] [name=${name}]`, field);
    handlers.change({ target: { name, value, closest: (s: string) => (s === "[data-panel]" ? {} : null) } });
  };
  return { pane, els, click, change, panelHtml: () => els.get("[data-panel]")!.innerHTML, note: () => els.get("[data-note]")!.textContent, name: () => (els.get("input[name=name]") as Stub).value };
}

describe("footprint editor pane: Package generator", () => {
  const STOCK = "Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm";
  const NAMES = ["QFN-32-EP", "TSSOP-14", "DIP-8"];
  const fpOf = (name: string, pads: number): FpDesc => ({ ...F.emptyFootprint(), name, pads: Array.from({ length: pads }, (_, i) => F.defaultPad(String(i + 1), [i, 0])) });
  const info = (fp: FpDesc) => ({ ok: true, footprint: fp, checks: [], local: false, pad_types: [], pad_shapes: [], pad_props: [], chip_sizes: [] });
  const settle = () => new Promise((r) => setTimeout(r, 0));
  let calls: { url: string; body?: string }[];
  let stockOf: Record<string, string | null>;
  let routes: Record<string, { status?: number; body: unknown }>;

  beforeEach(() => {
    calls = [];
    stockOf = { "QFN-32-EP": STOCK };
    routes = {};
    vi.stubGlobal("document", { activeElement: null });
    vi.stubGlobal("window", { setTimeout: (f: () => void) => setTimeout(f, 0) });
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body as string | undefined });
      let r: { status?: number; body: unknown } = routes[url] ?? { status: 404, body: { error: "no route" } };
      const m = /\/packages\/([^/]+)\/stock$/.exec(url);
      if (url.endsWith("/footprint/packages")) r = routes[url] ?? { body: { ok: true, packages: NAMES } };
      else if (m) r = { body: { ok: true, lib_id: stockOf[decodeURIComponent(m[1])] ?? null } };
      else if (url.includes("/libedit/footprint?id=")) r = routes[url] ?? { body: info(fpOf("QFN-32-1EP_5x5mm_P0.5mm", 33)) };
      else if (url.endsWith("/footprint/generate")) r = routes[url] ?? { body: info(fpOf("TSSOP-14", 14)) };
      else if (url.endsWith("/footprint/check")) r = { body: { ok: true, checks: [], preview: null } };
      return new Response(JSON.stringify(r.body), { status: r.status ?? 200 });
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  async function openPackage() {
    const m = mountPane();
    m.click("gen");
    m.change("kind", "package");
    await settle();
    await settle();
    return m;
  }

  it("offers Package in the kind select right after New footprint, without a server footprint", () => {
    const m = mountPane();
    m.click("new");
    m.click("gen");
    expect(m.panelHtml()).toMatch(/<select name="kind">[^]*value="package"[^]*Package \(by name\)/);
  });

  it("shows the server's names in a picker and a Generate that waits for them", async () => {
    const m = mountPane();
    m.click("gen");
    m.change("kind", "package");
    expect(m.panelHtml()).toContain("Loading…");
    expect(m.panelHtml()).toMatch(/data-act="run-gen" aria-disabled="true"/);
    await settle();
    await settle();
    const opts = [...m.panelHtml().matchAll(/<option value="([^"]*)"/g)].map((x) => x[1]).filter((v) => !["chip", "soic", "bga", "package"].includes(v));
    expect(opts).toEqual(NAMES);
    expect(m.panelHtml()).not.toMatch(/data-act="run-gen" aria-disabled/);
  });

  it("says in the note that the names could not be loaded", async () => {
    routes["/api/v1/libedit/footprint/packages"] = { status: 500, body: { error: "boom" } };
    const m = await openPackage();
    expect(m.note()).toBe("Package list not loaded: boom");
    expect(m.panelHtml()).toContain("No names");
  });

  it("generates the picked name as {kind: package, name} and loads it", async () => {
    const m = await openPackage();
    m.change("pkg", "TSSOP-14");
    await settle();
    m.click("run-gen");
    await settle();
    await settle();
    const g = calls.find((c) => c.url.endsWith("/footprint/generate"))!;
    expect(JSON.parse(g.body!)).toEqual({ kind: "package", name: "TSSOP-14" });
    expect(m.name()).toBe("TSSOP-14");
    expect(m.note()).toBe("Generated TSSOP-14: 14 pads. Save writes it into the project library.");
  });

  it("shows an unknown-name error from generate in the note", async () => {
    routes["/api/v1/libedit/footprint/generate"] = { status: 400, body: { error: "unknown package" } };
    const m = await openPackage();
    m.click("run-gen");
    await settle();
    await settle();
    expect(m.note()).toBe("Not generated: unknown package");
  });

  it("shows the stock button for a lib_id, hides it for null, and ignores a lookup that was not asked for twice", async () => {
    const m = await openPackage();
    expect(m.panelHtml()).toContain("Use KiCad's footprint");
    expect(m.panelHtml()).toContain(`title="${STOCK}"`);
    m.change("pkg", "TSSOP-14");
    expect(m.panelHtml()).not.toContain("Use KiCad's footprint");
    await settle();
    expect(m.panelHtml()).not.toContain("Use KiCad's footprint");
    expect(calls.filter((c) => c.url.includes("/stock")).map((c) => c.url)).toEqual([
      "/api/v1/libedit/footprint/packages/QFN-32-EP/stock", "/api/v1/libedit/footprint/packages/TSSOP-14/stock",
    ]);
  });

  it("loads the stock footprint through libedit/footprint as an unsaved copy and never calls generate", async () => {
    const m = await openPackage();
    m.click("use-stock");
    await settle();
    await settle();
    expect(calls.some((c) => c.url === `/api/v1/libedit/footprint?id=${encodeURIComponent(STOCK)}`)).toBe(true);
    expect(calls.some((c) => c.url.endsWith("/generate"))).toBe(false);
    expect(m.name()).toBe("QFN-32-1EP_5x5mm_P0.5mm");
    expect(m.note()).toBe(`Copy of ${STOCK}: Save writes it into the project library.`);
    expect((m.els.get("[data-panel]") as Stub).hidden).toBe(true);
    expect((m.pane as unknown as { dirty: boolean; original: string; local: boolean })).toMatchObject({ dirty: true, original: STOCK, local: false });
  });

  it("shows a failed stock load in the note and keeps the button", async () => {
    routes[`/api/v1/libedit/footprint?id=${encodeURIComponent(STOCK)}`] = { status: 404, body: { error: "no such footprint" } };
    const m = await openPackage();
    m.click("use-stock");
    await settle();
    await settle();
    expect(m.note()).toBe("Not loaded: no such footprint");
    expect(m.panelHtml()).toContain("Use KiCad's footprint");
  });

  it("sends the same body for SOIC as before", async () => {
    const m = mountPane();
    m.click("gen");
    for (const [n, v] of [["kind", "soic"], ["pins", "14"], ["wide", "narrow"]]) {
      const st = new Stub();
      st.value = v;
      m.els.set(`[data-panel] [name=${n}]`, st);
    }
    m.click("run-gen");
    await settle();
    const g = calls.find((c) => c.url.endsWith("/footprint/generate"))!;
    expect(JSON.parse(g.body!)).toEqual({ kind: "soic", pins: 14, wide: false });
  });
});

describe("package client calls", () => {
  it("request the names and the URL-encoded stock lookup", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      urls.push(url);
      return new Response(JSON.stringify(url.endsWith("/packages") ? { ok: true, packages: ["A/B"] } : { ok: true, name: "A/B", lib_id: null }), { status: 200 });
    }));
    try {
      expect((await libFootprintPackages()).packages).toEqual(["A/B"]);
      expect((await libFootprintPackageStock("A/B c")).lib_id).toBeNull();
      expect(urls).toEqual(["/api/v1/libedit/footprint/packages", "/api/v1/libedit/footprint/packages/A%2FB%20c/stock"]);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

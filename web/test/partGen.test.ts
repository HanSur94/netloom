import { afterEach, describe, expect, it, vi } from "vitest";
import { PartGenPane } from "../src/app/partGen";
import { addPin, bannerText, dimSource, hasPageData, pinPage, canSave, editDim, editPin, emptyDraft, guessedPins, guessNote, mergeLog, pinCount, removePin, requestDraft, setPackage, startRequest } from "../src/app/partGenModel";
import type { PartDraft } from "../src/api/types";

const draft = (): PartDraft => ({
  part: "NE555", package: "SOIC-8",
  pins: [{ number: 1, name: "GND", type: "power_in" }, { number: 2, name: "TRIG", type: "input" }, { number: 4, name: "RST", type: "input" }],
});

describe("pin table", () => {
  it("applies an edit to a copy", () => {
    const d = draft();
    const e = editPin(d, 1, "name", "TR");
    expect(e.pins[1].name).toBe("TR");
    expect(d.pins[1].name).toBe("TRIG");
    expect(editPin(d, 1, "type", "output").pins[1].type).toBe("output");
    expect(editPin(d, 1, "number", "7").pins[1].number).toBe(7);
  });
  it("ignores a number that is not a positive integer", () => {
    const d = draft();
    for (const bad of ["0", "-1", "1.5", "x", ""]) expect(editPin(d, 0, "number", bad)).toBe(d);
    expect(editPin(d, 9, "name", "X")).toBe(d);
  });
  it("adds the lowest free number and removes a row", () => {
    const d = addPin(draft());
    expect(d.pins[3]).toEqual({ number: 3, name: "P3", type: "passive" });
    expect(removePin(d, 0).pins.map((p) => p.number)).toEqual([2, 4, 3]);
    expect(addPin(emptyDraft("X")).pins[0].number).toBe(1);
  });
});

describe("guessed pin types", () => {
  const pins = (...guessed: number[]) =>
    ["GND", "TRIG", "OUT", "RESET", "CTRL", "THR", "DIS", "VCC"].map((name, i) => ({ number: i + 1, name, type: "input", ...(guessed.includes(i + 1) ? { guess: true } : {}) }));

  it("a draft without guesses has no mark, count or note", () => {
    const d = { part: "NE555", pins: pins() };
    expect(guessedPins(d)).toEqual([]);
    expect(pinCount(d)).toBe("8 pins");
    expect(guessNote(d)).toBe("");
  });

  it("counts them in the heading and names the pin above the table", () => {
    const d = { part: "NE555", pins: pins(5) };
    expect(pinCount(d)).toBe("8 pins, 1 to check");
    expect(guessNote(d)).toBe("Pin 5 CTRL: the type is a guess. Check it in the table.");
    expect(pinCount({ part: "X", pins: pins().slice(0, 1) })).toBe("1 pin");
  });

  it("names several, and folds a long list", () => {
    expect(guessNote({ part: "X", pins: pins(5, 6) })).toBe("Pins 5 CTRL and 6 THR: the types are guesses. Check them in the table.");
    expect(guessNote({ part: "X", pins: pins(2, 3, 4, 5, 6) })).toBe("Pins 2 TRIG, 3 OUT, 4 RESET and 2 more: the types are guesses. Check them in the table.");
  });

  it("choosing a type clears the mark, even the same type; other edits keep it", () => {
    const d = { part: "NE555", pins: pins(5) };
    expect(editPin(d, 4, "name", "CV").pins[4].guess).toBe(true);
    expect(editPin(d, 4, "type", "input").pins[4]).toEqual({ number: 5, name: "CTRL", type: "input" });
    expect(pinCount(editPin(d, 4, "type", "passive"))).toBe("8 pins");
  });

  it("the mark travels to the server, and only when set", () => {
    const sent = requestDraft({ part: "NE555", pins: pins(5) }).pins;
    expect(sent[4]).toEqual({ number: 5, name: "CTRL", type: "input", guess: true });
    expect(sent[0]).toEqual({ number: 1, name: "GND", type: "input" });
  });
});

describe("package fields", () => {
  const shown = { layout: "dual" as const, pad_count: 8, pitch_mm: 1.27, pad_size_mm: [1.95, 0.6] as [number, number], body_size_mm: [3.9, 4.9] as [number, number], row_span_mm: 4.95, smd: true };
  it("an edit makes the draft carry its own dimensions", () => {
    const d = editDim(draft(), shown, "pitch_mm", "1.0");
    expect(d.dims).toEqual({ ...shown, pitch_mm: 1.0, override: true });
    expect(editDim(d, shown, "pad_w", "2.2").dims?.pad_size_mm).toEqual([2.2, 0.6]);
    expect(editDim(d, shown, "body_h", "5").dims?.body_size_mm).toEqual([3.9, 5]);
    expect(editDim(d, shown, "layout", "quad").dims?.layout).toBe("quad");
    expect(editDim(d, shown, "smd", "false").dims?.smd).toBe(false);
  });
  it("ignores a size that is not positive", () => {
    const d = draft();
    expect(editDim(d, shown, "pitch_mm", "0")).toBe(d);
    expect(editDim(d, shown, "pad_count", "abc")).toBe(d);
  });
  it("a new package name hands the dimensions back to the table", () => {
    const d = setPackage(editDim(draft(), shown, "pitch_mm", "1.0"), "DIP-8");
    expect(d.package).toBe("DIP-8");
    expect(d.dims).toBeUndefined();
  });
});

describe("requests", () => {
  it("builds the draft that is previewed and saved", () => {
    const d: PartDraft = { ...draft(), part: " NE555 ", description: " ", dims: { layout: "single", pad_count: 3, pitch_mm: 1, row_span_mm: null, pad_size_mm: [1, 1], body_size_mm: [2, 2], smd: true, override: true } };
    const r = requestDraft(d);
    expect(r.part).toBe("NE555");
    expect("description" in r).toBe(false);
    expect(r.dims).toEqual({ layout: "single", pad_count: 3, pitch_mm: 1, pad_size_mm: [1, 1], body_size_mm: [2, 2], smd: true, override: true });
  });
  it("starts a job from a link or a file", () => {
    expect(startRequest("NE555", " https://x.example/a.pdf ", null)).toEqual({ part: "NE555", url: "https://x.example/a.pdf" });
    expect(startRequest("NE555", "", { name: "a.pdf", data: "QUJD" })).toEqual({ part: "NE555", name: "a.pdf", data: "QUJD" });
    expect(startRequest("", "https://x", null)).toMatch(/name/);
    expect(startRequest("NE555", "ftp://x", null)).toMatch(/link/);
  });
});

describe("save and log", () => {
  it("allows Save with warnings only", () => {
    expect(canSave({ busy: false, draft: draft(), errors: [] })).toBe(true);
    expect(canSave({ busy: false, draft: draft(), errors: ["duplicate pin number(s): 2"] })).toBe(false);
    expect(canSave({ busy: true, draft: draft(), errors: [] })).toBe(false);
    expect(canSave({ busy: false, draft: null, errors: [] })).toBe(false);
    expect(canSave({ busy: false, draft: emptyDraft("X"), errors: [] })).toBe(false);
  });
  it("never shortens the log", () => {
    const a = [{ step: "fetch", text: "a" }, { step: "ask", text: "b" }];
    expect(mergeLog(a, [a[0]])).toBe(a);
    expect(mergeLog([a[0]], a)).toBe(a);
  });
});

const paged = (): PartDraft => ({
  part: "NE555", package: "SOIC-8",
  pins: [{ number: 1, name: "GND", type: "power_in", page: 3 }, { number: 2, name: "TRIG", type: "input" }],
  dims: { layout: "dual", pad_count: 8, pitch_mm: 1.27, sources: { pitch_mm: { page: 21 }, body_size_mm: { standard_table: true } } },
});

describe("datasheet origin", () => {
  it("shows pages only when the draft has page data", () => {
    expect(hasPageData(draft())).toBe(false);
    expect(hasPageData(paged())).toBe(true);
    expect(pinPage(draft(), draft().pins[0])).toBe("");
    expect(pinPage(paged(), paged().pins[0])).toBe("3");
    expect(pinPage(paged(), paged().pins[1])).toBe("standard table");
  });
  it("names the page or the standard table per dimension", () => {
    const d = paged();
    expect(dimSource(d, "pitch_mm")).toBe("page 21");
    expect(dimSource(d, "body_w")).toBe("standard table");
    expect(dimSource(d, "body_h")).toBe("standard table");
    expect(dimSource(d, "pad_count")).toBe("");
    expect(dimSource(draft(), "pitch_mm")).toBe("");
  });
  it("keeps the pin page in the request", () => {
    expect(requestDraft(paged()).pins[0]).toEqual({ number: 1, name: "GND", type: "power_in", page: 3 });
    expect("page" in requestDraft(paged()).pins[1]).toBe(false);
  });
  it("words the banner", () => {
    expect(bannerText({ datasheet: "NE555.pdf", page: 7 })).toBe("Drafted by the agent from NE555.pdf, page 7");
  });
});

// The pane without a DOM: every queried element is a plain stub that keeps what was written to it.
class Stub {
  innerHTML = ""; textContent = ""; value = ""; disabled = false; files: unknown[] = [];
  classList = { toggle() {} };
}
function mount() {
  const els = new Map<string, Stub>();
  const handlers: Record<string, (e: unknown) => void> = {};
  const el = {
    innerHTML: "",
    addEventListener: (t: string, h: (e: unknown) => void) => { handlers[t] = h; },
    querySelector: (sel: string) => { if (!els.has(sel)) els.set(sel, new Stub()); return els.get(sel); },
  };
  const toasts: string[] = [], saved: string[] = [];
  const pane = new PartGenPane(el as unknown as HTMLElement, { toast: (t) => toasts.push(t), saved: (id) => saved.push(id) });
  const click = (act: string) => handlers.click({ target: { closest: () => ({ dataset: { act } }) } });
  return { pane, els, click, saved, html: () => els.get(".pg-table")!.innerHTML };
}
const reply = (body: unknown) => ({ ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) });
function stubApi() {
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal("window", { setTimeout: (f: () => void) => setTimeout(f, 0) });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (url.endsWith("/preview")) return reply({ errors: [], warnings: [], symbol: null, footprint: null, package: "SOIC-8", dims_source: "data" });
    if (url.endsWith("/save")) return reply({ lib_id: "proj:NE555", footprint: "proj:SOIC-8" });
    return reply({});
  }));
  return calls;
}
const settle = () => new Promise((r) => setTimeout(r, 20));
afterEach(() => vi.unstubAllGlobals());

describe("loading a draft from outside", () => {
  it("shows the draft, the banner, pin pages and dimension sources", async () => {
    stubApi();
    const m = mount();
    m.pane.load(paged(), { datasheet: "NE555.pdf", page: 7 });
    await settle();
    const h = m.html();
    expect(h).toContain("Drafted by the agent from NE555.pdf, page 7");
    expect(h).toContain("<th>Page</th>");
    expect(h).toContain("NE555");
    expect(h).toContain(">3</td>");
    expect(h).toContain(">standard table</td>");
    expect(h).toContain("page 21");
    expect(h).toMatch(/Body width[^]*standard table/);
  });
  it("saves the loaded draft and shows the lib_id", async () => {
    const calls = stubApi();
    const m = mount();
    m.pane.load(paged(), { datasheet: "NE555.pdf", page: 7 });
    await settle();
    m.click("save");
    await settle();
    const save = calls.find((c) => c.url === "/api/v1/parts/gen/save");
    expect((save?.body as { draft: PartDraft }).draft.part).toBe("NE555");
    expect(m.html()).toContain("proj:NE555");
    expect(m.saved).toEqual(["proj:NE555"]);
  });
  it("a draft without page data has no banner and no page column", async () => {
    stubApi();
    const m = mount();
    m.pane.load(draft());
    await settle();
    expect(m.html()).not.toContain("Drafted by the agent");
    expect(m.html()).not.toContain("<th>Page</th>");
    expect(m.html()).not.toContain("standard table");
  });
  it("'Empty part' removes the banner", async () => {
    stubApi();
    const m = mount();
    m.pane.load(paged(), { datasheet: "NE555.pdf", page: 7 });
    m.click("blank");
    await settle();
    expect(m.html()).not.toContain("Drafted by the agent");
    expect(m.html()).not.toContain("<th>Page</th>");
  });
});

describe("download for other tools", () => {
  const bundleReply = (name?: string) => ({
    ok: true, status: 200,
    headers: { get: (h: string) => (h === "Content-Disposition" && name ? `attachment; filename="${name}"` : null) },
    blob: async () => "ZIP",
  });
  /** stubApi plus a bundle endpoint and a DOM that records the temporary link. */
  function stubBundle(bundle: () => unknown) {
    const calls = stubApi();
    const base = globalThis.fetch as unknown as (u: string, i?: RequestInit) => Promise<unknown>;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/parts/gen/bundle") {
        calls.push({ url, body: JSON.parse(String(init?.body)) });
        return bundle();
      }
      return base(url, init);
    }));
    const links: { href: string; download: string; clicked: boolean }[] = [];
    vi.stubGlobal("document", {
      createElement: () => { const a = { href: "", download: "", clicked: false, click() { a.clicked = true; }, remove() {} }; links.push(a); return a; },
      body: { appendChild() {} },
    });
    vi.stubGlobal("URL", { createObjectURL: () => "blob:zip", revokeObjectURL: () => {} });
    return { calls, links };
  }
  const saved = async () => {
    const m = mount();
    m.pane.load(draft());
    await settle();
    m.click("save");
    await settle();
    return m;
  };

  it("is not offered before a save or after a failed save", async () => {
    stubApi();
    const m = mount();
    m.pane.load(draft());
    await settle();
    expect(m.html()).not.toContain("Download for other tools");
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 400, json: async () => ({ ok: false, reason: "nope" }) })));
    m.click("save");
    await settle();
    expect(m.html()).not.toContain("Download for other tools");
  });

  it("is offered after a save, with the hint naming both tools", async () => {
    stubApi();
    const h = (await saved()).html();
    expect(h).toContain("Download for other tools");
    expect(h).toContain('data-act="bundle"');
    expect(h).toContain("Altium Import Wizard");
    expect(h).toContain("Fusion Electronics KiCad importer");
    expect(h.indexOf("data-note")).toBeLessThan(h.indexOf("data-export"));
  });

  it("posts the saved symbol and downloads the blob under the server's name", async () => {
    const api = stubBundle(() => bundleReply("NE555-bundle.zip"));
    const m = await saved();
    m.click("bundle");
    await settle();
    expect(api.calls.find((c) => c.url === "/api/v1/parts/gen/bundle")?.body).toEqual({ symbol: "NE555" });
    expect(api.links).toHaveLength(1);
    expect(api.links[0]).toMatchObject({ href: "blob:zip", download: "NE555-bundle.zip", clicked: true });
  });

  it("falls back to <symbol>-bundle.zip", async () => {
    const api = stubBundle(() => bundleReply());
    const m = await saved();
    m.click("bundle");
    await settle();
    expect(api.links[0].download).toBe("NE555-bundle.zip");
  });

  it("shows the error and downloads nothing when the request fails", async () => {
    const api = stubBundle(() => ({ ok: false, status: 404, headers: { get: () => null }, json: async () => ({ ok: false, reason: "symbol NE555 is not in the parts library." }) }));
    const m = await saved();
    m.click("bundle");
    await settle();
    expect(m.html()).toContain("Download failed: symbol NE555 is not in the parts library.");
    expect(m.html()).toContain('class="hint bad"');
    expect(api.links).toHaveLength(0);
    expect(m.html()).toContain("Download for other tools");
  });

  it("ignores a second click while the zip is prepared", async () => {
    let release: (v: unknown) => void = () => {};
    const api = stubBundle(() => new Promise((r) => { release = r; }));
    const m = await saved();
    m.click("bundle");
    m.click("bundle");
    await settle();
    expect(m.html()).toContain("Preparing NE555-bundle.zip…");
    expect(m.html()).toContain('aria-busy="true"');
    expect(api.calls.filter((c) => c.url.endsWith("/bundle"))).toHaveLength(1);
    release(bundleReply());
    await settle();
    expect(m.html()).not.toContain("Preparing");
  });

  it("goes away when the draft changes or a new part starts", async () => {
    stubApi();
    const m = await saved();
    m.pane.load(draft());
    await settle();
    expect(m.html()).not.toContain("Download for other tools");
    const n = await saved();
    n.click("blank");
    await settle();
    expect(n.html()).not.toContain("Download for other tools");
  });
});

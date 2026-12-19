import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SimWorkspace } from "../src/app/simWorkspace";

const ID = "sr-0123456789ab";
const reply = (body: unknown, status = 200) => ({ ok: status < 300, status, json: async () => body });
const FULL = {
  x: { name: "time", values: Array.from({ length: 500 }, (_, i) => i * 1e-6), unit: "s", log: false },
  traces: [
    { name: "v(out)", unit: "V", values: Array.from({ length: 500 }, (_, i) => i) },
    { name: "v(in)", unit: "V", values: Array.from({ length: 500 }, () => 1) },
  ],
};

/** A workspace without its DOM: only the members showResult touches. */
function make() {
  const ws = Object.create(SimWorkspace.prototype) as Record<string, unknown>;
  const set = vi.fn();
  const log = { status: [] as string[], toasts: [] as [string, boolean | undefined][] };
  Object.assign(ws, {
    loaded: true,
    firstLoad: null,
    mode: "circuit",
    probes: [],
    result: null,
    stored: false,
    hiddenTraces: new Set(),
    cursorVals: new Map(),
    plot: { set },
    ctx: { status: (t: string) => log.status.push(t), toast: (t: string, bad?: boolean) => log.toasts.push([t, bad]) },
    $: () => ({ innerHTML: "", textContent: "", hidden: false, checked: false, parentElement: { hidden: false }, value: "" }),
    decorate: vi.fn(),
    results: vi.fn(),
    inspect: vi.fn(),
    activeProbes: () => [],
    editor: { state: { selected: null } },
  });
  return { ws: ws as unknown as SimWorkspace, set, log };
}

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn(async () => reply({ ok: true, state: "done", result: FULL }));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

describe("SimWorkspace.showResult", () => {
  it("loads the full result (not the downsampled one) and plots every trace", async () => {
    const { ws, set, log } = make();
    await ws.showResult(ID);
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual([`/api/v1/sim/results/${ID}`]);
    const data = set.mock.calls.at(-1)![0];
    expect(data.traces.map((t: { name: string }) => t.name)).toEqual(["v(out)", "v(in)"]);
    expect(data.x).toHaveLength(500);
    expect(data.traces[0].values).toHaveLength(500);
    expect(log.toasts).toEqual([]);
    expect(log.status.at(-1)).toContain("500 points");
  });

  it.each([
    ["not found", reply({ ok: false, error: "no such result" }, 404)],
    ["failed", reply({ ok: true, state: "failed", error: "ngspice: singular matrix" })],
    ["running", reply({ ok: true, state: "running" })],
    ["no data", reply({ ok: true, state: "done", result: null })],
    ["no x axis", reply({ ok: true, state: "done", result: { ...FULL, x: null } })],
  ])("reports a result that is %s through the toast and does not throw", async (_n, r) => {
    fetchMock.mockResolvedValueOnce(r);
    const { ws, set, log } = make();
    await expect(ws.showResult(ID)).resolves.toBeUndefined();
    expect(set).not.toHaveBeenCalled();
    expect(log.toasts).toHaveLength(1);
    expect(log.toasts[0][1]).toBe(true);
    expect(log.toasts[0][0]).toMatch(/^simulation: /);
  });
});

describe("SimWorkspace.run, refused circuit run", () => {
  function makeRun(out: unknown) {
    const { ws, set, log } = make();
    const previous = { ok: true, traces: [], x: null };
    const btn = { disabled: false, textContent: "" };
    Object.assign(ws, {
      file: "a.kicad_sch", running: false, standins: { file: "a.kicad_sch", picks: {} }, lastRun: null,
      doc: { symbols: [] }, result: previous, rerunQueued: false,
      $: () => btn, params: () => ({ type: "op" }),
    });
    fetchMock.mockResolvedValue(reply(out));
    return { ws, set, log, previous };
  }

  it("shows the note and the per-part errors, and keeps the previous result", async () => {
    const { ws, set, log, previous } = makeRun({
      ran: false, note: "no model generated",
      generate: { D2: { ok: false, error: "no datasheet" }, D10: { ok: false, error: "bad pdf" }, D1: { ok: true } },
    });
    await ws.run();
    expect(log.toasts).toEqual([["simulation: no model generated — D2: no datasheet; D10: bad pdf", true]]);
    expect(log.status.at(-1)).toBe("simulation refused: the previous result stays");
    expect((ws as unknown as { result: unknown }).result).toBe(previous);
    expect(set).not.toHaveBeenCalled();
  });

  it("falls back to a generic line without a note, and shows only the note without errors", async () => {
    const a = makeRun({ ran: false, generate: { D1: { ok: false, error: "x" } } });
    await a.ws.run();
    expect(a.log.toasts[0][0]).toBe("simulation: could not generate a model — D1: x");
    const b = makeRun({ ran: false, note: "only a note" });
    await b.ws.run();
    expect(b.log.toasts[0][0]).toBe("simulation: only a note");
  });
});

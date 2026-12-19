import { afterEach, describe, expect, it, vi } from "vitest";
import { ThermalDialog, remember, remembered, runThermal, thermalBody, thermalResult } from "../src/app/thermalDialog";
import { ChecksPanel } from "../src/app/checks";
import { ApiError } from "../src/api/client";
import type { ThermalFinding, ThermalResponse } from "../src/api/types";

const finding = (ref: string, severity: string, over: Partial<ThermalFinding> = {}): ThermalFinding => ({
  type: "thermal", severity, group: "thermal", description: `${ref}: Tj 130.0 °C (limit 125 °C)`,
  position: { x: 10, y: 20 }, items: [{ description: `${ref} SOT-23`, pos: { x: 10, y: 20 } }],
  ref, ta_c: 25, ta_source: "entered", power_w: 1, power_source: "entered", theta_ja: 100, theta_ja_source: "package default",
  tj_c: 130, note: "screening only", ...over,
});
const res = (findings: ThermalFinding[], op: { available: boolean; message?: string } = { available: false, message: "install ngspice and kicad-cli" }): ThermalResponse =>
  ({ findings, errors: findings.filter((f) => f.severity === "error").length, warnings: findings.filter((f) => f.severity === "warning").length, operating_point: op });

describe("thermal request body", () => {
  it("carries entered P and θJA per ref and leaves empty inputs out", () => {
    const body = thermalBody("a.kicad_pcb", "40", {
      U1: { p: "0.5", theta: "60" }, Q1: { p: "1.2", theta: "" }, R1: { p: "", theta: "200" }, C1: { p: "", theta: "" }, D1: { p: "abc", theta: " " },
    });
    expect(body).toEqual({ file: "a.kicad_pcb", ambient_c: 40, parts: { U1: { power_w: 0.5, theta_ja: 60 }, Q1: { power_w: 1.2 }, R1: { theta_ja: 200 } } });
  });
  it("defaults ambient to 25 °C", () => {
    expect(thermalBody("a", "", {}).ambient_c).toBe(25);
    expect(remembered("never-seen").ambient).toBe("25");
  });
  it("remembers values per board for the session", () => {
    remember("x.kicad_pcb", { U1: { p: "2", theta: "" } }, "30");
    expect(remembered("x.kicad_pcb")).toEqual({ inputs: { U1: { p: "2", theta: "" } }, ambient: "30" });
    expect(remembered("y.kicad_pcb").inputs).toEqual({});
  });
});

describe("thermal result", () => {
  it("maps {x, y} to [x, y] with sources and note per row", () => {
    const r = thermalResult(res([finding("U3", "error")]));
    expect(r.errors).toBe(1);
    expect(r.violations[0].items[0].pos).toEqual([10, 20]);
    expect(r.violations[0].items[0].description).toBe("U3 SOT-23 · P 1.00 W entered · θJA 100.0 °C/W package default · Ta 25.0 °C entered");
    expect(r.violations[0].items[1].description).toBe("screening only");
    expect(r.message).toBe("install ngspice and kicad-cli");
  });
  it("shows a missing value as — and has no message when an operating point exists", () => {
    const r = thermalResult(res([finding("R4", "info", { power_w: null, tj_c: null, position: null, items: [{ description: "R4 0603", pos: null }] })], { available: true }));
    expect(r.violations[0].items[0].description).toContain("P — W");
    expect(r.violations[0].items[0].pos).toEqual([null, null]);
    expect(r.message).toBeUndefined();
  });
});

describe("running the estimate", () => {
  afterEach(() => vi.unstubAllGlobals());
  const sink = () => ({ running: vi.fn(), show: vi.fn(), fail: vi.fn() });
  it("posts the body and shows the findings as Thermal", async () => {
    const s = sink();
    const post = vi.fn().mockResolvedValue(res([finding("U3", "error")]));
    await runThermal("a.kicad_pcb", "25", { U3: { p: "1", theta: "100" } }, s, post);
    expect(post).toHaveBeenCalledWith({ file: "a.kicad_pcb", ambient_c: 25, parts: { U3: { power_w: 1, theta_ja: 100 } } });
    expect(s.running).toHaveBeenCalledWith("Thermal", "estimating…");
    expect(s.show.mock.calls[0][1]).toBe("Thermal");
    expect(s.show.mock.calls[0][0].violations).toHaveLength(1);
  });
  it("shows a request error in the panel", async () => {
    const s = sink();
    await runThermal("a", "25", {}, s, vi.fn().mockRejectedValue(new ApiError(400, "cannot read the board")));
    expect(s.fail).toHaveBeenCalledWith("Thermal estimate: 400 cannot read the board");
    expect(s.show).not.toHaveBeenCalled();
  });
  it("gives the panel markers for warning and error rows only, info rows still jump", () => {
    const el = { hidden: true, dataset: {} as Record<string, string>, innerHTML: "", addEventListener() {}, dispatchEvent: () => true } as unknown as HTMLElement;
    vi.stubGlobal("CustomEvent", class {});
    const onFocus = vi.fn();
    const panel = new ChecksPanel(el, onFocus);
    const r = thermalResult(res([
      finding("U3", "error"),
      finding("Q2", "warning", { position: { x: 1, y: 2 }, items: [{ description: "Q2", pos: { x: 1, y: 2 } }] }),
      finding("R4", "info", { position: { x: 7, y: 8 }, items: [{ description: "R4", pos: { x: 7, y: 8 } }] }),
    ]));
    panel.show(r, "Thermal");
    expect(onFocus.mock.calls.at(-1)![1]).toEqual([{ at: [10, 20], severity: "error" }, { at: [1, 2], severity: "warning" }]);
    expect(el.innerHTML).toContain("install ngspice and kicad-cli");
    expect(el.innerHTML).toContain('data-x="7" data-y="8"');
  });
});

describe("missing sources", () => {
  it("leaves out a null source instead of printing null", () => {
    const r = thermalResult(res([finding("C1", "info", { power_w: null, power_source: null, theta_ja_source: null, tj_c: null })]));
    const d = r.violations[0].items[0].description;
    expect(d).not.toContain("null");
    expect(d).toBe("C1 SOT-23 · P — W · θJA 100.0 °C/W · Ta 25.0 °C entered");
  });
});

/** A minimal stand-in for the dialog element: parses the inputs out of innerHTML. */
class FakeDialog {
  hidden = true;
  id = ""; className = "";
  rows: { ref: string; p: { value: string }; theta: { value: string } }[] = [];
  ambient = { value: "", focus() {} };
  listeners: Record<string, (e: unknown) => void> = {};
  private html = "";
  get innerHTML() { return this.html; }
  set innerHTML(h: string) {
    this.html = h;
    const val = (tag: string) => /value="([^"]*)"/.exec(tag)?.[1] ?? "";
    this.ambient = { value: val(/<input[^>]*data-ambient[^>]*>/.exec(h)![0]), focus() {} };
    this.rows = h.split("<tr data-ref=\"").slice(1).map((chunk) => ({
      ref: chunk.slice(0, chunk.indexOf("\"")),
      p: { value: val(/<input[^>]*data-p[^>]*>/.exec(chunk)![0]) },
      theta: { value: val(/<input[^>]*data-theta[^>]*>/.exec(chunk)![0]) },
    }));
  }
  addEventListener(t: string, f: (e: unknown) => void) { this.listeners[t] = f; }
  querySelector(sel: string) { return sel === "[data-ambient]" ? this.ambient : null; }
  querySelectorAll(sel: string) {
    if (sel !== "tr[data-ref]") return [];
    return this.rows.map((r) => ({ dataset: { ref: r.ref }, querySelector: (s: string) => (s === "[data-p]" ? r.p : s === "[data-theta]" ? r.theta : null) }));
  }
  appendChild() {}
}

describe("the dialog", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("renders a row per part, prefills, and submits the edited values", () => {
    const el = new FakeDialog();
    vi.stubGlobal("document", { createElement: () => el });
    remember("d.kicad_pcb", { R2: { p: "0.1", theta: "" } }, "30");
    const run = vi.fn();
    const parts = [{ ref: "R10", value: "1k" }, { ref: "U1", value: "NE555" }, { ref: "R2", value: "10k" }] as never;
    const dlg = new ThermalDialog({ appendChild() {} } as unknown as HTMLElement, { file: () => "d.kicad_pcb", parts: () => parts, run });
    dlg.open();
    expect(dlg.isOpen).toBe(true);
    expect(el.rows.map((r) => r.ref)).toEqual(["R2", "R10", "U1"]);
    expect(el.ambient.value).toBe("30");
    expect(el.rows[0].p.value).toBe("0.1");
    expect(el.rows[1].p.value).toBe("");
    // edit P of U1 and θJA of R10
    el.rows[2].p.value = "1.5";
    el.rows[1].theta.value = "80";
    el.listeners.input({});
    expect(remembered("d.kicad_pcb").inputs.U1).toEqual({ p: "1.5", theta: "" });
    el.listeners.click({ target: { closest: (s: string) => (s === "[data-run]" ? {} : null) } });
    expect(dlg.isOpen).toBe(false);
    expect(run).toHaveBeenCalledTimes(1);
    const [ambient, inputs] = run.mock.calls[0];
    expect(thermalBody("d.kicad_pcb", ambient, inputs)).toEqual({
      file: "d.kicad_pcb", ambient_c: 30,
      parts: { R2: { power_w: 0.1 }, R10: { theta_ja: 80 }, U1: { power_w: 1.5 } },
    });
  });
});

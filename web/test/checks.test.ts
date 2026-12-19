import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { agoText, summaryText } from "../src/app/bottomPanel";
import { ChecksPanel, findingAction, findingPrompt, netsWithErrors, returnPathResult } from "../src/app/checks";
import type { ReturnPathResponse } from "../src/api/types";

const v = (type: string, description = "d") => ({ group: "g", type, severity: "warning", description, items: [{ description: "Symbol J1 Pin 1", pos: [1, 2] as [number, number] }] });

describe("the action of a finding", () => {
  it("offers the power flag for an undriven power input in ERC", () => {
    expect(findingAction("ERC", v("power_pin_not_driven"))).toMatchObject({ act: "flag", label: "Add power flag" });
  });
  it("offers Route for an open net in DRC", () => {
    expect(findingAction("DRC", v("unconnected_items"))).toMatchObject({ act: "route", label: "Route" });
    expect(findingAction("ERC", v("unconnected_items")).act).toBe("agent");
  });
  it("hands everything else to the agent, with the file and the place", () => {
    expect(findingAction("DRC", v("clearance"))).toMatchObject({ act: "agent", label: "Fix with agent" });
    expect(findingPrompt("DRC", "a.kicad_pcb", v("clearance", "Clearance violation"))).toBe("Fix this DRC warning in a.kicad_pcb: Clearance violation (Symbol J1 Pin 1). Tell me what you changed.");
  });
});

describe("nets with errors", () => {
  const viol = (severity: string, description: string, items: string[] = []) => ({ group: "g", type: "t", severity, description, items: items.map((d) => ({ description: d, pos: [0, 0] as [number, number] })) });
  const last = (violations: ReturnType<typeof viol>[], kind = "DRC") => ({ kind, res: { violations, errors: 0, warnings: 0 } });
  it("is empty without a result or for an ERC result", () => {
    expect(netsWithErrors(null).size).toBe(0);
    expect(netsWithErrors(last([viol("error", "x [GND]")], "ERC")).size).toBe(0);
  });
  it("counts errors per net, not warnings, and counts a violation for each net it names", () => {
    const m = netsWithErrors(last([
      viol("error", "Clearance violation", ["Track [GND] on F.Cu", "Pad 1 [+3V3] of R1"]),
      viol("error", "Short [GND]", ["Track [GND]"]),
      viol("warning", "Silk over [LED_A]"),
      viol("error", "No nets here", ["Track on F.Cu"]),
    ]));
    expect(Object.fromEntries(m)).toEqual({ GND: 2, "+3V3": 1 });
  });
});

describe("the summary line", () => {
  it("ages in seconds, minutes and hours", () => {
    expect(agoText(12_400)).toBe("12 s ago");
    expect(agoText(185_000)).toBe("3 min ago");
    expect(agoText(2 * 3600_000 + 5)).toBe("2 h ago");
    expect(agoText(-5)).toBe("0 s ago");
  });
  it("names the check, its counts and the open review findings", () => {
    expect(summaryText({ kind: "ERC", ran: 1000, errors: 0, warnings: 2, review: 0 }, 13_000)).toBe("ERC ran 12 s ago, 0 errors, 2 warnings");
    expect(summaryText({ kind: "DRC", ran: 0, errors: 1, warnings: 1, review: 1 }, 4000)).toBe("DRC ran 4 s ago, 1 error, 1 warning, review 1");
  });
});

describe("the Return path result in the checks panel", () => {
  const rp = (o: Partial<ReturnPathResponse> = {}): ReturnPathResponse => ({
    violations: [{ type: "return_path_gap", severity: "warning", description: "Fast net CLK runs over a gap", items: [{ description: "Track [CLK] on F.Cu", pos: { x: 3, y: 4 } }] }],
    counts: { error: 0, warning: 1 }, ...o,
  });
  // vitest runs in node: a stand-in element that keeps the click handler and answers closest() for the row
  const mount = () => {
    let handler: (e: unknown) => void = () => {};
    const el = { hidden: true, innerHTML: "", dataset: {} as Record<string, string>, addEventListener: (_: string, h: (e: unknown) => void) => { handler = h; }, dispatchEvent: () => true };
    const calls: unknown[][] = [];
    const panel = new ChecksPanel(el as unknown as HTMLElement, (at, markers) => calls.push([at, markers]));
    const clickRow = () => {
      const m = el.innerHTML.match(/data-x="([^"]+)" data-y="([^"]+)"/)!;
      const row = { dataset: { x: m[1], y: m[2] } };
      handler({ target: { closest: (sel: string) => (sel === "[data-x]" ? row : null) } });
    };
    return { el, panel, calls, clickRow };
  };

  it("converts the server response to a CheckResult", () => {
    expect(returnPathResult(rp())).toEqual({
      violations: [{ group: "", type: "return_path_gap", severity: "warning", description: "Fast net CLK runs over a gap", items: [{ description: "Track [CLK] on F.Cu", pos: [3, 4] }] }],
      errors: 0, warnings: 1, message: undefined,
    });
  });
  it("shows the kind, the counts and the rows like a DRC result", () => {
    const { el, panel } = mount();
    panel.show(returnPathResult(rp()), "Return path");
    expect(el.innerHTML).toContain("<b>Return path</b> 0 errors, 1 warnings");
    expect(el.innerHTML).toContain('class="ck-head ok"');
    expect(el.innerHTML).toContain('<span class="sev">warning</span>');
    expect(el.innerHTML).toContain("Fast net CLK runs over a gap");
    expect(el.innerHTML).toContain("Track [CLK] on F.Cu");
    expect(el.innerHTML).not.toContain("ck-parity");
  });
  it("jumps to the marker with the position and the markers when a row is clicked", () => {
    const { panel, calls, clickRow } = mount();
    panel.show(returnPathResult(rp()), "Return path");
    calls.length = 0;
    clickRow();
    expect(calls).toEqual([[[3, 4], [{ at: [3, 4], severity: "warning" }]]]);
  });
  it("shows the server message, not a clean pass, when nothing was checked", () => {
    const { el, panel } = mount();
    panel.show(returnPathResult(rp({ violations: [], counts: { error: 0, warning: 0 }, message: "no net class is marked <fast>" })), "Return path");
    expect(el.innerHTML).toContain('class="ck-head info"');
    expect(el.innerHTML).toContain("nothing checked");
    expect(el.innerHTML).toMatch(/ck-note[\s\S]*no net class is marked &lt;fast&gt;/);
    expect(el.innerHTML).not.toContain("clean");
  });
  it("says there was nothing to analyse when there is neither finding nor message", () => {
    const { el, panel } = mount();
    panel.show(returnPathResult(rp({ violations: [], counts: { error: 0, warning: 0 } })), "Return path");
    expect(el.innerHTML).toContain("The return-path check found nothing to analyse on this board.");
    expect(el.innerHTML).not.toContain("clean");
  });
  it("keeps the clean line for an empty DRC", () => {
    const { el, panel } = mount();
    panel.show({ violations: [], errors: 0, warnings: 0 }, "DRC");
    expect(el.innerHTML).toContain("clean — no violations");
  });
  it("says what runs while the check runs", () => {
    const { el, panel } = mount();
    panel.running("Return path");
    expect(el.innerHTML).toContain("running return-path check…");
    panel.running("DRC");
    expect(el.innerHTML).toContain("running kicad-cli…");
  });
});

describe("ChecksPanel.show", () => {
  type Mark = { at: [number, number]; severity: string };
  const viol = (severity: string, x: number) => ({ group: "g", type: "t", severity, description: "d", items: [{ description: "U1", pos: [x, 2] as [number, number] }] });
  function setup() {
    let click: ((e: unknown) => void) | undefined;
    const el = {
      hidden: true,
      innerHTML: "",
      dataset: {} as Record<string, string>,
      addEventListener: (n: string, f: (e: unknown) => void) => {
        if (n === "click") click = f;
      },
      dispatchEvent: () => true,
    };
    vi.stubGlobal("CustomEvent", class {});
    const calls: { at: [number, number] | null; markers: Mark[] }[] = [];
    const panel = new ChecksPanel(el as unknown as HTMLElement, (at, markers) => calls.push({ at, markers: [...markers] }));
    const clickRow = (x: string, y: string) => click!({ target: { closest: (s: string) => (s === "[data-x]" ? { dataset: { x, y } } : null) } });
    return { el, panel, calls, clickRow };
  }
  afterEach(() => vi.unstubAllGlobals());

  it("draws no marker for an info finding, but its row stays clickable", () => {
    const { el, panel, calls, clickRow } = setup();
    panel.show({ violations: [viol("info", 5), viol("warning", 7)], errors: 0, warnings: 1 }, "Thermal");
    expect(calls.at(-1)!.markers).toEqual([{ at: [7, 2], severity: "warning" }]);
    expect(el.innerHTML).toContain('class="ck-row info"');
    expect(el.innerHTML).toContain('data-x="5" data-y="2"');
    clickRow("5", "2");
    expect(calls.at(-1)!.at).toEqual([5, 2]);
    expect(calls.at(-1)!.markers).toHaveLength(1);
  });
  it("keeps a marker for error, warning and other severities", () => {
    const { panel, calls } = setup();
    panel.show({ violations: [viol("error", 1), viol("warning", 2), viol("exclusion", 3)], errors: 1, warnings: 1 }, "DRC");
    expect(calls.at(-1)!.markers.map((m) => m.severity)).toEqual(["error", "warning", "exclusion"]);
  });
  it("shows an escaped result note, and none when there is no message", () => {
    const { el, panel } = setup();
    panel.show({ violations: [], errors: 0, warnings: 0, message: "install <b>x</b>" }, "Thermal");
    expect(el.innerHTML).toContain('<div class="ck-note">');
    expect(el.innerHTML).toContain("install &lt;b&gt;x&lt;/b&gt;");
    panel.show({ violations: [], errors: 0, warnings: 0 }, "DRC");
    expect(el.innerHTML).not.toContain("ck-note");
  });
});

describe("the Return path toolbar button", () => {
  it("sits directly before Run DRC, so the sibling rule gives it the right-end pair", () => {
    const html = readFileSync(join(__dirname, "../index.html"), "utf8");
    const acts = [...html.matchAll(/<button data-act="([\w-]+)"/g)].map((m) => m[1]);
    const i = acts.indexOf("return-path");
    expect(i).toBeGreaterThan(-1);
    expect(acts[i + 1]).toBe("drc");
    const css = readFileSync(join(__dirname, "../src/styles.css"), "utf8");
    expect(css).toContain('.toolbar [data-act="return-path"] + button.primary');
  });
});

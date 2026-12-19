import { describe, expect, it } from "vitest";
import { HandoffTracker } from "../src/app/handoffExport";
import type { HandoffJob } from "../src/api/types";

const job = (o: Partial<HandoffJob> = {}): HandoffJob => ({
  id: "h1", state: "running", format: "zip", file: "rc_led.kicad_pcb", phase: "kicad-cli", elapsed_s: 0, ...o,
});
const DONE = { state: "done" as const, download: "/api/v1/pcb/export-handoff/h1/download", filename: "rc_led-handoff.zip" };

function setup(statuses: (HandoffJob | Error)[], startErr?: Error) {
  const log: [string, boolean][] = [];
  const toasts: [string, boolean][] = [];
  const hints: string[] = [];
  const downloads: [string, string][] = [];
  const tracker = new HandoffTracker({
    start: async (file) => {
      if (startErr) throw startErr;
      return job({ file });
    },
    status: async () => {
      const next = statuses.shift()!;
      if (next instanceof Error) throw next;
      return next;
    },
    download: (url, name) => downloads.push([url, name]),
    log: (t, bad) => log.push([t, !!bad]),
    toast: (t, bad) => toasts.push([t, !!bad]),
    hint: (t) => hints.push(t),
    wait: async () => {},
  });
  return { tracker, log, toasts, hints, downloads };
}

describe("hand-off tracker", () => {
  it("polls, shows the phase, downloads and says the ZIP is saved", async () => {
    const { tracker, hints, downloads, toasts, log } = setup([job({ elapsed_s: 2, phase: "fab data" }), job({ ...DONE, warnings: [] })]);
    await tracker.start("rc_led.kicad_pcb");
    expect(hints[0]).toBe("Hand off to another EDA tool: running");
    expect(hints).toContain("Hand off to another EDA tool: fab data, 2 s");
    expect(hints.at(-1)).toBe("");
    expect(downloads).toEqual([[DONE.download, DONE.filename]]);
    expect(toasts).toEqual([["rc_led-handoff.zip saved", false]]);
    expect(log).toEqual([]);
    expect(tracker.busy).toBe(false);
  });

  it("logs each warning as a bad line and sums them up in a normal toast", async () => {
    const { tracker, log, toasts, downloads } = setup([job({ ...DONE, warnings: ["ODB++ failed: boom", "no model x.step"] })]);
    await tracker.start("rc_led.kicad_pcb");
    expect(downloads).toHaveLength(1);
    expect(log).toEqual([["Hand off to another EDA tool: ODB++ failed: boom", true], ["Hand off to another EDA tool: no model x.step", true]]);
    expect(toasts).toEqual([["rc_led-handoff.zip saved with 2 warnings: see Log and README.txt in the ZIP", false]]);
  });

  it("says 1 warning in the singular", async () => {
    const { tracker, toasts } = setup([job({ ...DONE, warnings: ["w"] })]);
    await tracker.start("a.kicad_pcb");
    expect(toasts[0][0]).toContain("with 1 warning:");
  });

  it("shows a failed job's message in a red toast and downloads nothing", async () => {
    const { tracker, toasts, downloads } = setup([job({ state: "failed", message: "disk full" })]);
    await tracker.start("a.kicad_pcb");
    expect(downloads).toEqual([]);
    expect(toasts).toEqual([["Hand off to another EDA tool failed: disk full", true]]);
  });

  it("shows the error of a refused start", async () => {
    const { tracker, toasts, hints } = setup([], new Error("kicad-cli (KiCad 10) is not installed"));
    await tracker.start("a.kicad_pcb");
    expect(toasts).toEqual([["Hand off to another EDA tool failed: kicad-cli (KiCad 10) is not installed", true]]);
    expect(hints.at(-1)).toBe("");
  });

  it("ignores a second start while one runs", async () => {
    const { tracker } = setup([job({ ...DONE })]);
    const first = tracker.start("a.kicad_pcb");
    expect(tracker.busy).toBe(true);
    await tracker.start("b.kicad_pcb");
    await first;
    expect(tracker.busy).toBe(false);
  });
});

import { describe, expect, it } from "vitest";
import { RenderExportTracker, renderLabel } from "../src/app/renderExport";
import type { RenderJob } from "../src/api/types";

const job = (o: Partial<RenderJob> = {}): RenderJob => ({
  id: "r1", state: "running", format: "pdf", file: "rc_led.kicad_sch", phase: "kicad-cli exporting", elapsed_s: 0, ...o,
});

function setup(statuses: (RenderJob | Error)[], startErr?: Error) {
  const log: [string, boolean][] = [];
  const hints: string[] = [];
  const downloads: [string, string][] = [];
  const started: string[] = [];
  const options: unknown[] = [];
  const tracker = new RenderExportTracker({
    start: async (file, format, opts) => {
      if (startErr) throw startErr;
      started.push(`${file}:${format}`);
      if (opts) options.push(opts);
      return job({ format, file });
    },
    status: async () => {
      const next = statuses.shift()!;
      if (next instanceof Error) throw next;
      return next;
    },
    download: (url, name) => downloads.push([url, name]),
    log: (t, bad) => log.push([t, !!bad]),
    hint: (t) => hints.push(t),
    wait: async () => {},
  });
  return { tracker, log, hints, downloads, started, options };
}

describe("render export tracker", () => {
  it("polls until done, shows a running hint and downloads by itself", async () => {
    const { tracker, hints, downloads, started, log } = setup([
      job({ elapsed_s: 1 }),
      job({ state: "done", download: "/api/v1/pcb/export-render/r1/download", filename: "rc_led.pdf" }),
    ]);
    await tracker.start("rc_led.kicad_sch", "pdf");
    expect(started).toEqual(["rc_led.kicad_sch:pdf"]);
    expect(hints[0]).toMatch(/PDF/);
    expect(hints.at(-1)).toBe("");
    expect(downloads).toEqual([["/api/v1/pcb/export-render/r1/download", "rc_led.pdf"]]);
    expect(log.some(([, bad]) => bad)).toBe(false);
    expect(tracker.busy).toBe(false);
  });

  it("reports a failed start", async () => {
    const { tracker, log, downloads } = setup([], new Error("file must be a .kicad_pcb"));
    await tracker.start("x.kicad_pcb", "svg");
    expect(log).toEqual([["Export board as SVG failed: file must be a .kicad_pcb", true]]);
    expect(downloads).toEqual([]);
    expect(tracker.busy).toBe(false);
  });

  it("reports a failed job with the server message", async () => {
    const { tracker, log, downloads, hints } = setup([job({ state: "failed", message: "kicad-cli not installed" })]);
    await tracker.start("rc_led.kicad_sch", "svg");
    expect(log).toEqual([["Export schematic as SVG failed: kicad-cli not installed", true]]);
    expect(downloads).toEqual([]);
    expect(hints.at(-1)).toBe("");
    expect(tracker.busy).toBe(false);
  });

  it("ignores a second start while one runs", async () => {
    const { tracker, started } = setup([job({ state: "done", download: "/d", filename: "a.pdf" })]);
    const first = tracker.start("rc_led.kicad_sch", "pdf");
    expect(tracker.busy).toBe(true);
    await tracker.start("rc_led.kicad_pcb", "pdf");
    await first;
    expect(started).toEqual(["rc_led.kicad_sch:pdf"]);
  });

  it("labels a board DXF job, passes its options on and downloads the server's file name", async () => {
    const { tracker, hints, downloads, options } = setup([
      job({ state: "done", format: "dxf", download: "/d", filename: "rc_led-dxf.zip" }),
    ]);
    const opts = { layers: ["Edge.Cuts", "F.Cu"], per_layer: true, drill_holes: false };
    await tracker.start("rc_led.kicad_pcb", "dxf", opts);
    expect(renderLabel("rc_led.kicad_pcb", "dxf")).toBe("Export board as DXF");
    expect(hints[0]).toBe("Export board as DXF: running");
    expect(options).toEqual([opts]);
    expect(downloads).toEqual([["/d", "rc_led-dxf.zip"]]);
  });

  it("shows a failed DXF job's server message as a red line", async () => {
    const { tracker, log } = setup([job({ state: "failed", format: "dxf", message: "kicad-cli: no such layer" })]);
    await tracker.start("rc_led.kicad_pcb", "dxf", { layers: ["X"], per_layer: false, drill_holes: false });
    expect(log).toEqual([["Export board as DXF failed: kicad-cli: no such layer", true]]);
  });
});

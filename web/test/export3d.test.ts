import { describe, expect, it } from "vitest";
import { Export3DTracker, renderJobs } from "../src/app/export3d";
import type { ExportJob } from "../src/api/types";

const job = (o: Partial<ExportJob> = {}): ExportJob => ({
  id: "j1", state: "running", format: "step", file: "rc_led.kicad_pcb", phase: "kicad-cli exporting", elapsed_s: 0, ...o,
});

function setup(statuses: (ExportJob | Error)[]) {
  const log: [string, boolean][] = [];
  const started: string[] = [];
  const tracker = new Export3DTracker({
    start: async (file, format) => {
      started.push(`${file}:${format}`);
      return job({ format, file });
    },
    status: async () => {
      const next = statuses.shift()!;
      if (next instanceof Error) throw next;
      return next;
    },
    log: (t, bad) => log.push([t, !!bad]),
    changed: () => {},
    wait: async () => {},
  });
  return { tracker, log, started };
}

describe("3D export tracker", () => {
  it("polls a running job until it is done and keeps the download link", async () => {
    const { tracker, started } = setup([
      job({ elapsed_s: 1.5 }),
      job({ state: "done", download: "/api/v1/pcb/export3d/j1/download", filename: "rc_led.step" }),
    ]);
    await tracker.start("rc_led.kicad_pcb", "step");
    expect(started).toEqual(["rc_led.kicad_pcb:step"]);
    expect(tracker.jobs[0].state).toBe("done");
    expect(tracker.jobs[0].filename).toBe("rc_led.step");
    expect(tracker.busy).toBe(false);
  });

  it("shows a failed job with the server's message and logs it", async () => {
    const { tracker, log } = setup([job({ state: "failed", format: "vrml", message: "kicad-cli not installed" })]);
    await tracker.start("rc_led.kicad_pcb", "vrml");
    expect(tracker.jobs[0].state).toBe("failed");
    expect(tracker.jobs[0].message).toBe("kicad-cli not installed");
    expect(log).toEqual([["3D export (VRML) failed: kicad-cli not installed", true]]);
    expect(tracker.busy).toBe(false);
  });

  it("ends as failed when the server cannot be reached while polling", async () => {
    const { tracker, log } = setup([new Error("server unreachable")]);
    await tracker.start("rc_led.kicad_pcb", "step");
    expect(tracker.jobs[0].state).toBe("failed");
    expect(tracker.jobs[0].message).toBe("server unreachable");
    expect(log[0][1]).toBe(true);
  });

  it("ends as failed when the job cannot be started", async () => {
    const tracker = new Export3DTracker({
      start: async () => { throw new Error("not a board of the project"); },
      status: async () => job(), log: () => {}, changed: () => {}, wait: async () => {},
    });
    await tracker.start("x.kicad_pcb", "step");
    expect(tracker.jobs[0].state).toBe("failed");
    expect(tracker.jobs[0].message).toBe("not a board of the project");
  });

  it("refuses a second export while one runs, leaving the first intact", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const tracker = new Export3DTracker({
      start: async (file, format) => job({ file, format }),
      status: async () => { await gate; return job({ state: "done", download: "/d", filename: "a.step" }); },
      log: () => {}, changed: () => {}, wait: async () => {},
    });
    const first = tracker.start("a.kicad_pcb", "step");
    await Promise.resolve();
    expect(tracker.busy).toBe(true);
    await tracker.start("a.kicad_pcb", "vrml");
    expect(tracker.jobs).toHaveLength(1);
    release();
    await first;
    expect(tracker.jobs[0].state).toBe("done");
  });
});

describe("export job display", () => {
  it("shows format, state and elapsed time of a running job", () => {
    const html = renderJobs([job({ elapsed_s: 4.5 })]);
    expect(html).toContain("STEP");
    expect(html).toContain("running");
    expect(html).toContain("4.5 s");
    expect(html).toContain("<progress");
  });

  it("links the download of a finished job and escapes the failure message", () => {
    const done = renderJobs([job({ state: "done", download: "/api/v1/pcb/export3d/j1/download", filename: "rc_led.step" })]);
    expect(done).toContain('href="/api/v1/pcb/export3d/j1/download"');
    expect(done).toContain('download="rc_led.step"');
    const bad = renderJobs([job({ state: "failed", message: "<b>boom</b>" })]);
    expect(bad).toContain("failed");
    expect(bad).toContain("&lt;b&gt;boom&lt;/b&gt;");
  });
});

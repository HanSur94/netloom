import { describe, expect, it } from "vitest";
import { EnclosureRunner, enclosureHtml, fieldMessage, type EnclosureDeps } from "../src/app/enclosurePanel";
import type { EnclosureFormat, ExportJob } from "../src/api/types";

type Job = Omit<ExportJob, "format"> & { format: EnclosureFormat };
const job = (over: Partial<Job> = {}): Job => ({ id: "j1", state: "running", format: "glb", file: "a.assembly.json", phase: "", elapsed_s: 0, message: "", ...over } as Job);

function setup(statuses: Job[], startErr?: Error) {
  const log: string[] = [];
  const deps: EnclosureDeps = {
    start: async (_f, format) => { if (startErr) throw startErr; log.push(`start ${format}`); return job({ format }); },
    status: async () => statuses.shift() ?? job({ state: "done" }),
    wait: async () => {},
    url: (id) => `/dl/${id}`,
    show: async (url) => { log.push(`show ${url}`); },
    download: (url, name) => { log.push(`download ${url} ${name}`); },
    changed: () => {},
  };
  return { log, runner: new EnclosureRunner(deps) };
}

describe("EnclosureRunner", () => {
  it("builds the GLB, polls until done and puts it in the scene", async () => {
    const { runner, log } = setup([job(), job({ state: "done" })]);
    await runner.run("a.assembly.json", "glb");
    expect(log).toEqual(["start glb", "show /dl/j1"]);
    expect(runner.inScene).toBe(true);
    expect(runner.line?.kind).toBe("built");
    expect(runner.running).toBeNull();
  });

  it("shows the server's message when the export fails (501) and keeps the scene", async () => {
    const msg = "needs build123d: pip install -r requirements-enclosure.txt";
    const { runner, log } = setup([], new Error(msg));
    await runner.run("a.assembly.json", "glb");
    expect(runner.line).toMatchObject({ kind: "error", message: msg });
    expect(log).toEqual([]);
    expect(runner.inScene).toBe(false);
  });

  it("reports a job that ends failed", async () => {
    const { runner } = setup([job({ state: "failed", message: "boom" })]);
    await runner.run("a.assembly.json", "glb");
    expect(runner.line).toMatchObject({ kind: "error", message: "boom" });
  });

  it("reports a GLB that does not load and keeps the boards", async () => {
    const { runner } = setup([job({ state: "done" })]);
    (runner as unknown as { deps: EnclosureDeps }).deps.show = async () => { throw new Error("bad glb"); };
    await runner.run("a.assembly.json", "glb");
    expect(runner.line).toMatchObject({ kind: "error", message: "bad glb" });
    expect(runner.inScene).toBe(false);
  });

  it("STEP and STL give a download link and trigger the download once", async () => {
    const { runner, log } = setup([job({ state: "done", format: "step" })]);
    await runner.run("a.assembly.json", "step");
    expect(runner.line).toMatchObject({ kind: "ready", format: "step", href: "/dl/j1" });
    expect(log.filter((l) => l.startsWith("download"))).toEqual(["download /dl/j1 a.step"]);
    expect(runner.inScene).toBe(false);
  });

  it("ignores a second start while one runs", async () => {
    const { runner, log } = setup([job(), job({ state: "done" })]);
    const first = runner.run("a.assembly.json", "glb");
    await runner.run("a.assembly.json", "stl");
    await first;
    expect(log.filter((l) => l.startsWith("start"))).toEqual(["start glb"]);
  });

  it("reset removes the enclosure and drops the result of a job still running", async () => {
    const { runner, log } = setup([job(), job({ state: "done" })]);
    const p = runner.run("a.assembly.json", "glb");
    runner.reset();
    await p;
    expect(log).toEqual(["start glb", "show null"]);
    expect(runner.inScene).toBe(false);
    expect(runner.line).toBeNull();
    expect(runner.running).toBeNull();
  });

  it("a new build clears the earlier error", async () => {
    const { runner } = setup([job({ state: "failed", message: "x" }), job({ state: "done" })]);
    await runner.run("a.assembly.json", "glb");
    await runner.run("a.assembly.json", "glb");
    expect(runner.line?.kind).toBe("built");
  });
});

describe("enclosureHtml", () => {
  const base = {
    fields: { wall: 2, clearance: 1, floor: 2, lid: 2, standoff: 6, opening_margin: 1, connector_height: 5, screw: "M3" as const },
    saved: false, errors: {}, line: null, running: null, inScene: false,
  };
  it("shows defaults, the hint and the eight fields", () => {
    const h = enclosureHtml(base);
    expect(h).toContain("defaults");
    expect(h).toContain("Not in the assembly yet");
    expect(h).toContain("Build enclosure");
    expect((h.match(/data-enc="/g) ?? []).length).toBe(8);
    expect(h).toContain('<option value="M3" selected>');
  });
  it("shows saved without the hint and Rebuild once in the scene", () => {
    const h = enclosureHtml({ ...base, saved: true, inScene: true });
    expect(h).toContain("saved");
    expect(h).not.toContain("Not in the assembly yet");
    expect(h).toContain("Rebuild enclosure");
  });
  it("marks invalid fields and counts them", () => {
    const h = enclosureHtml({ ...base, errors: { wall: "Wall must be 0.5 to 10 mm. Not saved." } });
    expect(h).toContain('aria-invalid="true"');
    expect(h).toContain("1 value not saved");
    expect(h).toContain("Wall must be 0.5 to 10 mm. Not saved.");
  });
  it("escapes and shows the server error unchanged", () => {
    const h = enclosureHtml({ ...base, line: { kind: "error", message: "build123d <missing> requirements-enclosure.txt" } });
    expect(h).toContain("Enclosure not built");
    expect(h).toContain("build123d &lt;missing&gt; requirements-enclosure.txt");
  });
  it("dims the build button while running", () => {
    const h = enclosureHtml({ ...base, running: "glb", line: { kind: "running", format: "glb" } });
    expect(h).toContain('aria-disabled="true"');
    expect(h).toContain("Building…");
  });
  it("links the download", () => {
    const h = enclosureHtml({ ...base, line: { kind: "ready", format: "step", href: "/dl/j1", name: "a.step" } });
    expect(h).toContain('href="/dl/j1"');
    expect(h).toContain('download="a.step"');
  });
});

describe("fieldMessage", () => {
  it("names the limits", () => {
    expect(fieldMessage("wall", "0.2")).toBe("Wall must be 0.5 to 10 mm. Not saved.");
    expect(fieldMessage("wall", "abc")).toBe("Wall must be a number. Not saved.");
  });
});

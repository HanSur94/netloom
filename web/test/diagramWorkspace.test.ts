import { describe, expect, it, vi } from "vitest";
import { clampSplit, DiagramModel, stepSplit, type DiagramDeps } from "../src/app/diagramWorkspace";

function setup(opts: { files?: Record<string, string>; bad?: string; saveFails?: boolean } = {}) {
  const files: Record<string, string> = { ...(opts.files ?? { "docs/diagrams/a.mmd": "graph TD; A-->B", "docs/diagrams/b.mmd": "graph LR; X-->Y" }) };
  const log = { saved: [] as [string, string][], toasts: [] as [string, boolean][] };
  const deps: DiagramDeps = {
    list: async () => Object.keys(files).sort(),
    read: async (f) => {
      if (!(f in files)) throw new Error("not found");
      return files[f];
    },
    save: async (f, s) => {
      if (opts.saveFails) throw new Error("disk full");
      files[f] = s;
      log.saved.push([f, s]);
    },
    render: async (src) => (src === opts.bad ? { error: "Parse error on line 1" } : { svg: `<svg>${src}</svg>` }),
    toast: (t, bad) => log.toasts.push([t, !!bad]),
  };
  return { m: new DiagramModel(deps), log, files };
}

describe("DiagramModel", () => {
  it("lists the files and selects the first one with its stored source", async () => {
    const { m } = setup();
    await m.refresh();
    expect(m.state.files).toEqual(["docs/diagrams/a.mmd", "docs/diagrams/b.mmd"]);
    expect(m.state.file).toBe("docs/diagrams/a.mmd");
    expect(m.state.source).toBe("graph TD; A-->B");
  });

  it("opens exactly the requested file", async () => {
    const { m } = setup();
    await m.open("docs/diagrams/b.mmd");
    expect(m.state.file).toBe("docs/diagrams/b.mmd");
    expect(m.state.source).toBe("graph LR; X-->Y");
    expect(m.state.files).toContain("docs/diagrams/a.mmd");
  });

  it("shows a file that is not in the list yet (just created)", async () => {
    const { m, files } = setup();
    await m.refresh();
    files["docs/diagrams/new.mmd"] = "graph TD; N";
    await m.open("docs/diagrams/new.mmd");
    expect(m.state.files).toContain("docs/diagrams/new.mmd");
    expect(m.state.source).toBe("graph TD; N");
  });

  it("switches between preview and a readable error", async () => {
    const { m } = setup({ bad: "oops" });
    await m.open("docs/diagrams/a.mmd");
    expect(m.state.preview).toEqual({ svg: "<svg>graph TD; A-->B</svg>" });
    await m.edit("oops");
    expect(m.state.preview).toEqual({ error: "Parse error on line 1" });
    await m.edit("graph TD; C");
    expect(m.state.preview).toEqual({ svg: "<svg>graph TD; C</svg>" });
  });

  it("keeps saving possible after an error", async () => {
    const { m, log } = setup({ bad: "oops" });
    await m.open("docs/diagrams/a.mmd");
    await m.edit("oops");
    expect(await m.save()).toBe(true);
    expect(log.saved).toEqual([["docs/diagrams/a.mmd", "oops"]]);
  });

  it("saves into the same file and reports success", async () => {
    const { m, log, files } = setup();
    await m.open("docs/diagrams/b.mmd");
    await m.edit("graph LR; Z");
    await m.save();
    expect(files["docs/diagrams/b.mmd"]).toBe("graph LR; Z");
    expect(files["docs/diagrams/a.mmd"]).toBe("graph TD; A-->B");
    expect(log.toasts).toEqual([["saved docs/diagrams/b.mmd", false]]);
    expect(m.state.dirty).toBe(false);
  });

  it("reports a failed save and stays dirty", async () => {
    const { m, log } = setup({ saveFails: true });
    await m.open("docs/diagrams/a.mmd");
    await m.edit("graph TD; Q");
    expect(await m.save()).toBe(false);
    expect(log.toasts).toEqual([["save failed: disk full", true]]);
    expect(m.state.dirty).toBe(true);
  });

  it("marks edits dirty and reads the stored source again after reopening", async () => {
    const { m } = setup();
    await m.open("docs/diagrams/a.mmd");
    expect(m.state.dirty).toBe(false);
    await m.edit("changed");
    expect(m.state.dirty).toBe(true);
    await m.open("docs/diagrams/a.mmd");
    expect(m.state.source).toBe("graph TD; A-->B");
  });

  it("ignores a stale render when a newer edit came in", async () => {
    const { m } = setup();
    await m.open("docs/diagrams/a.mmd");
    await Promise.all([m.edit("one"), m.edit("two")]);
    expect(m.state.preview).toEqual({ svg: "<svg>two</svg>" });
  });

  it("handles an empty project", async () => {
    const { m } = setup({ files: {} });
    await m.refresh();
    expect(m.state.file).toBe("");
    expect(m.state.preview).toBeNull();
  });
});

describe("DiagramWorkspace construction", () => {
  it("does not call back into the shell while it is being built", async () => {
    const { DiagramWorkspace } = await import("../src/app/diagramWorkspace");
    const stub = (): Record<string, unknown> => ({ addEventListener() {}, replaceChildren() {}, classList: { toggle() {} }, value: "", hidden: false });
    const parts: Record<string, Record<string, unknown>> = { ".dg-file": stub(), ".dg-src": stub(), ".dg-preview": stub(), ".dg-save": stub(), ".dg-empty": stub(), ".dg-body": { ...stub(), style: { setProperty() {} }, getBoundingClientRect: () => ({ width: 0, left: 0 }) }, ".dg-split": { ...stub(), setAttribute() {} } };
    const el = { querySelector: (q: string) => parts[q], hidden: true } as unknown as HTMLElement;
    vi.stubGlobal("document", { activeElement: null });
    const calls: string[] = [];
    // like the shell: meta() reads this.current, which exists only once App's constructor is done
    const ctx = { meta: (ws: string) => calls.push(ws), toast() {} } as never;
    expect(() => new DiagramWorkspace(el, ctx)).not.toThrow();
    expect(calls).toEqual([]);
    vi.unstubAllGlobals();
  });
});

describe("diagram split", () => {
  it("keeps both sides at least 200 px", () => {
    expect(clampSplit(50, 1000)).toBe(200);
    expect(clampSplit(950, 1000)).toBe(800);
    expect(clampSplit(420, 1000)).toBe(420);
  });
  it("clamps to the midpoint when the body is narrower than 400 px", () => {
    expect(clampSplit(10, 300)).toBe(150);
    expect(clampSplit(290, 300)).toBe(150);
  });
  it("steps by 10 px, 50 px with shift, and respects the minimum", () => {
    expect(stepSplit(500, 1000, "ArrowRight", false)).toBe(510);
    expect(stepSplit(500, 1000, "ArrowLeft", false)).toBe(490);
    expect(stepSplit(500, 1000, "ArrowRight", true)).toBe(550);
    expect(stepSplit(500, 1000, "ArrowLeft", true)).toBe(450);
    expect(stepSplit(205, 1000, "ArrowLeft", false)).toBe(200);
    expect(stepSplit(795, 1000, "ArrowRight", true)).toBe(800);
  });
  it("Home resets to the middle, other keys do nothing", () => {
    expect(stepSplit(300, 1000, "Home", false)).toBe(500);
    expect(stepSplit(300, 1000, "a", false)).toBeNull();
  });
});

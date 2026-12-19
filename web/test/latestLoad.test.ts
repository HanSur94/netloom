import { describe, expect, it } from "vitest";
import { LatestLoad } from "../src/app/latestLoad";

type Doc = { name: string };
const deferred = <T>() => {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => ((resolve = res), (reject = rej)));
  return { promise, resolve, reject };
};

/** Minimal stand-in for the preview/load/setFile wiring of SchWorkspace and PcbWorkspace
 *  (same calls to LatestLoad at the same places). */
function makeWorkspace(fetchDoc: (file: string) => Promise<Doc>) {
  const loads = new LatestLoad();
  const ws = {
    file: "a",
    viewing: false,
    canvas: null as Doc | null,
    applied: [] as string[],
    toasts: [] as string[],
    load(): Promise<void> {
      return loads.run(
        () => fetchDoc(ws.file),
        (d) => {
          ws.canvas = d;
          ws.applied.push(d.name);
        },
        (e) => ws.toasts.push(String(e)),
      );
    },
    setFile(file: string): Promise<void> {
      ws.file = file;
      loads.invalidate();
      return ws.load();
    },
    preview(doc: Doc | null): void {
      if (!doc) {
        if (!ws.viewing) return;
        ws.viewing = false;
        void ws.load();
        return;
      }
      loads.invalidate();
      ws.viewing = true;
      ws.canvas = doc;
    },
  };
  return ws;
}

describe("LatestLoad", () => {
  const orders: [string, number[]][] = [
    ["reload first", [0, 1]],
    ["setFile fetch first", [1, 0]],
  ];
  for (const [name, order] of orders) {
    it(`second diff stays on the canvas (${name})`, async () => {
      const pending: ReturnType<typeof deferred<Doc>>[] = [];
      const ws = makeWorkspace(() => {
        const d = deferred<Doc>();
        pending.push(d);
        return d.promise;
      });
      ws.preview({ name: "diff1" });
      // shell.showDiff for the second diff: preview(null) -> setFile -> preview(doc2)
      ws.preview(null); // fetch 0 (reload)
      const second = ws.setFile("b").then(() => ws.preview({ name: "diff2" })); // fetch 1
      expect(pending.length).toBe(2);
      for (const i of order) pending[i].resolve({ name: `working${i}` });
      await second;
      expect(ws.canvas).toEqual({ name: "diff2" });
      expect(ws.viewing).toBe(true);
      // only the setFile load (current state) is applied, before the diff is shown; the reload is dropped
      expect(ws.applied).toEqual(["working1"]);
    });
  }

  it("both fetches resolve after preview(doc2)", async () => {
    const pending: ReturnType<typeof deferred<Doc>>[] = [];
    const ws = makeWorkspace(() => {
      const d = deferred<Doc>();
      pending.push(d);
      return d.promise;
    });
    ws.preview({ name: "diff1" });
    ws.preview(null);
    const p = ws.setFile("b");
    ws.preview({ name: "diff2" });
    pending[1].resolve({ name: "working1" });
    pending[0].resolve({ name: "working0" });
    await p;
    expect(ws.canvas).toEqual({ name: "diff2" });
    expect(ws.applied).toEqual([]);
  });

  it("drops a stale failing response without a toast", async () => {
    const d = deferred<Doc>();
    const ws = makeWorkspace(() => d.promise);
    ws.preview({ name: "x" });
    ws.preview(null);
    ws.preview({ name: "y" });
    d.reject(new Error("boom"));
    await Promise.resolve();
    await Promise.resolve();
    expect(ws.toasts).toEqual([]);
    expect(ws.canvas).toEqual({ name: "y" });
  });

  it("closing a preview loads and shows the current working copy", async () => {
    const ws = makeWorkspace(async () => ({ name: "working" }));
    ws.preview({ name: "diff" });
    ws.preview(null);
    await ws.load();
    expect(ws.canvas).toEqual({ name: "working" });
  });

  it("setFile(b) while a load for a is in flight ends with b; a is dropped", async () => {
    const a = deferred<Doc>();
    const b = deferred<Doc>();
    const ws = makeWorkspace((f) => (f === "a" ? a.promise : b.promise));
    const pa = ws.load();
    const pb = ws.setFile("b");
    a.resolve({ name: "A" });
    b.resolve({ name: "B" });
    await Promise.all([pa, pb]);
    expect(ws.canvas).toEqual({ name: "B" });
    expect(ws.applied).toEqual(["B"]);
  });

  it("a newer load requested while another is in flight is not lost", async () => {
    const ds = [deferred<Doc>(), deferred<Doc>()];
    let n = 0;
    const ws = makeWorkspace(() => ds[n++].promise);
    const p1 = ws.load();
    const p2 = ws.load();
    ds[1].resolve({ name: "new" });
    ds[0].resolve({ name: "old" });
    await Promise.all([p1, p2]);
    expect(ws.applied).toEqual(["new"]);
  });
});

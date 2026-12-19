import { afterEach, describe, expect, it, vi } from "vitest";
import { commitOutcome, diffMarks, emptyDocument, isDiffablePath } from "../src/app/gitDiff";
import { diffBoard, diffSchematic } from "../src/app/diff";
import { gitCommitFiles, gitDocumentAt } from "../src/api/client";
import type { PcbDocument, SchDocument } from "../src/api/types";

const sch = (p: Record<string, unknown> = {}): SchDocument =>
  ({ symbols: [], wires: [], junctions: [], no_connects: [], labels: [], texts: [], graphics: [], images: [], sheets: [], nets: [], ...p }) as unknown as SchDocument;
const pcb = (p: Record<string, unknown> = {}): PcbDocument =>
  ({ footprints: [], tracks: [], vias: [], zones: [], graphics: [], texts: [], unrouted: 0, ...p }) as unknown as PcbDocument;
const sym = (uuid: string, x: number) => ({ uuid, ref: "R1", value: "1k", at: [x, 0], rot: 0, mirror: "", fields: {}, bbox: [x, 0, x + 2, 2] });
const wire = (uuid: string, x: number) => ({ uuid, pts: [[x, 0], [x + 5, 0]] });
const label = (uuid: string, x: number) => ({ uuid, text: "N", at: [x, 1] });
const junction = (uuid: string) => ({ uuid, at: [9, 9] });
const fp = (uuid: string, x: number) => ({ uuid, ref: "U1", at: [x, 0], rot: 0, side: "F", bbox: [x, 0, x + 1, 1] });
const track = (uuid: string, x: number) => ({ uuid, a: [x, 0], b: [x + 3, 0], net: "A" });
const via = (uuid: string) => ({ uuid, at: [4, 4] });

describe("diffMarks schematic", () => {
  const older = sch({ symbols: [sym("s1", 0), sym("s2", 10)], wires: [wire("w1", 0)], labels: [label("l1", 0)], junctions: [junction("j1")] });
  const newer = sch({ symbols: [sym("s1", 5), sym("s3", 20)], wires: [wire("w2", 0)] });

  it("lists added, changed and removed exactly as diffSchematic", () => {
    const d = diffSchematic(older, newer);
    const m = diffMarks("sch", older, newer);
    expect(m.kind).toBe("sch");
    expect(m.added).toEqual(d.added);
    expect(m.changed).toEqual(d.changed);
    expect(m.removed).toEqual(d.removed);
    expect(m.added).toEqual(expect.arrayContaining(["s3", "w2"]));
    expect(m.changed).toEqual(["s1"]);
  });
  it("resolves removed items from the older document with their old position", () => {
    const m = diffMarks("sch", older, newer);
    if (m.kind !== "sch") throw new Error("kind");
    expect(m.ghosts.symbols.map((s) => [s.uuid, s.at])).toEqual([["s2", [10, 0]]]);
    expect(m.ghosts.wires.map((w) => w.uuid)).toEqual(["w1"]);
    expect(m.ghosts.labels.map((l) => l.uuid)).toEqual(["l1"]);
    expect(m.ghosts.drawings.map((g) => g.uuid)).toEqual(["j1"]);
  });
  it("resolves exactly the removed set, from the older document only", () => {
    // the newer document reuses no removed uuid, so a lookup there would find nothing
    const m = diffMarks("sch", older, newer);
    if (m.kind !== "sch") throw new Error("kind");
    const all = [...m.ghosts.symbols, ...m.ghosts.wires, ...m.ghosts.labels, ...m.ghosts.drawings].map((g) => g.uuid).sort();
    expect(all).toEqual([...m.removed].sort());
  });
  it("marks everything added for an empty older document", () => {
    for (const empty of [sch(), null]) {
      const m = diffMarks("sch", empty, newer);
      expect([...m.added].sort()).toEqual(["s1", "s3", "w2"]);
      expect(m.removed).toEqual([]);
      expect(m.changed).toEqual([]);
    }
  });
  it("marks everything removed for an empty newer document", () => {
    for (const empty of [sch(), null]) {
      const m = diffMarks("sch", older, empty);
      expect([...m.removed].sort()).toEqual(["j1", "l1", "s1", "s2", "w1"]);
      expect(m.added).toEqual([]);
      expect(m.changed).toEqual([]);
      if (m.kind !== "sch") throw new Error("kind");
      expect(m.ghosts.symbols).toHaveLength(2);
    }
  });
  it("passes the focus box through, or null", () => {
    expect(diffMarks("sch", older, newer).focus).toEqual(diffSchematic(older, newer).focus);
    expect(diffMarks("sch", older, newer).focus).not.toBeNull();
    expect(diffMarks("sch", older, older).focus).toBeNull();
  });
});

describe("diffMarks board", () => {
  const older = pcb({ footprints: [fp("f1", 0), fp("f2", 10)], tracks: [track("t1", 0)], vias: [via("v1")] });
  const newer = pcb({ footprints: [fp("f1", 3)], tracks: [track("t2", 0)] });
  it("matches diffBoard and resolves removed footprints, tracks and vias from the older board", () => {
    const d = diffBoard(older, newer);
    const m = diffMarks("pcb", older, newer);
    expect([m.added, m.changed, m.removed]).toEqual([d.added, d.changed, d.removed]);
    if (m.kind !== "pcb") throw new Error("kind");
    expect(m.ghosts.footprints.map((f) => [f.uuid, f.at])).toEqual([["f2", [10, 0]]]);
    expect(m.ghosts.tracks.map((t) => t.uuid)).toEqual(["t1"]);
    expect(m.ghosts.vias.map((v) => v.uuid)).toEqual(["v1"]);
    expect(m.focus).toEqual(d.focus);
  });
  it("handles an empty older and an empty newer board", () => {
    expect([...diffMarks("pcb", pcb(), newer).added].sort()).toEqual(["f1", "t2"]);
    expect(diffMarks("pcb", pcb(), newer).removed).toEqual([]);
    expect(diffMarks("pcb", pcb(), newer).changed).toEqual([]);
    const gone = diffMarks("pcb", older, null);
    expect([...gone.removed].sort()).toEqual(["f1", "f2", "t1", "v1"]);
    expect(gone.added).toEqual([]);
  });
  it("gives a null focus when nothing changed", () => {
    expect(diffMarks("pcb", older, older).focus).toBeNull();
  });
});

describe("diffable paths and commit outcome", () => {
  it("accepts only .kicad_sch and .kicad_pcb", () => {
    expect(isDiffablePath("a/b.kicad_sch")).toBe(true);
    expect(isDiffablePath("b.kicad_pcb")).toBe(true);
    for (const p of ["b.kicad_pro", "b.kicad_sch.bak", "notes.md", "kicad_sch"]) expect(isDiffablePath(p)).toBe(false);
  });
  const f = (path: string, state = "modified") => ({ path, state });
  it("says none when no KiCad file changed", () => {
    expect(commitOutcome([f("a.md"), f("b.kicad_pro")])).toEqual({ kind: "none", message: "no KiCad document changed" });
    expect(commitOutcome([])).toMatchObject({ kind: "none" });
  });
  it("yields the file when exactly one changed", () => {
    expect(commitOutcome([f("a.md"), f("x.kicad_sch", "added")])).toEqual({ kind: "one", file: f("x.kicad_sch", "added") });
  });
  it("yields the list to choose from when several changed", () => {
    expect(commitOutcome([f("x.kicad_sch"), f("a.md"), f("y.kicad_pcb")])).toEqual({ kind: "choose", files: [f("x.kicad_sch"), f("y.kicad_pcb")] });
  });
});

describe("git client wrappers", () => {
  afterEach(() => vi.unstubAllGlobals());
  const stub = (status: number, body: unknown) => {
    const fetchMock = vi.fn(async (_url: string) => ({ ok: status < 400, status, json: async () => body }));
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  };
  it("requests the commit's files and returns them typed", async () => {
    const fm = stub(200, { ok: true, sha: "abc", parent: null, files: [{ path: "a.kicad_sch", state: "added" }] });
    const r = await gitCommitFiles("abc");
    expect(fm.mock.calls[0][0]).toBe("/api/v1/git/commit?rev=abc");
    expect(r.files[0].state).toBe("added");
    expect(r.parent).toBeNull();
  });
  it("requests a document at a revision with encoded parameters", async () => {
    const fm = stub(200, { ok: true, file: "a b.kicad_sch", kind: "sch", rev: "abc^", document: { symbols: [] } });
    const r = await gitDocumentAt("abc^", "a b.kicad_sch");
    expect(fm.mock.calls[0][0]).toBe("/api/v1/git/document?rev=abc%5E&file=a%20b.kicad_sch");
    expect(r.kind).toBe("sch");
  });
  it("passes git's message on failure", async () => {
    stub(404, { ok: false, reason: "no such commit" });
    await expect(gitCommitFiles("zzz")).rejects.toThrow("no such commit");
    stub(404, { ok: false, reason: "no such commit" });
    await expect(gitDocumentAt("zzz", "a.kicad_sch")).rejects.toThrow("no such commit");
  });
});

describe("emptyDocument", () => {
  const SCH_KEYS = ["version", "file", "rev", "uuid", "paper", "title_block", "bbox", "symbols", "wires", "junctions", "no_connects", "labels", "texts", "graphics", "images", "sheets", "nets"];
  const PCB_KEYS = ["version", "kind", "file", "rev", "layers", "copper", "bbox", "outline_bbox", "nets", "footprints", "tracks", "vias", "zones", "graphics", "texts", "ratsnest", "unrouted", "rules"];
  const SCH_LISTS = ["symbols", "wires", "junctions", "no_connects", "labels", "texts", "graphics", "images", "sheets", "nets"];
  const PCB_LISTS = ["nets", "footprints", "tracks", "vias", "zones", "graphics", "texts", "ratsnest"];

  it("is a complete schematic document for the deleted path", () => {
    const d = emptyDocument("sch", "gone.kicad_sch") as unknown as Record<string, unknown>;
    expect(d.file).toBe("gone.kicad_sch");
    expect(typeof d.rev).toBe("string");
    expect(d.paper).toBeTruthy();
    for (const k of SCH_KEYS) expect(d, k).toHaveProperty(k);
    for (const k of SCH_LISTS) expect(d[k], k).toEqual([]);
  });
  it("is a complete board document with layers for the deleted path", () => {
    const d = emptyDocument("pcb", "gone.kicad_pcb") as unknown as Record<string, unknown>;
    expect(d.file).toBe("gone.kicad_pcb");
    expect(typeof d.rev).toBe("string");
    expect(Array.isArray(d.layers)).toBe(true);
    for (const k of PCB_KEYS) expect(d, k).toHaveProperty(k);
    expect(d.rules).toHaveProperty("defaults");
    for (const k of PCB_LISTS) expect(d[k], k).toEqual([]);
  });
  it("marks everything of the HEAD schematic removed and ghosts it", () => {
    const head = sch({ symbols: [sym("s1", 0)], wires: [wire("w1", 0)], labels: [label("l1", 0)], junctions: [junction("j1")] });
    const m = diffMarks("sch", head, emptyDocument("sch", "gone.kicad_sch") as SchDocument);
    if (m.kind !== "sch") throw new Error("kind");
    expect([...m.removed].sort()).toEqual(["j1", "l1", "s1", "w1"]);
    expect(m.added).toEqual([]);
    expect(m.ghosts.symbols).toHaveLength(1);
    expect(m.ghosts.wires).toHaveLength(1);
    expect(m.ghosts.labels).toHaveLength(1);
    expect(m.ghosts.drawings).toHaveLength(1);
  });
  it("marks everything of the HEAD board removed and ghosts it", () => {
    const head = pcb({ footprints: [fp("f1", 0)], tracks: [track("t1", 0)], vias: [via("v1")] });
    const m = diffMarks("pcb", head, emptyDocument("pcb", "gone.kicad_pcb") as PcbDocument);
    if (m.kind !== "pcb") throw new Error("kind");
    expect([...m.removed].sort()).toEqual(["f1", "t1", "v1"]);
    expect(m.ghosts.footprints).toHaveLength(1);
    expect(m.ghosts.tracks).toHaveLength(1);
    expect(m.ghosts.vias).toHaveLength(1);
  });
  it("marks the outline, texts and zones of a deleted board removed too", () => {
    const outline = { uuid: "g1", t: "poly", layer: "Edge.Cuts", w: 0.1, filled: false, pts: [[0, 0], [40, 0], [40, 30], [0, 30], [0, 0]] };
    const note = { uuid: "x1", text: "REV A", at: [5, 5], angle: 0, layer: "F.SilkS", size: 1, thick: 0.15 };
    const zone = { uuid: "z1", net: "GND", layers: ["F.Cu"], name: "", keepout: false, outline: [[1, 1], [9, 1], [9, 9]], fills: [] };
    const head = pcb({ footprints: [fp("f1", 0)], graphics: [outline], texts: [note], zones: [zone] });
    const m = diffMarks("pcb", head, emptyDocument("pcb", "gone.kicad_pcb") as PcbDocument);
    if (m.kind !== "pcb") throw new Error("kind");
    expect([...m.removed].sort()).toEqual(["f1", "g1", "x1", "z1"]);
    expect(m.ghosts.graphics.map((g) => g.uuid)).toEqual(["g1"]);
    expect(m.ghosts.texts.map((t) => t.uuid)).toEqual(["x1"]);
    expect(m.ghosts.zones.map((z) => z.uuid)).toEqual(["z1"]);
  });
  it("does not count a zone whose fill alone was recomputed as changed", () => {
    const zone = (fills: unknown[]) => ({ uuid: "z1", net: "GND", layers: ["F.Cu"], name: "", keepout: false, outline: [[1, 1], [9, 1], [9, 9]], fills });
    const d = diffBoard(pcb({ zones: [zone([])] }), pcb({ zones: [zone([{ layer: "F.Cu", pts: [[1, 1], [9, 1], [9, 9]] }])] }));
    expect(d.changed).toEqual([]);
    const moved = diffBoard(pcb({ zones: [zone([])] }), pcb({ zones: [{ ...zone([]), outline: [[1, 1], [9, 1], [9, 12]] }] }));
    expect(moved.changed).toEqual(["z1"]);
    expect(moved.summary).toBe("changed 1 zone");
  });
});

import { describe, expect, it } from "vitest";
import type { FileNode } from "../src/api/types";
import { foldKey, hasBoard, groupFiles, humanSize, moveSelection, viewerFor, visibleRows } from "../src/app/filesModel";

const f = (path: string, kind: string, hidden = false): FileNode => ({ name: path.split("/").pop()!, path, kind, hidden, size: 1, modified: "" });
const dir = (path: string, children: FileNode[], extra: Partial<FileNode> = {}): FileNode =>
  ({ name: path.split("/").pop() || "proj", path, kind: "folder", hidden: false, modified: "", children, ...extra });

const tree = dir("", [
  f("a.kicad_sch", "schematic"),
  f("a.kicad_pcb", "board"),
  f("a.kicad_pro", "kicad-project"),
  f("amp.cir", "netlist"),
  f("notes.pdf", "pdf"),
  f("shot.png", "image"),
  f("fp-lib-table", "library-table"),
  f("fp-info-cache", "library-table", true),
  f("a.kicad_sch.bak", "backup", true),
  dir("fab", [f("fab/a.gbr", "fab"), f("fab/bom.csv", "bom-csv"), f("fab/readme.txt", "other")]),
  dir("a-backups", [f("a-backups/old.kicad_sch", "backup", true)], { hidden: true }),
]);

const none = new Set<string>();
const counts = (n: ReturnType<typeof groupFiles>) => Object.fromEntries(n.map((g) => [g.id, g.count]));

describe("files model", () => {
  it("sorts files into groups with counts, leaving out hidden entries", () => {
    const g = groupFiles(tree, false);
    expect(g.map((x) => x.label)).toEqual(["Design", "Simulation", "Docs", "Outputs", "Libraries", "Backups"]);
    expect(counts(g)).toEqual({ design: 3, simulation: 1, docs: 2, outputs: 3, libraries: 1, backups: 0 });
    expect(g[0].files.map((x) => x.path)).toEqual(["a.kicad_sch", "a.kicad_pcb", "a.kicad_pro"]);
  });
  it("puts files under render and fab folders into Outputs whatever their kind", () => {
    const t = dir("", [f("renders/top.png", "image"), f("shot.png", "image"), f("docs/a.png", "image")]);
    const g = Object.fromEntries(groupFiles(t, false).map((x) => [x.id, x.files.map((y) => y.path)]));
    expect(g.outputs).toEqual(["renders/top.png"]);
    expect(g.docs).toEqual(["shot.png", "docs/a.png"]);
  });
  it("includes hidden files when asked", () => {
    expect(counts(groupFiles(tree, true))).toEqual({ design: 3, simulation: 1, docs: 2, outputs: 3, libraries: 2, backups: 2 });
  });
  it("lists rows with depth, leaving out hidden entries unless asked", () => {
    const rows = visibleRows(tree, { showHidden: false, filter: "", folded: none });
    const paths = rows.map((r) => r.path);
    expect(paths).not.toContain("a-backups");
    expect(paths).not.toContain("fp-info-cache");
    expect(rows.find((r) => r.path === "fab/a.gbr")?.depth).toBe(1);
    const all = visibleRows(tree, { showHidden: true, filter: "", folded: none });
    expect(all.map((r) => r.path)).toContain("a-backups/old.kicad_sch");
  });
  it("filters by name or path and keeps parent folders", () => {
    const rows = visibleRows(tree, { showHidden: false, filter: "GBR", folded: none });
    expect(rows.map((r) => r.path)).toEqual(["fab", "fab/a.gbr"]);
    const byPath = visibleRows(tree, { showHidden: false, filter: "fab/bom", folded: none });
    expect(byPath.map((r) => r.path)).toEqual(["fab", "fab/bom.csv"]);
  });
  it("hides descendants of folded folders", () => {
    const rows = visibleRows(tree, { showHidden: false, filter: "", folded: new Set(["fab"]) });
    expect(rows.find((r) => r.path === "fab")?.folded).toBe(true);
    expect(rows.map((r) => r.path)).not.toContain("fab/a.gbr");
  });
  it("adds a 'more...' row inside folders with omitted entries", () => {
    const t = dir("", [dir("big", [f("big/x.cir", "netlist")], { omitted: 5 })]);
    const rows = visibleRows(t, { showHidden: false, filter: "", folded: none });
    expect(rows.map((r) => [r.path, r.more, r.depth])).toEqual([["big", undefined, 0], ["big/x.cir", undefined, 1], ["big/…more", 5, 1]]);
    const folded = visibleRows(t, { showHidden: false, filter: "", folded: new Set(["big"]) });
    expect(folded.map((r) => r.path)).toEqual(["big"]);
  });
  it("moves the selection with Up and Down, stopping at the first and last row", () => {
    const rows = visibleRows(tree, { showHidden: false, filter: "", folded: none });
    const first = rows[0].path;
    const last = rows[rows.length - 1].path;
    expect(moveSelection(rows, null, "ArrowDown")).toBe(first);
    expect(moveSelection(rows, null, "ArrowUp")).toBe(last);
    expect(moveSelection(rows, first, "ArrowDown")).toBe(rows[1].path);
    expect(moveSelection(rows, rows[1].path, "ArrowUp")).toBe(first);
    expect(moveSelection(rows, first, "ArrowUp")).toBe(first);
    expect(moveSelection(rows, last, "ArrowDown")).toBe(last);
  });
  it("skips 'more...' rows when moving", () => {
    const t = dir("", [dir("big", [], { omitted: 2 }), f("z.cir", "netlist")]);
    const rows = visibleRows(t, { showHidden: false, filter: "", folded: none });
    expect(moveSelection(rows, "big", "ArrowDown")).toBe("z.cir");
  });
  it("unfolds on Right and folds on Left for the selected folder", () => {
    const folded = new Set(["fab"]);
    expect(foldKey("fab", "ArrowRight", folded, tree).has("fab")).toBe(false);
    expect(foldKey("fab", "ArrowLeft", none, tree).has("fab")).toBe(true);
    expect(foldKey("a.kicad_sch", "ArrowLeft", none, tree).size).toBe(0);
    expect(folded.has("fab")).toBe(true);
  });
});

describe("viewerFor", () => {
  it("sends files with an editor view to the editor", () => {
    for (const p of ["a.kicad_sch", "a.kicad_pcb", "amp.cir", "x.SP", "y.spice", "z.net", "docs/d.mmd", "sim/deck.txt"]) expect(viewerFor(p)).toBe("editor");
  });
  it("sends PDFs to the PDF viewer, upper-case extensions too", () => {
    expect(viewerFor("docs/ds.pdf")).toBe("pdf");
    expect(viewerFor("DS.PDF")).toBe("pdf");
  });
  it("sends png, jpg, jpeg, svg and webp to the image viewer", () => {
    for (const p of ["a.png", "b.jpg", "c.jpeg", "d.svg", "e.webp", "renders/F.PNG", "G.JpEg"]) expect(viewerFor(p)).toBe("image");
  });
  it("shows everything else in the details panel", () => {
    for (const p of ["a.step", "b.zip", "c.csv", "fp-lib-table", "sym-lib-table", "README", "a.pdf.bak", "pdf"]) expect(viewerFor(p)).toBe("details");
  });
});

it("humanSize", () => {
  expect(humanSize(0)).toBe("0 B");
  expect(humanSize(2048)).toBe("2.0 KB");
  expect(humanSize(5 * 1024 * 1024)).toBe("5.0 MB");
});

describe("hasBoard", () => {
  it("is false for a project with only a schematic, true with a board or an explicit file", () => {
    expect(hasBoard("", [])).toBe(false);
    expect(hasBoard("", [{ path: "a.kicad_pcb" }])).toBe(true);
    expect(hasBoard("b.kicad_pcb", [])).toBe(true);
  });
});

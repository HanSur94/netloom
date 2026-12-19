import { describe, expect, it, vi } from "vitest";
import { convertInKiCad, legacyFileName, previewFailure, schematicView } from "../src/app/legacySchematic";
import { FOREIGN_ACCEPT } from "../src/app/foreignImport";

const sch = { path: "a.kicad_sch", kind: "sch" as const, rev: "1" };
const pcb = { path: "a.kicad_pcb", kind: "pcb" as const, rev: "1" };

describe("schematic view state", () => {
  it("a legacy schematic and no .kicad_sch is the read-only view", () => {
    expect(schematicView({ files: [pcb], legacy_schematic: "old/a.sch" })).toEqual({ mode: "legacy", path: "old/a.sch" });
    expect(schematicView({ files: [], legacy_schematic: "a.sch" })).toEqual({ mode: "legacy", path: "a.sch" });
  });
  it("a .kicad_sch wins: after the import upgraded it or the user converted it", () => {
    expect(schematicView({ files: [sch], legacy_schematic: "a.sch" })).toEqual({ mode: "edit" });
    expect(schematicView({ files: [sch, pcb], legacy_schematic: null })).toEqual({ mode: "edit" });
  });
  it("no legacy field (older server) is the normal view", () => {
    expect(schematicView({ files: [pcb] })).toEqual({ mode: "edit" });
  });
  it("names the file without its folder", () => {
    expect(legacyFileName("old/dir/a.sch")).toBe("a.sch");
  });
});

describe("convert in KiCad", () => {
  it("calls the open endpoint with the legacy path and reports success", async () => {
    const open = vi.fn(async () => undefined);
    const r = await convertInKiCad("old/a.sch", open);
    expect(open).toHaveBeenCalledWith("old/a.sch");
    expect(r).toEqual({ ok: true, text: "Opened a.sch in KiCad. Save it there, then reopen the project." });
  });
  it("shows a failure instead of swallowing it", async () => {
    const r = await convertInKiCad("a.sch", async () => { throw new Error("KiCad not found on this machine"); });
    expect(r).toEqual({ ok: false, text: "KiCad not found on this machine" });
  });
});

describe("preview failure", () => {
  it("keeps the server's kicad-cli message", () => {
    const f = previewFailure(new Error("kicad-cli not found. Install KiCad 8 or newer."));
    expect(f.title).toBe("No preview of the schematic");
    expect(f.text).toContain("kicad-cli not found");
  });
});

describe("foreign import picker", () => {
  it("accepts the KiCad 5 project files", () => {
    const exts = FOREIGN_ACCEPT.split(",");
    for (const e of [".pro", ".kicad_pro", ".sch", ".kicad_pcb", ".lib", ".mod", ".brd", ".zip"]) expect(exts).toContain(e);
  });
});

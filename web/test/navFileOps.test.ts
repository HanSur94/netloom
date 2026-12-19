import { describe, expect, it } from "vitest";
import { deleteFileQuestion, fileAfterOp, fileParts, folderOf, isDesignFile, renameQuestion } from "../src/app/nav";

describe("file rename and delete in the project pane", () => {
  it("splits a design file into folder, name and extension", () => {
    expect(fileParts("rc_led.kicad_pcb")).toEqual({ dir: "", stem: "rc_led", ext: ".kicad_pcb" });
    expect(fileParts("sim/low.pass.cir")).toEqual({ dir: "sim/", stem: "low.pass", ext: ".cir" });
    expect(fileParts("stack.assembly.json")).toEqual({ dir: "", stem: "stack", ext: ".assembly.json" });
    expect(fileParts("notes")).toEqual({ dir: "", stem: "notes", ext: "" });
  });
  it("knows which files share their name with a whole design", () => {
    expect(isDesignFile("a.kicad_sch")).toBe(true);
    expect(isDesignFile("a.kicad_pcb")).toBe(true);
    expect(isDesignFile("sim/a.kicad_sch")).toBe(false);
    expect(isDesignFile("a.cir")).toBe(false);
  });
  it("says that a design is renamed as a whole, and where a deleted file goes", () => {
    expect(renameQuestion("amp.kicad_pcb")).toContain("renamed together");
    expect(renameQuestion("sim/amp.cir")).not.toContain("renamed together");
    expect(deleteFileQuestion("sim/amp.cir")).toContain(".netloom/trash");
  });
  it("reopens the open file after a rename or delete of any file", () => {
    expect(fileAfterOp("b.kicad_sch", { "sim/a.cir": "sim/c.cir" })).toBe("b.kicad_sch");
    expect(fileAfterOp("b.kicad_sch", { "b.kicad_sch": "amp.kicad_sch", "b.kicad_pcb": "amp.kicad_pcb" })).toBe("amp.kicad_sch");
    expect(fileAfterOp("b.kicad_sch", { "b.kicad_sch": "" })).toBe("");
  });
  it("shows the folder a project sits in, whatever the project is called", () => {
    expect(folderOf("/home/me/proj/my-board-folder")).toBe("/home/me/proj");
    expect(folderOf("solo")).toBe("");
  });
});

import { describe, expect, it } from "vitest";
import { setThemeMode } from "../src/ui/themeMode";
import { pcbTheme } from "../src/pcb/theme";

describe("PCB palette for the 8-layer board", () => {
  it("gives In5.Cu and In6.Cu their own colours in the dark and light themes", () => {
    for (const mode of ["dark", "light"] as const) {
      setThemeMode(mode);
      const t = pcbTheme();
      expect(t.layer("In5.Cu")).toBe("#a7a5c6");
      expect(t.layer("In6.Cu")).toBe("#28ccd9");
      const others = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"].map((n) => t.layer(n));
      expect(others).not.toContain(t.layer("In5.Cu"));
      expect(others).not.toContain(t.layer("In6.Cu"));
    }
  });
});

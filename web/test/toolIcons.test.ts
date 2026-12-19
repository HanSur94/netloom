import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { iconKey, toolFamily } from "../src/ui/toolIcons";

describe("tool families", () => {
  it("maps the known prefixes and the bare read / check tools", () => {
    for (const f of ["run", "pcb", "sim", "parts", "files", "netlist"]) expect(toolFamily(`${f}.thing`)).toBe(f);
    expect(toolFamily("read")).toBe("read");
    expect(toolFamily("check")).toBe("check");
  });

  it("falls back to generic", () => {
    for (const n of ["mystery", "foo.bar", "runner.x", "reader", "read.x", ""]) expect(toolFamily(n)).toBe("generic");
  });
});

const btn = (dataset: Record<string, string>) => ({ dataset }) as unknown as HTMLElement;

describe("toolbar icons", () => {
  it("maps tools, shapes and undo/redo to an icon; worded commands keep their text", () => {
    expect(iconKey(btn({ tool: "wire" }))).toBe("tool:wire");
    expect(iconKey(btn({ shape: "keepout" }))).toBe("shape:keepout");
    expect(iconKey(btn({ act: "undo" }))).toBe("act:undo");
    expect(iconKey(btn({ act: "erc" }))).toBeNull();
    expect(iconKey(btn({ act: "update-pcb" }))).toBeNull();
    expect(iconKey(btn({}))).toBeNull();
  });

  it("has an icon for every tool and shape button of the editor toolbars", () => {
    const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
    const bars = [...html.matchAll(/<div class="toolbar">([\s\S]*?)<\/div>/g)].map((m) => m[1]);
    expect(bars.length).toBeGreaterThanOrEqual(2);
    const missing: string[] = [];
    for (const bar of bars) {
      for (const m of bar.matchAll(/<button data-(tool|shape)="([^"]+)"/g)) {
        if (!iconKey(btn({ [m[1]]: m[2] }))) missing.push(`${m[1]}:${m[2]}`);
      }
    }
    expect(missing).toEqual([]);
  });

  it("opens the mounting holes panel from a text button", () => {
    const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
    expect(html).toMatch(/<button data-act="mounting-holes"[^>]*aria-haspopup="dialog"[^>]*>Holes<\/button>/);
    expect(html).toContain('<aside class="holes-pop" hidden></aside>');
    expect(iconKey(btn({ act: "mounting-holes" }))).toBeNull();
  });
});

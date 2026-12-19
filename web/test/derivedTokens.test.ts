import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const css = readFileSync(new URL("../src/styles.css", import.meta.url), "utf8");

function block(selector: string): string {
  const start = css.indexOf(`${selector} {`);
  expect(start).toBeGreaterThanOrEqual(0);
  return css.slice(start, css.indexOf("\n}", start));
}

function decl(b: string, name: string): string {
  const m = b.match(new RegExp(`^\\s*${name}:\\s*([^;]+);`, "m"));
  expect(m, name).not.toBeNull();
  return m![1].trim();
}

describe("derived tokens follow their base tokens", () => {
  const cases: Array<[string, string, string]> = [
    [":root", "14", "97"],
    [':root[data-theme="light"]', "11", "98"],
  ];
  for (const [sel, dim, float] of cases) {
    it(sel, () => {
      const b = block(sel);
      expect(decl(b, "--accent-dim")).toBe(`color-mix(in srgb, var(--accent) ${dim}%, transparent)`);
      expect(decl(b, "--float")).toBe(`color-mix(in srgb, var(--surface) ${float}%, transparent)`);
      expect(decl(b, "--panel")).toBe("color-mix(in srgb, var(--t1) 5.5%, transparent)");
      expect(decl(b, "--panel2")).toBe("color-mix(in srgb, var(--t1) 3%, transparent)");
    });
  }
  it("--input stays a var() of --surface2", () => {
    expect(decl(block(":root"), "--input")).toBe("var(--surface2)");
  });
});

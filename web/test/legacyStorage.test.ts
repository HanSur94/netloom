import { describe, expect, it } from "vitest";
import { adoptLegacyStorage } from "../src/ui/legacyStorage";

function store(init: Record<string, string>) {
  const m = new Map(Object.entries(init));
  return {
    get length() { return m.size; },
    key: (i: number) => [...m.keys()][i] ?? null,
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, v),
    removeItem: (k: string) => void m.delete(k),
    dump: () => Object.fromEntries(m),
  };
}

describe("preferences saved under the old name", () => {
  it("move to netloom.* and never overwrite a newer value", () => {
    const s = store({ "eda-view.theme": "dark", "eda-view.nav.tab": "design", "netloom.nav.tab": "history", other: "x" });
    expect(adoptLegacyStorage(s)).toBe(2);
    expect(s.dump()).toEqual({ "netloom.theme": "dark", "netloom.nav.tab": "history", other: "x" });
    expect(adoptLegacyStorage(s)).toBe(0);
  });
});

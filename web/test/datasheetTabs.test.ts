import { describe, expect, it } from "vitest";
import {
  MAX_TABS, closeTab, deserializeTabs, emptyTabs, openTab, serializeTabs, switchTab, tabsStorageKey,
} from "../src/app/datasheetTabs";

const open = (s: ReturnType<typeof emptyTabs>, part: string, page = 1, o: { label?: string; url?: string } = {}) =>
  openTab(s, part, page, o);

describe("openTab", () => {
  it("adds an active tab with label fallback", () => {
    const s = open(emptyTabs(), "NE555DR", 3, { url: "https://x/y.pdf" });
    expect(s.tabs).toHaveLength(1);
    expect(s.tabs[0]).toMatchObject({ part: "NE555DR", label: "NE555DR", url: "https://x/y.pdf", page: 3 });
    expect(s.active).toBe("NE555DR");
    expect(open(emptyTabs(), "A", 1, { label: "Alpha" }).tabs[0].label).toBe("Alpha");
    expect(open(emptyTabs(), "A").tabs[0].url).toBeUndefined();
  });

  it("focuses an existing tab, sets the page, updates label/url only when given", () => {
    let s = open(emptyTabs(), "A", 1, { label: "Alpha", url: "u1" });
    s = open(s, "B");
    s = open(s, "A", 7);
    expect(s.tabs).toHaveLength(2);
    expect(s.active).toBe("A");
    expect(s.tabs.find((t) => t.part === "A")).toMatchObject({ page: 7, label: "Alpha", url: "u1" });
    s = open(s, "A", 8, { label: "Alpha2", url: "u2" });
    expect(s.tabs.find((t) => t.part === "A")).toMatchObject({ page: 8, label: "Alpha2", url: "u2" });
  });

  it("raises the last-used counter on open, focus and switch", () => {
    let s = open(emptyTabs(), "A");
    s = open(s, "B");
    const used = (p: string) => s.tabs.find((t) => t.part === p)!.used;
    expect(used("B")).toBeGreaterThan(used("A"));
    s = open(s, "A");
    expect(used("A")).toBeGreaterThan(used("B"));
    s = switchTab(s, "B");
    expect(used("B")).toBeGreaterThan(used("A"));
    expect(s.active).toBe("B");
  });

  it("switching to an unknown part changes nothing", () => {
    const s = open(emptyTabs(), "A");
    expect(switchTab(s, "Z")).toEqual(s);
  });

  it("evicts the least recently used tab at the ninth distinct part", () => {
    let s = emptyTabs();
    for (let i = 1; i <= MAX_TABS; i++) s = open(s, `P${i}`);
    s = open(s, "P1"); // P2 is now the oldest
    s = open(s, "P9");
    expect(s.tabs).toHaveLength(MAX_TABS);
    expect(s.tabs.map((t) => t.part)).not.toContain("P2");
    expect(s.tabs.map((t) => t.part)).toContain("P1");
    expect(s.active).toBe("P9");
  });
});

describe("closeTab", () => {
  it("removes only that tab and keeps active when another closes", () => {
    let s = open(open(open(emptyTabs(), "A"), "B"), "C");
    s = closeTab(s, "A");
    expect(s.tabs.map((t) => t.part)).toEqual(["B", "C"]);
    expect(s.active).toBe("C");
  });

  it("activates the most recently used remaining tab when active closes", () => {
    let s = open(open(open(emptyTabs(), "A"), "B"), "C");
    s = switchTab(s, "A");
    s = switchTab(s, "C");
    s = closeTab(s, "C");
    expect(s.active).toBe("A");
  });

  it("closing the last tab leaves an empty list", () => {
    const s = closeTab(open(emptyTabs(), "A"), "A");
    expect(s.tabs).toEqual([]);
    expect(s.active).toBeNull();
  });
});

describe("serialisation", () => {
  it("round-trips tabs and active", () => {
    let s = open(emptyTabs(), "A", 4, { label: "Alpha", url: "u" });
    s = open(s, "B", 2);
    s = switchTab(s, "A");
    expect(deserializeTabs(serializeTabs(s))).toEqual(s);
  });

  it("keeps the 8 most recently used on restore and falls back for a dropped active", () => {
    const tabs = Array.from({ length: 10 }, (_, i) => ({ part: `P${i}`, label: `P${i}`, page: 1, used: i + 1 }));
    const s = deserializeTabs(JSON.stringify({ v: 1, active: "P0", tabs }));
    expect(s.tabs).toHaveLength(MAX_TABS);
    expect(s.tabs.map((t) => t.part)).not.toContain("P0");
    expect(s.tabs.map((t) => t.part)).not.toContain("P1");
    expect(s.active).toBe("P9");
  });

  it("yields an empty list for corrupt, foreign or missing input", () => {
    for (const raw of [null, undefined, "", "nope{", "42", "null", "[]", '{"v":2,"tabs":[]}', '{"v":1,"tabs":"x"}']) {
      expect(deserializeTabs(raw)).toEqual(emptyTabs());
    }
    expect(deserializeTabs('{"v":1,"tabs":[{"part":1},null,{"part":"A","label":"A","page":2,"used":1}]}').tabs).toHaveLength(1);
  });

  it("continues the counter after restore", () => {
    const s = deserializeTabs(serializeTabs(open(open(emptyTabs(), "A"), "B")));
    const t = open(s, "A");
    expect(t.tabs.find((x) => x.part === "A")!.used).toBeGreaterThan(Math.max(...s.tabs.map((x) => x.used)));
  });
});

describe("tabsStorageKey", () => {
  it("differs per project identity and is stable", () => {
    expect(tabsStorageKey("/a/proj")).toBe(tabsStorageKey("/a/proj"));
    expect(tabsStorageKey("/a/proj")).not.toBe(tabsStorageKey("/b/proj"));
    expect(tabsStorageKey("/a/proj").startsWith("netloom.")).toBe(true);
  });
});

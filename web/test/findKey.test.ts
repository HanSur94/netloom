import { describe, expect, it } from "vitest";
import { findLabel, findTitle, isFindKey } from "../src/app/find";

type Mods = Partial<{ metaKey: boolean; ctrlKey: boolean; shiftKey: boolean; altKey: boolean }>;
const key = (k: string, o: Mods = {}) => ({ key: k, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, ...o });

describe("find box shortcut", () => {
  it("is ⌘K on macOS and Ctrl+K elsewhere", () => {
    expect(isFindKey(key("k", { metaKey: true }), true)).toBe(true);
    expect(isFindKey(key("K", { metaKey: true }), true)).toBe(true);
    expect(isFindKey(key("k", { ctrlKey: true }), false)).toBe(true);
  });
  it("needs the platform's own modifier, alone", () => {
    expect(isFindKey(key("k", { ctrlKey: true }), true)).toBe(false);
    expect(isFindKey(key("k", { metaKey: true }), false)).toBe(false);
    expect(isFindKey(key("k", { metaKey: true, ctrlKey: true }), true)).toBe(false);
    expect(isFindKey(key("k", { metaKey: true, ctrlKey: true }), false)).toBe(false);
    expect(isFindKey(key("k"), true)).toBe(false);
  });
  it("is not taken with Shift or Alt, nor for other keys", () => {
    expect(isFindKey(key("k", { metaKey: true, shiftKey: true }), true)).toBe(false);
    expect(isFindKey(key("k", { ctrlKey: true, altKey: true }), false)).toBe(false);
    expect(isFindKey(key("j", { ctrlKey: true }), false)).toBe(false);
  });
  it("is named for the platform", () => {
    expect(findLabel(true)).toBe("⌘K");
    expect(findLabel(false)).toBe("Ctrl+K");
    expect(findTitle(true)).toBe("Find a part, net or command (⌘K, or / outside a text field)");
    expect(findTitle(false)).toBe("Find a part, net or command (Ctrl+K, or / outside a text field)");
  });
});

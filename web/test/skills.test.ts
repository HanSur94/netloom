import { describe, expect, it } from "vitest";
import {
  skillQuery, filterSkills, skillKey, applySkill, skillRow, skillRows, composeSend, pickable, type Skill,
} from "../src/app/skills";

const sk = (name: string, o: Partial<Skill> = {}): Skill => ({ name, description: "", project: false, available: true, ...o });
const list: Skill[] = [
  sk("review", { description: "Check a design" }),
  sk("route", { description: "Autoroute the board" }),
  sk("bom", { description: "Review the parts list" }),
  sk("rework", { description: "x", available: false, reason: "needs git" }),
];

describe("skillQuery", () => {
  it("opens at the message start and after a line break", () => {
    expect(skillQuery("/re", 3, false)).toEqual({ start: 0, query: "re" });
    expect(skillQuery("/", 1, false)).toEqual({ start: 0, query: "" });
    expect(skillQuery("hello\n/ro", 9, false)).toEqual({ start: 6, query: "ro" });
  });
  it("yields none mid-sentence", () => {
    expect(skillQuery("1/2 W", 3, false)).toBeNull();
    expect(skillQuery("a /b", 4, false)).toBeNull();
    expect(skillQuery("a\n b /c", 7, false)).toBeNull();
  });
  it("needs the caret inside the /word", () => {
    expect(skillQuery("/re x", 5, false)).toBeNull();
    expect(skillQuery("/re x", 2, false)).toEqual({ start: 0, query: "r" });
  });
  it("yields none when a chip exists", () => {
    expect(skillQuery("/re", 3, true)).toBeNull();
  });
});

describe("filterSkills", () => {
  it("lists all for an empty query in stable order", () => {
    expect(filterSkills(list, "").map((s) => s.name)).toEqual(["review", "route", "bom", "rework"]);
  });
  it("name prefixes first, then substring matches in name or description", () => {
    expect(filterSkills(list, "re").map((s) => s.name)).toEqual(["review", "rework", "bom"]);
    expect(filterSkills(list, "OM").map((s) => s.name)).toEqual(["bom"]);
    expect(filterSkills(list, "autorouter")).toEqual([]);
    expect(filterSkills(list, "BOARD").map((s) => s.name)).toEqual(["route"]);
  });
});

describe("skillKey", () => {
  const st = (query: string, selected = 0, skills = list) => ({ matches: filterSkills(skills, query), query, selected });
  it("moves with wrap-around and can highlight unavailable rows", () => {
    const s = st("re"); // review, rework (unavailable), bom
    expect(skillKey(s, "ArrowDown")).toEqual({ consumed: true, selected: 1 });
    expect(skillKey({ ...s, selected: 2 }, "ArrowDown")).toEqual({ consumed: true, selected: 0 });
    expect(skillKey(s, "ArrowUp")).toEqual({ consumed: true, selected: 2 });
    expect(skillKey({ ...s, selected: 1 }, "ArrowUp")).toEqual({ consumed: true, selected: 0 });
  });
  it("Enter picks the selected skill, never an unavailable one", () => {
    expect(skillKey(st("re", 0), "Enter")).toEqual({ consumed: true, pick: list[0] });
    expect(skillKey(st("re", 1), "Enter")).toEqual({ consumed: true });
  });
  it("Tab completes a single match or a full name", () => {
    expect(skillKey(st("bo"), "Tab")).toEqual({ consumed: true, pick: list[2] });
    expect(skillKey(st("review"), "Tab")).toEqual({ consumed: true, pick: list[0] });
  });
  it("Tab on an ambiguous prefix extends to the longest common prefix", () => {
    const s = st("r", 0, [sk("review"), sk("revert"), sk("route")]);
    expect(skillKey(s, "Tab")).toEqual({ consumed: true, query: "r" });
    const t = st("r", 0, [sk("review"), sk("revert")]);
    expect(skillKey(t, "Tab")).toEqual({ consumed: true, query: "rev" });
  });
  it("Tab does not complete an unavailable skill", () => {
    expect(skillKey(st("rew"), "Tab")).toEqual({ consumed: true });
    const s = st("re", 0, [sk("review"), sk("revert"), sk("rework", { available: false })]);
    expect(skillKey(s, "Tab")).toEqual({ consumed: true, query: "rev" });
  });
  it("Tab ignores description-only matches (/d with 'Review the design')", () => {
    const sk3 = [sk("deploy"), sk("review", { description: "Review the design" })];
    expect(skillKey(st("d", 0, sk3), "Tab")).toEqual({ consumed: true, pick: sk3[0] });
    const two = [sk("deploy"), sk("deps"), sk("review", { description: "Review the design" })];
    expect(skillKey(st("d", 0, two), "Tab")).toEqual({ consumed: true, query: "dep" });
  });
  it("Tab never picks a different skill for a disabled name prefix (/si)", () => {
    const l = [sk("sim", { available: false }), sk("review", { description: "Review the design" })];
    expect(filterSkills(l, "si")[0].name).toBe("sim");
    expect(skillKey(st("si", 0, l), "Tab")).toEqual({ consumed: true });
    expect(skillKey(st("si", 0, l), "Enter")).toEqual({ consumed: true });
    expect(skillKey(st("si", 0, l), "ArrowDown")).toEqual({ consumed: true, selected: 1 });
  });
  it("Esc closes, other keys are not consumed", () => {
    expect(skillKey(st("re"), "Escape")).toEqual({ consumed: true, close: true });
    expect(skillKey(st("re"), "a")).toEqual({ consumed: false });
    expect(skillKey(st("re"), "Backspace")).toEqual({ consumed: false });
  });
  it("an empty list consumes nothing but Esc", () => {
    expect(skillKey(st("zzz"), "Enter")).toEqual({ consumed: false });
    expect(skillKey(st("zzz"), "ArrowDown")).toEqual({ consumed: false });
  });
});

describe("applySkill", () => {
  it("removes the /word from the text", () => {
    expect(applySkill("/re rest", { start: 0, query: "re" })).toBe(" rest");
    expect(applySkill("a\n/re", { start: 2, query: "re" })).toBe("a\n");
  });
});

describe("rows", () => {
  it("renders name, escaped description and project tag", () => {
    const h = skillRow(sk("x", { description: "<b>&", project: true }), false, 0);
    expect(h).toContain("/x");
    expect(h).toContain("&lt;b&gt;&amp;");
    expect(h).not.toContain("<b>");
    expect(h).toContain("project");
    expect(h).toContain('role="option"');
  });
  it("marks an unavailable skill", () => {
    const h = skillRow(sk("x", { available: false, reason: 'needs "git"' }), false, 0);
    expect(h).toContain("unavailable");
    expect(h).toContain('aria-disabled="true"');
    expect(h).toContain('title="needs &quot;git&quot;"');
    expect(skillRow(sk("y"), true, 1)).not.toContain("aria-disabled");
    expect(skillRow(sk("y"), true, 1)).toContain('aria-selected="true"');
  });
  it("skillRows joins and pickable reports availability", () => {
    expect(skillRows(list, 0).match(/role="option"/g)).toHaveLength(4);
    expect(pickable(list[3])).toBe(false);
  });
});

describe("composeSend", () => {
  it("takes the chip out of the text", () => {
    expect(composeSend("review", " check this ")).toEqual({ text: "check this", skill: "review" });
    expect(composeSend(null, " hi ")).toEqual({ text: "hi" });
    expect(composeSend("bom", "")).toEqual({ text: "", skill: "bom" });
  });
});

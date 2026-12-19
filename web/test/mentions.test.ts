import { describe, expect, it } from "vitest";
import { filterMentions, mentionQuery, mergeItems, mentionChips, resolveMentions } from "../src/app/mentions";
import { renderText } from "../src/app/chat";

const outline = {
  parts: [{ ref: "R1", value: "1k" }, { ref: "R3", value: "10k" }, { ref: "C1", value: "100n" }],
  nets: [{ name: "VCC", pins: 3 }, { name: "/CLK", pins: 2 }, { name: "<b>x</b>", pins: null }],
};

describe("mention candidates", () => {
  it("lists parts by ref and nets by name when the query is empty", () => {
    const all = filterMentions(outline, "");
    expect(all.map((c) => c.name)).toEqual(["R1", "R3", "C1", "VCC", "/CLK", "<b>x</b>"]);
    expect(all[0].kind).toBe("part");
    expect(all[3].kind).toBe("net");
  });
  it("narrows case-insensitively", () => {
    expect(filterMentions(outline, "r3").map((c) => c.name)).toEqual(["R3"]);
    expect(filterMentions(outline, "vc").map((c) => c.name)).toEqual(["VCC"]);
  });
  it("offers nothing for a query that matches nothing", () => {
    expect(filterMentions(outline, "zzz")).toEqual([]);
  });
});

describe("mention query at the caret", () => {
  it("finds the @word before the caret", () => {
    expect(mentionQuery("check @r3", 9)).toEqual({ start: 6, query: "r3" });
    expect(mentionQuery("@", 1)).toEqual({ start: 0, query: "" });
  });
  it("ignores @ inside a word or after a finished word", () => {
    expect(mentionQuery("mail me@x", 9)).toBeNull();
    expect(mentionQuery("@r3 and", 7)).toBeNull();
    expect(mentionQuery("plain", 5)).toBeNull();
  });
});

describe("mention ids", () => {
  const lookup = (kind: string, name: string) =>
    (({ "part:R3": ["u3a", "u3b"], "net:VCC": ["w1", "u3a"] }) as Record<string, string[]>)[`${kind}:${name}`] ?? null;
  it("appends mention ids after the selection without duplicates", () => {
    const r = resolveMentions([{ kind: "part", name: "R3" }, { kind: "net", name: "VCC" }], ["sel", "w1"], lookup);
    expect(r.items).toEqual(["sel", "w1", "u3a", "u3b"]);
    expect(r.mentions).toEqual([{ kind: "part", name: "R3" }, { kind: "net", name: "VCC" }]);
  });
  it("drops mentions that are not in the open document", () => {
    const r = resolveMentions([{ kind: "part", name: "R9" }, { kind: "part", name: "R3" }], ["sel"], lookup);
    expect(r.mentions).toEqual([{ kind: "part", name: "R3" }]);
    expect(r.items).toEqual(["sel", "u3a", "u3b"]);
  });
  it("sends each mention once", () => {
    const r = resolveMentions([{ kind: "part", name: "R3" }, { kind: "part", name: "R3" }], [], lookup);
    expect(r.mentions).toHaveLength(1);
  });
  it("mergeItems keeps order and removes duplicates", () => {
    expect(mergeItems(["a", "b"], ["b", "c", "c"])).toEqual(["a", "b", "c"]);
  });
});

describe("mention chips in the transcript", () => {
  it("escapes names", () => {
    const html = mentionChips([{ kind: "net", name: "<b>x</b>" }]);
    expect(html).not.toContain("<b>x");
    expect(html).toContain("&lt;b&gt;x&lt;/b&gt;");
    expect(html).toContain("ch-mention");
  });
  it("is empty without mentions and leaves renderText alone", () => {
    expect(mentionChips(undefined)).toBe("");
    expect(mentionChips([])).toBe("");
    expect(renderText("a")).toBe("a");
  });
});

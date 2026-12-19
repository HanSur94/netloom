import { describe, expect, it } from "vitest";
import { effortSelect, metaModel, threadOptions } from "../src/app/chat";

describe("threadOptions", () => {
  it("offers 'default' plus the global default while the thread has no value of its own", () => {
    const o = threadOptions("opus", "default", ["opus", "sonnet"]);
    expect(o[0]).toEqual({ value: "", label: "default (opus)", selected: true });
    expect(o.filter((x) => x.selected)).toHaveLength(1);
    expect(o.map((x) => x.value)).toEqual(["", "opus", "sonnet"]);
  });
  it("selects the thread's own value", () => {
    const o = threadOptions("sonnet", "thread", ["opus", "sonnet"]);
    expect(o[0]).toEqual({ value: "", label: "default", selected: false });
    expect(o.find((x) => x.selected)?.value).toBe("sonnet");
  });
  it("keeps a thread value that is not in the list as its own option", () => {
    const o = threadOptions("gpt-x", "thread", ["opus"]);
    expect(o.map((x) => x.value)).toEqual(["", "opus", "gpt-x"]);
    expect(o.find((x) => x.selected)?.value).toBe("gpt-x");
  });
  it("names the global default also while the thread has its own value", () => {
    const o = threadOptions("deepseek/deepseek-chat", "thread", [], "openai/gpt-4o-mini");
    expect(o[0]).toEqual({ value: "", label: "default (openai/gpt-4o-mini)", selected: false });
    expect(o.find((x) => x.selected)?.value).toBe("deepseek/deepseek-chat");
  });
  it("shows plain 'default' when there is no global value", () => {
    expect(threadOptions(null, "default", [])[0]).toEqual({ value: "", label: "default", selected: true });
  });
});

describe("effortSelect", () => {
  it("is disabled with an explanation when the agent knows no effort levels", () => {
    const s = effortSelect({ effort: null, effort_source: "default", efforts: [] });
    expect(s.disabled).toBe(true);
    expect(s.title).toContain("no effort");
  });
  it("is enabled with options otherwise", () => {
    const s = effortSelect({ effort: "high", effort_source: "thread", efforts: ["low", "high"] });
    expect(s.disabled).toBe(false);
    expect(s.options.find((x) => x.selected)?.value).toBe("high");
  });
});

describe("metaModel", () => {
  it("renders the model in the meta line, nothing without one", () => {
    expect(metaModel("opus")).toContain("opus");
    expect(metaModel(undefined)).toBe("");
    expect(metaModel("")).toBe("");
  });
  it("escapes the name", () => {
    expect(metaModel("<b>")).not.toContain("<b>");
  });
});

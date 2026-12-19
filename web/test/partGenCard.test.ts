import { describe, expect, it, vi } from "vitest";
import { hydratePartGenCards, partGenCard, partGenOpening, partGenOrigin, partGenResult } from "../src/app/partGenCard";
import { toolCard } from "../src/app/chat";
import type { PartDraft, ToolCall } from "../src/api/types";

const draft: PartDraft = { part: "NE555", package: "SOIC-8", pins: [{ number: 1, name: "GND", type: "passive", page: 3 }] };
const result = { ok: true, part: "NE555", draft, draft_ref: "0123456789ab", pages: [3, 5], saved: false };

function call(over: Partial<ToolCall> = {}): ToolCall {
  return {
    id: "t1", name: "parts.generate", title: "parts.generate", family: "parts", args: { part: "NE555", source: "datasheet:NE555" },
    result, status: "done", durationMs: 1200, summary: "", paths: [], rowIds: ["r1"], ...over,
  };
}
interface Slot { innerHTML: string }
/** The parts of a card the hydration touches, without a DOM. */
function fakeRoot(id: string) {
  const slots: Record<string, Slot> = { "[data-pg-sym]": { innerHTML: "" }, "[data-pg-fp]": { innerHTML: "" } };
  const card = {
    dataset: { pg: id },
    querySelector: (sel: string) => (sel === "svg" ? (/<svg/.test(slots["[data-pg-sym]"].innerHTML + slots["[data-pg-fp]"].innerHTML) ? {} : null) : slots[sel]),
  };
  return { root: { querySelectorAll: () => [card] } as never, slots };
}

describe("partGenResult", () => {
  it("takes the draft of the call, and nothing from other tools or failed calls", () => {
    expect(partGenResult(call())?.draft).toBe(draft);
    expect(partGenResult(call({ name: "parts.generate-revise" }))?.part).toBe("NE555");
    expect(partGenResult(call({ name: "design.search-parts" }))).toBeNull();
    expect(partGenResult(call({ status: "error", result: { error: "x" } }))).toBeNull();
    expect(partGenResult(call({ result: "cut" }))).toBeNull();
    expect(partGenResult(call({ result: { ok: true, part: "X" } }))).toBeNull();
  });
});

describe("partGenOrigin", () => {
  it("names the datasheet from the arguments and the first page", () => {
    expect(partGenOrigin(partGenResult(call())!, call().args)).toEqual({ datasheet: "datasheet:NE555", page: 3 });
    expect(partGenOrigin(partGenResult(call({ result: { ...result, pages: [] } }))!, {})).toEqual({ datasheet: "NE555" });
  });
});

describe("partGenOpening", () => {
  it("opens the draft and banner origin of the call that was clicked, not another", () => {
    const other: PartDraft = { part: "LM358", pins: [] };
    const calls = [call({ id: "a" }), call({ id: "b", result: { ...result, part: "LM358", draft: other, pages: [2] }, args: { source: "datasheet:LM358" } })];
    expect(partGenOpening(calls, "a")).toEqual({ draft, origin: { datasheet: "datasheet:NE555", page: 3 } });
    expect(partGenOpening(calls, "b")).toEqual({ draft: other, origin: { datasheet: "datasheet:LM358", page: 2 } });
    expect(partGenOpening(calls, "zz")).toBeNull();
  });
});

describe("partGenCard", () => {
  it("shows the part name and a datasheet link with the page", () => {
    const html = partGenCard(call());
    expect(html).toContain("<b class=\"ch-pg-name\">NE555</b>");
    expect(html).toMatch(/<a [^>]*data-datasheet="NE555"[^>]*data-page="3"/);
    expect(html).toContain("datasheet:NE555#page=3");
  });

  it("links page 1 when the result names no page", () => {
    const html = partGenCard(call({ result: { ...result, pages: [] } }));
    expect(html).toMatch(/data-datasheet="NE555"[^>]*data-page="1"/);
    expect(html).not.toContain("#page=");
  });

  it("shows the lib_id once saved, not before", () => {
    expect(partGenCard(call())).not.toContain("data-pg-lib");
    const saved = call({ result: { ...result, saved: true, lib_id: "local:NE555" } });
    expect(partGenCard(saved)).toMatch(/data-pg-lib[^>]*>local:NE555</);
  });

  it("has the Open in Part generator action for this call and escapes the name", () => {
    const html = partGenCard(call({ id: "c9", result: { ...result, part: "<b>x</b>" } }));
    expect(html).toContain('data-pg-open="c9">Open in Part generator<');
    expect(html).not.toContain("<b>x</b>");
    expect(html).toContain("&lt;b&gt;x&lt;/b&gt;");
  });

  it("renders without preview data, and only for parts.generate calls", () => {
    expect(partGenCard(call())).toMatch(/data-pg-sym><\/span><span[^>]*data-pg-fp><\/span>/);
    expect(partGenCard(call({ name: "design.search-parts" }))).toBe("");
    expect(toolCard(call(), false)).toContain("data-pg-open");
    const other = toolCard(call({ name: "design.search-parts" }), false);
    expect(other).not.toContain("data-pg-open");
    expect(other).toContain("ch-tool-head");
  });
});

describe("hydratePartGenCards", () => {
  const view = {
    symbol: { lib_id: "x", ref: "U", value: "NE555", bbox: [0, 0, 10, 10], graphics: [], pins: [], pin_texts: [], fields: [] },
    footprint: { name: "SOIC-8", ref: "U", value: "NE555", bbox: [0, 0, 5, 4], graphics: [], pads: [] },
    errors: [], warnings: [], package: "", dims_source: "",
  };

  it("fills the symbol and footprint previews from the draft of the call", async () => {
    const { root, slots } = fakeRoot("h1");
    const preview = vi.fn(async (_draft: PartDraft) => view as never);
    await hydratePartGenCards(root, [call({ id: "h1" })], preview);
    expect(preview).toHaveBeenCalledOnce();
    expect(preview.mock.calls[0][0]).toMatchObject({ part: "NE555", package: "SOIC-8" });
    expect(slots["[data-pg-sym]"].innerHTML).toContain("<svg");
    expect(slots["[data-pg-fp]"].innerHTML).toContain("<svg");
  });

  it("leaves the previews empty without data and when the preview fails", async () => {
    const a = fakeRoot("h2");
    await hydratePartGenCards(a.root, [call({ id: "h2" })], async () => ({ ...view, symbol: null, footprint: null }) as never);
    expect(a.slots["[data-pg-sym]"].innerHTML).toBe("");
    expect(a.slots["[data-pg-fp]"].innerHTML).toBe("");
    const b = fakeRoot("h3");
    await hydratePartGenCards(b.root, [call({ id: "h3" })], async () => {
      throw new Error("down");
    });
    expect(b.slots["[data-pg-fp]"].innerHTML).toBe("");
  });
});

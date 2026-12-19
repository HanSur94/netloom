import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchPrices } from "../src/api/client";

describe("fetchPrices", () => {
  const sent: { url: string; body: unknown }[] = [];
  let answer: unknown = { ok: true, prices: {}, manual: {} };
  beforeEach(() => {
    sent.length = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      sent.push({ url, body: JSON.parse(String(init.body)) });
      return { ok: true, status: 200, json: async () => answer };
    }));
  });
  afterEach(() => vi.unstubAllGlobals());

  it("sends today's body for a codes-only call", async () => {
    await fetchPrices(["C1"]);
    await fetchPrices(["C1"], ["C1"]);
    expect(sent).toEqual([
      { url: "/api/v1/prices", body: { codes: ["C1"] } },
      { url: "/api/v1/prices", body: { codes: ["C1"], refresh: ["C1"] } },
    ]);
  });

  it("adds the MPN lines, and reads the per-source answer back typed", async () => {
    answer = {
      ok: true, prices: {}, manual: {},
      mpns: { GRM155: { lcsc: { none: true, reason: "not sold" }, digikey: { ladder: [{ qty: 1, price: 0.01 }], currency: "EUR", stock: 5 }, mouser: { none: true } } },
      lines: [{ mpn: "GRM155", lcsc: "C1525" }],
    };
    const r = await fetchPrices(["C1"], [], [{ mpn: "GRM155", lcsc: "C1525" }, { mpn: "X" }]);
    expect(sent[0].body).toEqual({ codes: ["C1"], lines: [{ mpn: "GRM155", lcsc: "C1525" }, { mpn: "X" }] });
    const dk = r.mpns!.GRM155.digikey;
    expect("none" in dk ? null : dk.currency).toBe("EUR");
    expect(r.lines![0].lcsc).toBe("C1525");
  });
});

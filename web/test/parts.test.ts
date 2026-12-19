import { afterEach, describe, expect, it, vi } from "vitest";
import { partFilterQuery, partModel } from "../src/api/client";
import { datasheetTarget, priceCell, priceLadder } from "../src/app/parts";
import type { PartRow } from "../src/api/types";

describe("part filters", () => {
  it("writes only the filters that are set", () => {
    expect(partFilterQuery()).toBe("");
    expect(partFilterQuery({ min_stock: 0, package: "  ", basic_only: false })).toBe("");
    expect(partFilterQuery({ min_stock: 1, basic_only: true })).toBe("&min_stock=1&basic_only=1");
    expect(partFilterQuery({ package: "SOT-23 5", manufacturer: "Würth & Co" })).toBe(
      "&package=SOT-23%205&manufacturer=W%C3%BCrth%20%26%20Co",
    );
  });

  it("writes the category URL-encoded and skips an empty one", () => {
    expect(partFilterQuery({ category: "Low Drop Out" })).toBe("&category=Low%20Drop%20Out");
    expect(partFilterQuery({ category: "   " })).toBe("");
    expect(partFilterQuery({ category: "" })).toBe("");
    expect(partFilterQuery({ min_stock: 1, category: "A&B" })).toBe("&min_stock=1&category=A%26B");
  });
});

describe("price ladder", () => {
  it("lists the price breaks, one per line", () => {
    expect(priceLadder([{ qty: 1, usd: 0.0123 }, { qty: 100, usd: 0.009 }, { qty: 5000, usd: 1.5 }])).toBe(
      "1+  $0.0123\n100+  $0.0090\n5000+  $1.50",
    );
    expect(priceLadder(undefined)).toBe("");
    expect(priceLadder([{ qty: null, usd: 1 }])).toBe("");
  });

  it("puts the ladder on the price, or asks the detail call for it", () => {
    const row = { source: "jlcpcb", lcsc: "C25804", prices: [{ qty: 1, usd: 0.01 }] } as unknown as PartRow;
    expect(priceCell(row, "$0.0100")).toBe('<span class="pd-price" title="1+  $0.0100">$0.0100</span>');
    const bare = { source: "lcsc", lcsc: "C<1>" } as unknown as PartRow;
    expect(priceCell(bare, "$1.00")).toBe('<span class="pd-price" data-ladder="C&lt;1&gt;">$1.00</span>');
    expect(priceCell({ source: "digikey" } as PartRow, "€2.00")).toBe("<span>€2.00</span>");
    expect(priceCell(bare, "")).toBe("<span></span>");
  });
});

describe("datasheet target", () => {
  it("keys on the LCSC code, else the MPN, else the symbol, else the URL", () => {
    const url = "https://example.invalid/ds.pdf";
    expect(datasheetTarget({ source: "jlcpcb", lcsc: "C7593", mpn: "NE555", datasheet: url } as PartRow)).toEqual({ part: "C7593", label: "NE555", url });
    expect(datasheetTarget({ source: "digikey", mpn: "LM358", datasheet: url } as PartRow)).toEqual({ part: "LM358", label: "LM358", url });
    expect(datasheetTarget({ source: "kicad", lib_id: "Device:R", name: "R", datasheet: url } as PartRow)).toEqual({ part: "R", label: "R", url });
    expect(datasheetTarget({ source: "kicad", lib_id: "Device:R", datasheet: url } as PartRow)).toEqual({ part: "Device:R", label: "Device:R", url });
    expect(datasheetTarget({ source: "digikey", datasheet: url } as PartRow)).toEqual({ part: url, label: url, url });
  });
});

describe("part model fetch", () => {
  afterEach(() => vi.unstubAllGlobals());
  const answer = (status: number, body = "") => {
    const f = vi.fn(async (_url: string) => new Response(body, { status }));
    vi.stubGlobal("fetch", f);
    return f;
  };

  it("asks by LCSC code or by footprint id and returns the WRL text", async () => {
    const f = answer(200, "#VRML V2.0 utf8");
    expect(await partModel({ lcsc: "C7593" })).toBe("#VRML V2.0 utf8");
    expect(await partModel({ fp: "Package_SO:SOIC-8" })).toBe("#VRML V2.0 utf8");
    expect(f.mock.calls.map((c) => c[0])).toEqual(["/api/v1/parts/model?lcsc=C7593", "/api/v1/parts/model?fp=Package_SO%3ASOIC-8"]);
  });

  it("answers null for 404 (no model), and throws for other failures", async () => {
    answer(404, "{}");
    expect(await partModel({ lcsc: "C1" })).toBeNull();
    answer(500);
    await expect(partModel({ lcsc: "C1" })).rejects.toThrow("http 500");
  });
});

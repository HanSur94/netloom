import { describe, expect, it } from "vitest";
import { bomCsv, bomLines } from "../src/app/bom";

const sym = (ref: string, value: string, fp: string, extra: Record<string, unknown> = {}) =>
  ({ ref, value, power: false, in_bom: true, dnp: false, fields: [{ name: "Footprint", text: fp }], ...extra }) as never;

describe("bill of materials", () => {
  const doc = {
    symbols: [
      sym("R10", "1k", "Resistor_SMD:R_0805_2012Metric"),
      sym("R2", "1k", "Resistor_SMD:R_0805_2012Metric"),
      sym("R3", "1k", "Resistor_SMD:R_0603_1608Metric"),
      sym("U1", "LM358", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"),
      sym("U1", "LM358", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", { unit: 2 }),
      sym("C1", "100n", "Capacitor_SMD:C_0805_2012Metric", { dnp: true }),
      sym("TP1", "TP", "", { in_bom: false }),
      sym("#PWR01", "GND", "", { power: true }),
    ],
  };

  it("groups by value and footprint, counts a multi-unit part once, sorts refs naturally", () => {
    const lines = bomLines(doc);
    expect(lines.map((l) => [l.refs.join(" "), l.qty, l.dnp])).toEqual([
      ["R2 R10", 2, false],
      ["R3", 1, false],
      ["U1", 1, false],
      ["C1", 1, true], // do-not-populate lines come last
    ]);
  });

  it("writes CSV with a header and quotes cells that need it", () => {
    const csv = bomCsv([{ refs: ["R1"], value: '4k7, 1%', footprint: "R_0805", qty: 1, dnp: false }]);
    expect(csv).toBe('Refs,Value,Footprint,Qty,DNP\nR1,"4k7, 1%",R_0805,1,\n');
  });
});

import { alternativeProblem, alternativesPrompt, answerOf, boardCost, boardsOf, costLine, lcscCsv, lineKey, money, rungFor } from "../src/app/bom";
import type { BomLine } from "../src/app/bom";

describe("bill of materials: codes, costing, export", () => {
  const part = (uuid: string, ref: string, value: string, fp: string, fields: [string, string][] = [], extra: Record<string, unknown> = {}) =>
    ({ uuid, ref, value, power: false, in_bom: true, dnp: false, fields: [{ name: "Footprint", text: fp }, ...fields.map(([name, text]) => ({ name, text }))], ...extra }) as never;
  const doc = {
    symbols: [
      part("u-r10", "R10", "1k", "R:R_0805", [["lcsc", "C999"]]),
      part("u-r2", "R2", "1k", "R:R_0805", [["LCSC Part", ""]]),
      part("u-r1", "R1", "1k", "R:R_0805", [["JLCPCB Part", "C21190"]]),
      part("u-u1a", "U1", "LM358", "P:SOIC-8", [["LCSC", "C7950"]]),
      part("u-u1b", "U1", "LM358", "P:SOIC-8", [], { unit: 2 }),
      part("u-c1", "C1", "100n", "C:C_0805"),
      part("u-c9", "C9", "100n", "C:C_0805", [["LCSC Part", "C49678"]], { dnp: true }),
    ],
  };
  const lines = bomLines(doc);
  const by = (ref: string) => lines.find((l) => l.refs.includes(ref))!;
  const ladder = [{ qty: 10, usd: 0.2 }, { qty: 1, usd: 0.25 }, { qty: 100, usd: 0.15 }];

  it("reads the LCSC code of a line from its symbols, the first non-empty one in reference order", () => {
    expect(by("R1").refs).toEqual(["R1", "R2", "R10"]);
    expect(by("R1").lcsc).toBe("C21190"); // R1 before R10, R2 has none
    expect(by("U1").lcsc).toBe("C7950");
    expect(by("C1").lcsc).toBe("");
    expect(by("C9").lcsc).toBe("C49678");
  });

  it("knows every symbol of a line, all units of a multi-unit part included", () => {
    expect(by("U1").symbols).toEqual(["u-u1a", "u-u1b"]);
    expect(by("U1").qty).toBe(1);
    expect(by("R1").symbols.sort()).toEqual(["u-r1", "u-r10", "u-r2"]);
  });

  it("picks the largest rung not above the quantity, else the lowest rung, flagged", () => {
    expect(rungFor(ladder, 1)).toEqual({ usd: 0.25, lowest: false });
    expect(rungFor(ladder, 10)).toEqual({ usd: 0.2, lowest: false });
    expect(rungFor(ladder, 99)).toEqual({ usd: 0.2, lowest: false });
    expect(rungFor(ladder, 5000)).toEqual({ usd: 0.15, lowest: false });
    expect(rungFor([{ qty: 100, usd: 0.004 }, { qty: 500, usd: 0.003 }], 30)).toEqual({ usd: 0.004, lowest: true });
    expect(rungFor([], 10)).toBeNull();
    expect(rungFor(undefined, 10)).toBeNull();
  });

  it("costs a line: manual wins, the rung follows boards x parts, the total is per board", () => {
    const r = by("R1"); // 3 per board
    expect(costLine(r, 1, ladder)).toEqual({ unit: 0.25, total: 0.75, source: "catalog", lowestRung: false });
    expect(costLine(r, 10, ladder)).toMatchObject({ unit: 0.2, source: "catalog" }); // 30 parts
    expect(costLine(r, 40, ladder)).toMatchObject({ unit: 0.15 }); // 120 parts
    expect(costLine(r, 10, ladder, 0.1)).toEqual({ unit: 0.1, total: 0.30000000000000004, source: "manual", lowestRung: false });
    expect(costLine(r, 10, undefined)).toEqual({ unit: null, total: null, source: "none", lowestRung: false });
    expect(costLine(r, 10, ladder, 0)).toMatchObject({ unit: 0, total: 0, source: "manual" });
  });

  it("totals the fitted lines and counts the ones without a price", () => {
    const costs = lines.map((l) => costLine(l, 10, l.refs[0] === "C1" ? undefined : ladder));
    const total = boardCost(lines, costs);
    expect(total.unpriced).toBe(1); // C1; the DNP line C9 is not counted either way
    expect(total.total).toBeCloseTo(0.2 * 3 + 0.2 * 1, 9);
    expect(boardCost(lines, lines.map((l) => costLine(l, 10, ladder))).unpriced).toBe(0);
  });

  it("keys a manual price by LCSC code, else by value and footprint, never shared", () => {
    expect(lineKey(by("R1"))).toBe("C21190");
    expect(lineKey(by("C1"))).toBe('["100n","C:C_0805"]');
    expect(lineKey({ lcsc: "", value: "100n", footprint: "C:C_0603" })).not.toBe(lineKey(by("C1")));
    expect(lineKey({ lcsc: "", value: "a", footprint: "b,c" })).not.toBe(lineKey({ lcsc: "", value: "a,b", footprint: "c" }));
  });

  it("writes the combined CSV: today's five columns first, then code, prices and source", () => {
    const costs = lines.map((l) => costLine(l, 10, l.lcsc ? ladder : undefined, l.refs[0] === "U1" ? 1.5 : undefined));
    const out = bomCsv(lines, costs).split("\n");
    expect(out[0]).toBe("Refs,Value,Footprint,Qty,DNP,LCSC,Unit price,Line total,Price source");
    expect(out).toContain("C1,100n,C:C_0805,1,,,,,");
    expect(out).toContain("R1 R2 R10,1k,R:R_0805,3,,C21190,0.2,0.6,catalog");
    expect(out).toContain("U1,LM358,P:SOIC-8,1,,C7950,1.50,1.50,manual");
    expect(out).toContain("C9,100n,C:C_0805,1,DNP,C49678,0.2,0.2,catalog");
    expect(out).toHaveLength(lines.length + 2);
  });

  it("writes the LCSC / JLCPCB CSV without DNP lines, refs in one quoted cell, footprint without its library", () => {
    expect(lcscCsv(lines)).toBe('Comment,Designator,Footprint,LCSC Part #\n100n,C1,C_0805,\n1k,"R1,R2,R10",R_0805,C21190\nLM358,U1,SOIC-8,C7950\n');
  });

  it("formats money and reads the board count, falling back on bad input", () => {
    expect(money(null)).toBe("");
    expect(money(0.0042)).toBe("0.0042");
    expect(money(12.345)).toBe("12.35");
    expect([boardsOf("10"), boardsOf(""), boardsOf("0"), boardsOf("abc"), boardsOf("2.9"), boardsOf("-3")]).toEqual([10, 10, 10, 10, 2, 10]);
  });

  it("builds the alternatives prompt from the line", () => {
    const text = alternativesPrompt(by("R1"));
    expect(text).toContain("R1, R2, R10 (3 per board)");
    expect(text).toContain("Value: 1k");
    expect(text).toContain("Footprint: R:R_0805");
    expect(text).toContain("LCSC code: C21190");
    expect(text).toContain("parts search");
    expect(alternativesPrompt(by("C1"))).toContain("LCSC code: none");
    expect(alternativesPrompt({ ...by("C1"), footprint: "" } as BomLine)).toContain("Footprint: none assigned");
  });

  it("takes the agent's answer to its own message without the tool narration", () => {
    const rows = [
      { id: "m1", ts: "", role: "user", text: "find alternatives" },
      { id: "m1", ts: "", role: "agent", text: "→ design.search-parts {\"query\":\"1k 0805\"}" },
      { id: "m1", ts: "", role: "agent", text: "  {\"ok\": true}" },
      { id: "m1", ts: "", role: "agent", text: "Take **C21190**." },
      { id: "m0", ts: "", role: "agent", text: "an older answer" },
      { id: "m1", ts: "", role: "agent", text: "rewound", status: "superseded" as const },
    ];
    expect(answerOf(rows, "m1")).toBe("Take **C21190**.");
    expect(answerOf(rows, "m9")).toBe("");
  });

  it("refuses an empty or unchanged alternative with the reason", () => {
    const l = by("R1");
    expect(alternativeProblem(l, "  ", "R:R_0805")).toBe("the value cannot be empty");
    expect(alternativeProblem(l, "1k", " R:R_0805 ")).toBe("value and footprint are what the line already has");
    expect(alternativeProblem(l, "1k2", "R:R_0805")).toBeNull();
    expect(alternativeProblem(l, "1k", "R:R_0603")).toBeNull();
  });
});

import { shortDate } from "../src/app/nav";

describe("snapshot dates", () => {
  it("shows today's snapshots by time and older ones by day", () => {
    const now = new Date(2026, 10, 20, 12, 0, 0);
    expect(shortDate("2026-11-20 10:31:05 +0100", now)).toBe("today 10:31");
    expect(shortDate("2026-11-03 09:05:00 +0100", now)).toBe("3 Nov 09:05");
    expect(shortDate("not a date", now)).toBe("not a date");
  });
});

import { cheapestInStock, sourceCosts, sourceRowsHtml } from "../src/app/bom";
import type { SourcePrice } from "../src/api/types";

describe("bill of materials: prices per distributor", () => {
  const part = (ref: string, fields: [string, string][]) =>
    ({ uuid: `u-${ref}`, ref, value: "100n", power: false, in_bom: true, dnp: false, fields: [{ name: "Footprint", text: "C:C_0402" }, ...fields.map(([name, text]) => ({ name, text }))] }) as never;
  const priced = (price: number, stock: number | undefined, currency: string, qty = 1): SourcePrice =>
    ({ ladder: [{ qty, price }], stock, currency, fetched: "2026-12-01T10:00:00Z" }) as SourcePrice;
  const none: SourcePrice = { none: true, reason: "not sold here" };
  const line = (qty = 2, lcsc = "C1525"): BomLine => ({ refs: ["C1"], value: "100n", footprint: "C:C_0402", qty, dnp: false, lcsc, mpn: "GRM155", symbols: [] });
  const all = { lcsc: priced(0.02, 100, "USD"), digikey: priced(0.01, 500, "EUR"), mouser: priced(0.015, 900, "USD") };

  it("reads the MPN of a line: the first non-empty one in reference order, else empty", () => {
    const l = bomLines({ symbols: [part("C2", [["MPN", "B-MPN"]]), part("C1", [["Manufacturer Part Number", "A-MPN"]])] });
    expect(l[0].mpn).toBe("A-MPN");
    expect(bomLines({ symbols: [part("C1", [["mpn", "  "]])] })[0].mpn).toBe("");
  });

  it("gives one price per source in the order LCSC, DigiKey, Mouser at the quantity bought", () => {
    const s = sourceCosts(line(), 10, all)!;
    expect(s.map((x) => x.source)).toEqual(["lcsc", "digikey", "mouser"]);
    expect(s[1]).toMatchObject({ unit: 0.01, total: 0.02, currency: "EUR", stock: 500 });
    expect(sourceCosts(line(), 10, undefined)).toBeNull();
  });

  it("marks exactly one cheapest in-stock source and renders three prices", () => {
    const s = sourceCosts(line(), 10, all)!;
    expect(s.filter((x) => x.cheapest).map((x) => x.source)).toEqual(["mouser"]); // DigiKey is EUR: not compared with USD
    const html = sourceRowsHtml(line(), s);
    expect(html.match(/<tr class="bom-src/g)).toHaveLength(3);
    expect(html.match(/cheapest in stock/g)).toHaveLength(1);
    expect(html).toContain("0.01 EUR");
    expect(html).toContain("500 in stock");
  });

  it("skips stock 0, unknown stock, no currency and no price; ties go to the first source", () => {
    const pick = (x: Record<string, SourcePrice>) => cheapestInStock(sourceCosts(line(), 1, x as never)!);
    expect(pick({ lcsc: priced(0.01, 0, "USD"), digikey: priced(0.5, 3, "USD"), mouser: none })).toBe(1);
    expect(pick({ lcsc: priced(0.01, undefined, "USD"), digikey: none, mouser: priced(0.9, 1, "USD") })).toBe(2);
    expect(pick({ lcsc: priced(0.01, 5, ""), digikey: none, mouser: none })).toBe(-1);
    expect(pick({ lcsc: priced(0.01, 0, "USD"), digikey: none, mouser: none })).toBe(-1);
    expect(pick({ lcsc: priced(0.02, 5, "USD"), digikey: priced(0.02, 5, "USD"), mouser: priced(0.02, 5, "USD") })).toBe(0);
  });

  it("compares only one currency and never converts", () => {
    // LCSC (first eligible) is USD, so the cheaper EUR price cannot win
    expect(cheapestInStock(sourceCosts(line(), 1, { lcsc: priced(9, 5, "USD"), digikey: priced(0.001, 5, "EUR"), mouser: priced(8, 5, "USD") } as never)!)).toBe(2);
    expect(sourceCosts(line(), 1, all)!.map((x) => x.currency)).toEqual(["USD", "EUR", "USD"]);
  });

  it("lets a manual price override every source, with no mark", () => {
    const s = sourceCosts(line(), 10, all, undefined, 0.5)!;
    expect(s.every((x) => x.unit === 0.5 && x.total === 1 && !x.cheapest)).toBe(true);
    expect(sourceRowsHtml(line(), s)).not.toContain("cheapest in stock");
    expect(sourceRowsHtml(line(), s)).toContain("manual");
  });

  it("falls back on the per-code LCSC ladder with unknown stock, which cannot win", () => {
    const s = sourceCosts(line(), 1, { lcsc: none, digikey: none, mouser: none } as never, { ladder: [{ qty: 1, usd: 0.03 }], fetched: 1 } as never)!;
    expect(s[0]).toMatchObject({ unit: 0.03, currency: "USD", stock: null, cheapest: false });
  });

  it("totals each distributor in its own currency over fitted lines, keeping today's total", () => {
    const ls = [line(), { ...line(), dnp: true }];
    const costs = ls.map((l) => costLine(l, 10, [{ qty: 1, usd: 0.04 }]));
    const per = ls.map((l) => sourceCosts(l, 10, all));
    const t = boardCost(ls, costs, per);
    expect(t.total).toBeCloseTo(0.08, 9);
    expect(t.unpriced).toBe(0);
    expect(t.sources!.digikey).toMatchObject({ currency: "EUR", unpriced: 0 });
    expect(t.sources!.digikey!.total).toBeCloseTo(0.02, 9);
    expect(t.sources!.mouser!.currency).toBe("USD");
    expect(boardCost(ls, costs).sources).toBeUndefined();
  });

  it("counts every fitted line toward each source: priced or unpriced", () => {
    const mk = (n: string, lcsc: string, mpn: string): BomLine => ({ ...line(1, lcsc), refs: [n], mpn });
    const ls = [mk("C1", "C1", "A"), mk("C2", "C2", ""), mk("C3", "", "")];
    const ladder = [{ qty: 1, usd: 0.04 }];
    const costs = ls.map((l) => costLine(l, 1, ladder));
    const dk = { lcsc: none, digikey: priced(0.01, 5, "EUR"), mouser: none } as never;
    const per = [sourceCosts(ls[0], 1, dk, { ladder, fetched: 1 } as never), null, null];
    const t = boardCost(ls, costs, per);
    expect(t.sources!.digikey).toMatchObject({ currency: "EUR", unpriced: 2 });
    expect(t.sources!.digikey!.total).toBeCloseTo(0.01, 9);
    expect(t.sources!.lcsc).toMatchObject({ currency: "USD", unpriced: 0 }); // the per-code ladder prices all three
    expect(t.sources!.lcsc!.total).toBeCloseTo(0.12, 9);
    expect(t.sources!.mouser).toBeUndefined();
  });

  it("keeps a source's currency whatever the line order; USD-only lines are unpriced there", () => {
    const man = { ...line(1), refs: ["C1"] };
    const dkl = { ...line(1), refs: ["C2"] };
    const dk = { lcsc: none, digikey: priced(0.01, 5, "EUR"), mouser: none } as never;
    for (const ls of [[man, dkl], [dkl, man]]) {
      const manual = (l: BomLine) => (l === man ? 0.5 : undefined);
      const costs = ls.map((l) => costLine(l, 1, undefined, manual(l)));
      const per = ls.map((l) => sourceCosts(l, 1, dk, undefined, manual(l)));
      const t = boardCost(ls, costs, per);
      expect(t.sources!.digikey).toMatchObject({ currency: "EUR", unpriced: 1 });
      expect(t.sources!.digikey!.total).toBeCloseTo(0.01, 9);
    }
  });

  it("does not let the USD per-code fallback flip a CNY LCSC total", () => {
    const a = { ...line(1), refs: ["C1"] };
    const b = { ...line(1), refs: ["C2"], lcsc: "C9" };
    const ladder = [{ qty: 1, usd: 0.04 }];
    const own = { lcsc: priced(0.3, 5, "CNY"), digikey: none, mouser: none } as never;
    const fall = { lcsc: none, digikey: none, mouser: none } as never;
    for (const order of [[a, b], [b, a]]) {
      const per = order.map((l) => sourceCosts(l, 1, l === a ? own : fall, { ladder, fetched: 1 } as never));
      const t = boardCost(order, order.map((l) => costLine(l, 1, ladder)), per);
      expect(t.sources!.lcsc).toMatchObject({ currency: "CNY", unpriced: 1 });
      expect(t.sources!.lcsc!.total).toBeCloseTo(0.3, 9);
    }
  });

  it("adds Distributor and Currency columns, one row per source, only with per-source prices", () => {
    const l = line();
    const costs = [costLine(l, 10, [{ qty: 1, usd: 0.04 }])];
    const out = bomCsv([l], costs, [sourceCosts(l, 10, all)]).split("\n");
    expect(out[0]).toBe("Refs,Value,Footprint,Qty,DNP,LCSC,Unit price,Line total,Price source,Distributor,Currency");
    expect(out).toHaveLength(5);
    expect(out[2]).toBe("C1,100n,C:C_0402,2,,C1525,0.01,0.02,catalog,DigiKey,EUR");
    expect(bomCsv([l], costs, [null]).split("\n")[0]).toBe("Refs,Value,Footprint,Qty,DNP,LCSC,Unit price,Line total,Price source");
  });
});

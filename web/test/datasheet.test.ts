import { describe, expect, it } from "vitest";
import {
  ZOOM_MAX, ZOOM_MIN, clampPage, datasheetFromActivity, datasheetRef, factsHtml, originalUrl, outlineHtml, parseDatasheetRef, stepMatch, tabStripHtml, zoomStep,
} from "../src/app/datasheet";
import type { DatasheetInfo } from "../src/api/types";

const info: DatasheetInfo = {
  mpn: "NE555DR", lcsc: "C7593", file: ".netloom/datasheets/NE555DR.pdf", pages: 24,
  outline: [{ title: "Features", page: 1, level: 0 }, { title: "<Timing>", page: 9, level: 1 }],
  facts: { mpn: "NE555DR", manufacturer: "TI <b>", lcsc: "C7593", package: "SOIC-8", description: "timer", attributes: [{ name: "Supply", value: "4.5 V ~ 16 V" }], source: "" },
};

describe("datasheet references", () => {
  it("parses part and page, page 1 when missing", () => {
    expect(parseDatasheetRef("datasheet:NE555DR#page=7")).toEqual({ part: "NE555DR", page: 7 });
    expect(parseDatasheetRef("datasheet:LM317")).toEqual({ part: "LM317", page: 1 });
    expect(parseDatasheetRef("datasheet:NE555DR#page=0")).toEqual({ part: "NE555DR", page: 1 });
  });

  it("round-trips an mpn with special characters", () => {
    const part = "TPS7A47-Q1.5+/A#x";
    expect(parseDatasheetRef(datasheetRef(part, 3))).toEqual({ part, page: 3 });
  });

  it("refuses other schemes, markup and junk", () => {
    for (const bad of ["http://x/y.pdf", "datasheet:", "datasheet: NE555", "datasheet:%3Cb%3E", "datasheet:a%22b", "datasheet:%ZZ", "javascript:alert(1)", "datasheet:NE555#page=x"]) {
      expect(parseDatasheetRef(bad)).toBeNull();
    }
  });
});

describe("page, zoom and match stepping", () => {
  it("clamps the page into the document", () => {
    expect(clampPage(7, 24)).toBe(7);
    expect(clampPage(undefined, 24)).toBe(1);
    expect(clampPage("abc", 24)).toBe(1);
    expect(clampPage("12", 24)).toBe(12);
    expect(clampPage(99, 24)).toBe(24);
    expect(clampPage(-3, 24)).toBe(1);
    expect(clampPage(3, 0)).toBe(1);
  });

  it("steps the zoom within fixed bounds", () => {
    expect(zoomStep(100, 1)).toBe(125);
    expect(zoomStep(100, -1)).toBe(80);
    expect(zoomStep(ZOOM_MAX, 1)).toBe(ZOOM_MAX);
    expect(zoomStep(ZOOM_MIN, -1)).toBe(ZOOM_MIN);
    expect(zoomStep(9999, -1)).toBe(300);
    expect(zoomStep(1, 1)).toBe(67);
  });

  it("walks the matches and wraps around", () => {
    expect(stepMatch(-1, 3, 1)).toBe(0);
    expect(stepMatch(-1, 3, -1)).toBe(2);
    expect(stepMatch(2, 3, 1)).toBe(0);
    expect(stepMatch(0, 3, -1)).toBe(2);
    expect(stepMatch(0, 0, 1)).toBe(-1);
  });
});

describe("agent-driven opening", () => {
  it("opens only for an explicit show request", () => {
    expect(datasheetFromActivity({ tool: "parts.show-datasheet", datasheet: { part: "NE555DR", page: 7 } })).toEqual({ part: "NE555DR", page: 7 });
    expect(datasheetFromActivity({ tool: "parts.show-datasheet", datasheet: { part: "NE555DR" } })).toEqual({ part: "NE555DR", page: 1 });
    expect(datasheetFromActivity({ tool: "parts.datasheet", datasheet: { part: "NE555DR", page: 7 } })).toBeNull();
    expect(datasheetFromActivity({ tool: "doc.read" })).toBeNull();
    expect(datasheetFromActivity({ tool: "model.sch.add-wire" })).toBeNull();
    expect(datasheetFromActivity({ tool: "parts.show-datasheet", idle: true, datasheet: { part: "NE555DR", page: 7 } })).toBeNull();
    expect(datasheetFromActivity({ tool: "parts.show-datasheet", datasheet: { part: 5 } })).toBeNull();
  });
});

describe("side panel", () => {
  it("shows the facts escaped with the current page", () => {
    const html = factsHtml(info, 7);
    expect(html).toContain("page 7 / 24");
    expect(html).toContain("TI &lt;b&gt;");
    expect(html).toContain("<dt>Supply</dt><dd>4.5 V ~ 16 V</dd>");
    expect(html).not.toContain("<b>");
  });

  it("lists the outline with pages, or says there is none", () => {
    const html = outlineHtml(info);
    expect(html).toContain('data-page="9"');
    expect(html).toContain("&lt;Timing&gt;");
    expect(outlineHtml({ ...info, outline: [] })).toContain("no outline");
  });
});

describe("tabs", () => {
  const tab = (part: string, label: string, used: number) => ({ part, label, page: 1, used });

  it("draws one escaped tab per part with a close button, the active one marked", () => {
    const html = tabStripHtml({ tabs: [tab("NE555DR", "NE555DR", 1), tab("A<i>", "x <b>", 2)], active: "NE555DR" });
    expect(html.match(/class="ds-tab( on)?"/g)).toHaveLength(2);
    expect(html).toContain('class="ds-tab on"');
    expect(html).toContain("x &lt;b&gt;");
    expect(html).not.toContain("<b>");
    expect(html).toContain('data-tabx="NE555DR"');
    expect(tabStripHtml({ tabs: [], active: null })).toBe("");
  });

  it("links the original only for an http(s) address, the caller's before the datasheet's", () => {
    expect(originalUrl("https://a.example/x.pdf", "https://b.example/y.pdf")).toBe("https://a.example/x.pdf");
    expect(originalUrl(undefined, "https://b.example/y.pdf")).toBe("https://b.example/y.pdf");
    expect(originalUrl(undefined, "")).toBe("");
    expect(originalUrl("javascript:alert(1)", undefined)).toBe("");
    expect(originalUrl("javascript:alert(1)", "http://b.example/")).toBe("http://b.example/");
  });
});

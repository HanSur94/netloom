import { describe, expect, it, vi } from "vitest";
import { ReviewPanel, groupFindings, reviewHtml } from "../src/app/review";
import type { ReviewFinding, ReviewResult } from "../src/api/types";

const finding = (ref: string, extra: Partial<ReviewFinding> = {}): ReviewFinding => ({
  id: `id-${ref}-${extra.text ?? ""}`, check: "decoupling", source: "check", ref, severity: "warning", text: `issue on ${ref}`,
  fix_prompt: `fix ${ref}`, datasheet_checked: false, items: ["u1"], net: null, dismissed: false, ...extra,
});
const result = (findings: ReviewFinding[], extra: Partial<ReviewResult> = {}): ReviewResult => ({
  file: "a.kicad_sch", findings, errors: [], llm: "ok", dismissed: findings.filter((f) => f.dismissed).length, ...extra,
});

describe("review panel", () => {
  it("groups per ref in natural order", () => {
    const groups = groupFindings([finding("U10"), finding("R2"), finding("U2"), finding("R2", { text: "second" }), finding("/CTRL")]);
    expect(groups.map(([ref, list]) => `${ref}:${list.length}`)).toEqual(["/CTRL:1", "R2:2", "U2:1", "U10:1"]);
  });

  it("renders severity, text, datasheet state and the three actions, escaped", () => {
    const html = reviewHtml(result([finding("U1", { severity: "error", text: "pin <4> floats", source: "llm", datasheet_checked: true })]));
    expect(html).toContain("pin &lt;4&gt; floats");
    expect(html).not.toContain("<4>");
    expect(html).toContain("checked against the datasheet");
    expect(html).toContain("AI review");
    for (const act of ["fix", "discuss", "dismiss"]) expect(html).toContain(`data-review="${act}"`);
    expect(html).toContain('class="ck-head bad"');
    expect(html).toContain("1 finding,");
  });

  it("shows model errors in their own section, never as findings", () => {
    const html = reviewHtml(result([], { errors: [{ ref: "U1", reason: "the answer is not JSON <x>" }] }));
    expect(html).toContain("rv-errors");
    expect(html).toContain("U1: the answer is not JSON &lt;x&gt;");
    expect(html).not.toContain("rv-row");
    expect(html).toContain("clean — no findings");
  });

  it("reads as clean when empty and names a skipped AI pass", () => {
    expect(reviewHtml(result([]))).toContain("clean — no findings");
    expect(reviewHtml(result([], { llm: "skipped" }))).toContain("Rule checks only");
  });

  it("hides dismissed findings, counts them and can show them with Restore", () => {
    const res = result([finding("R1"), finding("R2", { dismissed: true })]);
    const hidden = reviewHtml(res);
    expect(hidden).toContain("1 dismissed");
    expect(hidden).not.toContain("issue on R2");
    const shown = reviewHtml(res, true);
    expect(shown).toContain("issue on R2");
    expect(shown).toContain('data-review="restore"');
  });

  describe("datasheet page link", () => {
    const cited = (extra: Partial<ReviewFinding> = {}) => finding("U1", { source: "llm", datasheet_checked: true, datasheet: "NE555", page: 2, ...extra });

    it("links the cited page to the datasheet viewer", () => {
      const html = reviewHtml(result([cited()]));
      expect(html).toMatch(/<a class="link ds-link"[^>]*data-datasheet="NE555" data-page="2"[^>]*>checked against the datasheet, page 2<\/a>/);
      expect(html).toContain('data-ref="datasheet:NE555#page=2"');
      expect(html).toContain("AI review, <a");
    });

    it("escapes the part name", () => {
      const html = reviewHtml(result([cited({ datasheet: 'A"<b>' })]));
      expect(html).toContain('data-datasheet="A&quot;&lt;b&gt;"');
      expect(html).not.toContain('A"<b>');
    });

    it("keeps the plain text without datasheet, page or check", () => {
      for (const extra of [{ page: null }, { datasheet: null }, { page: 0 }, { page: 1.5 }, { datasheet_checked: false }]) {
        const html = reviewHtml(result([cited(extra as Partial<ReviewFinding>)]));
        expect(html).not.toContain("ds-link");
        expect(html).toContain("datasheet_checked" in extra ? "datasheet not checked" : "checked against the datasheet</div>");
      }
      expect(reviewHtml(result([finding("R1")]))).not.toContain("ds-link");
    });

    it("opens the viewer on click without focusing or acting", () => {
      const host = { file: () => "a", focus: vi.fn(), ask: vi.fn(), toast: vi.fn(), datasheet: vi.fn() };
      vi.stubGlobal("CustomEvent", class { constructor(public type: string, public init?: unknown) {} });
      const handlers: Record<string, (e: unknown) => void> = {};
      const el = { hidden: true, innerHTML: "", addEventListener: (t: string, h: (e: unknown) => void) => (handlers[t] = h), dispatchEvent: () => true };
      const panel = new ReviewPanel(el as unknown as HTMLElement, host);
      (panel as unknown as { result: ReviewResult }).result = result([cited()]);
      (panel as unknown as { render(): void }).render();
      const link = { dataset: { datasheet: "NE555", page: "2" } };
      const preventDefault = vi.fn();
      handlers.click({ preventDefault, target: { closest: (sel: string) => (sel === "a.ds-link" ? link : sel === ".rv-row" ? { dataset: { id: "x" } } : null) } });
      expect(preventDefault).toHaveBeenCalled();
      vi.unstubAllGlobals();
      expect(host.datasheet).toHaveBeenCalledWith("NE555", 2);
      expect(host.focus).not.toHaveBeenCalled();
      expect(host.ask).not.toHaveBeenCalled();
    });
  });
});

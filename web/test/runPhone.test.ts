import { describe, expect, it } from "vitest";
import { type PhoneModel, fullAppUrl, phoneHtml } from "../src/app/runPhone";
import { gateInitial } from "../src/app/chat";
import type { ChatGate } from "../src/api/types";

const STAGES = ["Requirements", "Parts", "Schematic", "Layout", "Routing", "Checks", "Board"];
const run = (at: number, status: "running" | "waiting" | "done" | "aborted" = "waiting") => ({
  id: "r", prompt: "", status, channel: "main", stage: at, stalled: false,
  stages: STAGES.map((title, i) => ({ id: title, title, attempts: 1, detail: "", status: (i < at ? "approved" : i === at ? (status === "waiting" ? "passed" : "running") : "pending") as "approved" | "passed" | "running" | "pending" })),
});
const board: ChatGate = { id: "g1", kind: "board_run", stage: "Board run: Schematic", question: "Approve it?", choices: ["approve", "revise", "abort"], answered: false };
const agent: ChatGate = { id: "q1", kind: "agent_question", stage: null, question: "q", asked: "Which?", choices: [], answered: false, options: [{ id: "a", label: "A" }, { id: "b", label: "B", why: "faster" }], recommended: "b" };
const model = (st: Record<string, unknown> | null, over: Partial<PhoneModel> = {}): PhoneModel =>
  ({ st: st as PhoneModel["st"], error: "", ui: null, busy: false, hint: "", fullApp: "/", ...over });

describe("fullAppUrl", () => {
  it("drops view=run and keeps the other parameters", () => {
    expect(fullAppUrl("http://h/?view=run&file=a.kicad_sch")).toBe("/?file=a.kicad_sch");
    expect(fullAppUrl("http://h/?view=run")).toBe("/");
  });
});

describe("phoneHtml", () => {
  it("a board-run gate: question, comment field after it, Approve first, Abort last, no strip abort", () => {
    const html = phoneHtml(model({ run: run(2), gate: board }, { ui: gateInitial(board) }));
    expect(html).toContain("Board run: Schematic");
    expect(html.indexOf("Approve it?")).toBeLessThan(html.indexOf("rp-note"));
    expect(html.indexOf("rp-note")).toBeLessThan(html.indexOf('data-choice="approve"'));
    expect(html.indexOf('data-choice="approve"')).toBeLessThan(html.indexOf('data-choice="revise"'));
    expect(html.indexOf('data-choice="revise"')).toBeLessThan(html.indexOf('data-choice="abort"'));
    expect(html).toContain('class="ch-run gated"');
    expect(html.match(/<li /g)).toHaveLength(7);
  });

  it("an agent question: recommended first, own answer last, no comment field", () => {
    const html = phoneHtml(model({ run: run(1, "running"), gate: agent }, { ui: gateInitial(agent) }));
    expect(html.indexOf('data-opt="b"')).toBeLessThan(html.indexOf('data-opt="a"'));
    expect(html.indexOf('data-opt="a"')).toBeLessThan(html.indexOf("__own"));
    expect(html).toContain("Recommended");
    expect(html).not.toContain("rp-note");
    expect(html).not.toContain("gated");
  });

  it("busy buttons are aria-disabled", () => {
    expect(phoneHtml(model({ run: run(2), gate: board }, { ui: gateInitial(board), busy: true }))).toContain('aria-disabled="true"');
  });

  it("a running run with no gate says nothing is waiting", () => {
    expect(phoneHtml(model({ run: run(3, "running"), gate: null }))).toContain("Nothing to answer right now");
  });

  it("an aborted run has no gate and links to the full app", () => {
    const html = phoneHtml(model({ run: run(2, "aborted"), gate: null }, { fullApp: "/?file=x" }));
    expect(html).toContain("Board run aborted at Schematic.");
    expect(html).toContain('href="/?file=x"');
    expect(html).not.toContain("rp-gate");
  });

  it("no run and a failed fetch", () => {
    expect(phoneHtml(model({ run: null, gate: null }))).toContain("No board run is open");
    expect(phoneHtml(model(null, { error: "x" }))).toContain("Can't reach netloom");
  });
});

import { describe, expect, it } from "vitest";
import type { ChatRow, ChatToolInfo } from "../src/api/types";
import { SUMMARY_LIMIT, toolGroups } from "../src/app/toolCalls";

let n = 0;
const row = (role: string, text: string, tool?: ChatToolInfo): ChatRow => ({ id: `r${++n}`, ts: "", role, text, ...(tool && { tool }) });
const call = (id: string, name: string, args: unknown = {}): ChatRow => row("agent", `→ ${name}`, { phase: "call", id, name, args, started: 1 });
const result = (id: string, name: string, res: unknown, extra: Partial<ChatToolInfo> = {}): ChatRow => row("agent", "", { phase: "result", id, name, result: res, ...extra });
const text = (t: string, role = "agent") => row(role, t);

describe("structured rows", () => {
  it("pair a call and its result by id, also when the result arrives first", () => {
    for (const rows of [
      [call("a", "read", { path: "x.cir" }), result("a", "read", { ok: true }, { duration_ms: 30 })],
      [result("a", "read", { ok: true }, { duration_ms: 30 }), call("a", "read", { path: "x.cir" })],
    ]) {
      const [g] = toolGroups(rows);
      expect(g.calls).toHaveLength(1);
      expect(g.calls[0]).toMatchObject({ name: "read", args: { path: "x.cir" }, result: { ok: true }, status: "done", durationMs: 30 });
    }
  });

  it("reads the arguments from the `arguments` key the backend writes", () => {
    const backend = row("agent", "", { phase: "call", id: "b", name: "files.read", arguments: { path: "rc_led.kicad_sch" }, started: 1, status: "running" });
    const [g] = toolGroups([backend]);
    expect(g.calls[0].args).toEqual({ path: "rc_led.kicad_sch" });
    expect(g.calls[0].summary).toContain("rc_led.kicad_sch");
  });

  it("reports a call without a result as running", () => {
    const [g] = toolGroups([call("a", "pcb.route"), text("next")]);
    expect(g.calls[0].status).toBe("running");
    expect(g.running).toBe(true);
  });

  it("exposes only the first line of an error", () => {
    const [g] = toolGroups([call("a", "check"), result("a", "check", "Boom happened\n  at line 3\nmore", { status: "error" })]);
    expect(g.calls[0]).toMatchObject({ status: "error", error: "Boom happened" });
  });

  it("lists file paths from args and result", () => {
    const [g] = toolGroups([call("a", "files.write", { path: "sch/main.kicad_sch" }), result("a", "files.write", { saved: "out/board.pdf and notes.md" })]);
    expect(g.calls[0].paths).toEqual(["sch/main.kicad_sch", "out/board.pdf", "notes.md"]);
  });
});

describe("legacy rows", () => {
  it("make the same call object as the structured equivalent", () => {
    const [legacy] = toolGroups([text('→ read {"path":"x.cir"}'), text('  {"ok":true}'), text("done")]);
    const [structured] = toolGroups([call("a", "read", { path: "x.cir" }), result("a", "read", { ok: true })]);
    const pick = (c: (typeof legacy.calls)[0]) => ({ name: c.name, title: c.title, family: c.family, args: c.args, result: c.result, status: c.status, summary: c.summary, paths: c.paths });
    expect(pick(legacy.calls[0])).toEqual(pick(structured.calls[0]));
  });

  it("keeps cut JSON as plain text without throwing", () => {
    const args = JSON.stringify({ note: "x".repeat(200) }).slice(0, 120);
    const res = JSON.stringify({ a: { b: "y".repeat(300) } }).slice(0, 160);
    const [g] = toolGroups([text(`→ sim.run ${args}`), text(`  ${res}`), text("ok")]);
    expect(g.calls[0].args).toBe(args);
    expect(g.calls[0].result).toBe(res);
    expect(g.calls[0].summary).not.toContain("\n");
  });

  it("is done once a later non-tool row exists and running when last", () => {
    expect(toolGroups([text("→ read {}"), text("answer")])[0].calls[0].status).toBe("done");
    expect(toolGroups([text("hi"), text("→ read {}")])[0].calls[0].status).toBe("running");
    expect(toolGroups([text("→ read {}"), text("  {}")])[0].calls[0].status).toBe("done");
  });

  it("does not treat user rows as tool rows", () => {
    expect(toolGroups([text("→ not a tool", "user")])).toEqual([]);
  });
});

describe("groups", () => {
  it("collect consecutive calls with count and total duration; other rows split them", () => {
    const rows = [
      call("a", "read"), result("a", "read", {}, { duration_ms: 100 }),
      call("b", "check"), result("b", "check", {}, { duration_ms: 50 }),
      text("thinking"),
      call("c", "read"), result("c", "read", {}, { duration_ms: 7 }),
    ];
    const gs = toolGroups(rows);
    expect(gs.map((g) => [g.count, g.totalMs])).toEqual([[2, 150], [1, 7]]);
  });

  it("the same id in a later group is a separate call", () => {
    const gs = toolGroups([call("a", "read"), result("a", "read", 1), text("x"), call("a", "read"), result("a", "read", 2)]);
    expect(gs.map((g) => g.calls[0].result)).toEqual([1, 2]);
  });
});

describe("derived fields", () => {
  it("gives every tool a name that differs from the raw one", () => {
    const t = (n: string) => toolGroups([call("a", n)])[0].calls[0].title;
    expect(t("files.read")).toBe("Read file");
    expect(t("files.list")).toBe("List files");
    expect(t("doc.read")).toBe("Read document");
    expect(t("parts.find-part")).toBe("Parts: find part");
    expect(t("read")).toBe("Read");
  });

  it("offers diagram and other project files as paths", () => {
    const c = toolGroups([call("a", "doc.read", { path: "docs/diagrams/overview.mmd" }), call("b", "files.read", { path: "notes/x.weird" }), call("c", "files.read", { path: "plain.mmd" })])[0].calls;
    expect(c.map((x) => x.paths)).toEqual([["docs/diagrams/overview.mmd"], ["notes/x.weird"], ["plain.mmd"]]);
    expect(toolGroups([call("d", "run.x", { v: "1.5 e.g. files.read" })])[0].calls[0].paths).toEqual([]);
  });

  it("names run.netlist with format spice; other tools get a readable name", () => {
    expect(toolGroups([call("a", "run.netlist", { format: "spice" })])[0].calls[0].title).toBe("Export SPICE netlist");
    expect(toolGroups([call("a", "mystery.tool")])[0].calls[0]).toMatchObject({ title: "Mystery: tool", family: "generic" });
  });

  it("builds a one-line summary that ends in an ellipsis at the limit", () => {
    const [g] = toolGroups([call("a", "read", { text: "line1\nline2", other: "z".repeat(500) }), result("a", "read", { v: "w".repeat(500) })]);
    const s = g.calls[0].summary;
    expect(s).not.toContain("\n");
    expect(s.length).toBe(SUMMARY_LIMIT);
    expect(s.endsWith("…")).toBe(true);
    expect(s).toContain("line1 line2");
  });

  it("a failed call that wraps a tool's JSON report shows the report's message", () => {
    const wrapped = 'autoroute failed: {\n  "error": {\n    "code": "tool_missing",\n    "message": "freerouting-cli not found. install it"\n  }\n}';
    const rows: ChatRow[] = [
      { id: "t", ts: "", role: "agent", text: "→ design.autoroute", tool: { phase: "call", id: "x", name: "design.autoroute", args: {} } },
      { id: "t", ts: "", role: "agent", text: "", tool: { phase: "result", id: "x", name: "design.autoroute", result: { ok: false, error: wrapped }, status: "error" } },
    ];
    expect(toolGroups(rows)[0].calls[0].error).toBe("autoroute failed: freerouting-cli not found. install it");
    rows[1].tool!.result = { ok: false, error: "plain {not json" };
    expect(toolGroups(rows)[0].calls[0].error).toBe("plain {not json");
  });
});

import { describe, expect, it } from "vitest";
import { matchCommands, type FindCommand } from "../src/app/find";

const cmd = (label: string, group: string, disabled = false): FindCommand => ({ label, group, disabled, run: () => undefined });
const all = [
  cmd("Home: projects and examples", "Home"), cmd("New project", "Home"), cmd("New chat", "View"),
  cmd("Export netlist (SPICE)", "Export"), cmd("Export board as PDF", "Export"), cmd("Order boards", "Export", true),
];
const names = (q: string, max?: number) => matchCommands(q, all, max).map((c) => c.label);

describe("commands in the find box", () => {
  it("finds a command by words of its name, in any order and case", () => {
    expect(names("new pro")).toEqual(["New project", "Home: projects and examples"].slice(0, 1));
    expect(names("PROJECT new")).toEqual(["New project"]);
    expect(names("  ")).toEqual([]);
    expect(names("R1")).toEqual([]);
  });

  it("finds commands by their group, names that start with the text first, shorter names first", () => {
    expect(names("export")).toEqual(["Export board as PDF", "Export netlist (SPICE)"]);
    expect(names("new")).toEqual(["New chat", "New project"]);
    expect(names("pro")).toEqual(["New project", "Home: projects and examples"]);
    expect(names("view")).toEqual(["New chat"]);                      // the group alone
  });

  it("puts a whole-word match in a short name before a long name that also holds the word (#480)", () => {
    const menu = [
      cmd("Checks (ERC, DRC, review)", "View"), cmd("Run ERC", "Design"), cmd("Review the schematic", "Design"),
      cmd("Run DRC", "Design"), cmd("Return-path check", "Design"), cmd("Autorouter", "Design"),
    ];
    const ranked = (q: string) => matchCommands(q, menu).map((c) => c.label);
    expect(ranked("drc")[0]).toBe("Run DRC");
    expect(ranked("erc")[0]).toBe("Run ERC");
    expect(ranked("return")[0]).toBe("Return-path check");
    expect(ranked("review")).toEqual(["Review the schematic", "Checks (ERC, DRC, review)"]);
    // a whole word beats the start of a longer word
    expect(matchCommands("route", [cmd("Autorouter", "Design"), cmd("Routes report", "Design"), cmd("Route", "Design")]).map((c) => c.label))
      .toEqual(["Route", "Routes report", "Autorouter"]);
  });

  it("leaves out commands that cannot run and keeps the list short", () => {
    expect(names("order")).toEqual([]);
    expect(names("e", 2)).toHaveLength(2);
  });
});

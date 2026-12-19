import { describe, expect, it } from "vitest";
import { allTicked, createTarget, groupChanges, keepTicks, missingList } from "../src/app/boardSync";
import type { SyncChange } from "../src/api/client";

const ch = (kind: SyncChange["kind"], text: string = kind): SyncChange => ({ kind, ref: "", text });

describe("Update PCB review groups", () => {
  it("one group per kind that has entries, in review order", () => {
    const groups = groupChanges([ch("unroute"), ch("remove"), ch("net"), ch("add"), ch("add", "b"), ch("update"), ch("replace")]);
    expect(groups.map((g) => g.kind)).toEqual(["add", "replace", "update", "net", "remove", "unroute"]);
    expect(groups[0].items.map((c) => c.text)).toEqual(["add", "b"]);
    expect(groupChanges([ch("add")]).map((g) => g.kind)).toEqual(["add"]);
    expect(groupChanges([])).toEqual([]);
  });

  it("gates on every shown group being ticked, and never on an empty preview", () => {
    const groups = groupChanges([ch("add"), ch("net")]);
    expect(allTicked(groups, new Set())).toBe(false);
    expect(allTicked(groups, new Set(["add"]))).toBe(false);
    expect(allTicked(groups, new Set(["add", "net"]))).toBe(true);
    expect(allTicked([], new Set())).toBe(false);
  });

  it("keeps the tick of groups still present, drops the rest", () => {
    const groups = groupChanges([ch("add"), ch("remove")]);
    expect([...keepTicks(new Set(["add", "net"]), groups)]).toEqual(["add"]);
  });
});

describe("Update PCB create mode", () => {
  it("names the board after the schematic, beside it", () => {
    expect(createTarget("rc_led.kicad_sch")).toBe("rc_led.kicad_pcb");
    expect(createTarget("sub/dir/amp.kicad_sch")).toBe("sub/dir/amp.kicad_pcb");
    expect(createTarget("")).toBe("");
  });

  it("lists symbols left off the board with reference and reason", () => {
    expect(missingList([])).toEqual([]);
    expect(
      missingList([
        { ref: "R1", reason: "no footprint assigned" },
        { ref: "U2", reason: "footprint X:Y not found in the libraries" },
      ]),
    ).toEqual(["R1: no footprint assigned", "U2: footprint X:Y not found in the libraries"]);
  });
});

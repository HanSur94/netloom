import { describe, expect, it } from "vitest";
import {
  ENCLOSURE_DEFAULTS, ENCLOSURE_LIMITS, ENCLOSURE_SCREWS, enclosureFields, setEnclosureField,
} from "../src/app/enclosureModel";
import { enclosureExportDownloadUrl } from "../src/api/client";
import type { Assembly } from "../src/api/types";

const asm = (over: Partial<Assembly> = {}): Assembly => ({ schema: "netloom.assembly/1", name: "Rig", boards: [], cables: [], ...over });

describe("enclosure defaults and limits", () => {
  it("match the backend", () => {
    expect(ENCLOSURE_DEFAULTS).toEqual({
      wall: 2, clearance: 1, floor: 2, lid: 2, standoff: 6, opening_margin: 1, connector_height: 5, screw: "M3",
    });
    expect(ENCLOSURE_LIMITS.wall).toEqual([0.5, 10]);
    expect(ENCLOSURE_LIMITS.clearance).toEqual([0, 5]);
    expect(ENCLOSURE_LIMITS.floor).toEqual([0.5, 10]);
    expect(ENCLOSURE_LIMITS.lid).toEqual([0.5, 10]);
    expect(ENCLOSURE_LIMITS.standoff).toEqual([3, 15]);
    expect(ENCLOSURE_LIMITS.opening_margin).toEqual([0, 5]);
    expect(ENCLOSURE_LIMITS.connector_height).toEqual([1, 50]);
    expect(ENCLOSURE_SCREWS).toEqual(["M2", "M2.5", "M3", "M4"]);
  });
});

describe("enclosureFields", () => {
  it("uses the defaults when the key is missing", () => {
    expect(enclosureFields(asm())).toEqual(ENCLOSURE_DEFAULTS);
  });
  it("fills missing single values", () => {
    expect(enclosureFields(asm({ enclosure: { wall: 3 } as Assembly["enclosure"] }))).toEqual({ ...ENCLOSURE_DEFAULTS, wall: 3 });
  });
  it("keeps stored values", () => {
    const e = { wall: 3, clearance: 0, floor: 4, lid: 5, standoff: 8, opening_margin: 2, connector_height: 9, screw: "M4" as const };
    expect(enclosureFields(asm({ enclosure: e }))).toEqual(e);
  });
  it("does not hand out the defaults object itself", () => {
    expect(enclosureFields(asm())).not.toBe(ENCLOSURE_DEFAULTS);
  });
});

describe("setEnclosureField", () => {
  it("returns a new assembly and keeps everything else", () => {
    const a = asm({ enclosure: { wall: 3 } as Assembly["enclosure"] });
    const r = setEnclosureField(a, "lid", 4);
    expect(r.ok).toBe(true);
    if (!r.ok) return;
    expect(r.assembly).not.toBe(a);
    expect(r.assembly.name).toBe("Rig");
    expect(r.assembly.boards).toBe(a.boards);
    expect(r.assembly.cables).toBe(a.cables);
    expect(r.assembly.enclosure).toEqual({ ...ENCLOSURE_DEFAULTS, wall: 3, lid: 4 });
    expect(a.enclosure).toEqual({ wall: 3 });
  });
  it("accepts a screw and numeric strings", () => {
    const s = setEnclosureField(asm(), "screw", "M2.5");
    expect(s.ok && s.assembly.enclosure?.screw).toBe("M2.5");
    const n = setEnclosureField(asm(), "wall", "2.5");
    expect(n.ok && n.assembly.enclosure?.wall).toBe(2.5);
  });
  it("accepts the limits", () => {
    expect(setEnclosureField(asm(), "standoff", 3).ok).toBe(true);
    expect(setEnclosureField(asm(), "standoff", 15).ok).toBe(true);
  });
  it("rejects invalid input", () => {
    for (const [k, v] of [
      ["wall", "abc"], ["wall", ""], ["wall", NaN], ["wall", Infinity], ["wall", 0.4], ["wall", 10.1],
      ["clearance", -1], ["standoff", 2], ["connector_height", 51], ["screw", "M5"], ["screw", 3], ["wall", null],
    ] as const) {
      const r = setEnclosureField(asm(), k, v as never);
      expect(r.ok, `${k}=${String(v)}`).toBe(false);
    }
  });
  it("rejects a number for the screw and a screw for a number", () => {
    expect(setEnclosureField(asm(), "wall", "M3").ok).toBe(false);
  });
});

describe("enclosure export url", () => {
  it("encodes the id", () => {
    expect(enclosureExportDownloadUrl("a/b c")).toBe("/api/v1/assembly/enclosure/export/a%2Fb%20c/download");
  });
});

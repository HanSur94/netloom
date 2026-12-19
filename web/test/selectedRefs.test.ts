import { describe, expect, it } from "vitest";
import { selectedRefs } from "../src/app/context";

const refs: Record<string, string> = { a: "R1", b: "U3", c: "R1" };
const refOf = (u: string) => refs[u];

describe("selectedRefs", () => {
  it("returns every part of a multi-selection (selected is null)", () => {
    expect(selectedRefs(undefined, new Set(["a", "b"]), refOf)).toEqual(["R1", "U3"]);
  });
  it("skips non-part uuids and empty selections", () => {
    expect(selectedRefs(undefined, ["track1"], refOf)).toEqual([]);
    expect(selectedRefs(undefined, [], refOf)).toEqual([]);
  });
  it("keeps a single selection and drops duplicates", () => {
    expect(selectedRefs("R1", ["a", "c"], refOf)).toEqual(["R1"]);
  });
});

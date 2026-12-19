import { describe, expect, it } from "vitest";
import { HOLE_SIZES, holeLabel, insetOf, refusalText } from "../src/app/holesPanel";

describe("the distance from the edge", () => {
  it("takes 2 to 20 mm, with a comma or a point", () => {
    expect(insetOf("4")).toEqual({ inset: 4 });
    expect(insetOf(" 3,5 ")).toEqual({ inset: 3.5 });
    expect(insetOf("20")).toEqual({ inset: 20 });
  });
  it("refuses anything else", () => {
    for (const bad of ["", "abc", "1.9", "20.1", "-4"]) expect(insetOf(bad)).toHaveProperty("error");
  });
});

describe("a refused placement", () => {
  it("says what was in the way and that the board is unchanged", () => {
    expect(refusalText("the top-right hole would overlap R1"))
      .toBe("Not placed: the top-right hole would overlap R1. The board is unchanged.");
  });
});

describe("the diameter field", () => {
  it("offers the three library holes with their drill", () => {
    expect(HOLE_SIZES.map(holeLabel)).toEqual(["2.2 mm, M2", "2.7 mm, M2.5", "3.2 mm, M3"]);
  });
});

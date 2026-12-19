import { describe, expect, it } from "vitest";
import { originView } from "../src/app/boardRepoModel";

describe("originView", () => {
  it("splits the server text into the hidden prefix and the board", () => {
    expect(originView({ text: "Cloned from acme/ldo v1", url: "https://boardrepo.com/acme/ldo" })).toEqual({
      board: "acme/ldo v1", href: "https://boardrepo.com/acme/ldo",
      label: "Cloned from acme/ldo v1 – open the BoardRepo page (new tab)",
    });
  });
  it("is null without the field", () => {
    expect(originView(undefined)).toBeNull();
  });
  it("refuses a non-http url", () => {
    expect(originView({ text: "Cloned from a/b v1", url: "javascript:alert(1)" })).toBeNull();
  });
});

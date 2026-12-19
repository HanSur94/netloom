import { describe, expect, it } from "vitest";
import { bannerText, checkBuild } from "../src/app/buildBanner";

const BUILD = "npm --prefix web run build";

describe("stale-build banner", () => {
  it("a stale build says it is older than the code and shows the build command", () => {
    const t = bannerText({ stale: true, missing: false, message: "x" });
    expect(t).toContain("older than the code");
    expect(t).toContain(BUILD);
  });
  it("a current build, an unknown answer or an error show nothing", () => {
    expect(bannerText({ stale: false, missing: false, message: "" })).toBeNull();
    expect(bannerText(null)).toBeNull();
    expect(bannerText(undefined)).toBeNull();
  });
  it("checkBuild turns a failing request into no banner", async () => {
    expect(await checkBuild(async () => { throw new Error("down"); })).toBeNull();
    expect(await checkBuild(async () => ({ stale: true, missing: false, message: "" }))).toContain(BUILD);
  });
});

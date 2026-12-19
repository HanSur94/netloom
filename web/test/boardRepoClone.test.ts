import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../src/api/client";
import { cloneDefaults, cloneErrorView, cloneIntro, creates, submitClone } from "../src/app/boardRepoClone";

const shown = { owner: "scottbez1", board: "smartknob", version: "1", license: "CC BY-SA 4.0", author: "Scott Bezek" };

describe("clone dialog defaults", () => {
  it("name is the board, root the first one, git ticked", () => {
    expect(cloneDefaults(shown, ["/a", "/b"])).toEqual({ name: "smartknob", root: "/a", git: true });
  });
  it("copes with no roots", () => {
    expect(cloneDefaults(shown, []).root).toBe("");
  });
  it("intro names the board, licence and author; drops the licence sentence when both are missing", () => {
    expect(cloneIntro(shown)).toBe("Makes an editable project from scottbez1/smartknob v1. The copy keeps its licence, CC BY-SA 4.0 by Scott Bezek.");
    expect(cloneIntro({ ...shown, license: "", author: "" })).toBe("Makes an editable project from scottbez1/smartknob v1.");
    expect(cloneIntro({ ...shown, author: "" })).toContain("licence, CC BY-SA 4.0.");
  });
  it("path preview follows the name", () => {
    expect(creates("/a/", "x")).toBe("Creates /a/x");
    expect(creates("/a", "x")).toBe("Creates /a/x");
  });
});

describe("clone request", () => {
  it("sends name, root and git for the open preview, trimmed", async () => {
    const clone = vi.fn(async () => ({ ok: true, path: "/a/mine", ...shown }));
    const r = await submitClone({ name: "  mine ", root: "/a", git: false }, clone);
    expect(clone).toHaveBeenCalledTimes(1);
    expect(clone).toHaveBeenCalledWith({ name: "mine", root: "/a", git: false });
    expect(r).toEqual({ kind: "cloned" });
  });
  it("sends nothing for an empty name", async () => {
    const clone = vi.fn();
    const r = await submitClone({ name: "   ", root: "/a", git: true }, clone);
    expect(clone).not.toHaveBeenCalled();
    expect(r.kind).toBe("error");
  });
  it("turns a refusal into text and a field", async () => {
    const clone = vi.fn(async () => { throw new ApiError(409, "exists", "name_taken"); });
    const r = await submitClone({ name: "mine", root: "/a", git: true }, clone);
    expect(r).toEqual({ kind: "error", field: "name", text: "A project named mine already exists in this folder. Choose another name." });
  });
});

describe("clone error codes", () => {
  it("map to the designed sentences, never the raw code", () => {
    expect(cloneErrorView("name_taken", "", "x")).toEqual({ field: "name", text: "A project named x already exists in this folder. Choose another name." });
    expect(cloneErrorView("root_refused", "", "x")).toEqual({ field: "root", text: "Netloom may not write to this folder. Choose another one." });
    expect(cloneErrorView("not_cached", "", "x").text).toBe("The preview is no longer in the cache. Close it and open the link again.");
    expect(cloneErrorView("busy", "", "x").text).toBe("Another clone is still running. Try again in a moment.");
    expect(cloneErrorView("git_identity_missing", "", "x").text).toBe("Git has no user name or email set. Untick the git option or set them in git.");
    expect(cloneErrorView("git_failed", "boom", "x")).toEqual({ field: "git", text: "The project was not created because git failed. boom" });
    expect(cloneErrorView("write_failed", "", "x").text).toBe("The project could not be written to this folder.");
    expect(cloneErrorView("weird", "disk on fire", "x")).toEqual({ field: "git", text: "The board could not be cloned. disk on fire" });
    expect(cloneErrorView(undefined, "", "x").text).toBe("The board could not be cloned.");
    for (const c of ["name_taken", "root_refused", "not_cached", "busy", "git_identity_missing", "git_failed", "write_failed", "weird"]) {
      expect(cloneErrorView(c, "", "x").text).not.toContain(c);
    }
  });
});

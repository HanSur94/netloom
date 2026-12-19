import { afterEach, expect, it, vi } from "vitest";
import { createProject } from "../src/api/client";

afterEach(() => vi.unstubAllGlobals());

it("an error reply without a reason surfaces its error text", async () => {
  vi.stubGlobal("fetch", vi.fn(async () =>
    new Response(JSON.stringify({ error: "folder already exists and is not empty" }), { status: 409 })));
  await expect(createProject({ name: "x", folder: "y", prompt: "z" })).rejects.toThrow(
    "folder already exists and is not empty");
});

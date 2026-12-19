import { describe, expect, it, vi } from "vitest";
import { openPartGenFromActivity, partGenFromActivity } from "../src/app/partGenActivity";
import type { PartDraft, PartGenJob } from "../src/api/types";

const draft: PartDraft = { part: "NE555", package: "SOIC-8", pins: [{ number: 1, name: "GND", type: "passive", page: 3 }] };
const done: PartGenJob = { job: "0123456789ab", status: "done", part: "NE555", log: [], errors: [], warnings: [], draft };
const row = { tool: "parts.generate", partgen: { part: "NE555", source: "datasheet:NE555", page: 3, draft_ref: "0123456789ab" } };

function host(fetch: (job: string) => Promise<PartGenJob>) {
  return { showGenerator: vi.fn(), fetch: vi.fn(fetch), load: vi.fn() };
}

describe("partGenFromActivity", () => {
  it("needs a parts.generate row with a draft_ref", () => {
    expect(partGenFromActivity(row)?.job).toBe("0123456789ab");
    expect(partGenFromActivity({ ...row, tool: "parts.generate-revise" })?.job).toBe("0123456789ab");
    expect(partGenFromActivity({ ...row, tool: "design.search-parts" })).toBeNull();
    expect(partGenFromActivity({ ...row, idle: true })).toBeNull();
    expect(partGenFromActivity({ tool: "parts.generate", partgen: { part: "X" } })).toBeNull();
    expect(partGenFromActivity({ tool: "parts.generate", partgen: { draft_ref: "" } })).toBeNull();
  });

  it("names the datasheet and page of the banner, falling back to the draft", () => {
    expect(partGenFromActivity(row)!.origin(draft)).toEqual({ datasheet: "datasheet:NE555", page: 3 });
    const bare = partGenFromActivity({ tool: "parts.generate", partgen: { draft_ref: "ab" } })!;
    expect(bare.origin(draft)).toEqual({ datasheet: "NE555", page: 3 });
    const noPages = { ...draft, pins: [{ number: 1, name: "GND", type: "passive" as const }] };
    expect(bare.origin(noPages)).toEqual({ datasheet: "NE555" });
    const multi = { ...draft, pins: [{ ...draft.pins[0], page: 5 }], dims: { sources: { pitch_mm: { page: 2 } } } };
    expect(bare.origin(multi)).toEqual({ datasheet: "NE555", page: 2 });
  });
});

describe("openPartGenFromActivity", () => {
  it("shows the generator and loads the draft with its origin", async () => {
    const h = host(async () => done);
    expect(await openPartGenFromActivity(row, h)).toBe(true);
    expect(h.fetch).toHaveBeenCalledWith("0123456789ab");
    expect(h.showGenerator).toHaveBeenCalled();
    expect(h.load).toHaveBeenCalledWith(draft, { datasheet: "datasheet:NE555", page: 3 });
  });

  it("does nothing for a row without a draft", async () => {
    const h = host(async () => done);
    expect(await openPartGenFromActivity({ tool: "parts.generate", partgen: { part: "X" } }, h)).toBe(false);
    expect(h.showGenerator).not.toHaveBeenCalled();
    expect(h.fetch).not.toHaveBeenCalled();
  });

  it("does not throw when the job is gone, failed or has no draft", async () => {
    const gone = host(async () => Promise.reject(new Error("unknown job")));
    await expect(openPartGenFromActivity(row, gone)).resolves.toBe(false);
    expect(gone.load).not.toHaveBeenCalled();
    const failed = host(async () => ({ ...done, status: "failed" as const, draft: undefined }));
    await expect(openPartGenFromActivity(row, failed)).resolves.toBe(false);
    expect(failed.load).not.toHaveBeenCalled();
  });
});

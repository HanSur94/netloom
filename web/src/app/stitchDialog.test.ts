import { describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import { STITCH_DEFAULTS, formatStitch, runStitch, stitchBody } from "./stitchDialog";

const ok = { vias_added: 24, dropped: 3, violations: 0, note: "The copper pours were not refilled: run design.refill-zones" };

describe("stitch dialog", () => {
  it("defaults match the agent tool", () => {
    expect(STITCH_DEFAULTS).toEqual({ net: "GND", mode: "grid", pitch: "2.5", inset: "1" });
  });

  it("builds the exact request body", () => {
    expect(stitchBody("a.kicad_pcb", { net: " AGND ", mode: "edge", pitch: "3", inset: "0" }, "cid")).toEqual({
      body: { file: "a.kicad_pcb", net: "AGND", mode: "edge", pitch: 3, inset: 0, client: "cid" },
    });
  });

  it.each([
    [{ net: "  " }, "net"], [{ pitch: "abc" }, "pitch"], [{ pitch: "" }, "pitch"], [{ pitch: "0.4" }, "pitch"],
    [{ pitch: "50.1" }, "pitch"], [{ inset: "-1" }, "inset"], [{ inset: "51" }, "inset"], [{ inset: "x" }, "inset"],
  ])("rejects %j", (bad, field) => {
    const r = stitchBody("a", { ...STITCH_DEFAULTS, ...bad }, "c");
    expect("error" in r && r.field).toBe(field);
  });

  it("accepts the range edges", () => {
    expect("body" in stitchBody("a", { ...STITCH_DEFAULTS, pitch: "0.5", inset: "50" }, "c")).toBe(true);
    expect("body" in stitchBody("a", { ...STITCH_DEFAULTS, pitch: "50", inset: "0" }, "c")).toBe(true);
  });

  it("sends no request for invalid input", async () => {
    const post = vi.fn();
    const r = await runStitch("a", { ...STITCH_DEFAULTS, pitch: "0" }, "c", post);
    expect(r.kind).toBe("invalid");
    expect(post).not.toHaveBeenCalled();
  });

  it("posts the body and returns the document with a success message", async () => {
    const post = vi.fn(async () => ({ result: ok, document: { d: 1 } as never }));
    const r = await runStitch("a", STITCH_DEFAULTS, "c", post);
    expect(post).toHaveBeenCalledWith({ file: "a", net: "GND", mode: "grid", pitch: 2.5, inset: 1, client: "c" });
    expect(r).toMatchObject({ kind: "ok", document: { d: 1 } });
    expect(r.kind === "ok" && r.message).toBe(`Stitch vias (GND, grid): 24 vias added, 3 dropped by DRC. ${ok.note}`);
  });

  it("turns an ApiError into a refusal", async () => {
    const post = vi.fn(async () => { throw new ApiError(409, "needs KiCad 10"); });
    const r = await runStitch("a", STITCH_DEFAULTS, "c", post);
    expect(r).toEqual({ kind: "refused", reason: "needs KiCad 10", message: "Stitch vias refused: needs KiCad 10" });
  });

  it("formats success and refusal differently", () => {
    const s = formatStitch({ net: "GND", mode: "grid" }, { result: ok });
    const f = formatStitch({ net: "GND", mode: "grid" }, { refused: "no pours" });
    expect(s.bad).toBe(false);
    expect(s.text).not.toContain("Refused");
    expect(f.bad).toBe(true);
    expect(f.text.startsWith("Stitch vias refused:")).toBe(true);
    expect(s.text).not.toBe(f.text);
  });

  it("says so when nothing was stitched", () => {
    const m = formatStitch({ net: "GND", mode: "grid" }, { result: { ...ok, vias_added: 0, dropped: 0, note: "no candidates" } });
    expect(m).toEqual({ text: "Stitch vias (GND, grid): no vias added. no candidates", bad: false });
  });
});

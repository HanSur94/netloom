import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, runFirmware } from "../src/api/client";

afterEach(() => vi.unstubAllGlobals());

const reply = (status: number, body: unknown) =>
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: status < 400, status, json: async () => body })));

describe("runFirmware", () => {
  it("surfaces LabWired's own message when the run fails", async () => {
    reply(200, { ok: false, message: "labwired: unknown peripheral at 0x4000" });
    const err = await runFirmware("sim/a.kicad_sch").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toBe("labwired: unknown peripheral at 0x4000");
  });
});

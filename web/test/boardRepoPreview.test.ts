import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../src/api/client", async (orig) => ({
  ...(await orig<typeof import("../src/api/client")>()),
  putDraft: vi.fn(async () => ({})),
  clearDraft: vi.fn(async () => ({})),
}));

import { ApiError, PREVIEW_REFUSED, sendCommands, boardRepoPreviewClose, boardRepoPreviewOpen, boardRepoCloneCached, boardRepoCacheClear, clearDraft, putDraft } from "../src/api/client";
import { DraftSlot, setDraftsPaused } from "../src/app/autosave";
import {
  WEB_OFF_TEXT, bannerText, openErrorText, previewOf, submitLink,
} from "../src/app/boardRepoPreview";

describe("preview-open error codes", () => {
  it("turn into a sentence, never the raw code", () => {
    for (const code of ["invalid_link", "bad_url", "web_disabled", "not_found", "network", "timeout", "open_failed", "weird_code"]) {
      const t = openErrorText(code, "", "owner/board");
      expect(t.length).toBeGreaterThan(15);
      expect(t).not.toContain(code);
    }
    expect(openErrorText("invalid_link", "", "x")).toBe("That is not a BoardRepo link. Use owner/board, owner/board@v1 or a boardrepo.com address.");
    expect(openErrorText("bad_url", "", "x")).toBe(openErrorText("invalid_link", "", "x"));
    expect(openErrorText("not_found", "", "ann/blinker")).toBe("BoardRepo has no board ann/blinker. Check the owner and board name.");
    expect(openErrorText("network", "", "x")).toBe("BoardRepo could not be reached. Check your connection and try again.");
    expect(openErrorText("open_failed", "", "x")).toBe("The board was downloaded but could not be opened.");
    expect(openErrorText("web_disabled", "", "x")).toBe(WEB_OFF_TEXT);
  });
  it("falls back for unknown codes and keeps the server's message", () => {
    expect(openErrorText("zzz", "", "x")).toBe("The board could not be opened.");
    expect(openErrorText(undefined, "disk full", "x")).toBe("The board could not be opened. disk full");
  });
});

describe("banner text", () => {
  const p = { owner: "scottbez1", board: "smartknob", version: "1", license: "CC BY-SA 4.0", author: "Scott" };
  it("reads as the design says", () => {
    expect(bannerText(p)).toBe("Preview of scottbez1/smartknob v1, CC BY-SA 4.0 by Scott");
    expect(bannerText({ ...p, version: "v2" })).toBe("Preview of scottbez1/smartknob v2, CC BY-SA 4.0 by Scott");
  });
  it("leaves out a missing licence or author", () => {
    expect(bannerText({ ...p, license: "" })).toBe("Preview of scottbez1/smartknob v1 by Scott");
    expect(bannerText({ ...p, author: "" })).toBe("Preview of scottbez1/smartknob v1, CC BY-SA 4.0");
    expect(bannerText({ ...p, license: "", author: "" })).toBe("Preview of scottbez1/smartknob v1");
  });
});

describe("previewOf", () => {
  it("reads the preview fields of the project responses", () => {
    expect(previewOf({ preview: false })).toBeNull();
    expect(previewOf({})).toBeNull();
    expect(previewOf({ preview: true })).toBeNull();
    const b = { owner: "a", board: "b", version: "1", license: "", author: "" };
    expect(previewOf({ preview: true, boardrepo: b })).toEqual(b);
  });
});

describe("submitting a link", () => {
  const opened = { ok: true, path: "/c", owner: "ann", board: "blinker", version: "1.2", license: "MIT", author: "ann" };
  it("sends the trimmed text and reports the board", async () => {
    const open = vi.fn(async (_l: string) => opened);
    const r = await submitLink("  ann/blinker@v1  ", true, open);
    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith("ann/blinker@v1");
    expect(r).toEqual({ kind: "opened", shown: { owner: "ann", board: "blinker", version: "1.2", license: "MIT", author: "ann" } });
  });
  it("sends nothing when web access is off", async () => {
    const open = vi.fn(async () => opened);
    const r = await submitLink("ann/blinker", false, open);
    expect(open).not.toHaveBeenCalled();
    expect(r).toEqual({ kind: "web_off", text: WEB_OFF_TEXT });
    expect(WEB_OFF_TEXT).toContain("needs web access");
    expect(WEB_OFF_TEXT).toContain("Settings");
  });
  it("sends nothing for empty text", async () => {
    const open = vi.fn(async () => opened);
    expect((await submitLink("   ", true, open)).kind).toBe("empty");
    expect(open).not.toHaveBeenCalled();
  });
  it("turns a refusal into text", async () => {
    const open = async () => { throw new ApiError(404, "no such board", "not_found"); };
    expect(await submitLink("ann/x", true, open)).toEqual({ kind: "error", text: "BoardRepo has no board ann/x. Check the owner and board name." });
    const down = async () => { throw new ApiError(0, "server unreachable"); };
    expect((await submitLink("ann/x", true, down)).kind).toBe("error");
  });
});

describe("refusal of an edit in a preview", () => {
  afterEach(() => vi.unstubAllGlobals());
  const stub = (status: number, body: object) => {
    const seen: string[] = [];
    const target = new EventTarget();
    target.addEventListener(PREVIEW_REFUSED, (e) => seen.push((e as CustomEvent<string>).detail));
    vi.stubGlobal("window", target);
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status, json: async () => body })));
    return seen;
  };
  it("fires PREVIEW_REFUSED with the server's message on 409 preview_readonly", async () => {
    const seen = stub(409, { ok: false, code: "preview_readonly", message: "Read-only preview. Clone it to edit." });
    await expect(sendCommands("sch", "a.sch", [])).rejects.toBeInstanceOf(ApiError);
    expect(seen).toEqual(["Read-only preview. Clone it to edit."]);
  });
  it("stays silent for other 409 refusals", async () => {
    const seen = stub(409, { ok: false, code: "busy", message: "busy" });
    await expect(sendCommands("sch", "a.sch", [])).rejects.toBeInstanceOf(ApiError);
    expect(seen).toEqual([]);
  });
});

describe("client calls", () => {
  const sent: { url: string; body: unknown }[] = [];
  beforeEach(() => {
    sent.length = 0;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body));
      sent.push({ url, body });
      const bad = body.link === "bad";
      return { ok: !bad, status: bad ? 404 : 200, json: async () => (bad ? { ok: false, code: "not_found", message: "no such board" } : { ok: true }) };
    }));
  });
  afterEach(() => vi.unstubAllGlobals());
  it("post to the BoardRepo routes", async () => {
    await boardRepoPreviewOpen("a/b");
    await boardRepoPreviewClose();
    await boardRepoCloneCached({ name: "n", root: "/r", git: false });
    await boardRepoCacheClear();
    expect(sent).toEqual([
      { url: "/api/v1/boardrepo/preview-open", body: { link: "a/b" } },
      { url: "/api/v1/boardrepo/preview-close", body: {} },
      { url: "/api/v1/boardrepo/clone-cached", body: { name: "n", root: "/r", git: false } },
      { url: "/api/v1/boardrepo/cache-clear", body: {} },
    ]);
  });
  it("hand the error code of {ok:false, code, message} to the caller", async () => {
    const err = await boardRepoPreviewOpen("bad").catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe("not_found");
    expect(err.message).toBe("no such board");
  });
});

describe("autosave in a preview", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("window", { setTimeout, clearTimeout });
    vi.mocked(putDraft).mockClear();
    vi.mocked(clearDraft).mockClear();
  });
  afterEach(() => {
    setDraftsPaused(false);
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });
  it("sends drafts for a normal project", () => {
    const slot = new DraftSlot("sim", 10);
    slot.change("a.cir", () => ({ data: "x" }));
    vi.advanceTimersByTime(20);
    expect(putDraft).toHaveBeenCalledTimes(1);
    slot.saved("a.cir");
    expect(clearDraft).toHaveBeenCalledTimes(1);
  });
  it("sends neither a draft nor a clear while a preview is open", () => {
    setDraftsPaused(true);
    const slot = new DraftSlot("sim", 10);
    slot.change("a.cir", () => ({ data: "x" }));
    vi.advanceTimersByTime(20);
    slot.saved("a.cir");
    expect(putDraft).not.toHaveBeenCalled();
    expect(clearDraft).not.toHaveBeenCalled();
  });
  it("drops a draft that was waiting when the preview opened", () => {
    const slot = new DraftSlot("sim", 10);
    slot.change("a.cir", () => ({ data: "x" }));
    setDraftsPaused(true);
    vi.advanceTimersByTime(20);
    expect(putDraft).not.toHaveBeenCalled();
  });
});
